"""PersistentMemory: file-based cross-session memory, zero external dependencies.

Storage layout:
    ~/.agentnodes/memory/
    +-- MEMORY.md          # Index (< 200 lines)
    +-- user_prefs.md      # Individual memory entries with YAML frontmatter
    +-- project_btc.md
    +-- ...
"""

from __future__ import annotations

import hashlib
import logging
import math
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional

from agentnodes.kernel.memory.frontmatter import (
    parse_frontmatter as _parse_frontmatter,
)

logger = logging.getLogger(__name__)

MEMORY_BASE = Path.home() / ".agentnodes" / "memory"
MAX_INDEX_LINES = 200
MAX_ENTRY_CHARS = 8000
MAX_RESULTS = 5
METADATA_WEIGHT = 2.0
MEMORY_TYPES = ("user", "feedback", "project", "reference")

#: Minimum cosine similarity for a semantic hit to be admitted. An entry at
#: or below this bound is treated as unrelated to the query and is never
#: recalled. The recency boost is a positive multiplier, so bounding the
#: similarity also bounds the final score (``score = sim * recency``): a
#: negatively correlated entry stays negative however fresh it is.
SEMANTIC_MIN_SIMILARITY = 0.0

# Script ranges tokenized and slugged at char level (no word-boundary
# whitespace). Arabic/Hebrew narrowed to letter blocks to exclude bidi
# controls and combining marks from on-disk slugs.
_NON_LATIN_SCRIPT_RANGES = (
    "一-鿿"   # CJK Unified Ideographs   (U+4E00-U+9FFF)
    "㐀-䶿"   # CJK Extension A          (U+3400-U+4DBF)
    "฀-๿"   # Thai                     (U+0E00-U+0E7F)
    "ؠ-ي"   # Arabic letters           (U+0620-U+064A)
    "א-ת"   # Hebrew letters           (U+05D0-U+05EA)
    "Ѐ-ӿ"   # Cyrillic                 (U+0400-U+04FF)
)

_TOKEN_RE = re.compile(rf"[a-zA-Z0-9]{{3,}}|[{_NON_LATIN_SCRIPT_RANGES}]")
_SLUG_DISALLOWED_RE = re.compile(rf"[^a-z0-9_\-{_NON_LATIN_SCRIPT_RANGES}]")


@dataclass(frozen=True)
class MemoryEntry:
    """A single memory entry on disk.

    Attributes:
        path: File path.
        title: Memory title.
        description: One-line description (used for retrieval scoring).
        memory_type: Category (user/feedback/project/reference).
        body: Body text content.
        modified_at: File modification timestamp.
        scope: Free-form applicability label; empty means global.
        expires_at: Expiry instant in epoch seconds; None never expires.
        negation: True when the entry states a negative constraint.
    """

    path: Path
    title: str
    description: str
    memory_type: str
    body: str
    modified_at: float
    scope: str = ""
    expires_at: Optional[float] = None
    negation: bool = False


def _tokenize(text: str) -> set[str]:
    """Split text into searchable tokens.

    ASCII words >= 3 chars + individual characters from non-Latin scripts
    listed in ``_NON_LATIN_SCRIPT_RANGES`` (CJK, Thai, Arabic, Hebrew,
    Cyrillic). Underscores are
    treated as word boundaries so snake_case titles (e.g. ``mcp_wiring_test``)
    match natural-language queries (``"mcp wiring"``) as well as verbatim
    lookups.

    Args:
        text: Input text.

    Returns:
        Set of tokens.
    """
    return set(_TOKEN_RE.findall(text.lower()))


# Strip C0 (U+0000-U+001F except \t \n) and C1 (U+0080-U+009F) bytes from
# user-supplied body content. These never carry useful payload from agent
# writes but can be replayed back through `memory show` to inject ANSI
# escape sequences into the user's terminal (see issue #108).
_CONTROL_CHAR_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")

# Truncation marker appended when content exceeds MAX_ENTRY_CHARS. Read
# semantics are unchanged (clipped at MAX_ENTRY_CHARS), but the marker
# makes the silent clip surfaceable to anyone inspecting the file directly
# (see issue #109).
_TRUNCATION_MARKER = "\n\n[truncated at {limit} chars]\n"


def _sanitize_body(content: str) -> str:
    """Strip C0/C1 control bytes from `content` while keeping ``\n`` and ``\t``."""
    return _CONTROL_CHAR_RE.sub("", content)


def _truncate_body(content: str, limit: int = None) -> str:
    """Clip `content` to `limit` chars total, leaving room for the marker.

    The marker is reserved inside the limit (not appended on top) so the on-
    disk body length stays <= MAX_ENTRY_CHARS and the marker survives the
    matching read-side clip in `_scan_entries`. Callers that inspect
    `entry.body` see the marker; the original tail content past the head
    window is dropped.
    """
    if limit is None:
        limit = MAX_ENTRY_CHARS
    if len(content) <= limit:
        return content
    marker = _TRUNCATION_MARKER.format(limit=limit)
    head_len = max(0, limit - len(marker))
    return content[:head_len] + marker


def _coerce_str(value: object, default: str = "") -> str:
    """Coerce frontmatter values to a display string.

    ``parse_frontmatter`` returns lists for ``[a, b]`` syntax and bools for
    ``true``/``false``. ``MemoryEntry`` annotates these fields as ``str`` so
    callers (CLI rendering, recall scoring) can rely on string operations.
    """
    if value is None:
        return default
    if isinstance(value, str):
        return value
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, list):
        return ", ".join(str(v) for v in value)
    return str(value)


def _strip_quotes(value: str) -> str:
    """Remove one layer of matching surrounding quotes.

    The frontmatter parser keeps quotes verbatim (``scope: "abc"`` yields
    ``'"abc"'``); both spellings are unwrapped here so they mean the same.

    Args:
        value: Raw string value.

    Returns:
        The value without its surrounding quotes.
    """
    if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
        return value[1:-1]
    return value


def _parse_bool(value: object) -> Optional[bool]:
    """Interpret a value as a boolean.

    Recognizes real booleans, the strings ``"true"``/``"false"`` (case
    insensitive, optionally quoted) and the numbers ``1``/``0``.

    Args:
        value: Value to interpret.

    Returns:
        The boolean value, or None when the value carries no recognizable
        boolean.
    """
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        if value == 1:
            return True
        if value == 0:
            return False
        return None
    if isinstance(value, str):
        text = _strip_quotes(value.strip()).lower()
        if text == "true":
            return True
        if text == "false":
            return False
    return None


def _parse_expires_at(value: object) -> Optional[float]:
    """Interpret a value as an expiry instant, expressed in epoch seconds.

    Accepted spellings:

    - epoch seconds, as a number (``1893456000``) or a numeric string;
    - ISO-8601 timestamp (``2030-01-01T00:00:00``, ``2030-01-01T00:00:00Z``,
      ``2030-01-01T00:00:00+08:00``) — a timestamp without a timezone is
      read as UTC.

    Args:
        value: Value to interpret.

    Returns:
        Epoch seconds, or None when the value is empty (never expires).

    Raises:
        ValueError: If the value is present but cannot be read as an instant.
    """
    if value is None:
        return None
    if isinstance(value, bool):
        raise ValueError(f"booleans are not timestamps: {value!r}")
    if isinstance(value, (int, float)):
        return float(value)
    if not isinstance(value, str):
        raise ValueError(f"unsupported timestamp type: {type(value).__name__}")

    text = _strip_quotes(value.strip())
    if not text:
        return None

    try:
        seconds = float(text)
    except ValueError:
        pass
    else:
        if not math.isfinite(seconds):
            raise ValueError(f"not a finite timestamp: {value!r}")
        return seconds

    iso_text = f"{text[:-1]}+00:00" if text.endswith(("Z", "z")) else text
    try:
        moment = datetime.fromisoformat(iso_text)
    except ValueError as exc:
        raise ValueError(f"not an epoch-second or ISO-8601 timestamp: {value!r}") from exc
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.timestamp()


def _read_scope(value: object) -> str:
    """Read the ``scope`` label of an entry (free-form string).

    Args:
        value: Raw frontmatter value.

    Returns:
        The scope label; an empty string means the entry is global.
    """
    return _strip_quotes(_coerce_str(value).strip())


def _read_expires_at(value: object, source: str) -> Optional[float]:
    """Read the expiry instant of an entry, tolerating a broken file.

    A file whose ``expires_at`` cannot be interpreted is reported and read
    as "never expires": one malformed entry must not break reading the
    whole memory directory.

    Args:
        value: Raw frontmatter value.
        source: Where the value came from (file name), for the warning.

    Returns:
        Epoch seconds, or None when the entry never expires.
    """
    try:
        return _parse_expires_at(value)
    except ValueError as exc:
        logger.warning("Ignoring invalid expires_at in %s: %s", source, exc)
        return None


def _read_negation(value: object, source: str) -> bool:
    """Read the negation flag of an entry, tolerating a broken file.

    Args:
        value: Raw frontmatter value.
        source: Where the value came from (file name), for the warning.

    Returns:
        True when the entry states a negative constraint.
    """
    parsed = _parse_bool(value)
    if parsed is None:
        if value not in (None, ""):
            logger.warning("Ignoring unrecognized negation in %s: %r", source, value)
        return False
    return parsed


class PersistentMemory:
    """File-based persistent memory that survives across sessions.

    Design:
        - Frozen snapshot injected into system prompt at session start (preserves prompt cache).
        - Disk writes via add()/remove() update files immediately but do NOT change the snapshot.
        - Next session picks up the updated state.

    Attributes:
        snapshot: Frozen memory index text for system prompt injection.
    """

    def __init__(self, memory_dir: Optional[Path] = None) -> None:
        """Initialize PersistentMemory.

        Args:
            memory_dir: Override memory directory (default: ~/.agentnodes/memory/).
        """
        self._dir = memory_dir or MEMORY_BASE
        self._dir.mkdir(parents=True, exist_ok=True)
        self._index_path = self._dir / "MEMORY.md"
        self._snapshot: str = ""
        self._load_snapshot()

    def _load_snapshot(self) -> None:
        """Load index as frozen snapshot. Called once at init."""
        if self._index_path.exists():
            try:
                text = self._index_path.read_text(encoding="utf-8")
                lines = text.split("\n")[:MAX_INDEX_LINES]
                self._snapshot = "\n".join(lines)
            except OSError:
                self._snapshot = ""

    @property
    def snapshot(self) -> str:
        """Frozen memory index for system prompt injection."""
        return self._snapshot

    def _scan_entries(self) -> List[MemoryEntry]:
        """Scan all .md files (except MEMORY.md) and parse frontmatter.

        Returns:
            List of parsed memory entries.
        """
        entries: List[MemoryEntry] = []
        for path in sorted(self._dir.glob("*.md")):
            if path.name == "MEMORY.md":
                continue
            try:
                text = path.read_text(encoding="utf-8")
            except OSError:
                continue
            meta, body = _parse_frontmatter(text)
            entries.append(MemoryEntry(
                path=path,
                title=_coerce_str(meta.get("name"), default=path.stem),
                description=_coerce_str(meta.get("description")),
                memory_type=_coerce_str(meta.get("type"), default="project"),
                body=body[:MAX_ENTRY_CHARS],
                modified_at=path.stat().st_mtime,
                scope=_read_scope(meta.get("scope")),
                expires_at=_read_expires_at(meta.get("expires_at"), path.name),
                negation=_read_negation(meta.get("negation"), path.name),
            ))
        return entries

    def list_entries(self) -> List[MemoryEntry]:
        """Return all persisted memory entries, filename-sorted."""
        return self._scan_entries()

    def find(self, name: str) -> Optional[MemoryEntry]:
        """Resolve a memory by exact title, then by on-disk filename stem.

        Stem fallback accepts both the full ``{type}_{slug}`` form and the
        bare ``slug`` suffix so users can paste either form from the index.
        """
        needle = name.strip()
        if not needle:
            return None
        entries = self._scan_entries()
        for entry in entries:
            if entry.title == needle:
                return entry
        for entry in entries:
            stem = entry.path.stem
            if stem == needle or stem.endswith(f"_{needle}"):
                return entry
        return None

    def remove_entry(self, entry: MemoryEntry) -> bool:
        """Delete a resolved entry without re-scanning to find it again."""
        try:
            entry.path.unlink(missing_ok=True)
        except OSError as exc:
            logger.warning("Failed to remove memory entry %s: %s", entry.path, exc)
            return False
        self._rebuild_index()
        return True

    def find_relevant(self, query: str, max_results: int = MAX_RESULTS) -> List[MemoryEntry]:
        """Search across all memory entries using semantic or keyword matching.

        Tries embedding-based semantic search first (if sentence-transformers
        is installed). Falls back to token-overlap keyword matching.

        Semantic hits must clear ``SEMANTIC_MIN_SIMILARITY``; unrelated
        entries are dropped rather than ranked last. When that gate empties
        the semantic result set, the keyword path is used — a semantic path
        that finds nothing relevant must not shadow the keyword hits.

        Scoring (keyword): metadata_hits * 2.0 + body_hits * 1.0, with recency boost.
        Scoring (semantic): cosine similarity * recency boost.

        Args:
            query: Search query.
            max_results: Maximum entries to return.

        Returns:
            Top-scoring memory entries.
        """

        entries = self._scan_entries()
        if not entries:
            return []

        # Try semantic search first. Entries below SEMANTIC_MIN_SIMILARITY are
        # dropped inside _find_semantic, so an empty result here means
        # "nothing semantically relevant" — not "semantic search
        # unavailable". Either way the keyword path below takes over.
        semantic_results = self._find_semantic(query, entries, max_results)
        if semantic_results:
            return semantic_results

        # Fallback: token-overlap keyword search
        return self._find_keyword(query, entries, max_results)

    def _find_semantic(
        self, query: str, entries: List[MemoryEntry], max_results: int,
    ) -> List[MemoryEntry]:
        """Embedding-based semantic search. Returns [] if unavailable.

        Entries whose cosine similarity does not clear
        ``SEMANTIC_MIN_SIMILARITY`` are dropped: an unrelated entry must not
        be recalled just because it was written recently, and must not take
        up a result slot that a keyword-path hit needs.

        Returns [] when the search is unavailable *or* when nothing clears
        the similarity gate — the caller then falls back to keyword search.
        """
        try:
            import numpy as np
            from sentence_transformers import SentenceTransformer
        except ImportError:
            return []

        try:
            # Lazy-load model (cached across calls)
            if not hasattr(self, "_embedding_model"):
                self._embedding_model = SentenceTransformer("all-MiniLM-L6-v2")
                self._embedding_cache: dict[tuple[str, str], list[float]] = {}

            model = self._embedding_model

            # Encode query
            query_vec = model.encode(query, normalize_embeddings=True)

            # Encode entries (with cache)
            import time as _time
            now = _time.time()
            scored: list[tuple[float, MemoryEntry]] = []

            for entry in entries:
                # Cache key = (path, content fingerprint). The path alone is
                # not enough: add() rewrites the same file when an entry is
                # updated, so a path-only key keeps serving the vector of the
                # previous body and ranks the entry by content it no longer
                # has. The fingerprint is a hash of the exact text handed to
                # encode(), so it changes precisely when the cached vector
                # would no longer match its input.
                text = f"{entry.title} {entry.description} {entry.body[:500]}"
                fingerprint = hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]
                path_key = str(entry.path)
                cache_key = (path_key, fingerprint)
                # Drop vectors cached for a previous revision of this entry,
                # so rewriting an entry cannot grow the cache without bound.
                for stale_key in [
                    key for key in self._embedding_cache
                    if key[0] == path_key and key[1] != fingerprint
                ]:
                    del self._embedding_cache[stale_key]
                if cache_key not in self._embedding_cache:
                    vec = model.encode(text, normalize_embeddings=True)
                    self._embedding_cache[cache_key] = vec.tolist()
                else:
                    vec = np.array(self._embedding_cache[cache_key])

                # Cosine similarity (already normalized → dot product)
                sim = float(np.dot(query_vec, vec))

                # Minimum similarity gate: a non-positive similarity means the
                # entry is unrelated to the query. The recency boost below is
                # a positive multiplier, so such an entry could never
                # outrank a related one anyway — it is dropped instead of
                # taking up a result slot.
                if sim <= SEMANTIC_MIN_SIMILARITY:
                    continue

                # Recency boost
                days_since = (now - entry.modified_at) / 86400
                recency = 1.0 / (1 + days_since / 7)
                score = sim * recency
                scored.append((score, entry))

            scored.sort(key=lambda x: -x[0])
            return [entry for _, entry in scored[:max_results]]

        except Exception as exc:  # noqa: BLE001  语义检索失败记 debug 回退关键词检索：向量后端不可用不阻断检索
            logger.debug("semantic search failed, falling back to keyword: %s", exc)
            return []

    def _find_keyword(
        self, query: str, entries: List[MemoryEntry], max_results: int,
    ) -> List[MemoryEntry]:
        """Token-overlap keyword search with recency boost."""
        import time

        query_tokens = _tokenize(query)
        if not query_tokens:
            return []

        now = time.time()
        scored: list[tuple[float, MemoryEntry]] = []
        for entry in entries:
            meta_tokens = _tokenize(f"{entry.title} {entry.description}")
            body_tokens = _tokenize(entry.body)
            token_score = len(query_tokens & meta_tokens) * METADATA_WEIGHT + len(query_tokens & body_tokens)
            if token_score > 0:
                days_since = (now - entry.modified_at) / 86400
                recency_score = 1.0 / (1 + days_since / 7)
                score = token_score * recency_score
                scored.append((score, entry))

        scored.sort(key=lambda x: (-x[0], -x[1].modified_at))
        return [entry for _, entry in scored[:max_results]]

    def format_context_for_prompt(self, query: str, max_results: int = 3) -> str:
        """Format recalled memories for prompt injection.

        Returns:
            <recalled-memories> block or empty string.
        """
        entries = self.find_relevant(query, max_results)
        if not entries:
            return ""
        lines = ["<recalled-memories>"]
        for e in entries:
            lines.append(f"- [{e.title}]({e.path.name}) — {e.description}")
        lines.append("</recalled-memories>")
        return "\n".join(lines)

    def add(self, name: str, content: str, memory_type: str = "project",
            description: str = "", scope: str = "",
            expires_at: Optional[float] = None, negation: bool = False) -> Path:
        """Save a new memory entry and update the index.

        Args:
            name: Memory name (used as filename slug). Empty or whitespace-
                only names are rejected.
            content: Memory body text. C0/C1 control bytes (other than
                ``\n`` and ``\t``) are stripped; the body is truncated to
                ``MAX_ENTRY_CHARS`` with a visible marker.
            memory_type: One of user/feedback/project/reference.
            description: One-line description for retrieval scoring.
            scope: Free-form applicability label; an empty scope means the
                entry is global (visible to every query).
            expires_at: Expiry instant in epoch seconds (UTC). None means
                the entry never expires. ISO-8601 strings are accepted and
                normalized to epoch seconds.
            negation: True when the entry states a negative constraint
                ("do not do this"). This batch only carries the flag — the
                recall side does not prioritize negative entries yet.

        Returns:
            Path to the created memory file.

        Raises:
            ValueError: If `name` is empty or whitespace-only, or if
                `expires_at` / `negation` cannot be interpreted.
        """
        # Reject empty / whitespace-only names so they cannot all collapse
        # to the same `{type}_.md` filename and silently overwrite each
        # other (issue #110).
        stripped_name = name.strip()
        if not stripped_name:
            raise ValueError("memory name must not be empty or whitespace-only")

        if memory_type not in MEMORY_TYPES:
            allowed = ", ".join(MEMORY_TYPES)
            raise ValueError(f"memory_type must be one of: {allowed}")

        # Write dedup: check if content hash already exists
        content_hash = hashlib.sha256(content.encode("utf-8")).hexdigest()[:12]
        for entry in self._scan_entries():
            if entry.body.startswith(f"[hash:{content_hash}]"):
                return entry.path  # Already exists, skip write

        # Preserve non-Latin script characters in the slug — collapsing
        # them all to ``_`` caused two same-length non-Latin names to share a
        # filename and silently overwrite each other (PR #95 + #104).
        slug = _SLUG_DISALLOWED_RE.sub("_", stripped_name.lower())[:60]

        # If the slug normalized to all underscores (emoji-only, punctuation-
        # only, etc.) the on-disk filename would still collide between any
        # two such names. Append a short deterministic hash so distinct
        # inputs produce distinct files (issue #110).
        if slug.strip("_") == "":
            digest = hashlib.sha256(stripped_name.encode("utf-8")).hexdigest()[:6]
            slug = f"{slug}_{digest}" if slug else digest

        filename = f"{memory_type}_{slug}.md"
        path = self._dir / filename

        safe_name = stripped_name.replace("\n", " ").replace("\r", " ")
        safe_desc = (description or stripped_name).replace("\n", " ").replace("\r", " ")
        safe_scope = _strip_quotes(str(scope).strip()).replace("\n", " ").replace("\r", " ")

        # Labels are validated before they reach the file: an unusable value
        # is a caller bug and must not be written as a broken label.
        try:
            expires_seconds = _parse_expires_at(expires_at)
        except ValueError as exc:
            raise ValueError(f"invalid expires_at: {exc}") from None
        if negation is None:
            negation_flag = False
        else:
            negation_flag = _parse_bool(negation)
            if negation_flag is None:
                raise ValueError(f"invalid negation value: {negation!r} (expected true/false)")

        # Strip control bytes (#108) before truncation (#109) so the marker
        # is computed against the user-visible content length.
        clean_content = _truncate_body(_sanitize_body(content))

        expires_text = "" if expires_seconds is None else repr(expires_seconds)
        scope_line = f"scope: {safe_scope}".rstrip()
        expires_line = f"expires_at: {expires_text}".rstrip()
        negation_line = f"negation: {'true' if negation_flag else 'false'}"
        frontmatter = (
            "---\n"
            f"name: {safe_name}\n"
            f"description: {safe_desc}\n"
            f"type: {memory_type}\n"
            f"hash: {content_hash}\n"
            f"{scope_line}\n"
            f"{expires_line}\n"
            f"{negation_line}\n"
            "---\n\n"
            f"[hash:{content_hash}]\n"
            f"{clean_content}"
        )
        path.write_text(frontmatter, encoding="utf-8")
        self._update_index(stripped_name, filename, description or stripped_name)
        return path

    def remove(self, name: str) -> bool:
        """Remove a memory entry by name.

        Args:
            name: Memory name to remove.

        Returns:
            True if found and removed.
        """
        for entry in self._scan_entries():
            if entry.title == name:
                entry.path.unlink(missing_ok=True)
                self._rebuild_index()
                return True
        return False

    def _update_index(self, title: str, filename: str, description: str) -> None:
        """Append or update an entry in MEMORY.md."""
        new_line = f"- [{title}]({filename}) — {description}"

        if self._index_path.exists():
            lines = self._index_path.read_text(encoding="utf-8").split("\n")
            updated = False
            for i, line in enumerate(lines):
                if f"[{title}]" in line:
                    lines[i] = new_line
                    updated = True
                    break
            if not updated:
                lines.append(new_line)
            text = "\n".join(lines[:MAX_INDEX_LINES])
        else:
            text = new_line

        self._index_path.write_text(text, encoding="utf-8")

    def _rebuild_index(self) -> None:
        """Rebuild MEMORY.md from all existing entry files."""
        entries = self._scan_entries()
        lines = [f"- [{e.title}]({e.path.name}) — {e.description}" for e in entries]
        self._index_path.write_text("\n".join(lines[:MAX_INDEX_LINES]), encoding="utf-8")

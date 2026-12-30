"""Shared token estimation (chars→token approximation).

Previously duplicated verbatim in core/agent/context.py
(``estimate_tokens``) and core/agent/compact.py (``_estimate_tokens``).
"""

from __future__ import annotations

import json
import re
from typing import Any

CHARS_PER_TOKEN = 3.0
IMAGE_TOKENS_ESTIMATE = 256


def content_text_and_image_count(content: Any) -> tuple[str, int]:
    """Extract text and image count without treating data URLs as text."""
    if isinstance(content, str):
        return content, 0
    if not isinstance(content, list):
        return "", 0
    text = []
    image_count = 0
    for part in content:
        if not isinstance(part, dict):
            continue
        if part.get("type") == "text" and isinstance(part.get("text"), str):
            text.append(part["text"])
        elif part.get("type") == "image_url":
            image_count += 1
    return "".join(text), image_count


def estimate_tokens(
    messages: list[dict[str, Any]],
    chars_per_token: float = CHARS_PER_TOKEN,
) -> int:
    """Rough token count for a list of messages.

    Counts:
    - string content length
    - tool_calls function arguments JSON
    - a fixed 100-char overhead per tool-role message

    Args:
        messages: List of {"role", "content", "tool_calls", ...} dicts.
        chars_per_token: chars per token divisor.

    Returns:
        Estimated token count (at least 1).
    """
    total_chars = 0
    total_images = 0
    for msg in messages:
        text, images = content_text_and_image_count(msg.get("content"))
        total_chars += len(text)
        total_images += images
        for tc in msg.get("tool_calls") or []:
            if isinstance(tc, dict):
                fn = tc.get("function") or {}
                total_chars += len(json.dumps(fn.get("arguments", "")))
        if msg.get("role") == "tool":
            total_chars += 100  # overhead for role
    return max(1, int(total_chars / chars_per_token) + total_images * IMAGE_TOKENS_ESTIMATE)


def estimate_tokens_text(text: str, chars_per_token: float = CHARS_PER_TOKEN) -> int:
    """Rough token count for a plain string (at least 1)."""
    return max(1, int(len(text) / chars_per_token))


# ── Class-aware estimate (2026-12-29 truncation-occupancy rework) ─────────
# Public empirical baseline for common BPE vocabularies (OpenAI tokenizer
# guidance / community measurements): Latin/ASCII prose averages ~4 chars per
# token (0.25 token/char), while CJK ideographs/kana/hangul average ~1 token
# per character (0.67–1.0 token/char depending on vocabulary). A single
# chars/3 density over-counts English by ~33% and under-counts Chinese by ~3x.
# These are planning numbers, NOT a real tokenizer: the public estimate_tokens
# keeps chars/3 for trigger/metrics compatibility; this class-aware variant is
# used where mixed-language composition matters (post-truncation occupancy).
WEIGHTED_CJK_TOKENS_PER_CHAR = 1.0
WEIGHTED_OTHER_TOKENS_PER_CHAR = 0.25


def is_cjk_char(ch: str) -> bool:
    """CJK ideographs/kana/hangul and CJK/fullwidth punctuation (dense in BPE)."""
    cp = ord(ch)
    return (
        0x4E00 <= cp <= 0x9FFF       # CJK Unified Ideographs
        or 0x3400 <= cp <= 0x4DBF    # Extension A
        or 0x20000 <= cp <= 0x2FA1F  # Extensions B–F
        or 0x3040 <= cp <= 0x30FF    # Hiragana + Katakana
        or 0xAC00 <= cp <= 0xD7AF    # Hangul syllables
        or 0x1100 <= cp <= 0x11FF    # Hangul Jamo
        or 0x3000 <= cp <= 0x303F    # CJK punctuation
        or 0xFF00 <= cp <= 0xFFEF    # Fullwidth forms
    )


#: CJK range regex (same set as is_cjk_char). Counting through re runs in C
#: and avoids a Python per-character loop on multi-megabyte tool results.
_CJK_CLASS_RE = re.compile(
    r"[\u1100-\u11ff\u3000-\u303f\u3040-\u30ff\u3400-\u4dbf"
    r"\u4e00-\u9fff\uac00-\ud7af\uff00-\uffef\U00020000-\U0002fa1f]"
)


def cjk_char_count(text: str) -> int:
    """Count CJK/dense chars (C-level regex; keeps non-CJK length)."""
    if not text:
        return 0
    return len(text) - len(_CJK_CLASS_RE.sub("", text))


def estimate_tokens_weighted_text(text: str) -> float:
    """Class-aware token estimate for a plain string (float, not rounded)."""
    cjk = cjk_char_count(text)
    other = len(text) - cjk
    return cjk * WEIGHTED_CJK_TOKENS_PER_CHAR + other * WEIGHTED_OTHER_TOKENS_PER_CHAR


def estimate_tokens_weighted_message(msg: dict[str, Any]) -> float:
    """Class-aware weighted tokens for one message (float, incremental-friendly)."""
    text, images = content_text_and_image_count(msg.get("content"))
    total = estimate_tokens_weighted_text(text)
    total += images * IMAGE_TOKENS_ESTIMATE
    for tc in msg.get("tool_calls") or []:
        if isinstance(tc, dict):
            fn = tc.get("function") or {}
            blob = json.dumps(fn.get("arguments", ""), ensure_ascii=False)
            total += estimate_tokens_weighted_text(blob)
    if msg.get("role") == "tool":
        total += 100 * WEIGHTED_OTHER_TOKENS_PER_CHAR
    return total


def estimate_tokens_weighted(messages: list[dict[str, Any]]) -> int:
    """Class-aware message estimate: CJK 1 token/char, other 0.25 token/char.

    Same message fields as ``estimate_tokens`` (content text, tool_calls
    arguments JSON, 100-char tool-role overhead, image estimate) but splits
    characters by class. Arguments are serialised with ``ensure_ascii=False``
    so CJK argument text keeps its real character class.
    """
    total = sum(estimate_tokens_weighted_message(msg) for msg in messages)
    return max(1, int(total))

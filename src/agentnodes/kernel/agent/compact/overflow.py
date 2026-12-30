"""Overflow fallback: truncate oversized tool results for the LLM copy.

Triggered only after L4 compaction made no progress while still over the
trigger line. Original message objects / stored copies are never modified by
this step; the LLM-facing copy is replaced with path + preview + note.
The spilled file holds the text available to this step (it may itself be an
upstream-truncated or summarized copy — never call it a guaranteed full
original). Tool call pairing (role='tool' + tool_call_id) is preserved.

Occupancy accounting (2026-12-29 rework):
- Reported post-truncation occupancy uses a class-aware estimator
  (CJK ~1 token/char vs ASCII/Latin ~0.25 token/char) scaled from the
  measured before-occupancy: after ≈ before × weighted(after)/weighted(before).
- Releasing the turn is gated by a conservative upper bound UNDER STATED
  DENSITY ASSUMPTIONS (a density-assumption bound, not a guarantee for every
  real tokenizer). For measured baselines the bound credits removed text only
  with a lower density (CJK >= 0.5 token/char, other >= 0.2 token/char) and
  charges the added placeholder with a pessimistic upper density (CJK <= 2.0,
  other <= 1.0, image <= 4096). Long whitespace / repeated-character runs are
  credited as only a few tokens (see _GATE_RUN_*), because real BPE tokenizers
  merge such runs; this removes the previous low-density over-credit.
- With no fresh measurement, the fallback baseline is the class-aware weighted
  estimate multiplied by a documented safety factor (1.5, overridable via
  fallback_safety_factor) instead of a whole-table 1-token-per-char figure.
"""
from __future__ import annotations

import hashlib
import json
import logging
import math
import os
import re
import shutil
import stat
import time
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any, Callable

from agentnodes.foundation.utils.token_utils import (
    cjk_char_count,
    content_text_and_image_count,
    estimate_tokens,
    estimate_tokens_weighted,
    estimate_tokens_weighted_message,
    is_cjk_char,
)

logger = logging.getLogger(__name__)

OVERFLOW_TOOL_RESULT_MAX_CHARS = 4_000
OVERFLOW_TOOL_RESULT_PREVIEW_CHARS = 1_000
OVERFLOW_TRUNCATED_MARKER = "[工具结果已截断以适配上下文]"
_TRUNCATED_MARKER = OVERFLOW_TRUNCATED_MARKER

# Density assumptions for the conservative release gate (heuristic values
# from public BPE experience; a conservative bound under these assumptions,
# not a guaranteed bound for every tokenizer). Latin/English prose averages
# ~4 chars/token (0.25 token/char), some vocabularies compress to ~5 chars/
# token -> lower bound 0.2; CJK averages 1-2 chars/token -> lower bound 0.5
# (2 chars/token). Added placeholder text is charged pessimistically: 2.0
# token/CJK char (rare ideographs / byte fallback) and 1.0 token/other char
# (worst-case ~1 token per character).
_GATE_LB_CJK = 0.5
_GATE_LB_OTHER = 0.2
_GATE_UB_CJK = 2.0
_GATE_UB_OTHER = 1.0
#: Image inputs are not char-based; keep a pessimistic per-image ceiling.
_GATE_UB_IMAGE_TOKENS = 4096

# Run handling for removed text. Public measurements show long whitespace /
# repeated-character runs tokenize at roughly 0.05-0.125 token/char (8-20
# chars per token) on common BPE vocabularies. To avoid over-crediting savings
# for such low-density content, a run of >= 8 chars is credited as at most one
# token per _GATE_RUN_MAX_CHARS_PER_TOKEN = 64 chars (~0.016 token/char, far
# below the observed densities). Runs shorter than 8 chars are normal text.
_GATE_RUN_MIN_CHARS = 8
_GATE_RUN_MAX_CHARS_PER_TOKEN = 64
_RUN_RE = re.compile(r"\s{8,}|(.)\1{7,}", re.DOTALL)

#: Default retention (days) for spilled tool-result files (code fallback for
#: CompactConfig.tool_result_retention_days when no config is available).
DEFAULT_TOOL_RESULT_RETENTION_DAYS = 7
#: Spill file naming: <safe tool_call_id>-<sha256[:16]>.txt
_SPILL_FILE_RE = re.compile(r"^[A-Za-z0-9_.-]{1,80}-[0-9a-f]{16}\.txt$")

#: Fallback baseline safety factor when no fresh provider measurement exists.
#: Central weighted densities (CJK 1.0, other 0.25 token/char) are calibrated
#: on prose; code/JSON/punctuation-heavy or dense-CJK content can run ~1.3-1.5x
#: denser, so multiply the whole-list weighted estimate by 1.5 before comparing
#: with the threshold (higher bound -> more likely to stop). Override per call
#: via the fallback_safety_factor argument.
OVERFLOW_FALLBACK_SAFETY_FACTOR = 1.5


@dataclass
class TruncatedToolResult:
    tool_call_id: str
    path: str
    chars_before: int
    chars_after: int


@dataclass
class OverflowTruncation:
    messages: list[dict[str, Any]]
    truncated: list[TruncatedToolResult] = field(default_factory=list)
    tokens_before: int = 0
    #: Class-aware ratio estimate (reported / displayed occupancy).
    tokens_after: int = 0
    #: Conservative upper bound under density assumptions (release gate value).
    tokens_after_upper: int = 0


def _safe_name(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_.-]", "_", value)[:80]
    return cleaned or "tool"


def tool_results_root() -> Path:
    from agentnodes.foundation.config.paths import PathsConfig

    return PathsConfig.current().data_dir() / "tool-results"


def session_dir_name(session_id: str) -> str:
    """Map a session_id to a single safe directory name (injective).

    The name is `<readable-prefix>-<sha256[:32]>`; the hash of the raw
    session_id guarantees different ids (including `.`, `..`, separators,
    replaced characters, whitespace and over-long values) never collide and
    the result is always a single plain path component.
    """
    digest = hashlib.sha256(session_id.encode("utf-8")).hexdigest()[:32]
    prefix = re.sub(r"[^A-Za-z0-9_-]", "_", session_id)[:24].strip("_") or "s"
    return f"{prefix}-{digest}"


def default_spill_dir(session_id: str | None) -> Path:
    base = tool_results_root()
    if session_id is None:
        return base / "anonymous"
    return base / session_dir_name(session_id)


def _is_link_or_reparse(path: Path) -> bool:
    """True when path itself is a symlink / Windows reparse point (junction)."""
    try:
        st = os.lstat(path)
    except OSError:
        return False
    if stat.S_ISLNK(st.st_mode):
        return True
    attrs = getattr(st, "st_file_attributes", 0)
    return bool(attrs & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0))


def _resolve_retention_days(retention_days: int | None) -> int:
    """保留期生效值；0 或负数 = 不做过期清理（原样返回，由清理入口判 <=0 跳过）。"""
    if retention_days is None:
        try:
            from agentnodes.foundation.compact_config import CompactConfig

            retention_days = CompactConfig().tool_result_retention_days
        except Exception:  # noqa: BLE001  配置不可用时回落代码默认值
            retention_days = DEFAULT_TOOL_RESULT_RETENTION_DAYS
    try:
        return int(retention_days)
    except (TypeError, ValueError):
        return DEFAULT_TOOL_RESULT_RETENTION_DAYS


def _prune_spill_dir(session_dir: Path, cutoff: float) -> int:
    removed = 0
    try:
        entries = list(session_dir.iterdir())
    except OSError:
        return 0
    for path in entries:
        try:
            if not path.is_file() or not _SPILL_FILE_RE.fullmatch(path.name):
                continue
            if path.stat().st_mtime < cutoff:
                path.unlink()
                removed += 1
        except OSError:
            continue
    if removed:
        try:
            if not any(session_dir.iterdir()):
                session_dir.rmdir()
        except OSError:
            pass
    return removed


def prune_expired_tool_results(
    *,
    root: Path | None = None,
    retention_days: int | None = None,
    now: float | None = None,
) -> int:
    """删除落盘根目录下超过保留期的工具结果文件（按 mtime；best-effort）。

    只处理命名为 `<safe>-<16hex>.txt` 的落盘文件，不碰其他文件；不跟随
    符号链接/重解析点目录；仅清理因本次删除而变空的会话目录。返回删除数。
    """
    days = _resolve_retention_days(retention_days)
    if days <= 0:
        return 0
    base = root if root is not None else tool_results_root()
    cutoff = (time.time() if now is None else float(now)) - days * 86400.0
    removed = 0
    try:
        if not base.is_dir() or _is_link_or_reparse(base):
            return 0
        for session_dir in base.iterdir():
            if not session_dir.is_dir() or _is_link_or_reparse(session_dir):
                continue
            removed += _prune_spill_dir(session_dir, cutoff)
    except Exception:  # noqa: BLE001  过期清理失败不影响落盘/读取
        logger.debug("prune tool results failed", exc_info=True)
    return removed


def prune_expired_session_tool_results(
    session_id: str | None,
    *,
    retention_days: int | None = None,
    now: float | None = None,
) -> int:
    """清理单个会话落盘目录里的过期文件（不依赖新落盘；best-effort）。

    在 run 开始时调用，保证 7 天保留期即使不再产生新落盘也成立。
    只删落盘命名规则的文件，不跟随链接/重解析点目录。
    """
    if session_id is None:
        return 0
    days = _resolve_retention_days(retention_days)
    if days <= 0:
        return 0
    cutoff = (time.time() if now is None else float(now)) - days * 86400.0
    try:
        session_dir = default_spill_dir(session_id)
        root = tool_results_root()
        if not session_dir.is_dir() or _is_link_or_reparse(session_dir):
            return 0
        if session_dir.resolve().parent != root.resolve():
            return 0
        return _prune_spill_dir(session_dir, cutoff)
    except Exception:  # noqa: BLE001  过期清理失败不影响本次 run
        logger.debug("prune session tool results failed", exc_info=True)
        return 0


def spill_tool_result(
    content: str,
    *,
    session_id: str | None,
    tool_call_id: str,
    spill_dir: Path | None = None,
    retention_days: int | None = None,
) -> Path | None:
    """Write the given tool-result text to a sidecar file. Best-effort.

    落盘内容就是调用方本次处理拿到的文本（可能本身已是上游截断/摘要后的
    副本，不承诺等同最早原文）。写入成功后顺带清理根目录下过期落盘文件。
    """
    try:
        target_dir = spill_dir or default_spill_dir(session_id)
        if _is_link_or_reparse(target_dir):
            logger.debug("tool-result spill dir is a link/reparse point; refusing")
            return None
        target_dir.mkdir(parents=True, exist_ok=True)
        if _is_link_or_reparse(target_dir):
            return None
        digest = hashlib.sha256(content.encode("utf-8")).hexdigest()[:16]
        path = target_dir / f"{_safe_name(tool_call_id)}-{digest}.txt"
        path.write_text(content, encoding="utf-8")
    except Exception:  # noqa: BLE001  落盘失败由调用方如实说明（不声称有落盘文件）
        logger.debug("tool-result spill failed", exc_info=True)
        return None
    try:
        days = _resolve_retention_days(retention_days)
        if days > 0:
            prune_expired_tool_results(
                root=target_dir.parent, retention_days=days,
            )
    except Exception:  # noqa: BLE001  过期清理失败不影响本次落盘结果
        logger.debug("tool-result prune failed", exc_info=True)
    return path


def delete_session_tool_results(session_id: str | None) -> bool:
    """删除指定会话的落盘目录（会话删除钩子；best-effort、幂等）。

    只删除 tool-results 根目录下按单射映射得到的单层会话目录；拒绝链接/
    重解析点与非直接子目录，避免误删或逃逸删除外部目录。
    """
    if not session_id:
        return False
    target = default_spill_dir(session_id)
    root = tool_results_root()
    try:
        if not target.exists():
            return False
        if _is_link_or_reparse(target):
            return False
        resolved = target.resolve()
        root_resolved = root.resolve()
        if resolved == root_resolved or resolved.parent != root_resolved:
            return False
        # 会话落盘目录只直接包含落盘文件；含子目录说明指向了根/非会话目录。
        if any(child.is_dir() for child in resolved.iterdir()):
            return False
        shutil.rmtree(resolved)
        return True
    except Exception:  # noqa: BLE001  会话落盘目录清理失败不阻断会话删除流程
        logger.debug("delete session tool results failed", exc_info=True)
        return False


def resolve_session_tool_result_path(
    session_id: str | None, rel_path: str,
) -> Path:
    """校验并解析本会话落盘目录内的相对路径；越界/绝对路径一律拒绝。

    拒绝：绝对路径、UNC（\\\\host\\share 或 //host）、盘符、`~`、`..`、
    NUL 与任何解析后跳出会话落盘目录的目标（含符号链接）。
    """
    if not session_id:
        raise ValueError("missing session context")
    if not isinstance(rel_path, str):
        raise ValueError("path must be a string")
    raw = rel_path.strip()
    if not raw:
        raise ValueError("path is empty")
    if "\x00" in raw:
        raise ValueError("path contains NUL")
    if raw.startswith(("/", "\\", "~")):
        raise ValueError("absolute/UNC/~ paths are not allowed")
    if PureWindowsPath(raw).is_absolute() or PureWindowsPath(raw).drive:
        raise ValueError("absolute paths / drive letters are not allowed")
    if PurePosixPath(raw).is_absolute():
        raise ValueError("absolute paths are not allowed")
    if ":" in raw:
        raise ValueError("drive letters / ':' are not allowed")
    parts = [p for p in raw.replace("\\", "/").split("/") if p not in ("", ".")]
    if not parts or any(p == ".." or p.startswith("~") for p in parts):
        raise ValueError("'..' and '~' path segments are not allowed")
    root = tool_results_root()
    session_dir = default_spill_dir(session_id)
    if _is_link_or_reparse(session_dir):
        raise ValueError("session tool-results directory must not be a link/reparse point")
    root_resolved = root.resolve()
    base = session_dir.resolve()
    if base == root_resolved or base.parent != root_resolved:
        raise ValueError(
            "session tool-results directory must be a direct child of the tool-results root"
        )
    # 逐段拒绝符号链接 / Windows 重解析点（junction 等），不只看最终 resolve。
    current = session_dir
    for part in parts:
        current = current / part
        if _is_link_or_reparse(current):
            raise ValueError("symlink/reparse points are not allowed in tool-result paths")
    candidate = current.resolve()
    if candidate == base or not candidate.is_relative_to(base):
        raise ValueError("path escapes the session tool-results directory")
    return candidate


def _placeholder(
    original: str,
    *,
    path: Path | None,
    tool_call_id: str,
    preview_chars: int,
) -> str:
    preview = original[:preview_chars]
    if path is not None:
        storage_lines = (
            f"- 落盘文件: {path}\n"
            f"- read_tool_result 路径: {path.name}\n"
        )
        storage_note = (
            "仅本次发往模型的上下文使用截断版本；落盘文件保存的是本次截断前"
            "拿到的文本（可能本身已是上游截断/摘要后的副本，不等同于最早原文），"
            "可用 read_tool_result 按会话落盘目录内相对路径读取。"
        )
    else:
        storage_lines = ""
        storage_note = (
            "仅本次发往模型的上下文使用截断版本；本次落盘失败，未写入文件"
            f"（工具调用 ID: {tool_call_id}）。"
        )
    return (
        f"{_TRUNCATED_MARKER}\n"
        f"{storage_lines}"
        f"- 工具调用 ID: {tool_call_id}（工具调用配对保持不变）\n"
        f"- 截断前文本长度: {len(original)} 字符（口径：本次处理拿到的文本长度，"
        "即预览所截取的这份文本）\n"
        f"- 预览（前 {preview_chars} 字符）:\n{preview}\n"
        f"- 说明: {storage_note}"
    )


def _lower_bound_text_tokens(text: str) -> float:
    """Lower bound under density assumptions, run-aware (see _GATE_RUN_*)."""
    if not text:
        return 0.0
    cjk_total = cjk_char_count(text)
    run_chars = 0
    run_cjk = 0
    run_tokens = 0.0
    for m in _RUN_RE.finditer(text):
        seg = m.group(0)
        n = len(seg)
        run_chars += n
        if not seg[0].isspace() and is_cjk_char(seg[0]):
            run_cjk += n
        run_tokens += math.ceil(n / _GATE_RUN_MAX_CHARS_PER_TOKEN)
    other_total = len(text) - cjk_total
    nonrun_cjk = cjk_total - run_cjk
    nonrun_other = other_total - (run_chars - run_cjk)
    return (
        nonrun_cjk * _GATE_LB_CJK
        + nonrun_other * _GATE_LB_OTHER
        + run_tokens
    )


def _upper_bound_text_tokens(text: str) -> float:
    cjk = cjk_char_count(text)
    other = len(text) - cjk
    return cjk * _GATE_UB_CJK + other * _GATE_UB_OTHER


def _upper_bound_message_tokens(msg: dict[str, Any]) -> float:
    text, images = content_text_and_image_count(msg.get("content"))
    total = _upper_bound_text_tokens(text)
    total += images * _GATE_UB_IMAGE_TOKENS
    for tc in msg.get("tool_calls") or []:
        if isinstance(tc, dict):
            fn = tc.get("function") or {}
            blob = json.dumps(fn.get("arguments", ""), ensure_ascii=False)
            total += _upper_bound_text_tokens(blob)
    if msg.get("role") == "tool":
        total += 100 * _GATE_UB_OTHER
    return total


def _fallback_bound(weighted_total: float, safety: float) -> int:
    return max(0, int(math.ceil(max(0.0, weighted_total) * safety)))


def _resolve_fallback_safety(fallback_safety_factor: float | None) -> float:
    safety = (
        OVERFLOW_FALLBACK_SAFETY_FACTOR
        if fallback_safety_factor is None
        else float(fallback_safety_factor)
    )
    if not math.isfinite(safety) or safety < 1.0:
        safety = OVERFLOW_FALLBACK_SAFETY_FACTOR
    return safety


def current_gate_upper(
    messages: list[dict[str, Any]],
    *,
    occupancy_tokens: int | None = None,
    measured_prefix: tuple[int, int] | None = None,
    fallback_safety_factor: float | None = None,
) -> int:
    """Conservative upper bound for the current messages (same gate baseline)."""
    mode, prefix_tokens, prefix_count, _effective_before, safety, _weighted = (
        _resolve_baseline(messages, occupancy_tokens, measured_prefix, fallback_safety_factor)
    )
    if mode == "fallback":
        weighted_total = sum(estimate_tokens_weighted_message(m) for m in messages)
        return _fallback_bound(weighted_total, safety)
    delta_upper = sum(_upper_bound_message_tokens(m) for m in messages[prefix_count:])
    return _gate_upper(mode, prefix_tokens, 0.0, delta_upper, 0.0, safety)


def conservative_gate_after_tool_summaries(
    *,
    previous_upper: int,
    removed_texts: list[str],
    added_texts: list[str],
    new_messages: list[dict[str, Any]],
    gate_mode: str = "measured",
    fallback_safety_factor: float | None = None,
) -> int:
    """Conservative upper bound after replacing tool-result contents with summaries.

    Same density assumptions as truncation: measured baselines subtract a
    run-aware lower bound for the removed tool texts and add a pessimistic
    upper bound for the added summary texts; the fallback baseline recomputes
    the weighted estimate x safety factor on the new list.
    """
    if gate_mode == "fallback":
        safety = _resolve_fallback_safety(fallback_safety_factor)
        weighted = sum(estimate_tokens_weighted_message(m) for m in new_messages)
        return _fallback_bound(weighted, safety)
    removed_lb = sum(_lower_bound_text_tokens(t) for t in removed_texts)
    added_ub = sum(_upper_bound_text_tokens(t) for t in added_texts)
    return (
        max(0, int(previous_upper) - int(math.floor(removed_lb)))
        + int(math.ceil(added_ub))
    )


def _gate_upper(
    mode: str,
    prefix_tokens: int,
    saved_lb_prefix: float,
    delta_upper: float,
    weighted_total: float,
    safety: float,
) -> int:
    if mode == "fallback":
        return _fallback_bound(weighted_total, safety)
    prefix_upper = max(0, prefix_tokens - int(math.floor(saved_lb_prefix)))
    return prefix_upper + int(math.ceil(delta_upper))


def _resolve_baseline(
    messages: list[dict[str, Any]],
    occupancy_tokens: int | None,
    measured_prefix: tuple[int, int] | None,
    fallback_safety_factor: float | None,
) -> tuple[str, int, int, int, float, int]:
    weighted_before = estimate_tokens_weighted(messages)
    if measured_prefix is not None:
        prefix_tokens = max(0, int(measured_prefix[0]))
        prefix_count = max(0, min(int(measured_prefix[1]), len(messages)))
        effective_before = prefix_tokens + estimate_tokens(messages[prefix_count:])
        return "prefix", prefix_tokens, prefix_count, effective_before, 1.0, weighted_before
    if occupancy_tokens is not None and int(occupancy_tokens) > 0:
        measured = int(occupancy_tokens)
        return "whole", measured, len(messages), measured, 1.0, weighted_before
    safety = _resolve_fallback_safety(fallback_safety_factor)
    return "fallback", 0, 0, weighted_before, safety, weighted_before


def _account_truncation(
    mode: str,
    idx: int,
    prefix_count: int,
    old_msg: dict[str, Any],
    new_msg: dict[str, Any],
    original: str,
    placeholder: str,
    weighted_total: float,
    saved_lb_prefix: float,
    delta_upper: float,
) -> tuple[float, float, float]:
    if mode == "fallback":
        weighted_total += (
            estimate_tokens_weighted_message(new_msg)
            - estimate_tokens_weighted_message(old_msg)
        )
        return weighted_total, saved_lb_prefix, delta_upper
    msg_lb = max(
        0.0,
        _lower_bound_text_tokens(original) - _upper_bound_text_tokens(placeholder),
    )
    if mode == "whole" or idx < prefix_count:
        saved_lb_prefix += msg_lb
    else:
        delta_upper += (
            _upper_bound_message_tokens(new_msg)
            - _upper_bound_message_tokens(old_msg)
        )
    return weighted_total, saved_lb_prefix, delta_upper


def truncate_overflow_tool_results(
    messages: list[dict[str, Any]],
    *,
    threshold_tokens: int,
    occupancy_tokens: int | None = None,
    measured_prefix: tuple[int, int] | None = None,
    fallback_safety_factor: float | None = None,
    session_id: str | None = None,
    max_chars: int = OVERFLOW_TOOL_RESULT_MAX_CHARS,
    preview_chars: int = OVERFLOW_TOOL_RESULT_PREVIEW_CHARS,
    spill_dir: Path | None = None,
    retention_days: int | None = None,
    spiller: Callable[..., Path | None] | None = None,
) -> OverflowTruncation:
    """Truncate the largest oversized tool results until the conservative gate is safe.

    Baseline modes:
    - measured_prefix=(tokens, msg_count): provider prompt_tokens measured for
      messages[:msg_count]; trailing messages are bounded pessimistically.
    - occupancy_tokens: whole-list measured occupancy (caller contract).
    - neither: class-aware weighted estimate x fallback safety factor (default
      1.5, overridable via fallback_safety_factor).

    The loop keeps truncating while the conservative upper bound is >= threshold.
    Reported tokens_after is the class-aware estimate; callers must gate on
    tokens_after_upper < threshold.
    """
    mode, prefix_tokens, prefix_count, effective_before, safety, weighted_before = (
        _resolve_baseline(messages, occupancy_tokens, measured_prefix, fallback_safety_factor)
    )
    weighted_total = (
        sum(estimate_tokens_weighted_message(m) for m in messages)
        if mode == "fallback"
        else 0.0
    )
    result_messages = list(messages)
    truncated: list[TruncatedToolResult] = []
    saved_lb_prefix = 0.0
    delta_upper = (
        sum(_upper_bound_message_tokens(m) for m in messages[prefix_count:])
        if mode != "fallback"
        else 0.0
    )

    def upper() -> int:
        return _gate_upper(
            mode, prefix_tokens, saved_lb_prefix, delta_upper, weighted_total, safety,
        )

    if threshold_tokens > 0:
        # 入口判据与放行闸门统一口径：都看保守上界（不再用 effective_before）。
        prev_upper = upper()
        if prev_upper < threshold_tokens:
            return OverflowTruncation(
                messages=result_messages,
                truncated=truncated,
                tokens_before=effective_before,
                tokens_after=effective_before,
                tokens_after_upper=prev_upper,
            )

    candidates = sorted(
        (
            idx
            for idx, msg in enumerate(messages)
            if msg.get("role") == "tool"
            and isinstance(msg.get("content"), str)
            and len(msg["content"]) > max_chars
            and not msg["content"].startswith(_TRUNCATED_MARKER)
        ),
        key=lambda i: len(messages[i]["content"]),
        reverse=True,
    )
    spill = spiller or spill_tool_result
    for idx in candidates:
        if threshold_tokens > 0 and upper() < threshold_tokens:
            break
        msg = result_messages[idx]
        original = msg["content"]
        tool_call_id = str(msg.get("tool_call_id") or msg.get("id") or f"tool-{idx}")
        spill_kwargs: dict[str, Any] = {
            "session_id": session_id,
            "tool_call_id": tool_call_id,
            "spill_dir": spill_dir,
        }
        if retention_days is not None:
            spill_kwargs["retention_days"] = retention_days
        path = spill(original, **spill_kwargs)
        placeholder = _placeholder(
            original,
            path=path,
            tool_call_id=tool_call_id,
            preview_chars=preview_chars,
        )
        new_msg = {**msg, "content": placeholder}
        result_messages[idx] = new_msg
        weighted_total, saved_lb_prefix, delta_upper = _account_truncation(
            mode, idx, prefix_count, msg, new_msg, original, placeholder,
            weighted_total, saved_lb_prefix, delta_upper,
        )
        truncated.append(
            TruncatedToolResult(
                tool_call_id=tool_call_id,
                path=str(path) if path is not None else "",
                chars_before=len(original),
                chars_after=len(placeholder),
            )
        )

    if mode == "fallback":
        upper_value = _fallback_bound(weighted_total, safety)
        est_after = (
            max(0, int(round(max(0.0, weighted_total))))
            if truncated
            else effective_before
        )
    else:
        upper_value = upper()
        if truncated and weighted_before > 0:
            weighted_after = estimate_tokens_weighted(result_messages)
            est_after = int(effective_before * weighted_after / weighted_before)
            est_after = max(0, min(int(effective_before), est_after))
        else:
            est_after = effective_before
    return OverflowTruncation(
        messages=result_messages,
        truncated=truncated,
        tokens_before=effective_before,
        tokens_after=est_after,
        tokens_after_upper=upper_value,
    )


__all__ = [
    "DEFAULT_TOOL_RESULT_RETENTION_DAYS",
    "OVERFLOW_FALLBACK_SAFETY_FACTOR",
    "OVERFLOW_TOOL_RESULT_MAX_CHARS",
    "OVERFLOW_TOOL_RESULT_PREVIEW_CHARS",
    "OverflowTruncation",
    "TruncatedToolResult",
    "conservative_gate_after_tool_summaries",
    "current_gate_upper",
    "default_spill_dir",
    "delete_session_tool_results",
    "prune_expired_session_tool_results",
    "prune_expired_tool_results",
    "resolve_session_tool_result_path",
    "session_dir_name",
    "spill_tool_result",
    "tool_results_root",
    "truncate_overflow_tool_results",
]

"""Segmented / recursive summarization of oversized tool results.

Order in DefaultCompactionStep (2026-12-30 revised user decision):
    normal L4 summary stuck -> segmented/recursive summary of oversized tool
    results -> still over threshold -> truncate oversized tool results ->
    still over -> final stop with visible error.

Design:
- Target: tool messages whose content length exceeds
  OVERFLOW_TOOL_RESULT_MAX_CHARS (not already truncated placeholders).
- Split each oversized tool result into segments by a serialized-token budget
  (raw text chunked on line boundaries, long lines sliced); summarize each
  segment with the LLM using the structured compaction template.
- If a tool result's combined summary exceeds the summary token budget,
  recursively summarize the summary (map-reduce) until under budget, no
  progress, or bounded round/call limits (3 rounds / 24 LLM calls per attempt).
- Spill the text this step received to `<data>/tool-results/<session>/`
  (same naming as overflow truncation) and include the spilled path in the
  summary note. The spilled file is that received text, which may itself be
  an upstream-truncated copy — it is NOT guaranteed to be the earliest
  original, and notes must not claim so.
- Replace ONLY the LLM-facing tool message content with its summary + note;
  role and tool_call_id (tool pair) stay intact, stored message objects are
  never modified by this step.
- Any segment failure/empty output/limit hit rolls back the whole attempt
  (no half summaries); the caller then proceeds to truncation.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from agentnodes.foundation.utils.token_utils import CHARS_PER_TOKEN
from agentnodes.kernel.agent.compact import overflow
from agentnodes.kernel.agent.compact.core import (
    DEFAULT_SUMMARY_TEMPLATE,
    CompactConfig,
    _build_summary_prompt,
    _estimate_single_tokens,
)
from agentnodes.kernel.agent.compact.overflow import (
    OVERFLOW_TOOL_RESULT_MAX_CHARS,
    OVERFLOW_TRUNCATED_MARKER,
)

logger = logging.getLogger(__name__)

#: Raw-content token budget per segment fed to one summarization call.
#: Basis: 12k input tokens leaves room for the template in common 32k+
#: windows and keeps each call bounded; a 240k-char ASCII tool result maps to
#: ~7 segments (36k chars/segment), within the call cap below.
SEGMENTED_SEGMENT_TOKENS = 12_000
#: Max summarization rounds per tool result: round 1 maps segments; rounds
#: 2-3 recursively reduce the summaries. More rounds rarely shrink further.
SEGMENTED_MAX_ROUNDS = 3
#: Max LLM calls per segmented-compression attempt. Basis: 24 calls cover
#: ~288k input tokens in one map pass (above typical 128k-200k windows) plus
#: recursive reductions; output per call is capped by summary_output_tokens
#: (default 4096), so worst-case cost stays bounded.
SEGMENTED_MAX_LLM_CALLS = 24

_SUMMARY_SYSTEM_PROMPT = (
    "You are a concise conversation summarizer for a quant research agent."
)


@dataclass
class SegmentedToolSummaryResult:
    ok: bool
    messages: list[dict[str, Any]]
    removed_texts: list[str] = field(default_factory=list)
    added_texts: list[str] = field(default_factory=list)
    layers: list[str] = field(default_factory=list)
    rounds: int = 0
    segments: int = 0
    calls: int = 0
    stop_reason: str = "idle"
    error: str | None = None
    events: list[dict[str, Any]] = field(default_factory=list)
    #: tool ids summarized in this successful attempt (for same-run exclusion).
    tool_call_ids: list[str] = field(default_factory=list)
    #: Spilled file paths for this successful attempt ("" when spill failed).
    spilled_paths: list[str] = field(default_factory=list)


def _summary_with_spill_note(
    summary: str,
    *,
    path: Path | None,
    original_chars: int,
    tool_call_id: str,
) -> str:
    """Decorate the summary with the spilled-file path and honest wording."""
    if path is not None:
        storage = (
            f"- 落盘文件: {path}\n"
            f"- read_tool_result 路径: {path.name}\n"
            "- 落盘内容: 本次分段处理拿到的文本，可能本身已是上游截断/摘要后的副本，"
            "不等同于最早原文。"
        )
    else:
        storage = f"- 落盘: 失败，未写入文件（工具调用 ID: {tool_call_id}）。"
    return (
        f"{summary}\n\n"
        "[工具结果摘要说明] 该工具结果过长，已按段/递归摘要后替换进上下文"
        f"（工具调用 ID: {tool_call_id}）。"
        f"本次处理文本长度: {original_chars} 字符"
        "（口径：分段前拿到的这份文本，不是更早原文的长度）。\n"
        f"{storage}\n"
        "- 说明: 仅本次发往模型的上下文使用摘要版本；落盘文件不是必然的完整原文。"
    )


def _summary_max_tokens(config: Any, model_max_output_tokens: int | None) -> int:
    cap = int(getattr(config, "summary_output_tokens", 4096) or 4096)
    if model_max_output_tokens:
        cap = min(int(model_max_output_tokens), cap)
    return max(64, cap)


def _summary_budget(config: Any) -> int:
    return max(512, int(getattr(config, "summary_output_tokens", 4096) or 4096))


def _summary_text_tokens(text: str) -> int:
    return _estimate_single_tokens(text)


def _split_text_chunks(text: str, max_chars: int) -> list[str]:
    """Split text on line boundaries (long lines sliced) into bounded chunks."""
    if not text:
        return []
    if max_chars <= 0 or len(text) <= max_chars:
        return [text]
    chunks: list[str] = []
    current: list[str] = []
    current_len = 0
    for line in text.splitlines(keepends=True):
        if len(line) > max_chars:
            if current:
                chunks.append("".join(current))
                current = []
                current_len = 0
            for i in range(0, len(line), max_chars):
                chunks.append(line[i:i + max_chars])
            continue
        if current and current_len + len(line) > max_chars:
            chunks.append("".join(current))
            current = []
            current_len = 0
        current.append(line)
        current_len += len(line)
    if current:
        chunks.append("".join(current))
    return [c for c in chunks if c]


def _tool_message_id(msg: dict[str, Any], idx: int) -> str:
    return str(msg.get("tool_call_id") or msg.get("id") or f"tool-{idx}")


def _find_oversized_tool_targets(
    messages: list[dict[str, Any]],
    max_chars: int,
    exclude_tool_call_ids: set[str] | None = None,
) -> list[int]:
    excluded = exclude_tool_call_ids or set()
    return [
        idx
        for idx, msg in enumerate(messages)
        if msg.get("role") == "tool"
        and isinstance(msg.get("content"), str)
        and len(msg["content"]) > max_chars
        and not msg["content"].startswith(OVERFLOW_TRUNCATED_MARKER)
        and _tool_message_id(msg, idx) not in excluded
    ]


def _call_llm(
    llm_client: Any, prompt: str, max_tokens: int,
) -> tuple[str | None, str | None]:
    try:
        resp = llm_client.chat(
            [
                {"role": "system", "content": _SUMMARY_SYSTEM_PROMPT},
                {"role": "user", "content": prompt},
            ],
            max_tokens=max_tokens,
        )
    except Exception as exc:  # noqa: BLE001  单段摘要失败走整次回滚，不中断循环
        return None, f"{type(exc).__name__}: {exc}"
    content = getattr(resp, "content", None)
    if not isinstance(content, str) or not content.strip():
        return None, "empty summary"
    return content.strip(), None


def _summarize_chunks(
    chunks: list[str],
    *,
    llm_client: Any,
    template: str,
    max_tokens: int,
    calls: int,
    max_calls: int,
    events: list[dict[str, Any]],
    round_no: int,
    target: dict[str, Any],
) -> tuple[list[str] | None, int, str | None]:
    summaries: list[str] = []
    total = len(chunks)
    for idx, chunk in enumerate(chunks):
        if calls >= max_calls:
            return None, calls, "llm_call_limit"
        prompt = _build_summary_prompt(chunk, None, template)
        text, err = _call_llm(llm_client, prompt, max_tokens)
        calls += 1
        if text is None:
            return None, calls, (
                f"tool {target['tool_call_id']} segment {idx + 1}/{total} "
                f"summary failed: {err}"
            )
        summaries.append(text)
        events.append({
            "stage": "segment",
            "round": round_no,
            "target_index": target["index"],
            "targets": target["targets"],
            "tool_call_id": target["tool_call_id"],
            "segment_index": idx + 1,
            "total_segments": total,
            "calls": calls,
            "summary_chars": len(text),
        })
    return summaries, calls, None


def _recursive_reduce(
    combined: str,
    *,
    budget: int,
    max_rounds: int,
    max_calls: int,
    calls: int,
    rounds: int,
    char_budget: int,
    llm_client: Any,
    template: str,
    max_tokens: int,
    events: list[dict[str, Any]],
    target: dict[str, Any],
) -> tuple[str | None, int, int, int, str | None, str | None]:
    """Recursively summarize a tool result's summary until <= budget/limits."""
    summary_tokens = _summary_text_tokens(combined)
    while summary_tokens > budget and rounds < max_rounds and calls < max_calls:
        chunks = _split_text_chunks(combined, char_budget)
        if not chunks:
            return None, calls, rounds, summary_tokens, "failed", "empty summary chunk"
        round_no = rounds + 1
        new_summaries, calls, err = _summarize_chunks(
            chunks,
            llm_client=llm_client,
            template=template,
            max_tokens=max_tokens,
            calls=calls,
            max_calls=max_calls,
            events=events,
            round_no=round_no,
            target=target,
        )
        if err is not None or new_summaries is None:
            return None, calls, round_no, summary_tokens, "failed", err or "summary failed"
        new_combined = "\n\n".join(new_summaries)
        new_tokens = _summary_text_tokens(new_combined)
        rounds = round_no
        events.append({
            "stage": "round",
            "round": rounds,
            "target_index": target["index"],
            "targets": target["targets"],
            "tool_call_id": target["tool_call_id"],
            "segments": len(chunks),
            "calls": calls,
            "summary_tokens": new_tokens,
        })
        if new_tokens >= summary_tokens:
            return combined, calls, rounds, summary_tokens, "no_progress", None
        combined = new_combined
        summary_tokens = new_tokens
    stop_reason = "done"
    if summary_tokens > budget:
        stop_reason = "llm_call_limit" if calls >= max_calls else "round_limit"
    return combined, calls, rounds, summary_tokens, stop_reason, None


def _failure_result(
    original: list[dict[str, Any]],
    *,
    error: str,
    stop_reason: str,
    calls: int,
    rounds: int,
    segments: int,
    events: list[dict[str, Any]],
) -> SegmentedToolSummaryResult:
    return SegmentedToolSummaryResult(
        ok=False,
        messages=list(original),
        removed_texts=[],
        added_texts=[],
        layers=[],
        rounds=rounds,
        segments=segments,
        calls=calls,
        stop_reason=stop_reason,
        error=error,
        events=events,
    )


def _summarize_one_tool(
    original_text: str,
    *,
    target: dict[str, Any],
    chunks: list[str],
    calls: int,
    max_rounds: int,
    max_calls: int,
    char_budget: int,
    budget: int,
    llm_client: Any,
    template: str,
    max_tokens: int,
    events: list[dict[str, Any]],
) -> tuple[str | None, int, int, str | None, str | None]:
    summaries, calls, err = _summarize_chunks(
        chunks,
        llm_client=llm_client,
        template=template,
        max_tokens=max_tokens,
        calls=calls,
        max_calls=max_calls,
        events=events,
        round_no=1,
        target=target,
    )
    if err is not None or summaries is None:
        return None, calls, 1, "failed", err or "summary failed"
    combined = "\n\n".join(summaries)
    rounds = 1
    events.append({
        "stage": "round",
        "round": 1,
        "target_index": target["index"],
        "targets": target["targets"],
        "tool_call_id": target["tool_call_id"],
        "segments": len(chunks),
        "calls": calls,
        "summary_tokens": _summary_text_tokens(combined),
    })
    reduced, calls, rounds, _tokens, stop_reason, err = _recursive_reduce(
        combined,
        budget=budget,
        max_rounds=max_rounds,
        max_calls=max_calls,
        calls=calls,
        rounds=rounds,
        char_budget=char_budget,
        llm_client=llm_client,
        template=template,
        max_tokens=max_tokens,
        events=events,
        target=target,
    )
    if err is not None or reduced is None:
        return None, calls, rounds, "failed", err or "recursive summary failed"
    return reduced, calls, rounds, stop_reason or "done", None


def summarize_oversized_tool_results(
    messages: list[dict[str, Any]],
    *,
    config: CompactConfig | None = None,
    llm_client: Any = None,
    model_max_output_tokens: int | None = None,
    segment_tokens: int = SEGMENTED_SEGMENT_TOKENS,
    max_rounds: int = SEGMENTED_MAX_ROUNDS,
    max_llm_calls: int = SEGMENTED_MAX_LLM_CALLS,
    max_chars: int = OVERFLOW_TOOL_RESULT_MAX_CHARS,
    exclude_tool_call_ids: set[str] | None = None,
    session_id: str | None = None,
    spill_dir: Path | None = None,
    retention_days: int | None = None,
) -> SegmentedToolSummaryResult:
    """Segment + summarize oversized tool results (LLM-facing copy only).

    ``exclude_tool_call_ids`` lets the caller skip tool results already
    segmented in the same run (so long summaries > max_chars are not
    re-summarized on later iterations).

    The text received for each oversized tool result is spilled via
    ``overflow.spill_tool_result`` (same naming/dir layout) and the spilled
    path is embedded in the replacement summary note. The spilled file is the
    received text, which may itself be an upstream-truncated copy.
    """
    cfg = config or CompactConfig()
    events: list[dict[str, Any]] = []
    if llm_client is None:
        return _failure_result(
            messages, error="no_llm_client", stop_reason="no_targets",
            calls=0, rounds=0, segments=0, events=events,
        )
    targets = _find_oversized_tool_targets(
        messages, max_chars, exclude_tool_call_ids,
    )
    if not targets:
        return _failure_result(
            messages, error="no_oversized_tool_results", stop_reason="no_targets",
            calls=0, rounds=0, segments=0, events=events,
        )
    char_budget = max(1, int(segment_tokens * CHARS_PER_TOKEN))
    target_total = len(targets)
    precomputed: list[tuple[int, dict[str, Any], list[str]]] = []
    total_segments = 0
    for pos, idx in enumerate(targets):
        msg = messages[idx]
        chunks = _split_text_chunks(msg["content"], char_budget)
        if not chunks:
            chunks = [msg["content"]]
        total_segments += len(chunks)
        precomputed.append((idx, {
            "index": pos + 1,
            "targets": target_total,
            "tool_call_id": _tool_message_id(msg, idx),
        }, chunks))
    events.append({
        "stage": "start",
        "targets": target_total,
        "segments": total_segments,
    })
    template = getattr(cfg, "summary_template", None) or DEFAULT_SUMMARY_TEMPLATE
    max_tokens = _summary_max_tokens(cfg, model_max_output_tokens)
    budget = _summary_budget(cfg)
    result_messages = list(messages)
    removed_texts: list[str] = []
    added_texts: list[str] = []
    spilled_paths: list[str] = []
    calls = 0
    max_rounds_used = 0
    stop_reasons: list[str] = []
    for idx, target, chunks in precomputed:
        original_msg = messages[idx]
        original_text = original_msg["content"]
        spilled = overflow.spill_tool_result(
            original_text,
            session_id=session_id,
            tool_call_id=target["tool_call_id"],
            spill_dir=spill_dir,
            retention_days=retention_days,
        )
        summary, calls, used_rounds, target_stop, err = _summarize_one_tool(
            original_text,
            target=target,
            chunks=chunks,
            calls=calls,
            max_rounds=max_rounds,
            max_calls=max_llm_calls,
            char_budget=char_budget,
            budget=budget,
            llm_client=llm_client,
            template=template,
            max_tokens=max_tokens,
            events=events,
        )
        max_rounds_used = max(max_rounds_used, used_rounds)
        if target_stop:
            stop_reasons.append(target_stop)
        if err is not None or summary is None:
            return _failure_result(
                messages, error=err or "summary failed", stop_reason="failed",
                calls=calls, rounds=max_rounds_used, segments=total_segments, events=events,
            )
        new_content = _summary_with_spill_note(
            summary,
            path=spilled,
            original_chars=len(original_text),
            tool_call_id=target["tool_call_id"],
        )
        result_messages[idx] = {**original_msg, "content": new_content}
        removed_texts.append(original_text)
        added_texts.append(new_content)
        spilled_paths.append(str(spilled) if spilled is not None else "")
    layer = (
        f"segmented_tool_summary(targets={target_total},segments={total_segments},"
        f"rounds={max_rounds_used},calls={calls})"
    )
    return SegmentedToolSummaryResult(
        ok=True,
        messages=result_messages,
        removed_texts=removed_texts,
        added_texts=added_texts,
        layers=[layer],
        rounds=max_rounds_used,
        segments=total_segments,
        calls=calls,
        stop_reason=next((s for s in stop_reasons if s != "done"), "done"),
        error=None,
        events=events,
        tool_call_ids=[target["tool_call_id"] for _idx, target, _chunks in precomputed],
        spilled_paths=spilled_paths,
    )


__all__ = [
    "SEGMENTED_MAX_LLM_CALLS",
    "SEGMENTED_MAX_ROUNDS",
    "SEGMENTED_SEGMENT_TOKENS",
    "SegmentedToolSummaryResult",
    "summarize_oversized_tool_results",
]

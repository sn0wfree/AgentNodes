"""SessionService 历史读取与转换 mixin（从 service.py 拆出，W-split）。

load_history / _extract_summary / _build_fallback_summary / _convert_messages_to_history。
compact_history 因 compact_messages 打桩契约留在 service.py。
"""
from __future__ import annotations

import logging
from typing import Any

from agentnodes.kernel.session.history_convert import (
    _build_tool_indexes,
    _convert_one_history_message,
    _decide_kept_compactions,
    _find_compaction_indices,
    _hidden_until_seq,
    _HistoryConvertContext,
    _trim_history_groups,
)
from agentnodes.kernel.session.models import Message

# 日志通道名保持原 service.py 的 logger 名（caplog / 日志过滤契约）
logger = logging.getLogger("agentnodes.kernel.session.service")


class SessionHistoryMixin:
    """Host surface：由 SessionService 提供。"""

    store: Any

    @staticmethod
    def _extract_summary(messages: list[dict[str, Any]]) -> str:
        """Extract summary content from compressed messages.

        Supports three storage formats:
        1. New: message_type='compaction' with parts_json containing summary
        2. Legacy: content field starts with [context summary] prefix
        3. Legacy: content starts with ## Anchored Summary or ## Objective

        The legacy format checks are for backward compatibility with old data.
        """
        parts = []
        for m in messages:
            msg_type = m.get("message_type") or m.get("role")
            content = m.get("content", "") or ""
            # New format: message_type='compaction' (parts_json has the summary)
            if msg_type == "compaction":
                try:
                    parts_data = m.get("parts_json") or "[]"
                    if isinstance(parts_data, str):
                        import json as _json
                        parts_data = _json.loads(parts_data)
                    comp_part = next(
                        (p for p in parts_data
                         if isinstance(p, dict) and p.get("type") == "compaction"),
                        None,
                    )
                    if comp_part:
                        parts.append(comp_part.get("summary", content))
                        continue
                except Exception:  # noqa: BLE001  单条消息的 parts_json 解析失败只跳过该条的摘要提取，不影响其余消息
                    pass
                parts.append(content)
            # Legacy format: content starts with [context summary]
            elif content.startswith("[context summary]"):
                parts.append(content[len("[context summary]"):].strip())
            # Legacy format: content starts with ## Anchored Summary or ## Objective
            elif content.startswith("## Anchored Summary") or content.startswith("## Objective"):
                parts.append(content)
        return "\n\n".join(parts)

    @staticmethod
    def _build_fallback_summary(
        compressed: list[dict[str, Any]],
        original: list[dict[str, Any]],
    ) -> str:
        """Build a basic structured summary when LLM summarization didn't run."""
        # Collect assistant text snippets from original (last 5 turns)
        assistant_snippets: list[str] = []
        user_msgs: list[str] = []
        for m in original:
            role = m.get("role", "")
            content = (m.get("content") or "").strip()
            # Skip compaction messages (new format: message_type='compaction')
            if m.get("message_type") == "compaction":
                continue
            # Skip legacy compaction messages (content starts with [context summary])
            if not content or content.startswith("[context summary]"):
                continue
            if role == "assistant" and len(content) > 20:
                # Keep first 200 chars of each assistant message
                assistant_snippets.append(content[:200])
            elif role == "user":
                user_msgs.append(content[:100])

        # Last user message = likely current objective
        objective = user_msgs[-1] if user_msgs else "(none)"

        # Build structured summary
        lines = [
            "## Objective",
            f"- {objective}",
            "",
            "## Important Details",
        ]
        if len(compressed) < len(original):
            removed = len(original) - len(compressed)
            lines.append(f"- {removed} messages removed during compaction")
        else:
            lines.append("- (none)")
        lines += [
            "",
            "## Work State",
            "### Completed",
        ]
        # Last 2 assistant snippets as completed work
        for snippet in assistant_snippets[-2:]:
            lines.append(f"- {snippet[:150]}")
        if not assistant_snippets:
            lines.append("- (none)")
        lines += [
            "",
            "### Active",
            "- (none)",
            "",
            "### Blocked",
            "- (none)",
            "",
            "## Next Move",
            "1. Continue from where the conversation left off",
            "",
            "## Relevant Files",
            "- (none)",
        ]
        return "\n".join(lines)

    def load_history(
        self, session_id: str, keep_all_compactions: bool = False,
    ) -> list[dict[str, Any]]:
        """读取会话历史并转为 LLM 格式（第四轮 C2 公开面）。

        封装 ``store.get_messages(limit=100)`` + ``_convert_messages_to_history``
        ——apps 层 use case 经此单一入口取历史，不再穿透 store/私有方法。
        签名即 SendTurnDeps 的 port 契约 ``Callable[[str, bool], list[dict]]``
        （两个位置参数）；``limit=100`` 与原 apps 侧调用逐字一致。
        """
        stored = self.store.get_messages(session_id, limit=100)
        return self._convert_messages_to_history(
            stored, keep_all_compactions=keep_all_compactions,
        )

    @staticmethod
    def _convert_messages_to_history(
        messages: list[Message],
        *,
        keep_all_compactions: bool = False,
    ) -> list[dict[str, Any]]:
        """Convert Session messages to OpenAI-format history.

        Handles three storage formats:
        1. New: role=tool messages with tool_call_id (1:1 with OpenAI format)
        2. Legacy: tool_calls embedded in assistant message parts (reconstructed from parts)
        3. Compaction: message_type='compaction' → user role with checkpoint wrap

        **Assistant-Tool ordering (opencode-aligned, Level 0)**:
        For each assistant message with tool_calls, all corresponding tool
        result messages are emitted IMMEDIATELY AFTER the assistant (not
        in raw `created_at` order). This is required by the OpenAI tool
        protocol: `tool` messages must follow the `assistant(tool_calls)`
        that generated them. Violating this order causes provider errors
        like MiniMax 400 "chat content is empty" (2013).

        See opencode `to-llm-message.ts:assistant()` for the reference
        implementation: tools are physically part of the assistant message
        there, making the correct order a structural invariant. We achieve
        the same effect by reordering at conversion time.

        Trim semantics: character budget is enforced from newest → oldest,
        with assistant-tool groups kept intact (either the whole group
        fits or the whole group is dropped).

        Excludes the current turn (last message).

        Args:
            keep_all_compactions: When True, include all compaction messages
                in LLM history (legacy behavior). When False (default), only
                the MOST RECENT compaction is included; older compactions
                are hidden from LLM but kept in DB for audit/UI display.
                See docs/design/compaction-history-filter.md.
        """
        from agentnodes.kernel.agent.compact.core import _compaction_metrics

        logger.debug("[HIST] converting %d messages", len(messages))
        _compaction_metrics["filter_calls"] += 1

        # ── First pass: compaction + tool index bookkeeping ──
        compaction_indices = _find_compaction_indices(messages)
        keep_compaction_indices = _decide_kept_compactions(
            compaction_indices, keep_all_compactions
        )
        hidden_until_seq = _hidden_until_seq(messages, keep_compaction_indices)
        tool_to_assistant_idx, tc_to_tool_idx = _build_tool_indexes(messages)

        # ── Second pass: convert with filter + reorder ──
        # Each item: (entry_dict, group_id)
        # group_id is non-None for assistant+tools that must stay together
        # (preserved by trim).
        history_with_groups: list[tuple[dict[str, Any], int | None]] = []
        emitted_assistant_idxs: set[int] = set()
        emitted_tool_msg_idxs: set[int] = set()

        ctx = _HistoryConvertContext(
            messages=messages,
            hidden_until_seq=hidden_until_seq,
            keep_compaction_indices=keep_compaction_indices,
            tool_to_assistant_idx=tool_to_assistant_idx,
            tc_to_tool_idx=tc_to_tool_idx,
        )

        for i, msg in enumerate(messages[:-1]):
            entries = _convert_one_history_message(
                i, msg, ctx, emitted_assistant_idxs, emitted_tool_msg_idxs
            )
            if entries:
                history_with_groups.extend(entries)

        # ── Trim by character budget from newest → oldest, preserving
        #    assistant-tool group integrity. ──
        return _trim_history_groups(history_with_groups)

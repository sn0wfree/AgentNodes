"""可注入的上下文压缩器（B1-c）。

背景：压缩逻辑原本长在 ``AgentLoopCompactionMixin`` 上（依赖 ``self.cc`` /
``self.config`` / ``self.client`` / ``self._persist_compaction_event``）。
消费方（AgentLoop / 图节点适配器）在平台层，不能反向 import 域实现
（域）——架构门禁会拒绝反向依赖。

所以把核心逻辑抽成**纯函数 + 工厂**：AgentLoop 的 mixin 方法与 react 的
注入点共用同一实现，压缩语义不可能漂移。

用法::

    compactor = make_compactor(
        compact_config=cfg, model_context_tokens=..., llm_client=client,
    )
    messages, applied = compactor(messages)   # 未超阈值时 applied == []
"""
from __future__ import annotations

import logging
from typing import Any, Callable

from agentnodes.foundation.utils.token_utils import estimate_tokens
from agentnodes.kernel.agent.compact import core as _compact_mod

logger = logging.getLogger(__name__)

Compactor = Callable[[list[dict[str, Any]]], "tuple[list[dict[str, Any]], list[str]]"]


def make_compactor(
    *,
    compact_config: Any,
    model_context_tokens: int | None,
    model_max_output_tokens: int | None,
    llm_client: Any,
    threshold_tokens: int | None = None,
    previous_summary: str | None = None,
    persist: Callable[..., Any] | None = None,
    session_id: str | None = None,
    on_error: Callable[[str, Exception], None] | None = None,
    occupancy_tokens: int | None = None,
    recent_turn_tokens: list[int] | None = None,
) -> Compactor:
    """Build a ``messages -> (messages, applied_layers)`` compressor.

    **批次 13 S3-b2 起这是唯一实现**：``AgentLoopCompactionMixin`` 原先手写的
    等价版本（``_maybe_compact_impl``，58 行）已删除，mixin 现在直接调用
    本函数——压缩语义不可能再漂移（此前是「两份实现靠注释约定一致」）。

    - below threshold → messages unchanged, ``applied`` empty;
    - L4 runs → messages replaced, layers reported;
    - L4 or persistence raises → **roll back to the original list**, so the
      model keeps full history rather than a half-compacted one.
    """
    state = {"previous_summary": previous_summary}

    def compactor(messages: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[str]]:
        original = list(messages)

        # Overflow logging — parity with the mixin (log only, no forcing).
        if model_context_tokens:
            usable = model_context_tokens - 4096
            tokens = estimate_tokens(messages)
            if compact_config is not None and tokens >= usable * getattr(
                compact_config, "overflow_ratio", 1.0,
            ):
                logger.debug(
                    "Overflow detected: %d tokens >= %d usable * %s",
                    tokens, usable, getattr(compact_config, "overflow_ratio", "?"),
                )

        try:
            new_messages, applied, summary_text, recent_text = (
                _compact_mod.compact_messages(
                    messages,
                    config=compact_config,
                    threshold_tokens=threshold_tokens,
                    model_context_tokens=model_context_tokens,
                    model_max_output_tokens=model_max_output_tokens,
                    llm_client=llm_client,
                    previous_summary=state["previous_summary"],
                    session_id=session_id or "",
                    occupancy_tokens=occupancy_tokens,
                    recent_turn_tokens=recent_turn_tokens,
                )
            )
        except Exception as exc:  # noqa: BLE001  L4 压缩失败必须退回未压缩的完整历史：宁可不压缩也不能丢历史
            logger.exception("L4 compaction failed; keeping full history")
            if on_error is not None:
                try:
                    on_error("compact", exc)
                except Exception:  # noqa: BLE001  失败上报本身不得影响回滚语义
                    logger.exception("compaction on_error callback failed")
            return original, []

        if summary_text and any(
            str(layer).startswith("llm_summarize") for layer in applied
        ):
            state["previous_summary"] = summary_text
            if persist is not None:
                try:
                    persist(summary_text, recent_text or "", new_messages)
                except Exception as exc:  # noqa: BLE001  压缩结果持久化失败回滚到原历史，避免历史与摘要不一致
                    logger.exception(
                        "compaction persistence failed; rolling back",
                    )
                    if on_error is not None:
                        try:
                            on_error("persist", exc)
                        except Exception:  # noqa: BLE001  失败上报本身不得影响回滚语义
                            logger.exception("compaction on_error callback failed")
                    return original, []

        return new_messages, applied

    return compactor


__all__ = ["Compactor", "make_compactor"]

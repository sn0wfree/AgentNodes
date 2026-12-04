"""Default FinalizationStep（B2-① T5 已迁 handle 协议）.

Actually drives the finalization work + fires ``after_run``:

- ``_finalize_metrics(result, messages, t0)``
- ``_run_claim_validation(result, messages)``
- ``after_run`` hook (normal-end path)

Note: the no-progress early-return path in the (now retired) legacy loop fired
``after_run`` itself (it returns before reaching FinalizationStep) —
that call stays in the skeleton so the hook isn't lost.

**B2-① 变化**（step-protocol-migration-20261112.md）：

- ``execute(ctx, *, async_mode)`` → ``handle(input, ctx) → StepResult``
- **纯副作用步骤**（metrics / claim validation / after_run hook）→ ``output=None``
- 调用点吞没失败（现状语义：本站不读 should_stop）——崩溃由 ``_call_step``
  记 warning，不阻断收尾
"""

from __future__ import annotations

from typing import Any

from agentnodes.kernel.agent._core_types import StepHandler, StepResult
from agentnodes.kernel.agent.strategy.loop_context import LoopContext


class DefaultFinalizationStep(StepHandler):
    """FinalizationStep that runs metrics + claim validation + after_run."""

    def __init__(self) -> None:
        self._loop: Any = None

    def bind_agent_loop(self, agent_loop: Any) -> None:
        self._loop = agent_loop

    @property
    def name(self) -> str:
        return "finalization"

    async def handle(self, input: Any, ctx: LoopContext) -> StepResult:
        loop = self._loop
        if loop is None:
            return StepResult.ok(None)

        loop._finalize_metrics(ctx.result, ctx.messages, ctx.t0)
        loop._run_claim_validation(ctx.result, ctx.messages)

        # after_run hook (normal end).
        hook_ctx = ctx.hook_ctx
        if hook_ctx is None:
            hook_ctx = loop._build_hook_context(
                ctx.iteration, ctx.messages,
            )
        await loop._afire_hooks("after_run", hook_ctx, ctx.result)
        return StepResult.ok(None)


__all__ = ["DefaultFinalizationStep"]

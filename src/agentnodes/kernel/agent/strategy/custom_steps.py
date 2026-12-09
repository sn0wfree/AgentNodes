"""Custom Step implementations (P1-3 / P1-4)——B2-① T5 已迁 handle 协议。

Shared helpers used by ValidatorStrategy / MinimalStrategy when their
default ReAct behaviour needs to differ from the regular flow:

- ``ClaimValidationFinalizationStep`` — extends ``DefaultFinalizationStep``:
  it keeps the default finalization work (metrics / claim validation /
  ``after_run`` hook) and only **adds** the ``claim_validation_ran`` marker.
  It used to *replace* the slot with a marker-only step, which silently
  dropped all three behaviours ("named validator, never validates").

- ``NoOpToolExecutionStep`` — runs no tool calls; the assistant's
  response is recorded as a final answer. Used by MinimalStrategy to
  force a one-shot "ask the LLM, return what it says" flow.

**这两个不是死代码**——它们是 ``validator`` / ``minimal`` 两个 preset 的
槽位组成件（validator.py:40 / minimal.py:39），经 ``_call_step`` 在生产
路径上被调用。

**B2-① 变化**（step-protocol-migration-20261112.md）：

- ``execute(ctx, *, async_mode)`` → ``handle(input, ctx) → StepResult``
- ``ClaimValidationFinalizationStep``：纯副作用 → ``output=None``；同步入口
  + awaitable 产出（``_call_step`` 经 ``maybe_await`` 统一）
- ``NoOpToolExecutionStep``：替换 ``tool_execution`` 槽位 → output 与
  ``DefaultToolExecutionStep`` **同形**（引擎 after_act 闸读
  ``r.output["tool_hashes"]``，loop_engine.py:429）
"""

from __future__ import annotations

from collections.abc import Awaitable
from typing import Any

from agentnodes.kernel.agent._core_types import StepHandler, StepResult
from agentnodes.kernel.agent.strategy.loop_context import LoopContext
from agentnodes.kernel.agent.strategy.steps.finalization import DefaultFinalizationStep


class ClaimValidationFinalizationStep(DefaultFinalizationStep):
    """Default finalization **plus** the ``claim_validation_ran`` marker.

    **为什么继承而不是重写**（2026-12-09 修复）：本 step 此前**替换**了默认
    finalization 槽位、且只写标志位，于是默认收尾的三项真实行为（metrics
    汇总 / claim 校验 / ``after_run`` hook）全部丢失——策略名叫 validator
    却不校验。继承默认实现 ⇒ 三项行为与 react 同源，本 step 只多写一个标志位。
    """

    @property
    def name(self) -> str:
        return "finalization.claim_validation"

    def handle(
        self, input: Any, ctx: LoopContext,
    ) -> StepResult | Awaitable[StepResult]:
        """写标志位，然后跑默认收尾的那三件事。

        **同步入口 + awaitable 产出**：绑了 loop 时返回父类的 async 产出
        （`_call_step` 的 duck-type 分派经 ``maybe_await`` 统一 await）；
        未绑 loop 时返回与父类同形的空结果——标志位语义与旧实现一致。
        """
        ctx.metadata["claim_validation_ran"] = True
        if self._loop is None:
            return StepResult.ok(None)
        return super().handle(input, ctx)


class NoOpToolExecutionStep(StepHandler):
    """No-op tool execution — context passes through unchanged.

    The assistant's tool calls (if any) are *not* invoked. This is
    intentional: MinimalStrategy wants a single LLM answer without
    consuming tool budget.
    """

    @property
    def name(self) -> str:
        return "tool_execution.noop"

    def handle(self, input: Any, ctx: LoopContext) -> StepResult:
        # Strip any tool-call request from the response so the next
        # iteration's StopStep sees a text-only response and breaks.
        response = input if input is not None else ctx.response
        if response is not None and getattr(response, "tool_calls", None):
            # ctx.response 保持原样（旧实现是自赋值，无操作）——
            # 语义不变，只把 metadata 标记写上。
            ctx.metadata["tool_execution_skipped"] = True
        # output 与 DefaultToolExecutionStep 同形（引擎 after_act 闸读
        # r.output["tool_hashes"]）——无工具执行 → 空列表。
        return StepResult.ok({"tool_hashes": [], "tool_result_msgs": []})


class NoOpCompactionStep(StepHandler):
    """No compaction — messages pass through unchanged.

    **M3 阶段 1 B1**（bare 形态）：bare 不折叠历史。仍调用
    ``loop._emit_iter_start``——它写 ``loop._current_iter`` 状态位
    （``loop/tools.py`` 的 attempt 超时 seam 与工具事件都消费它），
    跳过会让迭代计数退化；该 emit 在 bare 下天然静默
    （trace writer / on_event 均为 None）。
    """

    @property
    def name(self) -> str:
        return "compaction.noop"

    async def handle(self, input: Any, ctx: LoopContext) -> StepResult:
        loop = self._loop
        if loop is not None:
            loop._emit_iter_start(ctx.iteration, ctx.messages)
        # output 与 DefaultCompactionStep 同形（调用方读
        # output["messages"] 回写 ctx.messages；applied 恒空）。
        return StepResult.ok({"messages": list(ctx.messages), "applied": []})


__all__ = [
    "ClaimValidationFinalizationStep",
    "NoOpCompactionStep",
    "NoOpToolExecutionStep",
]

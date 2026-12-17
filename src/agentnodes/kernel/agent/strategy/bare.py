"""BareStrategy（M3 阶段 1 B1）——最小形态：有工具、会循环、零外围。

**M3 阶段 1 B1**（docs/design/agent-stage1-b1-bare-plan-20261202.md）：
注册表第 5 个 strategy。与 ``minimal``（one-shot、无工具）同族但相反——
bare 是"**会循环、有工具、不带任何外围机制**"：

- 判定型四槽全部 no-op（预算判定 / goal 续跑 / no-progress 审批 / 熔断全关）
- compaction 槽换 :class:`NoOpCompactionStep`（不折叠历史）
- ``llm_call`` / ``tool_execution`` / ``finalization`` / ``pre_run``
  **沿用 ReAct 默认**——bare 不是平行实现
- 权限闸**不在** bare 的关闭范围（安全底线）
- 迭代上限是引擎级（``MaxIterationsDecider`` 直接持有数字，不经槽位），
  bare 仍受其约束
- 文本终答（``TextFinalDecider``）不经槽位——无工具调用即停照常工作

**bare 必须与 ``LoopSpec.minimal=True`` 组合使用**（``AgentLoop(strategy="bare",
minimal=True)``）：strategy 只关判定类外围；注入 / trace / 预算记账 / 事件外发
这四类在 loop 核心里，由 ``minimal`` 旁路位短路（见 ``loop/spec.py``）。
构造示例::

    loop = AgentLoop(
        config, registry, workspace=ws,
        strategy="bare", minimal=True,
    )

**用途**（非产品入口）：① 阶段 1 三侧差分的中间侧（参照实现 / bare /
生产默认路径）；② "问题在骨架还是在外围"的调试二分器；③ 阶段 2 瘦身
的等价对照物。业界先例：OpenAI Agents SDK 的 tracing 旁路开关
（``RunConfig(tracing_disabled=True)``）、smolagents 的可选 planning 步骤。
"""

from __future__ import annotations

from typing import Optional

from agentnodes.kernel.agent.strategy.custom_steps import NoOpCompactionStep
from agentnodes.kernel.agent.strategy.factory import CustomStrategy, ReActStrategyFactory
from agentnodes.kernel.agent.strategy.loop_context import LoopContext
from agentnodes.kernel.agent.strategy.loop_strategy import LoopConfig, LoopStrategy

__all__ = ["BareStrategy", "BareStrategyFactory"]


# ── 判定型四槽 no-op（Protocol 形状：runtime_checkable 按方法存在性判定）──


class NoOpStopStep:
    """预算判定恒"未超"——``BudgetDecider`` 包装它后预算永不触发停机。"""

    name = "stop.noop"

    def evaluate(self, ctx: LoopContext) -> tuple[bool, Optional[str]]:
        return (False, None)


class NoOpContinuationStep:
    """无 goal 续跑——文本终答照常由 ``TextFinalDecider`` 收口。"""

    name = "continuation.noop"

    def evaluate(self, ctx: LoopContext) -> tuple[bool, Optional[str]]:
        return (False, None)


class NoOpProgressStep:
    """无 no-progress 检测——审批闸（``NoProgressDecider`` 的 approval gate）
    永不触发；重复工具调用不再被拦截。"""

    name = "progress.noop"

    def record_hash(self, ctx: LoopContext, hash_value: str) -> None:
        pass

    def is_no_progress(self, ctx: LoopContext) -> bool:
        return False


class NoOpResilienceStep:
    """熔断恒闭合——``CircuitBreakerDecider`` 包装它后熔断永不打开。"""

    name = "resilience.noop"

    def is_open(self, ctx: LoopContext) -> bool:
        return False

    def record_success(self, ctx: LoopContext, tool_name: str) -> None:
        pass

    def record_failure(self, ctx: LoopContext, tool_name: str) -> None:
        pass


# ── Strategy 本体 ────────────────────────────────────────────────────


class BareStrategy(CustomStrategy):
    """有工具、会循环、零外围——最朴素的 agent 形态。"""

    def __init__(self, config: Optional[LoopConfig] = None):
        base = ReActStrategyFactory.create(
            config or LoopConfig(max_iterations=10),
        )
        super().__init__(
            name="bare",
            description=(
                "Minimal loop: model + tools + iteration cap only; "
                "budget/goal/no-progress/circuit-breaker/compaction all off."
            ),
            base_strategy=base,
            config=base.config,
            compaction=NoOpCompactionStep(),
            stop=NoOpStopStep(),
            continuation=NoOpContinuationStep(),
            progress=NoOpProgressStep(),
            resilience=NoOpResilienceStep(),
        )


class BareStrategyFactory:
    @staticmethod
    def create(config: Optional[LoopConfig] = None) -> LoopStrategy:
        return BareStrategy(config=config)

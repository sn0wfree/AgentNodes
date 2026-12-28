# -*- coding: utf-8 -*-
"""max_iter 终答文案的数值来源（阶段 2 · 批 0 · S10）。

**钉的是什么**：文案里的数字必须来自**生效的迭代上限**
（``AgentLoop._effective_max_iterations()``——显式 strategy 优先），
而不是裸的 ``loop.max_iterations``——显式 strategy 下后者是错的。

**两条路径各钉一遍**：统一引擎（``LoopFinalize``，**生产主路径**，
``arun`` 默认走它）与 legacy（``endings.handle_max_iter``）。两处文案必须
**逐字相同**（``engine_adapters.py:375`` 的契约）。

按 R-009：每条断言都带**正向前提**（先证明场景真的触发了目标行为），
用**绝对值**断言，不靠对照物。
"""
from __future__ import annotations

import asyncio
import inspect
from typing import Any

import pytest

from agentnodes.kernel.agent._core_types import StepResult
from agentnodes.kernel.agent.loop.core import LoopResult
from agentnodes.kernel.agent.loop.engine_adapters import LoopFinalize
from agentnodes.kernel.agent.strategy.loop_context import LoopContext


class _FakeStep:
    """假 finalization step：只回 ok，不碰 ctx。"""

    def handle(self, input: Any, ctx: Any) -> StepResult:
        return StepResult.ok(None)


class _FakeStrategy:
    def __init__(self) -> None:
        self.finalization = _FakeStep()


class _FakeLoop:
    """最小假 loop：只提供两条文案路径触碰的成员（全 duck-typing）。

    ``expose_effective=False`` 模拟**缺** ``_effective_max_iterations`` 的
    鸭子桩——此时取值必须回落到 ``max_iterations`` 且不抛异常。
    """

    def __init__(
        self,
        *,
        max_iterations: int = 10,
        effective: int | None = None,
        expose_effective: bool = True,
    ) -> None:
        self.max_iterations = max_iterations
        self._budget_tokens = 0
        self._budget_cost_usd = 0.0
        self._trace_writer = None
        self._strategy = _FakeStrategy()
        self.emitted: list[tuple[str, Any]] = []
        self.traced: list[tuple[str, Any]] = []
        self.git_commits: list[tuple] = []
        if expose_effective:
            cap = max_iterations if effective is None else effective
            # 实例属性（不是绑定方法）——``getattr(loop, "_effective_max_iterations")``
            # 取到的就是它，调用签名与真方法一致（无参）。
            self._effective_max_iterations = lambda: cap

    def _trace_and_emit(self, kind: str, payload: Any = None) -> None:
        self.traced.append((kind, payload))
        self.emitted.append((kind, payload))

    def _emit(self, kind: str, data: Any = None) -> None:
        self.emitted.append((kind, data))

    def _git_commit(self, task: str, result: Any) -> None:
        self.git_commits.append((task, result))

    async def _call_step(self, step: Any, ctx: Any) -> Any:
        out = step.handle(None, ctx)
        if inspect.isawaitable(out):
            out = await out
        return out


def _engine_answer(loop: _FakeLoop) -> str:
    """统一引擎侧文案（``LoopFinalize``——唯一实现，生产主路径）。

    （legacy 侧的 ``endings.handle_max_iter`` 已随 legacy 循环体在阶段 2
    批 3 一起删除。）
    """
    result = LoopResult(finished_reason="max_iter", iterations=3)
    ctx = LoopContext(task="t", messages=[{"role": "user", "content": "q"}])
    asyncio.run(LoopFinalize(loop)(ctx, result))
    return result.answer


# 统一引擎是唯一实现（legacy 循环体已于阶段 2 批 3 退役）→ 只跑这一条路径。
_PATHS = (("engine", _engine_answer),)


class TestMaxIterMessage:
    """文案里的数字 = 生效上限（显式 strategy 优先）。"""

    def test_explicit_strategy_uses_effective_cap(self):
        """显式 strategy 把上限改成 3 → 文案必须是 3，且**不得**出现裸值 10。"""
        for name, fn in _PATHS:
            loop = _FakeLoop(max_iterations=10, effective=3)
            answer = fn(loop)
            assert answer.startswith("Reached max_iterations="), (
                f"{name}: 文案格式变了 —— {answer!r}"
            )
            assert "3" in answer, f"{name}: 文案应含生效上限 3 —— {answer!r}"
            assert "10" not in answer, (
                f"{name}: 文案不得含裸 max_iterations=10 —— {answer!r}"
            )

    def test_without_explicit_strategy_uses_loop_cap(self):
        """无显式 strategy（effective == max_iterations）→ 文案取该值。"""
        for name, fn in _PATHS:
            loop = _FakeLoop(max_iterations=7, effective=7)
            answer = fn(loop)
            assert "7" in answer, f"{name}: 文案应含 7 —— {answer!r}"

    def test_duck_typed_loop_without_effective_falls_back(self):
        """缺 ``_effective_max_iterations`` 的鸭子桩 → 回落 max_iterations，不抛异常。"""
        for name, fn in _PATHS:
            loop = _FakeLoop(max_iterations=5, expose_effective=False)
            answer = fn(loop)
            assert "5" in answer, f"{name}: 文案应回落到 5 —— {answer!r}"
            assert "AttributeError" not in answer

    def test_non_integer_cap_does_not_raise(self):
        """非整数上限**不得**抛异常——旧文案是 f-string 直接插值，任何值都能格式化。

        这条钉住「行为零变化」：取数函数刻意不强制 ``int()``（否则
        ``max_iterations=None`` 会从「能插值」变成 TypeError），
        且与参照实现 ``tests/_fixtures/reference_loop.py:130`` 的同名插值一致。
        """
        for name, fn in _PATHS:
            for cap in (None, "abc"):
                loop = _FakeLoop(max_iterations=cap, effective=cap)
                answer = fn(loop)
                assert answer.startswith("Reached max_iterations="), (
                    f"{name}: cap={cap!r} 时文案格式变了 —— {answer!r}"
                )
                assert str(cap) in answer, f"{name}: cap={cap!r} 应原样插值 —— {answer!r}"

    def test_both_paths_produce_identical_text(self):
        """**历史用例**：两条路径的文案曾必须逐字相同。

        阶段 2 批 3 起 legacy 路径已退役（``endings.handle_max_iter`` 随
        legacy 循环体一起删除）⇒ 只剩统一引擎一条路径，本用例的对照对象
        不再存在。**保留它是为了钉住「文案格式不变」**——同一组输入下，
        统一引擎产出的字符串仍必须与当初两路一致时的形态相同。
        """
        for max_iterations, effective in ((10, 3), (10, 10), (4, None)):
            engine = _engine_answer(
                _FakeLoop(max_iterations=max_iterations, effective=effective)
            )
            assert engine.startswith("Reached max_iterations="), engine
            assert str(effective if effective is not None else max_iterations) in engine

    def test_existing_answer_is_not_overwritten(self):
        """已有终答时不得改写。"""
        for name, fn in _PATHS:
            loop = _FakeLoop(max_iterations=10, effective=3)
            result = LoopResult(finished_reason="max_iter", answer="已有终答")
            ctx = LoopContext(task="t")
            asyncio.run(LoopFinalize(loop)(ctx, result))
            assert result.answer == "已有终答", name


class _FakeState:
    """引擎 state 的最小形状（鸭子协议）。"""

    def __init__(self) -> None:
        self.iteration = 0
        self.t0 = 0.0
        self.stop_reason: str | None = None
        self.error: str | None = None
        self.extra: dict[str, Any] = {}


class _FakeRunResult:
    """引擎 result 的最小形状。"""

    def __init__(self) -> None:
        self.answer = ""
        self.iterations = 0
        self.tool_calls_made = 0
        self.stop_reason: str | None = None
        self.finished_reason = "stop"
        self.error: str | None = None


class _FakeReasoner:
    """REASON 位：回一个假响应（引擎不解释响应内容）。"""

    def handle(self, input: Any, ctx: Any) -> StepResult:
        return StepResult.ok(object())


class _FakeActor:
    """ACT 位：回空工具哈希集合。"""

    def handle(self, input: Any, ctx: Any) -> StepResult:
        return StepResult.ok({"tool_hashes": []})


class TestEngineDeadCode:
    """S9：引擎里的死代码与死分支确已退役。"""

    def test_run_to_completion_removed(self):
        """``LoopEngine.run_to_completion`` 已删（无真实调用点）。"""
        from agentnodes.kernel.agent.loop.engine import LoopEngine

        assert not hasattr(LoopEngine, "run_to_completion")

    def test_progress_approved_field_removed(self):
        """``LoopEngineSpec.progress_approved`` 字段已删（全仓无写无读）。"""
        import dataclasses

        from agentnodes.kernel.agent.loop.engine import LoopEngineSpec

        names = {f.name for f in dataclasses.fields(LoopEngineSpec)}
        assert "progress_approved" not in names
        assert "task" in names, "正向前提：spec 仍有真实字段"

    def test_run_stream_still_emits_done(self):
        """**正向前提**：删方法不得影响主路径——``run_stream`` 仍产出 done 事件。

        显式注入 ``prepare``（不依赖引擎自建兜底 state）——这样本用例在
        「退役无 prepare 兜底分支」之后依然成立。
        """
        from agentnodes.kernel.agent.loop.engine import LoopEngine, LoopEngineSpec

        engine = LoopEngine(
            reasoner=_FakeReasoner(),
            actor=_FakeActor(),
            deciders={},
            prepare=lambda spec: (_FakeState(), _FakeRunResult()),
        )
        events: list[dict[str, Any]] = []

        async def _drive() -> None:
            async for ev in engine.run_stream(LoopEngineSpec(task="t", max_iterations=1)):
                events.append(ev)

        asyncio.run(_drive())
        kinds = [e.get("type") for e in events]
        assert kinds.count("done") == 1, f"应恰产出 1 次 done —— {kinds}"
        assert "error" not in kinds, f"不应有 error 事件 —— {kinds}"

    def test_missing_prepare_fails_fast(self):
        """**不注入 prepare** → 驱动引擎必须抛明确异常（不是静默返回空结果）。

        旧的「没注入就由引擎自建空 state + 空 result」兜底分支已退役
        （阶段 2 · S9c）：该分支**全仓无调用者**，且它恰好掩盖了
        「装配漏注入 prepare」这种真 bug——现在改为快速失败。
        """
        from agentnodes.kernel.agent.loop.engine import LoopEngine, LoopEngineSpec

        engine = LoopEngine(
            reasoner=_FakeReasoner(),
            actor=_FakeActor(),
            deciders={},
        )

        async def _drive() -> None:
            async for _ev in engine.run_stream(LoopEngineSpec(task="t", max_iterations=1)):
                pass

        with pytest.raises(RuntimeError, match="prepare"):
            asyncio.run(_drive())

    def test_state_and_result_stub_classes_removed(self):
        """兜底用的 ``SkeletonState`` / ``SimpleResult`` 已删（不再有引用）。"""
        from agentnodes.kernel.agent.loop import engine as engine_mod

        assert not hasattr(engine_mod, "SkeletonState")
        assert not hasattr(engine_mod, "SimpleResult")
        assert engine_mod.__all__ == ["LoopEngine", "LoopEngineSpec"]

    def test_thin_shell_modules_removed(self):
        """批 2：两个薄转发壳模块已删（``loop.lifecycle`` / ``loop.telemetry``）。"""
        import importlib

        for name in (
            "agentnodes.kernel.agent.loop.lifecycle",
            "agentnodes.kernel.agent.loop.telemetry",
        ):
            with pytest.raises(ModuleNotFoundError):
                importlib.import_module(name)

    def test_mro_keeps_remaining_mixins_only(self):
        """MRO 里不再有退役的两个 mixin，且**其余七个仍在**（正向前提）。"""
        from agentnodes.kernel.agent.loop.core import AgentLoop

        names = {c.__name__ for c in AgentLoop.__mro__}
        assert "LoopLifecycleMixin" not in names
        assert "LoopTelemetryMixin" not in names
        assert {
            "AgentLoopStreamMixin",
            "AgentLoopProgressMixin",
            "AgentLoopToolsMixin",
            "AgentLoopCompactionMixin",
            "AgentLoopEnginePathMixin",
            "AgentLoopTimeoutMixin",
            "AgentLoopBudgetMixin",
        } <= names, f"MRO 缺其余 mixin: {names}"

    def test_agentloop_keeps_all_moved_methods(self):
        """**正向前提**：搬进 ``AgentLoop`` 本体的方法仍全部可用（防搬漏）。

        批 2 搬入 11 个；批 3 随 legacy 循环体退役删掉其中 2 个
        （``_handle_stop`` / ``_handle_max_iter``——真实调用点只在 legacy 体内）
        ⇒ 现存 **9 个**。
        """
        from agentnodes.kernel.agent.loop.core import AgentLoop

        expected = [
            "_handle_iteration_timeout",
            "_handle_attempt_timeout",
            "_finalize_metrics",
            "_run_claim_validation",
            "_fire_hooks",
            "_afire_hooks",
            "_emit",
            "_trace_and_emit",
            "emit_tool_progress",
        ]
        assert len(expected) == 9
        missing = [m for m in expected if not hasattr(AgentLoop, m)]
        assert not missing, f"AgentLoop 缺少方法: {missing}"

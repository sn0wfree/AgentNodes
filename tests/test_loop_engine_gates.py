"""LoopEngine 闸位语义门禁（P1-1 / P1-2 补测批 · 2026-12-03）。

依据：``docs/design/test-coverage-audit-and-plan-20261203.md`` §5-P1。

**为什么补这里**：``kernel/agent/loop/engine.py`` 实测覆盖 76.7%（319 语句 /
68 未覆盖），缺口**集中在闸位分派分支**——而这些分支正是

- 阶段 2 骨架瘦身（``docs/design/agent-loop-intrusion-map-20261203.md``）
  的主改造面；
- 缺口 A/B 裁决（2026-12-03，本轮刚改的熔断 pre_act 迁移与 attempt
  超时分类）的落点。

回归保护价值最高且**零外部依赖**（不需模型 / 网络 / spawn），
所以做成引擎级单元测试：假 handler + 假 decider 直接驱动 ``LoopEngine``。

覆盖目标（按未覆盖行定位）：

| 组 | 目标分支 | 断言要点 |
|---|---|---|
| pre_act | STOP 跳过工具 / CONTINUE+熔断标记回灌 | 工具**不执行** + breaker 错误以 tool 消息回灌（模型可见） |
| after_act | EXIT / STOP | EXIT → ``finished_reason="exit"`` + ``_ending_emitted``；STOP → ``stop_reason`` |
| after_observe | EXIT / STOP | 第四闸分派（默认零 decider，运行时零变化） |
| REASON/ACT | 步骤失败 + 引擎级异常兜底 | error 事件 + ``result.error`` + ``stop_reason="error"`` |
| precheck | budget 映射守卫 | ``budget*`` → ``finished_reason="budget"``；``decider_*`` **不**映射 |
| 协议 | 异步 decider / 异步 handler | ``handle`` 返回 coroutine 时被 await（否则拿到 coroutine 当 output） |
| HITL | pause → resume → 闸位重跑 | 恢复值进循环（``ctx.resume_value``）+ 单次挂起不变量 |

诚实边界：这些是**引擎级**契约测试，不覆盖 ``AgentLoop`` 装配层
（``_build_engine`` / adapters 的接线正确性）——后者由
``tests/test_loop_engine_equivalence.py`` 与
``tests/test_loop_gap_adjudication.py`` 覆盖真实装配路径。
"""

from __future__ import annotations

import asyncio
import threading
from typing import Any

import pytest

from agentnodes.foundation.llm import ToolCall
from agentnodes.kernel.agent._core_types import StepResult
from agentnodes.kernel.agent.loop.core import LoopResult
from agentnodes.kernel.agent.loop.engine import (
    LoopEngine,
    LoopEngineSpec,
)
from agentnodes.kernel.agent.policy.deciders import Decision
from agentnodes.kernel.agent.signals.pause import attach_pause
from agentnodes.kernel.agent.strategy.loop_context import LoopContext

# ── 测试替身 ─────────────────────────────────────────────────────────


class _Resp:
    """LLMResponse 替身（引擎只读 ``content`` / ``tool_calls``）。"""

    def __init__(self, content: str = "", tool_calls: list | None = None):
        self.content = content
        self.tool_calls = tool_calls or []

    def has_tool_calls(self) -> bool:
        return bool(self.tool_calls)


class _Handler:
    """假 handler（REASON / ACT 位）。

    可配：ok 输出 / fail / 抛异常 / 返回 coroutine（验 await 协议）。
    """

    def __init__(
        self,
        *,
        output: Any = None,
        outputs: list[Any] | None = None,
        error: str | None = None,
        exc: Exception | None = None,
        is_async: bool = False,
    ):
        self.output = output
        #: 逐次输出（多轮场景）；给了它就不再用 ``output``。
        self.outputs = list(outputs) if outputs is not None else None
        self.error = error
        self.exc = exc
        self.is_async = is_async
        self.calls: list[Any] = []

    def handle(self, input: Any, ctx: Any) -> Any:  # noqa: ANN401
        self.calls.append(input)
        if self.exc is not None:
            raise self.exc
        if self.is_async:
            return self._async_result()
        return self._result()

    def _result(self) -> StepResult:
        if self.error is not None:
            return StepResult.fail(self.error)
        if self.outputs is not None:
            return StepResult.ok(
                self.outputs.pop(0) if self.outputs else self.output
            )
        return StepResult.ok(self.output)

    async def _async_result(self) -> StepResult:
        return self._result()


class _Decider:
    """假 decider（闸位判定）。返回 ``(Decision, reason)``。"""

    def __init__(
        self,
        decision: Decision = Decision.PROCEED,
        reason: str | None = None,
        *,
        is_async: bool = False,
        on_decide=None,
        name: str = "fake",
    ):
        self.decision = decision
        self.reason = reason
        self.is_async = is_async
        self.on_decide = on_decide
        self._name = name
        self.calls = 0

    @property
    def name(self) -> str:
        return self._name

    def handle(self, input: Any, ctx: Any) -> Any:  # noqa: ANN401
        self.calls += 1
        if self.on_decide is not None:
            self.on_decide(input, ctx)
        if self.is_async:
            return self._async_result()
        return StepResult.ok((self.decision, self.reason))

    async def _async_result(self) -> StepResult:
        return StepResult.ok((self.decision, self.reason))


class _Hooks:
    """hooks 替身（记录生命周期回调）。"""

    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple]] = []

    async def before_run(self, state: Any) -> None:
        self.calls.append(("before_run", ()))

    async def before_iteration(self, state: Any, iteration: int) -> None:
        self.calls.append(("before_iteration", (iteration,)))

    async def after_iteration(self, state: Any, iteration: int) -> None:
        self.calls.append(("after_iteration", (iteration,)))

    async def after_run(self, state: Any, result: Any) -> None:
        self.calls.append(("after_run", ()))

    async def on_error(self, state: Any, error: Any) -> None:
        self.calls.append(("on_error", (error,)))

    def names(self) -> list[str]:
        return [c[0] for c in self.calls]


def _prepare(ctx: LoopContext, result: LoopResult | None = None):
    """prepare 回调：返回固定的 (state, result)，便于断言。"""

    def _prep(spec: LoopEngineSpec) -> tuple[LoopContext, LoopResult]:
        return ctx, result if result is not None else LoopResult()

    return _prep


def _make_engine(
    *,
    ctx: LoopContext | None = None,
    result: LoopResult | None = None,
    deciders: dict[str, list[Any]] | None = None,
    reasoner: Any = None,
    actor: Any = None,
    hooks: Any = None,
    finalize: Any = None,
) -> LoopEngine:
    ctx = ctx if ctx is not None else LoopContext(task="t")
    return LoopEngine(
        reasoner=reasoner,
        actor=actor,
        deciders=deciders or {},
        hooks=hooks,
        finalize=finalize,
        prepare=_prepare(ctx, result),
    )


async def _drain(engine: LoopEngine, **spec_kwargs) -> tuple[list[dict], Any]:
    """跑完 run_stream，返回 (事件列表, result)。"""
    spec = LoopEngineSpec(task="t", **spec_kwargs)
    events: list[dict] = []
    async for ev in engine.run_stream(spec):
        events.append(ev)
    return events, engine._last_result


def _types(events: list[dict]) -> list[str]:
    return [e.get("type") for e in events]


# ── 1. pre_act 闸（缺口 A 的落点）───────────────────────────────────


class TestPreActGate:
    """pre_act 闸：工具执行**前**的判定位。"""

    async def test_stop_skips_tool_execution(self):
        """pre_act STOP → 工具不执行（ACT 位被跳过）+ stop_reason 落 reason。"""
        actor = _Handler(output={"tool_hashes": []})
        reasoner = _Handler(output=_Resp("hello"))
        eng = _make_engine(
            deciders={"pre_act": [_Decider(Decision.STOP, "pre_act_gate")]},
            reasoner=reasoner,
            actor=actor,
        )
        events, result = await _drain(eng, max_iterations=3)

        assert actor.calls == [], "pre_act STOP 必须跳过工具执行"
        assert len(reasoner.calls) == 1, "STOP 后不再进入下一轮"
        assert result.stop_reason == "pre_act_gate"
        assert _types(events)[-1] == "done"
        assert events[-1]["stop_reason"] == "pre_act_gate"

    async def test_stop_without_reason_uses_default(self):
        """reason 为空 → stop_reason 落默认 "pre_act"。"""
        actor = _Handler(output={"tool_hashes": []})
        eng = _make_engine(
            deciders={"pre_act": [_Decider(Decision.STOP, None)]},
            reasoner=_Handler(output=_Resp("hello")),
            actor=actor,
        )
        _, result = await _drain(eng, max_iterations=3)
        assert actor.calls == []
        assert result.stop_reason == "pre_act"

    async def test_continue_with_breaker_flag_feeds_error_back(self):
        """CONTINUE + 熔断标记 → 错误结果**双线回灌**（模型必须知道被跳过）。

        legacy 语义（core.py:1466-1472）：熔断打开时把「本轮 tool_calls
        被熔断跳过」以错误 tool 消息回灌，否则模型会在同一处反复尝试。
        """
        tc = ToolCall(id="c1", name="danger", arguments={})
        ctx = LoopContext(task="t")
        reasoner = _Handler(outputs=[_Resp("", [tc]), _Resp("", [tc])])
        actor = _Handler(output={"tool_hashes": []})

        def _mark(input, c):  # noqa: ANN001, ANN202
            c.metadata["circuit_breaker_open"] = True

        eng = _make_engine(
            ctx=ctx,
            deciders={"pre_act": [_Decider(Decision.CONTINUE, "circuit_breaker_open", on_decide=_mark)]},
            reasoner=reasoner,
            actor=actor,
        )
        _, result = await _drain(eng, max_iterations=2)

        assert actor.calls == [], "熔断打开时工具不得执行"
        assert len(reasoner.calls) == 2
        # 双线回灌：state.messages（模型下一轮可见）+ result.messages（对外）
        tool_msgs = [m for m in result.messages if m.get("role") == "tool"]
        assert len(tool_msgs) == 2, "每轮熔断都回灌一条错误结果"
        assert "circuit breaker" in str(tool_msgs[0].get("content"))
        assert tool_msgs[0].get("tool_call_id") == "c1"
        assert ctx.messages == result.messages, "双线必须同序列"
        # 标记被消费（读并清除）
        assert "circuit_breaker_open" not in ctx.metadata
        # 熔断一直 CONTINUE → 永不进入 ACT → 循环按上限收尾
        assert result.finished_reason == "max_iter"

    async def test_continue_without_flag_injects_nothing(self):
        """CONTINUE 但无熔断标记 → 不注入任何 tool 消息（普通续跑语义）。"""
        tc = ToolCall(id="c1", name="probe", arguments={})
        ctx = LoopContext(task="t")
        reasoner = _Handler(outputs=[_Resp("", [tc]), _Resp("done")])
        actor = _Handler(output={"tool_hashes": []})
        eng = _make_engine(
            ctx=ctx,
            deciders={"pre_act": [_Decider(Decision.CONTINUE, "goal_continuation")]},
            reasoner=reasoner,
            actor=actor,
        )
        _, result = await _drain(eng, max_iterations=3)

        assert actor.calls == [], "CONTINUE 跳过本轮 ACT"
        assert result.messages == [], "无熔断标记时不得回灌错误消息"


# ── 2. after_act 闸（EXIT / STOP）───────────────────────────────────


class TestAfterActGate:
    """after_act 闸：工具结果入消息后的判定位。"""

    async def test_exit_sets_exit_reason_and_ending_emitted(self):
        """EXIT → ``finished_reason="exit"`` + ``_ending_emitted``（三件套让位）。"""
        ctx = LoopContext(task="t")
        actor = _Handler(output={"tool_hashes": ["h1"]})
        eng = _make_engine(
            ctx=ctx,
            deciders={"after_act": [_Decider(Decision.EXIT, "no_progress")]},
            reasoner=_Handler(output=_Resp("", [ToolCall(id="c1", name="t", arguments={})])),
            actor=actor,
        )
        _, result = await _drain(eng, max_iterations=3)

        assert result.finished_reason == "exit"
        assert result.stop_reason == "no_progress"
        assert getattr(ctx, "_ending_emitted", False) is True

    async def test_exit_does_not_overwrite_existing_finished_reason(self):
        """EXIT **不覆盖**已写好的 finished_reason（审批闸语义优先）。"""
        result = LoopResult(finished_reason="user_rejected")
        actor = _Handler(output={"tool_hashes": []})
        eng = _make_engine(
            result=result,
            deciders={"after_act": [_Decider(Decision.EXIT, "no_progress")]},
            reasoner=_Handler(output=_Resp("x")),
            actor=actor,
        )
        _, res = await _drain(eng, max_iterations=3)
        assert res.finished_reason == "user_rejected"

    async def test_stop_sets_stop_reason(self):
        """STOP → ``stop_reason`` 落 reason；为空则落默认 "after_act"。"""
        actor = _Handler(output={"tool_hashes": []})
        eng = _make_engine(
            deciders={"after_act": [_Decider(Decision.STOP, "tool_failed")]},
            reasoner=_Handler(output=_Resp("x")),
            actor=actor,
        )
        _, result = await _drain(eng, max_iterations=3)
        assert result.stop_reason == "tool_failed"

    async def test_stop_without_reason_uses_default(self):
        actor = _Handler(output={"tool_hashes": []})
        eng = _make_engine(
            deciders={"after_act": [_Decider(Decision.STOP, None)]},
            reasoner=_Handler(output=_Resp("x")),
            actor=actor,
        )
        _, result = await _drain(eng, max_iterations=3)
        assert result.stop_reason == "after_act"

    async def test_record_hashes_reach_decider(self):
        """本轮 tool hashes 通过 ``record`` 喂进 decider（no-progress 窗口维护）。

        闸位 payload 是 **actor 的输出**（整块 dict），hashes 走另一条
        入口（``record``）——两条路径都钉住，防止只实现其一。
        """
        seen: list[list] = []
        payloads: list[Any] = []

        class _RecordingDecider(_Decider):
            def record(self, ctx: Any, hash_value: str) -> None:
                seen.append(hash_value)

        def _capture(input, ctx):  # noqa: ANN001, ANN202
            payloads.append(input)

        actor = _Handler(output={"tool_hashes": ["h1", "h2"]})
        eng = _make_engine(
            deciders={
                "after_act": [_RecordingDecider(Decision.CONTINUE, None, on_decide=_capture)],
            },
            reasoner=_Handler(output=_Resp("x")),
            actor=actor,
        )
        await _drain(eng, max_iterations=1)
        assert seen == ["h1", "h2"], "tool hashes 未喂进 decider.record"
        assert payloads and payloads[0]["tool_hashes"] == ["h1", "h2"]

    async def test_decider_without_record_is_skipped(self):
        """没有 ``record`` 的 decider 直接跳过（不报错、不中断）。"""
        actor = _Handler(output={"tool_hashes": ["h1"]})
        eng = _make_engine(
            deciders={"after_act": [_Decider(Decision.CONTINUE, None)]},
            reasoner=_Handler(output=_Resp("x")),
            actor=actor,
        )
        _, result = await _drain(eng, max_iterations=1)
        assert result.error is None


# ── 3. after_observe 闸（第四闸）────────────────────────────────────


class TestAfterObserveGate:
    """after_observe 闸：默认零 decider（运行时零变化），这里钉住分派语义。"""

    async def test_exit_sets_exit_reason(self):
        ctx = LoopContext(task="t")
        actor = _Handler(output={"tool_hashes": []})
        eng = _make_engine(
            ctx=ctx,
            deciders={"after_observe": [_Decider(Decision.EXIT, "halt")]},
            reasoner=_Handler(output=_Resp("x")),
            actor=actor,
        )
        _, result = await _drain(eng, max_iterations=3)
        assert result.stop_reason == "halt"
        assert result.finished_reason == "exit"

    async def test_stop_sets_stop_reason(self):
        actor = _Handler(output={"tool_hashes": []})
        eng = _make_engine(
            deciders={"after_observe": [_Decider(Decision.STOP, "quota")]},
            reasoner=_Handler(output=_Resp("x")),
            actor=actor,
        )
        _, result = await _drain(eng, max_iterations=3)
        assert result.stop_reason == "quota"


# ── 4. 失败分类（REASON / ACT / 引擎级兜底）─────────────────────────


class TestFailureClassification:
    """失败必须落到「error」出口，且 ``on_error`` 可观测。

    **观察项（未修，留阶段 2）**：三条失败分支只写 ``state.stop_reason``，
    **不写** ``result.stop_reason``（其余分支都写）→ 调用方从 result 读
    终止原因是拿不到 "error"（done 事件里的 stop_reason 是对的）。
    本组用例断言 ``state.stop_reason``（当前契约），不对 result 侧做断言，
    以免将来统一时被误判为回归。
    """

    async def test_reason_failure_emits_error_event(self):
        hooks = _Hooks()
        ctx = LoopContext(task="t")
        eng = _make_engine(
            ctx=ctx,
            reasoner=_Handler(error="llm boom"),
            actor=_Handler(output={}),
            hooks=hooks,
        )
        events, result = await _drain(eng, max_iterations=3)

        assert "error" in _types(events)
        err_ev = [e for e in events if e.get("type") == "error"][0]
        assert err_ev["message"] == "llm boom"
        assert result.error == "llm boom"
        assert ctx.stop_reason == "error"
        assert "on_error" in hooks.names()

    async def test_actor_failure_emits_error_event(self):
        hooks = _Hooks()
        ctx = LoopContext(task="t")
        eng = _make_engine(
            ctx=ctx,
            reasoner=_Handler(output=_Resp("x")),
            actor=_Handler(error="tool boom"),
            hooks=hooks,
        )
        events, result = await _drain(eng, max_iterations=3)

        err_ev = [e for e in events if e.get("type") == "error"][0]
        assert err_ev["message"] == "tool boom"
        assert result.error == "tool boom"
        assert ctx.stop_reason == "error"
        assert "on_error" in hooks.names()

    async def test_engine_level_exception_is_captured(self):
        """handler 抛异常 → 引擎级兜底（error 事件 + error 文本），不外泄。"""
        hooks = _Hooks()
        ctx = LoopContext(task="t")
        eng = _make_engine(
            ctx=ctx,
            reasoner=_Handler(exc=RuntimeError("kaboom")),
            actor=_Handler(output={}),
            hooks=hooks,
        )
        events, result = await _drain(eng, max_iterations=3)

        err_ev = [e for e in events if e.get("type") == "error"][0]
        assert "kaboom" in err_ev["message"]
        assert result.error is not None and "kaboom" in result.error
        assert ctx.stop_reason == "error"
        assert "on_error" in hooks.names()

    async def test_reason_failure_preserves_context_overflow_attribution(self):
        """压缩安全网停机：reason 步骤失败时 state/result/done 均保留 context_overflow。"""

        class _OverflowFailHandler:
            def handle(self, input: Any, state: Any) -> StepResult:
                state.stop_reason = "context_overflow"
                return StepResult.fail("context_overflow: 仍超出阈值")

        hooks = _Hooks()
        ctx = LoopContext(task="t")
        eng = _make_engine(
            ctx=ctx,
            reasoner=_OverflowFailHandler(),
            actor=_Handler(output={}),
            hooks=hooks,
        )
        events, result = await _drain(eng, max_iterations=3)

        assert ctx.stop_reason == "context_overflow"
        assert result.stop_reason == "context_overflow"
        assert "context_overflow" in (result.error or "")
        assert _types(events)[-1] == "done"
        assert events[-1]["stop_reason"] == "context_overflow"
        assert "on_error" in hooks.names()

    async def test_reason_failure_without_overflow_still_sets_error(self):
        hooks = _Hooks()
        ctx = LoopContext(task="t")
        eng = _make_engine(
            ctx=ctx,
            reasoner=_Handler(error="llm boom"),
            actor=_Handler(output={}),
            hooks=hooks,
        )
        events, result = await _drain(eng, max_iterations=3)
        assert ctx.stop_reason == "error"
        assert result.stop_reason in (None, "error")  # 普通失败不伪造成 context_overflow
        assert events[-1]["stop_reason"] == "error"


# ── 5. budget 映射守卫（precheck STOP）──────────────────────────────


class TestBudgetMapping:
    """``_apply_budget_finished`` 的两条分支。"""

    async def test_budget_reason_maps_to_budget(self):
        eng = _make_engine(
            deciders={"precheck": [_Decider(Decision.STOP, "budget_exceeded")]},
            reasoner=_Handler(output=_Resp("x")),
        )
        _, result = await _drain(eng, max_iterations=3)
        assert result.finished_reason == "budget"

    async def test_decider_prefix_is_not_mapped_to_budget(self):
        """``decider_*`` 前缀 = 裁判崩溃，**不是**预算超支（守卫）。"""
        eng = _make_engine(
            deciders={"precheck": [_Decider(Decision.STOP, "decider_budget")]},
            reasoner=_Handler(output=_Resp("x")),
        )
        _, result = await _drain(eng, max_iterations=3)
        assert result.finished_reason != "budget"
        assert result.finished_reason == "stop"


# ── 6. 文本终答（after_reason STOP）────────────────────────────────


class TestTextFinal:
    async def test_after_reason_stop_finalizes_text(self):
        """after_reason STOP → 文本终答落 answer / final_content。"""
        eng = _make_engine(
            deciders={"after_reason": [_Decider(Decision.STOP, "final_text")]},
            reasoner=_Handler(output=_Resp("最终答案")),
        )
        events, result = await _drain(eng, max_iterations=3)
        assert result.answer == "最终答案"
        assert result.final_content == "最终答案"
        assert result.stop_reason == "final_text"
        assert _types(events)[-1] == "done"


# ── 7. async 协议（handle 返回 coroutine）──────────────────────────


class TestAsyncProtocol:
    async def test_async_decider_is_awaited(self):
        """decider.handle 返回 coroutine → 必须 await（否则拿到 coroutine 当裁决）。"""
        eng = _make_engine(
            deciders={"after_reason": [_Decider(Decision.STOP, "final_text", is_async=True)]},
            reasoner=_Handler(output=_Resp("x")),
        )
        _, result = await _drain(eng, max_iterations=3)
        assert result.stop_reason == "final_text"

    async def test_async_handler_is_awaited(self):
        """handler.handle 返回 coroutine → 必须 await。"""
        reasoner = _Handler(output=_Resp("异步答案"), is_async=True)
        eng = _make_engine(
            deciders={"after_reason": [_Decider(Decision.STOP, "final_text")]},
            reasoner=reasoner,
        )
        _, result = await _drain(eng, max_iterations=3)
        assert result.answer == "异步答案"


# ── 8. HITL pause / resume ─────────────────────────────────────────


class TestPauseResume:
    """挂起 → 恢复值进循环 → 闸位重跑（H1 原语，阶段 2 S3 的落点）。"""

    async def test_pause_blocks_until_resumed_then_reruns_gate(self):
        ctx = LoopContext(task="t")
        attach_pause(ctx)
        seen_resume: list[Any] = []

        def _pause_then_resume(input, c):  # noqa: ANN001, ANN202
            handle = c.pause("需要人工判断", {"k": "v"}, timeout_s=5.0)
            if handle is None:
                # 第二次调用（恢复后重跑闸位）：resume_value 已进循环
                seen_resume.append(c.resume_value)
                return
            # 另一线程恢复（跨线程 resume 是设计支持的用法）
            threading.Timer(
                0.05, lambda: handle.resume({"decision": "approve"}),
            ).start()

        decider = _Decider(Decision.STOP, "resumed", on_decide=_pause_then_resume)
        eng = _make_engine(
            ctx=ctx,
            deciders={"precheck": [decider]},
            reasoner=_Handler(output=_Resp("x")),
        )
        events, result = await _drain(eng, max_iterations=3)

        # 挂起事件被 yield（外部观察者据此 resume）
        pause_evs = [e for e in events if e.get("type") == "pause"]
        assert pause_evs, "挂起必须产出 pause 事件"
        assert pause_evs[0]["reason"] == "需要人工判断"
        assert pause_evs[0]["payload"] == {"k": "v"}
        # 恢复值进循环（decider 重跑时读到）
        assert seen_resume == [{"decision": "approve"}]
        assert ctx.resume_value == {"decision": "approve"}
        # 闸位重跑后按新裁决分派
        assert result.stop_reason == "resumed"
        assert decider.calls == 2, "恢复后必须重跑该闸位"

    async def test_pause_is_single_shot(self):
        """单次挂起不变量：恢复后同一 handle 不得再次挂起。"""
        ctx = LoopContext(task="t")
        attach_pause(ctx)
        handles: list[Any] = []

        def _pause_once(input, c):  # noqa: ANN001, ANN202
            handle = c.pause("只挂一次", timeout_s=5.0)
            if handle is not None:
                handles.append(handle)
                threading.Timer(0.05, lambda: handle.resume("ok")).start()

        eng = _make_engine(
            ctx=ctx,
            deciders={"precheck": [_Decider(Decision.STOP, "after_resume", on_decide=_pause_once)]},
            reasoner=_Handler(output=_Resp("x")),
        )
        _, result = await _drain(eng, max_iterations=3)
        assert len(handles) == 1, "同一运行只允许一次挂起"
        assert result.stop_reason == "after_resume"


# ── 9. 生命周期钩子 ─────────────────────────────────────────────────


class TestHooks:
    async def test_lifecycle_hook_order(self):
        hooks = _Hooks()
        actor = _Handler(output={"tool_hashes": []})
        eng = _make_engine(
            deciders={"after_reason": [_Decider(Decision.STOP, "final_text")]},
            reasoner=_Handler(output=_Resp("x")),
            actor=actor,
            hooks=hooks,
        )
        await _drain(eng, max_iterations=3)
        names = hooks.names()
        assert names[0] == "before_run"
        assert names[-1] == "after_run"
        assert "before_iteration" in names
        assert "after_iteration" in names


# ── 10. P1-06 取消收尾 / P1-07 续跑标志一次性 ────────────────────────


class _BlockingReasoner:
    """REASON 位：挂起直到被取消（模拟 LLM 流卡住时 attempt 被取消）。"""

    def __init__(self) -> None:
        self.started = asyncio.Event()

    async def handle(self, input: Any, ctx: Any) -> Any:
        self.started.set()
        await asyncio.Event().wait()


class _PingReasoner:
    """REASON 位：先压一条 pending 事件让引擎在循环中 yield，再返回响应。"""

    def handle(self, input: Any, ctx: Any) -> Any:
        pending = getattr(ctx, "_event_pending", None)
        if pending is None:
            pending = []
            ctx._event_pending = pending
        pending.append({"type": "ping"})
        return StepResult.ok(_Resp("x"))


class _FlagOnceReasoner:
    """REASON 位：仅第一轮置 injector_continued（模拟注入器只续跑一次）。"""

    def __init__(self) -> None:
        self.calls = 0

    def handle(self, input: Any, ctx: Any) -> Any:
        self.calls += 1
        if self.calls == 1:
            ctx.metadata["injector_continued"] = True
        return StepResult.ok(_Resp("x"))


class TestCancellationFinalize:
    """P1-06：取消（CancelledError）不得跳过 FINALIZE / after_run / done。"""

    async def test_cancel_runs_finalize_after_run_and_done_then_reraises(self):
        hooks = _Hooks()
        finalized: list[Any] = []
        reasoner = _BlockingReasoner()
        eng = _make_engine(
            reasoner=reasoner,
            actor=_Handler(output={"tool_hashes": []}),
            hooks=hooks,
            finalize=lambda state, result: finalized.append(result),
        )
        events: list[dict] = []

        async def _consume() -> None:
            async for ev in eng.run_stream(LoopEngineSpec(task="t", max_iterations=2)):
                events.append(ev)

        task = asyncio.create_task(_consume())
        await reasoner.started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

        assert finalized, "取消后 finalize 必须执行"
        assert "after_run" in hooks.names(), "取消后 after_run 钩子必须触发"
        done = [e for e in events if e.get("type") == "done"]
        assert len(done) == 1, "取消后必须恰好发一次 done 事件"
        assert done[0]["stop_reason"] == "cancelled"
        assert eng._last_result is not None
        assert eng._last_result.stop_reason == "cancelled"

    async def test_generator_close_mid_loop_still_finalizes(self):
        hooks = _Hooks()
        finalized: list[Any] = []
        eng = _make_engine(
            reasoner=_PingReasoner(),
            actor=_Handler(output={"tool_hashes": []}),
            hooks=hooks,
            finalize=lambda state, result: finalized.append(result),
        )
        gen = eng.run_stream(LoopEngineSpec(task="t", max_iterations=2))
        first = await gen.__anext__()
        assert first["type"] == "ping"
        await gen.aclose()  # 消费方提前关闭 → GeneratorExit 路径，不得 RuntimeError
        assert finalized, "GeneratorExit 也必须执行 finalize"
        assert "after_run" in hooks.names()


class TestInjectorContinuationFlag:
    """P1-07：injector_continued 是一次性信号，读后清除。"""

    def test_decider_consumes_flag_once(self):
        from agentnodes.kernel.agent.policy.deciders import InjectorContinuationDecider

        ctx = LoopContext(task="t")
        ctx.metadata["injector_continued"] = True
        dec = InjectorContinuationDecider()
        assert dec.decide(None, ctx) == (Decision.CONTINUE, "injector_continued")
        assert "injector_continued" not in ctx.metadata
        assert dec.decide(None, ctx) == (Decision.PROCEED, None)

    async def test_flag_does_not_force_continue_forever(self):
        from agentnodes.kernel.agent.policy.deciders import InjectorContinuationDecider

        reasoner = _FlagOnceReasoner()
        eng = _make_engine(
            reasoner=reasoner,
            actor=_Handler(output={"tool_hashes": []}),
            deciders={
                "after_reason": [
                    InjectorContinuationDecider(),
                    _Decider(Decision.STOP, "final_text"),
                ],
            },
        )
        events, result = await _drain(eng, max_iterations=5)
        assert reasoner.calls == 2, "第一轮续跑后标志应清除，第二轮走 STOP 而不是继续到上限"
        assert result.stop_reason == "final_text"
        assert _types(events)[-1] == "done"


if __name__ == "__main__":  # pragma: no cover
    pytest.main([__file__, "-q"])

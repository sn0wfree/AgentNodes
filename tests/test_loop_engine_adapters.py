"""LoopEngine 绑定层（engine_adapters）接线契约门禁（P1-1 · 2026-12-04）。

依据：``docs/design/test-round2-execution-plan-20261204.md`` §2 与
[第二轮审计](./test-coverage-audit-and-plan-20261203.md) §11-P1-1。

**为什么补这里**：``kernel/agent/loop/engine_adapters.py`` 是**阶段 2
骨架瘦身的装配面**——6 个 adapter（Reasoner/Actor/Prepare/
IterationStart/Hooks/Finalize）是 ``AgentLoop`` 能力进入 ``LoopEngine``
的唯一通道，阶段 2 的每个改动（退役 legacy、注入器收编、预算 Hook）
都会碰它。当前覆盖 80.4%（33/180 未覆盖）。

**测试形态**：最小假 loop（duck-typing，不建真 ``AgentLoop``）逐个驱动
adapter；``_make_strategy_ctx`` 用**真函数**（它只读 loop 的
``_budget_tokens`` / ``_budget_cost_usd`` 两个私有字段）。

钉住的契约（全部标注源码依据）：

- **messages 回写**（Reasoner/Actor，``engine_adapters`` :92-98 的
  V2 修）——``_make_strategy_ctx`` 是浅拷贝，步骤往副本 append，
  不回写 = assistant/tool 轮丢失 → MiniMax 400 事故类；
- 预算记账在 after_reason 闸**之前**同步进 ``ctx.tokens_used``
  （批次 13 翻默认后预算失效的根因）；
- 注入器 order 分支（order==0 per-iteration / order>=100 post-response
  仅无 tool_calls 时 / True → ``injector_continued``）+ 异常吞没；
- Prepare 的失败契约 = **raise**（不走 ``_call_step`` 降级）；
- Hooks 的 ``before_iteration`` **必须为空**（llm_call step 内部已发）
  与 ``after_run`` **幂等**（``_after_run_fired``）；
- Finalize 的 ``max_iter`` 文案、收尾三件套幂等（``_ending_emitted``）、
  ``budget_exhausted`` 补发。

诚实边界：不覆盖引擎本体（``tests/test_loop_engine_gates.py``）与
双引擎等价性（``tests/test_loop_engine_equivalence.py``）——本文件只钉
「adapter 把 loop 的什么接到了引擎的什么」。
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from agentnodes.foundation.llm import LLMResponse, ToolCall
from agentnodes.kernel.agent._core_types import StepResult, maybe_await
from agentnodes.kernel.agent.loop.core import (
    WRAP_UP_NUDGE_TEXT,
    LoopResult,
)
from agentnodes.kernel.agent.loop.engine_adapters import (
    LoopActor,
    LoopFinalize,
    LoopHooks,
    LoopIterationStart,
    LoopPrepare,
    LoopReasoner,
)
from agentnodes.kernel.agent.strategy.loop_context import LoopContext

# ── 假件 ─────────────────────────────────────────────────────────────


def text_resp(content: str = "") -> LLMResponse:
    return LLMResponse(content=content, tool_calls=[], finish_reason="stop")


def tool_resp(name: str = "probe", **arguments: Any) -> LLMResponse:
    return LLMResponse(
        content="",
        tool_calls=[ToolCall(id="c1", name=name, arguments=dict(arguments))],
        finish_reason="tool_calls",
    )


def _llm_step(resp: LLMResponse, *, mutate: Any = None) -> _Step:
    """假 llm_call step，匹配**真实 DefaultLLMCallStep 的成功契约**：

    成功时把 response 写进瞬时 ctx（``ctx.response = response``，
    llm_call.py:78）——adapter :122 无条件读 ``llm_ctx.response``，
    假件不写就会 AttributeError。
    """

    def _handle(ctx: Any) -> StepResult:
        ctx.response = resp
        if mutate is not None:
            mutate(ctx)
        return StepResult.ok(resp)

    return _Step("llm_call", _handle)


class _Step:
    """假 strategy step：行为可注入，记录收到的 ctx。"""

    def __init__(self, name: str, behavior: Any = None):
        self.name = name
        self._behavior = behavior
        self.seen_ctx: list[Any] = []

    def handle(self, input: Any, ctx: Any) -> Any:
        self.seen_ctx.append(ctx)
        if self._behavior is not None:
            return self._behavior(ctx)
        return StepResult.ok(None)


class _FakeStrategy:
    def __init__(
        self,
        *,
        compaction: Any | None = None,
        llm_call: Any | None = None,
        tool_execution: Any | None = None,
        pre_run: Any | None = None,
        finalization: Any | None = None,
    ) -> None:
        # 默认 compaction 匹配**真实 step 的成功契约**：
        # 成功 ⇒ output = {"messages": [...]}（adapter 无条件取
        # output["messages"]，engine_adapters :65）——假件不得弱化。
        self.compaction = compaction or _Step(
            "compaction",
            lambda ctx: StepResult.ok({"messages": list(ctx.messages)}),
        )
        self.llm_call = llm_call or _Step("llm_call")
        self.tool_execution = tool_execution or _Step("tool_execution")
        self.pre_run = pre_run or _Step("pre_run")
        self.finalization = finalization or _Step("finalization")


class _Injector:
    def __init__(
        self,
        order: int,
        *,
        per_iteration: bool = False,
        post_response: bool = False,
        exc: Exception | None = None,
    ) -> None:
        self.order = order
        self._per_iteration = per_iteration
        self._post_response = post_response
        self._exc = exc
        self.calls: list[str] = []

    def inject_per_iteration(self, loop: Any, messages: list) -> None:
        self.calls.append("per_iteration")
        if self._exc is not None:
            raise self._exc

    def inject_post_response(
        self, loop: Any, response: Any, messages: list,
        result: Any, iteration: int,
    ) -> bool:
        self.calls.append("post_response")
        if self._exc is not None:
            raise self._exc
        return self._post_response


class _FakeLoop:
    """最小假 loop：只提供 adapter 触碰的成员（全 duck-typing）。"""

    def __init__(self, *, strategy: Any | None = None) -> None:
        self._strategy = strategy or _FakeStrategy()
        self._injectors: list[Any] = []
        self._budget_tokens = 0
        self._budget_cost_usd = 0.0
        self.session_id = "sess-1"
        self.max_iterations = 10
        self._wrap_up_nudge = False
        self._wrap_up_ratio = 0.8
        self._trace_writer: Any = None
        self._subagent_count = [0]
        # 观察点
        self.hooks_fired: list[tuple[str, tuple]] = []
        self.emitted: list[tuple[str, Any]] = []
        self.traced: list[tuple[str, Any]] = []
        self.git_commits: list[tuple] = []
        self.attempt_checks: list[tuple] = []
        self.budget_records: list[Any] = []
        self.inbox_drained: list[list] = []

    async def _call_step(self, step: Any, ctx: Any) -> StepResult:
        # 与真 _call_step 同契约：handle(None, ctx) + maybe_await
        return await maybe_await(step.handle(None, ctx))

    def _drain_inbox(self, messages: list) -> None:
        self.inbox_drained.append(list(messages))

    def _record_budget_usage(self, response: Any, t0: float) -> None:
        self.budget_records.append(response)
        self._budget_tokens = 321

    def _build_hook_context(self, iteration: int, messages: list) -> dict:
        return {"iteration": iteration, "messages": len(messages)}

    async def _afire_hooks(self, name: str, *args: Any) -> None:
        self.hooks_fired.append((name, args))

    def _trace_and_emit(self, kind: str, payload: Any = None) -> None:
        self.traced.append((kind, payload))
        self.emitted.append((kind, payload))

    def _emit(self, kind: str, data: Any = None) -> None:
        self.emitted.append((kind, data))

    def _git_commit(self, task: str, result: Any) -> None:
        self.git_commits.append((task, result))

    def _check_attempt_timeout(self, *args: Any) -> None:
        self.attempt_checks.append(args)

    def _effective_max_iterations(self) -> int:
        return self.max_iterations


class _FakeTraceWriter:
    def __init__(self) -> None:
        self.path = "/tmp/trace.jsonl"
        self.closed = False

    def close(self) -> None:
        self.closed = True


def _run(coro: Any) -> Any:
    return asyncio.run(coro)


# ── 1. LoopReasoner ─────────────────────────────────────────────────


class TestLoopReasoner:
    def test_messages_rebind_from_llm_step_copy(self):
        """llm_call step 往**副本** append 的 assistant 轮必须回到 ctx.messages。

        这是 MiniMax 400 事故的防线（engine_adapters :92-98 V2 修）：
        `_make_strategy_ctx` 是浅拷贝，不 rebind = 序列缺 assistant 轮。
        """
        loop = _FakeLoop()

        loop._strategy.llm_call = _llm_step(text_resp("hi"), mutate=lambda c: (
            c.messages.append({"role": "assistant", "content": "hi"})
        ))
        ctx = LoopContext(task="t", messages=[{"role": "user", "content": "q"}])

        _run(LoopReasoner(loop).handle(None, ctx))

        roles = [m["role"] for m in ctx.messages]
        assert roles == ["user", "assistant"], (
            "assistant 轮丢在副本里 = provider 序列缺轮（MiniMax 400 类）"
        )
        assert ctx.response is not None

    def test_compaction_success_replaces_messages(self):
        loop = _FakeLoop()
        replaced = [{"role": "system", "content": "compacted"}]
        loop._strategy.compaction = _Step(
            "compaction", lambda ctx: StepResult.ok({"messages": replaced}),
        )
        ctx = LoopContext(task="t", messages=[{"role": "user", "content": "q"}])
        _run(LoopReasoner(loop).handle(None, ctx))
        assert ctx.messages == replaced

    def test_compaction_failure_is_swallowed(self):
        """compaction 失败 → 吞没：messages 保持原值，LLM 调用继续。"""
        loop = _FakeLoop()
        original = [{"role": "user", "content": "q"}]
        loop._strategy.compaction = _Step(
            "compaction", lambda ctx: StepResult.fail("boom"),
        )
        ctx = LoopContext(task="t", messages=list(original))
        r = _run(LoopReasoner(loop).handle(None, ctx))
        assert r.success is True
        assert ctx.messages == original, "失败吞没：不得替换 messages"

    def test_compaction_safety_net_failure_stops_reasoner(self):
        """压缩安全网停机：不吞没继续调 LLM，stop_reason 保留 context_overflow。"""
        loop = _FakeLoop()
        original = [{"role": "user", "content": "q"}]
        llm = _llm_step(text_resp("should not be called"))

        def _fail(ctx):
            ctx.should_stop = True
            ctx.stop_reason = "context_overflow"
            return StepResult.fail("context_overflow: 仍超出阈值")

        loop._strategy.compaction = _Step("compaction", _fail)
        loop._strategy.llm_call = llm
        ctx = LoopContext(task="t", messages=list(original))
        r = _run(LoopReasoner(loop).handle(None, ctx))
        assert r.success is False
        assert "context_overflow" in (r.error or "")
        assert ctx.should_stop is True
        assert ctx.stop_reason == "context_overflow"
        assert llm.seen_ctx == [], "安全网停机后不能再发 LLM 请求"
        assert ctx.messages == original

    def test_llm_step_failure_sets_stop_signal(self):
        loop = _FakeLoop()
        loop._strategy.llm_call = _Step(
            "llm_call", lambda ctx: StepResult.fail("error"),
        )
        ctx = LoopContext(task="t")
        _run(LoopReasoner(loop).handle(None, ctx))
        assert ctx.should_stop is True
        assert ctx.stop_reason == "step_llm_call"

    def test_none_response_sets_llm_no_response(self):
        loop = _FakeLoop()
        loop._strategy.llm_call = _Step(
            "llm_call", lambda ctx: StepResult.ok(None),
        )
        ctx = LoopContext(task="t")
        r = _run(LoopReasoner(loop).handle(None, ctx))
        assert ctx.should_stop is True
        assert ctx.stop_reason == "llm_no_response"
        assert r.output is None

    def test_budget_recorded_before_after_reason_gate(self):
        """记账 → 同步 ctx.tokens_used（after_reason 的 BudgetDecider 读它）。"""
        loop = _FakeLoop()
        loop._strategy.llm_call = _llm_step(text_resp("答案"))
        ctx = LoopContext(task="t")
        _run(LoopReasoner(loop).handle(None, ctx))
        assert loop.budget_records and loop.budget_records[0] is not None
        assert ctx.tokens_used == 321, "ctx.tokens_used 必须从 loop 私有字段同步"
        assert ctx.cost_usd == 0.0

    def test_per_iteration_injector_order_zero(self):
        loop = _FakeLoop()
        inj = _Injector(0, per_iteration=True)
        loop._injectors = [inj]
        ctx = LoopContext(task="t")
        _run(LoopReasoner(loop).handle(None, ctx))
        assert inj.calls == ["per_iteration"]
        assert loop.inbox_drained, "inbox drain 必须发生"

    def test_injector_exception_is_swallowed(self):
        """注入器抛异常被吞——注入器不得阻断循环。"""
        loop = _FakeLoop()
        loop._injectors = [_Injector(0, exc=RuntimeError("inj boom"))]
        ctx = LoopContext(task="t")
        r = _run(LoopReasoner(loop).handle(None, ctx))
        assert r.success is True

    def test_post_response_injector_only_without_tool_calls(self):
        """order>=100 注入器只在**无 tool_calls** 时被咨询。"""
        loop = _FakeLoop()
        inj = _Injector(100, post_response=True)
        loop._injectors = [inj]
        ctx = LoopContext(task="t")

        # 有 tool_calls → 不咨询
        loop._strategy.llm_call = _llm_step(tool_resp())
        _run(LoopReasoner(loop).handle(None, ctx))
        assert inj.calls == []

        # 无 tool_calls → 咨询；True → injector_continued
        loop2 = _FakeLoop()
        loop2._strategy.llm_call = _llm_step(text_resp("答案"))
        inj2 = _Injector(100, post_response=True)
        loop2._injectors = [inj2]
        ctx2 = LoopContext(task="t")
        _run(LoopReasoner(loop2).handle(None, ctx2))
        assert inj2.calls == ["post_response"]
        assert ctx2.metadata.get("injector_continued") is True

    def test_low_order_injector_not_consulted_post_response(self):
        """order < 100 的注入器不走 post-response 通道。"""
        loop = _FakeLoop()
        inj = _Injector(50, post_response=True)
        loop._injectors = [inj]
        loop._strategy.llm_call = _llm_step(text_resp("答案"))
        ctx = LoopContext(task="t")
        _run(LoopReasoner(loop).handle(None, ctx))
        assert inj.calls == []


# ── 2. LoopActor ────────────────────────────────────────────────────


class TestLoopActor:
    def test_messages_rebind_and_response_forwarded(self):
        loop = _FakeLoop()
        seen_response: list[Any] = []

        def _tools(ctx: Any) -> StepResult:
            seen_response.append(ctx.response)
            ctx.messages.append({"role": "tool", "tool_call_id": "c1",
                                 "content": "ok"})
            return StepResult.ok({"tool_hashes": ["h1"]})

        loop._strategy.tool_execution = _Step("tool_execution", _tools)
        resp = tool_resp()
        ctx = LoopContext(task="t", iteration=2, messages=[])
        ctx.result = LoopResult()

        out = _run(LoopActor(loop).handle(resp, ctx))

        assert seen_response == [resp], "ACT 的 input（response）必须进 step ctx"
        roles = [m["role"] for m in ctx.messages]
        assert roles == ["tool"], "tool 轮丢在副本里（400 事故类）"
        assert out.output == {"tool_hashes": ["h1"]}

    def test_attempt_timeout_check_called(self):
        loop = _FakeLoop()
        ctx = LoopContext(task="t", iteration=3)
        ctx.result = LoopResult()
        _run(LoopActor(loop).handle(tool_resp(), ctx))
        assert loop.attempt_checks == [(3, ctx.result)]

    def test_step_failure_sets_stop_signal(self):
        loop = _FakeLoop()
        loop._strategy.tool_execution = _Step(
            "tool_execution", lambda ctx: StepResult.fail("tool boom"),
        )
        ctx = LoopContext(task="t", iteration=1)
        ctx.result = LoopResult()
        _run(LoopActor(loop).handle(tool_resp(), ctx))
        assert ctx.should_stop is True
        assert ctx.stop_reason == "step_tool_execution"

    def test_empty_output_falls_back_to_shape(self):
        """step 无产出 → 兜底形状（引擎 after_act 闸读 tool_hashes 键）。"""
        loop = _FakeLoop()
        loop._strategy.tool_execution = _Step(
            "tool_execution", lambda ctx: StepResult.ok(None),
        )
        ctx = LoopContext(task="t", iteration=1)
        ctx.result = LoopResult()
        out = _run(LoopActor(loop).handle(tool_resp(), ctx))
        assert out.output == {"tool_hashes": [], "tool_result_msgs": []}


# ── 3. LoopPrepare ──────────────────────────────────────────────────


class TestLoopPrepare:
    @staticmethod
    def _spec(**kw: Any) -> SimpleNamespace:
        base = {"task": "做事", "context": None, "history": None, "images": None}
        base.update(kw)
        return SimpleNamespace(**base)

    def test_happy_path_contract(self):
        loop = _FakeLoop()
        result = LoopResult(started_at=1.0)
        hook = {"h": 1}

        def _pre_run(ctx: Any) -> StepResult:
            ctx.result = result
            ctx.messages = [{"role": "user", "content": "做事"}]
            return StepResult.ok(None)

        loop._strategy.pre_run = _Step("pre_run", _pre_run)
        loop._build_hook_context = lambda it, msgs: hook

        ctx, out_result = LoopPrepare(loop)(self._spec())

        assert isinstance(ctx, LoopContext)
        assert ctx.task == "做事"
        assert out_result is result, "prepare 返回 pre_run 放进 ctx 的 result"
        assert ctx.hook_ctx is hook
        assert ctx.metadata["raw_task"] == "做事"
        assert loop._skeleton_ctx is ctx
        assert loop._subagent_count == [0], "委派计数每 run 重置"
        assert callable(ctx.pause), "H1：pause 工厂必须装上"

    def test_pre_run_failure_raises(self):
        """prepare 的失败契约 = raise（引擎 try 块外，无 result 可降级）。"""
        loop = _FakeLoop()
        loop._strategy.pre_run = _Step(
            "pre_run", lambda ctx: StepResult.fail("config bad"),
        )
        with pytest.raises(RuntimeError, match="pre_run failed"):
            LoopPrepare(loop)(self._spec())

    def test_images_mismatch_raises(self):
        """pre_run 弄丢了当前 images → 显式失败（多模态请求完整性）。"""
        loop = _FakeLoop()

        def _pre_run(ctx: Any) -> StepResult:
            ctx.result = LoopResult()
            ctx.messages = [{
                "role": "user",
                "content": [{"type": "text", "text": "看图"}],
            }]
            return StepResult.ok(None)

        loop._strategy.pre_run = _Step("pre_run", _pre_run)
        with pytest.raises(RuntimeError, match="did not preserve"):
            LoopPrepare(loop)(self._spec(images=["http://x/a.png"]))

    def test_images_preserved_passes(self):
        loop = _FakeLoop()
        parts = [
            {"type": "text", "text": "看图"},
            {"type": "image_url", "image_url": {"url": "http://x/a.png"}},
        ]

        def _pre_run(ctx: Any) -> StepResult:
            ctx.result = LoopResult()
            ctx.messages = [{"role": "user", "content": parts}]
            return StepResult.ok(None)

        loop._strategy.pre_run = _Step("pre_run", _pre_run)
        ctx, _ = LoopPrepare(loop)(self._spec(images=["http://x/a.png"]))
        assert ctx.metadata["raw_task"] == "做事"

    def test_subagent_count_reset_is_defensive(self):
        """无 _subagent_count 成员也不得炸（getattr 防御路径）。"""
        loop = _FakeLoop()
        del loop._subagent_count

        def _pre_run(ctx: Any) -> StepResult:
            ctx.result = LoopResult()
            return StepResult.ok(None)

        loop._strategy.pre_run = _Step("pre_run", _pre_run)
        ctx, _ = LoopPrepare(loop)(self._spec())
        assert ctx.task == "做事"


# ── 4. LoopIterationStart ───────────────────────────────────────────


class TestLoopIterationStart:
    def test_attempt_check_called_each_iteration(self):
        loop = _FakeLoop()
        state = LoopContext(task="t")
        LoopIterationStart(loop)(state, 4)
        assert loop.attempt_checks == [(4,)]

    def test_wrap_up_nudge_at_ratio_point(self):
        loop = _FakeLoop()
        loop._wrap_up_nudge = True
        state = LoopContext(task="t")
        LoopIterationStart(loop)(state, 8)  # 10 × 0.8 = 8
        assert state.messages[-1] == {
            "role": "system", "content": WRAP_UP_NUDGE_TEXT,
        }

    def test_wrap_up_nudge_only_once(self):
        loop = _FakeLoop()
        loop._wrap_up_nudge = True
        state = LoopContext(task="t")
        LoopIterationStart(loop)(state, 7)
        assert state.messages == [], "非 80% 轮不得注入"
        LoopIterationStart(loop)(state, 9)
        assert state.messages == []

    def test_wrap_up_disabled_is_noop(self):
        loop = _FakeLoop()
        loop._wrap_up_nudge = False
        state = LoopContext(task="t")
        LoopIterationStart(loop)(state, 8)
        assert state.messages == []

    def test_wrap_up_ratio_overridable(self):
        loop = _FakeLoop()
        loop._wrap_up_nudge = True
        loop._wrap_up_ratio = 0.5
        state = LoopContext(task="t")
        LoopIterationStart(loop)(state, 5)  # 10 × 0.5
        assert state.messages[-1]["content"] == WRAP_UP_NUDGE_TEXT

    def test_check_absent_is_tolerated(self):
        """无 attempt 检查点的宿主（AutoresearchRunner）不得炸。

        adapter 用 ``callable(getattr(loop, "_check_attempt_timeout", None))``
        判断——置 None 即等价于「宿主没有这个成员」。
        """
        loop = _FakeLoop()
        loop._check_attempt_timeout = None
        state = LoopContext(task="t")
        LoopIterationStart(loop)(state, 1)
        assert state.messages == []


# ── 5. LoopHooks ────────────────────────────────────────────────────


class TestLoopHooks:
    def test_before_run_uses_existing_hook_ctx(self):
        loop = _FakeLoop()
        hook = {"h": 1}
        ctx = LoopContext(task="t")
        ctx.hook_ctx = hook
        ctx.metadata["raw_task"] = "普通任务"
        _run(LoopHooks(loop).before_run(ctx))
        assert ("before_run", (hook,)) in loop.hooks_fired

    def test_before_run_builds_hook_ctx_when_missing(self):
        loop = _FakeLoop()
        ctx = LoopContext(task="t")
        _run(LoopHooks(loop).before_run(ctx))
        assert ("before_run", ({"iteration": 0, "messages": 0},)) in loop.hooks_fired

    def test_before_run_guardrail_scan_does_not_alter_messages(self):
        """guardrail 只 emit，不改消息路径（benign 输入 → 零发现零改动）。"""
        loop = _FakeLoop()
        ctx = LoopContext(task="t", messages=[{"role": "user", "content": "q"}])
        ctx.metadata["raw_task"] = "普通任务"
        _run(LoopHooks(loop).before_run(ctx))
        guardrail_events = [e for e in loop.emitted if e[0] == "guardrail.finding"]
        assert guardrail_events == []
        assert ctx.messages == [{"role": "user", "content": "q"}]

    def test_before_iteration_is_noop(self):
        """llm_call step 内部已发 before_iteration——适配器再发 = 重复。"""
        loop = _FakeLoop()
        ctx = LoopContext(task="t")
        _run(LoopHooks(loop).before_iteration(ctx, 1))
        assert loop.hooks_fired == []

    def test_after_iteration_forwards(self):
        loop = _FakeLoop()
        hook = {"h": 1}
        ctx = LoopContext(task="t")
        ctx.hook_ctx = hook
        _run(LoopHooks(loop).after_iteration(ctx, 2))
        assert ("after_iteration", (hook,)) in loop.hooks_fired

    def test_after_run_is_idempotent(self):
        """after_run 只发一次（finalization step 与引擎末尾两处都会到）。"""
        loop = _FakeLoop()
        ctx = LoopContext(task="t")
        ctx.hook_ctx = {"h": 1}
        hooks = LoopHooks(loop)
        await_hooks = hooks.after_run(ctx, LoopResult())
        _run(await_hooks)
        _run(hooks.after_run(ctx, LoopResult()))
        fired = [n for n, _ in loop.hooks_fired if n == "after_run"]
        assert fired == ["after_run"], "第二次调用必须被幂等标记拦下"

    def test_on_error_is_quiet(self):
        loop = _FakeLoop()
        _run(LoopHooks(loop).on_error(LoopContext(task="t"), RuntimeError("x")))
        assert loop.hooks_fired == []


# ── 6. LoopFinalize ─────────────────────────────────────────────────


class TestLoopFinalize:
    @staticmethod
    def _loop(**kw: Any) -> _FakeLoop:
        loop = _FakeLoop(**kw)
        loop.max_iterations = 10
        return loop

    def test_max_iter_answer_fallback_text(self):
        """max_iter 且无终答 → 补文案（LoopResult.success 依赖它）。"""
        loop = self._loop()
        result = LoopResult(finished_reason="max_iter", iterations=10)
        _run(LoopFinalize(loop)(LoopContext(task="t"), result))
        assert result.answer == (
            "Reached max_iterations=10 without a final answer."
        )

    def test_max_iter_does_not_overwrite_answer(self):
        loop = self._loop()
        result = LoopResult(finished_reason="max_iter", answer="已有终答")
        _run(LoopFinalize(loop)(LoopContext(task="t"), result))
        assert result.answer == "已有终答"

    def test_ending_trio_emitted_once(self):
        """loop_end + assistant_message + iter_end（legacy 等价事件面）。"""
        loop = self._loop()
        result = LoopResult(finished_reason="stop", answer="done", iterations=3,
                            tool_calls_made=2)
        _run(LoopFinalize(loop)(LoopContext(task="t"), result))
        kinds = [k for k, _ in loop.emitted]
        assert "loop_end" in kinds
        assert "assistant_message" in kinds
        assert "iter_end" in kinds
        # 幂等：再跑一次（同 ctx）不再发
        ctx = LoopContext(task="t")
        _run(LoopFinalize(loop)(ctx, result))
        ctx._ending_emitted = True
        before = len(loop.emitted)
        _run(LoopFinalize(loop)(ctx, result))
        trio = [e for e in loop.emitted[before:]
                if e[0] in ("loop_end", "assistant_message", "iter_end")]
        assert trio == [], "_ending_emitted 后三件套必须跳过"

    def test_budget_stop_emits_budget_exhausted(self):
        """budget 停机补发 budget_exhausted（legacy 有、skeleton 曾零信号）。"""
        loop = self._loop()
        ctx = LoopContext(task="t")
        ctx.tokens_used = 500
        result = LoopResult(finished_reason="budget", stop_reason="budget_tokens")
        _run(LoopFinalize(loop)(ctx, result))
        budget_events = [d for k, d in loop.traced if k == "budget_exhausted"]
        assert budget_events, "budget 停机必须有 budget_exhausted 事件"
        assert budget_events[0]["tokens_used"] == 500

    def test_non_budget_stop_has_no_budget_event(self):
        loop = self._loop()
        result = LoopResult(finished_reason="stop", answer="x")
        _run(LoopFinalize(loop)(LoopContext(task="t"), result))
        assert [k for k, _ in loop.traced if k == "budget_exhausted"] == []

    def test_finalization_step_runs_with_t0(self):
        loop = self._loop()
        seen: list[Any] = []
        loop._strategy.finalization = _Step(
            "finalization", lambda ctx: seen.append(ctx.t0) or StepResult.ok(None),
        )
        ctx = LoopContext(task="t")
        ctx.t0 = 123.0
        result = LoopResult(finished_reason="stop", answer="x")
        _run(LoopFinalize(loop)(ctx, result))
        assert seen == [123.0], "finalization step 必须拿到 ctx.t0"

    def test_after_run_fired_marker_set(self):
        """finalization step 内部发过 after_run → 打标记拦引擎末尾那次。"""
        loop = self._loop()
        ctx = LoopContext(task="t")
        result = LoopResult(finished_reason="stop", answer="x")
        _run(LoopFinalize(loop)(ctx, result))
        assert getattr(ctx, "_after_run_fired", False) is True

    def test_git_commit_and_trace_close(self):
        loop = self._loop()
        writer = _FakeTraceWriter()
        loop._trace_writer = writer
        ctx = LoopContext(task="写文件")
        result = LoopResult(finished_reason="stop", answer="x")
        _run(LoopFinalize(loop)(ctx, result))
        assert loop.git_commits == [("写文件", result)]
        assert result.trace_path == "/tmp/trace.jsonl"
        assert writer.closed is True

    def test_no_trace_writer_is_tolerated(self):
        loop = self._loop()
        loop._trace_writer = None
        ctx = LoopContext(task="t")
        result = LoopResult(finished_reason="stop", answer="x")
        _run(LoopFinalize(loop)(ctx, result))
        assert result.trace_path is None
        assert loop.git_commits != []


if __name__ == "__main__":  # pragma: no cover
    pytest.main([__file__, "-q"])

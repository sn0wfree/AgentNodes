"""M3 阶段 1 B1：bare 形态回归（2026-12-02）。

方案：docs/design/agent-stage1-b1-bare-plan-20261202.md。
锁定契约：
- bare = 有工具、会循环、零外围：预算/goal 续跑/no-progress/熔断/compaction
  全 no-op（strategy 槽位），注入/trace/预算记账/事件外发由
  ``LoopSpec.minimal=True`` 旁路位短路；
- 权限闸不在关闭范围；迭代上限与文本终答不经槽位，bare 照常受约束；
- **minimal=False 时生产零变化**（默认守卫用例锁定）。
"""

from __future__ import annotations

from pathlib import Path

import pytest
from llm_client_mock import patch_llm_client

import agentnodes.apps  # noqa: F401  # 触发能力注册（业务工具住 apps/）
from agentnodes.foundation.llm import LLMConfig, LLMResponse, ToolCall
from agentnodes.kernel.agent.builtin_tools import build_default_registry
from agentnodes.kernel.agent.loop.core import AgentLoop
from agentnodes.kernel.agent.strategy import BareStrategy
from agentnodes.kernel.agent.strategy.bare import (
    NoOpContinuationStep,
    NoOpProgressStep,
    NoOpResilienceStep,
    NoOpStopStep,
)
from agentnodes.kernel.agent.tools.core import BaseTool, ToolRegistry

# ── fakes（与 test_agent_loop.py 同款形状）─────────────────────────


class MockLLM:
    """Queued LLM responses; records every call."""

    def __init__(self, responses: list[LLMResponse]):
        self.responses = list(responses)
        self.calls: list[list[dict]] = []

    def chat(self, messages, **kwargs):
        self.calls.append(list(messages))
        if not self.responses:
            raise RuntimeError("MockLLM exhausted; no more responses queued")
        return self.responses.pop(0)


def text_resp(content: str, **kwargs) -> LLMResponse:
    return LLMResponse(content=content, tool_calls=[], finish_reason="stop", **kwargs)


def tool_resp(tool_calls: list[ToolCall], content: str | None = None, **kwargs) -> LLMResponse:
    return LLMResponse(
        content=content, tool_calls=tool_calls,
        finish_reason="tool_calls", **kwargs,
    )


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    return tmp_path


def make_bare_loop(workspace, mock, *, on_event=None, trace_dir=None,
                   max_iterations=10):
    """bare 构造走 spec= 入口（方案承诺：不加旧式构造参数）。

    strategy 传**实例**并带 LoopConfig——显式 strategy 时
    ``_effective_max_iterations`` 读 strategy.config（覆盖 spec.budget）。
    """
    from agentnodes.kernel.agent.loop.spec import (
        ContextSpec,
        LoopSpec,
        RuntimeSpec,
        ScopeSpec,
    )
    from agentnodes.kernel.agent.strategy.loop_strategy import LoopConfig

    spec = LoopSpec(
        minimal=True,
        on_event=on_event,
        runtime=RuntimeSpec(stream_mode=False, trace_dir=trace_dir),
        context=ContextSpec(
            strategy=BareStrategy(LoopConfig(max_iterations=max_iterations)),
        ),
        scope=ScopeSpec(workspace=workspace),
    )
    loop = AgentLoop(
        LLMConfig(api_key="sk-test"),
        build_default_registry(),
        spec=spec,
    )
    patch_llm_client(loop, mock.chat)
    return loop


def event_collector(bucket: list) -> None:
    """on_event 双参契约 ``(event_type, payload)`` → 收集进 bucket。"""
    return lambda kind, data: bucket.append((kind, data))


# ── 功能面判据 ──────────────────────────────────────────────────────


class TestBareFunctional:
    def test_single_tool_round_then_answer(self, workspace):
        """判据 1：一轮工具 → 再一轮拿文本。"""
        mock = MockLLM([
            tool_resp([ToolCall(id="c1", name="list_history", arguments={})]),
            text_resp("done"),
        ])
        loop = make_bare_loop(workspace, mock)
        r = loop.run("improve")
        assert r.iterations == 2
        assert r.tool_calls_made == 1
        assert r.answer == "done"
        assert r.success

    def test_tool_error_is_fed_back_as_tool_message(self, workspace):
        """判据 2（I3）：工具抛错 → 错误以 tool 消息回灌，循环继续。"""

        class BoomTool(BaseTool):
            name = "boom"
            description = "always raises"
            parameters = {}

            def execute(self, **kwargs):
                raise RuntimeError("boom!")

        registry = ToolRegistry()
        registry.register(BoomTool())
        mock = MockLLM([
            tool_resp([ToolCall(id="c1", name="boom", arguments={})]),
            text_resp("recovered"),
        ])
        from agentnodes.kernel.agent.loop.spec import (
            ContextSpec,
            LoopSpec,
            RuntimeSpec,
            ScopeSpec,
        )

        loop = AgentLoop(
            LLMConfig(api_key="sk-test"),
            registry,
            spec=LoopSpec(
                minimal=True,
                runtime=RuntimeSpec(stream_mode=False),
                context=ContextSpec(strategy="bare"),
                scope=ScopeSpec(workspace=workspace),
            ),
        )
        patch_llm_client(loop, mock.chat)
        r = loop.run("explode")
        assert r.answer == "recovered"
        # I3：assistant(tool_calls) 与 tool(error) 严格相邻配对
        tool_msgs = [m for m in r.messages if m.get("role") == "tool"]
        assert len(tool_msgs) == 1
        assert "boom" in str(tool_msgs[0].get("content"))

    def test_max_iterations_stops_bare(self, workspace):
        """判据 3（I4/I5）：迭代上限在 bare 下照常收口（引擎级，不经槽位）。

        上限停机的本质断言：**第 2 轮不再烧 LLM 调用**（I5：迭代数=请求数；
        I6：请求次数=工具轮数+1，此处都是 1）。
        """
        mock = MockLLM([
            tool_resp([ToolCall(id="c1", name="list_history", arguments={})]),
        ])
        loop = make_bare_loop(workspace, mock, max_iterations=1)
        r = loop.run("keep going")
        assert r.iterations == 1
        assert r.tool_calls_made == 1
        assert len(mock.calls) == 1  # 上限后不再有第 2 次模型请求
        # 上限停机：answer 为兜底说明文案（handle_max_iter 的设计终态）
        assert "max_iterations" in (r.answer or "")
        assert "without a final answer" in (r.answer or "")

    def test_same_input_same_messages(self, workspace):
        """判据 4（I8）：确定性假模型下两次运行消息序列一致。"""

        def build():
            mock = MockLLM([
                tool_resp([ToolCall(id="c1", name="list_history", arguments={})]),
                text_resp("stable"),
            ])
            loop = make_bare_loop(workspace, mock)
            return loop, loop.run("deterministic")

        loop1, r1 = build()
        loop2, r2 = build()
        assert r1.messages == r2.messages
        assert loop1._injectors == [] and loop2._injectors == []


# ── "没发生"断言（bare 名副其实的证据）────────────────────────────


class TestBareNothingHappens:
    def test_no_injectors_and_empty_context_hub(self, workspace):
        """无注入：injector 链为空、ContextHub 无 provider（build 恒空 bundle）。"""
        from agentnodes.kernel.context.protocol import ContextQuery

        mock = MockLLM([text_resp("ok")])
        loop = make_bare_loop(workspace, mock)
        assert loop._minimal is True
        assert loop._injectors == []
        assert loop.context_hub._providers == []
        bundle = loop.context_hub.build(
            ContextQuery(task_text="t", session_id=None),
        )
        assert bundle.items == []

    def test_no_trace_even_when_trace_dir_given(self, workspace, tmp_path):
        """无 trace：即使调用方传了 trace_dir 也不建 writer、不落文件。"""
        trace_dir = tmp_path / "traces"
        mock = MockLLM([text_resp("ok")])
        loop = make_bare_loop(workspace, mock, trace_dir=trace_dir)
        r = loop.run("hello")
        assert loop._trace_writer is None
        assert r.trace_path is None
        assert not trace_dir.exists() or list(trace_dir.iterdir()) == []

    def test_no_budget_accounting(self, workspace):
        """无预算记账：带 usage 的响应跑完后计数器恒 0。"""
        mock = MockLLM([
            text_resp("ok", usage={"prompt_tokens": 100, "completion_tokens": 50,
                                   "total_tokens": 150}),
        ])
        loop = make_bare_loop(workspace, mock)
        r = loop.run("bill me")
        assert r.success
        assert loop._budget_tokens == 0
        assert loop._budget_prompt_tokens == 0
        assert loop._budget_completion_tokens == 0

    def test_no_event_outflow_even_when_on_event_given(self, workspace):
        """无事件外发：显式传 on_event 也被 minimal 强制置 None。"""
        collected: list[tuple[str, dict]] = []
        mock = MockLLM([text_resp("ok")])
        loop = make_bare_loop(
            workspace, mock, on_event=event_collector(collected),
        )
        loop.run("emit?")
        assert loop._on_event is None
        assert collected == []


# ── wiring 与默认守卫 ───────────────────────────────────────────────


class TestBareWiring:
    def test_bare_strategy_slots_are_noops(self, workspace):
        """wiring：bare 的判定型四槽与 compaction 槽确为 no-op 实现。"""
        mock = MockLLM([text_resp("ok")])
        loop = make_bare_loop(workspace, mock)
        strategy = loop.get_strategy()
        assert isinstance(strategy, BareStrategy)
        assert isinstance(strategy.stop, NoOpStopStep)
        assert isinstance(strategy.continuation, NoOpContinuationStep)
        assert isinstance(strategy.progress, NoOpProgressStep)
        assert isinstance(strategy.resilience, NoOpResilienceStep)
        assert strategy.compaction.name == "compaction.noop"
        # 执行型三槽沿用默认（bare 不是平行实现）
        assert strategy.llm_call.name == "llm_call"
        assert strategy.tool_execution.name == "tool_execution"

    def test_minimal_false_keeps_production_defaults(self, workspace):
        """守卫：不带 minimal 时生产默认零变化（注入器非空、事件正常外发）。"""
        collected: list[tuple[str, dict]] = []
        mock = MockLLM([text_resp("ok")])
        loop = AgentLoop(
            stream_mode=False,
            config=LLMConfig(api_key="sk-test"),
            registry=build_default_registry(),
            workspace=workspace,
            on_event=event_collector(collected),
        )
        patch_llm_client(loop, mock.chat)
        assert loop._minimal is False
        assert loop._injectors  # 默认注入器链在位
        loop.run("hello")
        kinds = [kind for kind, _ in collected]
        assert "loop_start" in kinds

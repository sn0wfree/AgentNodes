"""M3 阶段 1：缺口 A / 缺口 B 裁决用例（2026-12-03，改实现）。

方案：docs/design/agent-stage1-bare-loop-plan-20261202.md §5（缺口 A/B）。
裁决方式：**改实现**——契约与 legacy 同向（熔断应阻止工具执行、
attempt 超时应报 timeout），skeleton 是丢失方：

- **缺口 A（熔断）**：``CircuitBreakerDecider`` 从 precheck（只处理
  STOP、CONTINUE 被忽略 → 熔断打开仍执行工具）迁回其自述检查点
  **pre_act**，engine 的 pre_act CONTINUE 分支注入 breaker 错误结果
  （legacy core.py:1466-1472 语义恢复）。
  断言：熔断打开时 ①工具**不执行** ②breaker 错误以 tool 消息回灌
  ③循环继续拿到文本终答。
- **缺口 B（attempt 超时）**：``_call_step`` 对 ``AttemptTimeoutError``
  放行（不吞成 StepResult.fail），engine 兜底特判 →
  ``finished_reason="timeout"``（legacy 口径，endings.py:54/76）。
  断言：工具内超时 → ①``stop_reason=="timeout"`` ②
  ``finished_reason=="timeout"``（不再是 "error"）。
"""

from __future__ import annotations

import time
from typing import Any

import pytest
from llm_client_mock import patch_llm_client

import agentnodes.apps  # noqa: F401  # 触发能力注册
from agentnodes.foundation.llm import LLMConfig, LLMResponse, ToolCall
from agentnodes.kernel.agent.builtin_tools import build_default_registry
from agentnodes.kernel.agent.loop.core import AgentLoop
from agentnodes.kernel.agent.tools.core import BaseTool, ToolRegistry


class _OpenBreaker:
    """恒打开的假熔断器（duck-typing：与 loop/tools.py 消费面对齐）。"""

    def is_open(self) -> bool:
        return True

    def record_success(self, tool_name: str) -> None:
        pass

    def record_failure(self, tool_name: str) -> None:
        pass


class MockLLM:
    def __init__(self, responses: list[LLMResponse]):
        self.responses = list(responses)

    def chat(self, messages, **kwargs):
        if not self.responses:
            raise RuntimeError("MockLLM exhausted")
        return self.responses.pop(0)

    async def achat(self, messages, **kwargs):
        return self.chat(messages, **kwargs)


def text_resp(content: str, **kwargs) -> LLMResponse:
    return LLMResponse(content=content, tool_calls=[], finish_reason="stop", **kwargs)


def tool_resp(name: str, **arguments) -> LLMResponse:
    return LLMResponse(
        content="",
        tool_calls=[ToolCall(id="c1", name=name, arguments=dict(arguments))],
        finish_reason="tool_calls",
    )


def _run(workspace, mock, *, circuit_breaker=None, **kwargs) -> tuple[
    AgentLoop, Any,
]:
    loop = AgentLoop(
        stream_mode=False,
        config=LLMConfig(api_key="sk-test"),
        registry=build_default_registry(),
        workspace=workspace,
        circuit_breaker=circuit_breaker,
        **kwargs,
    )
    patch_llm_client(loop, mock.chat)
    return loop


class TestGapACircuitBreakerBlocksTools:
    """缺口 A：熔断打开 → 工具不执行 + breaker 错误回灌 + 循环继续。"""

    def test_open_breaker_skips_execution_and_feeds_back(self, tmp_path):
        executed: list[str] = []

        class BoomTool(BaseTool):
            name = "boom"
            description = "must not run while breaker is open"
            parameters = {}

            def execute(self, **kwargs):
                executed.append("boom")
                return "should never happen"

        registry = ToolRegistry()
        registry.register(BoomTool())
        mock = MockLLM([
            tool_resp("boom"),
            text_resp(" breaker 已挡下 "),
        ])
        loop = _run(
            tmp_path, mock, circuit_breaker=_OpenBreaker(),
        )
        # 把 boom 放进 loop 的 registry（_run 用的是默认 registry）
        loop.registry.register(BoomTool())
        r = loop.run("try boom")

        # ①工具未执行
        assert executed == []
        # ②breaker 错误以 tool 消息回灌（模型必须知道被跳过）
        tool_msgs = [m for m in r.messages if m.get("role") == "tool"]
        assert tool_msgs, "breaker-open 必须回灌 tool 消息（legacy 语义）"
        assert any("circuit breaker" in str(m.get("content")) for m in tool_msgs)
        # ③循环继续：拿到文本终答
        assert r.answer == " breaker 已挡下 "
        assert r.finished_reason == "stop"

    def test_closed_breaker_executes_normally(self, tmp_path):
        """守卫：熔断未打开时工具照常执行（修复不得误伤正常路径）。"""

        class OkTool(BaseTool):
            name = "ok_tool"
            description = "runs fine"
            parameters = {}

            def execute(self, **kwargs):
                return "ok-result"

        registry = ToolRegistry()
        registry.register(OkTool())
        mock = MockLLM([
            tool_resp("ok_tool"),
            text_resp("done"),
        ])
        loop = _run(tmp_path, mock, circuit_breaker=None)
        loop.registry.register(OkTool())
        r = loop.run("run ok")
        assert r.answer == "done"
        tool_msgs = [m for m in r.messages if m.get("role") == "tool"]
        assert any("ok-result" in str(m.get("content")) for m in tool_msgs)


class TestGapBAttemptTimeout:
    """缺口 B：工具内 attempt 超时 → stop_reason/finished_reason=timeout。"""

    def test_tool_overrun_reports_timeout(self, tmp_path):

        slept: list[float] = []

        class SlowTool(BaseTool):
            name = "slow"
            description = "sleeps past the attempt deadline"
            parameters = {}

            def execute(self, **kwargs):
                time.sleep(0.4)
                slept.append(0.4)
                return "late"

        registry = ToolRegistry()
        registry.register(SlowTool())
        mock = MockLLM([
            tool_resp("slow"),
            text_resp("不应到达"),
        ])
        loop = _run(tmp_path, mock)
        loop.registry.register(SlowTool())
        # attempt 级墙钟：从执行开始 0.1s；工具睡 0.4s → 必然超限
        loop._attempt_timeout_s = 0.1
        r = loop.run("slow down")

        # ①②：超时语义归位（修复前是 "error"/"error"）
        assert r.stop_reason == "timeout"
        assert r.finished_reason == "timeout"
        # 工具确实执行了（超时不是"没跑"）
        assert slept == [0.4]
        # 不再伪装成成功
        assert r.success is False

    def test_attempt_timeout_error_within_step_bubbles(self):
        """单元级：_call_step 对 AttemptTimeoutError 放行（不吞成 fail）。"""
        import asyncio

        from agentnodes.kernel.agent.loop.errors import AttemptTimeoutError

        class _Step:
            name = "exploding_step"

            async def handle(self, input, ctx):
                raise AttemptTimeoutError("deadline exceeded")

        loop = AgentLoop(
            stream_mode=False,
            config=LLMConfig(api_key="sk-test"),
            registry=build_default_registry(),
        )
        step = _Step()
        # 修复前：返回 StepResult.fail（吞成 step 失败 → stop_reason 降级
        # "error"）；修复后：ATE 原样冒泡（整轮终止信号）。
        with pytest.raises(AttemptTimeoutError, match="deadline exceeded"):
            asyncio.run(loop._call_step(step, None))

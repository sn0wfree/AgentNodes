"""M3 阶段 1 B3-a：agent loop 不变量门禁（I1–I8）。

方案：docs/design/agent-stage1-bare-loop-plan-20261202.md §2（语义契约）。
**对生产路径断言**（默认 skeleton 引擎 + 默认 react strategy），
不需真实模型 / 网络 / DB——假模型 + 内置只读工具即可。

| # | 不变量 |
|---|---|
| I1 | 每轮发出的消息数组 = 初始消息 + 完整 assistant/tool 配对历史 |
| I2 | 工具结果**必须**紧跟其对应的 assistant 工具调用消息 |
| I3 | 工具失败必须以**错误结果**回灌给模型（不静默丢弃、不吞成空结果） |
| I4 | 终止原因唯一且可观测；终止后不再有任何工具执行 |
| I5 | 迭代计数单调递增，且与模型请求次数一致 |
| I6 | 模型请求次数 = 工具轮数 + 1（最后一轮拿文本） |
| I7 | 上下文裁剪**不得**裁掉「尚未回灌结果的工具调用」 |
| I8 | 同一输入两次运行（确定性假模型）得到同一消息序列 |

这些断言是**门禁**（进常规全量）：任何一条红了，都说明语义契约被破坏。
"""

from __future__ import annotations

from pathlib import Path

from llm_client_mock import patch_llm_client

import agentnodes.apps  # noqa: F401  # 触发能力注册
from agentnodes.foundation.llm import LLMConfig, LLMResponse, ToolCall
from agentnodes.kernel.agent.builtin_tools import build_default_registry
from agentnodes.kernel.agent.loop.core import AgentLoop
from agentnodes.kernel.agent.tools.core import BaseTool, ToolRegistry


class MockLLM:
    """记录每次请求的 messages 快照（I1/I6 需要）。"""

    def __init__(self, responses: list[LLMResponse]):
        self.responses = list(responses)
        #: 每次模型请求看到的 messages（深拷贝，避免后续变异污染）
        self.seen: list[list[dict]] = []

    def chat(self, messages, **kwargs):
        self.seen.append([dict(m) for m in messages])
        if not self.responses:
            raise RuntimeError("MockLLM exhausted")
        return self.responses.pop(0)

    async def achat(self, messages, **kwargs):
        return self.chat(messages, **kwargs)


def text_resp(content: str) -> LLMResponse:
    return LLMResponse(content=content, tool_calls=[], finish_reason="stop")


def tool_resp(name: str, call_id: str = "c1", **arguments) -> LLMResponse:
    return LLMResponse(
        content="",
        tool_calls=[ToolCall(id=call_id, name=name, arguments=dict(arguments))],
        finish_reason="tool_calls",
    )


def _loop(workspace: Path, mock: MockLLM, **kwargs) -> AgentLoop:
    loop = AgentLoop(
        stream_mode=False,
        config=LLMConfig(api_key="sk-test"),
        registry=build_default_registry(),
        workspace=workspace,
        **kwargs,
    )
    patch_llm_client(loop, mock.chat)
    return loop


def _pairs(messages: list[dict]) -> list[tuple[str, str | None]]:
    """(role, tool_call_id) 序列 —— I2/I3 的判据基础。"""
    return [(m.get("role"), m.get("tool_call_id")) for m in messages]


# ── I1：消息数组 = 初始消息 + 完整配对历史 ──────────────────────────


class TestI1MessagePrefixStable:
    def test_prefix_grows_monotonically(self, tmp_path):
        mock = MockLLM([tool_resp("list_history"), text_resp("done")])
        loop = _loop(tmp_path, mock)
        result = loop.run("go")

        assert len(mock.seen) == 2, "两轮模型请求"
        first, second = mock.seen
        # 第 2 次请求必然以第 1 次的全部内容为前缀（只追加，不重写）
        assert second[: len(first)] == first, (
            "第 2 轮请求必须是第 1 轮请求的超集前缀（消息只追加）"
        )
        # 且 result.messages 是同一个演进序列
        assert result.messages[: len(first)] == first


# ── I2：tool 消息紧跟其 assistant 工具调用 ──────────────────────────


class TestI2ToolResultAdjacency:
    def test_tool_message_follows_its_assistant(self, tmp_path):
        mock = MockLLM([
            tool_resp("list_history", "call-A"),
            tool_resp("list_history", "call-B"),
            text_resp("done"),
        ])
        loop = _loop(tmp_path, mock)
        result = loop.run("go")

        msgs = result.messages
        for idx, m in enumerate(msgs):
            if m.get("role") != "tool":
                continue
            call_id = m.get("tool_call_id")
            # 向上找最近的 assistant，必须带同名 id 的 tool_call
            prev = msgs[idx - 1]
            assert prev.get("role") == "assistant", (
                f"tool 消息 {call_id} 的前一条必须是 assistant，实为 {prev.get('role')}"
            )
            ids = [tc.get("id") for tc in (prev.get("tool_calls") or [])]
            assert call_id in ids, (
                f"tool 消息 {call_id} 未紧跟其 assistant（该轮 ids={ids}）"
            )

    def test_multi_tool_same_turn_all_adjacent(self, tmp_path):
        """一轮多个 tool_calls：每个 tool 消息都要能对上同一条 assistant。"""
        resp = LLMResponse(
            content="",
            tool_calls=[
                ToolCall(id="m1", name="list_history", arguments={}),
                ToolCall(id="m2", name="list_history", arguments={}),
            ],
            finish_reason="tool_calls",
        )
        mock = MockLLM([resp, text_resp("done")])
        loop = _loop(tmp_path, mock)
        result = loop.run("go")

        tool_msgs = [m for m in result.messages if m.get("role") == "tool"]
        assert [m["tool_call_id"] for m in tool_msgs] == ["m1", "m2"]


# ── I3：工具失败以错误结果回灌 ──────────────────────────────────────


class TestI3ToolFailureFedBack:
    def test_unknown_tool_yields_error_tool_message(self, tmp_path):
        """未注册工具 → 错误结果回灌（不是静默丢弃）。"""
        mock = MockLLM([tool_resp("no_such_tool"), text_resp("recovered")])
        loop = _loop(tmp_path, mock)
        result = loop.run("go")

        tool_msgs = [m for m in result.messages if m.get("role") == "tool"]
        assert len(tool_msgs) == 1, "失败也必须留下 tool 消息"
        content = str(tool_msgs[0].get("content") or "")
        assert content, "错误结果不得为空"
        assert "error" in content.lower() or "not found" in content.lower()
        assert result.answer == "recovered", "失败回灌后循环继续"

    def test_exception_yields_error_tool_message(self, tmp_path):
        class Boom(BaseTool):
            name = "boom"
            description = "raises"
            parameters = {}

            def execute(self, **kwargs):
                raise RuntimeError("kaboom")

        registry = ToolRegistry()
        registry.register(Boom())
        mock = MockLLM([tool_resp("boom"), text_resp("recovered")])
        loop = AgentLoop(
            stream_mode=False, config=LLMConfig(api_key="sk-test"),
            registry=registry, workspace=tmp_path,
        )
        patch_llm_client(loop, mock.chat)
        result = loop.run("go")

        tool_msgs = [m for m in result.messages if m.get("role") == "tool"]
        assert len(tool_msgs) == 1
        assert "kaboom" in str(tool_msgs[0].get("content"))


# ── I4：终止后不再执行工具 ──────────────────────────────────────────


class TestI4NoToolsAfterTermination:
    def test_text_answer_stops_further_tools(self, tmp_path):
        calls: list[str] = []

        class Counted(BaseTool):
            name = "counted"
            description = "records invocations"
            parameters = {}

            def execute(self, **kwargs):
                calls.append("ran")
                return "ok"

        registry = ToolRegistry()
        registry.register(Counted())
        # 第二轮返回文本 → 必须立即终止（即使后面还排着 tool 请求）
        mock = MockLLM([text_resp("final"), tool_resp("counted")])
        loop = AgentLoop(
            stream_mode=False, config=LLMConfig(api_key="sk-test"),
            registry=registry, workspace=tmp_path,
        )
        patch_llm_client(loop, mock.chat)
        result = loop.run("go")

        assert result.finished_reason == "stop"
        assert calls == [], "文本终答后不得再执行任何工具"
        assert result.tool_calls_made == 0

    def test_termination_reason_is_single_value(self, tmp_path):
        mock = MockLLM([text_resp("done")])
        loop = _loop(tmp_path, mock)
        result = loop.run("go")
        assert result.finished_reason in {
            "stop", "max_iter", "error", "timeout", "budget",
        }
        assert result.finished_reason == "stop"


# ── I5 / I6：迭代计数与请求次数 ─────────────────────────────────────


class TestI5I6Counting:
    def test_iterations_equal_llm_requests(self, tmp_path):
        """I5：迭代计数 = 模型请求次数。"""
        mock = MockLLM([
            tool_resp("list_history"),
            tool_resp("list_history"),
            text_resp("done"),
        ])
        loop = _loop(tmp_path, mock)
        result = loop.run("go")
        assert result.iterations == len(mock.seen) == 3

    def test_requests_equal_tool_rounds_plus_one(self, tmp_path):
        """I6：请求次数 = 工具轮数 + 1（最后一轮拿文本）。"""
        mock = MockLLM([
            tool_resp("list_history"),
            tool_resp("list_history"),
            text_resp("done"),
        ])
        loop = _loop(tmp_path, mock)
        loop.run("go")

        tool_rounds = sum(
            1 for m in mock.seen
            if any(x.get("role") == "tool" for x in m)
        )
        # seen[k] 是第 k+1 次请求；含 tool 的请求数 = 已执行的工具轮数
        assert len(mock.seen) == tool_rounds + 1, (
            f"requests={len(mock.seen)} tool_rounds={tool_rounds}"
        )

    def test_pure_text_is_one_request_zero_rounds(self, tmp_path):
        mock = MockLLM([text_resp("done")])
        loop = _loop(tmp_path, mock)
        result = loop.run("go")
        assert result.iterations == 1
        assert len(mock.seen) == 1
        assert result.tool_calls_made == 0


# ── I7：裁剪不得裁掉「未回灌结果的工具调用」 ────────────────────────


class TestI7TrimKeepsUnresolvedPairs:
    def test_history_trim_keeps_tool_pairs(self):
        """history_convert 的裁剪按**整组**丢弃——不会留下孤儿 assistant。

        入参形状：扁平 ``[(entry, group_id), ...]``，同 group_id 连续即同组。
        """
        from agentnodes.kernel.session.history_convert import _trim_history_groups

        # 组 0：巨大（既超文本预算也超不了图预算）→ 应整组丢弃
        huge = [
            ({"role": "user", "content": "x" * 20000}, 0),
            ({"role": "assistant", "content": "", "tool_calls": [
                {"id": "big", "function": {"name": "t", "arguments": "{}"}},
            ]}, 0),
            ({"role": "tool", "tool_call_id": "big", "content": "y"}, 0),
        ]
        # 组 1：新组（单条小消息）→ 必须保留
        small = [({"role": "assistant", "content": "final"}, 1)]
        kept = _trim_history_groups(huge + small)

        ids = [e.get("tool_call_id") for e in kept]
        assistant_tc = [
            tc.get("id")
            for e in kept for tc in (e.get("tool_calls") or [])
        ]
        assert ("big" in ids) == ("big" in assistant_tc), (
            "tool 消息与其 assistant 必须同生同死（不得留孤儿）"
        )
        assert any(e.get("content") == "final" for e in kept), "新组必须保留"


# ── I8：确定性 ──────────────────────────────────────────────────────

class TestI8Determinism:
    def test_two_runs_produce_identical_messages(self, tmp_path):
        def run_once() -> tuple[list[dict], str]:
            mock = MockLLM([
                tool_resp("list_history"),
                text_resp("same"),
            ])
            loop = _loop(tmp_path, mock)
            r = loop.run("identical task")
            return r.messages, r.finished_reason

        m1, f1 = run_once()
        m2, f2 = run_once()
        assert f1 == f2 == "stop"
        assert m1 == m2, "确定性假模型下两次运行的消息序列必须一致"

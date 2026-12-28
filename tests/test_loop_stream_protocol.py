"""流式协议门禁（P1-3 补测批 · 2026-12-03）。

依据：``docs/design/test-coverage-audit-and-plan-20261203.md`` §5-P1。

**为什么补这里**：``kernel/agent/loop/stream.py`` 实测覆盖 63.9%（106 语句 /
36 未覆盖），未覆盖的**正好是整个同步路径** ``_stream_chat``（第 40–124 行）
——异步路径 ``_astream_chat`` 有测试覆盖，同步路径**全仓没有任何测试真正
执行过它**（``tests/test_streaming_chat_path.py`` 只把它 stub 掉）。

流式协议是 SSE 首屏体验的命脉，事件顺序错 = 前端渲染错位（thinking 块
跑到正文下面、text_delta 挂到错误的 text part 上）。这份用例把协议钉死：

- **事件顺序**：``thinking_start`` → ``text.started`` → ``thinking_delta``
  → ``thinking_done`` → ``text_delta`` → ``thinking_end`` → ``text.ended``；
- **id 纪律**：同一轮的 ``text_id`` / ``think_id`` 各自一致且互不相同
  （前端按 id 路由 delta 到正确的 part）；
- **tool_call delta 跨 chunk 拼接**（OpenAI SSE 协议：arguments 分片到达）
  + index 跳号补位；
- **usage 只在末尾发一次**（per-chunk 发会淹没 text_delta 并双计输入 token）；
- **异常路径**：流中断时补发 ``thinking_end`` / ``text.ended`` 再抛。

诚实边界：只覆盖**同步**流式路径的协议与事件形状，不覆盖 provider 适配器
的解析（``foundation/llm/parser.py``）与前端消费。
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from agentnodes.foundation.llm import LLMResponse, StreamChunk, ToolCall
from agentnodes.kernel.agent.loop.stream import AgentLoopStreamMixin


class _FakeClient:
    """最小 client 替身：只提供 stream / parse_response。"""

    def __init__(self, chunks: list[StreamChunk]) -> None:
        self._chunks = list(chunks)
        self.stream_calls: list[tuple[Any, Any]] = []
        self.consumed = 0

    def stream(self, messages, tools=None):  # noqa: ANN001, ANN202
        self.stream_calls.append((messages, tools))
        for chunk in self._chunks:
            self.consumed += 1
            yield chunk

    def parse_response(self, raw: dict) -> LLMResponse:
        msg = raw["choices"][0]["message"]
        calls = []
        for tc in msg.get("tool_calls") or []:
            raw_args = tc["function"].get("arguments") or "{}"
            try:
                args = json.loads(raw_args)
            except json.JSONDecodeError:
                args = {"_raw": raw_args}
            calls.append(
                ToolCall(
                    id=tc["id"], name=tc["function"]["name"], arguments=args,
                )
            )
        return LLMResponse(
            content=msg["content"] or "",
            tool_calls=calls,
            finish_reason=raw["choices"][0]["finish_reason"],
            usage=raw.get("usage") or {},
        )


class _StreamHost(AgentLoopStreamMixin):
    """最小宿主：提供 ``_emit`` / ``_effective_tools`` / ``client``。"""

    def __init__(self, chunks: list[StreamChunk]) -> None:
        self.events: list[tuple[str, dict]] = []
        self.client = _FakeClient(chunks)

    def _emit(self, event_type: str, data: dict | None = None) -> None:
        self.events.append((event_type, dict(data or {})))

    def _effective_tools(self, iteration: int) -> list:
        return []

    # -- 断言辅助 --

    @property
    def types(self) -> list[str]:
        return [t for t, _ in self.events]

    def data_of(self, event_type: str) -> list[dict]:
        return [d for t, d in self.events if t == event_type]


class TestStreamEventSequence:
    """事件顺序与 id 纪律。"""

    def test_full_event_sequence(self):
        host = _StreamHost([
            StreamChunk(delta_thinking="想一想"),
            StreamChunk(delta_content="你好"),
            StreamChunk(delta_content="世界", finish_reason="stop"),
        ])
        resp = host._stream_chat([{"role": "user", "content": "hi"}], 1)

        assert host.types == [
            "thinking_start",
            "text.started",
            "thinking_delta",
            "thinking_done",
            "text_delta",
            "text_delta",
            "thinking_end",
            "text.ended",
        ]
        # thinking 块必须在正文块**之前**建（前端 parts 按事件序持久化）
        assert host.types.index("thinking_start") < host.types.index("text.started")
        # thinking_done 只在首个文本 token 前发一次
        assert host.types.count("thinking_done") == 1
        assert host.types.index("thinking_done") < host.types.index("text_delta")
        # 收尾顺序：thinking_end 先于 text.ended
        assert host.types.index("thinking_end") < host.types.index("text.ended")
        # 内容累积
        assert resp.content == "你好世界"
        assert host.data_of("text.ended")[0]["text"] == "你好世界"

    def test_ids_are_stable_per_iteration(self):
        """同一轮内 text_id / think_id 各自一致，且互不相同。"""
        host = _StreamHost([
            StreamChunk(delta_thinking="t"),
            StreamChunk(delta_content="a"),
            StreamChunk(delta_content="b", finish_reason="stop"),
        ])
        host._stream_chat([{"role": "user", "content": "hi"}], 1)

        text_ids = {
            d["text_id"]
            for t, d in host.events
            if t in ("text.started", "text_delta", "text.ended")
        }
        think_ids = {
            d["think_id"]
            for t, d in host.events
            if t in ("thinking_start", "thinking_delta", "thinking_done", "thinking_end")
        }
        assert len(text_ids) == 1, "text_id 必须全轮一致（前端按 id 路由 delta）"
        assert len(think_ids) == 1, "think_id 必须全轮一致"
        assert text_ids != think_ids, "text_id 与 think_id 不得相同"

    def test_delta_carries_raw_content(self):
        """清洗后的 delta 与原始文本并行携带（event_log 保留模型原样输出）。"""
        host = _StreamHost([
            StreamChunk(delta_content="clean", raw_content="raw"),
            StreamChunk(finish_reason="stop"),
        ])
        host._stream_chat([{"role": "user", "content": "hi"}], 1)
        delta = host.data_of("text_delta")[0]
        assert delta["text"] == "clean"
        assert delta["raw"] == "raw"

    def test_thinking_raw_is_forwarded(self):
        host = _StreamHost([
            StreamChunk(delta_thinking="思考中", raw_thinking="思考中(raw)"),
            StreamChunk(finish_reason="stop"),
        ])
        host._stream_chat([{"role": "user", "content": "hi"}], 1)
        d = host.data_of("thinking_delta")[0]
        assert d["delta"] == "思考中"
        assert d["raw"] == "思考中(raw)"


class TestStreamToolCallAccumulation:
    """tool_call delta 跨 chunk 拼接（OpenAI SSE 协议）。"""

    def test_arguments_are_concatenated_across_chunks(self):
        host = _StreamHost([
            StreamChunk(delta_tool_calls=[{
                "index": 0, "id": "c1", "type": "function",
                "function": {"name": "probe", "arguments": '{"a":'},
            }]),
            StreamChunk(delta_tool_calls=[{
                "index": 0, "function": {"arguments": "1}"},
            }]),
            StreamChunk(finish_reason="tool_calls"),
        ])
        resp = host._stream_chat([{"role": "user", "content": "hi"}], 1)

        assert len(resp.tool_calls) == 1
        tc = resp.tool_calls[0]
        assert tc.id == "c1"
        assert tc.name == "probe"
        assert tc.arguments == {"a": 1}, "arguments 必须跨 chunk 拼接后解析"
        assert resp.finish_reason == "tool_calls"

    def test_index_gap_placeholder_is_dropped(self):
        """index 跳号时补的空位（无 name）在组装响应时被过滤。"""
        host = _StreamHost([
            StreamChunk(delta_tool_calls=[{
                "index": 1, "id": "c2", "type": "function",
                "function": {"name": "second", "arguments": "{}"},
            }]),
            StreamChunk(finish_reason="tool_calls"),
        ])
        resp = host._stream_chat([{"role": "user", "content": "hi"}], 1)

        assert [tc.name for tc in resp.tool_calls] == ["second"]

    def test_multiple_tools_keep_order(self):
        host = _StreamHost([
            StreamChunk(delta_tool_calls=[
                {"index": 0, "id": "a", "type": "function",
                 "function": {"name": "first", "arguments": "{}"}},
                {"index": 1, "id": "b", "type": "function",
                 "function": {"name": "second", "arguments": "{}"}},
            ]),
            StreamChunk(finish_reason="tool_calls"),
        ])
        resp = host._stream_chat([{"role": "user", "content": "hi"}], 1)
        assert [tc.id for tc in resp.tool_calls] == ["a", "b"]


class TestStreamUsageAndTermination:
    def test_usage_emitted_once_at_end(self):
        """usage 只在 LLM 调用结束时发一次（per-chunk 发会淹没 text_delta）。"""
        host = _StreamHost([
            StreamChunk(delta_content="a", usage={"prompt_tokens": 10}),
            StreamChunk(delta_content="b", usage={"prompt_tokens": 20}),
            StreamChunk(finish_reason="stop"),
        ])
        resp = host._stream_chat([{"role": "user", "content": "hi"}], 1)

        usages = host.data_of("llm_usage")
        assert len(usages) == 1, "usage 事件必须只发一次"
        assert usages[0]["prompt_tokens"] == 20, "保留最后一次 usage 快照"
        assert resp.usage == {"prompt_tokens": 20}

    def test_no_usage_event_without_usage(self):
        host = _StreamHost([StreamChunk(delta_content="a", finish_reason="stop")])
        host._stream_chat([{"role": "user", "content": "hi"}], 1)
        assert host.data_of("llm_usage") == []

    def test_finish_reason_stops_consumption(self):
        """拿到 finish_reason 即停：后续 chunk 不应被消费。"""
        host = _StreamHost([
            StreamChunk(delta_content="a", finish_reason="stop"),
            StreamChunk(delta_content="late"),
        ])
        resp = host._stream_chat([{"role": "user", "content": "hi"}], 1)
        assert host.client.consumed == 1
        assert resp.content == "a"

    def test_exception_emits_ending_then_raises(self):
        """流中断：先补发收尾事件（前端不留悬挂块），再抛。"""

        class _BoomClient(_FakeClient):
            def stream(self, messages, tools=None):  # noqa: ANN001, ANN202
                yield StreamChunk(delta_content="partial")
                raise RuntimeError("stream broken")

        host = _StreamHost([])
        host.client = _BoomClient([])
        with pytest.raises(RuntimeError, match="stream broken"):
            host._stream_chat([{"role": "user", "content": "hi"}], 1)

        assert host.types[-2:] == ["thinking_end", "text.ended"]
        assert host.data_of("text.ended")[0]["text"] == "partial"

    def test_tools_are_resolved_per_iteration(self):
        """工具集按迭代号解析（迭代后期可能裁剪工具）。"""
        seen: list[int] = []

        class _Host(_StreamHost):
            def _effective_tools(self, iteration: int) -> list:
                seen.append(iteration)
                return ["tool_a"]

        host = _Host([StreamChunk(finish_reason="stop")])
        host._stream_chat([{"role": "user", "content": "hi"}], 3)
        assert seen == [3]
        assert host.client.stream_calls[0][1] == ["tool_a"]


if __name__ == "__main__":  # pragma: no cover
    pytest.main([__file__, "-q"])

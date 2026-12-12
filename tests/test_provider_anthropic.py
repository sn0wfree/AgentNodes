"""Tests for the Anthropic provider adapter (native Messages API).

Anthropic is **not** OpenAI-compatible — endpoint, auth header, request
body, response body and stream events all differ. These tests pin the
translation layer (``provider/_anthropic_protocol.py``) and the adapter
hooks that wire it into the shared client.
"""

from __future__ import annotations

import json

import httpx
import pytest

from agentnodes.foundation.llm.config import LLMConfig
from agentnodes.foundation.llm.errors import LLMConfigError
from agentnodes.foundation.llm.openai_client import OpenAICompatClient
from agentnodes.foundation.llm.provider import (
    MODELS_DEV_ID,
    AnthropicAdapter,
    get_provider,
    get_provider_defaults,
)
from agentnodes.foundation.llm.provider._anthropic_protocol import (
    convert_messages,
    convert_payload,
    convert_response,
    convert_stream_event,
)

TOOL_SPEC = {
    "type": "function",
    "function": {
        "name": "read_file",
        "description": "read a file",
        "parameters": {
            "type": "object",
            "properties": {"path": {"type": "string"}},
            "required": ["path"],
        },
    },
}


def _config(**overrides) -> LLMConfig:
    base = {
        "provider": "anthropic",
        "model": "claude-sonnet-4-6",
        "base_url": "https://api.anthropic.com/v1",
        "api_key": "sk-ant-test",
        "max_tokens": 1024,
    }
    base.update(overrides)
    return LLMConfig(**base)


def _anthropic_response(**overrides) -> dict:
    payload = {
        "id": "msg_01",
        "type": "message",
        "role": "assistant",
        "model": "claude-sonnet-4-6",
        "content": [{"type": "text", "text": "hello"}],
        "stop_reason": "end_turn",
        "usage": {"input_tokens": 11, "output_tokens": 3},
    }
    payload.update(overrides)
    return payload


class TestAnthropicRegistration:
    """adapter 注册 + 渠道默认值。"""

    def test_registered(self):
        from agentnodes.foundation.llm.provider import _REGISTRY

        assert _REGISTRY["anthropic"] is AnthropicAdapter
        assert isinstance(get_provider("anthropic"), AnthropicAdapter)

    def test_models_dev_id(self):
        assert MODELS_DEV_ID["anthropic"] == "anthropic"

    def test_provider_defaults(self):
        defaults = get_provider_defaults("anthropic")
        assert defaults["base_url"] == "https://api.anthropic.com/v1"
        assert defaults["model"] == "claude-sonnet-4-6"


class TestAnthropicRequestConstruction:
    """请求构造：端点 / 鉴权头 / 请求体形态。"""

    @staticmethod
    def _capture(messages=None, tools=None, **cfg_overrides):
        captured: dict = {}

        def handler(request: httpx.Request) -> httpx.Response:
            captured["url"] = str(request.url)
            captured["headers"] = dict(request.headers)
            captured["body"] = json.loads(request.content.decode("utf-8"))
            return httpx.Response(200, json=_anthropic_response())

        client = OpenAICompatClient(
            _config(**cfg_overrides),
            transport=httpx.MockTransport(handler),
        )
        client.chat(
            messages if messages is not None else [{"role": "user", "content": "hi"}],
            tools=tools,
        )
        return captured

    def test_endpoint_is_messages_api(self):
        captured = self._capture()
        assert captured["url"] == "https://api.anthropic.com/v1/messages"

    def test_auth_uses_x_api_key_not_bearer(self):
        captured = self._capture()
        assert captured["headers"]["x-api-key"] == "sk-ant-test"
        assert "authorization" not in captured["headers"]

    def test_anthropic_version_header(self):
        captured = self._capture()
        assert captured["headers"]["anthropic-version"] == "2023-06-01"

    def test_missing_api_key_raises_before_request(self):
        client = OpenAICompatClient(_config(api_key=""))
        with pytest.raises(LLMConfigError):
            client.chat([{"role": "user", "content": "hi"}])

    def test_system_message_becomes_top_level_param(self):
        captured = self._capture(
            messages=[
                {"role": "system", "content": "you are helpful"},
                {"role": "user", "content": "hi"},
            ]
        )
        body = captured["body"]
        assert body["system"] == "you are helpful"
        assert all(m["role"] != "system" for m in body["messages"])

    def test_max_tokens_is_always_present(self):
        captured = self._capture()
        assert captured["body"]["max_tokens"] > 0

    def test_tools_use_input_schema(self):
        captured = self._capture(tools=[TOOL_SPEC])
        tool = captured["body"]["tools"][0]
        assert tool["name"] == "read_file"
        assert "input_schema" in tool
        assert "parameters" not in tool

    def test_unsupported_openai_fields_are_dropped(self):
        """Messages API 是严格 schema——多余字段直接 400。"""
        captured = self._capture(tools=[TOOL_SPEC])
        body = captured["body"]
        forbidden = ("parallel_tool_calls", "frequency_penalty", "presence_penalty", "seed", "stream_options")
        for key in forbidden:
            assert key not in body

    def test_tool_choice_translated(self):
        captured = self._capture(tools=[TOOL_SPEC])
        assert captured["body"]["tool_choice"] == {"type": "auto"}


class TestAnthropicResponseParsing:
    """响应归一化：content blocks → OpenAI 形状。"""

    def test_text_content(self):
        converted = convert_response(_anthropic_response())
        assert converted["choices"][0]["message"]["content"] == "hello"
        assert converted["choices"][0]["finish_reason"] == "stop"

    def test_usage_field_names(self):
        converted = convert_response(_anthropic_response())
        assert converted["usage"] == {
            "prompt_tokens": 11,
            "completion_tokens": 3,
            "total_tokens": 14,
        }

    @pytest.mark.parametrize(
    "stop_reason,expected",
    [
        ("end_turn", "stop"),
        ("tool_use", "tool_calls"),
        ("max_tokens", "length"),
        ("stop_sequence", "stop"),
    ],
)
    def test_stop_reason_mapping(self, stop_reason, expected):
        converted = convert_response(_anthropic_response(stop_reason=stop_reason))
        assert converted["choices"][0]["finish_reason"] == expected


def test_thinking_and_tool_use_blocks():
    converted = convert_response(
        _anthropic_response(
            content=[
                {"type": "thinking", "thinking": "hmm"},
                {"type": "text", "text": "answer"},
                {"type": "tool_use", "id": "toolu_1", "name": "read_file", "input": {"path": "a.py"}},
            ],
            stop_reason="tool_use",
        )
    )
    message = converted["choices"][0]["message"]
    assert message["content"] == "answer"
    assert message["reasoning_content"] == "hmm"
    call = message["tool_calls"][0]
    assert call["id"] == "toolu_1"
    assert call["function"]["name"] == "read_file"
    assert json.loads(call["function"]["arguments"]) == {"path": "a.py"}


def test_openai_shaped_payload_passes_through():
    """框架内部会把累积的 OpenAI 形状再解析一次——必须原样透传。"""
    raw = {"choices": [{"message": {"role": "assistant", "content": "x"}, "finish_reason": "stop"}]}
    assert convert_response(raw) is raw


class TestAnthropicMessageConversion:
    """OpenAI messages → Anthropic messages。"""

    def test_tool_result_becomes_user_block(self):
        system, messages = convert_messages([
            {"role": "user", "content": "read a.py"},
            {"role": "assistant", "content": "", "tool_calls": [
                {
                    "id": "call_1",
                    "type": "function",
                    "function": {"name": "read_file", "arguments": json.dumps({"path": "a.py"})},
                },
            ]},
            {"role": "tool", "tool_call_id": "call_1", "content": "file body"},
        ])
        assert system == ""
        assert messages[1]["role"] == "assistant"
        assert messages[1]["content"][0]["type"] == "tool_use"
        assert messages[1]["content"][0]["input"] == {"path": "a.py"}
        assert messages[2]["role"] == "user"
        assert messages[2]["content"][0] == {
            "type": "tool_result",
            "tool_use_id": "call_1",
            "content": "file body",
        }

    def test_consecutive_same_role_merged(self):
        _, messages = convert_messages([
            {"role": "user", "content": "a"},
            {"role": "user", "content": "b"},
        ])
        assert len(messages) == 1
        assert [b["text"] for b in messages[0]["content"]] == ["a", "b"]

    def test_system_messages_joined(self):
        system, messages = convert_messages([
            {"role": "system", "content": "one"},
            {"role": "system", "content": "two"},
            {"role": "user", "content": "hi"},
        ])
        assert system == "one\n\ntwo"
        assert len(messages) == 1


class TestAnthropicPayloadConversion:
    """请求体转换：只搬运 Anthropic 认识的字段。"""

    def test_stop_becomes_stop_sequences(self):
        payload = convert_payload({
            "model": "claude-sonnet-4-6",
            "max_tokens": 100,
            "messages": [{"role": "user", "content": "hi"}],
            "stop": ["END"],
        })
        assert payload["stop_sequences"] == ["END"]
        assert "stop" not in payload

    def test_tool_choice_variants(self):
        base = {"model": "m", "max_tokens": 1, "messages": [{"role": "user", "content": "x"}]}
        assert convert_payload({**base, "tool_choice": "required"})["tool_choice"] == {"type": "any"}
        assert convert_payload({**base, "tool_choice": "auto"})["tool_choice"] == {"type": "auto"}
        named = convert_payload({
            **base,
            "tool_choice": {"type": "function", "function": {"name": "read_file"}},
        })
        assert named["tool_choice"] == {"type": "tool", "name": "read_file"}


class TestAnthropicStreaming:
    """流式事件 → OpenAI chunk。"""

    @staticmethod
    def _sse(events: list) -> str:
        lines: list = []
        for event in events:
            lines.append("event: " + event["type"])
            lines.append("data: " + json.dumps(event))
        lines.append("")
        return "\n".join(lines)

    def _stream(self, events: list) -> list:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                text=self._sse(events),
                headers={"content-type": "text/event-stream"},
            )

        client = OpenAICompatClient(
            _config(),
            transport=httpx.MockTransport(handler),
        )
        return list(client.stream([{"role": "user", "content": "hi"}]))

    def test_text_and_thinking_deltas(self):
        chunks = self._stream([
            {"type": "message_start", "message": {"usage": {"input_tokens": 9}}},
            {"type": "content_block_delta", "index": 0, "delta": {"type": "thinking_delta", "thinking": "hmm"}},
            {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "hi"}},
            {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 4}},
        ])
        assert chunks[0].usage == {"prompt_tokens": 9, "completion_tokens": 0, "total_tokens": 9}
        assert chunks[1].delta_thinking == "hmm"
        assert chunks[2].delta_content == "hi"
        assert chunks[-1].finish_reason == "stop"
        assert chunks[-1].usage == {"prompt_tokens": 9, "completion_tokens": 4, "total_tokens": 13}

    def test_tool_call_deltas(self):
        chunks = self._stream([
            {
                "type": "content_block_start",
                "index": 0,
                "content_block": {"type": "tool_use", "id": "toolu_1", "name": "read_file", "input": {}},
            },
            {"type": "content_block_delta", "index": 0, "delta": {"type": "input_json_delta", "partial_json": "{\"path\":"}},
            {"type": "content_block_delta", "index": 0, "delta": {"type": "input_json_delta", "partial_json": "\"a.py\"}"}},
            {"type": "message_delta", "delta": {"stop_reason": "tool_use"}},
        ])
        first = chunks[0].delta_tool_calls[0]
        assert first["id"] == "toolu_1"
        assert first["function"]["name"] == "read_file"
        assert chunks[1].delta_tool_calls[0]["function"]["arguments"] == "{\"path\":"
        assert chunks[-1].finish_reason == "tool_calls"

    def test_unknown_events_are_ignored(self):
        assert convert_stream_event({"type": "ping"}) is None
        assert convert_stream_event({"type": "content_block_stop"}) is None
        signature = {"type": "content_block_delta", "delta": {"type": "signature_delta", "signature": "x"}}
        assert convert_stream_event(signature) is None


class TestAnthropicThinkingExtraction:
    """思考内容走 ``reasoning_content`` 字段（与其他 provider 一致）。"""

    def test_message_thinking(self):
        from agentnodes.foundation.llm.parser import parse_chat_response

        adapter = get_provider("anthropic")
        converted = convert_response(
            _anthropic_response(content=[{"type": "thinking", "thinking": "hmm"}, {"type": "text", "text": "ok"}])
        )
        parsed = parse_chat_response(converted, adapter=adapter)
        assert parsed.content == "ok"
        assert parsed.reasoning_content == "hmm"

    def test_delta_thinking(self):
        adapter = get_provider("anthropic")
        assert adapter.extract_thinking_from_delta({"reasoning_content": "hmm"}) == "hmm"

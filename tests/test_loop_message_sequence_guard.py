# -*- coding: utf-8 -*-
"""发往 provider 前的消息序列自检（阶段 2 · 批 4 · 方案 A）。

**钉的是什么**：``_make_strategy_ctx`` 做 messages 浅拷贝 + 调用方 rebind 的
契约，**漏 rebind** 会让 assistant(tool_calls) 轮丢在副本里 → 发给 provider
的序列缺 assistant 轮 → 严格 provider 直接 400（MiniMax 事故线）。

生产侧自检把这类事故从「远端 400」提前成「本地可读错误」——
**不改任何既有语义**（坏序列本来必被拒）。

测试分两层：
- **单元**：判定规则本身（与 ``tests/test_loop_message_ordering.py`` 的
  provider mock 同一套规则）；
- **接线**：校验确实接在 ``_get_response``（provider 收口）上——坏序列时
  provider **一次都没被调用**，且错误落在 ``result.error`` + error 事件。
"""
from __future__ import annotations

import asyncio
from typing import Any

from agentnodes.foundation.llm import LLMConfig, LLMResponse
from agentnodes.kernel.agent.builtin_tools import build_default_registry
from agentnodes.kernel.agent.loop.core import (
    AgentLoop,
    LoopResult,
    _message_sequence_error,
)

# ── 判定规则（单元）─────────────────────────────────────────────────


class TestSequenceRule:
    """规则与 provider 严格校验一致（见 provider mock）。"""

    def test_valid_sequences_pass(self):
        """**正向前提**：合法序列必须判为可发（否则守卫会误伤正常流程）。"""
        cases = {
            "空序列": [],
            "纯对话": [
                {"role": "system", "content": "s"},
                {"role": "user", "content": "u"},
            ],
            "工具轮完整": [
                {"role": "user", "content": "u"},
                {"role": "assistant", "content": "", "tool_calls": [
                    {"id": "c1", "name": "t", "arguments": {}},
                ]},
                {"role": "tool", "tool_call_id": "c1", "content": "r"},
            ],
            "一轮多工具": [
                {"role": "user", "content": "u"},
                {"role": "assistant", "content": "", "tool_calls": [
                    {"id": "c1", "name": "t", "arguments": {}},
                    {"id": "c2", "name": "t", "arguments": {}},
                ]},
                {"role": "tool", "tool_call_id": "c1", "content": "r1"},
                {"role": "tool", "tool_call_id": "c2", "content": "r2"},
            ],
        }
        for name, msgs in cases.items():
            assert _message_sequence_error(msgs) is None, f"{name} 应判为可发"

    def test_tool_without_preceding_assistant_is_rejected(self):
        """tool 消息前一条不是 assistant → 拒绝（provider 400 的形态）。"""
        err = _message_sequence_error([
            {"role": "user", "content": "u"},
            {"role": "tool", "tool_call_id": "c1", "content": "r"},
        ])
        assert err is not None
        assert "assistant" in err

    def test_leading_tool_message_is_rejected(self):
        """tool 消息在序列最前 → 拒绝。"""
        err = _message_sequence_error([
            {"role": "tool", "tool_call_id": "c1", "content": "r"},
        ])
        assert err is not None
        assert "assistant" in err

    def test_mismatched_tool_call_id_is_rejected(self):
        """tool_call_id 不在前一条 assistant 的 tool_calls 里 → 拒绝。"""
        err = _message_sequence_error([
            {"role": "user", "content": "u"},
            {"role": "assistant", "content": "", "tool_calls": [
                {"id": "c1", "name": "t", "arguments": {}},
            ]},
            {"role": "tool", "tool_call_id": "OTHER", "content": "r"},
        ])
        assert err is not None
        assert "tool_call_id" in err

    def test_assistant_without_tool_calls_is_rejected(self):
        """前一条是 assistant 但没有 tool_calls → 拒绝（provider 同样 400）。"""
        err = _message_sequence_error([
            {"role": "user", "content": "u"},
            {"role": "assistant", "content": "纯文本"},
            {"role": "tool", "tool_call_id": "c1", "content": "r"},
        ])
        assert err is not None
        assert "tool_call_id" in err


# ── 接线（provider 收口）───────────────────────────────────────────


def _build_loop(tmp_path, events: list) -> tuple[AgentLoop, Any]:
    """最小 AgentLoop + 计数替身（4 个入口挂满，R-008）。"""
    from llm_client_mock import patch_llm_client

    loop = AgentLoop(
        config=LLMConfig(api_key="sk-test"),
        registry=build_default_registry(),
        workspace=tmp_path,
    )
    loop._on_event = lambda kind, data=None: events.append((kind, data))

    calls: list[Any] = []

    def _chat(messages, **kwargs):
        calls.append(messages)
        return LLMResponse(content="ok", tool_calls=[], finish_reason="stop")

    patch_llm_client(loop, _chat)
    return loop, calls


class TestGuardIsWired:
    """守卫接在 ``_get_response``（provider 唯一收口）上。"""

    def test_bad_sequence_never_reaches_provider(self, tmp_path):
        """坏序列 → provider 一次都没被调用，错误落在 result.error。"""
        events: list = []
        loop, calls = _build_loop(tmp_path, events)
        result = LoopResult()

        bad = [
            {"role": "user", "content": "u"},
            {"role": "assistant", "content": "", "tool_calls": [
                {"id": "c1", "name": "t", "arguments": {}},
            ]},
            {"role": "tool", "tool_call_id": "MISMATCH", "content": "r"},
        ]

        async def _drive():
            return await loop._get_response(bad, 1, False, None, result)

        out = asyncio.run(_drive())

        assert out is None, "坏序列不应产生响应"
        assert calls == [], f"provider 不应被调用 —— {calls}"
        assert result.error, "错误必须落在 result.error"
        assert "tool_call_id" in result.error
        assert result.finished_reason == "error"
        assert any(k == "error" for k, _ in events), f"应发 error 事件 —— {events}"

    def test_valid_sequence_reaches_provider(self, tmp_path):
        """**正向前提**：合法序列照常发往 provider（守卫不误伤）。"""
        events: list = []
        loop, calls = _build_loop(tmp_path, events)
        result = LoopResult()

        good = [
            {"role": "user", "content": "u"},
            {"role": "assistant", "content": "", "tool_calls": [
                {"id": "c1", "name": "t", "arguments": {}},
            ]},
            {"role": "tool", "tool_call_id": "c1", "content": "r"},
        ]

        async def _drive():
            return await loop._get_response(good, 1, False, None, result)

        out = asyncio.run(_drive())

        assert out is not None, "合法序列应拿到响应"
        assert out.content == "ok"
        assert len(calls) == 1, f"provider 应被调用一次 —— {calls}"
        assert not result.error

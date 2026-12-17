"""Images must not be silently accepted while the vision path is incomplete."""

import asyncio
import base64
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import HTTPException
from starlette.requests import Request

from agentnodes.apps.chat import images as image_validation
from agentnodes.apps.chat.images import ImageValidationError, validate_images
from agentnodes.apps.chat.send_turn import (
    HistoryDeps,
    ImageHistoryUnavailable,
    SendTurnInput,
    precheck_history,
)
from agentnodes.foundation.llm import LLMConfig
from agentnodes.foundation.llm.vision import model_supports_images
from agentnodes.foundation.utils.token_utils import estimate_tokens
from agentnodes.interfaces.api import authz
from agentnodes.interfaces.api.routers import chat
from agentnodes.interfaces.api.schemas.chat import ChatMessageRequest
from agentnodes.kernel.agent.compact.core import CompactConfig, compact_messages
from agentnodes.kernel.agent.loop.core import AgentLoop
from agentnodes.kernel.agent.loop.engine import LoopEngineSpec
from agentnodes.kernel.agent.loop.engine_adapters import LoopPrepare
from agentnodes.kernel.agent.tools.core import ToolRegistry
from agentnodes.kernel.context.breakdown import estimate_context_breakdown
from agentnodes.kernel.events.event_v2 import EventType, EventV2
from agentnodes.kernel.gateway import Gateway, api_chat_request
from agentnodes.kernel.runtimes.nodes import agent_loop_node
from agentnodes.kernel.session import history_convert
from agentnodes.kernel.session.models import Message
from agentnodes.kernel.session.projection_models import ProjectedSession
from agentnodes.kernel.session.projector import Projector
from agentnodes.kernel.session.service import SessionService


@pytest.fixture(autouse=True)
def _restore_trace_context():
    """M3-C/D 测试跑了真实 AgentLoop/Gateway → 主线程 ambient trace
    ContextVar 被有意置位（loop._ensure_trace_context 只补不清）。
    本文件按纪律自清理：每例后恢复干净状态，不污染下游 trace 测试。"""
    yield
    from agentnodes.foundation.observability.trace import (
        _round_num,
        _session_id,
        _study_id,
        _trace_id,
    )

    _trace_id.set(None)
    _session_id.set(None)
    _study_id.set(None)
    _round_num.set(None)


@pytest.mark.parametrize("endpoint", ["send_async", "send_sync"])
def test_image_requests_fail_before_admission(endpoint, monkeypatch):
    monkeypatch.setattr(authz, "enforce_session_owned", lambda *_: None)
    service = Mock(side_effect=AssertionError("image request must not be admitted"))
    submit = AsyncMock(side_effect=AssertionError("image request must not be submitted"))
    monkeypatch.setattr(chat, "_get_session_service", service)
    monkeypatch.setattr(chat, "_send_via_gateway", submit)
    request = Request({
        "type": "http", "method": "POST", "path": "/", "headers": [],
        "query_string": b"",
    })
    body = ChatMessageRequest(
        session_id="s1", content="hello", images=["data:image/png;base64,iVBORw0KGgo="],
    )
    coroutine = getattr(chat, endpoint)(body, request)
    with pytest.raises(HTTPException) as exc:
        coroutine.send(None)
    assert exc.value.status_code == 422
    assert "图片输入尚未接通" in exc.value.detail
    service.assert_not_called()
    submit.assert_not_called()


@pytest.mark.parametrize(
    "images",
    [
        ["data:image/png;base64,%%%"],
        ["data:image/png;base64,/9j/"],
        ["data:image/svg+xml;base64,PHN2Zz4="],
        ["data:image/png;base64,iVBORw0KGgo="] * 5,
        ["data:image/png;base64," + "A" * (7 * 1024 * 1024)],
    ],
)
def test_image_validation_rejects_invalid_or_oversized_input(images):
    with pytest.raises(ImageValidationError):
        validate_images(images)


def test_image_validation_accepts_supported_signature():
    image = "data:image/png;base64,iVBORw0KGgo="
    assert validate_images([image]) == [image]


@pytest.mark.parametrize(
    ("media_type", "content"),
    [
        ("jpeg", b"\xff\xd8\xff"),
        ("gif", b"GIF89a"),
        ("webp", b"RIFF\x00\x00\x00\x00WEBP"),
    ],
)
def test_image_validation_accepts_supported_types(media_type, content):
    image = f"data:image/{media_type};base64,{base64.b64encode(content).decode()}"
    assert validate_images([image]) == [image]


def test_image_validation_enforces_decoded_size_at_limit(monkeypatch):
    monkeypatch.setattr(image_validation, "MAX_IMAGE_BYTES", 8)
    signature = b"\x89PNG\r\n\x1a\n"
    prefix = "data:image/png;base64,"
    valid = prefix + base64.b64encode(signature).decode()
    oversized = prefix + base64.b64encode(signature + b"x").decode()
    assert validate_images([valid]) == [valid]
    with pytest.raises(ImageValidationError):
        validate_images([oversized])


@pytest.mark.parametrize("text", ["describe this", ""])
def test_images_survive_projection_and_history_conversion(text):
    image = "data:image/png;base64,iVBORw0KGgo="
    state = ProjectedSession(session_id="s1")
    projector = Projector(Path("unused.db"))
    projector.apply(EventV2.create("s1", 1, EventType.MESSAGE_RECEIVED, {
        "message_id": "m1", "content": text, "images": [image],
    }), state)
    projector.apply(EventV2.create("s1", 2, EventType.MESSAGE_RECEIVED, {
        "message_id": "m2", "content": "next",
    }), state)
    rows = state.to_part_rows()
    assert [row["type"] for row in rows] == (["text", "image"] if text else ["image"])
    history = SessionService._convert_messages_to_history(state.to_messages())
    assert history[0]["role"] == "user"
    parts = history[0]["content"]
    assert parts[-1] == {"type": "image_url", "image_url": {"url": image}}
    if text:
        assert parts[0] == {"type": "text", "text": text}


def test_image_projection_is_replay_idempotent():
    event = EventV2.create("s1", 1, EventType.MESSAGE_RECEIVED, {
        "message_id": "m1", "content": "look",
        "images": ["data:image/png;base64,iVBORw0KGgo="],
    })
    projector = Projector(Path("unused.db"))
    state = ProjectedSession(session_id="s1")
    projector.apply(event, state)
    first = state.to_part_rows()
    projector.apply(event, state)
    replay = ProjectedSession(session_id="s1")
    projector.apply(event, replay)
    assert state.to_part_rows() == replay.to_part_rows() == first


@pytest.mark.parametrize(("text_limit", "image_limit"), [(4, 1000), (100, 40)])
def test_image_history_has_separate_text_and_image_budgets(
    monkeypatch, text_limit, image_limit,
):
    image = "data:image/png;base64,iVBORw0KGgo="
    monkeypatch.setattr(history_convert, "MAX_HISTORY_CHARS", text_limit)
    monkeypatch.setattr(history_convert, "MAX_HISTORY_IMAGE_URL_CHARS", image_limit)
    messages = [
        Message(message_id="m1", role="user", content="one", seq=1,
                metadata={"_parts": [{"type": "image", "url": image}]}),
        Message(message_id="m2", role="user", content="two", seq=2,
                metadata={"_parts": [{"type": "image", "url": image}]}),
        Message(message_id="m3", role="user", content="current", seq=3),
    ]
    history = SessionService._convert_messages_to_history(messages)
    assert len(history) == 1
    assert history[0]["content"] == [
        {"type": "text", "text": "two"},
        {"type": "image_url", "image_url": {"url": image}},
    ]


def test_queued_image_reaches_agent_loop_without_changing_text(monkeypatch):
    image = "data:image/png;base64,iVBORw0KGgo="
    seen = []

    class Loop:
        def arun(self, task, *, history, images):
            seen.append((task, history, images))
            return SimpleNamespace(
                error=None, messages=[], answer="ok", iterations=1, finished_reason="stop",
            )

    monkeypatch.setattr(agent_loop_node, "_run_coro_in_sync", lambda value: value)
    node = agent_loop_node.make_agent_loop_node(Loop())
    engine = SimpleNamespace(run=node)
    gateway = Gateway(
        client=SimpleNamespace(config=LLMConfig(model_supports_vision=True)),
        engine_factory=lambda: engine,
    )
    assert gateway.entry.submit(api_chat_request("s1", "look", images=[image])).accepted
    assert gateway.run_once()[0].ok
    assert seen == [("look", [], [image])]


@pytest.mark.parametrize("text", ["look", ""])
def test_image_reaches_gateway_single_llm_node(text):
    image = "data:image/png;base64,iVBORw0KGgo="
    client = Mock(config=LLMConfig(model_supports_vision=True))
    client.chat.return_value = SimpleNamespace(content="answer", usage={})
    gateway = Gateway(client=client)
    assert gateway.entry.submit(api_chat_request("s1", text, images=[image])).accepted
    result = gateway.run_once()[0]
    assert result.ok
    assert client.chat.call_args.args[0][-1]["content"] == (
        ([{"type": "text", "text": text}] if text else []) + [
        {"type": "image_url", "image_url": {"url": image}},
        ]
    )


def test_context_injection_keeps_images_out_of_text_query():
    image = "data:image/png;base64,iVBORw0KGgo="
    hub = Mock()
    hub.build.return_value = SimpleNamespace(
        items=[SimpleNamespace(content="context")], accounting={}, dropped=[],
    )
    client = Mock(config=LLMConfig(model_supports_vision=True))
    client.chat.return_value = SimpleNamespace(content="answer", usage={})
    gateway = Gateway(client=client, context_hub=hub)
    assert gateway.entry.submit(api_chat_request("s1", "look", images=[image])).accepted
    assert gateway.run_once()[0].ok
    assert hub.build.call_args.args[0].task_text == "look"
    assert client.chat.call_args.args[0][-1]["content"] == [
        {"type": "text", "text": "context\n\nlook"},
        {"type": "image_url", "image_url": {"url": image}},
    ]


@pytest.mark.parametrize("historical", [False, True])
def test_gateway_rejects_images_for_nonvision_model(historical):
    image = "data:image/png;base64,iVBORw0KGgo="
    engine = Mock()
    gateway = Gateway(
        client=SimpleNamespace(config=LLMConfig(model_supports_vision=False)),
        engine_factory=lambda: engine,
    )
    history = [{"role": "user", "content": [
        {"type": "image_url", "image_url": {"url": image}},
    ]}] if historical else None
    request = api_chat_request(
        "s1", "look", history=history, images=None if historical else [image],
    )
    assert gateway.entry.submit(request).accepted
    result = gateway.run_once()[0]
    assert not result.ok
    assert "confirmed image support" in result.error
    engine.run.assert_not_called()


def test_image_history_is_rejected_before_chat_admission():
    history = [{"role": "user", "content": [
        {"type": "image_url", "image_url": {"url": "data:image/png;base64,abc"}},
    ]}]
    deps = HistoryDeps(
        load_history=lambda session_id, keep_all: history,
        build_llm_config=lambda: None,
    )
    with pytest.raises(ImageHistoryUnavailable):
        precheck_history(SendTurnInput(session_id="s1", content="next"), deps)


@pytest.mark.parametrize("endpoint", ["send_async", "send_sync"])
def test_image_history_returns_422_before_attempt_or_submit(endpoint, monkeypatch):
    history = [{"role": "user", "content": [
        {"type": "image_url", "image_url": {"url": "data:image/png;base64,abc"}},
    ]}]
    service = Mock()
    service.load_history.return_value = history
    gateway = Mock()
    monkeypatch.setattr(authz, "enforce_session_owned", lambda *_: None)
    monkeypatch.setattr(chat, "_get_session_service", lambda: service)
    monkeypatch.setattr(chat, "_get_gateway", lambda: gateway)
    monkeypatch.setattr(chat, "_build_llm_config", lambda: None)
    request = Request({
        "type": "http", "method": "POST", "path": "/", "headers": [],
        "query_string": b"",
    })
    coroutine = getattr(chat, endpoint)(
        ChatMessageRequest(session_id="s1", content="next"), request,
    )
    with pytest.raises(HTTPException) as exc:
        coroutine.send(None)
    assert exc.value.status_code == 422
    assert "会话历史" in exc.value.detail
    service.store.create_attempt.assert_not_called()
    gateway.entry.submit.assert_not_called()


def test_loop_preparation_builds_current_multimodal_message():
    image = "data:image/png;base64,iVBORw0KGgo="
    loop = AgentLoop(
        config=LLMConfig(api_key=""), registry=ToolRegistry(),
        enable_goal_injection=False, enable_memory_injection=False, injectors=[],
    )
    spec = LoopEngineSpec(task="look", images=[image])
    ctx, _ = LoopPrepare(loop)(spec)
    assert ctx.messages[-1] == {
        "role": "user",
        "content": [
            {"type": "text", "text": "look"},
            {"type": "image_url", "image_url": {"url": image}},
        ],
    }


def test_agent_loop_forwards_images_to_engine(monkeypatch):
    """图片必须透传到引擎（统一引擎是唯一实现——legacy 已于阶段 2 批 3 退役）。"""
    image = "data:image/png;base64,iVBORw0KGgo="
    loop = AgentLoop(
        config=LLMConfig(api_key=""), registry=ToolRegistry(),
        enable_goal_injection=False, enable_memory_injection=False, injectors=[],
    )
    seen = []

    async def skeleton(task, context, history, images):
        seen.append((task, images))
        return "done"

    monkeypatch.setattr(loop, "_run_via_skeleton", skeleton)
    coroutine = loop.arun("look", images=[image])
    with pytest.raises(StopIteration) as done:
        coroutine.send(None)
    assert done.value.value == "done"
    assert seen == [("look", [image])]


def test_agent_loop_rejects_retired_legacy_engine():
    """``engine="legacy"`` 已退役 → **显式报错**（不是静默映射到统一引擎）。

    回退链的两个环境变量仍在读取，但 legacy 值同样显式拒绝——理由与
    ``core._LEGACY_RETIRED_MSG`` 一致：旧循环体已删除，没有任何可回退的目标。
    """
    loop = AgentLoop(
        config=LLMConfig(api_key=""), registry=ToolRegistry(),
        enable_goal_injection=False, enable_memory_injection=False, injectors=[],
    )
    with pytest.raises(ValueError, match="legacy"):
        asyncio.run(loop.arun("t", engine="legacy"))


def test_image_token_estimate_excludes_base64_length():
    def messages(image):
        return [
            {"role": "system", "content": "system"},
            {"role": "user", "content": [
                {"type": "text", "text": "你好"},
                {"type": "image_url", "image_url": {"url": image}},
            ]},
        ]

    short = messages("data:image/png;base64,abc")
    long = messages("data:image/png;base64," + "a" * 10000)
    assert estimate_tokens(short) == estimate_tokens(long)
    assert estimate_tokens(long) >= 256
    result = estimate_context_breakdown(long, [])
    assert result["images"] == 256
    assert result["user_text"] == 2
    assert result["meta_user_context"] == 0
    user_only = estimate_context_breakdown(long[1:], [])
    assert user_only["images"] == 256
    assert user_only["user_text"] == 2


@pytest.mark.parametrize(
    ("override", "source", "catalog_value", "expected"),
    [(True, "fallback", False, True), (False, "bundled", True, False),
     (None, "fallback", True, False), (None, "bundled", True, True),
     (None, "cached", False, False)],
)
def test_vision_capability_respects_override_and_rejects_unknown(
    override, source, catalog_value, expected,
):
    config = LLMConfig(
        provider="custom", model="selected", model_supports_vision=override,
        model_context_tokens=1000,
    )
    catalog = Mock()
    catalog.get_info.return_value = SimpleNamespace(
        source=source, supports_vision=catalog_value,
    )
    assert model_supports_images(config, catalog) is expected
    if override is None:
        catalog.get_info.assert_called_once_with("custom", "selected")
    else:
        catalog.get_info.assert_not_called()


def test_compaction_never_serializes_image_data_into_summary_text():
    image = "data:image/png;base64,very-secret-image"
    messages = []
    for i in range(5):
        messages.extend([
            {"role": "user", "content": [
                {"type": "text", "text": f"question {i}"},
                {"type": "image_url", "image_url": {"url": image}},
            ]},
            {"role": "assistant", "content": "answer"},
        ])
    llm = Mock()
    llm.chat.return_value = SimpleNamespace(content="summary")
    _, applied, _, recent = compact_messages(
        messages, config=CompactConfig(tail_turns=1, preserve_recent_tokens=500),
        threshold_tokens=0, llm_client=llm,
    )
    assert applied
    prompt = llm.chat.call_args.args[0][-1]["content"]
    assert "question 0" in prompt
    assert "[image]" in prompt
    assert image not in prompt
    assert image not in recent

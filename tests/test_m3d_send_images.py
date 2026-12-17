"""M3-D D1/D2 图片接线回归（send_turn 用例层，2026-12-01）。

方案：docs/design/m3d-wiring-plan-20261201.md（ast-grep 语义定位版）。
锁定契约：
- SendTurnInput.images → api_chat_request payload["images"]（透传）；
- message_received 发射带 images（持久化事实源 → 投影 image parts →
  刷新回放自愈）；
- D1 准入：不支持模型 → ImageNotSupportedError（submit 之前，零副作用）；
  vision 模型 → 放行；无图请求零变化；
- precheck 模型感知：含图历史在支持模型下放行、不支持模型下仍拒。
"""
from __future__ import annotations

import json

import pytest

from agentnodes.apps.chat.send_turn import (
    HistoryDeps,
    ImageHistoryUnavailable,
    ImageNotSupportedError,
    SendTurnDeps,
    SendTurnInput,
    precheck_history,
    send_turn,
)
from agentnodes.foundation.llm import LLMConfig

IMG = "data:image/png;base64,iVBORw0KGgo="


class FakeReceipt:
    def __init__(self):
        self.accepted = True
        self.reason = None
        self.session_id = "s1"
        self.current_size = 0


class FakeEntry:
    def __init__(self):
        self.submitted = []

    def submit(self, request, max_pending=None):
        self.submitted.append(request)
        return FakeReceipt()


class FakeGateway:
    def __init__(self):
        self.entry = FakeEntry()
        self._sinks = []
        self._sink_keys = set()

    def add_sink(self, sink):
        self._sinks.append(sink)
        return lambda: None

    def ensure_sink(self, key, factory):
        if key in self._sink_keys:
            return False
        self._sink_keys.add(key)
        self._sinks.append(factory())
        return True

    def consumer_running(self):
        return False

    def run_once(self, kinds=None):
        """非 receipt 非等待路径的同步回落（send_turn 用例层的既有形状）。"""
        return []


def _deps(gw, *, vision=True):
    """vision=True → cfg 带模型级 vision 覆盖（放行）；False → 拒绝。"""
    emitted: list[tuple[str, str, dict]] = []
    pushed: list[tuple[str, dict]] = []
    cfg = LLMConfig(provider="bundled", model="m",
                    model_supports_vision=vision)
    deps = SendTurnDeps(
        gateway=gw,
        load_history=lambda session_id, keep_all: [],
        update_attempt_status=lambda *a, **k: None,
        emit=lambda sid, kind, data: emitted.append((sid, kind, data)),
        publish_sse=lambda data, sid=None: pushed.append((sid, data)),
        build_llm_config=lambda: cfg,
        wait_timeout=lambda: 1.0,
    )
    return deps, emitted, pushed


@pytest.fixture
def env():
    gw = FakeGateway()
    deps, emitted, pushed = _deps(gw, vision=True)
    return {"gw": gw, "deps": deps, "emitted": emitted, "pushed": pushed}


class TestImagesReachRequest:
    @pytest.mark.asyncio
    async def test_images_reach_api_chat_request_payload(self, env):
        inp = SendTurnInput(session_id="s1", content="look", images=[IMG],
                            receipt_only=True)
        result = await send_turn(inp, env["deps"])
        assert result.accepted is True
        request = env["gw"].entry.submitted[-1]
        assert request.payload.get("images") == [IMG]

    @pytest.mark.asyncio
    async def test_no_images_keeps_payload_clean(self, env):
        inp = SendTurnInput(session_id="s1", content="plain", receipt_only=True)
        await send_turn(inp, env["deps"])
        request = env["gw"].entry.submitted[-1]
        assert "images" not in request.payload


class TestMessageReceivedCarriesImages:
    @pytest.mark.asyncio
    async def test_persist_emit_carries_images(self, env):
        """非 receipt 路径：record_user_message 发射的 message_received
        携带 images（投影事实源 → image parts → 回放自愈）。"""
        inp = SendTurnInput(session_id="s1", content="look", images=[IMG])
        from agentnodes.apps.chat.send_turn import NoRunExecuted

        with pytest.raises(NoRunExecuted):
            await send_turn(inp, env["deps"])
        message_received = [d for _, kind, d in env["emitted"]
                            if kind == "message_received"]
        assert message_received
        assert message_received[-1].get("images") == [IMG]

    @pytest.mark.asyncio
    async def test_no_images_keeps_emission_clean(self, env):
        inp = SendTurnInput(session_id="s1", content="plain")
        from agentnodes.apps.chat.send_turn import NoRunExecuted

        with pytest.raises(NoRunExecuted):
            await send_turn(inp, env["deps"])
        message_received = [d for _, kind, d in env["emitted"]
                            if kind == "message_received"]
        for d in message_received:
            assert "images" not in d


class TestAdmission:
    @pytest.mark.asyncio
    async def test_images_with_unsupported_model_raise_before_submit(self):
        """D1：不支持模型 + 图片 → ImageNotSupportedError，零副作用。"""
        gw = FakeGateway()
        deps, emitted, pushed = _deps(gw, vision=False)
        inp = SendTurnInput(session_id="s1", content="look", images=[IMG])
        with pytest.raises(ImageNotSupportedError) as exc:
            await send_turn(inp, deps)
        assert gw.entry.submitted == [], "准入失败不应 submit"
        assert emitted == [] and pushed == [], "准入失败不应有事件副作用"
        assert "image" in json.dumps(exc.value.detail)

    @pytest.mark.asyncio
    async def test_malformed_images_raise_before_submit(self):
        gw = FakeGateway()
        deps, _emitted, _pushed = _deps(gw, vision=True)
        inp = SendTurnInput(session_id="s1", content="look",
                            images=["not-a-data-url"])
        with pytest.raises(ImageNotSupportedError):
            await send_turn(inp, deps)
        assert gw.entry.submitted == []

    @pytest.mark.asyncio
    async def test_vision_model_admits_images(self):
        gw = FakeGateway()
        deps, _emitted, _pushed = _deps(gw, vision=True)
        inp = SendTurnInput(session_id="s1", content="look", images=[IMG])
        from agentnodes.apps.chat.send_turn import NoRunExecuted

        with pytest.raises(NoRunExecuted):
            # submit 已发生（receipt 被 accepted）；run_once 回落 [] →
            # NoRunExecuted 是非 consumer 路径的正常终态
            await send_turn(inp, deps)
        assert gw.entry.submitted


class TestPrecheckModelAware:
    def test_image_history_passes_for_vision_model(self):
        history = [{"role": "user", "content": [
            {"type": "text", "text": "hi"},
            {"type": "image_url", "image_url": {"url": IMG}},
        ]}]
        inp = SendTurnInput(session_id="s1", content="next")
        deps = HistoryDeps(
            load_history=lambda session_id, keep_all: history,
            build_llm_config=lambda: LLMConfig(
                provider="bundled", model="m", model_supports_vision=True,
            ),
        )
        assert precheck_history(inp, deps) == history

    def test_image_history_rejected_for_nonvision_model(self):
        history = [{"role": "user", "content": [
            {"type": "image_url", "image_url": {"url": IMG}},
        ]}]
        inp = SendTurnInput(session_id="s1", content="next")
        deps = HistoryDeps(
            load_history=lambda session_id, keep_all: history,
            build_llm_config=lambda: None,  # None → 不支持 → 拒绝
        )
        with pytest.raises(ImageHistoryUnavailable):
            precheck_history(inp, deps)

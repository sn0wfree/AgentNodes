"""Read-only pending agent-approval recovery query (replay/reload support).

The registry mirrors only gates that are currently waiting inside
``_check_no_progress``; the endpoint is read-only and must never return a
cleared/timed-out approval or another session's approval.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from agentnodes.interfaces.api import authz
from agentnodes.interfaces.api.routers import approval as approval_router
from agentnodes.kernel.agent.loop import approval_registry


def _register(**over):
    kwargs = dict(
        session_id="sess-rec",
        study_id=None,
        role="researcher",
        tool_hash="hash-1",
        window=3,
        iteration=2,
        timeout_s=1800.0,
        on_timeout="continue",
        message="连续相同工具调用",
    )
    kwargs.update(over)
    return approval_registry.register_pending_approval(**kwargs)


def test_registry_returns_current_approval_and_clears():
    key = _register(session_id="sess-rec-1")
    try:
        item = approval_registry.latest_pending_approval("sess-rec-1")
        assert item is not None
        assert item["session_id"] == "sess-rec-1"
        assert item["role"] == "researcher"
        assert item["iteration"] == 2
        assert item["tool_hash"] == "hash-1"
        assert item["message"] == "连续相同工具调用"
        assert item["requested_at"] > 0
        assert approval_registry.latest_pending_approval("other-session") is None
    finally:
        approval_registry.clear_pending_approval(key)
    assert approval_registry.latest_pending_approval("sess-rec-1") is None


def test_registry_keeps_one_latest_per_session_across_study_alias():
    k1 = _register(session_id="round-1", study_id="study-x", iteration=1)
    k2 = _register(session_id="round-1", study_id="study-x", iteration=2)
    try:
        latest = approval_registry.latest_pending_approval("round-1")
        assert latest is not None and latest["iteration"] == 2
        by_study = approval_registry.latest_pending_approval("study-x")
        assert by_study is not None and by_study["iteration"] == 2
    finally:
        approval_registry.clear_pending_approval(k1)
        approval_registry.clear_pending_approval(k2)


@pytest.mark.asyncio
async def test_pending_endpoint_returns_only_live_approval(monkeypatch):
    monkeypatch.setattr(authz, "enforce_session_owned", lambda *a, **k: None)
    key = _register(session_id="sess-api", iteration=4)
    try:
        req = SimpleNamespace(state=SimpleNamespace(user_id="u1"))
        res = await approval_router.pending_agent_approval(req, session_id="sess-api")
        assert res["status"] == "ok"
        assert res["session_id"] == "sess-api"
        approval = res["approval"]
        assert approval is not None
        assert approval["iteration"] == 4
        # fallback so frontend AgentApprovalDialog has a study_id key
        assert approval["study_id"] == "sess-api"

        missing = await approval_router.pending_agent_approval(req, session_id="sess-other")
        assert missing["approval"] is None
    finally:
        approval_registry.clear_pending_approval(key)
    req = SimpleNamespace(state=SimpleNamespace(user_id="u1"))
    after = await approval_router.pending_agent_approval(req, session_id="sess-api")
    assert after["approval"] is None


def test_registry_derives_study_id_from_round_session_for_frontend_key():
    key = _register(session_id="study:st-9:round:2", study_id=None, iteration=3)
    try:
        item = approval_registry.latest_pending_approval("st-9")
        assert item is not None
        assert item["iteration"] == 3
        assert item["study_id"] == "st-9"
        # also matches the study channel alias
        assert approval_registry.latest_pending_approval("study:st-9") is not None
    finally:
        approval_registry.clear_pending_approval(key)


def test_registry_uses_trace_study_id_when_loop_session_differs():
    from agentnodes.foundation.observability.trace import bind_trace

    with bind_trace(study_id="st-trace"):
        key = _register(session_id="chat-round-session", study_id=None, iteration=1)
    try:
        item = approval_registry.latest_pending_approval("st-trace")
        assert item is not None
        assert item["study_id"] == "st-trace"
        assert approval_registry.latest_pending_approval("chat-round-session") is not None
    finally:
        approval_registry.clear_pending_approval(key)


@pytest.mark.asyncio
async def test_check_no_progress_registers_before_emitting_and_clears_after():
    from agentnodes.foundation.observability import hanging_events
    from agentnodes.kernel.agent.loop.progress import AgentLoopProgressMixin

    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(hanging_events, "record_event", lambda *a, **k: None)
    seen_during_emit: list[dict] = []

    class _FakeLoop(AgentLoopProgressMixin):
        def __init__(self):
            self.session_id = "study:st-timing:round:1"
            self._role = "researcher"
            self.no_progress_window = 3
            self._approval_timeout = 1800.0
            self._approval_on_timeout = "continue"
            self._recent_hashes = []
            self._circuit_breaker = None
            self._approval_response = None

        def _detect_no_progress(self):
            return True

        def _trace_and_emit(self, event_type, data=None):
            if event_type == "agent_approval_requested":
                item = approval_registry.latest_pending_approval("st-timing")
                assert item is not None, "must be registered BEFORE event emission"
                seen_during_emit.append(item)

        def _emit(self, event_type, data=None):
            pass

        async def _await_approval(self):
            return True

    try:
        fake = _FakeLoop()
        result = SimpleNamespace(finished_reason=None, answer="")
        response = SimpleNamespace(content="")
        should_exit = await fake._check_no_progress(
            ["tool-hash"], response, result, 4,
        )
        assert should_exit is False
        assert len(seen_during_emit) == 1
        assert seen_during_emit[0]["study_id"] == "st-timing"
        assert approval_registry.latest_pending_approval("st-timing") is None
    finally:
        monkeypatch.undo()


@pytest.mark.asyncio
async def test_pending_endpoint_matches_frontend_key_for_round_loop_session(monkeypatch):
    monkeypatch.setattr(authz, "enforce_session_owned", lambda *a, **k: None)
    key = _register(
        session_id="study:st-9:round:2", study_id=None, iteration=5,
    )
    try:
        req = SimpleNamespace(state=SimpleNamespace(user_id="u1"))
        res = await approval_router.pending_agent_approval(req, session_id="st-9")
        approval = res["approval"]
        assert approval is not None
        assert approval["iteration"] == 5
        assert approval["study_id"] == "st-9"
    finally:
        approval_registry.clear_pending_approval(key)

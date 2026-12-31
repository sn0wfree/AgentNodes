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

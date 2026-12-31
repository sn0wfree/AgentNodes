"""Permission recovery: live in-memory pending snapshot + async history route.

The SQLite persister is best-effort; a still-waiting permission handshake must
be visible to the recovery query even when its pending row was not written.
Resolved/timed-out/cancelled requests disappear immediately and cannot be
resurrected by the recovery query.
"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from agentnodes.interfaces.api import authz, composition
from agentnodes.interfaces.api.routers import permission as permission_router
from agentnodes.kernel.permission import (
    PermissionAction,
    PermissionDecision,
    PermissionGateway,
    PermissionResponse,
)


@pytest.mark.asyncio
async def test_gateway_pending_requests_tracks_only_waiting_handshakes():
    gateway = PermissionGateway(timeout_s=5.0, persister=None)
    task = asyncio.create_task(
        gateway.request(
            tool_call_id="tc-live",
            tool_name="write_file",
            args={
                "__session_id__": "sess-rec",
                "__tool_name__": "write_file",
                "path": "/tmp/x.py",
            },
            decision=PermissionDecision(
                action=PermissionAction.ASK, target="/tmp/x.py",
            ),
            timeout=5.0,
        )
    )
    try:
        for _ in range(5):
            if gateway.pending_requests("sess-rec"):
                break
            await asyncio.sleep(0)
        items = gateway.pending_requests("sess-rec")
        assert len(items) == 1
        item = items[0]
        assert item["tool_call_id"] == "tc-live"
        assert item["tool_name"] == "write_file"
        assert item["status"] == "pending"
        assert item["args"]["path"] == "/tmp/x.py"
        assert item["target"] == "/tmp/x.py"
        assert gateway.pending_requests("other-session") == []

        assert gateway.respond(
            "tc-live", PermissionResponse(action=PermissionAction.ALLOW)
        )
        result = await task
        assert result.action == PermissionAction.ALLOW
        assert gateway.pending_requests("sess-rec") == []
    finally:
        if not task.done():
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task


@pytest.mark.asyncio
async def test_permission_history_merges_live_pending_when_db_row_missing(monkeypatch):
    live_item = {
        "tool_call_id": "tc-live",
        "session_id": "sess-rec",
        "tool_name": "write_file",
        "target": "/tmp/x.py",
        "pattern": "*.py",
        "args": {"path": "/tmp/x.py"},
        "status": "pending",
        "created_at": "2026-12-31T00:00:01+00:00",
    }

    class _StubGateway:
        def pending_requests(self, session_id):
            return [dict(live_item)] if session_id == "sess-rec" else []

    monkeypatch.setattr(authz, "enforce_session_owned", lambda *a, **k: None)
    def _history(session_id, *, limit=50, status=None):
        if status == "pending":
            return []  # simulates persister miss: no pending row in DB
        return [{
            "tool_call_id": "tc-old",
            "tool_name": "write_file",
            "status": "resolved",
            "created_at": "2026-12-31T00:00:00+00:00",
        }]

    monkeypatch.setattr(composition, "query_permission_history", _history)
    monkeypatch.setattr(
        composition, "get_permission_gateway",
        lambda request=None: _StubGateway(),
    )
    req = SimpleNamespace(state=SimpleNamespace(user_id="u1"))

    res = await permission_router.permission_history(
        req, session_id="sess-rec", limit=50, status="pending",
    )
    items = res["items"]
    assert [i["tool_call_id"] for i in items] == ["tc-live"]
    assert items[0]["status"] == "pending"
    assert items[0]["tool_name"] == "write_file"

    resolved = await permission_router.permission_history(
        req, session_id="sess-rec", limit=50, status="resolved",
    )
    # live pending only merges into pending/all queries, never a resolved filter
    assert all(i["status"] != "pending" for i in resolved["items"])

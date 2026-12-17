"""POST /api/chat/session/{id}/fork HTTP 契约测试（2026-11-28 分叉 B1）。

覆盖：200 happy path（真件 service）、404 未知会话、400 非法 boundary、
409 忙碌会话、409 InMemory 降级（RuntimeError 映射）。
夹具对齐 test_chat_control_contract.py。
"""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from agentnodes.interfaces.api.app import create_app
from agentnodes.interfaces.api.auth_tokens import create_token
from agentnodes.kernel.session.service import SessionService
from agentnodes.kernel.session.state.event_store import EventStore
from agentnodes.kernel.session.store import SessionStore

sys_path = str(Path(__file__).resolve().parents[1] / "src")


@pytest.fixture
def client(tmp_path, monkeypatch):
    import agentnodes.interfaces.api.routers.chat as chat_router
    import agentnodes.kernel.session.db as session_db

    db_path = str(tmp_path / "fork_contract.db")
    monkeypatch.setenv("AGENTNODES_SESSION_DB", db_path)
    monkeypatch.setattr(session_db, "_get_db_path", lambda: db_path)
    from agentnodes.kernel.session.db import _get_db_at

    _get_db_at(db_path)

    store = SessionStore(db_path)
    bus = EventStore(db_path=Path(db_path))
    service = SessionService(store=store, event_bus=bus)
    monkeypatch.setattr(chat_router, "_get_session_service", lambda: service)

    c = TestClient(create_app())
    c.headers.update({"Authorization": f"Bearer {create_token('admin')}"})
    c.headers.update({"x-fork-service": "1"})  # 标记位，测试内不使用
    return c, service, bus


def _seed_session_with_turns(service, bus) -> str:
    # user_id 必须与鉴权 token 的请求身份一致（authz 无 admin 旁路）
    service.create_session("src", title="契约源会话", user_id="admin")
    bus.emit("src", "message_received", {
        "message_id": "u1", "user_message_id": "u1", "role": "user",
        "content": "q1", "attempt_id": "a1",
    })
    bus.emit("src", "assistant_message", {
        "message_id": "as1", "content": "r1", "attempt_id": "a1",
    })
    return "src"


class TestForkContract:
    def test_fork_200_happy_path(self, client):
        c, service, bus = client
        _seed_session_with_turns(service, bus)

        response = c.post(
            "/api/chat/session/src/fork",
            json={"at_message_id": "as1", "boundary": "before"},
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["forked_from"] == "src"
        assert body["title"] == "契约源会话 · 分叉1"
        # before as1 → 锚定回合起点 u1（seq2）→ at_seq=1（仅 session.created）
        assert body["copied_events"] == 1
        assert body["at_seq"] == 1
        assert body["message_count"] == 0
        # 新会话在列表接口可见
        listing = c.get("/api/chat/session", params={"limit": 50})
        assert listing.status_code == 200
        ids = [s["id"] for s in listing.json()["sessions"]]
        assert body["new_session_id"] in ids

    def test_fork_404_unknown_session(self, client):
        c, _service, _bus = client
        response = c.post(
            "/api/chat/session/ghost/fork",
            json={"at_seq": 1},
        )
        assert response.status_code == 404

    def test_fork_400_unknown_message(self, client):
        c, service, bus = client
        _seed_session_with_turns(service, bus)
        response = c.post(
            "/api/chat/session/src/fork",
            json={"at_message_id": "ghost", "boundary": "before"},
        )
        assert response.status_code == 404  # 消息不存在 → LookupError → 404

    def test_fork_400_bad_boundary(self, client):
        c, service, bus = client
        _seed_session_with_turns(service, bus)
        response = c.post(
            "/api/chat/session/src/fork",
            json={"at_message_id": "u1", "boundary": "middle"},
        )
        assert response.status_code == 400

    def test_fork_409_busy_session(self, client, monkeypatch):
        c, service, bus = client
        _seed_session_with_turns(service, bus)
        monkeypatch.setattr(
            "agentnodes.apps.chat.attempts_query.query_live_attempts",
            lambda *a, **k: [{"status": "running", "attempt_id": "a1"}],
        )
        response = c.post(
            "/api/chat/session/src/fork",
            json={"at_seq": 2},
        )
        assert response.status_code == 409
        assert "运行" in response.json()["detail"]

    def test_fork_409_degraded_runtime(self, client, monkeypatch):
        c, service, bus = client
        _seed_session_with_turns(service, bus)
        # InMemory 降级：fork_session 抛 RuntimeError → 409
        monkeypatch.setattr(
            "agentnodes.apps.chat.attempts_query.query_live_attempts",
            lambda *a, **k: [],
        )
        stub = SimpleNamespace(store=SimpleNamespace(), fork_session=Mock(
            side_effect=RuntimeError("fork() requires a SQLite backend"),
        ))
        import agentnodes.interfaces.api.routers.chat as chat_router

        monkeypatch.setattr(chat_router, "_get_session_service", lambda: stub)
        response = c.post(
            "/api/chat/session/src/fork",
            json={"at_seq": 2},
        )
        assert response.status_code == 409

    def test_fork_401_without_token(self, tmp_path, monkeypatch):
        import agentnodes.kernel.session.db as session_db

        db_path = str(tmp_path / "fork_auth.db")
        monkeypatch.setattr(session_db, "_get_db_path", lambda: db_path)
        c = TestClient(create_app())  # 无 Authorization
        response = c.post(
            "/api/chat/session/any/fork",
            json={"at_seq": 1},
        )
        assert response.status_code in (401, 403)

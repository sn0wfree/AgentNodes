"""Session id validation at creation entry (defense in depth)."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from agentnodes.interfaces.api.routers import web_session as ws


class _Cursor:
    def __init__(self, row=None):
        self._row = row

    def fetchone(self):
        return self._row


class _Conn:
    """Fake DB connection recording inserts; SELECT optionally returns a row."""

    def __init__(self, existing=None):
        self.existing = existing
        self.inserts = []

    def execute(self, sql, params=()):
        if sql.startswith("SELECT"):
            return _Cursor(self.existing)
        self.inserts.append((sql, params))
        return _Cursor(None)

    def commit(self):
        pass


def _req(user_id="u1"):
    return SimpleNamespace(state=SimpleNamespace(user_id=user_id))


def _row(sid: str):
    return {
        "id": sid, "user_id": "u1", "title": "legacy", "created_at": 1.0,
        "updated_at": 2.0, "starred": 0, "tags_json": "[]",
        "message_count": 0, "archived": 0,
    }


@pytest.mark.parametrize(
    "bad_id",
    ["", ".", "..", "a/b", "a\\b", " ", "a b", "a\x00b", "x" * 129],
)
def test_validate_new_session_id_rejects_bad_values(bad_id):
    with pytest.raises(HTTPException) as exc:
        ws._validate_new_session_id(bad_id)
    assert exc.value.status_code == 422


@pytest.mark.parametrize(
    "good_id",
    ["sess-1", str(12345678), "dag:my-flow_1", "A" * 128, "中文会话"],
)
def test_validate_new_session_id_accepts_normal_ids(good_id):
    ws._validate_new_session_id(good_id)


def test_create_session_rejects_invalid_new_id_without_insert(monkeypatch):
    conn = _Conn(existing=None)
    monkeypatch.setattr(ws, "_get_db", lambda: conn)
    with pytest.raises(HTTPException) as exc:
        asyncio.run(ws.create_session(
            ws.WebSessionCreate(title="bad", id=".."), _req(),
        ))
    assert exc.value.status_code == 422
    assert conn.inserts == [], "非法 id 不得写入 sessions"


def test_existing_legacy_session_id_is_still_idempotent(monkeypatch):
    """既有非常规 id 的会话保持兼容：POST 同 id 返回已有会话，不校验不重插。"""
    conn = _Conn(existing=_row(".."))
    monkeypatch.setattr(ws, "_get_db", lambda: conn)
    result = asyncio.run(ws.create_session(
        ws.WebSessionCreate(title="whatever", id=".."), _req(),
    ))
    assert result["id"] == ".."
    assert result["title"] == "legacy"
    assert conn.inserts == []


def test_create_session_inserts_valid_new_id(monkeypatch):
    conn = _Conn(existing=None)
    monkeypatch.setattr(ws, "_get_db", lambda: conn)
    result = asyncio.run(ws.create_session(
        ws.WebSessionCreate(title="ok", id="dag:flow-1"), _req(),
    ))
    assert result["id"] == "dag:flow-1"
    assert len(conn.inserts) == 1

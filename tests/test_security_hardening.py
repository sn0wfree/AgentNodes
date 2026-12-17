"""Security regression tests (Phase 1 hardening).

Covers:
    - SPA static path traversal blocked
    - Token forgery rejected (HMAC signature required)
    - Mutating /api/system/* requires auth; GET stays public
    - Session IDOR: owner-only read/update/delete/list_messages
    - SSE /chat/events ownership
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def app():
    from agentnodes.interfaces.api.app import create_app
    return create_app(workspace_path=None)


@pytest.fixture
def client(app):
    return TestClient(app)


@pytest.fixture
def auth_headers(client):
    resp = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "admin"},
    )
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


# ── Path traversal ──────────────────────────────────────────────────


class TestPathTraversal:
    def test_dotdot_segments_rejected(self, client, tmp_path: Path):
        """GET /../ etc must never leak files outside the static dir.

        Traversal that escapes the dir → 404. Variants that don't exist
        as real paths fall through to the SPA index.html (200) — the
        security property is that no file contents are served.
        """
        for evil in (
            "..%2f..%2f..%2fetc%2fpasswd",
            "%2e%2e%2f%2e%2e%2f%2e%2e%2fetc%2fpasswd",
            "..%5c..%5cetc%5cpasswd",
        ):
            resp = client.get(f"/{evil}")
            assert resp.status_code in (200, 404), (evil, resp.status_code)
            assert "root:" not in resp.text, f"passwd leaked via {evil}"
            assert resp.status_code == 404 or resp.text.lstrip().lower().startswith(
                "<!doctype html>"
            ), evil

    def test_encoded_traversal_does_not_leak_env(
        self, client, tmp_path: Path
    ):
        """Regression: %2e%2e must not read ~/.quantnodes/.env."""
        import os
        env_path = Path(os.path.expanduser("~/.quantnodes/.env"))
        if not env_path.exists():
            pytest.skip("no ~/.quantnodes/.env on this machine")
        resp = client.get(
            "/%2e%2e/%2e%2e/%2e%2e/%2e%2e/%2e%2e/.quantnodes/.env"
        )
        assert resp.status_code == 404


# ── Token forgery ───────────────────────────────────────────────────


class TestTokenForgery:
    def test_unsigned_token_rejected(self, client):
        """Old bare-base64 tokens must no longer authenticate."""
        import base64

        forged = base64.urlsafe_b64encode(
            json.dumps({"sub": "admin", "exp": 9999999999}).encode()
        ).decode()
        resp = client.get("/api/goal/status", headers={
            "Authorization": f"Bearer {forged}",
        })
        assert resp.status_code == 401

    def test_tampered_signature_rejected(self, client):
        resp = client.post(
            "/api/auth/login",
            json={"username": "admin", "password": "admin"},
        )
        token = resp.json()["access_token"]
        payload, sig = token.rsplit(".", 1)
        # **翻中间一位**——不是最后一位。
        #
        # **为什么不是最后一位**（2026-11-10 实测定位）：签名是 32 字节的
        # HMAC-SHA256，base64url 无填充 = 43 字符 = 258 bit，而 32 字节只有
        # 256 bit ——**末位的低 2 bit 是填充位，解码时被丢弃**。所以翻转最后
        # 一个字符，有约 **1/16（6.25%）** 的概率解出**完全相同的字节**：
        # 签名没被真正篡改 → 中间件放行 → 请求落到路由 → 因为缺 `session_id`
        # 而返回 **422** 而不是 401。实测 4000 次采样命中 266 次（6.7%）。
        #
        # 旧实现丢的是**第一个**字符（长度少 1 位 → base64 非法 → 422），
        # 改成翻末位后长度对了，但填充位的问题还在——这个测试一直在
        # "偶发失败"，只是没人把概率量出来。
        #
        # 中间位置（第 5 位）6 bit 全部有效，翻转必然改变字节 —— 实测
        # 2000 次采样 0 次碰撞。
        idx = 5
        alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
        ch = sig[idx]
        bad_sig = sig[:idx] + alphabet[(alphabet.index(ch) + 1) % 64] + sig[idx + 1:]
        resp2 = client.get("/api/goal/status", headers={
            "Authorization": f"Bearer {payload}.{bad_sig}",
        })
        assert resp2.status_code == 401, resp2.text
        assert "token" in resp2.text.lower()

    def test_expired_token_rejected(self, client):

        from agentnodes.interfaces.api.auth_tokens import create_token

        expired = create_token("admin", ttl=-100)
        resp = client.get("/api/goal/status", headers={
            "Authorization": f"Bearer {expired}",
        })
        assert resp.status_code == 401

    def test_signed_token_accepted(self, client, auth_headers):
        resp = client.get("/api/goal/status", headers=auth_headers)
        # 401 = auth failed; 422 = missing query params (auth PASSED)
        assert resp.status_code != 401


# ── /api/system/ mutation requires auth ─────────────────────────────


class TestSystemMutationAuth:
    def test_put_llm_requires_token(self, client):
        resp = client.put("/api/system/llm", json={
            "provider": "nvidia", "model": "z-ai/glm-5.2",
        })
        assert resp.status_code == 401

    def test_get_llm_stays_public(self, client):
        resp = client.get("/api/system/llm")
        assert resp.status_code == 200


# ── Session IDOR ────────────────────────────────────────────────────


class TestUserDbWorkerIsolation:
    """user DB 的 worker 隔离（xdist 并行全量偶发 ``database is locked`` 的根因）。

    **为什么需要**：``get_user_db()`` 的默认位置是
    ``Path.home()/".agentnodes"`` ⇒ 同一台机器上 12 个 xdist worker 共写
    **同一个** sqlite 文件；``UserDB._lock`` 是**进程内**的
    ``threading.Lock``，跨 worker 无效 ⇒ 撞上别人的写事务就是
    ``sqlite3.OperationalError: database is locked``。

    **修法**（``tests/conftest.py``）：按 ``PYTEST_XDIST_WORKER`` 给每个
    worker 一份 user DB；**串行运行时该变量为空 ⇒ 落回原位置，行为不变**。
    """

    def test_user_db_path_is_worker_scoped(self) -> None:
        """xdist 下 user DB 落在**本 worker 专属**目录；串行下位置不变。"""
        import os

        from agentnodes.interfaces.api.user_db import get_user_db

        db_path = get_user_db()._db_path
        worker = os.environ.get("PYTEST_XDIST_WORKER", "")
        if worker:
            assert db_path.parent.name == worker, (
                f"user DB 必须每 worker 一份（当前 {db_path}）"
            )
            assert db_path.parent.parent.name == "_userdb"
        else:
            assert db_path.parent.name == ".agentnodes", (
                f"串行运行必须落在 ~/.agentnodes（当前 {db_path}）"
            )


class TestSessionIDOR:
    def _make_two_users(self, client, auth_headers) -> tuple[str, str]:
        """Create session for 'admin' + a second user's session.

        **裸 sqlite 连接要自己兜并发**（2026-12-04）：这里直连
        ``db._db_path``，绕过了 ``UserDB._lock``（那是**进程内**的
        ``threading.Lock``，跨 xdist worker 无效）⇒ 撞上别的 worker 的写事务
        会报 ``database is locked``。故：给 ``busy_timeout``（等锁而非立刻失败）
        + 有限重试。
        """
        import sqlite3
        import time
        import uuid

        from agentnodes.interfaces.api.user_db import get_user_db, hash_password
        db = get_user_db()
        row = (
            str(uuid.uuid4()), "alice", "Alice",
            hash_password("alicepw"), time.time(),
        )
        last_err: Exception | None = None
        for attempt in range(5):
            try:
                with sqlite3.connect(str(db._db_path), timeout=30.0) as conn:
                    conn.execute(
                        "INSERT OR IGNORE INTO users "
                        "(id, username, display_name, password_hash, created_at) "
                        "VALUES (?, ?, ?, ?, ?)",
                        row,
                    )
                last_err = None
                break
            except sqlite3.OperationalError as exc:
                # **只对锁争用重试**：其它 OperationalError（如表结构/约束问题）
                # 重试没有意义，只会让这条用例白等约 3s 后照样失败。
                if "locked" not in str(exc).lower():
                    raise
                last_err = exc
                time.sleep(0.2 * (attempt + 1))
        if last_err is not None:
            raise last_err

        # admin's session
        resp = client.post("/api/chat/session", headers=auth_headers, json={
            "title": "admin-session",
        })
        admin_sid = resp.json()["id"]

        # alice logs in and creates her session
        alice = client.post(
            "/api/auth/login",
            json={"username": "alice", "password": "alicepw"},
        )
        alice_h = {"Authorization": f"Bearer {alice.json()['access_token']}"}
        resp = client.post("/api/chat/session", headers=alice_h, json={
            "title": "alice-session",
        })
        alice_sid = resp.json()["id"]
        return admin_sid, alice_sid, alice_h

    def test_admin_cannot_read_alice_session(self, client, auth_headers):
        _, alice_sid, _ = self._make_two_users(client, auth_headers)
        resp = client.get(f"/api/chat/session/{alice_sid}",
                          headers=auth_headers)
        assert resp.status_code == 403

    def test_admin_cannot_patch_alice_session(self, client, auth_headers):
        _, alice_sid, _ = self._make_two_users(client, auth_headers)
        resp = client.patch(f"/api/chat/session/{alice_sid}",
                            headers=auth_headers, json={"title": "hijack"})
        assert resp.status_code == 403

    def test_admin_cannot_delete_alice_session(self, client, auth_headers):
        _, alice_sid, _ = self._make_two_users(client, auth_headers)
        resp = client.delete(f"/api/chat/session/{alice_sid}",
                             headers=auth_headers)
        assert resp.status_code == 403

    def test_admin_cannot_list_alice_messages(self, client, auth_headers):
        _, alice_sid, _ = self._make_two_users(client, auth_headers)
        resp = client.get(f"/api/chat/session/{alice_sid}/messages",
                          headers=auth_headers)
        assert resp.status_code == 403

    def test_owner_can_access_own_session(self, client, auth_headers):
        admin_sid, _, _ = self._make_two_users(client, auth_headers)
        resp = client.get(f"/api/chat/session/{admin_sid}",
                          headers=auth_headers)
        assert resp.status_code == 200

    def test_anonymous_cannot_read_admin_session(self, client, auth_headers):
        admin_sid, _, _ = self._make_two_users(client, auth_headers)
        resp = client.get(f"/api/chat/session/{admin_sid}")
        assert resp.status_code in (401, 403)

    def test_sse_events_ownership(self, client, auth_headers):
        _, alice_sid, _ = self._make_two_users(client, auth_headers)
        with client.stream(
            "GET",
            f"/api/chat/events?session_id={alice_sid}",
            headers=auth_headers,
        ) as resp:
            assert resp.status_code == 403

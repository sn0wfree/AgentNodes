"""M2-D token epoch 吊销/刷新回归（2026-12-01，G8）。

方案：docs/design/m2d-token-plan-20261201.md。
锁定契约：
- create_token 带 ver 进 payload；verify_token expected_ver 不匹配 → None；
  旧格式 token（无 ver）= ver 0 兼容；
- user_db 补列幂等；bump_token_epoch 递增；不存在用户返回 -1；
- middleware 三态：ok / disabled / revoked（ver 不匹配）/ unknown 放行；
- auth 端点：login/register 带 ver；refresh 滑动续期；logout-all 全踢；
  change-password 后旧 token 401（revoked）。
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from agentnodes.interfaces.api.auth_tokens import (
    create_token,
    token_version,
    verify_token,
)
from agentnodes.interfaces.api.user_db import UserDB


class TestTokenVer:
    def test_ver_in_payload(self):
        tok = create_token("u1", ttl=60, ver=3)
        assert token_version(tok) == 3
        assert verify_token(tok) == "u1"
        assert verify_token(tok, expected_ver=3) == "u1"
        assert verify_token(tok, expected_ver=2) is None  # 已吊销

    def test_legacy_token_without_ver_is_zero(self):
        """旧格式 token（无 ver 字段）——手工构造（M2-D 前的形状）。"""
        from agentnodes.interfaces.api import auth_tokens as at

        payload = json.dumps({"sub": "u1", "exp": time.time() + 60}).encode()
        encoded = base64.urlsafe_b64encode(payload).decode().rstrip("=")
        sig = hmac.new(at._load_secret(), encoded.encode(), hashlib.sha256).digest()
        tok = f"{encoded}.{base64.urlsafe_b64encode(sig).decode().rstrip('=')}"
        assert token_version(tok) == 0
        assert verify_token(tok, expected_ver=0) == "u1"
        assert verify_token(tok, expected_ver=1) is None

    def test_expired_still_rejected(self):
        tok = create_token("u1", ttl=-1, ver=0)
        assert verify_token(tok) is None


class TestUserDbEpoch:
    def test_column_added_and_default_zero(self, tmp_path):
        db = UserDB(tmp_path / "u.db")
        db.create_user("alice", "Alice", "h")
        u = db.get_user_by_username("alice")
        assert int(u.get("token_epoch", 0)) == 0

    def test_bump_increments(self, tmp_path):
        db = UserDB(tmp_path / "u.db")
        db.create_user("alice", "Alice", "h")
        uid = db.get_user_by_username("alice")["id"]
        assert db.bump_token_epoch(uid) == 1
        assert db.bump_token_epoch(uid) == 2
        assert db.get_token_epoch(uid) == 2

    def test_bump_unknown_user_returns_negative(self, tmp_path):
        db = UserDB(tmp_path / "u.db")
        assert db.bump_token_epoch("nope") == -1
        assert db.get_token_epoch("nope") == -1

    def test_ensure_table_idempotent(self, tmp_path):
        p = tmp_path / "u.db"
        UserDB(p)
        db2 = UserDB(p)  # 二次打开不重复加列
        assert db2.get_user_by_id("__none__") is None


class TestMiddlewareCheckUser:
    def test_check_user_states(self, tmp_path, monkeypatch):
        from agentnodes.interfaces.api.middleware import AuthMiddleware

        db = UserDB(tmp_path / "u.db")
        db.create_user("bob", "Bob", "h")
        uid = db.get_user_by_username("bob")["id"]

        mw = AuthMiddleware.__new__(AuthMiddleware)  # 不走 app 初始化
        monkeypatch.setattr(
            "agentnodes.interfaces.api.user_db.get_user_db", lambda: db
        )

        good = create_token(uid, ttl=60, ver=0)
        assert mw._check_user(uid, good) == "ok"

        stale = create_token(uid, ttl=60, ver=0)
        db.bump_token_epoch(uid)
        assert mw._check_user(uid, stale) == "revoked"

        fresh = create_token(uid, ttl=60, ver=1)
        assert mw._check_user(uid, fresh) == "ok"

        db.update_user(uid, is_active=0)
        assert mw._check_user(uid, fresh) == "disabled"

        assert mw._check_user("ghost", create_token("ghost", ver=0)) == "unknown"


class TestAuthEndpoints:
    def _client(self, tmp_path, monkeypatch):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        from agentnodes.interfaces.api.middleware import AuthMiddleware
        from agentnodes.interfaces.api.routers import auth as auth_router

        db = UserDB(tmp_path / "u.db")
        monkeypatch.setattr(
            "agentnodes.interfaces.api.user_db.get_user_db", lambda: db
        )
        monkeypatch.setattr(auth_router, "_get_user_db", lambda: db)

        app = FastAPI()
        app.add_middleware(AuthMiddleware)
        app.include_router(auth_router.router, prefix="/api/auth")
        tc = TestClient(app)
        db.create_user("carol", "Carol", "")
        return tc, db

    def test_login_embeds_epoch_and_logout_all_revokes(
        self, tmp_path, monkeypatch
    ):
        from agentnodes.interfaces.api.user_db import hash_password

        tc, db = self._client(tmp_path, monkeypatch)
        uid = db.get_user_by_username("carol")["id"]
        db.update_password(uid, hash_password("pw1"))

        r = tc.post("/api/auth/login", json={"username": "carol", "password": "pw1"})
        assert r.status_code == 200
        tok_a = r.json()["access_token"]
        assert token_version(tok_a) == 0

        # logout-all → 旧 token 吊销
        tc.headers.update({"Authorization": f"Bearer {tok_a}"})
        r2 = tc.post("/api/auth/logout-all")
        assert r2.status_code == 200
        assert r2.json()["token_epoch"] == 1

        r3 = tc.get("/api/auth/me")
        assert r3.status_code == 401  # revoked

        # 重新登录 → 新 ver 可用
        r4 = tc.post("/api/auth/login", json={"username": "carol", "password": "pw1"})
        tok_b = r4.json()["access_token"]
        assert token_version(tok_b) == 1
        tc.headers.update({"Authorization": f"Bearer {tok_b}"})
        assert tc.get("/api/auth/me").status_code == 200

    def test_revoked_token_via_query_string_cannot_refresh(self, tmp_path, monkeypatch):
        """P1-02：已吊销 token 经 ?token= 换新也必须 401（版本补检不能只看请求头）。"""
        from agentnodes.interfaces.api.user_db import hash_password

        tc, db = self._client(tmp_path, monkeypatch)
        uid = db.get_user_by_username("carol")["id"]
        db.update_password(uid, hash_password("pw1"))

        tok = tc.post(
            "/api/auth/login", json={"username": "carol", "password": "pw1"}
        ).json()["access_token"]
        db.bump_token_epoch(uid)  # 吊销旧 token

        res = tc.post("/api/auth/refresh", params={"token": tok})
        assert res.status_code == 401

    def test_refresh_sliding_renewal(self, tmp_path, monkeypatch):
        from agentnodes.interfaces.api.user_db import hash_password

        tc, db = self._client(tmp_path, monkeypatch)
        uid = db.get_user_by_username("carol")["id"]
        db.update_password(uid, hash_password("pw1"))

        tok = tc.post(
            "/api/auth/login", json={"username": "carol", "password": "pw1"}
        ).json()["access_token"]
        tc.headers.update({"Authorization": f"Bearer {tok}"})

        r = tc.post("/api/auth/refresh")
        assert r.status_code == 200
        new_tok = r.json()["access_token"]
        assert new_tok != tok
        assert verify_token(new_tok, expected_ver=0) == uid

    def test_change_password_revokes_old_token(self, tmp_path, monkeypatch):
        from agentnodes.interfaces.api.user_db import hash_password

        tc, db = self._client(tmp_path, monkeypatch)
        uid = db.get_user_by_username("carol")["id"]
        db.update_password(uid, hash_password("pw1"))

        tok = tc.post(
            "/api/auth/login", json={"username": "carol", "password": "pw1"}
        ).json()["access_token"]
        tc.headers.update({"Authorization": f"Bearer {tok}"})

        r = tc.post(
            "/api/auth/change-password",
            json={"old_password": "pw1", "new_password": "pw2"},
        )
        assert r.status_code == 200

        # 旧 token 已吊销（401 revoked）
        assert tc.get("/api/auth/me").status_code == 401

        # 新密码登录 → 新 ver
        r2 = tc.post("/api/auth/login", json={"username": "carol", "password": "pw2"})
        assert r2.status_code == 200
        tc.headers.update({"Authorization": f"Bearer {r2.json()['access_token']}"})
        assert tc.get("/api/auth/me").status_code == 200

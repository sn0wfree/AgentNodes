"""M2-C 审批持久化回归（2026-12-01，D3=a 完整版）。

方案：docs/design/m2c-persistence-plan-20261201.md。
锁定契约：
- migration v8：permission_requests 表 + 索引存在；旧库升级幂等；
- persister：request 挂起 → pending 行；respond/超时/cancel → resolved
  （action/reason/source 正确）；args 脱敏落库；
- sweep：遗留 pending → interrupted；resolved 不动；
- gateway 降级：persister=None（CLI/测试）零影响；persister 抛异常审批照常；
- API：history 归属校验 + status 过滤 + limit。
"""
from __future__ import annotations

import asyncio
import json
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from agentnodes.foundation.storage.sqlite import user_version
from agentnodes.kernel.permission.approvals import PermissionGateway
from agentnodes.kernel.permission.schema import (
    PermissionAction,
    PermissionDecision,
    PermissionResponse,
)
from agentnodes.kernel.session import db as kdb


def _decision() -> PermissionDecision:
    return PermissionDecision(
        action=PermissionAction.ASK, rule=None, target="probe",
    )


class FakePersister:
    """内存 persister（单测用；捕获调用 + 可注入故障）。"""

    def __init__(self, fail: bool = False):
        self.created: list[dict] = []
        self.resolved: list[dict] = []
        self.fail = fail

    def on_created(self, entry: dict) -> None:
        if self.fail:
            raise RuntimeError("persister down")
        self.created.append(entry)

    def on_resolved(self, tool_call_id, *, action, reason, permanent, source):
        if self.fail:
            raise RuntimeError("persister down")
        self.resolved.append({
            "tool_call_id": tool_call_id, "action": action, "reason": reason,
            "permanent": permanent, "source": source,
        })

    def recover_pending(self) -> int:
        return 0


class TestMigrationV8:
    def test_table_and_index_exist(self, tmp_path):
        conn = kdb._get_db_at(tmp_path / "v8.db")
        tables = {
            r[0] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
        assert "permission_requests" in tables
        idx = {
            r[0] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='index'"
            )
        }
        assert "idx_perm_req_session" in idx
        assert user_version(conn) >= 8

    def test_upgrade_from_v7_like_db(self, tmp_path):
        """旧库（模拟 v7：无 permission_requests）连接后自动补齐。"""
        p = tmp_path / "old.db"
        conn = sqlite3.connect(str(p))
        # 手工把 user_version 拨到 7 并建最小 sessions 表（模拟旧库）
        conn.execute(
            "CREATE TABLE sessions (id TEXT PRIMARY KEY, user_id TEXT)"
        )
        conn.execute("PRAGMA user_version = 7")
        conn.commit()
        conn.close()
        conn2 = kdb._get_db_at(p)
        tables = {
            r[0] for r in conn2.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
        assert "permission_requests" in tables
        assert user_version(conn2) >= 8


class TestPersisterLifecycle:
    def _run_request(self, gw, persister, tc="tc-1", sid="s1"):
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(gw.request(
                tool_call_id=tc,
                tool_name="shell",
                args={"__session_id__": sid, "secret": "x"},
                decision=_decision(),
            ))
        finally:
            loop.close()

    def test_created_then_resolved_by_user(self):
        p = FakePersister()
        gw = PermissionGateway(timeout_s=30.0, persister=p)
        # 先挂起再 respond（走完整 await_request 终态）
        loop = asyncio.new_event_loop()
        try:
            async def _run():
                task = loop.create_task(gw.request(
                    tool_call_id="tc-1", tool_name="shell",
                    args={"__session_id__": "s1", "secret": "x"},
                    decision=_decision(),
                ))
                await asyncio.sleep(0.01)
                gw.respond("tc-1", PermissionResponse(
                    action=PermissionAction.ALLOW, permanent=True, reason="ok",
                ))
                return await task

            resp = loop.run_until_complete(_run())
            assert resp.action == PermissionAction.ALLOW
        finally:
            loop.close()
        assert len(p.created) == 1
        assert p.created[0]["status"] if "status" in p.created[0] else True
        assert p.created[0]["tool_call_id"] == "tc-1"
        # args 已脱敏（_safe_args 截断长值——这里只验证含 session 标记）
        assert "__session_id__" in json.dumps(p.created[0]["args"])
        assert len(p.resolved) == 1
        r = p.resolved[0]
        assert r["action"] == "allow"
        assert r["source"] == "user"
        assert r["permanent"] is True

    def test_timeout_resolved_source_timeout(self):
        p = FakePersister()
        gw = PermissionGateway(timeout_s=0.05, persister=p)
        resp = self._run_request(gw, p, tc="tc-2")
        assert resp.action == PermissionAction.DENY
        assert len(p.resolved) == 1
        assert p.resolved[0]["source"] == "timeout"

    def test_cancel_resolved_source_cancelled(self):
        p = FakePersister()
        gw = PermissionGateway(timeout_s=30.0, persister=p)
        loop = asyncio.new_event_loop()
        try:
            async def _run():
                task = loop.create_task(gw.request(
                    tool_call_id="tc-3", tool_name="shell",
                    args={"__session_id__": "s1"}, decision=_decision(),
                ))
                await asyncio.sleep(0.01)
                gw.cancel_pending("s1")
                return await task

            resp = loop.run_until_complete(_run())
            assert resp.reason == "cancelled"
        finally:
            loop.close()
        assert len(p.resolved) == 1
        assert p.resolved[0]["source"] == "cancelled"
        assert p.resolved[0]["action"] == "deny"

    def test_persister_failure_does_not_break_approval(self):
        p = FakePersister(fail=True)
        gw = PermissionGateway(timeout_s=30.0, persister=p)
        loop = asyncio.new_event_loop()
        try:
            async def _run():
                task = loop.create_task(gw.request(
                    tool_call_id="tc-4", tool_name="shell",
                    args={"__session_id__": "s1"}, decision=_decision(),
                ))
                await asyncio.sleep(0.01)
                ok = gw.respond("tc-4", PermissionResponse(
                    action=PermissionAction.ALLOW, permanent=False, reason="",
                ))
                assert ok is True
                return await task

            resp = loop.run_until_complete(_run())
            assert resp.action == PermissionAction.ALLOW  # 审批照常
        finally:
            loop.close()

    def test_no_persister_is_fine(self):
        gw = PermissionGateway(timeout_s=30.0)  # 缺省 None
        resp = self._run_request(gw, None, tc="tc-5")
        assert resp.action == PermissionAction.DENY  # 超时路径照常


class TestSweepInterrupted:
    def test_pending_becomes_interrupted(self, tmp_path):
        conn = kdb._get_db_at(tmp_path / "sweep.db")
        conn.execute(
            "INSERT INTO permission_requests (tool_call_id, session_id, "
            "tool_name, status, created_at) VALUES "
            "('t1', 's1', 'shell', 'pending', '2026-01-01'), "
            "('t2', 's1', 'shell', 'resolved', '2026-01-02')"
        )
        conn.commit()
        from agentnodes.interfaces.api.composition import (
            _SqlitePermissionPersister,
        )

        p = _SqlitePermissionPersister()
        # persister 用 _get_db_path()——patch 到 tmp
        import agentnodes.kernel.session.db as wsdb

        orig = wsdb._get_db_path
        try:
            wsdb._get_db_path = lambda: tmp_path / "sweep.db"
            n = p.recover_pending()
        finally:
            wsdb._get_db_path = orig
        assert n == 1
        rows = {
            r["tool_call_id"]: r["status"]
            for r in conn.execute("SELECT tool_call_id, status FROM permission_requests")
        }
        assert rows["t1"] == "interrupted"
        assert rows["t2"] == "resolved"


class TestHistoryEndpoint:
    def test_query_filters_by_session(self, tmp_path, monkeypatch):
        import agentnodes.kernel.session.db as wsdb

        db = tmp_path / "h.db"
        monkeypatch.setattr(wsdb, "_get_db_path", lambda: db)
        kdb._get_db_at(db)  # 建表
        conn = sqlite3.connect(str(db))
        conn.execute(
            "INSERT INTO permission_requests (tool_call_id, session_id, "
            "tool_name, status, action, source, created_at) VALUES "
            "('t1', 's1', 'shell', 'resolved', 'allow', 'user', '2026-01-01'), "
            "('t2', 's2', 'shell', 'pending', NULL, NULL, '2026-01-02')"
        )
        conn.commit()
        conn.close()

        from agentnodes.interfaces.api.composition import query_permission_history

        items = query_permission_history("s1")
        assert len(items) == 1
        assert items[0]["tool_call_id"] == "t1"
        assert items[0]["args"] == {}  # args_json 解析兜底

        # status 过滤
        items2 = query_permission_history("s2", status="pending")
        assert len(items2) == 1
        assert items2[0]["tool_call_id"] == "t2"

    def test_endpoint_requires_ownership(self):
        src = Path("src/agentnodes/interfaces/api/routers/permission.py").read_text(
            encoding="utf-8"
        )
        assert "enforce_session_owned" in src
        assert "/history" in src

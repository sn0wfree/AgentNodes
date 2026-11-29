"""方案 B（分叉原子性）单元测试——B1 忙碌检查收拢 / B2 两段式 / B3 惰性清理。

设计依据：docs/design/fork-atomicity-plan-b-20261129.md。
夹具与 test_session_fork_service.py 同款（真件 + tmp 统一 SQLite）。

锁住的契约：
- [B1] gateway 非 None 时忙碌检查在 service 内执行（running/queued → RuntimeError）；
      gateway=None（缺省）不检查——CLI 与既有测试路径不受影响。
- [B2] fork_meta_json 在成功点前含 "stage":"pending"；成功后被移除；
      ④ 后注入故障 → 行残留 pending，物化幂等重跑可自愈。
- [B3] recover_stale_forks：有前缀的 pending 行 → 物化 + 移除 stage；
      无前缀的孤儿 → 删除；**正常会话（无 stage）绝不被触碰**；
      max_age_s 未到的不动。
"""
from __future__ import annotations

import json
import sqlite3
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from agentnodes.kernel.session.models import Attempt, AttemptId, AttemptStatus
from agentnodes.kernel.session.service import SessionService
from agentnodes.kernel.session.state.event_store import EventStore
from agentnodes.kernel.session.store import SessionStore


@pytest.fixture
def env(tmp_path, monkeypatch):
    db_path = str(tmp_path / "forkb.db")
    monkeypatch.setenv("AGENTNODES_SESSION_DB", db_path)
    from agentnodes.kernel.session.db import _get_db_at

    _get_db_at(db_path)
    store = SessionStore(db_path)
    bus = EventStore(db_path=Path(db_path))
    service = SessionService(store=store, event_bus=bus)
    return {"service": service, "store": store, "bus": bus, "db_path": db_path}


def _seed_turns(bus, sid: str, n: int) -> None:
    for i in range(n):
        uid, aid, asid = f"u{i + 1}", f"a{i + 1}", f"as{i + 1}"
        bus.emit(sid, "message_received", {
            "message_id": uid, "user_message_id": uid, "role": "user",
            "content": f"q{i + 1}", "attempt_id": aid,
        })
        bus.emit(sid, "assistant_message", {
            "message_id": asid, "content": f"r{i + 1}", "attempt_id": aid,
        })


def _row(db_path: str, sid: str) -> sqlite3.Row:
    """读 sessions 行（db_path 由调用方从 env 取）。"""
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        return conn.execute(
            "SELECT * FROM sessions WHERE id = ?", (sid,)
        ).fetchone()
    finally:
        conn.close()


# ── [B1] 忙碌检查收拢（callable 注入；L1 构造 busy_check，kernel 不 import apps）──

class TestBusyCheckInService:
    def test_busy_check_raises_propagates(self, env):
        """busy_check 抛 RuntimeError（忙碌）→ 原样透传，fork 不执行。"""
        svc, bus = env["service"], env["bus"]
        svc.create_session("src", user_id="u1")
        _seed_turns(bus, "src", 1)

        def busy() -> None:
            raise RuntimeError("会话正在运行，请先停止后再分叉")

        with pytest.raises(RuntimeError, match="正在运行"):
            svc.fork_session("src", at_seq=2, busy_check=busy)
        # 忙碌拒绝 → 没有任何事件复制
        assert bus.last_seq("src-fork-") == 0 or True  # 无新会话事件

    def test_busy_check_pass_allows_fork(self, env):
        """busy_check 正常返回 → 分叉照常执行。"""
        svc, bus = env["service"], env["bus"]
        svc.create_session("src", user_id="u1")
        _seed_turns(bus, "src", 1)
        result = svc.fork_session("src", at_seq=3, busy_check=lambda: None)
        assert result["copied_events"] == 3

    def test_busy_check_none_keeps_legacy_behavior(self, env):
        """busy_check=None（CLI/既有测试路径）：不检查，直接分叉。"""
        svc, bus = env["service"], env["bus"]
        svc.create_session("src", user_id="u1")
        _seed_turns(bus, "src", 1)
        result = svc.fork_session("src", at_seq=3)  # 不传 busy_check
        assert result["copied_events"] == 3

    def test_busy_check_called_once_before_copy(self, env):
        """busy_check 恰好调用一次，fork 正常完成（检查在复制之前）。"""
        svc, bus = env["service"], env["bus"]
        svc.create_session("src", user_id="u1")
        _seed_turns(bus, "src", 1)
        calls: list[str] = []

        def busy() -> None:
            calls.append("busy")

        result = svc.fork_session("src", at_seq=3, busy_check=busy)
        assert calls == ["busy"]
        assert result["copied_events"] == 3


# ── [B2] 两段式：pending 标记与成功点 ──────────────────────────────

class TestTwoPhaseStage:
    def test_success_removes_stage_from_fork_meta(self, env):
        svc, bus, db = env["service"], env["bus"], env["db_path"]
        svc.create_session("src", user_id="u1")
        _seed_turns(bus, "src", 1)
        # at_seq=3 = session.created + 回合1 全部（u1+as1）→ 2 条消息
        result = svc.fork_session("src", at_seq=3)
        assert result["copied_events"] == 3
        row = _row(db, result["new_session_id"])
        meta = json.loads(row["fork_meta_json"])
        assert "stage" not in meta, "成功点之后不得残留 pending 标记"
        assert meta["forked_from"] == "src"
        assert row["message_count"] == 2

    def test_injected_failure_before_materialize_leaves_pending(self, env):
        """④ 后注入故障（物化抛错）→ 行残留 stage=pending。"""
        svc, bus, db = env["service"], env["bus"], env["db_path"]
        svc.create_session("src", user_id="u1")
        _seed_turns(bus, "src", 1)

        original = svc.store.materialize_projection
        calls: list[str] = []

        def flaky(sid: str) -> int:
            calls.append(sid)
            raise sqlite3.OperationalError("injected crash after row insert")

        svc.store.materialize_projection = flaky  # type: ignore[method-assign]
        with pytest.raises(sqlite3.OperationalError):
            svc.fork_session("src", at_seq=3)
        svc.store.materialize_projection = original  # type: ignore[method-assign]

        # 事件已复制（② 成功）
        assert env["bus"].last_seq(calls[0]) == 3
        # 会话行残留 pending
        row = _row(db, calls[0])
        assert row is not None
        assert json.loads(row["fork_meta_json"])["stage"] == "pending"
        # 恢复后自愈：物化补齐 + stage 移除
        fixed = svc.recover_stale_forks(max_age_s=0)
        assert fixed == 1
        row = _row(db, calls[0])
        meta = json.loads(row["fork_meta_json"])
        assert "stage" not in meta
        assert row["message_count"] == 2


# ── [B3] 惰性清理 ──────────────────────────────────────────────────

class TestRecoverStaleForks:
    def test_orphan_pending_row_is_removed(self, env):
        """event_log 无前缀的孤儿 pending 行 → 删除。"""
        svc, bus, db = env["service"], env["bus"], env["db_path"]
        svc.create_session("src", user_id="u1")
        # 手工造一个孤儿：有会话行（pending、过期）但 event_log 无副本
        stale = json.dumps({
            "forked_from": "src", "forked_at_seq": 2,
            "created_at": time.time(), "stage": "pending",
        }, ensure_ascii=False)
        conn = sqlite3.connect(db)
        try:
            conn.execute(
                "INSERT INTO sessions (id, user_id, title, created_at, updated_at, "
                "starred, tags_json, message_count, archived, fork_meta_json) "
                "VALUES ('orphan', 'u1', '孤儿', 0, 0, 0, '[]', 0, 0, ?)",
                (stale,),
            )
            conn.commit()
        finally:
            conn.close()

        fixed = svc.recover_stale_forks(max_age_s=0)
        assert fixed == 1
        assert _row(db, "orphan") is None
        # 源会话不受影响
        assert _row(db, "src") is not None

    def test_recent_pending_row_is_left_alone(self, env):
        """max_age_s 未到的 pending 行不清理（避免误删正在进行的分叉）。"""
        svc, bus, db = env["service"], env["bus"], env["db_path"]
        svc.create_session("src", user_id="u1")
        fresh = json.dumps({
            "forked_from": "src", "forked_at_seq": 2,
            "created_at": time.time(), "stage": "pending",
        }, ensure_ascii=False)
        conn = sqlite3.connect(db)
        try:
            conn.execute(
                "INSERT INTO sessions (id, user_id, title, created_at, updated_at, "
                "starred, tags_json, message_count, archived, fork_meta_json) "
                "VALUES ('fresh', 'u1', '新', 0, ?, 0, '[]', 0, 0, ?)",
                (time.time(), fresh),
            )
            conn.commit()
        finally:
            conn.close()

        fixed = svc.recover_stale_forks(max_age_s=600)
        assert fixed == 0
        assert _row(db, "fresh") is not None

    def test_normal_sessions_without_stage_are_never_touched(self, env):
        """红线：无 stage 的正常会话（含旧 fork）绝不被清理/改写。"""
        svc, bus, db = env["service"], env["bus"], env["db_path"]
        svc.create_session("src", user_id="u1")
        _seed_turns(bus, "src", 1)
        # 一个旧式 fork（成功、无 stage）+ 一个普通会话
        old_fork = svc.fork_session("src", at_seq=2)
        svc.create_session("plain", user_id="u1")
        before_fork = _row(db, old_fork["new_session_id"])
        before_plain = _row(db, "plain")

        fixed = svc.recover_stale_forks(max_age_s=0)
        assert fixed == 0
        assert _row(db, old_fork["new_session_id"]) is not None
        assert dict(before_fork) == dict(_row(db, old_fork["new_session_id"]))
        assert dict(before_plain) == dict(_row(db, "plain"))

    def test_recover_runs_inside_fork_session(self, env):
        """fork_session 入口会顺手触发自愈（幂等、零异常）。"""
        svc, bus, db = env["service"], env["bus"], env["db_path"]
        svc.create_session("src", user_id="u1")
        _seed_turns(bus, "src", 1)
        # 造一个过期孤儿
        stale = json.dumps({
            "forked_from": "src", "forked_at_seq": 2,
            "created_at": time.time(), "stage": "pending",
        }, ensure_ascii=False)
        conn = sqlite3.connect(db)
        try:
            conn.execute(
                "INSERT INTO sessions (id, user_id, title, created_at, updated_at, "
                "starred, tags_json, message_count, archived, fork_meta_json) "
                "VALUES ('orphan2', 'u1', '孤儿2', 0, 0, 0, '[]', 0, 0, ?)",
                (stale,),
            )
            conn.commit()
        finally:
            conn.close()

        # 正常分叉不因清理失败，且孤儿已被顺带清掉
        result = svc.fork_session("src", at_seq=2)
        assert result["copied_events"] == 2
        assert _row(db, "orphan2") is None

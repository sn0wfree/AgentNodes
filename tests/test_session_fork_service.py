"""SessionService.fork_session / resolve_fork_boundary 单元测试（2026-11-28 分叉 B1）。

**夹具原则**（对齐 test_session_service_units.py 的 L0 真件组合）：
- 真 EventStore + 真 SessionStore + tmp 统一 SQLite（不 mock 存储）；
- 事件形状与生产 send_async 一致（message_received 带
  message_id/user_message_id/attempt_id；assistant_message 带
  message_id/attempt_id）；
- compact 重映射用「真缺口」（DELETE event_log 行）驱动 offset≠0 分支。

语义基准：GLOSSARY「分叉 / 回合导航」。
"""
from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from agentnodes.kernel.session.service import SessionService
from agentnodes.kernel.session.state.event_store import EventStore
from agentnodes.kernel.session.store import SessionStore


@pytest.fixture
def env(tmp_path, monkeypatch):
    """真件组合：同一 tmp SQLite 承载 event_log + sessions + messages。"""
    db_path = str(tmp_path / "fork.db")
    monkeypatch.setenv("AGENTNODES_SESSION_DB", db_path)
    from agentnodes.kernel.session.db import _get_db_at

    _get_db_at(db_path)  # db 层建全量 schema（含 migration v7）
    store = SessionStore(db_path)
    bus = EventStore(db_path=Path(db_path))
    service = SessionService(store=store, event_bus=bus)
    return {"service": service, "store": store, "bus": bus, "db_path": db_path}


def _seed_turns(bus, sid: str, n: int) -> None:
    """按生产事件形状种 n 个完整回合（用户消息 + 助手消息）。"""
    for i in range(n):
        uid, aid, asid = f"u{i + 1}", f"a{i + 1}", f"as{i + 1}"
        bus.emit(sid, "message_received", {
            "message_id": uid, "user_message_id": uid, "role": "user",
            "content": f"q{i + 1}", "attempt_id": aid,
        })
        bus.emit(sid, "assistant_message", {
            "message_id": asid, "content": f"r{i + 1}", "attempt_id": aid,
        })
    # 批量异步持久化（2026-12-24）：种完即落库——测试随后直查 messages /
    # 用独立 Projector 物化，不经过 EventStore 的读屏障。
    bus.flush()


def _session_row(db_path: str, sid: str) -> sqlite3.Row:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        return conn.execute(
            "SELECT * FROM sessions WHERE id = ?", (sid,)
        ).fetchone()
    finally:
        conn.close()


def _message_rows(db_path: str, sid: str) -> list[sqlite3.Row]:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        return conn.execute(
            "SELECT * FROM messages WHERE session_id = ? ORDER BY seq ASC",
            (sid,),
        ).fetchall()
    finally:
        conn.close()


class TestResolveForkBoundary:
    def test_before_user_message(self, env):
        bus = env["bus"]
        _seed_turns(bus, "s1", 2)
        # u2 的 message_received 在 seq3 → before = 2
        assert env["service"].resolve_fork_boundary("s1", "u2", "before") == 2

    def test_before_assistant_message_anchors_turn_start(self, env):
        _seed_turns(env["bus"], "s1", 2)
        # as2 所在回合的用户消息 u2 在 seq3 → before = 2（attempt_id 回溯）
        assert env["service"].resolve_fork_boundary("s1", "as2", "before") == 2

    def test_before_first_user_message_raises(self, env):
        _seed_turns(env["bus"], "s1", 1)
        with pytest.raises(ValueError, match="nothing to fork"):
            env["service"].resolve_fork_boundary("s1", "u1", "before")

    def test_after_mid_message_includes_whole_turn(self, env):
        _seed_turns(env["bus"], "s1", 2)
        # after u1（seq1）：下一回合起点 u2 在 seq3 → at_seq = 2（含 as1）
        assert env["service"].resolve_fork_boundary("s1", "u1", "after") == 2

    def test_after_last_message_returns_last_seq(self, env):
        bus = env["bus"]
        _seed_turns(bus, "s1", 2)
        assert env["service"].resolve_fork_boundary("s1", "as2", "after") == bus.last_seq("s1")

    def test_unknown_message_raises_lookup(self, env):
        _seed_turns(env["bus"], "s1", 1)
        with pytest.raises(LookupError, match="not found"):
            env["service"].resolve_fork_boundary("s1", "ghost", "before")

    def test_bad_boundary_raises_value(self, env):
        _seed_turns(env["bus"], "s1", 1)
        with pytest.raises(ValueError, match="boundary"):
            env["service"].resolve_fork_boundary("s1", "u1", "middle")


class TestForkSession:
    def test_fork_creates_row_lineage_and_materializes(self, env):
        svc, bus, db_path = env["service"], env["bus"], env["db_path"]
        svc.create_session("src", title="动量研究", user_id="tester")
        _seed_turns(bus, "src", 2)

        result = svc.fork_session("src", at_message_id="u2", boundary="before")

        # create_session 先 emit session.created（seq1）→ u2 的边界在
        # seq4 → before = 3（前缀 = session.created + 回合1）
        assert result["copied_events"] == 3
        assert result["at_seq"] == 3
        assert result["forked_from"] == "src"
        new_sid = result["new_session_id"]
        row = _session_row(db_path, new_sid)
        assert row is not None
        assert row["user_id"] == "tester"  # owner 继承
        assert row["title"] == "动量研究 · 分叉1"
        fork_meta = __import__("json").loads(row["fork_meta_json"])
        assert fork_meta["forked_from"] == "src"
        assert fork_meta["forked_at_seq"] == 3
        assert fork_meta["boundary_message_id"] == "u2"
        # 投影物化：新会话 messages = 前缀（u1+as1），源会话不变
        msgs = _message_rows(db_path, new_sid)
        assert [m["role"] for m in msgs] == ["user", "assistant"]
        assert msgs[0]["content"] == "q1"
        assert row["message_count"] == 2
        # fork.created 发在源会话
        kinds = [e.type for e in bus.replay("src")]
        assert "fork.created" in kinds
        # 源会话回合事件不受影响
        turn_events = [e for e in bus.replay("src") if e.type in ("message_received", "assistant_message")]
        assert len(turn_events) == 4

    def test_fork_title_numbering_increments(self, env):
        svc, bus = env["service"], env["bus"]
        svc.create_session("src", title="研报")
        _seed_turns(bus, "src", 1)
        r1 = svc.fork_session("src", at_seq=2)
        r2 = svc.fork_session("src", at_seq=2)
        assert r1["title"] == "研报 · 分叉1"
        assert r2["title"] == "研报 · 分叉2"

    def test_at_seq_xor_validation(self, env):
        svc, bus = env["service"], env["bus"]
        svc.create_session("src")
        _seed_turns(bus, "src", 1)
        with pytest.raises(ValueError, match="exactly one"):
            svc.fork_session("src", at_message_id="u1", at_seq=2)
        with pytest.raises(ValueError, match="exactly one"):
            svc.fork_session("src")

    def test_unknown_source_session_raises_lookup(self, env):
        with pytest.raises(LookupError, match="not found"):
            env["service"].fork_session("ghost", at_seq=1)

    def test_source_untouched_by_fork(self, env):
        svc, bus, db_path = env["service"], env["bus"], env["db_path"]
        svc.create_session("src", title="t")
        _seed_turns(bus, "src", 2)
        before_msgs = _message_rows(db_path, "src")
        svc.fork_session("src", at_message_id="u2", boundary="before")
        after_msgs = _message_rows(db_path, "src")
        assert [(m["id"], m["seq"]) for m in before_msgs] == [
            (m["id"], m["seq"]) for m in after_msgs
        ]


class TestCompactRemap:
    @staticmethod
    def _seed_with_compact(bus, sid: str) -> None:
        for i in range(4):
            bus.emit(sid, "iter_start", {"i": i})
        bus.emit(sid, "compact.ended", {
            "summary": "压缩", "before_tokens": 100, "after_tokens": 10,
            "layers": ["l4"], "messages": [],
            "compacted_until_seq": 3,
        })
        bus.emit(sid, "iter_start", {"i": 99})
        # 批量异步持久化（2026-12-24）：种子落库后测试才直连 SQLite 造缺口。
        bus.flush()

    def test_remap_when_source_has_seq_gap(self, env):
        svc, bus, db_path = env["service"], env["bus"], env["db_path"]
        svc.create_session("src")
        self._seed_with_compact(bus, "src")  # seq 1..6
        # 制造真实缺口：删掉 seq=2 → 前缀 [1,3,4,5,6] 重排 1..5
        conn = sqlite3.connect(db_path)
        conn.execute("DELETE FROM event_log WHERE aggregate_id='src' AND seq=2")
        conn.commit()
        conn.close()

        result = svc.fork_session("src", at_seq=6)
        assert result["copied_events"] == 5  # offset = 6 - 5 = 1
        new_sid = result["new_session_id"]
        compact_events = [
            e for e in bus.replay(new_sid) if e.type == "compact.ended"
        ]
        assert len(compact_events) == 1
        # until_seq 3 在新空间是 2（3 的 rank = 2）
        assert compact_events[0].data["compacted_until_seq"] == 2

    def test_no_remap_when_contiguous(self, env):
        svc, bus = env["service"], env["bus"]
        svc.create_session("src")
        self._seed_with_compact(bus, "src")  # seq 1..6 无缺口
        result = svc.fork_session("src", at_seq=6)
        assert result["copied_events"] == 6  # offset = 0，跳过重映射
        new_sid = result["new_session_id"]
        compact_events = [
            e for e in bus.replay(new_sid) if e.type == "compact.ended"
        ]
        assert compact_events[0].data["compacted_until_seq"] == 3  # 原值不变


class TestMaterializeProjection:
    def test_messages_empty_before_materialize(self, env):
        svc, bus, store, db_path = (
            env["service"], env["bus"], env["store"], env["db_path"],
        )
        # messages FK → sessions：先建会话行（fork 流程中的顺序前提）
        svc.create_session("s1")
        _seed_turns(bus, "s1", 2)
        # 直读路径在物化前为空（fork 缺口的动机）
        assert _message_rows(db_path, "s1") == []
        count = store.materialize_projection("s1")
        assert count == 4
        assert len(_message_rows(db_path, "s1")) == 4

    def test_materialize_idempotent(self, env):
        svc, bus, store = env["service"], env["bus"], env["store"]
        svc.create_session("s1")
        _seed_turns(bus, "s1", 2)
        store.materialize_projection("s1")
        assert store.materialize_projection("s1") == 4

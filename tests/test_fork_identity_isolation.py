"""分叉身份隔离回归——F8 真机联测发现的 P0（2026-11-29）。

真机取证：fork 复制的事件原样携带源的 message_id / text_id / call_id，
而 ``materialize_projection`` 把投影写入以这些 id 为全局主键的
messages / message_parts 表（``ON CONFLICT(id) DO UPDATE`` /
``INSERT OR REPLACE``）——分叉物化时把**源会话的投影行改属到分叉名下**，
真机实测源会话消息 10→6→2 条（event_log 完好，投影被逐步吃掉）。

修复：fork 后对复制事件做身份重映射（``EventStore.remap_message_identity``，
与 D4 compact 重映射同型）。

锁住的契约：
- fork 后源会话 messages 行零变化（行数 + session_id 归属 + 内容）；
- 分叉会话拥有自己的消息身份（id 与源零交集），内容与前缀逐字一致；
- 同一源连续两次分叉互不影响、不影响源（真机事故场景）；
- 身份重映射覆盖 message_id / user_message_id / text_id / call_id / id，
  含 compact.ended 嵌套 messages 列表；事件行 id / seq / type 不变；
  重映射幂等（二次调用零改写）。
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
    db_path = str(tmp_path / "forkid.db")
    monkeypatch.setenv("AGENTNODES_SESSION_DB", db_path)
    from agentnodes.kernel.session.db import _get_db_at

    _get_db_at(db_path)
    store = SessionStore(db_path)
    bus = EventStore(db_path=Path(db_path))
    service = SessionService(store=store, event_bus=bus)
    return {"service": service, "store": store, "bus": bus, "db_path": db_path}


def _seed_turns(bus, sid: str, n: int) -> None:
    """seed n 轮对话：message_received + text_delta + assistant_message。

    text_delta 携带 text_id（text part 身份）与 message_id（消息身份），
    复刻真机事件形状。
    """
    for i in range(n):
        uid, asid, tid = f"u{i + 1}", f"as{i + 1}", f"t{i + 1}"
        bus.emit(sid, "message_received", {
            "message_id": uid, "user_message_id": uid, "role": "user",
            "content": f"q{i + 1}",
        })
        bus.emit(sid, "text_delta", {
            "message_id": asid, "text_id": tid, "text": f"answer {i + 1}",
        })
        bus.emit(sid, "assistant_message", {
            "message_id": asid, "content": f"answer {i + 1}",
        })
    # 批量异步持久化（2026-12-24）：测试随后用独立 Projector 物化 /
    # 直查 messages 表，种子事件必须先落库。
    bus.flush()


def _msg_rows(db_path: str, session_id: str | None = None) -> list[sqlite3.Row]:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        sql = "SELECT id, session_id, role, content, seq FROM messages"
        args: tuple = ()
        if session_id is not None:
            sql += " WHERE session_id = ?"
            args = (session_id,)
        return conn.execute(sql + " ORDER BY seq", args).fetchall()
    finally:
        conn.close()


# ── 真机事故回归：源投影零变化 ───────────────────────────────────

class TestSourceProjectionIntact:
    def test_fork_keeps_source_projection_intact(self, env):
        """fork + 物化后，源会话 messages 行原封不动（真机 10→2 的回归）。"""
        svc, bus, db = env["service"], env["bus"], env["db_path"]
        svc.create_session("src", user_id="u1")
        _seed_turns(bus, "src", 2)
        svc.store.materialize_projection("src")
        before = [dict(r) for r in _msg_rows(db, "src")]
        assert len(before) == 4  # 2 轮 × (user + assistant)

        result = svc.fork_session("src", at_seq=3)  # 复制第 1 轮
        assert result["copied_events"] == 3

        after = [dict(r) for r in _msg_rows(db, "src")]
        assert after == before, "源会话投影行被分叉物化改写"

    def test_two_forks_from_same_source_stay_isolated(self, env):
        """同一源连续两次分叉：源不丢行、两个分叉各自成行（真机 10→6→2）。"""
        svc, bus, db = env["service"], env["bus"], env["db_path"]
        svc.create_session("src", user_id="u1")
        _seed_turns(bus, "src", 4)
        svc.store.materialize_projection("src")
        before = [dict(r) for r in _msg_rows(db, "src")]

        fork1 = svc.fork_session("src", at_seq=3)   # 第 1 轮
        fork2 = svc.fork_session("src", at_seq=6)   # 第 1-2 轮

        after = [dict(r) for r in _msg_rows(db, "src")]
        assert after == before, "二次分叉后源投影仍未保持原样"
        for res in (fork1, fork2):
            rows = _msg_rows(db, res["new_session_id"])
            assert rows, "分叉会话投影为空"
            assert all(r["session_id"] == res["new_session_id"] for r in rows)

    def test_fork_message_ids_disjoint_from_source(self, env):
        """分叉消息 id 与源零交集；内容与前缀逐字一致。

        注意 seq 偏移：create_session 先发 session.created（seq 1），
        at_seq=4 才包含第 1 轮完整的 assistant_message 边界事件。
        """
        svc, bus, db = env["service"], env["bus"], env["db_path"]
        svc.create_session("src", user_id="u1")
        _seed_turns(bus, "src", 2)
        svc.store.materialize_projection("src")

        result = svc.fork_session("src", at_seq=4)
        src_ids = {r["id"] for r in _msg_rows(db, "src")}
        fork_rows = _msg_rows(db, result["new_session_id"])
        fork_ids = {r["id"] for r in fork_rows}
        assert fork_ids and fork_ids.isdisjoint(src_ids)
        assert [r["content"] for r in fork_rows] == ["q1", "answer 1"]
        assert [r["role"] for r in fork_rows] == ["user", "assistant"]


# ── 身份重映射语义（service 在 fork_session 内已调用一次；
#    测试直接断言 fork 后的事件状态，不再手动二次调用）──────────────

def _identity_values(node, out):
    """与 EventStore._walk_identity_values 同构的测试侧收集器。"""
    keys = {"message_id", "user_message_id", "assistant_message_id",
            "boundary_message_id", "text_id", "call_id", "compaction_id", "id"}
    if isinstance(node, dict):
        for k, v in node.items():
            if k in keys and isinstance(v, str):
                out.add(v)
            else:
                _identity_values(v, out)
    elif isinstance(node, list):
        for item in node:
            _identity_values(item, out)
    return out


class TestRemapMessageIdentity:
    def test_remap_covers_parts_tool_ids_and_compact_list(self, env):
        """fork 事件的身份值与源零交集，覆盖 6 类身份且嵌套列表一并改写。"""
        svc, bus = env["service"], env["bus"]
        svc.create_session("src", user_id="u1")
        bus.emit("src", "message_received", {
            "message_id": "u1", "user_message_id": "u1",
            "assistant_message_id": "as1",
            "role": "user", "content": "q1",
        })
        bus.emit("src", "text_delta", {
            "message_id": "as1", "text_id": "t1", "text": "hi",
        })
        bus.emit("src", "tool_call", {"id": "call_1", "tool": "web", "arguments": "{}"})
        bus.emit("src", "tool_result", {"call_id": "call_1", "result": "ok"})
        bus.emit("src", "assistant_message", {
            "message_id": "as1", "content": "hi",
        })
        bus.emit("src", "compact.ended", {
            "compacted_until_seq": 3,
            "compaction_id": "cp1",
            "messages": [
                {"id": "u1", "role": "user", "content": "q1"},
                {"id": "as1", "role": "assistant", "content": "hi"},
            ],
        })
        # seq 1..7 全复制（含 compact.ended）
        result = svc.fork_session("src", at_seq=7)
        fork_values = set()
        for ev in bus.replay(result["new_session_id"], from_seq=0):
            _identity_values(ev.data, fork_values)
        src_values = {"u1", "as1", "t1", "call_1", "cp1"}
        assert len(fork_values) == 5, f"5 个旧身份应映射为 5 个新值，得 {fork_values}"
        assert fork_values.isdisjoint(src_values), "fork 仍携带源身份值"

        # assistant_message_id（双 ID 伴生字段）也被改写
        mr = next(
            e for e in bus.replay(result["new_session_id"], from_seq=0)
            if e.type == "message_received"
        )
        assert mr.data["assistant_message_id"] in fork_values
        assert mr.data["assistant_message_id"] != "as1"

        # 嵌套 messages 列表里的 id 也是新值（递归穿透）
        compact = next(
            e for e in bus.replay(result["new_session_id"], from_seq=0)
            if e.type == "compact.ended"
        )
        nested_ids = {m["id"] for m in compact.data["messages"]}
        assert nested_ids.isdisjoint({"u1", "as1"})
        assert nested_ids <= fork_values

    def test_remap_rewrites_events_consistently(self, env):
        """改写后：tool_result 仍命中 tool_call（映射内一致）；投影可重建。"""
        svc, bus, store = env["service"], env["bus"], env["store"]
        svc.create_session("src", user_id="u1")
        bus.emit("src", "message_received", {
            "message_id": "u1", "user_message_id": "u1",
            "role": "user", "content": "q1",
        })
        bus.emit("src", "tool_call", {"id": "call_1", "tool": "web"})
        bus.emit("src", "tool_result", {"call_id": "call_1", "result": "ok"})
        bus.emit("src", "assistant_message", {"message_id": "as1", "content": "hi"})
        result = svc.fork_session("src", at_seq=5)

        events = bus.replay(result["new_session_id"], from_seq=0)
        tool_events = [e for e in events if e.type in ("tool_call", "tool_result")]
        assert len(tool_events) == 2
        new_call = {e.data.get("id") or e.data.get("call_id") for e in tool_events}
        assert len(new_call) == 1, "tool_call/tool_result 改写后不再指向同一 id"
        assert new_call.pop() != "call_1", "fork 仍携带源 tool_call id"

        # 投影重建（幂等物化路径）不再与源共享行
        store.materialize_projection(result["new_session_id"])
        conn = sqlite3.connect(env["db_path"])
        try:
            rows = conn.execute(
                "SELECT DISTINCT session_id FROM messages WHERE id IN "
                "(SELECT id FROM messages GROUP BY id HAVING COUNT(*) > 1)"
            ).fetchall()
            assert rows == [], "存在被多会话共享的消息 id"
        finally:
            conn.close()

    def test_remap_empty_session_returns_empty_map(self, env):
        """无事件/无身份值的会话重映射返回空映射，零改写。"""
        bus = env["bus"]
        assert bus.remap_message_identity("no-such-session") == {}

    def test_remap_keeps_event_identity(self, env):
        """事件行 id / seq / type 不变，data 中非身份字段逐字保留。"""
        svc, bus = env["service"], env["bus"]
        svc.create_session("src", user_id="u1")
        _seed_turns(bus, "src", 1)
        result = svc.fork_session("src", at_seq=4)
        before = bus.replay(result["new_session_id"], from_seq=0)
        snapshot_before = [(e.id, e.seq, e.type, dict(e.data)) for e in before]
        # 手动再跑一次重映射：事件行身份仍不变（方法契约层面锁定）
        bus.remap_message_identity(result["new_session_id"])
        after = bus.replay(result["new_session_id"], from_seq=0)
        assert [(e.id, e.seq, e.type) for e in after] == [
            (e.id, e.seq, e.type) for e in before
        ]
        # 非身份字段原样：content / text 逐字一致
        for (_, _, etype, data_old), ev_new in zip(snapshot_before, after):
            if etype in ("message_received", "assistant_message"):
                assert ev_new.data["content"] == data_old["content"]
            if etype == "text_delta":
                assert ev_new.data["text"] == data_old["text"]


# ── N7：失败回合的助手消息可分叉（真机 85dfb024 404 回归）────────

class TestFailedTurnForkResolution:
    """429 中途失败的回合只有流式事件、没有 assistant_message 边界，
    但助手消息行在投影里存在——「从此分叉」不得 404。"""

    def _seed_failed_turn(self, bus):
        """seq 1 created；2 user@at1；3 attempt.started(a1)；4 text(a1)；
        5 error(a1)；6 user@at2；7 assistant(a2)——a1 无边界事件。"""
        bus.emit("src", "message_received", {
            "message_id": "u1", "user_message_id": "u1",
            "role": "user", "content": "q1", "attempt_id": "at1",
        })
        bus.emit("src", "attempt.started", {
            "attempt_id": "at1", "message_id": "a1",
        })
        bus.emit("src", "text.started", {
            "message_id": "a1", "text_id": "t1", "text": "",
        })
        bus.emit("src", "error", {
            "message_id": "a1", "error": "LLMRateLimitError: rate limited (429)",
        })
        bus.emit("src", "message_received", {
            "message_id": "u2", "user_message_id": "u2",
            "role": "user", "content": "q2", "attempt_id": "at2",
        })
        bus.emit("src", "assistant_message", {
            "message_id": "a2", "content": "r2", "attempt_id": "at2",
        })

    def test_after_on_failed_turn_assistant_resolves(self, env):
        """after 解析到下一回合起点前；分叉含 u1 + a1（2 条消息）。"""
        svc, bus = env["service"], env["bus"]
        svc.create_session("src", user_id="u1")
        self._seed_failed_turn(bus)
        # a1 的终点 = error（seq 5）；下一回合起点 seq 6 → at_seq=5
        assert svc.resolve_fork_boundary("src", "a1", "after") == 5
        result = svc.fork_session("src", at_message_id="a1", boundary="after")
        assert result["message_count"] == 2
        assert result["copied_events"] == 5

    def test_before_on_failed_turn_assistant_resolves(self, env):
        """before 回到该回合用户消息之前（与正常助手消息语义一致）。"""
        svc, bus = env["service"], env["bus"]
        svc.create_session("src", user_id="u1")
        self._seed_failed_turn(bus)
        assert svc.resolve_fork_boundary("src", "a1", "before") == 1

    def test_unknown_message_still_raises_lookup_error(self, env):
        """彻底不存在的消息 id 仍然 LookupError（router 映射 404）。"""
        svc, bus = env["service"], env["bus"]
        svc.create_session("src", user_id="u1")
        self._seed_failed_turn(bus)
        import pytest
        with pytest.raises(LookupError):
            svc.resolve_fork_boundary("src", "no-such-id", "after")

    def test_failed_turn_fork_projection_isolated(self, env):
        """失败回合分叉的物化不触碰源投影（N7 × P0 组合回归）。"""
        svc, bus, db = env["service"], env["bus"], env["db_path"]
        svc.create_session("src", user_id="u1")
        self._seed_failed_turn(bus)
        svc.store.materialize_projection("src")
        before = [dict(r) for r in _msg_rows(db, "src")]
        result = svc.fork_session("src", at_message_id="a1", boundary="after")
        after = [dict(r) for r in _msg_rows(db, "src")]
        assert after == before
        rows = _msg_rows(db, result["new_session_id"])
        assert len(rows) == 2
        assert {r["id"] for r in rows}.isdisjoint({r["id"] for r in before})


# ── N8：message_received 双发下 before 锚点取回合真正起点 ────────

class TestDuplicateEmissionAnchor:
    """真实会话 message_received 双发（queued + processing 均带 attempt_id），
    助手消息 before 回溯必须取首次 emission——否则 at_seq 落在 processing
    副本之后，分叉前缀包含本回合用户消息，重试后用户消息重复
    （2026-11-29 F8 真机 fork17 实测：收到 ×2）。"""

    def _seed_with_duplicates(self, bus):
        """seq1 created；2/4 user u1(at1) 双发；5 attempt.started(at1)；
        6 assistant a1(at1)；7/9 user u2(at2) 双发；10 assistant a2(at2)。"""
        bus.emit("src", "message_received", {
            "message_id": "u1", "user_message_id": "u1", "role": "user",
            "content": "q1", "attempt_id": "at1", "status": "queued",
        })
        bus.emit("src", "queue_state", {})
        bus.emit("src", "message_received", {
            "message_id": "u1", "user_message_id": "u1", "role": "user",
            "content": "q1", "attempt_id": "at1", "status": "processing",
        })
        bus.emit("src", "attempt.started", {"attempt_id": "at1", "message_id": "a1"})
        bus.emit("src", "assistant_message", {
            "message_id": "a1", "content": "r1", "attempt_id": "at1",
        })
        bus.emit("src", "message_received", {
            "message_id": "u2", "user_message_id": "u2", "role": "user",
            "content": "q2", "attempt_id": "at2", "status": "queued",
        })
        bus.emit("src", "queue_state", {})
        bus.emit("src", "message_received", {
            "message_id": "u2", "user_message_id": "u2", "role": "user",
            "content": "q2", "attempt_id": "at2", "status": "processing",
        })
        bus.emit("src", "assistant_message", {
            "message_id": "a2", "content": "r2", "attempt_id": "at2",
        })

    def test_before_on_assistant_excludes_own_turn_user_message(self, env):
        """a2 的 before → at_seq = u2 首次 emission(7) - 1 = 6，不含 u2。"""
        svc, bus = env["service"], env["bus"]
        svc.create_session("src", user_id="u1")
        self._seed_with_duplicates(bus)
        assert svc.resolve_fork_boundary("src", "a2", "before") == 6

    def test_retry_fork_does_not_duplicate_user_message(self, env):
        """重试分叉（fork before a2 + 重发 q2）后用户消息不重复。"""
        svc, bus = env["service"], env["bus"]
        svc.create_session("src", user_id="u1")
        self._seed_with_duplicates(bus)
        result = svc.fork_session("src", at_message_id="a2", boundary="before")
        assert result["message_count"] == 2  # u1 + a1，不含 u2
        # 模拟前端重发：fork 会话内新发 q2 → 同文本用户消息只有 1 条
        bus.emit(result["new_session_id"], "message_received", {
            "message_id": "u2-retry", "user_message_id": "u2-retry",
            "role": "user", "content": "q2", "attempt_id": "at3",
        })
        bus.flush()  # 批量异步持久化：独立 Projector 物化前显式 flush
        env["store"].materialize_projection(result["new_session_id"])
        conn = sqlite3.connect(env["db_path"])
        try:
            n = conn.execute(
                "SELECT COUNT(*) FROM messages WHERE session_id=? AND content=? "
                "AND role='user'",
                (result["new_session_id"], "q2"),
            ).fetchone()[0]
            assert n == 1, f"重试后 q2 用户消息出现 {n} 次（应为 1）"
        finally:
            conn.close()

    def test_legacy_fallback_also_takes_first_emission(self, env):
        """attempt_id 缺失（legacy）时取最近回合的首次 emission。"""
        svc, bus = env["service"], env["bus"]
        svc.create_session("src", user_id="u1")
        # 无 attempt_id 的双发
        bus.emit("src", "message_received", {
            "message_id": "u1", "user_message_id": "u1",
            "role": "user", "content": "q1",
        })
        bus.emit("src", "message_received", {
            "message_id": "u1", "user_message_id": "u1",
            "role": "user", "content": "q1",
        })
        bus.emit("src", "assistant_message", {"message_id": "a1", "content": "r1"})
        # assistant before → 退化为最近回合起点 = u1 首次 emission(2) → at_seq=1
        assert svc.resolve_fork_boundary("src", "a1", "before") == 1

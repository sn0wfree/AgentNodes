"""批量异步事件持久化（2026-12-24，docs/design/event-log-batch-async-persist-20261224.md）。

契约：
1. emit 入队后立即 dispatch；持久化由后台线程按 persist_batch_size /
   persist_flush_interval_s 合批提交（每批每 aggregate 一次 write_transaction）。
2. 写屏障：replay / last_seq / count / fork / emit_limited / 投影边界（FLUSH_ON）
   / close() 前同步 flush，读写一致性与投影语义不变。
3. 降级 InMemoryStore 路径保持同步 _persist。
4. 失败可见：后台写失败计数到 health_report（persist_failures /
   last_persist_error）且写线程继续；flush() 在调用方线程写失败时向上抛。
"""
from __future__ import annotations

import sqlite3
import time
from pathlib import Path

from agentnodes.kernel.session.state.cache import CacheConfig
from agentnodes.kernel.session.state.event_store import EventStore
from agentnodes.kernel.session.state.memory_manager import InMemoryStore


def _raw_rows(db_path: Path, session_id: str | None = None) -> list[tuple[int, str, str]]:
    """直接读 SQLite（绕过 EventStore 读屏障）：返回 (seq, type, branch_id)。"""
    con = sqlite3.connect(str(db_path))
    try:
        if session_id is None:
            rows = con.execute(
                "SELECT seq, type, branch_id FROM event_log ORDER BY aggregate_id, seq"
            ).fetchall()
        else:
            rows = con.execute(
                "SELECT seq, type, branch_id FROM event_log WHERE aggregate_id = ? ORDER BY seq",
                (session_id,),
            ).fetchall()
    finally:
        con.close()
    return [(int(r[0]), str(r[1]), str(r[2])) for r in rows]


def _wait_until(predicate, timeout: float = 3.0, interval: float = 0.01) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return bool(predicate())


def test_emit_batches_many_events_into_single_transaction(tmp_path):
    """40 条 emit 在 interval 内只攒队列；一次 flush 合并为一个批次/一次事务。"""
    db = tmp_path / "batch.db"
    store = EventStore(
        db_path=db,
        cache_config=CacheConfig(min_entries=10),
        persist_batch_size=1000,
        persist_flush_interval_s=5.0,
    )
    try:
        for i in range(40):
            ev = store.emit("s1", "text_delta", {"text": "x", "text_id": "t", "i": i})
            assert ev.seq == i + 1
        report = store.health_report()["event_store"]
        assert report["persist_pending"] == 40
        assert report["persist_batches"] == 0
        assert _raw_rows(db, "s1") == [], "未到 interval / 未满批：后台不应已提交"

        written = store.flush()
        assert written == 40
        report = store.health_report()["event_store"]
        assert report["persist_pending"] == 0
        assert report["persist_batches"] == 1, "40 条应合为 1 个批次"
        assert report["persist_events"] == 40
        assert report["persist_failures"] == 0
        rows = _raw_rows(db, "s1")
        assert [r[0] for r in rows] == list(range(1, 41))
        replayed = store.replay("s1")
        assert [e.seq for e in replayed] == list(range(1, 41))
    finally:
        store.close()


def test_read_barriers_flush_pending(tmp_path):
    """replay / last_seq / count 均先 flush 再读（读你的写）。"""
    db = tmp_path / "reads.db"
    store = EventStore(
        db_path=db,
        persist_batch_size=1000,
        persist_flush_interval_s=5.0,
    )
    try:
        for i in range(3):
            store.emit("s1", "text_delta", {"i": i})
        assert store.health_report()["event_store"]["persist_pending"] == 3
        assert [e.seq for e in store.replay("s1")] == [1, 2, 3]
        assert store.health_report()["event_store"]["persist_pending"] == 0

        for i in range(2):
            store.emit("s1", "text_delta", {"i": 10 + i})
        assert store.last_seq("s1") == 5

        store.emit("s1", "text_delta", {"i": 99})
        assert store.count("s1") == 6
        assert len(_raw_rows(db, "s1")) == 6
    finally:
        store.close()


def test_projector_boundary_flushes_pending_deltas(tmp_path):
    """FLUSH_ON 边界事件（assistant_message）前先 flush 待写 deltas，投影读到完整序列。"""
    db = tmp_path / "projector.db"

    class CountingSink:
        def __init__(self) -> None:
            self.seen: list[int] = []

        def interested_in(self, event_type: str) -> bool:
            return event_type in ("assistant_message",)

        def apply_projection(self, session_id: str) -> None:
            con = sqlite3.connect(str(db))
            try:
                row = con.execute(
                    "SELECT COUNT(*) FROM event_log WHERE aggregate_id = ?",
                    (session_id,),
                ).fetchone()
                self.seen.append(int(row[0]))
            finally:
                con.close()

    sink = CountingSink()
    store = EventStore(
        db_path=db,
        flush_to_messages=True,
        projection_sink=sink,
        persist_batch_size=1000,
        persist_flush_interval_s=5.0,
    )
    try:
        for i in range(4):
            store.emit("s1", "text_delta", {"text": "x", "text_id": "t", "i": i})
        assert sink.seen == [], "delta 不在 FLUSH_ON：不触发投影 flush"
        store.emit("s1", "assistant_message", {"message_id": "m1", "content": "done"})
        assert sink.seen == [5], "边界事件侧屏障：4 delta + 1 边界事件全部先落库"
    finally:
        store.close()


def test_close_flushes_pending_events(tmp_path):
    """close() 是屏障：未到 interval 也要先落库再释放连接。"""
    db = tmp_path / "close.db"
    store = EventStore(
        db_path=db,
        persist_batch_size=1000,
        persist_flush_interval_s=5.0,
    )
    for i in range(3):
        store.emit("s1", "text_delta", {"i": i})
    assert _raw_rows(db, "s1") == []
    store.close()
    assert [r[0] for r in _raw_rows(db, "s1")] == [1, 2, 3]

    reopened = EventStore(db_path=db)
    try:
        assert [e.seq for e in reopened.replay("s1")] == [1, 2, 3]
    finally:
        reopened.close()


def test_writer_flushes_by_interval_without_explicit_flush(tmp_path):
    """无读无 flush 时后台按 persist_flush_interval_s 自行提交。"""
    db = tmp_path / "interval.db"
    store = EventStore(
        db_path=db,
        persist_batch_size=1000,
        persist_flush_interval_s=0.02,
    )
    try:
        for i in range(3):
            store.emit("s1", "text_delta", {"i": i})
        assert _wait_until(lambda: len(_raw_rows(db, "s1")) == 3), "后台写线程未按时冲刷"
        assert store.health_report()["event_store"]["persist_batches"] >= 1
    finally:
        store.close()


def test_background_failure_is_recorded_and_writer_recovers(tmp_path, monkeypatch):
    """后台批量写失败：不抛给 emit，但计数/记错，写线程继续服务下一批。"""
    db = tmp_path / "flaky.db"
    store = EventStore(
        db_path=db,
        persist_batch_size=1000,
        persist_flush_interval_s=0.02,
    )
    original = store._ps.append_event_rows
    calls = {"n": 0}

    def flaky(rows):
        calls["n"] += 1
        if calls["n"] == 1:
            raise OSError("disk unavailable")
        return original(rows)

    monkeypatch.setattr(store._ps, "append_event_rows", flaky)
    try:
        store.emit("s1", "text_delta", {"i": 0})
        assert _wait_until(
            lambda: store.health_report()["event_store"]["persist_failures"] >= 1
        ), "后台写失败必须计入 health_report"
        report = store.health_report()["event_store"]
        assert "disk unavailable" in report["last_persist_error"]
        assert store._writer_thread is not None and store._writer_thread.is_alive()

        store.emit("s2", "text_delta", {"i": 1})
        store.flush()
        report = store.health_report()["event_store"]
        assert report["persist_failures"] == 1
        assert report["persist_events"] >= 1
        assert [e.seq for e in store.replay("s2")] == [1]
    finally:
        store.close()


def test_seq_preview_per_branch_matches_db_after_flush(tmp_path):
    """seq 预览按 (aggregate, branch) 分配且队列顺序 == seq 顺序；flush 后库值一致。"""
    db = tmp_path / "branches.db"
    store = EventStore(
        db_path=db,
        persist_batch_size=1000,
        persist_flush_interval_s=5.0,
    )
    try:
        a1 = store.emit("s1", "loop_start", branch_id="main")
        b1 = store.emit("s1", "loop_start", branch_id="exp1")
        b2 = store.emit("s1", "text_delta", branch_id="exp1")
        a2 = store.emit("s1", "text_delta", branch_id="main")
        assert (a1.seq, a2.seq) == (1, 2)
        assert (b1.seq, b2.seq) == (1, 2)
        store.flush()
        assert [r[0] for r in _raw_rows(db, "s1") if r[2] == "main"] == [1, 2]
        assert [r[0] for r in _raw_rows(db, "s1") if r[2] == "exp1"] == [1, 2]
        assert store.health_report()["event_store"]["persist_batches"] == 1
    finally:
        store.close()


def test_emit_limited_waits_for_pending_queue_and_bumps_preview(tmp_path):
    """同步限额路径先 flush 待写队列（顺序/限额含 pending），之后预览不回退。"""
    db = tmp_path / "limited.db"
    store = EventStore(
        db_path=db,
        persist_batch_size=1000,
        persist_flush_interval_s=5.0,
    )
    try:
        for i in range(3):
            store.emit("s1", "normal", {"i": i})
        limited = store.emit_limited(
            "s1", "rule_check", {"anchor_id": "a"},
            group_field="anchor_id", limit=1,
            preceding_event=("rule_behavior", {"call_id": "c1"}),
        )
        assert limited is not None
        assert limited.seq == 5, "3 pending + preceding(4) + rule_check(5)"
        assert store.emit_limited(
            "s1", "rule_check", {"anchor_id": "a"},
            group_field="anchor_id", limit=1,
        ) is None
        events = store.replay("s1")
        assert [e.type for e in events] == [
            "normal", "normal", "normal", "rule_behavior", "rule_check",
        ]
        assert [e.seq for e in events] == [1, 2, 3, 4, 5]
        # 限额同步写后，下一次普通 emit 的预览必须接在 5 之后（不能回退/冲突）
        nxt = store.emit("s1", "after", {})
        assert nxt.seq == 6
        store.flush()
        assert [r[0] for r in _raw_rows(db, "s1")] == [1, 2, 3, 4, 5, 6]
    finally:
        store.close()


def test_in_memory_path_stays_synchronous(tmp_path):
    """降级 InMemoryStore：不经队列，同步写内存镜像。"""
    store = EventStore(db_path=tmp_path / "mem.db")
    store._backend = InMemoryStore()
    try:
        ev = store.emit("s1", "text_delta", {"i": 1})
        assert ev.seq == 1
        assert store._pending == []
        assert len(store._in_memory_events["s1"]) == 1
        assert store.flush() == 0
        assert [e.seq for e in store.replay("s1")] == [1]
    finally:
        store.close()


def test_batched_emit_is_faster_than_per_event_flush(tmp_path):
    """相对基准：批量异步 emit 明显快于逐事件 commit（宽松 3x 阈值，避免 CI 抖动）。"""
    n = 120
    sync_store = EventStore(
        db_path=tmp_path / "sync.db",
        persist_batch_size=1,
        persist_flush_interval_s=0.0,
    )
    try:
        t0 = time.perf_counter()
        for i in range(n):
            sync_store.emit("s1", "text_delta", {"text": "hello", "text_id": "t", "i": i})
            sync_store.flush()
        sync_time = time.perf_counter() - t0
    finally:
        sync_store.close()

    batch_store = EventStore(
        db_path=tmp_path / "batch2.db",
        persist_batch_size=n,
        persist_flush_interval_s=5.0,
    )
    try:
        t0 = time.perf_counter()
        for i in range(n):
            batch_store.emit("s1", "text_delta", {"text": "hello", "text_id": "t", "i": i})
        batch_store.flush()
        batch_time = time.perf_counter() - t0
    finally:
        batch_store.close()

    assert batch_time * 3 < sync_time, (
        f"批量异步应显著更快：batch={batch_time * 1000:.1f}ms "
        f"vs per-event flush={sync_time * 1000:.1f}ms"
    )

"""EventStore comprehensive tests — concurrent writes, fork, subscribe, replay, publish."""

from __future__ import annotations

import asyncio
import sqlite3
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from agentnodes.kernel.events.event_v2 import EventV2
from agentnodes.kernel.session.state.cache import CacheConfig
from agentnodes.kernel.session.state.event_store import EventStore


@pytest.fixture
def store(tmp_path):
    """Create a fresh EventStore for each test."""
    # EventStoreFactory removed — direct construction used instead
    s = EventStore(
        db_path=tmp_path / "test_events.db",
        cache_config=CacheConfig(min_entries=10, max_entries=100),
    )
    yield s
    try:
        s._backend._conn = None
    except Exception:
        pass


def _emit(s, sid, etype="test.event", data=None):
    """Helper to emit an event and return it."""
    return s.emit(sid, etype, data or {"msg": "hello"})


# ── emit() ────────────────────────────────────────────────────────


class TestEventStoreEmit:
    def test_limited_emit_is_session_scoped_and_only_publishes_persisted_events(self, store):
        pushed = []
        store._sse_pusher = lambda sid, event: pushed.append((sid, event))
        payload = {"anchor_id": "commit"}
        first = store.emit_limited("s1", "rule_check", payload, group_field="anchor_id", limit=1)
        assert first is not None
        assert store.emit_limited(
            "s1", "rule_check", payload, group_field="anchor_id", limit=1,
        ) is None
        assert store.emit_limited(
            "s2", "rule_check", payload, group_field="anchor_id", limit=1,
        ) is not None
        assert len(store.replay("s1", types=["rule_check"])) == 1
        assert len(pushed) == 2
        assert store.emit("s1", "other", {}).seq == first.seq + 1

    def test_limited_emit_is_atomic_between_processes(self, tmp_path):
        db_path = tmp_path / "concurrent.db"
        initial = EventStore(db_path=db_path)
        initial.replay("s1")
        initial.close()
        script = """
import sys
from agentnodes.kernel.session.state.event_store import EventStore
store = EventStore(db_path=sys.argv[1])
store.replay("s1")
print("ready", flush=True)
sys.stdin.readline()
for _ in range(10):
    store.emit_limited("s1", "rule_check", {"anchor_id": "a"},
                       group_field="anchor_id", limit=7,
                       preceding_event=("rule_behavior", {"call_id": "c1"}))
    store.emit("s1", "normal", {})
store.close()
"""
        processes = [
            subprocess.Popen(
                [sys.executable, "-c", script, str(db_path)],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, text=True,
            )
            for _ in range(2)
        ]
        try:
            for process in processes:
                assert process.stdout.readline().strip() == "ready"
            for process in processes:
                process.stdin.write("\n")
                process.stdin.flush()
            for process in processes:
                _, stderr = process.communicate(timeout=30)
                assert process.returncode == 0, stderr
        finally:
            for process in processes:
                if process.poll() is None:
                    process.kill()
                    process.communicate()
        reopened = EventStore(db_path=db_path)
        try:
            events = reopened.replay("s1")
            assert len([event for event in events if event.type == "rule_check"]) == 7
            assert len([event for event in events if event.type == "rule_behavior"]) == 7
            assert len([event for event in events if event.type == "normal"]) == 20
            assert [event.seq for event in events] == list(range(1, 35))
            for index, event in enumerate(events):
                if event.type == "rule_check":
                    assert events[index - 1].type == "rule_behavior"
            assert reopened.emit_limited(
                "s1", "rule_check", {"anchor_id": "a"},
                group_field="anchor_id", limit=7,
            ) is None
        finally:
            reopened.close()

    def test_limited_emit_rolls_back_preceding_event_on_write_failure(self, tmp_path):
        db_path = tmp_path / "failure.db"
        store = EventStore(db_path=db_path)
        store.replay("s1")
        with sqlite3.connect(db_path) as conn:
            conn.execute(
                "CREATE TRIGGER reject_rule_check BEFORE INSERT ON event_log "
                "WHEN NEW.type = 'rule_check' BEGIN SELECT RAISE(ABORT, 'rejected'); END"
            )
        pushed = []
        store._sse_pusher = lambda sid, event: pushed.append((sid, event))
        try:
            with pytest.raises(sqlite3.IntegrityError, match="rejected"):
                store.emit_limited(
                    "s1", "rule_check", {"anchor_id": "a"},
                    group_field="anchor_id", limit=1,
                    preceding_event=("rule_behavior", {"call_id": "c1"}),
                )
            assert store.replay("s1") == []
            assert pushed == []
        finally:
            store.close()

    def test_limited_emit_rejects_both_events_at_cap(self, store):
        for _ in range(2):
            store.emit_limited(
                "s1", "rule_check", {"anchor_id": "a"},
                group_field="anchor_id", limit=1,
                preceding_event=("rule_behavior", {"call_id": "c1"}),
            )
        assert [event.type for event in store.replay("s1")] == [
            "rule_behavior", "rule_check",
        ]

    def test_limited_emit_rejects_incomplete_historical_event(self, store):
        store.emit("s1", "rule_check", {})
        with pytest.raises(ValueError, match="group"):
            store.emit_limited(
                "s1", "rule_check", {"anchor_id": "a"},
                group_field="anchor_id", limit=1,
                preceding_event=("rule_behavior", {"call_id": "c1"}),
            )
        assert [event.type for event in store.replay("s1")] == ["rule_check"]

    def test_limited_emit_rejects_incompatible_historical_event(self, tmp_path):
        from agentnodes.foundation.protocol import ProtocolVersionError

        db_path = tmp_path / "version.db"
        store = EventStore(db_path=db_path)
        store.emit("s1", "rule_check", {"anchor_id": "a"})
        store.flush()  # 批量异步持久化：直改库前显式 flush
        with sqlite3.connect(db_path) as conn:
            conn.execute("UPDATE event_log SET schema_v = '999'")
        try:
            with pytest.raises(ProtocolVersionError):
                store.emit_limited(
                    "s1", "rule_check", {"anchor_id": "a"},
                    group_field="anchor_id", limit=2,
                    preceding_event=("rule_behavior", {"call_id": "c1"}),
                )
        finally:
            store.close()

    def test_emit_returns_event_with_seq(self, store):
        ev = _emit(store, "s1")
        assert ev.seq == 1
        assert ev.type == "test.event"

    def test_emit_monotonic_seq(self, store):
        for i in range(5):
            ev = _emit(store, "s1", data={"i": i})
            assert ev.seq == i + 1

    def test_emit_per_session_seq(self, store):
        _emit(store, "s1")
        _emit(store, "s2")
        _emit(store, "s1")
        assert store.last_seq("s1") == 2
        assert store.last_seq("s2") == 1

    def test_emit_persists_to_sqlite(self, store):
        _emit(store, "s1", data={"key": "value"})
        events = store.replay("s1")
        assert len(events) == 1
        assert events[0].data["key"] == "value"

    def test_emit_updates_cache(self, store):
        _emit(store, "s1")
        cached = store._cache.get("s1")
        assert cached is not None
        assert len(cached) == 1

    def test_emit_calls_sse_pusher(self, store):
        received = []
        store._sse_pusher = lambda sid, ev: received.append((sid, ev))
        _emit(store, "s1")
        assert len(received) == 1
        assert received[0][0] == "s1"

    def test_emit_sse_pusher_failure_doesnt_break(self, store):
        def _bad_pusher(sid, ev):
            raise RuntimeError("push failed")

        store._sse_pusher = _bad_pusher
        ev = _emit(store, "s1")
        assert ev.seq == 1

    def test_emit_with_branch_id(self, store):
        ev = store.emit("s1", "test.event", {"x": 1}, branch_id="feature-branch")
        assert ev.branch_id == "feature-branch"

    def test_emit_generates_uuid(self, store):
        ev1 = _emit(store, "s1")
        ev2 = _emit(store, "s1")
        assert ev1.id != ev2.id

    def test_emit_sets_time_created(self, store):
        before = time.time()
        ev = _emit(store, "s1")
        after = time.time()
        assert before <= ev.time_created <= after + 1


# ── publish() ─────────────────────────────────────────────────────


class TestEventStorePublish:
    def test_publish_pre_built_event_to_cache(self, store):
        """publish() adds event to cache (not SQLite)."""
        ev = EventV2(
            id="custom-id",
            aggregate_id="s1",
            seq=0,
            type="custom.event",
            data={"custom": True},
            branch_id="main",
            time_created=0,
        )
        store.publish(ev)
        cached = store._cache.get("s1")
        assert cached is not None
        assert len(cached) == 1
        assert cached[0].type == "custom.event"

    def test_publish_sets_id_if_missing(self, store):
        ev = EventV2(
            id="",
            aggregate_id="s1",
            seq=0,
            type="test",
            data={},
            branch_id="main",
            time_created=0,
        )
        store.publish(ev)
        assert ev.id != ""

    def test_publish_sets_time_if_missing(self, store):
        ev = EventV2(
            id="test-id",
            aggregate_id="s1",
            seq=0,
            type="test",
            data={},
            branch_id="main",
            time_created=0,
        )
        store.publish(ev)
        assert ev.time_created > 0


# ── replay() ──────────────────────────────────────────────────────


class TestEventStoreReplay:
    def test_replay_filters_and_sequence_survive_reopen(self, tmp_path):
        db_path = tmp_path / "replay.db"
        store = EventStore(db_path=db_path)
        try:
            store.emit("s1", "text", {"value": "before"}, branch_id="experiment")
            store.emit("s1", "text", {"value": "main"}, branch_id="main")
            store.emit("s1", "other", {"value": "excluded"}, branch_id="experiment")
            selected = store.emit("s1", "text", {"value": "selected"}, branch_id="experiment")
            store.emit("s1", "text", {"value": "later"}, branch_id="experiment")
            store.emit("s2", "text", {"value": "other session"}, branch_id="experiment")
        finally:
            store.close()

        reopened = EventStore(db_path=db_path)
        try:
            events = reopened.replay(
                "s1", from_seq=1, types=["text"], branch_id="experiment", limit=1
            )
            assert [(event.id, event.data["value"]) for event in events] == [
                (selected.id, "selected")
            ]
            assert reopened.emit("s1", "text", {"value": "new-main"}).seq == 2
            assert reopened.emit("s1", "text", {"value": "new-experiment"}, branch_id="experiment").seq == 5
            assert [event.data["value"] for event in reopened.replay("s2")] == ["other session"]
        finally:
            reopened.close()

    def test_replay_empty_session(self, store):
        assert store.replay("nonexistent") == []

    def test_replay_returns_all(self, store):
        for i in range(5):
            _emit(store, "s1", data={"i": i})
        events = store.replay("s1")
        assert len(events) == 5

    def test_replay_from_seq(self, store):
        for i in range(5):
            _emit(store, "s1", data={"i": i})
        # from_seq=3 returns events with seq > 3
        events = store.replay("s1", from_seq=3)
        assert len(events) == 2
        assert events[0].seq == 4

    def test_replay_filter_by_type(self, store):
        _emit(store, "s1", etype="type.a")
        _emit(store, "s1", etype="type.b")
        _emit(store, "s1", etype="type.a")
        events = store.replay("s1", types=["type.a"])
        assert len(events) == 2

    def test_replay_filter_by_branch(self, store):
        store.emit("s1", "test", {"x": 1}, branch_id="main")
        store.emit("s1", "test", {"x": 2}, branch_id="feature")
        events = store.replay("s1", branch_id="feature")
        assert len(events) == 1

    def test_replay_limit(self, store):
        for i in range(10):
            _emit(store, "s1")
        events = store.replay("s1", limit=3)
        assert len(events) == 3


# ── fork() ────────────────────────────────────────────────────────


class TestEventStoreFork:
    def test_fork_copies_events(self, store):
        for i in range(5):
            _emit(store, "s1", data={"i": i})
        new_id, new_seq = store.fork("s1", at_seq=3)
        assert new_seq == 3
        events = store.replay(new_id)
        assert len(events) == 3

    def test_fork_preserves_type_and_data(self, store):
        _emit(store, "s1", etype="important.event", data={"key": "val"})
        new_id, _ = store.fork("s1", at_seq=1)
        events = store.replay(new_id)
        assert events[0].type == "important.event"
        assert events[0].data["key"] == "val"

    def test_fork_generates_new_ids(self, store):
        _emit(store, "s1")
        new_id, _ = store.fork("s1", at_seq=1)
        original = store.replay("s1")[0]
        forked = store.replay(new_id)[0]
        assert original.id != forked.id

    def test_fork_resets_seq(self, store):
        for i in range(5):
            _emit(store, "s1")
        new_id, new_seq = store.fork("s1", at_seq=3)
        assert new_seq == 3
        # Forked session has its own seq space
        _emit(store, new_id)
        assert store.last_seq(new_id) == 4

    def test_fork_explicit_new_session_id(self, store):
        _emit(store, "s1")
        new_id, _ = store.fork("s1", at_seq=1, new_session_id="my-fork")
        assert new_id == "my-fork"

    def test_fork_error_at_seq_zero(self, store):
        _emit(store, "s1")
        with pytest.raises(ValueError):
            store.fork("s1", at_seq=0)

    def test_fork_error_exceeds_last_seq(self, store):
        _emit(store, "s1")
        with pytest.raises(ValueError):
            store.fork("s1", at_seq=999)

    def test_fork_error_session_exists(self, store):
        _emit(store, "s1")
        _emit(store, "existing")
        with pytest.raises(ValueError):
            store.fork("s1", at_seq=1, new_session_id="existing")

    def test_fork_independence(self, store):
        for i in range(3):
            _emit(store, "s1")
        new_id, _ = store.fork("s1", at_seq=2)
        _emit(store, "s1", data={"after_fork": True})
        # Original has 4, forked has 2
        assert store.last_seq("s1") == 4
        assert store.last_seq(new_id) == 2


# ── subscribe() ───────────────────────────────────────────────────


class TestEventStoreSubscribe:
    @pytest.mark.asyncio
    async def test_subscribe_yields_existing_events(self, store):
        _emit(store, "s1", data={"a": 1})
        _emit(store, "s1", data={"a": 2})
        events = []
        async for ev in store.subscribe("s1"):
            events.append(ev)
            if len(events) >= 2:
                break
        assert len(events) >= 2

    @pytest.mark.asyncio
    async def test_subscribe_live_events(self, store):
        received = []

        async def _reader():
            async for ev in store.subscribe("s1"):
                received.append(ev)
                if len(received) >= 3:
                    break

        task = asyncio.create_task(_reader())
        await asyncio.sleep(0.05)
        for i in range(3):
            _emit(store, "s1", data={"live": i})
        await asyncio.wait_for(task, timeout=2.0)
        assert len(received) >= 3


# ── count() ───────────────────────────────────────────────────────


class TestEventStoreCount:
    def test_count_empty(self, store):
        assert store.count() == 0

    def test_count_after_emits(self, store):
        _emit(store, "s1")
        _emit(store, "s1")
        _emit(store, "s2")
        assert store.count() == 3

    def test_count_per_session(self, store):
        _emit(store, "s1")
        _emit(store, "s1")
        _emit(store, "s2")
        assert store.count("s1") == 2
        assert store.count("s2") == 1


# ── health_report() ──────────────────────────────────────────────


class TestEventStoreHealth:
    def test_health_report(self, store):
        report = store.health_report()
        assert "event_store" in report
        assert "degraded" in report["event_store"]

    def test_is_degraded_property(self, store):
        assert store.is_degraded is False


# ── concurrent writes ────────────────────────────────────────────


class TestEventStoreConcurrency:
    def test_concurrent_emits(self, store):
        """Multiple threads emitting to same session."""
        errors = []

        def _emit_many(start):
            try:
                for i in range(20):
                    store.emit("s1", "test.event", {"thread": start, "i": i})
            except Exception as e:
                errors.append(e)

        threads = [threading.Thread(target=_emit_many, args=(t,)) for t in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert len(errors) == 0
        assert store.last_seq("s1") == 80

    def test_concurrent_emits_different_sessions(self, store):
        """Multiple threads emitting to different sessions."""
        errors = []

        def _emit_many(session_id):
            try:
                for i in range(20):
                    store.emit(session_id, "test.event", {"i": i})
            except Exception as e:
                errors.append(e)

        threads = [threading.Thread(target=_emit_many, args=(f"s{t}",)) for t in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert len(errors) == 0
        for t in range(4):
            assert store.last_seq(f"s{t}") == 20


# ── boundary flush ────────────────────────────────────────────────
#
# 2026-11-05：白名单搬到读侧（Projector.FLUSH_ON）。写侧不再有
# _should_flush——它只问 sink「你关心这个事件吗」。


class TestProjectionBoundaryFlush:
    def test_should_flush_boundary_types(self, store):
        from agentnodes.interfaces.api.session.projector import Projector

        for ev in ("message_received", "assistant_message", "compact",
                   "compact.ended", "iter_start"):
            assert ev in Projector.FLUSH_ON, ev

    def test_should_not_flush_non_boundary(self, store):
        from agentnodes.interfaces.api.session.projector import Projector

        for ev in ("test.event", "tool_call"):
            assert ev not in Projector.FLUSH_ON, ev

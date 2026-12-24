"""Phase 7 — EventStore: SQLite event_log 单一事实源 + cache + SSE push.

Replaces:
- ``api/session/events.py:EventBus`` (legacy in-memory buffer)
- ``api/session/event_bus_v2.py:EventBusV2`` (dual-write event_log + legacy)

Architecture:
- SQLite event_log is the single source of truth (matches memory_manager.py)
- In-memory cache for hot sessions (LRU, same SessionCache as memory)
- Optional SSE push callback (replaces legacy asyncio.Queue subscribers)

Auto-repair: same SQLite health_check + auto_repair as MemoryManager.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Any, AsyncIterator, Callable

from agentnodes.foundation.protocol import ProtocolVersionError
from agentnodes.kernel.events.event_v2 import EventType, EventV2
from agentnodes.kernel.session.state.cache import CacheConfig, SessionCache, SessionLockMap
from agentnodes.kernel.session.state.memory_manager import InMemoryStore, SQLiteStore, resolve_db_path
from agentnodes.kernel.session.state.projection_port import ProjectionInterest, ProjectionSink

logger = logging.getLogger(__name__)

#: 批量异步持久化（2026-12-24，docs/design/event-log-batch-async-persist-20261224.md）：
#: 后台写线程每批最多合并的事件数；达到即提前提交（不必等 flush interval）。
_PERSIST_BATCH_SIZE = 256

#: 批量异步持久化的最长等待（秒）：首条待写事件入队超过它即提交当前批次。
#: 也是崩溃窗口上限；启用 projector 时边界事件另会经 _flush_projector 立即 flush。
_PERSIST_FLUSH_INTERVAL_S = 0.02

#: 回放边界哨兵事件类型（2026-11-29）：不进 EventType 注册表、不落库、
#: SSE 帧无 id 行（不推进游标）。前端监听它来区分「回放的历史事件」与
#: 「实时新事件」——error 回放不弹 toast，实时错误照常提示。
REPLAY_DONE_TYPE = "replay.done"

#: 事件数据里「消息身份」字段全集（fork 身份重映射用，2026-11-29 F8-P0）。
#: - message_id / user_message_id：消息行身份（messages 表全局主键）；
#: - assistant_message_id：message_received 携带的配对助手消息 id
#:   （双 ID 修正的伴生字段，2026-11-29 真机键审计发现）；
#: - boundary_message_id：fork.created / fork_meta 引用的边界消息 id；
#: - text_id：text part 身份（message_parts 全局主键）；
#: - call_id / id：tool_call/tool_result 及 html/chart 等 part 身份；
#: - compaction_id：compact 标记身份。
#: 改写仅在「值 ∈ 收集到的身份值映射」时发生，不会误伤同名键的其他语义。
_IDENTITY_KEYS = frozenset({
    "message_id", "user_message_id", "assistant_message_id",
    "boundary_message_id", "text_id", "call_id", "compaction_id", "id",
})


def _walk_identity_values(node: Any, out: set) -> None:
    """递归收集身份字段的字符串值（dict/list 容器穿透，含嵌套）。"""
    if isinstance(node, dict):
        for key, val in node.items():
            if key in _IDENTITY_KEYS and isinstance(val, str):
                out.add(val)
            else:
                _walk_identity_values(val, out)
    elif isinstance(node, list):
        for item in node:
            _walk_identity_values(item, out)


def _apply_identity_map(node: Any, mapping: dict) -> Any:
    """按映射递归改写身份值；未命中的键值原样保留（容器重建）。"""
    if isinstance(node, dict):
        return {
            key: (
                mapping[val]
                if key in _IDENTITY_KEYS and isinstance(val, str) and val in mapping
                else _apply_identity_map(val, mapping)
            )
            for key, val in node.items()
        }
    if isinstance(node, list):
        return [_apply_identity_map(item, mapping) for item in node]
    return node


# ── EventStore ──────────────────────────────────────────────────────


class EventStore:
    """SQLite event_log 单一事实源 + cache + SSE push.

    Drop-in replacement for ``EventBus`` + ``EventBusV2``. The same SQLite
    DB (``~/.quantnodes/sessions.db``) holds both ``messages`` and
    ``event_log`` tables — single physical file, two logical tables.

    When ``flush_to_messages=True``, every emit() also calls
    Projector.flush() to update the ``messages`` + ``message_parts``
    tables (materialized views). This is the safe default for the
    web/API path — the projector flush is best-effort: if it fails,
    the event_log still has all events (source of truth).
    """

    def __init__(
        self,
        db_path: Path | None = None,
        cache_config: CacheConfig | None = None,
        sse_pusher: Callable[[str, EventV2], None] | None = None,
        flush_to_messages: bool = False,
        projection_sink: "ProjectionSink | None" = None,
        *,
        persist_batch_size: int = _PERSIST_BATCH_SIZE,
        persist_flush_interval_s: float = _PERSIST_FLUSH_INTERVAL_S,
    ):
        if flush_to_messages and projection_sink is None:
            raise ValueError(
                "projection_sink is required when flush_to_messages=True"
            )
        self._db_path = resolve_db_path(db_path)
        self._flush_to_messages = flush_to_messages
        # 2026-11-05：投影器由**组合根注入**（依赖倒置），不再在这里
        # lazy import 接口层的 Projector —— 那是 L3→L1 上行违规，也是
        # composition root bypass（container.py 早已做过这个决策）。
        # 端口定义见 kernel/session/state/projection_port.py。
        self._projector: "ProjectionSink | None" = projection_sink
        # 2026-12-04：投影失败计数——此前只有一条 warning，失败多少次、
        # 是否持续失败都无法从进程内查询（R-009 的正向前提缺失）。
        self._projection_failures = 0
        # 批量异步持久化（2026-12-24）：待写队列 / 后台写线程 / seq 预览。
        # projector 的 apply_projection 用独立连接读 event_log，故
        # _flush_projector 在读前必须 self.flush(session_id)（写屏障）。
        self._persist_batch_size = max(1, int(persist_batch_size))
        self._persist_flush_interval_s = max(0.0, float(persist_flush_interval_s))
        self._pending: list[tuple[EventV2, dict[str, Any], float]] = []
        self._pending_cond = threading.Condition()
        self._persist_write_lock = threading.RLock()
        self._writer_thread: threading.Thread | None = None
        self._writer_stop = False
        self._persist_batches = 0
        self._persist_events = 0
        self._persist_failures = 0
        self._last_persist_error = ""
        self._seq_lock = threading.Lock()
        self._seq_preview: dict[tuple[str, str], int] = {}
        cache_config = cache_config or CacheConfig.from_env()

        # 1. SQLite backend with auto-repair fallback
        sqlite_store = SQLiteStore(self._db_path)
        if not sqlite_store.health_check():
            logger.warning(
                "SQLite health check failed at %s; attempting auto-repair",
                self._db_path,
            )
            if not sqlite_store.auto_repair():
                logger.error(
                    "SQLite auto-repair failed; falling back to in-memory mode"
                )
                self._backend: SQLiteStore | InMemoryStore = InMemoryStore()
                self._degraded = True
            else:
                self._backend = sqlite_store
                self._degraded = False
        else:
            self._backend = sqlite_store
            self._degraded = False
        self._sqlite_store = sqlite_store if not self._degraded else None

        # 2. Cache for hot sessions
        self._cache_config = cache_config
        self._cache = SessionCache(cache_config)
        self._locks = SessionLockMap()

        # 3. SSE push callback (replaces asyncio.Queue subscribers)
        self._sse_pusher = sse_pusher

        # 4. Live subscribers (for subscribe() async iterator)
        self._live_queues: dict[str, list[asyncio.Queue]] = {}
        self._live_lock = threading.RLock()

        # P0-1 B3: when the backend is the InMemoryStore (SQLite
        # auto-repair failed), event_log has no real table. We keep a
        # per-process dict of ``[EventV2]`` here so ``_replay`` can
        # still serve the same from_seq / types / branch_id / limit
        # contract. Production runs use SQLite so this stays empty;
        # degraded-mode runs at least have a working read path.
        self._in_memory_events: dict[str, list[EventV2]] = {}

        # 5. Initialize schema (idempotent)
        self._init_event_log_schema()

        # S1 门面化：event_log 的存储 SQL 收口到 PlatformStore（唯一写入者，
        # 不变量 7）。EventStore 保留全部编排（trace/cache/SSE/live/fanout/
        # projector flush/降级模式），只把 _persist/_replay/_next_seq 的
        # SQLite 访问转调行级 API。兼容单库模式指向既有 .session.db（S2 拆分）。
        self._ps = None
        if not isinstance(self._backend, InMemoryStore):
            from agentnodes.foundation.storage.platform_store import PlatformStore

            self._ps = PlatformStore(db_path=self._db_path)

    def _init_event_log_schema(self) -> None:
        if isinstance(self._backend, InMemoryStore):
            # In-memory store doesn't persist; event_log lives only in cache
            return
        conn = self._backend._ensure_conn()  # type: ignore[attr-defined]
        from agentnodes.foundation.storage.event_schema import (
            ensure_event_log_schema,
            migrate_event_log_unique,
        )

        # P0-1 A1+A3+A4: create / reconcile the table, then upgrade the
        # UNIQUE constraint for fork-aware seq spaces. Both are idempotent;
        # fresh DBs go straight to the new schema.
        ensure_event_log_schema(conn)
        migrate_event_log_unique(conn)

    @property
    def is_degraded(self) -> bool:
        return self._degraded

    @property
    def backend(self):
        return self._backend

    # ── Public API ────────────────────────────────────────────────

    # ── emit helpers (P2-2 extraction, docs/archive/undated/p2-c901-final-design.md) ──

    def _inject_trace_context(self, data: dict[str, Any]) -> dict[str, Any]:
        """C3: merge trace_id/session_id/study_id/round_num from ContextVars.

        Keys already present in ``data`` win. Best-effort: any error
        leaves the data untouched.
        """
        merged = dict(data)
        try:
            from agentnodes.foundation.observability.trace import (
                _round_num,
                _study_id,
                _trace_id,
            )
            from agentnodes.foundation.observability.trace import (
                _session_id as _ctx_session,
            )
            if "trace_id" not in merged:
                tid = _trace_id.get()
                if tid:
                    merged["trace_id"] = tid
            if "session_id" not in merged:
                sid = _ctx_session.get()
                if sid:
                    merged["session_id"] = sid
            if "study_id" not in merged:
                stid = _study_id.get()
                if stid:
                    merged["study_id"] = stid
            if "round_num" not in merged:
                rn = _round_num.get()
                if rn is not None:
                    merged["round_num"] = rn
        except Exception:  # noqa: BLE001 — trace 上下文注入失败静默：注入是观测增强，不影响事件写入
            pass
        return merged

    def _create_and_persist(
        self,
        session_id: str,
        event_type: str,
        data: dict[str, Any],
        parent_event_id: str | None,
        branch_id: str,
    ) -> EventV2:
        """Assign the next seq, build the EventV2, and enqueue persistence.

        Durable path: persistence is batched on a background writer thread
        (read APIs / projection boundaries / close are barriers via
        flush(); see docs/design/event-log-batch-async-persist-20261224.md).
        The degraded InMemoryStore path keeps synchronous _persist.

        Sequence preview: allocated under _seq_lock together with the
        enqueue so pending order == seq order; the DB's atomic assignment
        in PlatformStore.append_event_rows remains authoritative and
        reconciles event.seq on flush (preview differs only if another
        process writes the same branch concurrently).
        """
        if isinstance(self._backend, InMemoryStore) or self._ps is None:
            with self._backend._lock if hasattr(self._backend, "_lock") else _noop_cm():  # type: ignore[attr-defined]
                seq = self._next_seq(session_id)
                event = EventV2.create(
                    aggregate_id=session_id,
                    seq=seq,
                    type=event_type,
                    data=data,
                    parent_event_id=parent_event_id,
                    branch_id=branch_id,
                )
                try:
                    self._persist(event)
                except Exception as exc:  # noqa: BLE001  事件持久化失败必须可见并继续上抛（事件不落库不能静默）；本处 log+raise 若上层也记日志则属重复记录
                    logger.exception("event_log persist failed: %s", exc)
                    raise
            return event

        self._ensure_writer()
        with self._seq_lock:
            seq = self._alloc_seq_locked(session_id, branch_id)
            event = EventV2.create(
                aggregate_id=session_id,
                seq=seq,
                type=event_type,
                data=data,
                parent_event_id=parent_event_id,
                branch_id=branch_id,
            )
            with self._pending_cond:
                self._pending.append((event, self._row_for(event), time.monotonic()))
                self._pending_cond.notify()
        return event

    def _flush_projector(self, session_id: str, event_type: str) -> None:
        """Best-effort 投影刷新（sink 由组合根注入）。

        2026-11-05：原先这里 ``_get_projector()`` 内部 lazy import 接口层
        的 ``Projector`` 并 ``new`` 一个——既是 L3→L1 上行违规，也是
        composition root bypass。现在只看注入的 sink，并让**读侧自己
        决定关心哪些事件**（``ProjectionInterest``）；sink 未实现该
        协议时退化为「每个事件都通知」，由 sink 内部短路。
        """
        sink = self._projector
        if sink is None or not self._flush_to_messages:
            return
        if isinstance(sink, ProjectionInterest) and not sink.interested_in(event_type):
            return
        try:
            # 写屏障（2026-12-24）：projector 用独立连接读 event_log，
            # 必须先把待写队列（含本次事件）落库，否则增量投影会漏事件。
            self.flush(session_id)
            sink.apply_projection(session_id)
        except Exception as exc:  # noqa: BLE001  投影刷新失败累加失败计数并 warning：投影是派生视图，失败不回滚事件
            self._projection_failures += 1
            logger.warning(
                "Projection flush failed for session %s (failures=%d): %s",
                session_id, self._projection_failures, exc,
            )

    @property
    def projection_failure_count(self) -> int:
        """投影 flush 累计失败数（只读；供健康检查与测试断言使用）。"""
        return self._projection_failures

    def emit(
        self,
        session_id: str,
        event_type: str,
        data: dict[str, Any] | None = None,
        *,
        parent_event_id: str | None = None,
        branch_id: str = "main",
    ) -> EventV2:
        """Emit event: SQLite → cache → SSE push + live subscribers.

        Same signature as legacy EventBus.emit(). Auto-assigns monotonic
        seq per session. When ``flush_to_messages=True``, also calls
        Projector.flush() to update messages + message_parts tables
        (best-effort — failures are logged and ignored).

        C3: automatically injects ``trace_id`` / ``session_id`` /
        ``study_id`` / ``round_num`` from the current trace ContextVar
        into every event's data dict (if not already present), so SSE
        clients can correlate events without explicit binding at each
        emit site.
        """
        merged = self._inject_trace_context(dict(data or {}))
        event = self._create_and_persist(
            session_id, event_type, merged, parent_event_id, branch_id,
        )
        self._dispatch_persisted(event)
        return event

    def emit_limited(
        self,
        session_id: str,
        event_type: str,
        data: dict[str, Any],
        *,
        group_field: str,
        limit: int,
        preceding_event: tuple[str, dict[str, Any]] | None = None,
    ) -> EventV2 | None:
        """Atomically append under a per-session event/group limit."""
        if not group_field.isidentifier():
            raise ValueError("group_field must be an identifier")
        value = data.get(group_field)
        if not isinstance(value, str) or not value:
            raise ValueError("event group value must be a non-empty string")
        if isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0:
            raise ValueError("event limit must be a positive integer")
        if isinstance(self._backend, InMemoryStore) or self._ps is None:
            raise RuntimeError("limited event emission requires durable storage")
        # 写屏障：限额判定与前置事件顺序以已落库事件为准（本路径保持同步原子）。
        self.flush(session_id)
        event = EventV2.create(
            session_id, 1, event_type, self._inject_trace_context(dict(data)),
        )
        row = event.to_row()
        row["branch_id"] = event.branch_id
        prior = None
        prior_row = None
        if preceding_event is not None:
            prior_type, prior_data = preceding_event
            prior = EventV2.create(
                session_id, 1, prior_type, self._inject_trace_context(dict(prior_data)),
            )
            prior_row = prior.to_row()
            prior_row["branch_id"] = prior.branch_id
        assigned = self._ps.append_event_row_if_under_limit(
            row, group_field=group_field, group_value=value, limit=limit,
            preceding_row=prior_row,
        )
        if assigned is None:
            return None
        if prior is not None and prior_row is not None:
            prior.seq = prior_row["seq"]
            self._dispatch_persisted(prior)
        event.seq = assigned
        self._bump_seq_preview(session_id, event.branch_id or "main", event.seq, prior)
        self._dispatch_persisted(event)
        return event

    def _dispatch_persisted(self, event: EventV2) -> None:
        session_id = event.aggregate_id
        event_type = event.type
        # Cache update
        self._cache.append(session_id, event)

        # SSE push callback
        if self._sse_pusher:
            try:
                self._sse_pusher(session_id, event)
            except Exception as exc:  # noqa: BLE001  SSE 推送失败不阻断事件已落库的事实（推送是投递副本）
                logger.warning("SSE push failed: %s", exc)

        # Live subscribers
        self._broadcast_live(session_id, event)

        # Fan out to the parent study channel (round sessions only):
        # SSE + live mirroring, no event_log/cache/projector writes.
        self._fan_out_parent(session_id, event)

        self._flush_projector(session_id, event_type)

    def publish(self, event: EventV2) -> None:
        """Lower-level publish: takes a pre-built EventV2.

        C3: injects trace context into event data if not already present.
        """
        if not event.id:
            event.id = str(uuid.uuid4())
        if not event.time_created:
            event.time_created = time.time()
        # C3: inject trace context
        try:
            from agentnodes.foundation.observability.trace import (
                _round_num,
                _study_id,
                _trace_id,
            )
            from agentnodes.foundation.observability.trace import (
                _session_id as _ctx_session,
            )
            if "trace_id" not in event.data:
                tid = _trace_id.get()
                if tid:
                    event.data["trace_id"] = tid
            if "session_id" not in event.data:
                sid = _ctx_session.get()
                if sid:
                    event.data["session_id"] = sid
            if "study_id" not in event.data:
                stid = _study_id.get()
                if stid:
                    event.data["study_id"] = stid
            if "round_num" not in event.data:
                rn = _round_num.get()
                if rn is not None:
                    event.data["round_num"] = rn
        except Exception:  # noqa: BLE001 — publish 路径 trace 注入失败静默：观测是 best-effort，不影响事件发布
            pass
        try:
            self._enqueue_persist(event)
        except Exception:  # noqa: BLE001  publish 路径的持久化失败只记录不抛：调用方是事件发射方，抛出会打断发射序列
            logger.exception("event_log persist failed (publish)")
        self._cache.append(event.aggregate_id, event)
        if self._sse_pusher:
            try:
                self._sse_pusher(event.aggregate_id, event)
            except Exception:  # noqa: BLE001  SSE 推送失败静默丢弃：事件已持久化，投递失败不影响事实成立
                pass
        self._broadcast_live(event.aggregate_id, event)
        self._fan_out_parent(event.aggregate_id, event)

    async def subscribe(
        self,
        session_id: str,
        *,
        keepalive_after: float | None = None,
        last_event_id: str = "",
        replay_sentinel: bool = False,
    ) -> AsyncIterator[EventV2 | None]:
        """Async iterator: yield cache replay + live events as they arrive.

        Combines replay (catch up on missed events) + live (future events).
        Use ``break`` or ``CancelledError`` to stop.

        ``keepalive_after``（P0 修复之二）：空闲超过该秒数时 yield ``None``
        ——SSE 端点把它翻译成 comment 行心跳。**必须在 subscribe 内部做
        wait_for**：在端点层对 ``__anext__()`` 套 wait_for 会把
        CancelledError 注入生成器帧，直接杀死整条流（2026-10-31 教训）。
        取消 `queue.get()` 本身是安全的（无副作用，队列不损）。

        ``replay_sentinel``（2026-11-29）：回放批次结束后 yield 一个
        ``replay.done`` 哨兵事件（空 id——不推进 SSE 游标）。SSE 端点开启
        它，前端据此区分「回放的历史事件」与「实时新事件」：error 回放不弹
        toast（气泡已由 DB 恢复），实时错误照常提示。默认关闭——其他
        消费者的事件序列零变化。
        """
        queue: asyncio.Queue = asyncio.Queue(maxsize=1000)
        with self._live_lock:
            self._live_queues.setdefault(session_id, []).append(queue)
        try:
            cached = list(self._cache.get(session_id) or ())
            try:
                replay = self._replay(session_id)
            except ProtocolVersionError:
                raise
            except Exception:  # noqa: BLE001  tail replay 失败降级到缓存 replay：订阅不能因回放失败而建立不了
                logger.exception("subscribe: tail replay failed for %s", session_id)
                replay = cached
            seen = {event.id for event in replay}
            replay.extend(event for event in cached if event.id not in seen)
            replay_ids = {event.id for event in replay}
            if last_event_id:
                cursor = next((i for i, event in enumerate(replay) if event.id == last_event_id), None)
                if cursor is None:
                    logger.warning("subscribe: cursor not found for session %s; replaying history", session_id)
                else:
                    replay = replay[cursor + 1:]
            for event in replay:
                yield event
            if replay_sentinel:
                yield EventV2(
                    id="",  # 空 id → SSE 帧无 id 行 → 不推进前端游标
                    aggregate_id=session_id,
                    seq=0,
                    type=REPLAY_DONE_TYPE,
                    data={},
                )
            while True:
                if keepalive_after is not None:
                    try:
                        event = await asyncio.wait_for(
                            queue.get(), timeout=keepalive_after,
                        )
                    except asyncio.TimeoutError:
                        yield None  # keepalive tick（端点翻译成心跳帧）
                        continue
                else:
                    event = await queue.get()
                if event.id in replay_ids:
                    continue
                yield event
        except asyncio.CancelledError:
            raise
        finally:
            with self._live_lock:
                queues = self._live_queues.get(session_id, [])
                if queue in queues:
                    queues.remove(queue)

    def replay(
        self,
        session_id: str,
        from_seq: int = 0,
        *,
        types: list[str] | tuple[str, ...] | None = None,
        branch_id: str | None = None,
        limit: int | None = None,
    ) -> list[EventV2]:
        """Return events for session with seq > from_seq.

        P0-1 B1 — optional filters pushed down to SQLite WHERE clauses:
        - ``types``: ``type IN (...)`` — primary win for Trajectory View
          (which only consumes ~5% of total events).
        - ``branch_id``: ``branch_id = ?`` — A4 fork-aware scoping.
        - ``limit``: row cap (SQLite returns at most this many events).
        """
        return self._replay(
            session_id,
            from_seq=from_seq,
            types=types,
            branch_id=branch_id,
            limit=limit,
        )

    def last_seq(self, session_id: str) -> int:
        """Return the highest seq for session (or 0)."""
        if not isinstance(self._backend, InMemoryStore) and self._ps is not None:
            self.flush(session_id)
        return self._next_seq(session_id) - 1

    def fork(
        self,
        session_id: str,
        at_seq: int,
        *,
        new_session_id: str | None = None,
    ) -> tuple[str, int]:
        """Copy events ``[0, at_seq]`` of ``session_id`` into a new session.

        P0-1 C1. The new session starts its own seq space at 1 (the source
        session's seq numbers are not preserved). Branch is always
        ``"main"`` — multi-branch forks land in Phase D. Returns
        ``(new_session_id, copied_event_count)``.

        Raises ``ValueError`` for invalid ``at_seq`` or pre-existing
        ``new_session_id``. Operates under the backend lock so concurrent
        emits on the source can't tear the snapshot mid-copy.
        """
        if at_seq <= 0:
            raise ValueError(
                f"at_seq must be positive, got {at_seq}"
            )

        if isinstance(self._backend, InMemoryStore):
            raise RuntimeError(
                "fork() requires a SQLite backend; InMemoryStore is "
                "degraded mode and cannot host forkable sessions."
            )

        max_seq = self.last_seq(session_id)
        if at_seq > max_seq:
            raise ValueError(
                f"at_seq={at_seq} exceeds last_seq={max_seq} for "
                f"session {session_id!r}"
            )

        new_sid = new_session_id or f"{session_id}-fork-{uuid.uuid4().hex[:8]}"
        if self.last_seq(new_sid) > 0:
            raise ValueError(
                f"new_session_id {new_sid!r} already has events"
            )

        # S1 门面化：复制 SQL 收口到 PlatformStore.copy_prefix（新 seq 空间
        # 1..N、行 id 重新生成、锁内快照——语义与原实现逐项一致）。
        copied = self._ps.copy_prefix(session_id, at_seq, new_sid)
        return new_sid, int(copied)

    def remap_compact_markers(self, session_id: str, seq_map: dict[int, int]) -> int:
        """前缀复制后重映射 compact 事件的 ``compacted_until_seq``（fork D4）。

        ``copy_prefix`` 用 ``ROW_NUMBER`` 重排 seq——源 seq 空间无缺口时
        新旧编号一致（offset=0，调用方可跳过本方法）；存在缺口时 marker
        携带的 ``compacted_until_seq`` 仍指向源空间，投影会隐藏错误的历史
        区间。``seq_map`` 是「源 seq → 新 seq」映射，由调用方从源前缀构建
        （见 ``SessionService.fork_session``）。返回改写的事件数。

        只重写 ``compacted_until_seq`` 一个字段：``_on_compact`` 对它直读，
        对 ``messages`` 列表只做 (role, content) 匹配、不读 seq（2026-11-28
        实读 projection_handlers.py:638-677 确认）。
        """
        if isinstance(self._backend, InMemoryStore):
            return 0
        if not seq_map:
            return 0
        self.flush(session_id)
        rows = self._ps.replay_rows(
            session_id,
            from_seq=0,
            types=[EventType.COMPACT, EventType.COMPACT_ENDED],
        )
        rewritten = 0
        for row in rows:
            try:
                data = json.loads(row["data_json"])
            except (json.JSONDecodeError, TypeError):
                continue
            if not isinstance(data, dict):
                continue
            until = data.get("compacted_until_seq")
            if not isinstance(until, int) or until <= 0:
                continue
            new_until = seq_map.get(until)
            if new_until is None or new_until == until:
                continue
            data["compacted_until_seq"] = new_until
            if self._ps.update_event_data(
                session_id,
                row["id"],
                json.dumps(data, ensure_ascii=False, default=str),
            ):
                rewritten += 1
        return rewritten

    def remap_message_identity(self, session_id: str) -> dict[str, str]:
        """fork 身份重映射：复制事件的 message 身份改写为分叉私有 id。

        背景（2026-11-29 F8 真机联测发现的 P0）：``copy_prefix`` 原样复制
        事件数据，其中 message_id / user_message_id / text_id / call_id 等
        身份值与源会话相同；而 messages / message_parts 物化表以这些 id 为
        **全局主键** UPSERT（``ON CONFLICT(id) DO UPDATE`` /
        ``INSERT OR REPLACE``）——分叉 ``materialize_projection`` 时会把源
        会话的投影行改属到分叉名下（真机实测源会话消息 10→6→2，
        event_log 本身完好）。

        语义：收集本会话全部事件数据中的身份值 → 每个旧值派生一个新的
        uuid4 → 递归改写事件 data（仅命中 :data:`_IDENTITY_KEYS` 且值在
        映射内的字符串）。事件行 id / seq / type 不变；源会话零接触。
        映射分叉内全局一致——tool_result 仍命中重映射后的 tool_call，
        compact.ended 嵌套 messages 列表一并改写。

        Returns:
            旧→新 id 映射（日志与测试用）；无身份值或 InMemory 后端返回 {}。
            由 ``fork_session`` 在复制后调用**一次**——重复调用会把已重映射
            的 id 再次替换（数据仍自洽，但 id 会变，无调用方这样做）。
        """
        if isinstance(self._backend, InMemoryStore):
            return {}
        self.flush(session_id)
        rows = self._ps.replay_rows(session_id, from_seq=0)
        values: set[str] = set()
        parsed: list[tuple[str, dict]] = []
        for row in rows:
            try:
                data = json.loads(row["data_json"])
            except (json.JSONDecodeError, TypeError):
                continue
            if isinstance(data, dict):
                parsed.append((row["id"], data))
                _walk_identity_values(data, values)
        mapping = {old: str(uuid.uuid4()) for old in sorted(values)}
        if not mapping:
            return {}
        rewritten = 0
        for event_id, data in parsed:
            new_data = _apply_identity_map(data, mapping)
            if self._ps.update_event_data(
                session_id,
                event_id,
                json.dumps(new_data, ensure_ascii=False, default=str),
            ):
                rewritten += 1
        logger.info(
            "[FORK][IDENTITY] %s remapped %d ids across %d events",
            session_id, len(mapping), rewritten,
        )
        return mapping

    def count(self, session_id: str | None = None) -> int:
        """Total events (optionally filtered by session)."""
        try:
            if not isinstance(self._backend, InMemoryStore) and self._ps is not None:
                self.flush(session_id)
                return self._ps.count_events(session_id)
            else:
                # InMemoryStore
                data = getattr(self._backend, "_data", {})
                if session_id is None:
                    return sum(len(v) for v in data.values())
                return len(data.get(session_id, []))
        except Exception:  # noqa: BLE001  计数读失败返回 0：调用方是展示与限额提示，不能因计数失败而抛
            logger.exception("count: read failed for %s", session_id)
            return 0

    # ── Private helpers ───────────────────────────────────────────

    def _persist(self, event: EventV2) -> None:
        if isinstance(self._backend, InMemoryStore):
            # P0-1 B3: degraded-mode fallback keeps EventV2 in a
            # per-process dict so _replay() can serve the same contract
            # (from_seq / types / branch_id / limit) without SQLite.
            self._in_memory_events.setdefault(
                event.aggregate_id, []
            ).append(event)
            return
        # S1 门面化：行组装 + seq 原子分配都在 PlatformStore（唯一写入者）。
        # 以库分配的 seq 为准回写 EventV2（与 _create_and_persist 预分配值
        # 可能不同——两锁窗口内的并发插入以库为准）。
        row = event.to_row()
        row["branch_id"] = event.branch_id
        assigned = self._ps.append_event_row(row)
        event.seq = assigned

    # ── Batched async persistence (2026-12-24) ─────────────────────

    def _ensure_writer(self) -> None:
        """Start the background writer thread once (idempotent)."""
        if self._writer_thread is not None and self._writer_thread.is_alive():
            return
        with self._seq_lock:
            if self._writer_thread is not None and self._writer_thread.is_alive():
                return
            self._writer_stop = False
            thread = threading.Thread(
                target=self._writer_loop,
                name="agentnodes-event-persist",
                daemon=True,
            )
            self._writer_thread = thread
            thread.start()

    @staticmethod
    def _row_for(event: EventV2) -> dict[str, Any]:
        row = event.to_row()
        row["branch_id"] = event.branch_id
        return row

    def _alloc_seq_locked(self, session_id: str, branch_id: str) -> int:
        """Allocate next preview seq for (aggregate, branch). Caller holds _seq_lock."""
        key = (session_id, branch_id)
        nxt = self._seq_preview.get(key)
        if nxt is None:
            ps = self._ps
            if ps is None:
                raise RuntimeError("seq preview requires durable PlatformStore")
            nxt = ps.latest_seq_branch(session_id, branch_id) + 1
        self._seq_preview[key] = nxt + 1
        return nxt

    def _bump_seq_preview(
        self,
        session_id: str,
        branch_id: str,
        assigned: int,
        prior: EventV2 | None = None,
    ) -> None:
        """同步直写路径后用已落库 seq 推进分支预览（避免后续批量分配回退）。"""
        top = assigned
        if prior is not None and prior.seq:
            top = max(top, prior.seq)
        with self._seq_lock:
            key = (session_id, branch_id)
            current = self._seq_preview.get(key)
            if current is None or top + 1 > current:
                self._seq_preview[key] = top + 1

    def _enqueue_persist(self, event: EventV2) -> None:
        """Queue one pre-built event for durable batched persistence."""
        if isinstance(self._backend, InMemoryStore) or self._ps is None:
            self._persist(event)
            return
        self._ensure_writer()
        item = (event, self._row_for(event), time.monotonic())
        with self._pending_cond:
            self._pending.append(item)
            self._pending_cond.notify()

    def _writer_loop(self) -> None:
        """Background writer: coalesce queued events into batched transactions."""
        while True:
            with self._pending_cond:
                while not self._pending and not self._writer_stop:
                    self._pending_cond.wait()
                if self._writer_stop and not self._pending:
                    return
                if self._pending:
                    first_ts = self._pending[0][2]
                    while (
                        not self._writer_stop
                        and len(self._pending) < self._persist_batch_size
                    ):
                        remaining = (
                            first_ts + self._persist_flush_interval_s - time.monotonic()
                        )
                        if remaining <= 0:
                            break
                        self._pending_cond.wait(remaining)
            with self._persist_write_lock:
                with self._pending_cond:
                    if not self._pending:
                        continue
                    batch = self._pending[: self._persist_batch_size]
                    del self._pending[: len(batch)]
                try:
                    self._persist_batch(batch)
                except Exception:  # noqa: BLE001 — 后台批量写失败已在 _persist_batch 计数并记日志；线程继续服务后续队列
                    pass

    def _persist_batch(self, batch: list[tuple[EventV2, dict[str, Any], float]]) -> None:
        """Persist one batch via PlatformStore.append_event_rows (one txn per aggregate)."""
        if not batch:
            return
        ps = self._ps
        if ps is None:
            return
        rows = [row for _event, row, _ts in batch]
        try:
            assigned = ps.append_event_rows(rows)
        except Exception as exc:  # noqa: BLE001 — 失败计数 + 记日志后上抛（flush 让调用方看见；后台线程吞掉并继续）
            self._persist_failures += 1
            self._last_persist_error = f"{type(exc).__name__}: {exc}"
            logger.exception(
                "event_log batch persist failed (%d events): %s", len(batch), exc
            )
            raise
        self._persist_batches += 1
        self._persist_events += len(rows)
        for (event, _row, _ts), seq in zip(batch, assigned):
            if seq and event.seq != seq:
                event.seq = seq

    def flush(self, session_id: str | None = None) -> int:
        """Block until queued events are persisted (all, or one session).

        Barrier for reads / projection boundaries / close. Returns the number
        of events written. Backend write failures raise to the caller (and are
        counted in health_report()['event_store']['persist_failures']).
        InMemoryStore (degraded) writes are synchronous: returns 0.
        """
        if isinstance(self._backend, InMemoryStore) or self._ps is None:
            return 0
        with self._persist_write_lock:
            with self._pending_cond:
                if session_id is None:
                    batch = list(self._pending)
                    self._pending.clear()
                else:
                    batch = [
                        item for item in self._pending
                        if item[0].aggregate_id == session_id
                    ]
                    if batch:
                        self._pending[:] = [
                            item for item in self._pending
                            if item[0].aggregate_id != session_id
                        ]
            if not batch:
                return 0
            self._persist_batch(batch)
            return len(batch)

    def _replay(
        self,
        session_id: str,
        from_seq: int = 0,
        *,
        types: list[str] | tuple[str, ...] | None = None,
        branch_id: str | None = None,
        limit: int | None = None,
    ) -> list[EventV2]:
        try:
            if not isinstance(self._backend, InMemoryStore) and self._ps is not None:
                # 写屏障：读前先落掉该会话的待写队列（2026-12-24 批量异步持久化）。
                self.flush(session_id)
                # S1 门面化：WHERE/ORDER 语义在 PlatformStore.replay_rows
                # （与旧 SQL 逐项一致），这里只做行 → EventV2 映射。
                # 以当前 _backend 为准（测试可能在构造后替换为 InMemoryStore）。
                rows = self._ps.replay_rows(
                    session_id,
                    from_seq=from_seq,
                    types=types,
                    branch_id=branch_id,
                    limit=limit,
                )
                # R4 补漏：回放必须校验协议版本。此前这条路径直接跳过
                # check_event_version，于是「PROTOCOL_VERSION 是唯一来源、
                # 回放遇不匹配即拒」只对 PlatformStore.replay() 成立，
                # 而 EventStore（真正的回放入口）可以静默读入不兼容版本。
                from agentnodes.foundation.protocol import (
                    check_event_version,
                )

                for row in rows:
                    check_event_version(row.get("schema_v"))
                return [EventV2.from_row(r) for r in rows]
            else:
                # InMemoryStore — apply the same filters in Python so the
                # contract is consistent across backends. ``_persist``
                # mirrors every EventV2 into ``_in_memory_events`` so
                # _replay has the same shape as the SQLite path
                # (events carry .seq / .type / .branch_id).
                events = [
                    ev for ev in self._in_memory_events.get(session_id, [])
                    if ev.seq > from_seq
                ]
                if types:
                    type_set = set(types)
                    events = [ev for ev in events if ev.type in type_set]
                if branch_id is not None:
                    events = [ev for ev in events if ev.branch_id == branch_id]
                events.sort(key=lambda ev: ev.seq)
                if limit is not None:
                    events = events[:limit]
                return events
        except ProtocolVersionError:
            # 版本不匹配**不能**降级成「没有历史」。吞掉它等于把「数据损坏」
            # 伪装成「这台机器上还没有事件」，调用方会静默按空历史继续跑，
            # 用不兼容的语义重建状态。必须穿透到调用方（P2.1）。
            raise
        except Exception:  # noqa: BLE001  理由见处理体内注释（[] 契约保留但失败必须可见）
            # 其他读取失败（DB 打不开、行损坏）仍按既有契约降级为 []：
            # callers treat [] as "no history", which is indistinguishable
            # from a corrupt/unreadable DB unless we log. Keep the contract
            # ([]) but make the failure visible.
            logger.exception("_replay: read failed for %s", session_id)
            return []

    def _next_seq(self, session_id: str) -> int:
        try:
            if not isinstance(self._backend, InMemoryStore) and self._ps is not None:
                # S1 门面化：预览语义（下一 seq）。真实分配在
                # append_event_row 内原子完成——并发窗口内可能偏大，
                # 以 persist 回写为准。
                return self._ps.latest_seq(session_id) + 1
            else:
                # InMemoryStore — count from the EventV2 mirror that
                # ``_persist`` writes, not the backend's Message dict
                # (which holds projected messages, not raw events).
                events = self._in_memory_events.get(session_id, [])
                return max((ev.seq for ev in events), default=0) + 1
        except Exception:  # noqa: BLE001  seq 预览失败从 1 开始：真实分配在 append_event_row 内原子完成，预览值本就可能偏大
            return 1

    def _broadcast_live(self, session_id: str, event: EventV2) -> None:
        with self._live_lock:
            queues = list(self._live_queues.get(session_id, []))
        for q in queues:
            try:
                q.put_nowait(event)
            except asyncio.QueueFull:
                logger.warning("Live queue full for session %s", session_id)

    def _fan_out_parent(self, session_id: str, event: EventV2) -> None:
        """Mirror a round-session event to its parent study channel.

        Only SSE + live subscribers — the event_log row and projector
        state remain bound to ``study:{id}:round:{n}`` so per-round
        replay stays coherent. Best-effort: fan-out failures never
        break the primary emit path.
        """
        parent = parent_study_channel(session_id)
        if parent is None:
            return
        if self._sse_pusher is not None:
            try:
                self._sse_pusher(parent, event)
            except Exception as exc:  # noqa: BLE001  父事件 SSE 推送失败只 warning：事件已落库，投递失败不影响事实
                logger.warning("SSE parent fan-out failed (%s): %s", parent, exc)
        self._broadcast_live(parent, event)

    def invalidate(self, session_id: str) -> None:
        """Invalidate the projection cache for a session, if supported."""
        invalidate = getattr(self._projector, "invalidate", None)
        if callable(invalidate):
            invalidate(session_id)

    def close(self) -> None:
        """Release the SQLite backend handle (W1-8).

        EvenStore 持有 ``SQLiteStore`` 的一条长连接；Windows 上未关闭的句柄
        会让临时目录无法删除（WinError 32），也会在进程内跨用例污染。
        best-effort：重复调用安全，degraded（InMemoryStore）后端同样支持。
        批量异步持久化（2026-12-24）：关闭前先 flush 待写队列并停写线程。
        """
        try:
            if not isinstance(self._backend, InMemoryStore) and self._ps is not None:
                self.flush()
        except Exception:  # noqa: BLE001 — 关闭前 flush 失败已在 _persist_batch 计数并记日志；仍继续释放句柄
            logger.exception("event_log flush on close failed")
        with self._pending_cond:
            self._writer_stop = True
            self._pending_cond.notify_all()
        writer = self._writer_thread
        if writer is not None and writer is not threading.current_thread():
            writer.join(timeout=5.0)
        self._writer_thread = None
        platform_store = getattr(self, "_ps", None)
        close = getattr(platform_store, "close", None)
        if callable(close):
            try:
                close()
            except Exception as exc:  # noqa: BLE001 — 关闭 platform_store 失败只 debug：释放尽力而为，进程退出时无补救
                logger.debug("EventStore.close (platform_store) failed: %s", exc)

        backend = getattr(self, "_backend", None)
        close = getattr(backend, "close", None)
        if close is not None:
            try:
                close()
            except Exception as exc:  # noqa: BLE001 — 关闭事件后端失败只 debug：释放尽力而为，不影响已写入数据
                logger.debug("EventStore.close failed: %s", exc)
        sqlite_store = getattr(self, "_sqlite_store", None)
        if sqlite_store is not None and sqlite_store is not backend:
            try:
                sqlite_store.close()
            except Exception as exc:  # noqa: BLE001  关闭 sqlite_store 失败只 debug：连接释放尽力而为，进程退出时无补救
                logger.debug("EventStore.close (sqlite_store) failed: %s", exc)

    def health_report(self) -> dict[str, Any]:
        # P0-1 B4: surface the SessionCache hit rate so operators can
        # tell whether the LRU cap is sized for the working set.
        stats = self._cache.stats
        return {
            "event_store": {
                "degraded": self.is_degraded,
                "backend": type(self._backend).__name__,
                "live_subscribers": sum(
                    len(q) for q in self._live_queues.values()
                ),
                "cache_session_count": self._cache.session_count,
                "cache_hits": stats.hits,
                "cache_misses": stats.misses,
                "cache_hit_rate": stats.hit_rate,
                "cache_evictions": stats.evictions,
                "cache_invalidations": stats.invalidations,
                "persist_pending": len(self._pending),
                "persist_batches": self._persist_batches,
                "persist_events": self._persist_events,
                "persist_failures": self._persist_failures,
                "last_persist_error": self._last_persist_error,
            },
        }


class _noop_cm:
    """No-op context manager for backends without _lock attr."""

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


# Channel naming: round sessions are ``study:{study_id}:round:{n}``.
# The StudyDetailPage subscribes to the bare study channel via
# /api/chat/events — round-scoped agent events must be fanned out to
# that parent channel (SSE + live subscribers only; event_log stays
# scoped to the round session so replay/projector semantics are kept).
_ROUND_CHANNEL_RE = re.compile(r"^study:(?P<sid>[^:]+):round:\d+$")


def parent_study_channel(session_id: str) -> str | None:
    """Return the parent study channel for a round session id, else None."""
    m = _ROUND_CHANNEL_RE.match(session_id)
    return f"study:{m.group('sid')}" if m else None


class EventStoreFactory:
    """DEPRECATED: use EventStore directly. Kept for backward compat in tests only."""
    pass


__all__ = [
    "EventStore",
    "EventV2",
    "parent_study_channel",
]

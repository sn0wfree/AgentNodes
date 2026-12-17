"""SessionStore: SQLite-backed persistence for Session, Message, Attempt.

Borrowed architecture from vibe_trading ``src/session/store.py`` (filesystem
JSONL + attempts dir), but adapted to reuse strategy-research's existing
SQLite ``web_session`` schema (which already has user_id, title, starred,
tags_json, etc.) and adds an ``attempts`` table.

This keeps all chat persistence in ONE DB (avoiding the dual-write problem
in vibe_trading) while gaining the ``Attempt`` model that tracks each
AgentLoop execution (metrics, react_trace, run_dir, error).
"""

from __future__ import annotations

import json
import logging
import sqlite3
from pathlib import Path
from typing import Any, Optional, Sequence

from agentnodes.foundation.storage.sqlite import now_iso
from agentnodes.kernel.session.models import Attempt, AttemptStatus, Message

logger = logging.getLogger(__name__)


class SessionStore:
    """SQLite-backed persistent storage for Session, Message, and Attempt.

    Reuses the existing webui DB schema (see
    ``api.routers.web_session._ensure_schema``). Session/messages go through
    ``persist_message`` and ``list_messages``; attempts go through dedicated
    CRUD below.

    Attributes:
        db_path: Absolute path to the SQLite database file.
    """

    def __init__(self, db_path: Path | str, projector: Any | None = None) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        # C4（2026-11-18 裁决 2）：历史读取恒走 event_log/projector；
        # AGENTNODES_EVENT_LOG_READ 只留在 settings 诊断层，读取层不再认。
        # A composition root may share one Projector with EventStore.
        self._projector = projector
        self._owns_projector = projector is None

    # ── Connection helper ──────────────────────────────────────────────

    def _conn(self):
        """Per-use connection context: yields, commits, and ALWAYS closes.

        Historically this returned a raw ``sqlite3.connect`` handle that
        callers wrapped in ``with`` — which commits the transaction but
        never closes the connection, so every CRUD op leaked one handle
        (the WinError-32 flake family). Now the commit still happens on
        clean exit and the close happens in ``finally``.
        """
        from contextlib import contextmanager

        @contextmanager
        def _open():
            conn = sqlite3.connect(str(self.db_path))
            conn.row_factory = sqlite3.Row
            try:
                yield conn
                conn.commit()
            finally:
                conn.close()

        return _open()

    # ── Message CRUD (delegates to existing persist_message) ───────────

    # TODO(architecture): append_message / get_session_metadata /
    # list_attempts are legacy direct-write paths with no production
    # callers. The B4 event-sourcing change replaced direct writes with
    # EventBusV2 emission + projector flush (and messages are read via
    # the projector). get_session_metadata would crash if called — it
    # imports the ASYNC router endpoint get_session and calls it
    # Label retracted (2026-10-08): live callers at cli/tui/app.py and
    # session/service.py — the old '0 production callers' claim was stale.

    def get_messages(
        self,
        session_id: str,
        limit: int = 100,
    ) -> list[Message]:
        """Read all messages for a session (chronological order).

        Order key: `seq` (Level 1, opencode-aligned). `seq` is a
        per-session monotonic counter that eliminates clock-skew
        ambiguity. Falls back to `created_at` if seq is unavailable
        (defensive — should not happen after backfill).

        Level 2 / Phase 2 commit 5: parts are read from the
        message_parts table (via _row_to_message's `parts` param).
        Batch-fetched in a single query to avoid N+1.

        C4（2026-11-18 裁决 2）：恒走 event_log/projector。投影读失败不再
        静默退直读 DB——由 ``_get_messages_from_event_log`` 抛
        ``HistoryReadError``，调用方（聊天上下文）显式感知。
        """
        return self._get_messages_from_event_log(session_id, limit)

    def _get_messages_from_db(
        self,
        session_id: str,
        limit: int = 100,
    ) -> list[Message]:
        """Read messages from messages + message_parts tables (legacy path)."""
        logger.debug("[STORE] get_messages (db) session=%s limit=%d", session_id, limit)
        # B3：原 `from ..routers.web_session import _get_db, _row_to_message`
        # （L3→L1 上行违规）→ 两者自 B2 起住同包 db.py。
        from agentnodes.kernel.session.db import _get_db, _row_to_message

        with _get_db() as conn:
            conn.row_factory = sqlite3.Row
            # Most-recent N (chronological): DESC + reverse. Previously
            # this took the OLDEST N, breaking LLM context in long chats.
            rows = conn.execute(
                "SELECT * FROM messages WHERE session_id = ? "
                "ORDER BY seq DESC, created_at DESC LIMIT ?",
                (session_id, limit),
            ).fetchall()
            rows = list(reversed(rows))

            # Batch-fetch parts from message_parts (Level 2)
            parts_by_msg: dict[str, list[Any]] = {}
            if rows:
                message_ids = [r["id"] for r in rows]
                placeholders = ",".join("?" * len(message_ids))
                parts_rows = conn.execute(
                    f"SELECT message_id, data_json FROM message_parts "
                    f"WHERE message_id IN ({placeholders}) ORDER BY message_id, seq",
                    message_ids,
                ).fetchall()
                for mid, data_json in parts_rows:
                    try:
                        part = json.loads(data_json)
                        if isinstance(part, dict):
                            parts_by_msg.setdefault(mid, []).append(part)
                    except (json.JSONDecodeError, TypeError):
                        pass

        out: list[Message] = []
        for r in rows:
            m = _row_to_message(r, parts=parts_by_msg.get(r["id"]))
            metadata = m.get("metadata") or {}
            out.append(
                Message(
                    message_id=m["id"],
                    session_id=session_id,
                    role=m["role"],
                    content=m.get("content", ""),
                    tool_call_id=m.get("tool_call_id"),
                    linked_attempt_id=metadata.get("linked_attempt_id"),
                    metadata={
                        **metadata,
                        "_parts": m.get("parts", []),
                    },
                    message_type=m.get("message_type", "assistant"),
                    seq=m.get("seq", 0),
                )
            )
        logger.debug("[STORE] loaded %d messages (db), types: %s", len(out),
                    dict(sorted({m.message_type: sum(1 for x in out if x.message_type == m.message_type)
                                for m in out}.items())))
        return out

    def _get_messages_from_event_log(
        self,
        session_id: str,
        limit: int = 100,
    ) -> list[Message]:
        """Read messages from event_log via projector (B3 path).

        event_log is the source of truth; the projector rebuilds
        message state from the event stream. This is the C2 严格读路径。

        投影重放失败时按裁决 2 显式抛 ``HistoryReadError``——
        messages 直读是旧投影，不是修复，不得静默回退。
        """
        logger.debug("[STORE] get_messages (event_log) session=%s limit=%d", session_id, limit)
        try:
            proj = self._get_projector()
            msgs = proj.project_to_messages(session_id, limit=limit)
            logger.debug("[STORE] loaded %d messages (event_log)", len(msgs))
            return msgs
        except Exception as exc:  # noqa: BLE001  event_log 回放失败转 HistoryReadError（已有 from，链完整）交上层处理
            from agentnodes.kernel.session.state.memory_manager import HistoryReadError

            raise HistoryReadError(
                f"event_log replay failed for session {session_id!r}: {exc}",
                details={"session_id": session_id},
            ) from exc

    def _get_projector(self):
        """Cached Projector instance — constructing one per call drops
        its incremental cache and forces a full event_log replay every
        time get_messages is hit."""
        if self._projector is None:
            from agentnodes.kernel.session.projector import Projector
            self._projector = Projector(self.db_path)
        return self._projector

    def materialize_projection(self, session_id: str) -> int:
        """event_log → messages/message_parts 一次性重建（fork 物化用）。

        fork 只复制 event_log（PlatformStore.copy_prefix），新会话的
        messages 物化表是空的——直读路径（``GET /chat/session/{id}/messages``）
        会看到 0 条。本方法整会话 project + flush 一次，返回 messages 行数。
        幂等：flush 是 UPSERT + 全量对账，重复调用结果一致。
        """
        proj = self._get_projector()
        state = proj.project(session_id)
        proj.flush(state)
        return len(state.messages)

    def close(self) -> None:
        """Close a lazily owned Projector; injected instances belong to the composition root."""
        if not self._owns_projector:
            return
        close = getattr(self._projector, "close", None)
        if callable(close):
            close()
        self._projector = None

    # Label retracted (2026-10-08): live caller at session/service.py:215.
    def create_attempt(self, attempt: Attempt) -> Attempt:
        """Persist a new Attempt in pending status."""
        created_at = attempt.created_at or now_iso()
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO attempts (
                    attempt_id, session_id, parent_attempt_id, status,
                    prompt, run_dir, summary, react_trace_json, metrics_json,
                    created_at, completed_at, error, message_id, persona,
                    mode, model_override, thinking
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    attempt.attempt_id,
                    attempt.session_id,
                    attempt.parent_attempt_id,
                    attempt.status.value,
                    attempt.prompt,
                    attempt.run_dir,
                    attempt.summary,
                    json.dumps(attempt.react_trace, ensure_ascii=False) if attempt.react_trace else None,
                    json.dumps(attempt.metrics, ensure_ascii=False) if attempt.metrics else None,
                    created_at,
                    attempt.completed_at,
                    attempt.error,
                    attempt.message_id,
                    attempt.persona,
                    attempt.mode,
                    attempt.model_override,
                    attempt.thinking,
                ),
            )
            conn.commit()
        attempt.created_at = created_at
        return attempt

    def update_attempt(self, attempt: Attempt) -> None:
        """Persist changes to an existing Attempt."""
        with self._conn() as conn:
            conn.execute(
                """
                UPDATE attempts SET
                    status = ?,
                    prompt = ?,
                    run_dir = ?,
                    summary = ?,
                    react_trace_json = ?,
                    metrics_json = ?,
                    completed_at = ?,
                    error = ?,
                    message_id = ?,
                    mode = ?,
                    model_override = ?,
                    thinking = ?
                WHERE attempt_id = ?
                """,
                (
                    attempt.status.value,
                    attempt.prompt,
                    attempt.run_dir,
                    attempt.summary,
                    json.dumps(attempt.react_trace, ensure_ascii=False) if attempt.react_trace else None,
                    json.dumps(attempt.metrics, ensure_ascii=False) if attempt.metrics else None,
                    attempt.completed_at,
                    attempt.error,
                    attempt.message_id,
                    attempt.mode,
                    attempt.model_override,
                    attempt.thinking,
                    attempt.attempt_id,
                ),
            )
            conn.commit()

    def delete_attempt(self, attempt_id: str) -> None:
        """Remove an Attempt that was prepared but rejected before admission."""
        with self._conn() as conn:
            conn.execute(
                "DELETE FROM attempts WHERE attempt_id = ?",
                (attempt_id,),
            )
            conn.commit()

    def get_attempt(self, session_id: str, attempt_id: str) -> Optional[Attempt]:
        """Read an Attempt by ID."""
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM attempts WHERE session_id = ? AND attempt_id = ?",
                (session_id, attempt_id),
            ).fetchone()
            if not row:
                return None
            return _row_to_attempt(row)

    # Label retracted (2026-10-08): live caller at session/service.py:407
    # (reload-recovery path) — the label was self-referential and stale.
    def list_attempts_by_status(
        self,
        session_id: str,
        statuses: Sequence[str],
    ) -> list[Attempt]:
        """List Attempts in the given statuses, oldest first.

        Used by the reload-recovery path: the endpoint rebuilds the
        frontend streaming/queued state from the attempts table, with
        in-memory guards applied by the caller (see
        docs/archive/undated/streaming-reload-recovery.md).
        """
        if not statuses:
            return []
        placeholders = ",".join("?" * len(statuses))
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM attempts WHERE session_id = ? "
                f"AND status IN ({placeholders}) "
                "ORDER BY created_at ASC",
                (session_id, *statuses),
            ).fetchall()
            return [_row_to_attempt(r) for r in rows]


def _row_to_attempt(row: sqlite3.Row) -> Attempt:
    """Convert an attempts row to an Attempt dataclass."""
    return Attempt(
        attempt_id=row["attempt_id"],
        session_id=row["session_id"],
        parent_attempt_id=row["parent_attempt_id"],
        status=AttemptStatus(row["status"]),
        prompt=row["prompt"] or "",
        run_dir=row["run_dir"],
        summary=row["summary"],
        react_trace=json.loads(row["react_trace_json"]) if row["react_trace_json"] else [],
        created_at=row["created_at"],
        completed_at=row["completed_at"],
        error=row["error"],
        message_id=row["message_id"],
        metrics=json.loads(row["metrics_json"]) if row["metrics_json"] else None,
        persona=row["persona"] if "persona" in row.keys() else None,
        mode=row["mode"] if "mode" in row.keys() else "build",
        model_override=row["model_override"] if "model_override" in row.keys() else None,
        thinking=row["thinking"] if "thinking" in row.keys() else "auto",
    )


def _utc_now_iso() -> str:
    """兼容委托 → :func:`agentnodes.foundation.storage.sqlite.now_iso`。

    **名字与归属必须留在本模块**（不是删掉、也不是别名）：
    ``tests/test_session_kernel_migration.py`` 钉死
    ``_utc_now_iso.__module__`` 以 ``agentnodes.kernel.session`` 开头，且 L1 垫片
    ``interfaces/api/session/store.py`` 必须与本模块**同一对象**。
    实现本身已收敛到公共件 ``now_iso``（全仓只此份）。
    """
    return now_iso()


__all__ = ["SessionStore"]

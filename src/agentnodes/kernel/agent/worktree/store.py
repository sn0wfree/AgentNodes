"""lease 簿记（L3，阶段 5 批①）：**每工作区**独立 SQLite。

落点：``<workspace>/.agentnodes/worktrees/leases.db``（设计 §3.8）。为什么是
**独立库**、不并进 ``changesets.db``：

- lease 是「跨工具、跨线程创建」的那一类（acquire 在并行组里跑），写入边界
  与「一次工具调用建一个变更集」不同；
- 变更集库按份数/字节裁剪，lease 按 TTL 回收 —— 语义不同，混用会让两种裁剪
  互相干扰；
- R-06 裁决：四份 schema helper 不统一，新增表就新增库。

**并发**：连接一律 autocommit（``isolation_level=None``）+ 显式 ``BEGIN
IMMEDIATE``。原因：deferred 事务「先读后写」在并发下会升级锁失败并当场
``database is locked``（sqlite3 的 busy 重试救不了锁升级）。acquire 侧另有
进程内 git 锁串行化，两层保护各管一段。
"""
from __future__ import annotations

import logging
import os
import sqlite3
import threading
import time
from contextlib import closing, contextmanager
from dataclasses import replace
from pathlib import Path
from typing import Iterator, Optional

from agentnodes.foundation.config.paths import DEFAULT_PROFILE, PROFILES
from agentnodes.kernel.agent.worktree.lease import (
    LEASE_REMOVED,
    LEASE_STATUSES,
    LIVE_STATUSES,
    LeaseRecord,
    LeaseStateError,
    require_transition,
)

logger = logging.getLogger(__name__)

#: 工作区内的目录段（与 ``changesets`` / ``edit-backups`` 同级；``.agentnodes``
#: 整体已被 ``.gitignore`` 忽略，故 lease 目录不进 ``git status``（设计 §3.8）。
WORKTREE_DIR = "worktrees"
LEASE_DB_NAME = "leases.db"
SCHEMA_VERSION = 1

_SCHEMA_STATEMENTS: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS leases (
        lease_id      TEXT PRIMARY KEY,
        path          TEXT NOT NULL,
        workspace     TEXT NOT NULL,
        base_commit   TEXT NOT NULL DEFAULT '',
        head_at_create TEXT NOT NULL DEFAULT '',
        session_id    TEXT,
        agent_id      TEXT,
        tool_call_id  TEXT,
        label         TEXT NOT NULL DEFAULT '',
        status        TEXT NOT NULL,
        error         TEXT,
        created_at    REAL NOT NULL,
        updated_at    REAL NOT NULL,
        last_seen_at  REAL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_leases_status ON leases(status, updated_at)",
    "CREATE INDEX IF NOT EXISTS idx_leases_session ON leases(session_id, status)",
)

_COLUMNS = (
    "lease_id, path, workspace, base_commit, head_at_create, session_id, "
    "agent_id, tool_call_id, label, status, error, created_at, updated_at, last_seen_at"
)

#: ``update` 的「不改这一列」哨兵（``None`` 是合法值：清空 error）。
_UNSET: object = object()


#: 每库一把进程内锁（键 = 归一化绝对路径）。
#:
#: **为什么需要它**（阶段 5 批② 实测）：``_connect()`` 每次都会执行
#: ``PRAGMA journal_mode = WAL``，而这条语句在另一个连接持有事务时会**立刻**
#: 返回 SQLITE_BUSY —— ``busy_timeout`` 对「改日志模式」不生效（批① 的 8 线程
#: 用例是共享同一个连接序列化之后才过的，没覆盖「各自 new 连接」的形态）。
#: 并行委派组正是「多线程各自建 WorktreeCoordinator」⇒ 实测报
#: ``subagent lease acquire failed: database is locked``。
#:
#: 设计 §1.4-2（不拆多进程）⇒ 进程内锁就是完整解；跨进程不在本设计范围。
_DB_LOCKS: dict[str, threading.RLock] = {}
_DB_LOCKS_GUARD = threading.Lock()


def _db_lock(db_path: Path) -> threading.RLock:
    """取某个簿记库的进程内锁（懒建，RLock：一个操作内可能重入）。"""
    key = os.path.normcase(os.path.abspath(str(db_path)))
    with _DB_LOCKS_GUARD:
        lock = _DB_LOCKS.get(key)
        if lock is None:
            lock = threading.RLock()
            _DB_LOCKS[key] = lock
        return lock


def worktree_root(workspace: Path | str) -> Path:
    """lease 根目录：``<workspace>/<profile home>/worktrees``（R-005：目录名取 PROFILES）。"""
    home = PROFILES[DEFAULT_PROFILE].home_dir_name
    return Path(workspace) / home / WORKTREE_DIR


def lease_db_path(workspace: Path | str) -> Path:
    """簿记库路径（与 lease 目录同根，设计 §3.8）。"""
    return worktree_root(workspace) / LEASE_DB_NAME


class LeaseStore:
    """工作区级 lease 簿记（打开即建表，幂等）。"""

    def __init__(self, workspace: Path | str) -> None:
        self._workspace = Path(workspace)

    @property
    def workspace(self) -> Path:
        return self._workspace

    @property
    def db_path(self) -> Path:
        return lease_db_path(self._workspace)

    # ── 连接 / schema ───────────────────────────────────────────────
    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.db_path, timeout=30, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout = 30000")
        # WAL：读不挡写（reconcile 读列表时 acquire 仍可写）。
        conn.execute("PRAGMA journal_mode = WAL")
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        for statement in _SCHEMA_STATEMENTS:
            conn.execute(statement)
        if version < SCHEMA_VERSION:
            conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        return conn

    @contextmanager
    def _session(self) -> Iterator[sqlite3.Connection]:
        """一次「连上 → 用完就关」，全程持有本库的进程内锁。

        锁覆盖**整段**（建连 + 建表 + 事务），而不只是建连：WAL 模式切换要求
        短暂独占，若另一线程此时正持事务，PRAGMA 会立刻 BUSY（见 _db_lock 注释）。
        """
        with _db_lock(self.db_path):
            with closing(self._connect()) as conn:
                yield conn

    # ── 写 ─────────────────────────────────────────────────────────
    def create(self, record: LeaseRecord) -> LeaseRecord:
        """插入一行（id 重复即抛 :class:`LeaseStateError`）。"""
        stamp = time.time()
        stored = replace(
            record,
            created_at=record.created_at or stamp,
            updated_at=record.updated_at or stamp,
        )
        with self._session() as conn:
            try:
                conn.execute(
                    f"INSERT INTO leases ({_COLUMNS}) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        stored.lease_id,
                        stored.path,
                        stored.workspace,
                        stored.base_commit,
                        stored.head_at_create,
                        stored.session_id,
                        stored.agent_id,
                        stored.tool_call_id,
                        stored.label,
                        stored.status,
                        stored.error,
                        stored.created_at,
                        stored.updated_at,
                        stored.last_seen_at,
                    ),
                )
            except sqlite3.IntegrityError as exc:
                raise LeaseStateError(f"lease id 已存在: {stored.lease_id}") from exc
        return stored

    def update(
        self,
        lease_id: str,
        *,
        status: str | None = None,
        error: object = _UNSET,
        last_seen_at: object = _UNSET,
        now: float | None = None,
    ) -> LeaseRecord:
        """改状态（校验迁移）/ 记错 / 记活体时间；返回改后的记录。"""
        stamp = time.time() if now is None else float(now)
        with self._session() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                row = conn.execute(
                    "SELECT * FROM leases WHERE lease_id = ?", (lease_id,)
                ).fetchone()
                if row is None:
                    raise LeaseStateError(f"lease 不存在: {lease_id}")
                current = _row_to_record(row)
                if status is not None and status != current.status:
                    require_transition(current.status, status)
                fields = ["updated_at = ?"]
                params: list[object] = [stamp]
                if status is not None:
                    fields.append("status = ?")
                    params.append(status)
                if error is not _UNSET:
                    fields.append("error = ?")
                    params.append(None if error is None else str(error))
                if last_seen_at is not _UNSET:
                    fields.append("last_seen_at = ?")
                    params.append(last_seen_at)
                params.append(lease_id)
                conn.execute(
                    f"UPDATE leases SET {', '.join(fields)} WHERE lease_id = ?",
                    tuple(params),
                )
            except BaseException:
                conn.execute("ROLLBACK")
                raise
            else:
                conn.execute("COMMIT")
        updated = self.get(lease_id)
        assert updated is not None  # 事务内已确认存在
        return updated

    def touch(self, lease_id: str, *, now: float | None = None) -> LeaseRecord:
        """记一次「活体」时间（批② 长任务心跳；TTL 清扫据此判断是否真死了）。"""
        stamp = time.time() if now is None else float(now)
        return self.update(lease_id, last_seen_at=stamp, now=stamp)

    def delete(self, lease_id: str) -> bool:
        """物理删一行（只给测试与人工排障用；回收请走状态机）。"""
        with self._session() as conn:
            cursor = conn.execute("DELETE FROM leases WHERE lease_id = ?", (lease_id,))
            return cursor.rowcount > 0

    def clear(self) -> None:
        """清空本工作区的簿记（测试辅助）。"""
        with self._session() as conn:
            conn.execute("DELETE FROM leases")

    # ── 读 ─────────────────────────────────────────────────────────
    def get(self, lease_id: str) -> Optional[LeaseRecord]:
        """按 id 取一行（不存在返回 None）。"""
        with self._session() as conn:
            row = conn.execute(
                "SELECT * FROM leases WHERE lease_id = ?", (lease_id,)
            ).fetchone()
        return None if row is None else _row_to_record(row)

    def list_all(self) -> list[LeaseRecord]:
        """全部记录（按创建时间升序：老的先回收）。"""
        with self._session() as conn:
            rows = conn.execute(
                "SELECT * FROM leases ORDER BY created_at ASC, lease_id ASC"
            ).fetchall()
        return [_row_to_record(row) for row in rows]

    def list_by_status(self, *statuses: str) -> list[LeaseRecord]:
        """按状态过滤（未知状态名直接抛，避免静默查不到）。"""
        marks = tuple(statuses)
        unknown = [mark for mark in marks if mark not in LEASE_STATUSES]
        if unknown:
            raise LeaseStateError(f"未知 lease 状态: {unknown}")
        if not marks:
            return []
        placeholders = ", ".join("?" * len(marks))
        with self._session() as conn:
            rows = conn.execute(
                f"SELECT * FROM leases WHERE status IN ({placeholders}) "
                "ORDER BY created_at ASC, lease_id ASC",
                marks,
            ).fetchall()
        return [_row_to_record(row) for row in rows]

    def count_live(self) -> int:
        """未收尾的 lease 数（占并发额；见 lease.LIVE_STATUSES）。"""
        marks = tuple(sorted(LIVE_STATUSES))
        placeholders = ", ".join("?" * len(marks))
        with self._session() as conn:
            row = conn.execute(
                f"SELECT COUNT(*) AS n FROM leases WHERE status IN ({placeholders})",
                marks,
            ).fetchone()
        return int(row["n"]) if row else 0

    def list_removed(self) -> list[LeaseRecord]:
        """已回收的记录（排障 / 对账报告用）。"""
        return self.list_by_status(LEASE_REMOVED)


def _row_to_record(row: sqlite3.Row) -> LeaseRecord:
    return LeaseRecord(
        lease_id=row["lease_id"],
        path=row["path"],
        workspace=row["workspace"],
        status=row["status"],
        base_commit=row["base_commit"] or "",
        head_at_create=row["head_at_create"] or "",
        session_id=row["session_id"],
        agent_id=row["agent_id"],
        tool_call_id=row["tool_call_id"],
        label=row["label"] or "",
        error=row["error"],
        created_at=float(row["created_at"] or 0.0),
        updated_at=float(row["updated_at"] or 0.0),
        last_seen_at=None if row["last_seen_at"] is None else float(row["last_seen_at"]),
    )


def read_lease(workspace: Path | str, lease_id: str) -> Optional[LeaseRecord]:
    """门面：读一行 lease（一行委托，供只读排查用）。"""
    return LeaseStore(workspace).get(lease_id)



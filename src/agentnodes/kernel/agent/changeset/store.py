"""变更集存储（L3）：**每工作区**独立 SQLite 文件。

落点：``<workspace>/.agentnodes/changesets/changesets.db``（设计 §3.4）。
为什么不进别处：

- **不进 ``event_log``**：事件是瞬时投影，审批状态机**不可重放重建**；
- **不进 ``kernel/session/db.py``**：那是会话域（每用户库），变更集是每工作区；
- 与 ``edit_backups`` 同生命周期 ⇒ 天然随工作区走、跨会话可见。

体量护栏照抄 ``edit_backups`` 的成熟范式：份数 / 逻辑字节上限是常量，TTL 走
``EnvConfig``（R-002：环境变量只经 settings 读）。
"""
from __future__ import annotations

import logging
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from typing import Iterable, Optional

from agentnodes.foundation.config.paths import DEFAULT_PROFILE, PROFILES
from agentnodes.foundation.config.settings import EnvConfig
from agentnodes.kernel.agent.changeset.model import ChangeSet, FileChange

logger = logging.getLogger(__name__)

#: 工作区内的目录段（与 edit-backups 同级；.agentnodes 在工具 hard-deny 区，
#: 本模块是工具内部系统行为，属受控内部写）。
CHANGESET_DIR = "changesets"
CHANGESET_DB = "changesets.db"
SCHEMA_VERSION = 1
#: 每工作区保留的变更集份数上限。
MAX_CHANGE_SETS_PER_WORKSPACE = 100
#: 内容 + diff 的逻辑字节上限（不是 SQLite 文件大小——页复用会让文件偏大）。
MAX_TOTAL_BYTES = 64 * 1024 * 1024
#: 默认保留天数（0 = 不按时间清理）。
DEFAULT_TTL_DAYS = 30

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS change_sets (
    set_id        TEXT PRIMARY KEY,
    workspace_id  TEXT NOT NULL,
    session_id    TEXT,
    attempt_id    TEXT,
    tool_call_id  TEXT,
    source        TEXT NOT NULL,
    status        TEXT NOT NULL,
    created_at    REAL NOT NULL,
    updated_at    REAL NOT NULL,
    summary_json  TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_change_sets_ws
    ON change_sets(workspace_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_change_sets_session
    ON change_sets(session_id, created_at DESC);

CREATE TABLE IF NOT EXISTS change_files (
    set_id            TEXT NOT NULL,
    path              TEXT NOT NULL,
    op                TEXT NOT NULL,
    status            TEXT NOT NULL DEFAULT 'pending',
    before_hash       TEXT,
    after_hash        TEXT,
    before_content    TEXT,
    after_content     TEXT,
    diff_text         TEXT,
    backup_version_id TEXT,
    comment           TEXT,
    error             TEXT,
    PRIMARY KEY (set_id, path),
    FOREIGN KEY (set_id) REFERENCES change_sets(set_id) ON DELETE CASCADE
);
"""

_SET_COLUMNS = (
    "set_id, workspace_id, session_id, attempt_id, tool_call_id, source, "
    "status, created_at, updated_at, summary_json"
)
_FILE_COLUMNS = (
    "set_id, path, op, status, before_hash, after_hash, before_content, "
    "after_content, diff_text, backup_version_id, comment, error"
)


def changeset_root(workspace: Path | str) -> Path:
    """变更集根目录：``<workspace>/<profile home>/changesets``（R-005：目录名取 PROFILES）。"""
    home = PROFILES[DEFAULT_PROFILE].home_dir_name
    return Path(workspace) / home / CHANGESET_DIR


def changeset_db_path(workspace: Path | str) -> Path:
    return changeset_root(workspace) / CHANGESET_DB


class ChangeSetStore:
    """工作区级变更集库（打开即建表，幂等）。"""

    def __init__(self, workspace: Path | str) -> None:
        self._workspace = Path(workspace)

    @property
    def workspace(self) -> Path:
        return self._workspace

    @property
    def db_path(self) -> Path:
        return changeset_db_path(self._workspace)

    # ── 连接 / schema ───────────────────────────────────────────────
    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.db_path, timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        conn.executescript(_SCHEMA_SQL)
        if version < SCHEMA_VERSION:
            conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        conn.commit()
        return conn

    # ── 写 ─────────────────────────────────────────────────────────
    def create(self, change_set: ChangeSet) -> ChangeSet:
        """写入一个变更集（含逐文件条目），随后裁剪体量。"""
        created = float(change_set.created_at or time.time())
        updated = float(change_set.updated_at or created)
        now_set = ChangeSet(
            set_id=change_set.set_id,
            workspace_id=change_set.workspace_id,
            source=change_set.source,
            status=change_set.status,
            created_at=created,
            changes=change_set.changes,
            session_id=change_set.session_id,
            attempt_id=change_set.attempt_id,
            tool_call_id=change_set.tool_call_id,
            updated_at=updated,
        )
        with closing(self._connect()) as conn, conn:
            conn.execute(
                f"INSERT INTO change_sets ({_SET_COLUMNS}) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, '{}')",
                (
                    now_set.set_id,
                    now_set.workspace_id,
                    now_set.session_id,
                    now_set.attempt_id,
                    now_set.tool_call_id,
                    now_set.source,
                    now_set.status,
                    now_set.created_at,
                    now_set.updated_at,
                ),
            )
            conn.executemany(
                f"INSERT INTO change_files ({_FILE_COLUMNS}) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    (
                        now_set.set_id,
                        change.path,
                        change.op,
                        change.status,
                        change.before_hash,
                        change.after_hash,
                        change.before_content,
                        change.after_content,
                        change.diff_text,
                        change.backup_version_id,
                        change.comment,
                        change.error,
                    )
                    for change in now_set.changes
                ],
            )
        self.prune()
        return now_set

    def set_status(self, set_id: str, status: str) -> None:
        """更新变更集状态（``updated_at`` 随之刷新）。"""
        with closing(self._connect()) as conn, conn:
            conn.execute(
                "UPDATE change_sets SET status = ?, updated_at = ? WHERE set_id = ?",
                (status, time.time(), set_id),
            )

    def set_file_status(
        self,
        set_id: str,
        path: str,
        status: str,
        *,
        backup_version_id: Optional[str] = None,
        error: Optional[str] = None,
    ) -> None:
        """更新单文件状态（``None`` 字段不覆盖既有值）。"""
        fields = ["status = ?"]
        params: list[object] = [status]
        if backup_version_id is not None:
            fields.append("backup_version_id = ?")
            params.append(backup_version_id)
        if error is not None:
            fields.append("error = ?")
            params.append(error)
        params.extend([set_id, path])
        with closing(self._connect()) as conn, conn:
            conn.execute(
                f"UPDATE change_files SET {', '.join(fields)} "
                "WHERE set_id = ? AND path = ?",
                tuple(params),
            )
            conn.execute(
                "UPDATE change_sets SET updated_at = ? WHERE set_id = ?",
                (time.time(), set_id),
            )

    # ── 读 ─────────────────────────────────────────────────────────
    def get(self, set_id: str) -> Optional[ChangeSet]:
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT * FROM change_sets WHERE set_id = ?", (set_id,)
            ).fetchone()
            if row is None:
                return None
            files = conn.execute(
                "SELECT * FROM change_files WHERE set_id = ? ORDER BY path",
                (set_id,),
            ).fetchall()
        return _row_to_change_set(row, files)

    def list_recent(self, limit: int = 20) -> list[ChangeSet]:
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT * FROM change_sets ORDER BY created_at DESC LIMIT ?",
                (max(0, int(limit)),),
            ).fetchall()
            out = []
            for row in rows:
                files = conn.execute(
                    "SELECT * FROM change_files WHERE set_id = ? ORDER BY path",
                    (row["set_id"],),
                ).fetchall()
                out.append(_row_to_change_set(row, files))
        return out

    # ── 裁剪 ───────────────────────────────────────────────────────
    def prune(
        self,
        *,
        ttl_days: Optional[int] = None,
        max_sets: int = MAX_CHANGE_SETS_PER_WORKSPACE,
    ) -> int:
        """惰性裁剪：过期 → 超份数 → 超逻辑字节。返回删除的份数。"""
        if ttl_days is None:
            ttl_days = EnvConfig.current().get_int("AGENTNODES_CHANGESET_TTL_DAYS")
        if ttl_days < 0:
            raise OSError("AGENTNODES_CHANGESET_TTL_DAYS must be non-negative")
        with closing(self._connect()) as conn, conn:
            rows = conn.execute(
                "SELECT set_id, created_at FROM change_sets ORDER BY created_at DESC"
            ).fetchall()
            now = time.time()
            drop: list[str] = []
            if ttl_days > 0:
                cutoff = ttl_days * 86400
                drop.extend(
                    row["set_id"] for row in rows
                    if (now - float(row["created_at"])) > cutoff
                )
            kept = [row["set_id"] for row in rows if row["set_id"] not in drop]
            drop.extend(kept[max_sets:])
            kept = [sid for sid in kept if sid not in drop]
            drop.extend(self._over_budget_ids(conn, list(reversed(kept))))
            return self._delete_ids(conn, drop)

    @staticmethod
    def _over_budget_ids(conn: sqlite3.Connection, oldest_first: Iterable[str]) -> list[str]:
        """``oldest_first`` 里按顺序删到逻辑字节不超上限（至少保留最新一条）。"""
        total = _logical_bytes(conn)
        if total <= MAX_TOTAL_BYTES:
            return []
        ids = list(oldest_first)
        drop: list[str] = []
        for set_id in ids[:-1]:
            if total <= MAX_TOTAL_BYTES:
                break
            total -= _logical_bytes(conn, set_id)
            drop.append(set_id)
        return drop

    @staticmethod
    def _delete_ids(conn: sqlite3.Connection, set_ids: Iterable[str]) -> int:
        unique = list(dict.fromkeys(sid for sid in set_ids if sid))
        if not unique:
            return 0
        conn.executemany("DELETE FROM change_sets WHERE set_id = ?", [(sid,) for sid in unique])
        return len(unique)

    def clear(self) -> None:
        """清空本工作区的变更集（测试辅助）。"""
        with closing(self._connect()) as conn, conn:
            conn.execute("DELETE FROM change_sets")


def _logical_bytes(conn: sqlite3.Connection, set_id: Optional[str] = None) -> int:
    sql = (
        "SELECT COALESCE(SUM(LENGTH(COALESCE(before_content, '')) "
        "+ LENGTH(COALESCE(after_content, '')) + LENGTH(COALESCE(diff_text, ''))), 0) "
        "FROM change_files"
    )
    params: tuple[object, ...] = ()
    if set_id is not None:
        sql += " WHERE set_id = ?"
        params = (set_id,)
    return int(conn.execute(sql, params).fetchone()[0] or 0)


def _row_to_change_set(row: sqlite3.Row, files: Iterable[sqlite3.Row]) -> ChangeSet:
    changes = tuple(
        FileChange(
            path=file_row["path"],
            op=file_row["op"],
            before_hash=file_row["before_hash"],
            after_hash=file_row["after_hash"],
            before_content=file_row["before_content"],
            after_content=file_row["after_content"],
            diff_text=file_row["diff_text"],
            backup_version_id=file_row["backup_version_id"],
            status=file_row["status"],
            error=file_row["error"],
            comment=file_row["comment"],
        )
        for file_row in files
    )
    return ChangeSet(
        set_id=row["set_id"],
        workspace_id=row["workspace_id"],
        source=row["source"],
        status=row["status"],
        created_at=float(row["created_at"]),
        changes=changes,
        session_id=row["session_id"],
        attempt_id=row["attempt_id"],
        tool_call_id=row["tool_call_id"],
        updated_at=float(row["updated_at"]),
    )


def read_change_set(workspace: Path | str, set_id: str) -> Optional[ChangeSet]:
    """门面：读一个变更集（一行委托）。"""
    return ChangeSetStore(workspace).get(set_id)

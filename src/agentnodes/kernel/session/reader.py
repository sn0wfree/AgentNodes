"""Read-only session browsing for non-web channels (B4 D5).

**改名（2026-11-16 批次 C2'）**：``unified`` → ``reader``（方案 §3.2——
「unified」无信息量；本模块的职责就是**只读浏览**，web 通道不走这里）。

**D1（2026-11-16）**：连接获取从裸 ``sqlite3.connect`` 改为共享的
``db._get_db_at``——四通道从此共用同一套连接生命周期（WAL / busy_timeout /
schema ensure / 线程内复用），不再每次调用开新句柄。两个不变式：

1. **exists() 前置守卫保留**——查询一个不存在的库必须返回空而不**创建**
   空库文件（``_get_db_at`` 会经 ``_ensure_schema`` 建库，所以守卫必须在
   取连接之前）；
2. **共享连接不再 close**——句柄由 db 层的线程缓存持有（tests 由 conftest
   的 ``_close_session_services`` 统一回收）。显式 ``db_path`` 参数继续有效
   （测试传 tmp 路径依赖它），这正是走 ``_get_db_at(path)`` 而非 ``_get_db()``
   的原因。

Why this exists: five consumers need "list sessions" — CLI ``session list``,
REPL ``/history``, TUI resume, MCP ``list_sessions``, and the admin views.
B4's investigation found no reusable function among them:

- ``api.routers.web_session.list_sessions`` is a FastAPI endpoint bound to a
  ``Request`` (ownership + DI), not callable from a CLI.
- ``PlatformStore.list_sessions`` only works in per-session-directory mode
  (it raises in single-DB mode).
- ``core.session.db.SessionDB.list_sessions`` reads the *legacy* database
  that B4 retires.

So this is the one function the less-is-more rule permits: a single 5-line
query shared by all of them, pointed at the unified DB (the same file
``resolve_session_db_path`` resolves for everything else).
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


def list_sessions(
    db_path: Path | None = None,
    *,
    limit: int = 50,
) -> list[dict[str, Any]]:
    """Return recent sessions from the unified database, newest first.

    Returns plain dicts (``id``, ``title``, ``updated_at``, ``created_at``)
    rather than a dataclass: the consumers disagree on shape and a dataclass
    would only be re-adapted by each of them.
    """
    from agentnodes.kernel.session.db import _get_db_at

    path = _resolve(db_path)
    if not path.exists():
        return []
    conn = _get_db_at(path)
    rows = conn.execute(
        "SELECT id, title, created_at, updated_at FROM sessions "
        "WHERE archived = 0 "
        "ORDER BY updated_at DESC LIMIT ?",
        (max(1, int(limit)),),
    ).fetchall()
    return [
        {
            "id": r[0],
            "title": r[1],
            "created_at": r[2],
            "updated_at": r[3],
        }
        for r in rows
    ]


def get_session(session_id: str, db_path: Path | None = None) -> dict[str, Any] | None:
    """Return one session row as a dict, or None (B4 Step 3).

    Replaces ``SessionDB.get_session`` for the CLI/TUI resume paths. Those
    consumers used to read ``session.metadata_json`` / ``session.session_id``
    -- attributes the legacy dataclass never had, so they raised
    AttributeError or silently got None. Reading the unified table directly
    returns the columns that actually exist.
    """
    from agentnodes.kernel.session.db import _get_db_at

    path = _resolve(db_path)
    if not path.exists():
        return None
    conn = _get_db_at(path)
    row = conn.execute(
        "SELECT id, user_id, title, created_at, updated_at, starred, "
        "tags_json, message_count, archived FROM sessions WHERE id = ?",
        (session_id,),
    ).fetchone()
    if row is None:
        return None
    return {
        "id": row[0],
        "user_id": row[1],
        "title": row[2],
        "created_at": row[3],
        "updated_at": row[4],
        "starred": bool(row[5]),
        "tags_json": row[6],
        "message_count": row[7],
        "archived": bool(row[8]),
    }


def get_messages(
    session_id: str,
    *,
    limit: int = 50,
    db_path: Path | None = None,
) -> list[dict[str, Any]]:
    """Return a session's messages, oldest first (B4 Step 3).

    ``created_at`` (not the legacy ``timestamp``) is the column that exists.
    """
    from agentnodes.kernel.session.db import _get_db_at

    path = _resolve(db_path)
    if not path.exists():
        return []
    conn = _get_db_at(path)
    rows = conn.execute(
        "SELECT id, role, content, created_at, message_type, metadata_json "
        "FROM messages WHERE session_id = ? "
        "ORDER BY seq, created_at LIMIT ?",
        (session_id, max(1, int(limit))),
    ).fetchall()
    return [
        {
            "id": r[0],
            "role": r[1],
            "content": r[2],
            "created_at": r[3],
            "message_type": r[4],
            "metadata_json": r[5],
        }
        for r in rows
    ]


def search_messages(
    query: str,
    *,
    limit: int = 20,
    db_path: Path | None = None,
) -> list[dict[str, Any]]:
    """LIKE search across all sessions (B4 Step 3).

    Replaces ``SessionDB.search_messages`` (legacy FTS5 index). The current
    web search endpoint already uses LIKE (search was moved off trigram FTS
    because of tokenizer behaviour), so this matches the live semantics
    instead of re-introducing a second index.
    """
    from agentnodes.kernel.session.db import _get_db_at

    path = _resolve(db_path)
    if not path.exists() or not query.strip():
        return []
    conn = _get_db_at(path)
    rows = conn.execute(
        "SELECT m.id, m.session_id, m.role, m.content, m.created_at FROM messages m "
        "JOIN sessions s ON s.id = m.session_id "
        "WHERE s.archived = 0 AND m.content LIKE ? "
        "ORDER BY m.created_at DESC LIMIT ?",
        (f"%{query}%", max(1, int(limit))),
    ).fetchall()
    return [
        {
            "id": r[0],
            "session_id": r[1],
            "role": r[2],
            "content": r[3],
            "created_at": r[4],
        }
        for r in rows
    ]


def delete_session(session_id: str, db_path: Path | None = None) -> bool:
    """Soft-delete a session (mark ``archived=1``) — unified with web (E1).

    Returns True when the session row existed, False otherwise.

    **2026-11-16 批次 E1**：语义从**硬删**改为**软删**，与 web
    ``DELETE /session/{id}`` 一致（方案 §3.5 / D2 债的解决）。消息与
    event_log 保留：投影器/SSE 依赖它们继续可用，``GET`` 仍可读；
    ``list_sessions`` / ``search_messages`` 过滤 ``archived=0``，
    被删会话从列表与搜索中消失。

    真·硬删（连行带消息）CLI 另设显式 ``--purge``（E2，未实施）。

    **不要与 ``memory_manager.SQLiteStore.delete_session`` 混淆**——那是
    ``/clear`` 的后端路径（清消息**保锚行**，D7 修复），语义不同、用途不同。
    """
    from agentnodes.kernel.session.db import _get_db_at

    path = _resolve(db_path)
    if not path.exists():
        return False
    conn = _get_db_at(path)
    # rowcount 在 SQLite 里计 WHERE 匹配行（值未变也计）⇒ >0 ⟺ 行存在。
    # 重复删除幂等返回 True（会话确实处于已删状态）。
    cur = conn.execute(
        "UPDATE sessions SET archived = 1 WHERE id = ?", (session_id,),
    )
    conn.commit()
    existed = cur.rowcount > 0
    if existed:
        # 会话删除即删该会话的工具结果落盘目录（best-effort，失败不阻断软删）。
        try:
            from agentnodes.kernel.agent.compact.overflow import (
                delete_session_tool_results,
            )

            delete_session_tool_results(session_id)
        except Exception:  # noqa: BLE001  组件导入/清理失败不阻断软删
            logger.debug("session tool-results cleanup failed", exc_info=True)
    return existed


def _resolve(db_path: Path | None) -> Path:
    from agentnodes.kernel.session.state.memory_manager import resolve_session_db_path

    return Path(db_path) if db_path is not None else resolve_session_db_path()


__all__ = [
    "delete_session",
    "get_messages",
    "get_session",
    "list_sessions",
    "search_messages",
]

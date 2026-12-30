"""B4 D5: the one shared session-listing helper.

Contract: docs/archive/2026-10/stage-c1-b4-dataplane-design-20261028.md §4.2 (item #3)

Five consumers need "list sessions" and none could reuse an existing
function: the FastAPI endpoint is Request-bound, PlatformStore's variant
raises in single-DB mode, and the legacy SessionDB reads the retired stack.
This is the one function the less-is-more rule permits -- so it gets tests.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

from agentnodes.kernel.session.reader import list_sessions


def _make_db(path: Path, rows: list[tuple]) -> None:
    from agentnodes.interfaces.api.session.web_session_db import _ensure_schema

    conn = sqlite3.connect(str(path))
    _ensure_schema(conn)
    for sid, title, created, updated in rows:
        conn.execute(
            "INSERT INTO sessions (id, user_id, title, created_at, updated_at) "
            "VALUES (?, 'u', ?, ?, ?)",
            (sid, title, created, updated),
        )
    conn.commit()
    conn.close()


def test_returns_newest_first(tmp_path: Path):
    db = tmp_path / "s.db"
    _make_db(db, [
        ("s1", "old", 1.0, 10.0),
        ("s2", "new", 2.0, 20.0),
        ("s3", "mid", 3.0, 15.0),
    ])
    out = list_sessions(db)
    assert [r["id"] for r in out] == ["s2", "s3", "s1"]


def test_limit_is_applied(tmp_path: Path):
    db = tmp_path / "s.db"
    _make_db(db, [(f"s{i}", f"t{i}", float(i), float(i)) for i in range(10)])
    assert len(list_sessions(db, limit=3)) == 3


def test_shape_is_plain_dicts(tmp_path: Path):
    db = tmp_path / "s.db"
    _make_db(db, [("s1", "t", 1.0, 2.0)])
    row = list_sessions(db)[0]
    assert set(row) == {"id", "title", "created_at", "updated_at"}


def test_missing_db_returns_empty(tmp_path: Path):
    """A fresh install has no DB yet -- callers must not crash."""
    assert list_sessions(tmp_path / "nope.db") == []


def test_limit_is_floored_at_one(tmp_path: Path):
    db = tmp_path / "s.db"
    _make_db(db, [("s1", "t", 1.0, 2.0)])
    assert len(list_sessions(db, limit=0)) == 1


# ── B4 Step 3: the other readers migrated off the legacy stack ──


def _seed_with_messages(path: Path) -> None:
    import sqlite3

    from agentnodes.interfaces.api.session.web_session_db import _ensure_schema

    conn = sqlite3.connect(str(path))
    _ensure_schema(conn)
    conn.execute(
        "INSERT INTO sessions (id, user_id, title, created_at, updated_at) "
        "VALUES ('s1', 'u', 'Research', 1.0, 2.0)",
    )
    for i, (role, content) in enumerate([
        ("user", "hello momentum"), ("assistant", "reply about momentum"),
        ("user", "other"),
    ]):
        conn.execute(
            "INSERT INTO messages (id, session_id, role, content, created_at, seq, message_type) "
            "VALUES (?, 's1', ?, ?, ?, ?, ?)",
            (f"m{i}", role, content, 10.0 + i, i + 1, "user" if role == "user" else "assistant"),
        )
    conn.commit()
    conn.close()


def test_get_session_returns_real_columns(tmp_path: Path):
    """The legacy dataclass had no session_id/title/workspace; this does."""
    from agentnodes.kernel.session.reader import get_session

    db = tmp_path / "s.db"
    _seed_with_messages(db)
    row = get_session("s1", db)
    assert row["id"] == "s1"
    assert row["title"] == "Research"
    assert "updated_at" in row


def test_get_session_missing_returns_none(tmp_path: Path):
    from agentnodes.kernel.session.reader import get_session

    db = tmp_path / "s.db"
    _seed_with_messages(db)
    assert get_session("nope", db) is None


def test_get_messages_uses_created_at(tmp_path: Path):
    """The legacy field was `timestamp`; the unified column is created_at."""
    from agentnodes.kernel.session.reader import get_messages

    db = tmp_path / "s.db"
    _seed_with_messages(db)
    msgs = get_messages("s1", db_path=db)
    assert len(msgs) == 3
    assert msgs[0]["role"] == "user"
    assert "created_at" in msgs[0]
    assert "timestamp" not in msgs[0]


def test_get_messages_ordered_by_seq(tmp_path: Path):
    from agentnodes.kernel.session.reader import get_messages

    db = tmp_path / "s.db"
    _seed_with_messages(db)
    contents = [m["content"] for m in get_messages("s1", db_path=db)]
    assert contents == ["hello momentum", "reply about momentum", "other"]


def test_search_messages_like(tmp_path: Path):
    from agentnodes.kernel.session.reader import search_messages

    db = tmp_path / "s.db"
    _seed_with_messages(db)
    hits = search_messages("momentum", db_path=db)
    assert len(hits) == 2
    assert all("momentum" in h["content"] for h in hits)


def test_search_messages_blank_query_returns_empty(tmp_path: Path):
    from agentnodes.kernel.session.reader import search_messages

    db = tmp_path / "s.db"
    _seed_with_messages(db)
    assert search_messages("   ", db_path=db) == []


def test_delete_session_archives_row_e1(tmp_path: Path):
    """E1：CLI 删除 = 软删（archived=1），与 web DELETE 对齐（D2 债解决）。

    旧断言是硬删（行+消息消失）；改软删后：
    - get_session 仍返回该行（archived=True）——数据可读
    - get_messages 仍可读——投影器/SSE 依赖消息与 event_log 继续可用
    - list_sessions 不再含它（archived=0 过滤）
    - search_messages 不再命中（JOIN 过滤 archived）
    - 重复删除幂等返回 True；不存在返回 False
    """
    from agentnodes.kernel.session.reader import (
        delete_session,
        get_messages,
        get_session,
        list_sessions,
        search_messages,
    )

    db = tmp_path / "s.db"
    _seed_with_messages(db)
    assert delete_session("s1", db) is True
    row = get_session("s1", db)
    assert row is not None, "软删后 GET 仍可读（web 语义）"
    assert row["archived"] is True
    assert len(get_messages("s1", db_path=db)) == 3, "消息保留（投影/SSE 依赖）"
    assert all(r["id"] != "s1" for r in list_sessions(db)), "列表过滤 archived"
    assert search_messages("momentum", db_path=db) == [], "搜索过滤 archived"

    # 幂等：重复删除仍 True（行存在）；不存在 False
    assert delete_session("s1", db) is True
    assert delete_session("nope", db) is False


def test_delete_session_removes_spilled_tool_results(tmp_path: Path, monkeypatch):
    """会话删除即删该会话落盘目录（其他会话目录不受影响）。"""
    import agentnodes.kernel.agent.compact.overflow as ov
    from agentnodes.kernel.session.reader import delete_session

    root = tmp_path / "tool-results"
    monkeypatch.setattr(ov, "tool_results_root", lambda: root)
    db = tmp_path / "s.db"
    _seed_with_messages(db)
    s1_dir = ov.default_spill_dir("s1")
    s2_dir = ov.default_spill_dir("s2")
    s1_dir.mkdir(parents=True)
    s2_dir.mkdir(parents=True)
    (s1_dir / "c1-0123456789abcdef.txt").write_text("x", encoding="utf-8")
    (s2_dir / "c2-0123456789abcdef.txt").write_text("y", encoding="utf-8")

    assert delete_session("s1", db) is True
    assert not s1_dir.exists(), "会话删除应删该会话落盘目录"
    assert s2_dir.exists(), "其他会话落盘目录不应被删"


def test_delete_missing_session_returns_false(tmp_path: Path):
    from agentnodes.kernel.session.reader import delete_session

    db = tmp_path / "s.db"
    _seed_with_messages(db)
    assert delete_session("nope", db) is False


def test_list_sessions_excludes_archived(tmp_path: Path):
    """E1：archived=1 的会话不出现在 CLI 列表（对齐 web list 的默认过滤）。"""
    from agentnodes.kernel.session.reader import delete_session, list_sessions

    db = tmp_path / "s.db"
    _make_db(db, [("s1", "keep", 1.0, 3.0), ("s2", "gone", 2.0, 2.0)])
    assert delete_session("s2", db) is True
    assert [r["id"] for r in list_sessions(db)] == ["s1"]

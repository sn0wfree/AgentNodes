"""CLI ``session fork`` 子命令（2026-11-28 分叉实施 B3）输出面测试。

覆盖：参数互斥校验、未知会话、正常分叉（--at-message / --at-seq）、
边界语义经内核单点（resolve→fork→物化）。路径解析走生产链：
fixture 设 ``AGENTNODES_SESSION_DB`` env（模式同 test_cli_session_commands.py）。
"""
from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from agentnodes.interfaces.cli.commands.session import cmd_session_fork
from agentnodes.kernel.session.state.event_store import EventStore
from agentnodes.kernel.session.store import SessionStore


@pytest.fixture
def env(tmp_path, monkeypatch):
    db_path = str(tmp_path / "cli_fork.db")
    monkeypatch.setenv("AGENTNODES_SESSION_DB", db_path)
    from agentnodes.kernel.session.db import _get_db_at

    _get_db_at(db_path)
    service_db = Path(db_path)
    store = SessionStore(service_db)
    bus = EventStore(db_path=service_db)
    return {"db_path": db_path, "store": store, "bus": bus}


def _seed_session_with_events(env, sid: str = "src") -> None:
    conn = sqlite3.connect(env["db_path"])
    import time

    now = time.time()
    conn.execute(
        "INSERT INTO sessions (id, user_id, title, created_at, updated_at) "
        "VALUES (?, 'u', ?, ?, ?)",
        (sid, "CLI 源会话", now, now),
    )
    conn.commit()
    conn.close()
    bus = env["bus"]
    for i in (1, 2):
        bus.emit(sid, "message_received", {
            "message_id": f"u{i}", "user_message_id": f"u{i}", "role": "user",
            "content": f"q{i}", "attempt_id": f"a{i}",
        })
        bus.emit(sid, "assistant_message", {
            "message_id": f"as{i}", "content": f"r{i}", "attempt_id": f"a{i}",
        })
    # 批量异步持久化（2026-12-24）：CLI 命令用独立 EventStore/直查库，
    # 种子必须先落库（读屏障只在同一 EventStore 实例上生效）。
    bus.flush()


def _args(**kw) -> argparse.Namespace:
    base = {"session_id": "src", "at_message": None, "boundary": "before", "at_seq": None}
    base.update(kw)
    return argparse.Namespace(**base)


class TestSessionForkArgs:
    def test_missing_session_returns_1(self, env, capsys):
        assert cmd_session_fork(_args(session_id="nope", at_seq=1)) == 1
        assert "不存在" in capsys.readouterr().out

    def test_at_message_and_at_seq_mutually_exclusive(self, env, capsys):
        _seed_session_with_events(env)
        assert cmd_session_fork(_args(at_message="u1", at_seq=1)) == 2
        assert "之一" in capsys.readouterr().out
        assert cmd_session_fork(_args()) == 2


class TestSessionForkHappyPath:
    def test_fork_at_message(self, env, capsys):
        _seed_session_with_events(env)  # 两回合：u1/as1(seq1-2), u2/as2(seq3-4)
        rc = cmd_session_fork(_args(at_message="as2", boundary="before"))
        assert rc == 0
        out = capsys.readouterr().out
        assert "已分叉 src ->" in out
        assert "CLI 源会话 · 分叉1" in out
        # 内核效果落库：新会话行存在且有血缘
        conn = sqlite3.connect(env["db_path"])
        conn.row_factory = sqlite3.Row
        try:
            rows = conn.execute(
                "SELECT id, title, fork_meta_json FROM sessions "
                "WHERE id != 'src' AND fork_meta_json IS NOT NULL"
            ).fetchall()
        finally:
            conn.close()
        assert len(rows) == 1
        assert rows[0]["title"] == "CLI 源会话 · 分叉1"

    def test_fork_at_seq_direct(self, env, capsys):
        _seed_session_with_events(env)
        rc = cmd_session_fork(_args(at_seq=1))
        assert rc == 0
        assert "复制事件:  1" in capsys.readouterr().out
        # 批量异步持久化（2026-12-24）：一次性 CLI 退出前 close() 冲刷队列，
        # fork_session 末段的 fork.created 必须已落库。
        conn = sqlite3.connect(env["db_path"])
        try:
            n = conn.execute(
                "SELECT COUNT(*) FROM event_log "
                "WHERE aggregate_id='src' AND type='fork.created'"
            ).fetchone()[0]
        finally:
            conn.close()
        assert n == 1

    def test_error_paths_exit_codes(self, env, capsys):
        _seed_session_with_events(env)
        # 消息不存在 → LookupError → 1
        assert cmd_session_fork(_args(at_message="ghost")) == 1
        assert "分叉失败" in capsys.readouterr().out
        # 非法 boundary → ValueError → 2
        assert cmd_session_fork(_args(at_message="u1", boundary="middle")) == 2

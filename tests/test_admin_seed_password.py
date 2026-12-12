"""SEC-4 (P5-5④): first-start admin seed no longer uses the known
'admin' password — AN_ADMIN_PASSWORD env opt-in, otherwise random +
one-time persistence to ~/.agentnodes/admin_password.txt.

The conftest autouse fixture sets AN_ADMIN_PASSWORD=admin for the test
suite; these tests override it locally to exercise the production paths.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from agentnodes.interfaces.api.routers.auth import _verify_password
from agentnodes.interfaces.api.user_db import UserDB, seed_admin_if_empty


@pytest.fixture
def db(tmp_path) -> UserDB:
    return UserDB(tmp_path / "users.db")


def test_random_seed_when_no_env(db: UserDB, monkeypatch) -> None:
    """Production path: random password, never 'admin', persisted once."""
    monkeypatch.delenv("AGENTNODES_ADMIN_PASSWORD", raising=False)

    seed_admin_if_empty(db)

    user = db.get_user_by_username("admin")
    assert not _verify_password("admin", user["password_hash"]), (
        "the known constant must not authenticate after SEC-4",
    )
    pw_file = Path.home() / ".agentnodes" / "admin_password.txt"
    assert pw_file.exists(), "generated password must be retrievable"
    stored = pw_file.read_text(encoding="utf-8").strip()
    assert stored and stored != "admin"
    assert _verify_password(stored, user["password_hash"])


def test_env_opt_in_seed(db: UserDB, monkeypatch) -> None:
    """AGENTNODES_ADMIN_PASSWORD controls the seed explicitly (ops/tests)."""
    monkeypatch.setenv("AGENTNODES_ADMIN_PASSWORD", "s3cret-op")

    seed_admin_if_empty(db)

    user = db.get_user_by_username("admin")
    assert _verify_password("s3cret-op", user["password_hash"])
    assert not _verify_password("admin", user["password_hash"])


def test_seed_warning_points_at_the_actual_password_file(
    db: UserDB, monkeypatch, caplog
) -> None:
    """告警文案必须指向**实际写入**的密码文件（D-08）。

    回归点：告警与 docstring 仍写 ``~/.quantnodes/admin_password.txt``，而实际
    写入的是 ``~/.agentnodes/admin_password.txt``（2026-11-09 路径统一时漏改）
    —— 用户按提示去 ~/.quantnodes 找，永远找不到那份密码。
    """
    monkeypatch.delenv("AGENTNODES_ADMIN_PASSWORD", raising=False)

    with caplog.at_level("WARNING"):
        seed_admin_if_empty(db)

    text = "\n".join(r.getMessage() for r in caplog.records)
    assert "~/.agentnodes/admin_password.txt" in text, (
        f"告警未指向实际写入路径: {text}"
    )
    assert "~/.quantnodes/admin_password.txt" not in text, (
        f"告警仍指向已废弃的旧路径: {text}"
    )


def test_seed_is_idempotent(db: UserDB, monkeypatch) -> None:
    """Existing deployments are untouched (count > 0 short-circuits)."""
    monkeypatch.setenv("AGENTNODES_ADMIN_PASSWORD", "first")

    seed_admin_if_empty(db)
    first = db.get_user_by_username("admin")

    monkeypatch.setenv("AGENTNODES_ADMIN_PASSWORD", "second")
    seed_admin_if_empty(db)

    again = db.get_user_by_username("admin")
    assert first["id"] == again["id"]
    assert db.user_count() == 1
    assert _verify_password("first", again["password_hash"])

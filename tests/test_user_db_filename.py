"""用户库文件名改名 + 既有数据兼容（缺陷收尾项 3）。

**背景**：用户库文件历史上叫 ``quantnodes_agentnodes_user.db``（旧品牌
前缀，与项目名不符）。改名**不能丢既有部署的数据**。

**做法（兼容打开，不搬数据）**：解析器 :func:`resolve_user_db_path` 在
老文件存在且规范名文件不存在时**直接用老文件**（原地打开）；新部署用
规范名 ``agentnodes_user.db``。一次性重命名由
:func:`migrate_legacy_user_db` 显式执行（不覆盖、幂等）。

理由：零拷贝（没有半库风险）、幂等、Windows 上不打断正在运行的进程、
API 与脚本同一规则（不会各读各的库）。
"""

from __future__ import annotations

from pathlib import Path

from agentnodes.foundation.storage.user_db_paths import (
    LEGACY_USER_DB_FILENAME,
    USER_DB_FILENAME,
    migrate_legacy_user_db,
    resolve_user_db_path,
)
from agentnodes.interfaces.api.user_db import UserDB, get_user_db, hash_password


def _seed_legacy_db(ws: Path, username: str = "alice") -> Path:
    """在历史文件名下建一个带用户的库（模拟既有部署）。"""
    legacy = ws / LEGACY_USER_DB_FILENAME
    db = UserDB(legacy)
    db.create_user(username, "Alice", hash_password("secret"))
    db.close()
    return legacy


class TestCanonicalFilename:
    def test_new_deployment_uses_canonical_name(self, tmp_path: Path) -> None:
        """新部署（目录里没有历史文件）→ 用规范名。"""
        ws = tmp_path / "ws"
        get_user_db(ws)
        assert (ws / USER_DB_FILENAME).exists()
        assert not (ws / LEGACY_USER_DB_FILENAME).exists()

    def test_canonical_name_matches_project(self) -> None:
        """规范名不得再带旧品牌前缀 quantnodes_。"""
        assert "quantnodes" not in USER_DB_FILENAME
        assert USER_DB_FILENAME == "agentnodes_user.db"


class TestLegacyCompatibility:
    def test_legacy_db_is_opened_in_place_without_data_loss(self, tmp_path: Path) -> None:
        """既有部署：老库原地打开，用户还在，老文件不被改名/删除。"""
        ws = tmp_path / "ws"
        ws.mkdir()
        legacy = _seed_legacy_db(ws)

        db = get_user_db(ws)

        user = db.get_user_by_username("alice")
        assert user is not None, "既有用户库的数据不能因为改名而丢"
        assert user["display_name"] == "Alice"
        assert legacy.exists(), "兼容打开不改磁盘上的文件名"
        assert not (ws / USER_DB_FILENAME).exists(), "不应另起一个新库"

    def test_resolver_prefers_legacy_when_only_legacy_exists(self, tmp_path: Path) -> None:
        ws = tmp_path / "ws"
        ws.mkdir()
        _seed_legacy_db(ws)
        assert resolve_user_db_path(ws) == ws / LEGACY_USER_DB_FILENAME

    def test_resolver_prefers_canonical_when_both_exist(self, tmp_path: Path) -> None:
        """两份都在 → 用规范名（它才是当前生效的那份）。"""
        ws = tmp_path / "ws"
        ws.mkdir()
        _seed_legacy_db(ws)
        (ws / USER_DB_FILENAME).write_bytes(b"")
        assert resolve_user_db_path(ws) == ws / USER_DB_FILENAME

    def test_resolver_on_empty_dir_returns_canonical(self, tmp_path: Path) -> None:
        assert resolve_user_db_path(tmp_path) == tmp_path / USER_DB_FILENAME


class TestExplicitMigration:
    def test_migration_renames_and_keeps_data(self, tmp_path: Path) -> None:
        """一次性重命名：老文件 → 规范名，数据一条不少。"""
        ws = tmp_path / "ws"
        ws.mkdir()
        legacy = _seed_legacy_db(ws)

        result = migrate_legacy_user_db(ws)

        assert result == ws / USER_DB_FILENAME
        assert result.exists()
        assert not legacy.exists()
        db = UserDB(result)
        assert db.get_user_by_username("alice") is not None
        db.close()

    def test_migration_never_overwrites_existing_canonical(self, tmp_path: Path) -> None:
        """两份都在 → 都不动（宁可并存也不丢数据）。"""
        ws = tmp_path / "ws"
        ws.mkdir()
        legacy = _seed_legacy_db(ws)
        canonical = ws / USER_DB_FILENAME
        canonical.write_bytes(b"canonical-placeholder")

        result = migrate_legacy_user_db(ws)

        assert result == canonical
        assert canonical.read_bytes() == b"canonical-placeholder"
        assert legacy.exists()

    def test_migration_is_idempotent(self, tmp_path: Path) -> None:
        ws = tmp_path / "ws"
        ws.mkdir()
        _seed_legacy_db(ws)
        first = migrate_legacy_user_db(ws)
        second = migrate_legacy_user_db(ws)
        assert first == second == ws / USER_DB_FILENAME
        assert first.exists()

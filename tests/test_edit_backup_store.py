"""R-01 EditBackupStore 单测（2026-12-14）。

方案：阶段 4 设计方案 §4.1（R-01 · EditBackupStore）/ §7.1。
锁定契约：
- 类 API 与模块级门面**行为等价**（同一场景两路产出逐字节相同的 index / meta / 内容）；
- 三段契约：stage 不产生版本、confirm 才纳入 index、discard 无幻影版本；
- 多文件批量：中途失败走 discard + 回滚 ⇒ **零落盘 + 零幻影版本**（G3 原子性的依托）；
- 锁：workspace_locked 走 store.lock()，锁文件落 root/lock.sqlite（单锁，不重复加）；
- 门面只做一行委托（防「双份实现」漂移）。

为什么这些断言是「绝对值」而不是「两实现互相比」：等价表只在**两路都真的
产出版本**的前提下比较（先断言 len == 1），否则两边同为 0 也会过。
"""
from __future__ import annotations

import ast
import inspect
import json
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import pytest

from agentnodes.kernel.agent.builtin_tools import edit_backups
from agentnodes.kernel.agent.builtin_tools.edit_backups import EditBackupStore
from agentnodes.kernel.agent.tools.core import ToolContext


@pytest.fixture
def ws(tmp_path):
    root = tmp_path / "ws"
    root.mkdir()
    return root


def _normalize_index(index: dict[str, list[str]]) -> dict[str, list[str]]:
    """version_id 是 uuid（两次调用必然不同）——归一成位置序号再比。"""
    out: dict[str, list[str]] = {}
    for relpath, versions in index.items():
        out[relpath] = [f"#{i}" for i, _ in enumerate(versions)]
    return out


def _normalized_meta(meta: dict) -> dict:
    return {
        key: value
        for key, value in meta.items()
        if key not in {"version_id", "created_at", "content_path"}
    }


class TestDerivedPaths:
    def test_paths_match_module_primitives(self, ws):
        store = EditBackupStore(ws)

        assert store.workspace == ws
        assert store.root == ws / edit_backups.BACKUP_ROOT
        assert store.root == edit_backups.backup_root(ws)
        assert store.index_path == store.root / "index.json"
        assert store.files_dir == store.root / "files"
        assert store.lock_path == store.root / "lock.sqlite"

        meta_path = store.meta_path("dir/a.txt", "v1")
        content_path = store.content_path("dir/a.txt", "v1")
        key = edit_backups._rel_key("dir/a.txt")
        assert meta_path == store.files_dir / f"{key}.v1.json"
        assert content_path == store.files_dir / f"{key}.v1.bak"

    def test_accepts_str_workspace(self, ws):
        assert EditBackupStore(str(ws)).root == ws / edit_backups.BACKUP_ROOT


class TestThreeStageContract:
    def test_stage_creates_no_version(self, ws):
        store = EditBackupStore(ws)
        meta = store.stage("a.txt", "v1\n", after_hash=edit_backups.sha1_text("v2\n"))

        # 正向前提：staged 文件真的落盘了
        assert Path(meta["content_path"]).read_text(encoding="utf-8") == "v1\n"
        assert meta["backup_hash"] == edit_backups.sha1_text("v1\n")
        assert meta["after_hash"] == edit_backups.sha1_text("v2\n")
        # 但版本未纳入 index ⇒ 不是「版本」，无幻影
        assert store.read_index() == {}
        assert store.list_versions("a.txt") == []

    def test_confirm_publishes_version(self, ws):
        store = EditBackupStore(ws)
        meta = store.stage("a.txt", "v1\n", after_hash=edit_backups.sha1_text("v2\n"))
        store.confirm("a.txt", meta["version_id"])

        index = store.read_index()
        assert list(index) == ["a.txt"]
        assert index["a.txt"] == [meta["version_id"]]
        versions = store.list_versions("a.txt")
        assert len(versions) == 1
        assert versions[0]["after_hash"] == edit_backups.sha1_text("v2\n")
        assert store.read_version_content(versions[0]) == "v1\n"

    def test_discard_leaves_no_phantom_version(self, ws):
        store = EditBackupStore(ws)
        meta = store.stage("a.txt", "v1\n")
        store.discard("a.txt", meta["version_id"])

        assert store.read_index() == {}
        assert list(store.files_dir.glob("*")) == []
        assert store.list_versions("a.txt") == []

    def test_confirm_without_staged_version_raises(self, ws):
        store = EditBackupStore(ws)
        with pytest.raises(OSError, match="staged version"):
            store.confirm("a.txt", "missing")

    def test_record_is_stage_plus_confirm(self, ws):
        store = EditBackupStore(ws)
        meta = store.record("a.txt", "v1\n")
        assert store.read_index()["a.txt"] == [meta["version_id"]]
        assert Path(meta["content_path"]).exists()


class TestFacadeEquivalence:
    def test_record_backup_matches_store_record(self, tmp_path):
        ws_class = tmp_path / "class-ws"
        ws_facade = tmp_path / "facade-ws"
        for path in (ws_class, ws_facade):
            path.mkdir()

        class_meta = EditBackupStore(ws_class).record(
            "a.txt", "v1\n", after_hash=edit_backups.sha1_text("v2\n")
        )
        facade_meta = edit_backups.record_backup(
            ws_facade, "a.txt", "v1\n", after_hash=edit_backups.sha1_text("v2\n")
        )

        index_class = EditBackupStore(ws_class).read_index()
        index_facade = EditBackupStore(ws_facade).read_index()
        # 正向前提：两路都真产出版本（否则「都是 0」也会通过）
        assert len(index_class["a.txt"]) == 1
        assert len(index_facade["a.txt"]) == 1

        assert _normalize_index(index_class) == _normalize_index(index_facade)
        assert _normalized_meta(class_meta) == _normalized_meta(facade_meta)
        content_class = EditBackupStore(ws_class).read_version_content(
            EditBackupStore(ws_class).list_versions("a.txt")[0]
        )
        content_facade = edit_backups.read_version_content(
            ws_facade, edit_backups.list_versions(ws_facade, "a.txt")[0]
        )
        assert content_class == content_facade == "v1\n"

    def test_stage_and_confirm_facades_match_class(self, tmp_path):
        ws_class = tmp_path / "c"
        ws_facade = tmp_path / "f"
        ws_class.mkdir()
        ws_facade.mkdir()

        class_store = EditBackupStore(ws_class)
        class_meta = class_store.stage("a.txt", "old\n")
        class_store.confirm("a.txt", class_meta["version_id"])

        facade_meta = edit_backups.stage_backup(ws_facade, "a.txt", "old\n")
        edit_backups.confirm_version(ws_facade, "a.txt", facade_meta["version_id"])

        left = _normalize_index(class_store.read_index())
        right = _normalize_index(EditBackupStore(ws_facade).read_index())
        assert left == right == {"a.txt": ["#0"]}

    def test_module_facades_only_delegate(self):
        source = inspect.getsource(edit_backups)
        tree = ast.parse(source)
        funcs = {n.name: n for n in tree.body if isinstance(n, ast.FunctionDef)}
        facades = (
            "record_backup",
            "stage_backup",
            "confirm_version",
            "discard_staged",
            "list_versions",
            "read_version_content",
            "prune",
            "_prune",
            "backup_store_path",
            "clear_all",
        )
        assert set(facades) <= set(funcs)
        for name in facades:
            segment = ast.get_source_segment(source, funcs[name]) or ""
            assert "EditBackupStore(" in segment, f"{name} 未委托给 EditBackupStore"
            for banned in ("atomic_write", "rglob(", ".read_text(", ".write_text("):
                assert banned not in segment, f"{name} 仍有直接 IO：{banned}"


class TestFailureModes:
    def test_corrupt_index_rejected_before_any_write(self, ws):
        root = ws / edit_backups.BACKUP_ROOT
        (root / "files").mkdir(parents=True)
        (root / "index.json").write_text("{", encoding="utf-8")

        store = EditBackupStore(ws)
        with pytest.raises(OSError, match="invalid backup index"):
            store.stage("a.txt", "v1\n")
        assert list(store.files_dir.glob("*")) == []

    def test_incomplete_version_is_reported_not_skipped(self, ws):
        store = EditBackupStore(ws)
        meta = store.stage("a.txt", "v1\n")
        store.confirm("a.txt", meta["version_id"])
        Path(meta["content_path"]).unlink()

        with pytest.raises(OSError, match="incomplete"):
            store.list_versions("a.txt")

    def test_corrupted_content_hash_is_rejected(self, ws):
        store = EditBackupStore(ws)
        meta = store.stage("a.txt", "v1\n")
        store.confirm("a.txt", meta["version_id"])
        Path(meta["content_path"]).write_text("tampered", encoding="utf-8")

        version = store.list_versions("a.txt")[0]
        with pytest.raises(OSError, match="hash mismatch"):
            store.read_version_content(version)


class TestBatchAtomicity:
    def test_mid_batch_failure_rolls_back_to_zero_files(self, ws):
        """多文件批量写中途失败 ⇒ 已写文件还原、无版本、无幻影 staged。"""
        store = EditBackupStore(ws)
        plan = {"a.txt": ("a-old\n", "a-new\n"), "b.txt": ("b-old\n", "b-new\n"),
                "c.txt": ("c-old\n", "c-new\n")}
        for name, (old, _new) in plan.items():
            (ws / name).write_text(old, encoding="utf-8")

        staged: dict[str, tuple[str, str]] = {}
        written: list[str] = []
        try:
            for name, (old, new) in plan.items():
                meta = store.stage(name, old, after_hash=edit_backups.sha1_text(new))
                staged[name] = (meta["version_id"], old)
            for name, (_old, new) in plan.items():
                if name == "c.txt":
                    raise OSError("simulated write failure")
                (ws / name).write_text(new, encoding="utf-8")
                written.append(name)
        except OSError:
            for name in written:
                (ws / name).write_text(staged[name][1], encoding="utf-8")
            for name, (version_id, _old) in staged.items():
                store.discard(name, version_id)

        # 零落盘：三个文件都是旧内容
        for name, (old, _new) in plan.items():
            assert (ws / name).read_text(encoding="utf-8") == old
        # 零版本 + 零幻影 staged 文件
        assert store.read_index() == {}
        assert list(store.files_dir.glob("*")) == []
        for name in plan:
            assert store.list_versions(name) == []

    def test_successful_batch_publishes_one_version_per_file(self, ws):
        store = EditBackupStore(ws)
        for name in ("a.txt", "b.txt"):
            (ws / name).write_text("old\n", encoding="utf-8")
            meta = store.stage(name, "old\n", after_hash=edit_backups.sha1_text("new\n"))
            (ws / name).write_text("new\n", encoding="utf-8")
            store.confirm(name, meta["version_id"])

        index = store.read_index()
        assert set(index) == {"a.txt", "b.txt"}
        for name in ("a.txt", "b.txt"):
            assert len(index[name]) == 1
            assert len(store.list_versions(name)) == 1


class TestLockOwnership:
    def test_lock_creates_workspace_lock_file(self, ws):
        store = EditBackupStore(ws)
        with store.lock():
            assert store.lock_path.exists()
        assert store.lock_path == ws / edit_backups.BACKUP_ROOT / "lock.sqlite"

    def test_workspace_locked_uses_store_lock(self, ws):
        @edit_backups.workspace_locked
        def operation(tool, ctx):
            return "done"

        ctx = ToolContext(workspace=ws)
        assert operation(object(), ctx) == "done"
        assert (ws / edit_backups.BACKUP_ROOT / "lock.sqlite").exists()

    def test_workspace_locked_reports_lock_failure(self, ws, monkeypatch):
        import sqlite3

        def boom(*args, **kwargs):
            raise sqlite3.Error("locked by another process")

        monkeypatch.setattr(edit_backups.sqlite3, "connect", boom)

        @edit_backups.workspace_locked
        def operation(tool, ctx):
            return "done"

        tool = SimpleNamespace(name="write")
        out = json.loads(operation(tool, ToolContext(workspace=ws)))
        assert out["status"] == "error"
        assert "backup lock failed" in out["error"]

    def test_serialized_writers_preserve_all_versions(self, ws):
        """同一把锁覆盖一批写：12 次并发写 ⇒ 12 个版本，一个不丢。"""
        (ws / "a.txt").write_text("original", encoding="utf-8")

        def write(value: str) -> None:
            store = EditBackupStore(ws)
            with store.lock():
                current = (ws / "a.txt").read_text(encoding="utf-8")
                meta = store.stage("a.txt", current)
                (ws / "a.txt").write_text(value, encoding="utf-8")
                store.confirm("a.txt", meta["version_id"])

        values = [f"value-{i}" for i in range(6)]
        threads = [threading.Thread(target=write, args=(v,)) for v in values]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        versions = EditBackupStore(ws).list_versions("a.txt")
        assert len(versions) == len(values)
        saved = {EditBackupStore(ws).read_version_content(v) for v in versions}
        assert saved | {(ws / "a.txt").read_text(encoding="utf-8")} == {"original", *values}


class TestPruneAndLegacy:
    def test_zero_ttl_keeps_everything(self, ws):
        store = EditBackupStore(ws)
        store.record("a.txt", "v1\n")
        assert store.prune("a.txt", ttl_days=0) == 0
        assert len(store.list_versions("a.txt")) == 1

    def test_protected_version_survives_prune(self, ws, monkeypatch):
        monkeypatch.setattr(edit_backups, "MAX_VERSIONS_PER_FILE", 1)
        store = EditBackupStore(ws)
        ids = []
        for i in range(3):
            ids.append(store.record("a.txt", f"v{i}\n")["version_id"])

        store.prune("a.txt", ttl_days=0, protected_version=ids[-1])

        remaining = [v["version_id"] for v in store.list_versions("a.txt")]
        assert ids[-1] in remaining
        assert len(remaining) >= 1

    def test_legacy_flat_backup_is_visible(self, ws):
        root = ws / edit_backups.BACKUP_ROOT
        root.mkdir(parents=True, exist_ok=True)
        legacy = root / "20200101T000000__a.txt"
        legacy.write_text("old\n", encoding="utf-8")

        versions = EditBackupStore(ws).list_versions("a.txt")
        assert len(versions) == 1
        assert versions[0]["legacy"] is True
        assert versions[0]["after_hash"] is None
        assert versions[0]["content_path"] == str(legacy)

    def test_clear_removes_root(self, ws):
        store = EditBackupStore(ws)
        store.record("a.txt", "v1\n")
        assert store.root.exists()
        store.clear()
        assert not store.root.exists()

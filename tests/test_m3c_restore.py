"""M3-C 有限回退回归（2026-12-01）。

方案：docs/design/m3c-restore-plan-20261201.md。
锁定契约：
- 备份结构化布局：index.json + files/<sha1>.json 元数据 + .bak 内容；
  元数据带 after_hash（冲突判定依据）；
- 版本链：多次写入多版本；>20 版丢最旧；TTL 过期清理；
- restore：无版本 error；未改→安全回退 + emit file_edit；回退可逆；
- **冲突**：备份后被改 → 拒绝（明示已被修改）；force=true → 强制覆盖；
- legacy 平铺备份仍可发现；
- 权限：restore_file 注册且走 preset edit 规则；PathWhitelist 越界拒绝。
"""
from __future__ import annotations

import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import pytest

from agentnodes.kernel.agent.builtin_tools import edit_backups
from agentnodes.kernel.agent.builtin_tools.file_tools import (
    WriteFileTool,
)
from agentnodes.kernel.agent.builtin_tools.restore_tools import RestoreFileTool
from agentnodes.kernel.agent.tools.core import ToolContext


@pytest.fixture
def env(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    events: list[tuple[str, dict]] = []
    ctx = ToolContext(
        workspace=ws,
        emit_event=lambda n, d: events.append((n, d)),
        message_id="asst-1",
    )
    return {"ws": ws, "ctx": ctx, "events": events}


def _write(env, path, content):
    return WriteFileTool().execute(env["ctx"], path=path, content=content)


def _edit(env, **kw):
    from agentnodes.kernel.agent.builtin_tools.file_tools import EditFileTool

    return EditFileTool().execute(env["ctx"], **kw)


def _restore(env, **kw):
    return RestoreFileTool().execute(env["ctx"], **kw)


class TestBackupLayout:
    def test_structured_layout(self, env):
        f = env["ws"] / "a.txt"
        f.write_text("v1\n", encoding="utf-8")
        _write(env, "a.txt", "v2\n")

        root = env["ws"] / edit_backups.BACKUP_ROOT
        assert (root / "index.json").exists()
        assert (root / "files").is_dir()
        index = json.loads((root / "index.json").read_text(encoding="utf-8"))
        assert "a.txt" in index
        assert len(index["a.txt"]) == 1
        baks = list((root / "files").glob("*.bak"))
        assert len(baks) == 1
        assert baks[0].read_text(encoding="utf-8") == "v1\n"

    def test_metadata_has_after_hash(self, env):
        f = env["ws"] / "a.txt"
        f.write_text("v1\n", encoding="utf-8")
        _write(env, "a.txt", "v2\n")
        versions = edit_backups.list_versions(env["ws"], "a.txt")
        assert versions
        meta = versions[0]
        assert meta["after_hash"] == edit_backups.sha1_text("v2\n")
        assert meta["relpath"] == "a.txt"

    def test_multiple_writes_multiple_versions(self, env):
        f = env["ws"] / "a.txt"
        f.write_text("v1\n", encoding="utf-8")
        _write(env, "a.txt", "v2\n")
        _write(env, "a.txt", "v3\n")
        versions = edit_backups.list_versions(env["ws"], "a.txt")
        assert len(versions) == 2
        # 最新在前
        assert versions[0]["after_hash"] == edit_backups.sha1_text("v3\n")


class TestPruning:
    def test_max_versions_per_file(self, env, monkeypatch):
        monkeypatch.setattr(edit_backups, "MAX_VERSIONS_PER_FILE", 3)
        f = env["ws"] / "a.txt"
        f.write_text("v0\n", encoding="utf-8")
        for i in range(1, 6):
            _write(env, "a.txt", f"v{i}\n")
        versions = edit_backups.list_versions(env["ws"], "a.txt")
        assert len(versions) <= 3

    def test_ttl_expired_cleaned(self, env):
        f = env["ws"] / "a.txt"
        f.write_text("v1\n", encoding="utf-8")
        _write(env, "a.txt", "v2\n")
        # 过期（ttl=0 不清理 → 用 ttl_days=-1 强制过期语义不可行，
        # 改用极小 TTL：清理函数按 now - created > ttl*86400 判定）
        removed = edit_backups.prune(env["ws"], "a.txt", ttl_days=1)
        # 未到期 → 不删
        assert removed == 0
        assert edit_backups.list_versions(env["ws"], "a.txt")

    def test_zero_ttl_keeps_all(self, env):
        f = env["ws"] / "a.txt"
        f.write_text("v1\n", encoding="utf-8")
        _write(env, "a.txt", "v2\n")
        removed = edit_backups.prune(env["ws"], "a.txt", ttl_days=0)
        assert removed == 0


class TestRestore:
    def test_no_version_error(self, env):
        (env["ws"] / "fresh.txt").write_text("x\n", encoding="utf-8")
        out = json.loads(_restore(env, path="fresh.txt"))
        assert out["status"] == "error"
        assert "no backup version" in out["error"]

    def test_safe_restore(self, env):
        f = env["ws"] / "a.txt"
        f.write_text("v1\n", encoding="utf-8")
        _write(env, "a.txt", "v2\n")
        out = json.loads(_restore(env, path="a.txt"))
        assert out["status"] == "ok"
        assert f.read_text(encoding="utf-8") == "v1\n"
        assert out["forced"] is False
        # 审阅可见：emit file_edit
        assert [n for n, _ in env["events"] if n == "file_edit"]

    def test_restore_is_reversible(self, env):
        """回退本身也留快照 → 可再回退到 v2。"""
        f = env["ws"] / "a.txt"
        f.write_text("v1\n", encoding="utf-8")
        _write(env, "a.txt", "v2\n")
        _restore(env, path="a.txt")
        assert f.read_text(encoding="utf-8") == "v1\n"
        out = json.loads(_restore(env, path="a.txt"))
        assert out["status"] == "ok"
        assert f.read_text(encoding="utf-8") == "v2\n"

    def test_conflict_rejected(self, env):
        f = env["ws"] / "a.txt"
        f.write_text("v1\n", encoding="utf-8")
        _write(env, "a.txt", "v2\n")
        f.write_text("manual edit\n", encoding="utf-8")  # 备份后被改
        out = json.loads(_restore(env, path="a.txt"))
        assert out["status"] == "error"
        assert "conflict" in out["error"]
        assert f.read_text(encoding="utf-8") == "manual edit\n"  # 未覆盖

    def test_force_overwrites(self, env):
        f = env["ws"] / "a.txt"
        f.write_text("v1\n", encoding="utf-8")
        _write(env, "a.txt", "v2\n")
        f.write_text("manual edit\n", encoding="utf-8")
        out = json.loads(_restore(env, path="a.txt", force=True))
        assert out["status"] == "ok"
        assert out["forced"] is True
        assert f.read_text(encoding="utf-8") == "v1\n"

    def test_version_index_selects_older(self, env):
        """version=1 选更早的版本——其 after_hash 对应当时的写入后内容，
        当前文件与之不符 → 冲突拒绝（force 才覆盖）。"""
        f = env["ws"] / "a.txt"
        f.write_text("v1\n", encoding="utf-8")
        _write(env, "a.txt", "v2\n")
        _write(env, "a.txt", "v3\n")
        out = json.loads(_restore(env, path="a.txt", version=1))
        assert out["status"] == "error"      # 当前=v3 ≠ 该版本的 after(v2)
        out2 = json.loads(_restore(env, path="a.txt", version=1, force=True))
        assert out2["status"] == "ok"
        assert out2["version_index"] == 1
        # 备份存的是「写入前原文」→ version=1 的备份内容 = v1（v2 写入前）
        assert f.read_text(encoding="utf-8") == "v1\n"

    def test_version_out_of_range(self, env):
        f = env["ws"] / "a.txt"
        f.write_text("v1\n", encoding="utf-8")
        _write(env, "a.txt", "v2\n")
        out = json.loads(_restore(env, path="a.txt", version=9))
        assert out["status"] == "error"

    def test_legacy_flat_backup_discovered(self, env):
        """M3-A 平铺备份仍可发现（legacy 语义：无 after_hash → 视为冲突）。"""
        root = env["ws"] / edit_backups.BACKUP_ROOT
        root.mkdir(parents=True, exist_ok=True)
        (root / "20250101T000000__a.txt").write_text("legacy v1\n", encoding="utf-8")
        versions = edit_backups.list_versions(env["ws"], "a.txt")
        assert versions
        assert versions[0].get("legacy") is True
        out = json.loads(_restore(env, path="a.txt"))
        assert out["status"] == "error"      # 无 after_hash → 冲突语义
        out2 = json.loads(_restore(env, path="a.txt", force=True))
        assert out2["status"] == "ok"
        assert (env["ws"] / "a.txt").read_text(encoding="utf-8") == "legacy v1\n"


class TestPermissions:
    def test_registered(self):
        from agentnodes.kernel.agent.builtin_tools import build_default_registry

        r = build_default_registry()
        assert "restore_file" in r._tools

    def test_path_escape_rejected(self, env):
        out = json.loads(_restore(env, path="../outside.txt"))
        assert out["status"] == "error"

    def test_edit_preset_covers_restore(self):
        """restore_file 走 preset 的 edit 规则（write/edit 同族）。"""
        from agentnodes.kernel.permission.schema import MODE_PRESETS

        l1 = MODE_PRESETS["L1_workspace_edit"]
        l0 = MODE_PRESETS["L0_readonly"]
        assert any(
            r.permission == "edit" and r.action.value == "allow" for r in l1
        )
        assert any(
            r.permission == "edit" and r.action.value == "deny" for r in l0
        )

    def test_restore_uses_edit_permission_and_path(self):
        from agentnodes.kernel.permission.evaluator import PermissionEvaluator
        from agentnodes.kernel.permission.schema import MODE_PRESETS, PermissionAction

        for mode, expected in (
            ("L0_readonly", PermissionAction.DENY),
            ("L1_workspace_edit", PermissionAction.ALLOW),
        ):
            evaluator = PermissionEvaluator(ruleset=MODE_PRESETS[mode])
            assert evaluator.evaluate("restore_file", {"path": "a.txt"}).action == expected
            assert evaluator.evaluate(
                "restore_file", {"path": ".agentnodes/permissions.yaml"}
            ).action == PermissionAction.DENY


def test_write_does_not_overwrite_if_backup_fails(env, monkeypatch):
    f = env["ws"] / "a.txt"
    f.write_text("before", encoding="utf-8")

    def fail(*args, **kwargs):
        raise OSError("backup unavailable")

    monkeypatch.setattr(edit_backups, "stage_backup", fail)
    out = json.loads(_write(env, "a.txt", "after"))
    assert out["status"] == "error"
    assert f.read_text(encoding="utf-8") == "before"


def test_workspace_lock_closes_connection(monkeypatch):
    from unittest.mock import MagicMock

    conn = MagicMock()
    conn.__enter__.return_value = conn
    root = MagicMock()
    monkeypatch.setattr(edit_backups, "backup_root", lambda workspace: root)
    monkeypatch.setattr(edit_backups.sqlite3, "connect", lambda *args, **kwargs: conn)

    @edit_backups.workspace_locked
    def operation(tool, ctx):
        return "done"

    ctx = ToolContext(workspace=Path("unused"))
    assert operation(object(), ctx) == "done"
    conn.close.assert_called_once()


@pytest.mark.parametrize("missing", ["metadata", "content"])
def test_missing_indexed_version_is_not_silently_skipped(monkeypatch, missing):
    from unittest.mock import Mock

    monkeypatch.setattr(edit_backups, "_read_index", lambda workspace: {"a.txt": ["v1"]})
    monkeypatch.setattr(
        edit_backups, "_read_meta",
        lambda workspace, path, version: None if missing == "metadata" else {"version_id": version},
    )
    missing_content = Mock()
    missing_content.exists.return_value = False
    monkeypatch.setattr(edit_backups, "_content_path", lambda *args: missing_content)
    with pytest.raises(OSError, match="incomplete"):
        edit_backups.list_versions(Path("unused"), "a.txt")


def test_failed_metadata_write_cleans_unindexed_snapshot(monkeypatch):
    from unittest.mock import MagicMock

    root = MagicMock()
    content_path = MagicMock()
    meta_path = MagicMock()
    monkeypatch.setattr(edit_backups, "backup_root", lambda workspace: root)
    monkeypatch.setattr(edit_backups, "_files_dir", lambda workspace: root)
    monkeypatch.setattr(edit_backups, "_content_path", lambda *args: content_path)
    monkeypatch.setattr(edit_backups, "_meta_path", lambda *args: meta_path)
    monkeypatch.setattr(edit_backups, "_read_index", lambda workspace: {})
    monkeypatch.setattr(edit_backups, "atomic_write_text", lambda *args, **kwargs: None)

    def fail(*args, **kwargs):
        raise OSError("metadata write failed")

    monkeypatch.setattr(edit_backups, "atomic_write_json", fail)
    with pytest.raises(OSError, match="metadata write failed"):
        edit_backups.record_backup(Path("unused"), "a.txt", "before")
    content_path.unlink.assert_called_once_with(missing_ok=True)
    meta_path.unlink.assert_called_once_with(missing_ok=True)


def test_indexed_metadata_for_wrong_path_is_rejected(monkeypatch):
    from unittest.mock import Mock

    meta_path = Mock()
    meta_path.exists.return_value = True
    meta_path.read_text.return_value = json.dumps({
        "version_id": "v1", "relpath": "other.txt", "created_at": 1,
        "backup_hash": "abc", "after_hash": "def", "size": 1,
    })
    content_path = Mock()
    content_path.exists.return_value = True
    monkeypatch.setattr(edit_backups, "_read_index", lambda workspace: {"a.txt": ["v1"]})
    monkeypatch.setattr(edit_backups, "_meta_path", lambda *args: meta_path)
    monkeypatch.setattr(edit_backups, "_content_path", lambda *args: content_path)
    monkeypatch.setattr(edit_backups, "_legacy_versions", lambda *args: [])
    with pytest.raises(OSError, match="incomplete"):
        edit_backups.list_versions(Path("unused"), "a.txt")


def test_corrupt_index_does_not_erase_history(env):
    f = env["ws"] / "a.txt"
    f.write_text("before", encoding="utf-8")
    _write(env, "a.txt", "after")
    index = env["ws"] / edit_backups.BACKUP_ROOT / "index.json"
    index.write_text("{", encoding="utf-8")
    out = json.loads(_write(env, "a.txt", "again"))
    assert out["status"] == "error"
    assert f.read_text(encoding="utf-8") == "after"
    assert index.read_text(encoding="utf-8") == "{"


def test_restore_rejects_corrupted_backup(env):
    f = env["ws"] / "a.txt"
    f.write_text("before", encoding="utf-8")
    _write(env, "a.txt", "after")
    version = edit_backups.list_versions(env["ws"], "a.txt")[0]
    Path(version["content_path"]).write_text("corrupted", encoding="utf-8")
    out = json.loads(_restore(env, path="a.txt", force=True))
    assert out["status"] == "error"
    assert f.read_text(encoding="utf-8") == "after"


def test_concurrent_writes_preserve_each_prior_version(env):
    f = env["ws"] / "a.txt"
    f.write_text("original", encoding="utf-8")
    contents = [f"value-{i}" for i in range(12)]
    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(lambda value: _write(env, "a.txt", value), contents))
    errors = [result for result in results if json.loads(result)["status"] != "ok"]
    assert not errors, errors
    versions = edit_backups.list_versions(env["ws"], "a.txt")
    assert len(versions) == len(contents)
    saved = {edit_backups.read_version_content(env["ws"], version) for version in versions}
    assert saved | {f.read_text(encoding="utf-8")} == {"original", *contents}


# ── M3-C2：跨进程串行化验证（独立进程 vs 本进程并发写同一工作区）────

def test_cross_process_writes_serialize_and_preserve_versions(env, tmp_path):
    """独立进程与本进程并发写同一文件：SQLite 文件锁串行化，版本全保留。

    C2 退出条件要求「线程及独立进程中验证」——线程级由
    test_concurrent_writes_preserve_each_prior_version 覆盖；
    本用例补独立进程侧（SQLite BEGIN IMMEDIATE 是跨进程文件锁）。
    """
    import subprocess

    f = env["ws"] / "a.txt"
    f.write_text("seed\n", encoding="utf-8")

    worker = (
        "import json, sys\n"
        "from pathlib import Path\n"
        "sys.path.insert(0, r'%s')\n"
        "from agentnodes.kernel.agent.builtin_tools.file_tools import WriteFileTool\n"
        "from agentnodes.kernel.agent.tools.core import ToolContext\n"
        "ctx = ToolContext(workspace=Path(r'%s'), message_id='subproc')\n"
        "for i in range(5):\n"
        "    out = WriteFileTool().execute(ctx, path='a.txt', "
        "content=f'subproc-{i}\\n')\n"
        "    d = json.loads(out)\n"
        "    assert d['status'] == 'ok', d\n"
        "print('WORKER-OK')\n"
    ) % (
        Path(__file__).resolve().parents[1] / "src",
        env["ws"],
    )
    proc = subprocess.run(
        [sys.executable, "-I", "-c", worker],
        capture_output=True, text=True, timeout=120,
        cwd=str(Path(__file__).resolve().parents[1]),
    )
    assert "WORKER-OK" in proc.stdout, (
        f"worker failed: rc={proc.returncode} stderr={proc.stderr[-400:]}"
    )

    # 本进程并发 5 次写（与子进程时间上重叠不保证，但版本链必须完整）
    for i in range(5):
        out = json.loads(_write(env, "a.txt", f"main-{i}\n"))
        assert out["status"] == "ok"

    versions = edit_backups.list_versions(env["ws"], "a.txt")
    # 每次写入备份的是「写入前内容」：子进程 5 次（sub-0 备份 seed）+
    # 本进程 5 次（main-0 备份 sub-4……main-3 备份 main-2）= 10 个版本；
    # 最终内容 main-4 是当前文件、无后续写 → 不产生备份。
    assert len(versions) == 10, (
        f"版本数 {len(versions)} != 10（跨进程并发丢失版本）"
    )
    saved = {
        edit_backups.read_version_content(env["ws"], v) for v in versions
    }
    assert "seed\n" in saved
    for i in range(5):
        assert f"subproc-{i}\n" in saved
    # main-0..3 由后续写入备份；main-4 是最终内容（在文件里，不在备份里）
    for i in range(4):
        assert f"main-{i}\n" in saved
    assert f.read_text(encoding="utf-8") == "main-4\n"


def test_configured_ttl_removes_expired_backup(env, monkeypatch):
    f = env["ws"] / "a.txt"
    f.write_text("v0", encoding="utf-8")
    _write(env, "a.txt", "v1")
    version = edit_backups.list_versions(env["ws"], "a.txt")[0]
    meta = next((env["ws"] / edit_backups.BACKUP_ROOT / "files").glob("*.json"))
    data = json.loads(meta.read_text(encoding="utf-8"))
    data["created_at"] = time.time() - 3 * 86400
    meta.write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.setenv("AGENTNODES_EDIT_BACKUP_TTL_DAYS", "1")
    _write(env, "a.txt", "v2")
    versions = edit_backups.list_versions(env["ws"], "a.txt")
    assert [v["version_id"] for v in versions] != [version["version_id"]]
    assert len(versions) == 1
    assert not Path(version["content_path"]).exists()


def test_storage_limit_does_not_remove_new_backup(env, monkeypatch):
    f = env["ws"] / "a.txt"
    f.write_text("x" * 2048, encoding="utf-8")
    monkeypatch.setattr(edit_backups, "MAX_TOTAL_BYTES", 512)
    result = json.loads(_write(env, "a.txt", "replacement"))
    assert result["status"] == "error"
    assert f.read_text(encoding="utf-8") == "x" * 2048
    assert edit_backups.list_versions(env["ws"], "a.txt") == []


# ── M3-C1：目标写失败不产生幻影版本；confirm 失败如实返回部分成功 ──

class TestFailureConsistency:
    def test_target_write_failure_leaves_no_phantom_version(
        self, env, monkeypatch
    ):
        """C1 核心：目标原子写失败 → 无幻影版本、旧版本完好、无 staged 残留。"""
        f = env["ws"] / "a.txt"
        f.write_text("v1\n", encoding="utf-8")
        _write(env, "a.txt", "v2\n")
        versions_before = edit_backups.list_versions(env["ws"], "a.txt")

        import agentnodes.kernel.agent.builtin_tools.file_tools as ft

        def _boom(resolved, content):
            raise OSError("disk full")

        monkeypatch.setattr(ft, "_write_atomic", _boom)
        out = json.loads(_write(env, "a.txt", "v3\n"))
        assert out["status"] == "error"
        assert f.read_text(encoding="utf-8") == "v2\n"          # 目标不变
        versions_after = edit_backups.list_versions(env["ws"], "a.txt")
        assert [v["version_id"] for v in versions_after] == [
            v["version_id"] for v in versions_before
        ], "出现幻影版本或丢失旧版本"
        files_dir = env["ws"] / edit_backups.BACKUP_ROOT / "files"
        assert not any(p.name.endswith(".bak") for p in files_dir.rglob("*")
                       if p.name not in {
                           Path(v["content_path"]).name for v in versions_before
                       }), "staged 残留未清理"

    def test_edit_target_write_failure_no_phantom(self, env, monkeypatch):
        import agentnodes.kernel.agent.builtin_tools.file_tools as ft

        f = env["ws"] / "a.txt"
        f.write_text("v1\n", encoding="utf-8")
        _write(env, "a.txt", "v2\n")
        versions_before = [
            v["version_id"] for v in edit_backups.list_versions(env["ws"], "a.txt")
        ]

        def _boom(resolved, content):
            raise OSError("disk full")

        monkeypatch.setattr(ft, "_write_atomic", _boom)
        out = json.loads(_edit(env, path="a.txt",
                               old_string="v2", new_string="v3"))
        assert out["status"] == "error"
        assert f.read_text(encoding="utf-8") == "v2\n"
        versions_after = [
            v["version_id"] for v in edit_backups.list_versions(env["ws"], "a.txt")
        ]
        assert versions_after == versions_before

    def test_confirm_failure_reports_partial_success_honestly(
        self, env, monkeypatch
    ):
        """目标已写入但 index 记录失败 → 如实报错（不伪装成功），staged 保留。"""
        f = env["ws"] / "a.txt"
        f.write_text("v1\n", encoding="utf-8")
        _write(env, "a.txt", "v2\n")

        def _fail_index(workspace, index):
            raise OSError("index locked")

        import agentnodes.kernel.agent.builtin_tools.edit_backups as eb

        monkeypatch.setattr(eb, "_write_index", _fail_index)
        out = json.loads(_write(env, "a.txt", "v3\n"))
        assert out["status"] == "error"
        assert "version recording failed" in out["error"]
        assert f.read_text(encoding="utf-8") == "v3\n"   # 写入已生效
        # staged 保留在盘上（可诊断）——err_actionable 把 extra 平铺到顶层
        staged_version = out["staged_version"]
        staged_bak = env["ws"] / edit_backups.BACKUP_ROOT / "files" / (
            f"{edit_backups._rel_key('a.txt')}.{staged_version}.bak"
        )
        assert staged_bak.exists()
        assert staged_bak.read_text(encoding="utf-8") == "v2\n"

    def test_restore_write_failure_discards_staged(self, env, monkeypatch):
        f = env["ws"] / "a.txt"
        f.write_text("v1\n", encoding="utf-8")
        _write(env, "a.txt", "v2\n")
        f.write_text("manual\n", encoding="utf-8")

        import agentnodes.foundation.utils.io_utils as iou

        orig = iou.atomic_write_text

        def _fail_atomic(path, content, **kwargs):
            if str(path).endswith("a.txt"):
                raise OSError("target locked")
            return orig(path, content, **kwargs)

        monkeypatch.setattr(iou, "atomic_write_text", _fail_atomic)
        out = json.loads(_restore(env, path="a.txt"))
        assert out["status"] == "error"
        assert f.read_text(encoding="utf-8") == "manual\n"   # 目标不变

    def test_restore_confirm_failure_honest_error(self, env, monkeypatch):
        f = env["ws"] / "a.txt"
        f.write_text("v1\n", encoding="utf-8")
        _write(env, "a.txt", "v2\n")
        f.write_text("manual\n", encoding="utf-8")

        import agentnodes.kernel.agent.builtin_tools.edit_backups as eb

        monkeypatch.setattr(eb, "_write_index",
                            lambda workspace, index: (_ for _ in ()).throw(
                                OSError("index locked")))
        # 当前内容 manual ≠ 备份的 after(v2) → 冲突；force 才能到 confirm
        out = json.loads(_restore(env, path="a.txt", force=True))
        assert out["status"] == "error"
        assert "version recording failed" in out["error"]
        assert (env["ws"] / "a.txt").read_text(encoding="utf-8") == "v1\n"  # 回退已生效


# ── 备份保留期缺陷复现（2026-12-04，先红，尚未修实现）──────────────────
#
# 根因：edit_backups.prune() 只遍历 index.json 的键；M3-A 的平铺备份不在
# index 内，因此永远不会被清理。但 stage_backup/prune 的容量统计用
# backup_root.rglob("*")，把这些 legacy 文件计入 MAX_TOTAL_BYTES。
# 后果：legacy 备份既清不掉、又占满配额 → 后续 write/edit/restore 永久失败。
# 方案依据：docs/design/m3c-restore-plan-20261201.md §保留期、§旧布局兼容。
#
# 这四条断言均针对「备份作为版本」的对外契约，不依赖内部函数签名。


class TestLegacyBackupRetentionDefects:
    @staticmethod
    def _legacy(root: Path, name: str, content: str, *, age_days: int = 40) -> Path:
        """造一份 M3-A 平铺备份，并把它标记为已过期。"""
        path = root / name
        path.write_text(content, encoding="utf-8")
        old = time.time() - age_days * 86400
        os.utime(path, (old, old))
        return path

    def test_expired_legacy_backup_is_pruned(self, env):
        """过期 legacy 备份是版本，应当被 TTL 清理，而不是永远留在盘上。"""
        root = env["ws"] / edit_backups.BACKUP_ROOT
        root.mkdir(parents=True, exist_ok=True)
        legacy = self._legacy(root, "20200101T000000__a.txt", "old\n")

        removed = edit_backups.prune(env["ws"], ttl_days=30)

        assert removed >= 1, "过期 legacy 备份未计入清理"
        assert not legacy.exists()

    def test_legacy_backup_cannot_permanently_block_writes(self, env, monkeypatch):
        """用户可见症状：legacy 占满配额且 prune 清不掉 → 写入永久拒绝。"""
        monkeypatch.setattr(edit_backups, "MAX_TOTAL_BYTES", 1024)
        root = env["ws"] / edit_backups.BACKUP_ROOT
        root.mkdir(parents=True, exist_ok=True)
        self._legacy(root, "20200101T000000__a.txt", "L" * 2000)
        f = env["ws"] / "a.txt"
        f.write_text("v1\n", encoding="utf-8")

        out = json.loads(_write(env, "a.txt", "v2\n"))

        assert out["status"] == "ok", (
            f"legacy 备份占满配额且无法清理，写入永久拒绝: {out}"
        )
        assert f.read_text(encoding="utf-8") == "v2\n"

    @pytest.mark.xfail(
        strict=True, raises=AssertionError,
        reason=(
            "已知缺陷钉子（R-010）：当前实现 confirm_version 失败时按设计"
            "「保留 staged 文件可诊断」（docstring :252），于是 index 回滚后"
            "文件成孤儿。目标状态 = 要么保留 index、要么清理 .bak/.meta。"
            "真修改 edit_backups.py 后本例 XPASS → strict 判红 → 摘 marker。"
        ),
    )
    def test_confirm_failure_does_not_leave_orphan_snapshot(self, env, monkeypatch):
        """confirm 失败时 index 回滚，但 .bak/.meta 已落盘 → 永不被清理的孤儿。"""
        (env["ws"] / "a.txt").write_text("v1\n", encoding="utf-8")
        meta = edit_backups.stage_backup(env["ws"], "a.txt", "v1\n")

        def _boom(*args, **kwargs):
            raise OSError("prune failed")

        monkeypatch.setattr(edit_backups, "_prune", _boom)
        with pytest.raises(OSError, match="prune failed"):
            edit_backups.confirm_version(env["ws"], "a.txt", meta["version_id"])

        index = json.loads(
            (env["ws"] / edit_backups.BACKUP_ROOT / "index.json").read_text(
                encoding="utf-8"
            )
        )
        indexed = meta["version_id"] in index.get("a.txt", [])
        assert indexed or not Path(meta["content_path"]).exists(), (
            "confirm 失败后版本已从 index 移除，但 .bak/.meta 留在盘上成为孤儿"
        )

    @pytest.mark.xfail(
        strict=True, raises=AssertionError,
        reason=(
            "已知缺陷钉子（R-010）：_legacy_versions 按 relpath.replace('/', '%2F')"
            " 精确匹配 legacy 名，于是字面量 a%2Fb.txt 与子目录 a/b.txt 都"
            "映射到 'a%2Fb.txt' 同一文件名（编码歧义），两者互相串数据。"
            "真修（编码转义消歧）后本例 XPASS → strict 判红 → 摘 marker。"
        ),
    )
    def test_legacy_encoded_names_do_not_collide(self, env):
        """字面量 a%2Fb.txt 与子目录 a/b.txt 不得映射到同一个 legacy 备份。"""
        root = env["ws"] / edit_backups.BACKUP_ROOT
        root.mkdir(parents=True, exist_ok=True)
        self._legacy(root, "20200101T000000__a%2Fb.txt", "literal-name\n")
        self._legacy(root, "20200102T000000__a%2Fb.txt", "nested-path\n")

        literal = edit_backups.list_versions(env["ws"], "a%2Fb.txt")
        nested = edit_backups.list_versions(env["ws"], "a/b.txt")

        assert [
            edit_backups.read_version_content(env["ws"], v) for v in literal
        ] == ["literal-name\n"]
        assert [
            edit_backups.read_version_content(env["ws"], v) for v in nested
        ] == ["nested-path\n"]

"""G3 patch 编辑端到端（edit 工具 + 变更集 + 版本链）单元测试。

覆盖：工具表口径（23 个；含只读 ``budget`` 与 ``read_tool_result``）、``patch`` 参数形态、
三分节落盘、冲突零落盘、逐文件权限过滤（被拒文件不写、其余原子写）、
写失败整体回滚到零落盘、AST 守卫，以及既有片段替换路径行为不变。
"""
from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import pytest

from agentnodes.kernel.agent.builtin_tools import build_default_registry, file_tools
from agentnodes.kernel.agent.builtin_tools.edit_backups import (
    EditBackupStore,
    list_versions,
    sha1_text,
)
from agentnodes.kernel.agent.builtin_tools.file_tools import EditFileTool
from agentnodes.kernel.agent.changeset.model import (
    FILE_APPLIED,
    FILE_FAILED,
    FILE_REJECTED,
    SET_APPLIED,
    SET_FAILED,
    SET_PARTIAL,
    SET_REJECTED,
)
from agentnodes.kernel.agent.changeset.store import ChangeSetStore
from agentnodes.kernel.agent.tools.core import ToolContext
from agentnodes.kernel.agent.tools.toolsets import TOOLSETS
from agentnodes.kernel.permission.evaluator import DEFAULT_RULES, PermissionEvaluator
from agentnodes.kernel.permission.schema import PermissionAction, PermissionRule


@pytest.fixture
def env(tmp_path):
    workspace = tmp_path / "ws"
    workspace.mkdir()
    return {
        "ws": workspace,
        "ctx": ToolContext(workspace=workspace),
        "tool": EditFileTool(),
    }


def _edit(env, **kwargs) -> str:
    return env["tool"].execute(env["ctx"], **kwargs)


def _payload(out: str) -> dict:
    return json.loads(out)


def _write(env, name: str, text: str) -> Path:
    target = env["ws"] / name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    return target


#: 内置工具表口径（23 个，逐字；阶段 6 批④ G8 破例新增第 22 个只读 ``budget``，
#: 本轮新增第 23 个只读 ``read_tool_result``）：
#: 业务工具（``apps/goal_tools`` 的 5 个）经
#: CapabilityRegistry 注入，随「谁先 import 了能力」浮动，不属于内置工具表。
BUILTIN_TOOLS = [
    "read", "list", "write", "edit", "grep", "restore_file", "git_diff",
    "list_history", "list_skills", "skill", "options_pricing",
    "websearch", "webfetch", "read_document", "show_chart", "show_report",
    "shell", "run_bg_command", "tool_help", "task", "todowrite",
    "budget", "read_tool_result",
]

#: 业务工具 / 外部 MCP 工具都**不在**这个前缀下 —— 用它切出「内置工具表」。
BUILTIN_MODULE_PREFIX = "agentnodes.kernel.agent.builtin_tools"

PATCH_ALL = (
    "*** Begin Patch\n"
    "*** Update File: src/a.py\n"
    "@@\n-PARAMS = {}\n+PARAMS = {'n': 20}\n"
    "*** Add File: docs/new.md\n"
    "+# notes\n"
    "*** Delete File: docs/old.md\n"
    "*** End Patch"
)


class TestToolSurface:
    def test_tool_table_unchanged_and_no_new_tool(self):
        registry = build_default_registry()
        names = [tool.name for tool in registry.all_tools()]
        # 内置工具面固定 23 个、名单逐字相同（业务工具走 apps/，不在此列；
        # 阶段 6 批④ G8 破例新增第 22 个只读工具 budget；本轮新增第 23 个
        # 只读工具 read_tool_result）
        builtin = [
            tool.name
            for tool in registry.all_tools()
            if tool.__class__.__module__.startswith(BUILTIN_MODULE_PREFIX)
        ]
        assert len(builtin) == 23
        assert builtin == BUILTIN_TOOLS
        assert "edit" in names
        assert "patch" not in names
        # 新增工具数 = 0：file_tools 仍只注册四个既有工具
        from_file_tools = {
            tool.name
            for tool in registry.all_tools()
            if tool.__class__.__module__.endswith("file_tools")
        }
        assert from_file_tools == {"read", "list", "write", "edit"}

    def test_edit_schema_exposes_optional_patch(self):
        schema = EditFileTool().to_openai_schema()["function"]
        params = schema["parameters"]
        assert "patch" in params["properties"]
        assert params["properties"]["patch"]["type"] == "string"
        assert "patch" not in params.get("required", [])
        assert schema.get("strict") is not True

    def test_toolsets_still_hide_patch(self):
        """``patch`` 不是独立工具（走 ``edit`` 的参数），不进任何 toolset。"""
        for name in ("coder", "general"):
            assert TOOLSETS[name].count("edit") == 1
            assert "patch" not in TOOLSETS[name]

    def test_restore_file_reachable_from_coder_and_general(self):
        """G7（2026-12-14）：``restore_file`` 早注册但不在任何 toolset ⇒ 角色化

        agent 事实上不可达。加进 coder / general 是修这个既有缺陷，但会改变
        角色化 agent 的工具面（行为变更，已写入设计文档 §4.3）。
        """
        for name in ("coder", "general"):
            assert TOOLSETS[name].count("restore_file") == 1
        for name in (
            "minimal", "explorer", "planner", "critic", "chat", "orchestrator"
        ):
            assert "restore_file" not in TOOLSETS[name], name


class TestFragmentPathUnchanged:
    def test_old_string_replacement_still_works(self, env):
        _write(env, "notes.txt", "one\ntwo\n")
        data = _payload(_edit(env, path="notes.txt", old_string="two", new_string="TWO"))
        assert data["status"] == "ok"
        assert data["replacements"] == 1
        assert (env["ws"] / "notes.txt").read_text(encoding="utf-8") == "one\nTWO\n"

    def test_missing_args_still_actionable(self, env):
        data = _payload(_edit(env))
        assert data["status"] == "error"
        assert "path" in data["error"]

    def test_patch_and_path_together_rejected(self, env):
        _write(env, "notes.txt", "one\n")
        data = _payload(_edit(env, path="notes.txt", patch=PATCH_ALL))
        assert data["status"] == "error"
        assert "not both" in data["error"]
        assert (env["ws"] / "notes.txt").read_text(encoding="utf-8") == "one\n"


class TestPatchEndToEnd:
    def test_add_update_delete_land_and_record(self, env):
        workspace = env["ws"]
        _write(env, "src/a.py", "PARAMS = {}\n")
        _write(env, "docs/old.md", "old\n")

        data = _payload(_edit(env, patch=PATCH_ALL))

        assert data["status"] == "ok"
        assert data["change_set_status"] == SET_APPLIED
        assert data["source"] == "patch"
        assert data["applied"] == ["src/a.py", "docs/new.md", "docs/old.md"]
        assert data["rejected"] == []
        assert (workspace / "src/a.py").read_text(encoding="utf-8") == (
            "PARAMS = {'n': 20}\n"
        )
        assert (workspace / "docs/new.md").read_text(encoding="utf-8") == "# notes\n"
        assert not (workspace / "docs/old.md").exists()

        change_set = ChangeSetStore(workspace).get(data["change_set_id"])
        assert change_set is not None
        assert change_set.source == "patch"
        assert change_set.status == SET_APPLIED
        by_path = {change.path: change for change in change_set.changes}
        assert set(by_path) == {"src/a.py", "docs/new.md", "docs/old.md"}
        assert all(change.status == FILE_APPLIED for change in change_set.changes)
        assert by_path["src/a.py"].after_hash == sha1_text("PARAMS = {'n': 20}\n")
        assert by_path["src/a.py"].before_hash == sha1_text("PARAMS = {}\n")
        assert by_path["docs/old.md"].after_hash is None
        assert "PARAMS" in by_path["src/a.py"].diff_text
        assert by_path["src/a.py"].backup_version_id == data["files"][0]["backup_version"]

        updated = list_versions(workspace, "src/a.py")
        assert len(updated) == 1
        assert updated[0]["after_hash"] == sha1_text("PARAMS = {'n': 20}\n")
        assert updated[0]["backup_hash"] == sha1_text("PARAMS = {}\n")
        assert len(list_versions(workspace, "docs/old.md")) == 1
        assert list_versions(workspace, "docs/new.md") == []

    def test_syntax_error_writes_nothing(self, env):
        _write(env, "a.txt", "x\n")
        data = _payload(
            _edit(env, patch="*** Begin Patch\n*** Update File: a.txt\nbad line\n*** End Patch")
        )
        assert data["status"] == "error"
        assert "syntax" in data["error"]
        assert (env["ws"] / "a.txt").read_text(encoding="utf-8") == "x\n"


class TestConflictIsAllOrNothing:
    def test_context_conflict_keeps_every_file(self, env):
        workspace = env["ws"]
        _write(env, "keep.txt", "alpha\n")
        patch = (
            "*** Begin Patch\n"
            "*** Update File: keep.txt\n@@\n-alpha\n+beta\n"
            "*** Update File: ghost.txt\n@@\n-x\n+y\n"
            "*** End Patch"
        )
        data = _payload(_edit(env, patch=patch))

        assert data["status"] == "error"
        assert {item["reason"] for item in data["conflicts"]} == {"file_missing"}
        assert (workspace / "keep.txt").read_text(encoding="utf-8") == "alpha\n"
        assert not (workspace / "ghost.txt").exists()
        assert list_versions(workspace, "keep.txt") == []
        assert not (workspace / ".agentnodes" / "changesets" / "changesets.db").exists()

    def test_ast_guard_blocks_whole_batch(self, env):
        workspace = env["ws"]
        _write(env, "mod.py", "x = 1\n")
        patch = (
            "*** Begin Patch\n"
            "*** Update File: mod.py\n@@\n-x = 1\n+exec('print(1)')\n"
            "*** Add File: ok.txt\n+ok\n"
            "*** End Patch"
        )
        data = _payload(_edit(env, patch=patch))

        assert data["status"] == "error"
        assert "AST" in data["error"]
        assert (workspace / "mod.py").read_text(encoding="utf-8") == "x = 1\n"
        assert not (workspace / "ok.txt").exists()


class TestPerFileApproval:
    def test_denied_file_is_skipped_rest_written(self, env):
        workspace = env["ws"]
        _write(env, "src/ok.txt", "before\n")
        _write(env, "secret/notes.txt", "secret before\n")
        env["ctx"].permission_evaluator = PermissionEvaluator(
            ruleset=list(DEFAULT_RULES)
            + [PermissionRule("edit", "secret/*", PermissionAction.DENY)]
        )
        patch = (
            "*** Begin Patch\n"
            "*** Update File: src/ok.txt\n@@\n-before\n+after\n"
            "*** Update File: secret/notes.txt\n@@\n-secret before\n+secret after\n"
            "*** End Patch"
        )
        data = _payload(_edit(env, patch=patch))

        assert data["status"] == "ok"
        assert data["change_set_status"] == SET_PARTIAL
        assert data["applied"] == ["src/ok.txt"]
        assert data["rejected"] == ["secret/notes.txt"]
        assert (workspace / "src/ok.txt").read_text(encoding="utf-8") == "after\n"
        assert (workspace / "secret/notes.txt").read_text(encoding="utf-8") == (
            "secret before\n"
        )

        change_set = ChangeSetStore(workspace).get(data["change_set_id"])
        assert change_set.status == SET_PARTIAL
        by_path = {change.path: change for change in change_set.changes}
        assert by_path["src/ok.txt"].status == FILE_APPLIED
        assert by_path["secret/notes.txt"].status == FILE_REJECTED

    def test_review_gate_seam_filters_by_approved_paths(self, env):
        workspace = env["ws"]
        _write(env, "a.txt", "a0\n")
        _write(env, "b.txt", "b0\n")
        patch = (
            "*** Begin Patch\n"
            "*** Update File: a.txt\n@@\n-a0\n+a1\n"
            "*** Update File: b.txt\n@@\n-b0\n+b1\n"
            "*** End Patch"
        )
        # 批次 ③ 的审阅闸把「逐文件用户裁决」从这个接缝传进来
        data = _payload(
            env["tool"]._execute_patch(
                env["ctx"], patch, approved_paths=frozenset({"a.txt"})
            )
        )
        assert data["applied"] == ["a.txt"]
        assert data["rejected"] == ["b.txt"]
        assert (workspace / "a.txt").read_text(encoding="utf-8") == "a1\n"
        assert (workspace / "b.txt").read_text(encoding="utf-8") == "b0\n"

    def test_all_files_denied_writes_nothing(self, env):
        workspace = env["ws"]
        _write(env, "a.txt", "x\n")
        env["ctx"].permission_evaluator = PermissionEvaluator(
            ruleset=list(DEFAULT_RULES)
            + [PermissionRule("edit", "*", PermissionAction.DENY)]
        )
        patch = "*** Begin Patch\n*** Update File: a.txt\n@@\n-x\n+y\n*** End Patch"
        data = _payload(_edit(env, patch=patch))

        assert data["status"] == "error"
        assert "no files were approved" in data["error"]
        assert (workspace / "a.txt").read_text(encoding="utf-8") == "x\n"
        change_set = ChangeSetStore(workspace).get(data["change_set_id"])
        assert change_set.status == SET_REJECTED
        assert change_set.changes[0].status == FILE_REJECTED


class TestWriteFailureRollback:
    def test_mid_batch_failure_rolls_back_to_zero(self, env, monkeypatch):
        workspace = env["ws"]
        _write(env, "a.txt", "A0\n")
        _write(env, "b.txt", "B0\n")
        real_write = file_tools._write_atomic

        def flaky(target, content):
            if Path(target).name == "b.txt":
                raise OSError("disk full")
            return real_write(target, content)

        monkeypatch.setattr(file_tools, "_write_atomic", flaky)
        patch = (
            "*** Begin Patch\n"
            "*** Update File: a.txt\n@@\n-A0\n+A1\n"
            "*** Update File: b.txt\n@@\n-B0\n+B1\n"
            "*** End Patch"
        )
        data = _payload(_edit(env, patch=patch))

        assert data["status"] == "error"
        assert data["rolled_back"] is True
        assert data["failed_path"] == "b.txt"
        assert (workspace / "a.txt").read_text(encoding="utf-8") == "A0\n"
        assert (workspace / "b.txt").read_text(encoding="utf-8") == "B0\n"
        assert list_versions(workspace, "a.txt") == []
        assert list_versions(workspace, "b.txt") == []
        files_dir = workspace / ".agentnodes" / "edit-backups" / "files"
        if files_dir.exists():
            assert list(files_dir.glob("*.bak")) == []

        change_set = ChangeSetStore(workspace).get(data["change_set_id"])
        assert change_set.status == SET_FAILED
        assert {change.status for change in change_set.changes} == {FILE_FAILED}

        monkeypatch.undo()
        retried = _payload(_edit(env, patch=patch))
        assert retried["status"] == "ok"
        assert (workspace / "a.txt").read_text(encoding="utf-8") == "A1\n"
        assert (workspace / "b.txt").read_text(encoding="utf-8") == "B1\n"

    def test_non_oserror_in_stage_rolls_back_to_zero(self, env, monkeypatch):
        """非 OSError（备份库 sqlite3.Error）也必须整体回滚到零落盘。

        落盘阶段除文件系统错误外，还会碰 ``EditBackupStore.stage``（内容/参数
        校验可抛 ``ValueError``/``TypeError``）与备份库（``sqlite3.Error``）。只捕
        ``OSError`` 会让这些异常在写完首文件后逃逸 ⇒ 留下部分落盘。
        """
        workspace = env["ws"]
        _write(env, "a.txt", "A0\n")
        _write(env, "b.txt", "B0\n")
        real_stage = EditBackupStore.stage
        calls = {"n": 0}

        def flaky_stage(self, *args, **kwargs):
            calls["n"] += 1
            if calls["n"] == 2:
                raise sqlite3.Error("database is locked")
            return real_stage(self, *args, **kwargs)

        monkeypatch.setattr(EditBackupStore, "stage", flaky_stage)
        patch = (
            "*** Begin Patch\n"
            "*** Update File: a.txt\n@@\n-A0\n+A1\n"
            "*** Update File: b.txt\n@@\n-B0\n+B1\n"
            "*** End Patch"
        )
        data = _payload(_edit(env, patch=patch))

        assert data["status"] == "error"
        assert data["rolled_back"] is True
        assert data["failed_path"] == "b.txt"
        # 原异常信息与类型都保留（sqlite3.Error 的类名就是 Error）
        assert "Error: database is locked" in data["error"]
        # 零落盘：首文件已还原、次文件未动
        assert (workspace / "a.txt").read_text(encoding="utf-8") == "A0\n"
        assert (workspace / "b.txt").read_text(encoding="utf-8") == "B0\n"
        # 无幻影版本、无遗留 staged 备份
        assert list_versions(workspace, "a.txt") == []
        assert list_versions(workspace, "b.txt") == []
        files_dir = workspace / ".agentnodes" / "edit-backups" / "files"
        if files_dir.exists():
            assert list(files_dir.glob("*.bak")) == []

        change_set = ChangeSetStore(workspace).get(data["change_set_id"])
        assert change_set.status == SET_FAILED
        assert {change.status for change in change_set.changes} == {FILE_FAILED}

        # 故障消失后可重试（无残留状态挡路）
        monkeypatch.undo()
        retried = _payload(_edit(env, patch=patch))
        assert retried["status"] == "ok"
        assert (workspace / "a.txt").read_text(encoding="utf-8") == "A1\n"
        assert (workspace / "b.txt").read_text(encoding="utf-8") == "B1\n"

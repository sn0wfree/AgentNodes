"""M3-A 编码工具补全回归（2026-12-01）。

方案：docs/design/m3a-tools-plan-20261201.md。
锁定契约：
- read：cat -n 行号、offset/limit、MAX_READ_CHARS 超限 actionable 报错；
- list：recursive 递归 + max_entries 截断标记 truncated；
- write：原子写 + 写前备份（首写无备份）；AST 守卫不动；
- edit：唯一匹配 / 0 匹配报错 / 多匹配报错 / replace_all / 备份 /
  AST 守卫；edit 是注册实工具（preset 死规则转实）；
- grep：命中行、glob 过滤、上限截断、跳过 .git 与二进制、大小写开关；
- 权限：grep 进 R0 自动放行与 plan 只读集；注册数 20。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import pytest

from agentnodes.foundation.storage.sqlite import user_version  # noqa: F401
from agentnodes.kernel.agent.builtin_tools import build_default_registry
from agentnodes.kernel.agent.builtin_tools.file_tools import (
    EditFileTool,
    ListFilesTool,
    ReadFileTool,
    WriteFileTool,
)
from agentnodes.kernel.agent.builtin_tools.grep_tools import GrepTool
from agentnodes.kernel.agent.tools.core import ToolContext


@pytest.fixture
def env(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    ctx = ToolContext(workspace=ws)
    return {"ws": ws, "ctx": ctx}


def _edit(env, **kw):
    return EditFileTool().execute(env["ctx"], **kw)


def _read(env, **kw):
    return ReadFileTool().execute(env["ctx"], **kw)


class TestReadEnhanced:
    def test_line_numbers(self, env):
        f = env["ws"] / "a.txt"
        f.write_text("alpha\nbeta\n", encoding="utf-8")
        out = _read(env, path="a.txt")
        data = json.loads(out)
        assert "    1\talpha" in data["content"]
        assert "    2\tbeta" in data["content"]

    def test_offset_limit_numbering_continues(self, env):
        f = env["ws"] / "a.txt"
        f.write_text("1\n2\n3\n", encoding="utf-8")
        # offset=2 = 跳过前两行 → 剩第 3 行，行号续排为 3
        data = json.loads(_read(env, path="a.txt", offset=2, limit=1))
        assert "    3\t3" in data["content"]

    def test_too_large_rejected_actionable(self, env):
        f = env["ws"] / "big.txt"
        f.write_text("x" * (300_000), encoding="utf-8")
        out = _read(env, path="big.txt")
        data = json.loads(out)
        assert data["status"] == "error"
        assert "too large" in data["error"]


class TestListEnhanced:
    def test_recursive(self, env):
        d = env["ws"] / "sub"
        d.mkdir()
        (d / "deep.py").write_text("x", encoding="utf-8")
        data = json.loads(
            ListFilesTool().execute(env["ctx"], path=".", pattern="**/*.py",
                                    recursive=True)
        )
        names = [e["name"] for e in data["entries"]]
        assert any("deep.py" in n for n in names)

    def test_max_entries_truncated(self, env, monkeypatch):
        import agentnodes.kernel.agent.builtin_tools.file_tools as ft

        for i in range(5):
            (env["ws"] / f"f{i}.txt").write_text("x", encoding="utf-8")
        monkeypatch.setattr(ft, "MAX_LIST_ENTRIES", 3)
        data = json.loads(ListFilesTool().execute(env["ctx"], path="."))
        assert data["count"] == 3
        assert data["truncated"] is True


class TestWriteAtomicBackup:
    def test_first_write_no_backup(self, env):
        out = WriteFileTool().execute(env["ctx"], path="n.txt", content="hi")
        data = json.loads(out)
        assert data["status"] == "ok"
        assert data["backup"] is None
        assert (env["ws"] / "n.txt").read_text(encoding="utf-8") == "hi"

    def test_overwrite_creates_backup(self, env):
        f = env["ws"] / "n.txt"
        f.write_text("original", encoding="utf-8")
        data = json.loads(
            WriteFileTool().execute(env["ctx"], path="n.txt", content="new")
        )
        assert data["backup"] is not None
        assert Path(data["backup"]).read_text(encoding="utf-8") == "original"
        assert f.read_text(encoding="utf-8") == "new"

    def test_backup_outside_tool_reach(self, env):
        """备份落在 .agentnodes/edit-backups（工具 hard-deny 区）内。"""
        f = env["ws"] / "n.txt"
        f.write_text("old", encoding="utf-8")
        data = json.loads(
            WriteFileTool().execute(env["ctx"], path="n.txt", content="new")
        )
        assert ".agentnodes" in data["backup"]

    def test_ast_guard_still_blocks(self, env):
        out = WriteFileTool().execute(
            env["ctx"], path="evil.py", content="exec('1')\n"
        )
        assert json.loads(out)["status"] == "error"


class TestEditTool:
    def test_unique_replace(self, env):
        f = env["ws"] / "a.py"
        f.write_text("X = 1\nY = 2\n", encoding="utf-8")
        data = json.loads(_edit(env, path="a.py",
                                old_string="Y = 2", new_string="Y = 42"))
        assert data["replacements"] == 1
        assert "Y = 42" in f.read_text(encoding="utf-8")

    def test_zero_matches_actionable(self, env):
        (env["ws"] / "a.txt").write_text("hello\n", encoding="utf-8")
        data = json.loads(_edit(env, path="a.txt",
                                old_string="nope", new_string="x"))
        assert data["status"] == "error"
        assert "not found" in data["error"]

    def test_multi_matches_requires_replace_all(self, env):
        (env["ws"] / "a.txt").write_text("dup\ndup\n", encoding="utf-8")
        data = json.loads(_edit(env, path="a.txt",
                                old_string="dup", new_string="x"))
        assert data["status"] == "error"
        assert "2 locations" in data["error"]

        data2 = json.loads(_edit(env, path="a.txt", old_string="dup",
                                 new_string="x", replace_all=True))
        assert data2["replacements"] == 2
        assert (env["ws"] / "a.txt").read_text(encoding="utf-8") == "x\nx\n"

    def test_edit_creates_backup(self, env):
        f = env["ws"] / "a.txt"
        f.write_text("v1\n", encoding="utf-8")
        data = json.loads(_edit(env, path="a.txt",
                                old_string="v1", new_string="v2"))
        assert data["backup"] is not None
        assert Path(data["backup"]).read_text(encoding="utf-8") == "v1\n"

    def test_edit_missing_file_actionable(self, env):
        data = json.loads(_edit(env, path="ghost.txt",
                                old_string="a", new_string="b"))
        assert data["status"] == "error"
        assert "write_file" in data["error"]

    def test_edit_registered_tool(self, env):
        """edit 是注册实工具（preset 死规则转实）。"""
        r = build_default_registry()
        assert "edit" in r._tools
        tool = r._tools["edit"]
        assert isinstance(tool, EditFileTool)


class TestGrepTool:
    def test_hit_with_line_number(self, env):
        (env["ws"] / "a.txt").write_text("hello PARAMS = 1\nworld\n",
                                         encoding="utf-8")
        data = json.loads(
            GrepTool().execute(env["ctx"], pattern="PARAMS")
        )
        assert data["count"] == 1
        assert data["matches"][0]["file"].endswith("a.txt")
        assert data["matches"][0]["line"] == 1

    def test_glob_filter(self, env):
        (env["ws"] / "a.py").write_text("PARAMS = 1\n", encoding="utf-8")
        (env["ws"] / "b.txt").write_text("PARAMS = 1\n", encoding="utf-8")
        data = json.loads(
            GrepTool().execute(env["ctx"], pattern="PARAMS", glob="*.py")
        )
        assert data["count"] == 1
        assert data["matches"][0]["file"].endswith("a.py")

    def test_max_results_truncates(self, env):
        for i in range(5):
            (env["ws"] / f"f{i}.txt").write_text("needle\n", encoding="utf-8")
        data = json.loads(
            GrepTool().execute(env["ctx"], pattern="needle", max_results=3)
        )
        assert data["count"] == 3
        assert data["truncated"] is True

    def test_skips_git_and_binary(self, env):
        g = env["ws"] / ".git"
        g.mkdir()
        (g / "cfg").write_text("needle\n", encoding="utf-8")
        b = env["ws"] / "bin.dat"
        b.write_bytes(b"\0\1needle\0")
        data = json.loads(GrepTool().execute(env["ctx"], pattern="needle"))
        assert data["count"] == 0

    def test_case_insensitive_default(self, env):
        (env["ws"] / "a.txt").write_text("UPPER\n", encoding="utf-8")
        assert json.loads(
            GrepTool().execute(env["ctx"], pattern="upper")
        )["count"] == 1
        data = json.loads(GrepTool().execute(
            env["ctx"], pattern="upper", case_sensitive=True
        ))
        assert data["count"] == 0

    def test_invalid_regex_actionable(self, env):
        data = json.loads(GrepTool().execute(env["ctx"], pattern="(["))
        assert data["status"] == "error"

    def test_credentials_are_not_searched(self, env):
        (env["ws"] / ".env").write_text("needle=secret\n", encoding="utf-8")
        aws = env["ws"] / ".aws"
        aws.mkdir()
        (aws / "credentials").write_text("needle=secret\n", encoding="utf-8")
        ssh = env["ws"] / ".ssh"
        ssh.mkdir()
        (ssh / "id_rsa").write_text("needle=secret\n", encoding="utf-8")
        (env["ws"] / "public.txt").write_text("needle=public\n", encoding="utf-8")

        data = json.loads(GrepTool().execute(env["ctx"], pattern="needle"))

        assert data["count"] == 1
        assert [match["file"] for match in data["matches"]] == ["public.txt"]
        assert data["files_skipped"] == 3

    def test_search_root_must_stay_inside_workspace(self, env):
        outside = env["ws"].parent / "outside.txt"
        outside.write_text("needle=secret\n", encoding="utf-8")

        data = json.loads(
            GrepTool().execute(env["ctx"], pattern="needle", path="..")
        )

        assert data["status"] == "error"
        assert "workspace" in data["error"]

    def test_search_does_not_bypass_read_approval(self, env):
        from agentnodes.kernel.permission.evaluator import PermissionEvaluator
        from agentnodes.kernel.permission.schema import (
            PermissionAction,
            PermissionRule,
        )

        (env["ws"] / "restricted.txt").write_text(
            "needle=restricted\n", encoding="utf-8",
        )
        evaluator = PermissionEvaluator()
        evaluator.add_rule(PermissionRule(
            permission="read", pattern="restricted.txt",
            action=PermissionAction.ASK,
        ))
        env["ctx"].permission_evaluator = evaluator

        data = json.loads(GrepTool().execute(env["ctx"], pattern="needle"))

        assert data["status"] == "error"
        assert "approval" in data["error"]

    def test_external_symlink_is_not_searched(self, env):
        outside = env["ws"].parent / "outside.txt"
        outside.write_text("needle=secret\n", encoding="utf-8")
        link = env["ws"] / "linked.txt"
        try:
            link.symlink_to(outside)
        except OSError as exc:
            pytest.skip(f"symlink unavailable: {exc}")

        data = json.loads(GrepTool().execute(env["ctx"], pattern="needle"))

        assert data["count"] == 0


class TestRegistrationAndPermissions:
    def test_registry_has_new_tools(self):
        r = build_default_registry()
        # 条件注册（web/display/shell/bg）随环境浮动——锁五件套与数量下限
        assert len(r._tools) >= 20
        for name in ("read", "list", "write", "edit", "grep"):
            assert name in r._tools

    def test_grep_in_plan_readonly_and_r0(self):
        from agentnodes.kernel.permission.evaluator import (
            PermissionEvaluator,
            _is_auto_allowed,
        )
        from agentnodes.kernel.session.loop_events import _PLAN_READONLY_TOOLS

        assert "grep" in _PLAN_READONLY_TOOLS
        assert _is_auto_allowed("grep") is True
        # plan 模式收敛后 grep 仍在白名单（G9 逻辑不误伤只读搜索）
        ev = PermissionEvaluator()
        assert ev.evaluate("grep", {}) is not None

    def test_edit_respects_path_whitelist(self, env):
        data = json.loads(_edit(env, path="../outside.txt",
                                old_string="a", new_string="b"))
        assert data["status"] == "error"

    def test_toolsets_updated(self):
        from agentnodes.kernel.agent.tools.toolsets import TOOLSETS

        assert "edit" in TOOLSETS["coder"]
        assert "grep" in TOOLSETS["coder"]
        assert "grep" in TOOLSETS["general"]

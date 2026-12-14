"""G3 逐文件权限判定（Q2 拍板）单元测试。

锁定契约：``edit`` 带 ``patch`` 时 **按文件逐个判定**（不是只判工具名），
调用级闸门取聚合结论（hard deny / 全 deny → DENY；部分 deny 或 ask → ASK），
且工具名与路径都取**真实形态**（R-018：registry 里的真名 + 模型最可能写出的
裸相对路径）。
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from agentnodes.kernel.agent.builtin_tools import build_default_registry
from agentnodes.kernel.permission.evaluator import DEFAULT_RULES, PermissionEvaluator
from agentnodes.kernel.permission.schema import PermissionAction, PermissionRule


def _patch(*paths: str) -> str:
    text = "*** Begin Patch\n"
    for path in paths:
        text += f"*** Update File: {path}\n@@\n-x\n+y\n"
    return text + "*** End Patch"


def _evaluator() -> PermissionEvaluator:
    rules = list(DEFAULT_RULES) + [
        PermissionRule("edit", "docs/**", PermissionAction.DENY),
    ]
    return PermissionEvaluator(ruleset=rules)


class TestPerFileEntry:
    def test_registry_tool_name_and_real_paths(self):
        tool = build_default_registry().get("edit")
        decisions = _evaluator().evaluate_paths(
            tool.name, ["src/a.py", "docs/b.md"]
        )
        assert decisions["src/a.py"].action == PermissionAction.ALLOW
        assert decisions["docs/b.md"].action == PermissionAction.DENY
        assert decisions["docs/b.md"].rule.pattern == "docs/**"

    def test_patch_targets_are_paths_not_tool_name(self):
        decision = _evaluator().evaluate(
            "edit", {"patch": _patch("src/a.py", "docs/b.md")}
        )
        assert decision.action == PermissionAction.ASK
        assert set(decision.per_file) == {"src/a.py", "docs/b.md"}
        assert "docs/b.md" in decision.target

    def test_all_allowed_is_allow(self):
        decision = _evaluator().evaluate("edit", {"patch": _patch("src/a.py", "src/b.py")})
        assert decision.action == PermissionAction.ALLOW
        assert all(
            item.action == PermissionAction.ALLOW
            for item in decision.per_file.values()
        )

    def test_all_denied_is_deny(self):
        decision = _evaluator().evaluate("edit", {"patch": _patch("docs/a.md", "docs/b.md")})
        assert decision.action == PermissionAction.DENY

    def test_hard_deny_blocks_whole_batch(self):
        decision = _evaluator().evaluate("edit", {"patch": _patch(".env", "src/a.py")})
        assert decision.action == PermissionAction.DENY
        assert getattr(decision, "hard", False) is True
        assert decision.reason == "credential paths"

    def test_bare_relative_env_is_hard_denied(self):
        decisions = _evaluator().evaluate_paths("edit", [".env"])
        assert decisions[".env"].action == PermissionAction.DENY
        assert getattr(decisions[".env"], "hard", False) is True

    def test_single_path_semantics_unchanged(self):
        decision = _evaluator().evaluate("edit", {"path": "docs/b.md"})
        assert decision.action == PermissionAction.DENY
        assert decision.per_file is None

    def test_other_tools_are_not_split(self):
        decision = _evaluator().evaluate(
            "write", {"path": "src/a.py", "patch": _patch("docs/b.md")}
        )
        assert decision.per_file is None
        assert decision.action == PermissionAction.ALLOW

    def test_evaluate_paths_keeps_input_order(self):
        decisions = _evaluator().evaluate_paths("edit", ["b.py", "a.py"], audit=False)
        assert list(decisions) == ["b.py", "a.py"]

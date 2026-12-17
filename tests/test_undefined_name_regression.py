"""Regression: no undefined names / duplicate imports in the touched modules.

P0 修复（两处）：
- ``kernel/agent/tools/_isolation_worker.py`` 用了 ``Any`` 却从不导入
  ——``from __future__ import annotations`` 让注解在**求值时**才炸
  （``typing.get_type_hints`` 直接 NameError）。
- ``kernel/agent/loop/{progress,stream,tools}.py`` 各自重复
  ``from typing import Any``（先 ``Any`` 后 ``TYPE_CHECKING, Any``）。

本测试把「静态检查能发现的未定义名」变成可回归的断言：ruff 的 F821/F811
归零，且这些模块的注解可被 ``get_type_hints`` 成功求值。
"""
from __future__ import annotations

import ast
import pathlib
import subprocess
import sys
import typing

SRC = pathlib.Path(__file__).resolve().parents[1] / "src" / "agentnodes"

#: 曾经出过未定义名 / 重复 import 的模块（回归锁定清单）。
_WATCHED = (
    "kernel/agent/tools/_isolation_worker.py",
    "kernel/agent/loop/progress.py",
    "kernel/agent/loop/stream.py",
    "kernel/agent/loop/tools.py",
)


def test_ruff_reports_no_undefined_or_redefined_name():
    """ruff F821（未定义名）+ F811（重复定义）必须为零。

    这两条正是本批次修掉的缺陷类型；写成测试避免只靠人工跑 ruff。
    """
    proc = subprocess.run(
        [sys.executable, "-m", "ruff", "check", str(SRC), "--select", "F821,F811"],
        capture_output=True,
        text=True,
        cwd=str(SRC.parents[2]),
    )
    assert proc.returncode == 0, (
        "ruff 报出未定义名或重复定义：\n" + proc.stdout + proc.stderr
    )


def test_isolation_worker_annotations_resolve():
    """`_isolation_worker` 的注解必须能求值（此前缺 Any → NameError）。"""
    from agentnodes.kernel.agent.tools import _isolation_worker as w

    hints = typing.get_type_hints(w._decode_ctx)
    assert hints["return"] == tuple[typing.Any | None, str]

    hints2 = typing.get_type_hints(w._run_tool)
    assert hints2["tool_ctx"] is typing.Any


def test_watched_modules_have_no_duplicate_typing_import():
    """同一模块内不得出现两次 `from typing import ...`。"""
    for rel in _WATCHED:
        path = SRC / rel
        tree = ast.parse(path.read_text(encoding="utf-8"))
        typing_imports = [
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom) and node.module == "typing"
        ]
        assert len(typing_imports) <= 1, (
            f"{rel}: 重复的 typing import（{len(typing_imports)} 处）"
        )


def test_watched_modules_expose_any_where_used():
    """用到 `Any` 的模块必须真的导入了它。"""
    for rel in _WATCHED:
        source = (SRC / rel).read_text(encoding="utf-8")
        tree = ast.parse(source)
        imported_any = any(
            isinstance(node, ast.ImportFrom)
            and node.module == "typing"
            and any(alias.name == "Any" for alias in node.names)
            for node in ast.walk(tree)
        )
        uses_any = "Any" in {
            node.id for node in ast.walk(tree) if isinstance(node, ast.Name)
        }
        if uses_any:
            assert imported_any, f"{rel}: 使用了 Any 但未从 typing 导入"

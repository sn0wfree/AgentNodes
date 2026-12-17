"""Regression tests ensuring deleted components are not imported
by any live code. Run this after major cleanup batches.

These tests walk the source tree and verify that no surviving file
imports any of the deleted modules. If a developer accidentally
re-introduces an import of a deleted file, these tests catch it.
"""

from __future__ import annotations

import ast
from functools import lru_cache
from pathlib import Path

import pytest

SRC = Path(__file__).parent.parent / "src"
TS_SRC = Path(__file__).parent.parent / "src"  # webui/frontend/src

# Deleted components that should never be imported again
DELETED_MODULES = {
    # Cluster A — three-view remnants
    "buildAgentTraces",
    "agentTraceTypes",
    "AgentCardView",
    "TimelineView",
    # Cluster B — dashboard subsystem
    "DashboardGrid",
    "WidgetCard",
    "WidgetPicker",
    "studyDashboard",
    "LiveActivity",
    "EventTimeline",
    "KnowledgeView",
    "TodosView",
    "JournalView",
    "RoundCard",
    "KeyPointsPanel",
    "StudyDirectiveComposer",
    "AgentChatLog",
    # Cluster C — legacy layout
    "StudyTab",
    "StudyProgress",
    "StudyFlowTab",
    "FlowCard",
    "ObjectiveProgress",
    "StudyObjectiveHistory",
    "ScoreboardMini",
    "MetricsTrendChart",
    "BudgetBar",
    "AgentFlowCanvas",
    "AgentNodeCard",
    "AgentNodeDetail",
    "RoundPicker",
    "DAGVisualization",
    "AgentActivityPanel",
    "SearchPanel",
}


def _find_imports(filepath: Path) -> set[str]:
    """Extract all import names from a Python file."""
    try:
        tree = ast.parse(filepath.read_text(encoding="utf-8"))
    except (SyntaxError, UnicodeDecodeError):
        return set()
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                names.add(alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module)
    return names


def _find_ts_imports(filepath: Path) -> set[str]:
    """Extract TypeScript import paths from a file."""
    imports = set()
    for line in filepath.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped.startswith("import ") and not stripped.startswith("} from "):
            continue
        # Simple heuristic: extract quoted paths
        for part in stripped.split("'"):
            if "/" in part and "." in part:
                imports.add(part)
    return imports


@lru_cache(maxsize=1)
def _py_import_index() -> tuple[tuple[str, frozenset[str]], ...]:
    """全仓 ``src/`` 的 .py import 索引——**每个文件只解析一次**。

    **为什么缓存**（阶段 3 批 1 顺带发现）：本文件按 33 个已删模块参数化
    （66 个用例），而每个用例原本都重新遍历全仓 + AST 解析每个 .py
    （473 个文件）⇒ 66 × 473 ≈ **3.1 万次解析**。实测 21.3s；
    缓存后同一棵树只解析一次（473 次）⇒ 实测 ~1s。

    语义**完全不变**：仍是「import 名里**含**该模块名」的子串判定
    （原实现就是 ``if module in imp``）。
    """
    out: list[tuple[str, frozenset[str]]] = []
    for fp in sorted(SRC.rglob("*.py")):
        try:
            rel = str(fp.relative_to(SRC))
        except ValueError:  # pragma: no cover - 理论上不会发生
            continue
        out.append((rel, frozenset(_find_imports(fp))))
    return tuple(out)


@lru_cache(maxsize=1)
def _ts_import_index() -> tuple[tuple[str, frozenset[str]], ...]:
    """前端 ``src/`` 的 .ts/.tsx import 行索引——同样**只读一次**。"""
    out: list[tuple[str, frozenset[str]]] = []
    files = list(TS_SRC.rglob("*.ts")) + list(TS_SRC.rglob("*.tsx"))
    for fp in sorted(files):
        try:
            rel = str(fp.relative_to(TS_SRC))
        except ValueError:  # pragma: no cover
            continue
        try:
            lines = fp.read_text(encoding="utf-8").splitlines()
        except UnicodeDecodeError:
            continue
        hits = frozenset(
            line for line in lines
            if "from '" in line or 'from "' in line
        )
        out.append((rel, hits))
    return tuple(out)


# ── Python tests ──────────────────────────────────────────────

@pytest.mark.parametrize("module", sorted(DELETED_MODULES))
def test_no_python_import_of_deleted_module(module: str) -> None:
    """No .py file in src/ should import a deleted module."""
    violations = [
        rel for rel, imports in _py_import_index()
        if any(module in imp for imp in imports)
    ]
    if violations:
        msg = (
            f"Deleted module {module!r} is still imported by:\n"
            + "\n".join(f"  - {v}" for v in violations)
        )
        pytest.fail(msg)


# ── TypeScript tests (checked via pytest to keep in one suite) ──

@pytest.mark.parametrize("module", sorted(DELETED_MODULES))
def test_no_ts_import_of_deleted_module(module: str) -> None:
    """No .ts/.tsx file in frontend src/ should import a deleted module."""
    violations = [
        rel for rel, lines in _ts_import_index()
        if any(module in line for line in lines)
    ]
    if violations:
        msg = (
            f"Deleted module {module!r} is still imported by:\n"
            + "\n".join(f"  - {v}" for v in violations)
        )
        pytest.fail(msg)

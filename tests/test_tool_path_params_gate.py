"""Tests for scripts/arch/check_tool_path_params.py (P1-04 / R-019 门禁).

门禁本身要被测：自检、真实仓库全绿、以及注入一个未声明路径参数的
工具时命令行必须判红（exit 1）。
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "arch" / "check_tool_path_params.py"


def _run(*args: str, cwd: Path = ROOT) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        cwd=cwd,
    )


class TestSelftest:
    def test_selftest_passes(self):
        r = _run("--selftest")
        assert r.returncode == 0, f"selftest failed:\n{r.stdout}\n{r.stderr}"
        assert "selftest passed" in r.stdout


class TestRealRepo:
    def test_repo_is_clean(self):
        r = _run()
        assert r.returncode == 0, f"path params violation:\n{r.stdout}\n{r.stderr}"
        assert "[OK] tool path params" in r.stdout


class TestInjectedTool:
    def _write_tool(self, root: Path, body: str) -> None:
        (root / "injected_tool.py").write_text(
            "from agentnodes.kernel.agent.tools.core import BaseTool\n" + body,
            encoding="utf-8",
        )

    def test_undeclared_path_param_turns_gate_red(self, tmp_path):
        self._write_tool(
            tmp_path,
            "class InjectedPathTool(BaseTool):\n"
            "    name = 'injected_path'\n"
            "    def execute(self, ctx, file_path: str) -> str:\n"
            "        return file_path\n",
        )
        r = _run("--root", str(tmp_path))
        assert r.returncode == 1, f"注入未声明路径工具必须判红:\n{r.stdout}\n{r.stderr}"
        assert "InjectedPathTool" in r.stdout
        assert "file_path" in r.stdout

    def test_declared_path_param_is_green(self, tmp_path):
        self._write_tool(
            tmp_path,
            "class DeclaredPathTool(BaseTool):\n"
            "    name = 'declared_path'\n"
            "    path_params = ('file_path',)\n"
            "    def execute(self, ctx, file_path: str) -> str:\n"
            "        return file_path\n",
        )
        r = _run("--root", str(tmp_path))
        assert r.returncode == 0, f"已声明路径参数不应误报:\n{r.stdout}\n{r.stderr}"

    def test_transitive_subclass_without_declaration_is_red(self, tmp_path):
        self._write_tool(
            tmp_path,
            "class ParentTool(BaseTool):\n"
            "    name = 'parent'\n"
            "    path_params = ('path',)\n"
            "    def execute(self, ctx, path: str) -> str:\n"
            "        return path\n"
            "class ChildTool(ParentTool):\n"
            "    name = 'child'\n"
            "    def execute(self, ctx, path: str, cwd: str = '.') -> str:\n"
            "        return path + cwd\n",
        )
        r = _run("--root", str(tmp_path))
        assert r.returncode == 1, f"子类未声明 cwd 必须判红:\n{r.stdout}\n{r.stderr}"
        assert "cwd" in r.stdout

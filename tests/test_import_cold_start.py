"""入口 import 冷启动回归（2026-12-24，docs/design/import-cold-start-optimization-20261224.md）。

两类断言：
1. 结构（确定性）：热点入口 fresh import 后不得加载重第三方包（httpx 0.28 的
   __init__ 会连带 click/rich/pygments；textual 属 TUI）。
2. 基准预算（宽松上界，best-of-2 新进程）：loop.core / session.service /
   interfaces.cli.__main__ < 350ms、foundation.llm < 250ms —— 改动前本机实测
   496 / 389 / 831 / 421 ms，阈值留 ~2x 余量，只用于防回归（不是微基准）。
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = REPO_ROOT / "src"
HEAVY = ("httpx", "rich", "yaml", "textual", "click", "pygments")


def _run_py(code: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=120, cwd=str(REPO_ROOT),
    )


def _probe(stmt: str) -> dict[str, object]:
    """Fresh subprocess: execute stmt, report elapsed ms + loaded heavy roots."""
    bootstrap = f"import sys; sys.path.insert(0, {str(SRC_DIR)!r})\n"
    code = (
        bootstrap
        + "import json, time\n"
        + "t = time.perf_counter()\n"
        + stmt + "\n"
        + "dt = (time.perf_counter() - t) * 1000\n"
        + f"print(json.dumps({{'ms': round(dt, 1), 'loaded': [m for m in {HEAVY!r} if m in sys.modules]}}))\n"
    )
    proc = _run_py(code)
    assert proc.returncode == 0, proc.stderr[-800:]
    return json.loads(proc.stdout.strip().splitlines()[-1])


@pytest.mark.parametrize("stmt", [
    "import agentnodes.foundation.llm",
    "import agentnodes.foundation.llm.config",
    "import agentnodes.kernel.agent.context.core",
    "import agentnodes.kernel.session.service",
    "import agentnodes.kernel.agent.loop.core",
    "import agentnodes.kernel.agent.factory.chat_loop",
    "import agentnodes.interfaces.cli",
    "import agentnodes.interfaces.cli.__main__",
])
def test_heavy_modules_not_loaded_on_cold_import(stmt: str) -> None:
    result = _probe(stmt)
    assert result["loaded"] == [], (
        f"{stmt} 冷导入加载了重模块 {result['loaded']}（httpx/textual 等会拖慢启动）"
    )


def test_lazy_exports_still_resolve_through_old_paths() -> None:
    """旧 import 形态仍可用：懒导出在真正访问时才加载重依赖。"""
    lazy_llm = _probe("from agentnodes.foundation.llm import OpenAICompatClient")
    assert "httpx" in lazy_llm["loaded"]
    lazy_cmds = _probe(
        "from agentnodes.interfaces.cli.commands import render_help_table, cmd_show"
    )
    assert "rich" in lazy_cmds["loaded"]
    lazy_entry = _probe(
        "from agentnodes.interfaces.cli.__main__ import ResearchApp, _cli_main, _interactive_main"
    )
    assert "textual" in lazy_entry["loaded"]


def test_lazy_attribute_access_and_callable() -> None:
    code = (
        f"import sys; sys.path.insert(0, {str(SRC_DIR)!r})\n"
        "import json\n"
        "import agentnodes.foundation.llm as llm\n"
        "assert callable(llm.OpenAICompatClient)\n"
        "import agentnodes.interfaces.cli.commands as c\n"
        "assert callable(c.render_help_table) and callable(c.cmd_show)\n"
        "import agentnodes.interfaces.cli.__main__ as entry\n"
        "assert callable(entry._cli_main) and callable(entry._interactive_main)\n"
        "assert callable(entry.ResearchApp)\n"
        "print(json.dumps(['ok']))\n"
    )
    proc = _run_py(code)
    assert proc.returncode == 0, proc.stderr[-800:]
    assert json.loads(proc.stdout.strip().splitlines()[-1]) == ["ok"]


def _best_ms(stmt: str, runs: int = 2) -> float:
    return float(min(_probe(stmt)["ms"] for _ in range(runs)))


def test_cold_import_time_budget() -> None:
    """宽松时间预算（best-of-2，防回归用；改动前实测见模块 docstring）。"""
    assert _best_ms("import agentnodes.foundation.llm") < 250.0
    assert _best_ms("import agentnodes.kernel.agent.context.core") < 300.0
    assert _best_ms("import agentnodes.kernel.session.service") < 350.0
    assert _best_ms("import agentnodes.kernel.agent.loop.core") < 350.0
    assert _best_ms("import agentnodes.interfaces.cli.__main__") < 350.0

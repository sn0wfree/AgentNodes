#!/usr/bin/env python
"""基准：入口 import 冷启动（2026-12-24，docs/design/import-cold-start-optimization-20261224.md）。

对每个入口用全新子进程 import 并取最优耗时，同时报告是否加载重模块
（httpx / rich / yaml / textual / click / pygments）。回归测试见
tests/test_import_cold_start.py。

用法::

    python scripts/dev/bench_import_cold_start.py
    python scripts/dev/bench_import_cold_start.py --runs 3
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC_DIR = ROOT / "src"
HEAVY = ("httpx", "rich", "yaml", "textual", "click", "pygments")

ENTRIES: list[tuple[str, str]] = [
    ("agentnodes (空包)", "import agentnodes"),
    ("foundation.llm", "import agentnodes.foundation.llm"),
    ("kernel.agent.context.core", "import agentnodes.kernel.agent.context.core"),
    ("kernel.session.service", "import agentnodes.kernel.session.service"),
    ("kernel.agent.loop.core", "import agentnodes.kernel.agent.loop.core"),
    ("kernel.agent.factory.chat_loop", "import agentnodes.kernel.agent.factory.chat_loop"),
    ("interfaces.cli", "import agentnodes.interfaces.cli"),
    ("interfaces.cli.__main__ (console 入口)", "import agentnodes.interfaces.cli.__main__"),
    ("interfaces.api.app", "import agentnodes.interfaces.api.app"),
    ("[baseline] httpx", "import httpx"),
    ("[baseline] textual.app", "import textual.app"),
    ("[baseline] rich.console", "import rich.console"),
]


def _probe(stmt: str) -> dict[str, object]:
    bootstrap = f"import sys; sys.path.insert(0, {str(SRC_DIR)!r})\n"
    code = (
        bootstrap
        + "import json, time\n"
        + "t = time.perf_counter()\n"
        + stmt + "\n"
        + "dt = (time.perf_counter() - t) * 1000\n"
        + f"print(json.dumps({{'ms': round(dt, 1), 'loaded': [m for m in {HEAVY!r} if m in sys.modules]}}))\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        cwd=str(ROOT),
    )
    if proc.returncode != 0:
        return {"ms": float("nan"), "loaded": [], "error": proc.stderr[-200:]}
    return json.loads(proc.stdout.strip().splitlines()[-1])


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--runs", type=int, default=2, help="每入口新进程次数（取最优）")
    args = ap.parse_args()
    print(f"{'入口':46s} {'ms(min)':>8s}  加载的重模块")
    print("-" * 90)
    for label, stmt in ENTRIES:
        results = [_probe(stmt) for _ in range(max(1, args.runs))]
        ok = [r for r in results if r.get('ms') == r.get('ms')]  # not nan
        best = min((float(r['ms']) for r in ok), default=float("nan"))
        loaded = sorted({m for r in ok for m in r.get("loaded", [])})
        print(f"{label:46s} {best:8.1f}  {', '.join(loaded) or '-'}")
    return 0


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())

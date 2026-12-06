# -*- coding: utf-8 -*-
"""Directional gate for ruff C901 ( McCabe complexity ) violations.

Why a baseline instead of zero: the tree currently carries a backlog of
C901 findings in historically complex modules. A hard zero gate would
block every batch until all of them are refactored; a directional gate
makes the backlog visible and stops it from growing, which is the same
policy already used by the collect anchor and the token-hygiene gate.

Usage:
    python scripts/arch/check_complexity_baseline.py
    python scripts/arch/check_complexity_baseline.py --update-anchor

The anchor is deliberately lowered by hand after each refactor batch so
the improvement cannot silently regress.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ANCHOR = ROOT / "tests" / "baselines" / "complexity_anchor.json"
TARGET = "src"


def _run_ruff() -> list[dict]:
    proc = subprocess.run(
        [sys.executable, "-m", "ruff", "check", TARGET,
         "--select", "C901", "--output-format", "json"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    try:
        data = json.loads(proc.stdout or "[]")
    except json.JSONDecodeError:
        print("[X] ruff returned unparseable output (rc=%d)" % proc.returncode)
        print((proc.stderr or proc.stdout or "")[:1500])
        raise SystemExit(1)
    if not isinstance(data, list):
        print("[X] unexpected ruff output shape")
        raise SystemExit(1)
    # A real ruff crash (bad config, missing module) must not look like zero
    # violations and silently pass the gate.
    if proc.returncode not in (0, 1):
        print("[X] ruff failed to run (rc=%d)" % proc.returncode)
        print((proc.stderr or "")[:1500])
        raise SystemExit(1)
    return data


def _current_count(items: list[dict]) -> int:
    return sum(1 for item in items if item.get("code") == "C901")


def _read_anchor() -> int:
    if not ANCHOR.exists():
        print("[X] anchor missing: %s" % ANCHOR)
        print("    run first: python scripts/arch/check_complexity_baseline.py --update-anchor")
        raise SystemExit(1)
    raw = json.loads(ANCHOR.read_text(encoding="utf-8"))
    value = raw.get("max_violations")
    if not isinstance(value, int) or value < 0:
        print("[X] anchor has no usable max_violations")
        raise SystemExit(1)
    return value


def main() -> int:
    items = _run_ruff()
    count = _current_count(items)

    if "--update-anchor" in sys.argv:
        ANCHOR.write_text(
            json.dumps({"max_violations": count}, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        print("[OK] complexity anchor written: %d" % count)
        return 0

    limit = _read_anchor()
    if count > limit:
        print("[X] C901 grew: %d > baseline %d" % (count, limit))
        for item in items:
            if item.get("code") != "C901":
                continue
            loc = item.get("location", {})
            name = item.get("filename", "").replace("\\", "/").split("/")[-1]
            print("    %s:%s  %s" % (name, loc.get("row"), item.get("message", "")))
        return 1

    if count < limit:
        print("[OK] C901: %d (baseline %d) - lower the anchor in a follow-up batch" % (count, limit))
    else:
        print("[OK] C901: %d (baseline %d)" % (count, limit))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

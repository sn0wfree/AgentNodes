# -*- coding: utf-8 -*-
"""Directional gate: a broad ``except`` with ``# noqa: BLE001`` must state a reason.

Why this gate exists
--------------------
``pyproject.toml`` selects ``BLE``, so ruff proves that every broad ``except``
carries a ``noqa``. Ruff cannot prove the ``noqa`` *says* anything: a bare
``# noqa: BLE001`` silences the rule while recording neither what is caught,
why the catch may be broad, nor what the handler does with the error.

This gate counts annotated broad handlers whose reason is missing or shorter
than ``MIN_REASON_CHARS`` and stops that count from growing. Each backfill
batch lowers the anchor by hand -- the same directional policy as
``check_complexity_baseline.py`` and ``check_collect_anchor.py``.

Scope matches ruff's lint scope (``src`` + ``scripts/arch``); ``testcase/`` and
``tests/attic/`` are excluded exactly as in ``pyproject.toml``.

Usage
-----
    python scripts/arch/check_broad_except.py
    python scripts/arch/check_broad_except.py --update-anchor
"""
from __future__ import annotations

import ast
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ANCHOR = ROOT / "tests" / "baselines" / "broad_except_anchor.json"
TARGETS = ("src", "scripts/arch")
MIN_REASON_CHARS = 12

_NOQA_RE = re.compile(
    r"#\s*noqa\b"
    r"(?:\s*:\s*(?P<codes>[A-Za-z0-9_]+(?:\s*,\s*[A-Za-z0-9_]+)*))?"
    r"(?P<rest>.*)$"
)


def caught_names(node: ast.ExceptHandler) -> list[str]:
    """Names in the ``except`` clause (``asyncio.CancelledError`` is not a Name)."""
    if isinstance(node.type, ast.Name):
        return [node.type.id]
    if isinstance(node.type, ast.Tuple):
        return [e.id for e in node.type.elts if isinstance(e, ast.Name)]
    return []


def audit_source(text: str, rel: str) -> list[dict]:
    """Violations in one file: annotated broad handlers without a usable reason."""
    violations: list[dict] = []
    try:
        tree = ast.parse(text)
    except SyntaxError as exc:
        violations.append({"rel": rel, "line": exc.lineno or 0, "reason": "", "kind": "syntax"})
        return violations
    lines = text.splitlines()
    for node in ast.walk(tree):
        if not isinstance(node, ast.ExceptHandler) or node.type is None:
            continue
        names = caught_names(node)
        if "Exception" not in names and "BaseException" not in names:
            continue
        if node.lineno > len(lines):
            continue
        match = _NOQA_RE.search(lines[node.lineno - 1])
        if match is None:
            continue  # unannotated: ruff's BLE001 owns that failure mode
        codes = match.group("codes")
        if codes is not None and "BLE001" not in [c.strip() for c in codes.split(",")]:
            continue  # a different rule's noqa; not this contract
        reason = match.group("rest").strip().lstrip(":—-,;").strip()
        if len(reason) < MIN_REASON_CHARS:
            violations.append({"rel": rel, "line": node.lineno, "reason": reason, "kind": "reason"})
    return violations


def collect() -> list[dict]:
    found: list[dict] = []
    for target in TARGETS:
        base = ROOT / target
        if not base.exists():
            print("[X] target missing: %s" % base)
            raise SystemExit(1)
        for path in sorted(base.rglob("*.py")):
            rel = path.relative_to(ROOT).as_posix()
            found.extend(audit_source(path.read_text(encoding="utf-8", errors="replace"), rel))
    return found


def read_anchor() -> dict:
    if not ANCHOR.exists():
        print("[X] anchor missing: %s" % ANCHOR)
        print("    run first: python scripts/arch/check_broad_except.py --update-anchor")
        raise SystemExit(1)
    try:
        raw = json.loads(ANCHOR.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print("[X] anchor unreadable: %s" % exc)
        raise SystemExit(1)
    value = raw.get("max_violations")
    if not isinstance(value, int) or value < 0:
        print("[X] anchor has no usable max_violations")
        raise SystemExit(1)
    if raw.get("min_reason_chars") != MIN_REASON_CHARS:
        print(
            "[X] anchor threshold %r != MIN_REASON_CHARS %d"
            % (raw.get("min_reason_chars"), MIN_REASON_CHARS)
        )
        print("    the anchor must be re-derived when the threshold changes")
        raise SystemExit(1)
    return raw


def main() -> int:
    violations = collect()

    if "--update-anchor" in sys.argv:
        ANCHOR.parent.mkdir(parents=True, exist_ok=True)
        ANCHOR.write_text(
            json.dumps(
                {"max_violations": len(violations), "min_reason_chars": MIN_REASON_CHARS},
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        print("[OK] broad-except anchor written: %d" % len(violations))
        return 0

    limit = read_anchor()["max_violations"]
    if len(violations) > limit:
        print("[X] noqa-without-reason grew: %d > baseline %d" % (len(violations), limit))
        for item in violations[:40]:
            reason = item["reason"] or "(empty)"
            print("    %s:%d  %s" % (item["rel"], item["line"], reason[:80]))
        if len(violations) > 40:
            print("    ... and %d more" % (len(violations) - 40))
        return 1

    if len(violations) < limit:
        print(
            "[OK] noqa-without-reason: %d (baseline %d) - lower the anchor in a follow-up batch"
            % (len(violations), limit)
        )
    else:
        print("[OK] noqa-without-reason: %d (baseline %d)" % (len(violations), limit))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

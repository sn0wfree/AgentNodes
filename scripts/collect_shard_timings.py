#!/usr/bin/env python
"""Build a `.shard-timings.json` of {relpath: total_seconds}.

Three sources:

1. **本地一次性采集**（默认）：跑 pytest --durations=0 --durations-min=0，
   解析文本输出。
2. **从 CI 单分片产物取**（--from-junit）：pytest 在 CI 里跑时输出 --junitxml，
   这里直接解析 XML（比解析文本稳）。
3. **合并多份分片产物**（--merge DIR）：把各分片/各 Python 版本的 JSON 合成一份
   全量基线（同一文件取**最慢**的那次——保守估计，LPT 装箱宁可高估）。

Used as the input to `pytest_shard.py --mode time-aware`. Run on a green tree;
flaky timing data is worse than no data.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from collections import defaultdict
from pathlib import Path

# pytest --durations=0 prints lines like:
#   0.12s call     tests/test_loop.py::test_foo
#   1.03s setup    tests/test_loop.py::test_bar
# We want to sum every duration line whose target is a tests/test_*.py node.
#
# **nodeid 里可能含空格**（参数化 id 形如 ``test_x[case one]``）⇒ nodeid
# 用「行尾全部」捕获，而不是 ``\S+``（否则这些行会被整条丢掉）。
DURATION_RE = re.compile(r"^\s*([\d.]+)s\s+(setup|call|teardown)\s+(\S.*?)\s*$")
NODE_FILE_RE = re.compile(r"^(tests/[^:]+)::")


def collect(root: Path, extra_args: list[str]) -> dict[str, float]:
    cmd = [
        sys.executable,
        "-m",
        "pytest",
        str(root),
        "--durations=0",
        # **pytest ≥ 9 的坑**：`--durations=0` 只表示「不截断条数」，**仍会
        # 隐藏 < 5ms 的时长**（输出尾部有 "N durations < 0.005s hidden"）。
        # 后果：一个文件里所有用例都快 ⇒ **一条时长行都没有** ⇒ 该文件在
        # 基线里**完全消失**，LPT 装箱时按默认 1.0s 计（把轻文件当重文件）。
        # 2026-12-04 实测：599 个测试文件里 **217 个**因此缺失（36%）。
        # `--durations-min=0` 把下限降到 0 ⇒ 全量条目可见。
        "--durations-min=0",
        "-q",
        "--no-header",
        # test_session_triggers.py is excluded by pytest_shard.py too —
        # known slow / flaky magnet, runs in its own nightly job instead.
        "--ignore=tests/test_session_triggers.py",
        # Don't bail on first failure: a single broken test would otherwise
        # leave 99% of files without timing data, defeating the whole point
        # of the collector.
        *extra_args,
    ]
    print(f"$ {' '.join(cmd)}", file=sys.stderr)
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")
    # parse stderr (pytest writes --durations to stderr)
    out = (proc.stderr or "") + "\n" + (proc.stdout or "")
    totals: dict[str, float] = defaultdict(float)
    for line in out.splitlines():
        m = DURATION_RE.match(line)
        if not m:
            continue
        seconds = float(m.group(1))
        nodeid = m.group(3)
        file_m = NODE_FILE_RE.match(nodeid)
        if not file_m:
            continue
        rel = file_m.group(1).replace("\\", "/")
        totals[rel] += seconds
    return dict(totals)


def collect_from_junit(path: Path) -> dict[str, float]:
    """从 pytest 的 --junitxml 产物取每文件耗时。

    **为什么走 XML 而不是文本**：CI 里 pytest 的输出被 tee 进日志（人要看），
    再去正则解析那段文本很脆；XML 是结构化的，且 pytest 官方输出。
    """
    totals: dict[str, float] = defaultdict(float)
    tree = ET.parse(path)
    for case in tree.iter("testcase"):
        rel = case.get("file") or ""
        if not rel:
            cls = case.get("classname") or ""
            parts = cls.split(".")
            if len(parts) >= 2 and parts[0] == "tests":
                rel = "tests/" + parts[1] + ".py"
        if not rel.startswith("tests/"):
            continue
        try:
            seconds = float(case.get("time") or 0.0)
        except ValueError:
            continue
        totals[rel.replace("\\", "/")] += seconds
    return dict(totals)


def merge(dumps: list[dict[str, float]]) -> dict[str, float]:
    """合并多份分片计时：同一文件取**最慢**的一次（保守估计）。

    **为什么取 max 而不是求和/平均**：同一文件在 4 个分片 × 3 个 Python 版本里
    各跑一次；求和会把同一文件算成 N 倍（装箱严重超估），平均会被最快的那次
    拉低（低估 ⇒ 墙钟超支）。取 max = 「这个文件最慢要多久」= 装箱要防的量。
    """
    merged: dict[str, float] = {}
    for one in dumps:
        for rel, seconds in one.items():
            if seconds > merged.get(rel, 0.0):
                merged[rel] = seconds
    return merged


def _report(out: Path, timings: dict[str, float], root: Path) -> None:
    out.write_text(json.dumps(timings, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    total = sum(timings.values())
    print(
        f"wrote {out} — {len(timings)} files, total {total:.1f}s "
        f"(max {max(timings.values(), default=0.0):.1f}s, "
        f"median {sorted(timings.values())[len(timings) // 2] if timings else 0.0:.1f}s)",
        file=sys.stderr,
    )
    # **覆盖率自检**（2026-12-04）：基线的价值全在「覆盖了多少文件」——
    # 缺条目的文件在 LPT 装箱里按默认 1.0s 计，成本模型直接失真。
    on_disk = {f"tests/{p.name}" for p in root.glob("test_*.py")}
    missing = sorted(on_disk - set(timings))
    print(
        f"coverage: {len(timings)}/{len(on_disk)} test files have timing data"
        + (f" — MISSING {len(missing)}: {missing[:5]}" if missing else " (complete)"),
        file=sys.stderr,
    )


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", default="tests")
    ap.add_argument("--output", default=".shard-timings.json")
    ap.add_argument("--from-junit", type=Path, default=None, help="从 pytest 的 junitxml 取耗时")
    ap.add_argument("--merge", type=Path, default=None, help="合并该目录下的 *.json 分片产物")
    ap.add_argument(
        "--extra",
        nargs=argparse.REMAINDER,
        default=[],
        help="extra args passed to pytest (after --)",
    )
    args = ap.parse_args()

    root = Path(args.root).resolve()
    if not root.exists():
        print(f"error: {root} does not exist", file=sys.stderr)
        return 1

    out = Path(args.output)

    if args.merge is not None:
        dumps = []
        for one in sorted(args.merge.glob("*.json")):
            try:
                dumps.append(json.loads(one.read_text(encoding="utf-8")))
            except Exception as exc:  # noqa: BLE001 — 一个坏文件不该毁掉整批
                print(f"warning: skip {one}: {exc}", file=sys.stderr)
        if not dumps:
            print(f"error: no *.json under {args.merge}", file=sys.stderr)
            return 1
        timings = merge(dumps)
        if not timings:
            print("warning: merged result is empty", file=sys.stderr)
            return 1
        _report(out, timings, root)
        return 0

    if args.from_junit is not None:
        if not args.from_junit.exists():
            print(f"error: {args.from_junit} does not exist", file=sys.stderr)
            return 1
        timings = collect_from_junit(args.from_junit)
        if not timings:
            print(
                "warning: no durations parsed from junit xml "
                f"({args.from_junit}); is it a pytest --junitxml report?",
                file=sys.stderr,
            )
            return 1
        _report(out, timings, root)
        return 0

    timings = collect(root, args.extra)
    if not timings:
        print(
            "warning: no durations parsed; is pytest installed and tests collecting?",
            file=sys.stderr,
        )
        return 1

    _report(out, timings, root)
    return 0


if __name__ == "__main__":
    sys.exit(main())

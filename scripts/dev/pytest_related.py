#!/usr/bin/env python
"""按改动挑出「本地该跑哪些测试」——替代本地全量。

**为什么**：全量测试已由 GitHub Actions 接管（`.github/workflows/tests.yml`：
push main 跑 3 版本 × 4 分片的全矩阵，PR 跑 3.12 单版本）。本地再跑一遍全量
既慢（本机串行全量实测 30-45 分钟）又和 CI 重复。

**怎么挑**（按改动文件 → 测试文件）：

1. 改的是 `tests/**.py` ⇒ 就是它自己；
2. 改的是 `src/**.py` ⇒ 按**模块名**匹配 `tests/test_<模块名>*.py`
   （本仓约定：`kernel/session/state/cache.py` ↔ `tests/test_cache_*.py`）；
   严格匹配（`test_<模块名>*`）没命中时才退回宽松包含匹配（宁可多跑，
   不可漏跑）；
3. 改的是 `scripts/**.py` ⇒ 带 `tests/test_scripts_arch.py`（门禁脚本的
   自测）。

**挑不出任何测试时** ⇒ 打印全量清单并说明「请跑全量（或让 CI 跑）」——不猜。

用法::

    python scripts/dev/pytest_related.py                 # 对比 origin/main
    python scripts/dev/pytest_related.py --base HEAD~3
    python scripts/dev/pytest_related.py --files a.py b.py
    python scripts/dev/pytest_related.py --print          # 只打印，不执行
"""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_BASE = "origin/main"


def git(*args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(ROOT), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if proc.returncode != 0:
        raise SystemExit(f"git {' '.join(args)} failed: {proc.stderr.strip()}")
    return proc.stdout


def changed_files(base: str) -> list[str]:
    """base..HEAD 的改动文件（含未提交的改动）。"""
    out = git("diff", "--name-only", base, "HEAD").splitlines()
    dirty = git("status", "--porcelain").splitlines()
    for line in dirty:
        name = line[3:].strip().strip('"')
        if name and name not in out:
            out.append(name)
    return [p.replace("\\", "/") for p in out if p]


def test_files() -> list[str]:
    return sorted(
        f"tests/{p.name}"
        for p in (ROOT / "tests").glob("test_*.py")
    )


def pick(changed: list[str], tests: list[str]) -> list[str]:
    """改动文件 → 该跑的测试文件。"""
    out: set[str] = set()
    for path in changed:
        if path.startswith("tests/") and path.endswith(".py"):
            out.add(path)
            continue
        if path.startswith("scripts/"):
            out.add("tests/test_scripts_arch.py")
            continue
        if not path.startswith("src/"):
            continue
        stem = Path(path).stem
        if stem == "__init__":
            continue
        strict = [t for t in tests if Path(t).stem.startswith("test_" + stem)]
        if strict:
            out.update(strict)
            continue
        loose = [t for t in tests if stem in Path(t).stem]
        out.update(loose)
    return sorted(out)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--base", default=DEFAULT_BASE, help="对比基点（默认 origin/main）")
    ap.add_argument("--files", nargs="*", help="直接给改动文件列表（不给就按 --base 算）")
    ap.add_argument("--print", action="store_true", help="只打印文件清单，不执行 pytest")
    ap.add_argument("--pytest-args", default="", help="传给 pytest 的额外参数")
    args = ap.parse_args(argv)

    changed = args.files or changed_files(args.base)
    if not changed:
        print("没有改动文件 ⇒ 无需跑测试（CI 会跑全量）")
        return 0

    picked = pick(changed, test_files())
    print(f"改动 {len(changed)} 个文件 ⇒ 本地该跑 {len(picked)} 个测试文件", file=sys.stderr)
    for path in changed:
        print(f"  改: {path}", file=sys.stderr)
    if not picked:
        print(
            "挑不出对应测试文件 ⇒ 请让 CI 跑全量（或本地跑 pytest tests）",
            file=sys.stderr,
        )
        return 1
    for path in picked:
        print(path, file=sys.stderr)
    if args.print:
        return 0
    cmd = [sys.executable, "-m", "pytest", *picked, "-q", "--tb=short"]
    if args.pytest_args:
        cmd.extend(args.pytest_args.split())
    print(f"$ {' '.join(cmd)}", file=sys.stderr)
    return subprocess.run(cmd, cwd=str(ROOT)).returncode


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""构建产物卫生检查 —— 「已删除的模块会不会混进构建产物」。

**为什么需要它**：setuptools 的 `build_py` 把 `src/` 拷进 `build/lib/`，但
**不清理**上一次构建留下的文件 ⇒ 源码里已删除的模块会以「幽灵条目」留在
wheel-from-tree 的产物里。

实测（干净树导出 + 注入两个源码中已不存在的模块后构建）：

| 链路 | 幽灵条目 |
|---|---|
| wheel-from-tree（`pip wheel .`） | **2**（已删除模块） |
| sdist | 0（sdist 不含 `build/` 成员） |
| wheel-from-sdist（`python -m build`） | 0 |

⇒ 污染只发生在 wheel-from-tree；本脚本负责把它**发现**出来，而不是靠人
对比条目数。

**两个方向**：

1. **残留**（构建前）：`build/lib/` 里存在、但 `src/` 里已不存在的文件
   ⇒ 会污染下一次构建。
2. **幽灵条目**（构建后）：wheel 内存在、但源码里已不存在的 `agentnodes/**.py`
   ⇒ 产物已经脏了。

用法::

    python scripts/arch/check_packaging_hygiene.py            # 查残留 + 查 dist/*.whl 幽灵
    python scripts/arch/check_packaging_hygiene.py --check-only  # 只查残留，不碰产物
    python scripts/arch/check_packaging_hygiene.py --clean      # 清理 build/lib 残留（非零退出仍保留）

退出码：0 = 干净；1 = 发现问题。
"""
from __future__ import annotations

import argparse
import re
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"
BUILD_LIB = ROOT / "build" / "lib"
DIST = ROOT / "dist"
#: 包名（`build/lib/<包名>/` ↔ `src/<包名>/`）。
PACKAGE_NAME = "agentnodes"


def _source_counterpart(path: Path) -> Path | None:
    """`build/lib/` 里的文件对应的源码位置（不存在则 None）。

    **映射口径**：`build_py` 把**包目录** `src/agentnodes/` 拷到 `build/lib/agentnodes/`
    ⇒ `build/lib/<rel>` 的源码对应物是 `src/<rel>`（不是 `src/agentnodes/<rel>`）。
    只处理包树内的文件：`build/lib/` 下别的顶层目录（data_files 等）不归本检查管。
    """
    try:
        rel = path.relative_to(BUILD_LIB).as_posix()
    except ValueError:
        return None
    if not rel.startswith(PACKAGE_NAME + "/"):
        return None
    return SRC / rel


def find_stale_build_residue() -> list[str]:
    """`build/lib/` 里存在、但源码里已不存在的文件（会污染下一次构建）。

    只看 `build/lib`（setuptools 的 `build_py` 输出目录）；`.py` 与数据文件
    都算——幽灵数据文件同样会进产物。
    """
    if not BUILD_LIB.is_dir():
        return []
    stale: list[str] = []
    for path in sorted(BUILD_LIB.rglob("*")):
        if not path.is_file():
            continue
        counterpart = _source_counterpart(path)
        if counterpart is None:
            continue
        if not counterpart.exists():
            stale.append(f"build/lib/{path.relative_to(BUILD_LIB).as_posix()}")
    return stale


def _current_version() -> str:
    """pyproject 里的当前版本（用于只扫**当前版本**的 wheel）。"""
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    match = re.search(r'(?m)^version\s*=\s*"([^"]+)"', text)
    return match.group(1) if match else ""


def find_ghost_entries_in_wheel(wheel: Path, src: Path | None = None) -> list[str]:
    """单个 wheel 里存在、但源码里已不存在的**包内文件**（产物已脏）。

    **不限于 `.py`**：陈旧残留同样会带进数据文件——实测注入
    `build/lib/agentnodes/interfaces/cli/tui/ghost_styles.tcss` 后，
    该 `.tcss` 确实出现在 wheel 里。只查 `.py` 会让数据文件幽灵
    逃过检测（假绿），而本仓随包数据文件（yaml/json/toml/tcss/md）占比很高。

    `__pycache__`/ `.pyc` 不算包内文件（构建期产物，非源码资产）。
    """
    if src is None:
        src = SRC
    ghosts: list[str] = []
    try:
        with zipfile.ZipFile(wheel) as zf:
            names = zf.namelist()
    except (OSError, zipfile.BadZipFile):
        return ghosts
    for name in names:
        if not name.startswith(PACKAGE_NAME + "/") or name.endswith("/"):
            continue
        if "__pycache__/" in name or name.endswith(".pyc"):
            continue
        rel = name[len(PACKAGE_NAME) + 1 :]
        if not (src / PACKAGE_NAME / rel).exists():
            ghosts.append(name)
    return ghosts


def find_ghost_entries_in_wheels() -> list[str]:
    """已构建 wheel 里存在、但源码里已不存在的包内文件（产物已脏）。

    **只扫当前版本的 wheel**：`dist/` 里可能有**旧版本**的产物，它包含当年
    存在、如今已删除的模块是正常的——那不是污染，是历史。
    判据：「当前版本」+「源码里已不存在」同时成立 ⇒ 才是污染。
    """
    ghosts: list[str] = []
    if not DIST.is_dir():
        return ghosts
    version = _current_version()
    for wheel in sorted(DIST.glob("*.whl")):
        if version and version not in wheel.name:
            continue  # 旧版本产物：不算污染
        for name in find_ghost_entries_in_wheel(wheel):
            ghosts.append(f"{wheel.name}:{name}")
    return ghosts


def clean_stale_build_residue() -> int:
    """删除 `build/lib/` 里的残留文件（只删源码中已不存在的那些）。

    只动 `build/`（可再生的构建缓存）；**不碰** `src/` 与任何源码资产。
    """
    stale = find_stale_build_residue()
    for item in stale:
        target = BUILD_LIB / item[len("build/lib/") :]
        try:
            target.unlink()
        except OSError as exc:
            print(f"  [X] 无法删除 {item}: {exc}", file=sys.stderr)
            return 1
        print(f"  已清理残留：{item}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="构建产物卫生检查")
    ap.add_argument("--check-only", action="store_true", help="只查 build/ 残留，不查已构建 wheel")
    ap.add_argument("--clean", action="store_true", help="清理 build/ 残留（发现问题仍返回 1）")
    args = ap.parse_args(argv)

    print("check_packaging_hygiene — 构建产物卫生")
    stale = find_stale_build_residue()
    if stale:
        print(f"  [X] build/lib 有 {len(stale)} 个源码中已不存在的残留：")
        for item in stale:
            print(f"      {item}")
    else:
        print("  [OK] build/lib 无残留")

    ghosts: list[str] = []
    if not args.check_only:
        ghosts = find_ghost_entries_in_wheels()
        if ghosts:
            print(f"  [X] 已构建 wheel 有 {len(ghosts)} 个源码中已不存在的幽灵条目：")
            for item in ghosts:
                print(f"      {item}")
        else:
            print("  [OK] dist/*.whl 无幽灵条目")

    if args.clean and stale:
        print("清理 build/lib 残留：")
        rc = clean_stale_build_residue()
        if rc != 0:
            return rc

    if stale or ghosts:
        print()
        print("→ 残留/幽灵来源：setuptools 的 build_py 不清理 build/lib，源码删除的模块会留下。")
        print("  清理：python scripts/arch/check_packaging_hygiene.py --clean")
        print("  构建（结构性免疫）：python scripts/dev/build_package.py（从 sdist 构建 wheel）")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

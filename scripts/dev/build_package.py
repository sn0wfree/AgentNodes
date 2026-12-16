#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""构建入口 —— 产物只反映**当前源码**（2026-12-09）。

**为什么不用 `pip wheel .` / `python -m build --wheel` 直接从源码树构建**：
setuptools 的 `build_py` 把 `src/` 拷进 `build/lib/`，但**不清理**上一次构建
留下的文件 ⇒ 源码里已删除的模块会以幽灵条目留在产物里。

实测（干净树导出 + 注入两个源码中已不存在的模块后构建）：

| 链路 | 幽灵条目 |
|---|---|
| wheel-from-tree（`pip wheel .`） | **2**（已删除模块） |
| sdist | 0（sdist 不含 `build/` 成员） |
| wheel-from-sdist | 0 |

⇒ **从 sdist 构建 wheel 是结构性免疫的**：sdist 不含 `build/` 成员，
解包出来的树里没有陈旧残留。

本脚本做四件事：

1. 清理 `build/lib/` 里的残留（当场暴露问题，不靠人对比条目数）；
2. 构建 sdist；
3. **从 sdist 解包到临时目录**构建 wheel ⇒ 产物只反映当前源码；
4. 复核产物里没有源码中已不存在的模块。

用法::

    python scripts/dev/build_package.py                # sdist + wheel → dist/
    python scripts/dev/build_package.py --out-dir DIR  # 指定输出目录

**离线**：只用 setuptools 自带的 `build_meta`，不需要网络。
"""
from __future__ import annotations

import argparse
import os
import sys
import tarfile
import tempfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"
DEFAULT_OUT = ROOT / "dist"

sys.path.insert(0, str(ROOT / "scripts" / "arch"))
from check_packaging_hygiene import (  # noqa: E402
    PACKAGE_NAME,
    clean_stale_build_residue,
    find_ghost_entries_in_wheel,
    find_stale_build_residue,
)

#: 输出目录里属于本项目的构建产物（可安全清理的陈旧产物）。
_ARTIFACT_SUFFIXES = (".whl", ".tar.gz", ".zip")


def _is_distribution_file(path: Path) -> bool:
    """像**分发包**的文件——`twine upload dist/*` 会把它当成分发包上传。

    `.tar.gz` 的 `suffix` 是 `.gz` ⇒ 用 `endswith` 判定而不是 `suffix`。
    """
    return path.is_file() and path.name.endswith(_ARTIFACT_SUFFIXES)


def ghost_entries_in_wheel(wheel: Path, src: Path = SRC) -> list[str]:
    """wheel 内存在、但源码里已不存在的**包内文件**（产物已脏）。

    **不限于 `.py`**：陈旧残留会带进数据文件（实测 `.tcss` 会进 wheel），
    只查 `.py` 会让数据文件幽灵逃过复核。
    """
    return find_ghost_entries_in_wheel(wheel, src)


def find_stale_output_artifacts(out_dir: Path) -> list[Path]:
    """输出目录里属于本项目的**陈旧构建产物**（可安全删除）。

    **只认本项目的产物**：`agentnodes-*.whl` / `agentnodes-*.tar.gz` 这类。
    输出目录里的其它文件（说明、笔记、别的项目的产物）**一律不碰** ——
    `--out-dir` 指错时不能把无辜文件删掉。
    """
    if not out_dir.is_dir():
        return []
    stale: list[Path] = []
    for path in sorted(out_dir.glob("*")):
        if not path.is_file():
            continue
        if not path.name.startswith(PACKAGE_NAME + "-"):
            continue
        if not path.name.endswith(_ARTIFACT_SUFFIXES):
            continue
        stale.append(path)
    return stale


def build(out_dir: Path, builder: Any = None) -> int:
    """构建 sdist + wheel（wheel 从 sdist 解包目录构建 ⇒ 免疫陈旧残留）。

    `builder` 可注入（测试用）：默认用 setuptools 自带的 `build_meta`（离线）。
    """
    if builder is None:
        from setuptools import build_meta as builder  # 离线：setuptools 自带

    out_dir.mkdir(parents=True, exist_ok=True)

    print("[0/5] 清理输出目录里的陈旧产物")
    # dist/ 里的旧 wheel（上一版本/上一次构建）会被 `twine upload dist/*` 一并扫走
    # ⇒ 发布出去的是陈旧产物。构建前只保留本次要发的两个文件。
    # **只删本项目的产物**（agentnodes-*.whl / *.tar.gz）：--out-dir 指错时
    # 不能把输出目录里的无辜文件删掉。
    stale_artifacts = find_stale_output_artifacts(out_dir)
    for path in stale_artifacts:
        path.unlink()
        print(f"  已清理陈旧产物：{path.name}")
    if not stale_artifacts:
        print("  无陈旧产物")

    print("[1/5] 清理 build/lib 残留")
    stale = find_stale_build_residue()
    if stale:
        print(f"  发现 {len(stale)} 个源码中已不存在的残留：")
        for item in stale:
            print(f"      {item}")
        rc = clean_stale_build_residue()
        if rc != 0:
            return rc
    else:
        print("  无残留")

    print("[2/5] 构建 sdist")
    sdist_name = builder.build_sdist(str(out_dir))
    sdist_path = out_dir / sdist_name
    print(f"  {sdist_path.name}")

    print("[3/5] 从 sdist 构建 wheel（结构性免疫陈旧残留）")
    with tempfile.TemporaryDirectory() as tmp:
        with tarfile.open(sdist_path) as tf:
            tf.extractall(tmp)
        extracted = Path(tmp) / sdist_name.removesuffix(".tar.gz")
        prev_cwd = Path.cwd()
        try:
            os.chdir(extracted)
            wheel_name = builder.build_wheel(str(out_dir))
        finally:
            os.chdir(prev_cwd)
    wheel_path = out_dir / wheel_name
    print(f"  {wheel_path.name}")

    print("[4/5] 复核产物无幽灵条目")
    ghosts = ghost_entries_in_wheel(wheel_path)
    if ghosts:
        print(f"  [X] wheel 内有 {len(ghosts)} 个源码中已不存在的模块：")
        for name in ghosts:
            print(f"      {name}")
        return 1
    print("  [OK] 无幽灵条目")

    print("[5/5] 复核输出目录：除本次产物外不得再有可分发文件")
    expected = {sdist_path.name, wheel_path.name}
    extra = sorted(
        p.name
        for p in out_dir.iterdir()
        if p.is_file() and p.name not in expected and _is_distribution_file(p)
    )
    if extra:
        print(f"  [X] 输出目录里还有 {len(extra)} 个本次构建之外的可分发文件：")
        for name in extra:
            print(f"      {name}")
        print("  ⇒ `twine upload dist/*` 会把它们一起发出去 ⇒ 请清掉后重建。")
        return 1
    print("  [OK] 输出目录里只有本次构建的产物")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="构建 sdist + wheel（产物只反映当前源码）")
    ap.add_argument("--out-dir", default=str(DEFAULT_OUT), help="输出目录（默认 dist/）")
    args = ap.parse_args(argv)
    out_dir = Path(args.out_dir).resolve()
    print(f"build_package — 输出到 {out_dir}")
    return build(out_dir)


if __name__ == "__main__":
    sys.exit(main())

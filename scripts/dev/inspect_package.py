#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""装包产物普查 —— 「这个 wheel 里到底有什么」。

**为什么需要它**：打包类缺陷只在**产物**里现形——源码树与全量 pytest 全绿，
装包后才发现资产丢了（`.tcss`/swarm preset/评测集都栽过这一类）。
本会话为此写过 25 个一次性探针脚本，每个都在重复「构建 -> 解包 -> 列举 ->
比对」；本脚本把这段固化成**可复用的盘点工具**，探针则各归其位（已归档）。

**与既有实现的关系（避免第二个事实源）**：
- 构建与陈旧产物清理复用 `scripts/dev/build_package.py`（从 sdist 构建）；
- 幽灵条目判定复用 `scripts/arch/check_packaging_hygiene.py`（同一套判据）。
- **本脚本不判定「某个资产该不该进包」**——那是
  `tests/test_package_data_assets.py` 的职责（它持有资产清单与声明口径）。
  本脚本只**报告事实**：wheel 里有什么、源码树里有什么、两者的差集。

**输出两个方向的差集**（都不需要解析打包声明，故与门禁不冲突）：
- **漏打包候选**：源码树里有、wheel 里没有的数据文件 ⇒ 值得查（可能是声明缺失，
  也可能是本来就该排除——判归属看测试里的资产清单）；
- **幽灵条目**：wheel 里有、源码树里已没有的数据文件 ⇒ 产物脏（陈旧 build/ 残留）。

用法::

    python scripts/dev/inspect_package.py                  # 构建一份 wheel 并普查
    python scripts/dev/inspect_package.py --wheel X.whl    # 普查已有 wheel
    python scripts/dev/inspect_package.py --out-dir DIR     # 构建产物放哪（默认临时目录）
    python scripts/dev/inspect_package.py --src DIR         # 对照哪棵源码树（默认仓库 src/）

退出码：0 = 无幽灵条目；1 = 有幽灵条目；2 = 用法错误。
"""
from __future__ import annotations

import argparse
import os
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "scripts"
PACKAGE_NAME = "agentnodes"

sys.path.insert(0, str(SCRIPTS / "arch"))
sys.path.insert(0, str(SCRIPTS / "dev"))

from check_packaging_hygiene import find_ghost_entries_in_wheel  # noqa: E402

# Windows 默认 GBK 控制台：非 GBK 字符会 UnicodeEncodeError 并让退出码变 1
# （看起来像「检查失败」）。新增脚本不要在 print() 里放 emoji。
try:
    sys.stdout.reconfigure(errors="replace")
except (AttributeError, OSError):
    pass


def _package_files(names: list) -> list:
    """wheel 里的**包内**文件（`agentnodes/**`），排除构建期产物。"""
    out = []
    for name in names:
        if not name.startswith(PACKAGE_NAME + "/") or name.endswith("/"):
            continue
        if "__pycache__/" in name or name.endswith(".pyc"):
            continue
        out.append(name)
    return out


def _data_rel_paths(pkg_files: list) -> list:
    """包内**数据**文件的**包内相对路径**（与源码树同口径）。

    `.py` 由包自身携带、不靠打包声明 ⇒ 不算数据文件。
    """
    prefix = PACKAGE_NAME + "/"
    out = []
    for name in pkg_files:
        if name.endswith(".py"):
            continue
        out.append(name[len(prefix):] if name.startswith(prefix) else name)
    return sorted(out)


def _source_data_files(src: Path) -> list:
    """源码树里的包内数据文件（**包内相对路径**，与 wheel 同口径）。"""
    pkg = src / PACKAGE_NAME
    if not pkg.is_dir():
        return []
    out = []
    for path in pkg.rglob("*"):
        if not path.is_file() or path.suffix == ".py":
            continue
        if "__pycache__" in path.parts:
            continue
        out.append(path.relative_to(pkg).as_posix())
    return sorted(out)


def census(wheel: Path, src: Path = None) -> dict:
    """普查一个 wheel：条目分布 + 与源码树的两个方向差集。

    返回的字典是**事实**，不含「该不该进包」的判断——那属于测试的资产清单。
    """
    if src is None:
        src = ROOT / "src"
    with zipfile.ZipFile(wheel) as zf:
        names = zf.namelist()

    pkg_files = _package_files(names)
    data_in_wheel = _data_rel_paths(pkg_files)
    data_in_source = _source_data_files(src)

    by_ext = {}
    for name in names:
        if name.endswith("/"):
            continue
        ext = Path(name).suffix or "<none>"
        by_ext[ext] = by_ext.get(ext, 0) + 1

    wheel_set = set(data_in_wheel)
    source_set = set(data_in_source)
    return {
        "wheel": str(wheel),
        "entries": len([n for n in names if not n.endswith("/")]),
        "by_ext": dict(sorted(by_ext.items())),
        "package_files": len(pkg_files),
        "data_files_in_wheel": data_in_wheel,
        "data_files_in_source": data_in_source,
        # 源码树里有、wheel 里没有 ⇒ 漏打包候选（是否该进包由测试的资产清单判）
        "missing_candidates": sorted(source_set - wheel_set),
        # wheel 里有、源码树里已没有 ⇒ 产物脏（陈旧 build/ 残留）
        # find_ghost_entries_in_wheel 的 src 参数是 **src 根**（它自己再拼包名）
        "ghosts": find_ghost_entries_in_wheel(wheel, src),
    }


def _print_report(report: dict) -> None:
    print("[inspect_package] 装包产物普查")
    print("  wheel          : " + report["wheel"])
    print("  条目总数       : " + str(report["entries"]))
    print("  包内文件       : " + str(report["package_files"]))
    exts = ", ".join(ext + " " + str(n) for ext, n in report["by_ext"].items())
    print("  按扩展名       : " + exts)
    print(
        "  数据文件       : wheel "
        + str(len(report["data_files_in_wheel"]))
        + " 个 / 源码树 "
        + str(len(report["data_files_in_source"]))
        + " 个"
    )
    missing = report["missing_candidates"]
    if missing:
        print("  [?] 漏打包候选 (" + str(len(missing)) + "，是否该进包看测试的资产清单):")
        for rel in missing:
            print("      " + PACKAGE_NAME + "/" + rel)
    else:
        print("  [OK] 漏打包候选 0 个")
    ghosts = report["ghosts"]
    if ghosts:
        print("  [X] 幽灵条目 (" + str(len(ghosts)) + "，产物脏——陈旧 build/ 残留):")
        for name in ghosts:
            print("      " + name)
    else:
        print("  [OK] 幽灵条目 0 个")


def _build_wheel(out_dir: Path) -> Path:
    """用仓库的构建入口产出一份 wheel（复用 build_package.py）。

    `build_package.build()` 构建 sdist 时要求 cwd 在项目根（setuptools 的
    build_meta 读当前目录的 pyproject）⇒ 这里显式切过去再切回来。
    """
    from build_package import build  # 延迟导入：sys.path 需先就位

    out_dir.mkdir(parents=True, exist_ok=True)
    prev_cwd = Path.cwd()
    try:
        os.chdir(ROOT)
        rc = build(out_dir)
    finally:
        os.chdir(prev_cwd)
    if rc != 0:
        raise SystemExit(rc)
    wheels = sorted(out_dir.glob("*.whl"))
    if not wheels:
        raise SystemExit("构建未产出 wheel")
    return wheels[-1]


def main(argv: list = None) -> int:
    ap = argparse.ArgumentParser(description="装包产物普查（wheel 里到底有什么）")
    ap.add_argument("--wheel", help="普查已有的 wheel（不给则先构建一份）")
    ap.add_argument(
        "--out-dir",
        help="构建产物放哪（默认系统临时目录，不污染工作树）",
    )
    ap.add_argument(
        "--src",
        help="对照哪棵源码树（默认仓库 src/）",
    )
    args = ap.parse_args(argv)

    tmp_dir = None
    try:
        if args.wheel:
            wheel = Path(args.wheel).resolve()
            if not wheel.is_file():
                print("[X] wheel 不存在: " + str(wheel))
                return 2
        else:
            if args.out_dir:
                out_dir = Path(args.out_dir).resolve()
            else:
                tmp_dir = tempfile.TemporaryDirectory(prefix="inspect-pkg-")
                out_dir = Path(tmp_dir.name)
            wheel = _build_wheel(out_dir)

        src = Path(args.src).resolve() if args.src else ROOT / "src"
        report = census(wheel, src)
        _print_report(report)
        return 1 if report["ghosts"] else 0
    finally:
        if tmp_dir is not None:
            tmp_dir.cleanup()


if __name__ == "__main__":
    sys.exit(main())

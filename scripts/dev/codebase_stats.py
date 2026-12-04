# -*- coding: utf-8 -*-
"""codebase_stats — 代码体量盘点（开发辅助，**非门禁**）。

为什么存在
----------
代码体量数字在这仓里被反复引用（README / 架构图 / 框架文档 / 评审结论），
但历史上**没有统一的量法**：有人用 PowerShell、有人用 ``wc -l``、有人用
Python ``readlines()``，同一天的同一棵树能算出三个数。2026-12-04 一次代码
梳理里就出现过：手工统计 474 文件 / 100,306 行，而架构门禁实测
473 文件 / 101,431 行——差 1,125 行，根因是统计口径不同（``Measure-Object
-Line`` 不计空行、``splitlines()`` 对 ``\\x85`` / ``\\u2028`` 也切分）。

本工具把口径**钉死成架构门禁那一套**并把量法公开：

1. **层归属**：唯一事实源 ``scripts/arch/layer_matrix.py::resolve_layer``
   （最长前缀匹配）。不自己写第二份层表。
2. **行数**：``read_text(encoding="utf-8", errors="replace").splitlines()``
   ——与 ``check_framework_numbers._layer_totals`` / ``sync_architecture_diagram``
   完全一致。
3. **文件范围**：``src/**/*.py``，跳过 ``__pycache__``。

因此本工具的 ``layers`` 段数字 **必须**与架构门禁输出逐项相等；
``tests/test_codebase_stats.py`` 把这条钉成断言（口径漂了就红）。

不做门禁
--------
它**永远退出 0**（用法错误除外）——它是盘点器不是裁判，结论要人看。
真要判定「漂了」，用 ``scripts/arch/sync_architecture_diagram.py``。

用法
----
::

    python scripts/dev/codebase_stats.py                  # 全量报告（人读）
    python scripts/dev/codebase_stats.py --section layers # 只看层体量
    python scripts/dev/codebase_stats.py --json           # 机器可读（UTF-8 JSON）
    python scripts/dev/codebase_stats.py --top 25         # 大文件榜条数
    python scripts/dev/codebase_stats.py --root D:\\some\\checkout

段名：layers · packages · files · tests · frontend · all（默认 all）
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

# layer_matrix 是 arch/ 下的唯一层归属事实源；scripts/ 不是包，用路径引入
# （与 scripts/arch/check_framework_numbers.py 同一手法）。
ARCH_DIR = Path(__file__).resolve().parents[1] / "arch"
if str(ARCH_DIR) not in sys.path:
    sys.path.insert(0, str(ARCH_DIR))

import layer_matrix as lm  # noqa: E402

#: 层 → 物理目录（与 scripts/arch/check_framework_numbers.py::LAYERS 同源）
LAYERS: dict[str, str] = {
    "L1": "interfaces",
    "L2": "apps",
    "L3": "kernel",
    "L4": "foundation",
}

#: 门禁口径的层外目录：evals 登记在 L3 记账位（layer_matrix 内已登记）
EVALS_DIR = "evals"

DEFAULT_ROOT = Path(__file__).resolve().parents[2]

SECTIONS = ("layers", "packages", "files", "tests", "frontend")


# ── 基础量法（口径唯一出口）────────────────────────────────────────────


def read_lines(path: Path) -> int:
    """一个源文件的行数。口径：read_text(utf-8, errors=replace).splitlines()。"""
    try:
        return len(path.read_text(encoding="utf-8", errors="replace").splitlines())
    except OSError:
        return 0


def iter_py_files(root: Path) -> list[Path]:
    """root 下所有 .py（跳过 __pycache__），稳定排序。"""
    if not root.exists():
        return []
    return sorted(
        (p for p in root.rglob("*.py") if "__pycache__" not in p.parts),
        key=lambda p: p.as_posix(),
    )


def module_of(path: Path, src_root: Path) -> str:
    """相对 src/ 的模块名（``__init__`` 归父包），与 layer_matrix.module_name 同义。"""
    rel = path.relative_to(src_root).with_suffix("")
    parts = [p for p in rel.parts if p != "__init__"]
    return ".".join(parts)


# ── 各段采集 ───────────────────────────────────────────────────────


def collect_layers(root: Path) -> dict:
    """层体量：文件数 / 行数 / 未登记文件。

    口径与 ``scripts/arch/`` 门禁一致（层归属查 layer_matrix，行数查 splitlines）。
    ``unassigned`` 是**本工具特有的增量**：它列出「在任何层都判不出归属」的
    文件（如包根 ``__init__.py``、包内 ``scripts/``）——门禁只统计已登记的部分，
    差额就落在这里，列出来才能解释「为什么两个数字对不上」。
    """
    src = root / "src"
    layers = {key: {"dir": dirname, "files": 0, "lines": 0} for key, dirname in LAYERS.items()}
    unassigned: list[dict] = []

    for path in iter_py_files(src):
        module = module_of(path, src)
        layer = lm.resolve_layer(module)
        lines = read_lines(path)
        if layer in layers:
            layers[layer]["files"] += 1
            layers[layer]["lines"] += lines
        else:
            unassigned.append({"module": module, "path": path.relative_to(src).as_posix(), "lines": lines})

    total_files = sum(v["files"] for v in layers.values())
    total_lines = sum(v["lines"] for v in layers.values())
    unassigned.sort(key=lambda d: -d["lines"])
    return {
        "layers": layers,
        "total": {"files": total_files, "lines": total_lines},
        "unassigned": unassigned,
        "unassigned_total": {"files": len(unassigned), "lines": sum(d["lines"] for d in unassigned)},
    }


def collect_packages(root: Path) -> dict:
    """各层目录的**二级**分解：子包 + 平铺文件。"""
    pkg_root = root / "src" / "agentnodes"
    out: dict[str, list[dict]] = {}
    targets = [(dirname, pkg_root / dirname) for dirname in LAYERS.values()]
    targets.append((EVALS_DIR, pkg_root / EVALS_DIR))
    for label, path in targets:
        if not path.exists():
            continue
        rows: list[dict] = []
        for sub in sorted(p for p in path.iterdir() if p.is_dir()):
            if sub.name == "__pycache__":
                continue
            files = iter_py_files(sub)
            if not files:
                continue
            rows.append({
                "name": sub.name,
                "files": len(files),
                "lines": sum(read_lines(f) for f in files),
            })
        loose = [p for p in sorted(path.glob("*.py")) if p.is_file()]
        if loose:
            rows.append({
                "name": "(loose files)",
                "files": len(loose),
                "lines": sum(read_lines(f) for f in loose),
            })
        rows.sort(key=lambda r: -r["lines"])
        out[label] = rows
    return out


def collect_largest_files(root: Path, top: int) -> list[dict]:
    """最大的 N 个源文件（体量集中度）。"""
    pkg_root = root / "src" / "agentnodes"
    rows = [
        {"path": p.relative_to(pkg_root).as_posix(), "lines": read_lines(p)}
        for p in iter_py_files(pkg_root)
    ]
    rows.sort(key=lambda r: (-r["lines"], r["path"]))
    return rows[:top]


def collect_tests(root: Path) -> dict:
    """测试与文档规模。

    ``attic`` 是冻结档（旧测试档案，部分文件语法都不完整、不被 pytest 收集），
    单列而不混进主口径——否则测试规模会被高估。
    """
    tests_root = root / "tests"
    all_py = iter_py_files(tests_root)
    attic = [p for p in all_py if "attic" in p.parts]
    live = [p for p in all_py if "attic" not in p.parts]
    named = [p for p in live if p.name.startswith("test_")]
    golden = iter_py_files(root / "testcase" / "tests")
    return {
        "tests_all": {"files": len(all_py), "lines": sum(read_lines(p) for p in all_py)},
        "tests_live": {"files": len(live), "lines": sum(read_lines(p) for p in live)},
        "tests_attic": {"files": len(attic), "lines": sum(read_lines(p) for p in attic)},
        "tests_named": {"files": len(named), "lines": sum(read_lines(p) for p in named)},
        "testcase_tests": {"files": len(golden), "lines": sum(read_lines(p) for p in golden)},
        "docs_design_md": len(list((root / "docs" / "design").rglob("*.md"))),
        "docs_md": len(list((root / "docs").rglob("*.md"))),
        "arch_gates": len(list((root / "scripts" / "arch").glob("*.py"))),
    }


def collect_frontend(root: Path) -> dict:
    """前端源码体量（ts/tsx，按 src 的一级子目录）。"""
    src = root / "webui" / "frontend" / "src"
    rows: list[dict] = []
    if not src.exists():
        return {"total": {"files": 0, "lines": 0}, "dirs": rows}
    total_files = 0
    total_lines = 0
    for sub in sorted(p for p in src.iterdir() if p.is_dir()):
        if sub.name == "__pycache__":
            continue
        files = [p for p in sub.rglob("*") if p.is_file() and p.suffix in (".ts", ".tsx")]
        if not files:
            continue
        lines = sum(read_lines(p) for p in files)
        rows.append({"name": sub.name, "files": len(files), "lines": lines})
        total_files += len(files)
        total_lines += lines
    rows.sort(key=lambda r: -r["lines"])
    return {"total": {"files": total_files, "lines": total_lines}, "dirs": rows}


# ── 报告渲染（人读）─────────────────────────────────────────────────


def _rule(title: str) -> str:
    return f"\n=== {title} " + "=" * max(4, 66 - len(title))


def render_layers(data: dict) -> str:
    out = [_rule("layers / 层体量（口径=arch 门禁）")]
    out.append(f"{'层':4s} {'目录':12s} {'文件':>6s} {'行数':>10s}")
    for key, info in data["layers"].items():
        out.append(f"{key:4s} {info['dir']:12s} {info['files']:6d} {info['lines']:10,d}")
    total = data["total"]
    out.append(f"{'合计':4s} {'(已登记层)':12s} {total['files']:6d} {total['lines']:10,d}")
    ua = data["unassigned_total"]
    out.append(f"{'层外':4s} {'(未登记)':12s} {ua['files']:6d} {ua['lines']:10,d}")
    for item in data["unassigned"]:
        out.append(f"     - {item['path']} ({item['lines']:,} 行)")
    return "\n".join(out)


def render_packages(data: dict) -> str:
    out = [_rule("packages / 子包分解")]
    for label, rows in data.items():
        out.append(f"\n-- {label}")
        for row in rows:
            out.append(f"   {row['name']:24s} {row['files']:4d} files {row['lines']:8,d} lines")
    return "\n".join(out)


def render_files(data: list[dict]) -> str:
    out = [_rule("files / 最大的源文件（体量集中度）")]
    for row in data:
        out.append(f"   {row['lines']:6,d}  {row['path']}")
    return "\n".join(out)


def render_tests(data: dict) -> str:
    out = [_rule("tests / 测试与文档规模")]
    for key in ("tests_all", "tests_live", "tests_attic", "tests_named", "testcase_tests"):
        info = data[key]
        out.append(f"   {key:16s} {info['files']:4d} files {info['lines']:9,d} lines")
    out.append(f"   {'docs/design':16s} {data['docs_design_md']:4d} md")
    out.append(f"   {'docs (all)':16s} {data['docs_md']:4d} md")
    out.append(f"   {'arch gates':16s} {data['arch_gates']:4d} scripts")
    return "\n".join(out)


def render_frontend(data: dict) -> str:
    out = [_rule("frontend / 前端体量（ts/tsx）")]
    total = data["total"]
    out.append(f"   {'合计':24s} {total['files']:4d} files {total['lines']:8,d} lines")
    for row in data["dirs"]:
        out.append(f"   {row['name']:24s} {row['files']:4d} files {row['lines']:8,d} lines")
    return "\n".join(out)


RENDERERS = {
    "layers": render_layers,
    "packages": render_packages,
    "files": render_files,
    "tests": render_tests,
    "frontend": render_frontend,
}


def collect_all(root: Path, top: int) -> dict:
    """全量采集（JSON 模式的唯一数据源）。"""
    return {
        "root": str(root),
        "layers": collect_layers(root),
        "packages": collect_packages(root),
        "files": collect_largest_files(root, top),
        "tests": collect_tests(root),
        "frontend": collect_frontend(root),
    }


# ── CLI ────────────────────────────────────────────────────────────


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="代码体量盘点（dev 辅助，非门禁）")
    ap.add_argument("--root", default=str(DEFAULT_ROOT), help="仓库根（默认=本脚本上溯两级）")
    ap.add_argument("--section", default="all",
                    help="段名，逗号分隔：" + " · ".join(SECTIONS) + " · all")
    ap.add_argument("--top", type=int, default=15, help="大文件榜条数（默认 15）")
    ap.add_argument("--json", action="store_true", help="输出 JSON（UTF-8）而不是人读报告")
    args = ap.parse_args(argv)

    root = Path(args.root).resolve()
    if not (root / "src").exists():
        print(f"[X] {root} 下没有 src/，不是仓库根")
        return 2

    wanted = [s.strip() for s in args.section.split(",") if s.strip()]
    unknown = [s for s in wanted if s not in SECTIONS and s != "all"]
    if unknown:
        print(f"[X] 未知段名：{unknown}；可选：" + " · ".join(SECTIONS) + " · all")
        return 2
    if "all" in wanted or not wanted:
        wanted = list(SECTIONS)

    if args.json:
        data = collect_all(root, args.top)
        if wanted != list(SECTIONS):
            data = {k: v for k, v in data.items() if k in wanted}
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return 0

    print(f"仓库根：{root}")
    print("口径：层归属=layer_matrix.resolve_layer；行数=read_text(utf-8).splitlines()")
    if "layers" in wanted:
        print(render_layers(collect_layers(root)))
    if "packages" in wanted:
        print(render_packages(collect_packages(root)))
    if "files" in wanted:
        print(render_files(collect_largest_files(root, args.top)))
    if "tests" in wanted:
        print(render_tests(collect_tests(root)))
    if "frontend" in wanted:
        print(render_frontend(collect_frontend(root)))
    return 0


if __name__ == "__main__":
    # Windows 控制台是 GBK(cp936)：非 GBK 字符会 UnicodeEncodeError。
    # scripts/README.md「Windows 控制台编码」一节要求 arch/ 脚本兜底，dev/ 同样适用。
    try:
        sys.stdout.reconfigure(errors="replace")
    except (AttributeError, ValueError):
        pass
    raise SystemExit(main())

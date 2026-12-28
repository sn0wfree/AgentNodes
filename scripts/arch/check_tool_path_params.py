# -*- coding: utf-8 -*-
"""check_tool_path_params — BaseTool 路径参数声明门禁（P1-04 / R-019）。

为什么存在：权限层的路径目标提取此前只认少数工具，list/grep/后台命令
等各自为政；1-3 改为「工具在类上声明 path_params，evaluator 按声明
泛化提取」。本门禁钉住声明本身：

    BaseTool（含传递子类）的 execute 显式参数名只要像路径
    （path / file_path / source_file / cwd / log / pathspec / dir ...），
    就必须被该类的 path_params 元组覆盖（可继承父类声明）。

用法：
    python scripts/arch/check_tool_path_params.py             # 判定
    python scripts/arch/check_tool_path_params.py --report    # 打印全表
    python scripts/arch/check_tool_path_params.py --selftest  # 注入违规工具自检
    python scripts/arch/check_tool_path_params.py --root DIR  # 扫描指定源码根
"""
from __future__ import annotations

import argparse
import ast
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(errors="replace")

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
DEFAULT_SRC = ROOT / "src" / "agentnodes"

# 明确属于路径/文件系统位置的参数名（小写）
_EXACT_NAMES = frozenset({
    "path", "paths", "file", "files", "filename", "filepath", "file_path",
    "source_file", "cwd", "log", "pathspec", "dir", "dirs", "directory",
    "root", "folder", "workdir", "target_path", "config_path", "output_path",
    "input_path", "save_path",
})

# 按 '_' 分词后命中即视为路径类（覆盖 *_path / *_file / source_file 等）
_PATH_TOKENS = frozenset({
    "path", "paths", "filepath", "filename", "cwd", "pathspec", "dir", "folder",
})

_SKIP_PARAMS = frozenset({"self", "cls", "ctx"})


def looks_like_path_param(name: str) -> bool:
    """参数名是否属于路径类。"""
    lower = name.lower()
    if lower in _EXACT_NAMES:
        return True
    tokens = [t for t in lower.split("_") if t]
    if any(t in _PATH_TOKENS for t in tokens):
        return True
    return "file" in tokens


@dataclass
class Violation:
    where: str
    tool: str
    detail: str


@dataclass
class Report:
    tools: int = 0
    path_params_seen: int = 0
    violations: list[Violation] = field(default_factory=list)
    rows: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.violations


@dataclass
class _ClassInfo:
    name: str
    file: Path
    node: ast.ClassDef
    bases: list[str]
    declared: set[str] | None = None
    declared_bad: str = ""


def _base_name(expr: ast.expr) -> str:
    if isinstance(expr, ast.Name):
        return expr.id
    if isinstance(expr, ast.Attribute):
        return expr.attr
    if isinstance(expr, ast.Subscript):
        return _base_name(expr.value)
    return ""


def _extract_declared(cls: _ClassInfo) -> None:
    for stmt in cls.node.body:
        target = None
        value = None
        if isinstance(stmt, ast.Assign):
            if len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name):
                target = stmt.targets[0].id
                value = stmt.value
        elif isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
            target = stmt.target.id
            value = stmt.value
        if target != "path_params" or value is None:
            continue
        try:
            literal = ast.literal_eval(value)
        except (ValueError, SyntaxError):
            cls.declared = set()
            cls.declared_bad = "path_params 必须是字符串字面量元组/列表"
            return
        if not isinstance(literal, (tuple, list)) or not all(
            isinstance(item, str) for item in literal
        ):
            cls.declared = set()
            cls.declared_bad = "path_params 必须是字符串字面量元组/列表"
            return
        cls.declared = set(literal)


def _collect(src_root: Path) -> tuple[list[_ClassInfo], dict[str, list[_ClassInfo]]]:
    classes: list[_ClassInfo] = []
    for py in sorted(src_root.rglob("*.py")):
        try:
            tree = ast.parse(py.read_text(encoding="utf-8"), filename=str(py))
        except (OSError, SyntaxError, UnicodeDecodeError):
            continue
        for node in ast.walk(tree):
            if not isinstance(node, ast.ClassDef):
                continue
            info = _ClassInfo(
                name=node.name,
                file=py,
                node=node,
                bases=[b for b in (_base_name(x) for x in node.bases) if b],
            )
            _extract_declared(info)
            classes.append(info)
    by_name: dict[str, list[_ClassInfo]] = {}
    for info in classes:
        by_name.setdefault(info.name, []).append(info)
    return classes, by_name


def _is_tool_class(
    info: _ClassInfo,
    tool_names: set[str],
) -> bool:
    return any(base == "BaseTool" or base in tool_names for base in info.bases)


def _tool_name_set(classes: list[_ClassInfo]) -> set[str]:
    names: set[str] = set()
    changed = True
    while changed:
        changed = False
        for info in classes:
            if info.name in names:
                continue
            if any(base == "BaseTool" or base in names for base in info.bases):
                names.add(info.name)
                changed = True
    return names


def _effective_declared(
    info: _ClassInfo,
    by_name: dict[str, list[_ClassInfo]],
    seen: set[str] | None = None,
) -> tuple[set[str], str]:
    if info.declared is not None:
        return set(info.declared), info.declared_bad
    seen = seen or set()
    if info.name in seen:
        return set(), ""
    seen.add(info.name)
    for base in info.bases:
        if base == "BaseTool":
            continue
        for parent in by_name.get(base, []):
            declared, bad = _effective_declared(parent, by_name, seen)
            if declared or bad:
                return declared, bad
    return set(), ""


def _execute_path_params(node: ast.ClassDef) -> list[tuple[str, int]]:
    found: list[tuple[str, int]] = []
    for stmt in node.body:
        if not isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if stmt.name != "execute":
            continue
        args = stmt.args
        all_args = list(args.posonlyargs) + list(args.args) + list(args.kwonlyargs)
        for arg in all_args:
            if arg.arg in _SKIP_PARAMS:
                continue
            if looks_like_path_param(arg.arg):
                found.append((arg.arg, arg.lineno))
    return found


def check(src_root: Path | None = None, *, report_mode: bool = False) -> Report:
    root = src_root or DEFAULT_SRC
    classes, by_name = _collect(root)
    tool_names = _tool_name_set(classes)
    rep = Report()
    for info in classes:
        if not _is_tool_class(info, tool_names):
            continue
        rep.tools += 1
        path_params = _execute_path_params(info.node)
        if not path_params:
            continue
        declared, bad = _effective_declared(info, by_name)
        rel = info.file.relative_to(root).as_posix() if info.file.is_relative_to(root) else str(info.file)
        if bad:
            rep.violations.append(Violation(
                where=f"{rel}:{info.node.lineno}::{info.name}",
                tool=info.name,
                detail=bad,
            ))
        for param, lineno in path_params:
            rep.path_params_seen += 1
            rep.rows.append(
                f"{rel}:{lineno} {info.name}.{param} -> declared={sorted(declared)}"
            )
            if param not in declared:
                rep.violations.append(Violation(
                    where=f"{rel}:{lineno}::{info.name}",
                    tool=info.name,
                    detail=(
                        f"execute 参数 {param!r} 是路径类，但类上 path_params "
                        f"未声明（当前={sorted(declared)}）"
                    ),
                ))
    return rep


def _print_report(rep: Report) -> None:
    print(f"tools scanned: {rep.tools}, path params seen: {rep.path_params_seen}")
    if rep.rows:
        for row in rep.rows:
            print(f"  {row}")


def _selftest() -> int:
    failures: list[str] = []
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "bad_tools.py").write_text(
            "from agentnodes.kernel.agent.tools.core import BaseTool\n"
            "class BadPathTool(BaseTool):\n"
            "    name = 'bad_path'\n"
            "    def execute(self, ctx, source_file: str):\n"
            "        return source_file\n",
            encoding="utf-8",
        )
        rep = check(root)
        if rep.ok:
            failures.append("未声明的路径参数工具未被判红")
        elif not any("source_file" in v.detail for v in rep.violations):
            failures.append(f"违规详情未指出参数名: {rep.violations}")
        if rep.tools != 1:
            failures.append(f"工具计数错误: {rep.tools}")

        (root / "bad_tools.py").write_text(
            "from agentnodes.kernel.agent.tools.core import BaseTool\n"
            "class GoodPathTool(BaseTool):\n"
            "    name = 'good_path'\n"
            "    path_params = ('source_file', 'cwd')\n"
            "    def execute(self, ctx, source_file: str, cwd: str = '.'):\n"
            "        return source_file\n",
            encoding="utf-8",
        )
        rep = check(root)
        if not rep.ok:
            failures.append(f"已声明工具被误报: {[v.detail for v in rep.violations]}")

        (root / "child_tools.py").write_text(
            "from agentnodes.kernel.agent.tools.core import BaseTool\n"
            "class ParentTool(BaseTool):\n"
            "    name = 'parent'\n"
            "    path_params = ('path',)\n"
            "    def execute(self, ctx, path: str):\n"
            "        return path\n"
            "class ChildTool(ParentTool):\n"
            "    name = 'child'\n"
            "    def execute(self, ctx, path: str, log: str = 'x'):\n"
            "        return path + log\n",
            encoding="utf-8",
        )
        rep = check(root)
        if rep.ok:
            failures.append("传递子类未声明 log 路径参数未被判红")
        elif not any("log" in v.detail for v in rep.violations):
            failures.append(f"子类违规未指向 log: {rep.violations}")

    if failures:
        print("[X] selftest FAILED")
        for item in failures:
            print(f"    - {item}")
        return 1
    print("[OK] selftest passed (3 assertions)")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--report", action="store_true", help="打印全表，不判定")
    ap.add_argument("--selftest", action="store_true", help="注入违规工具自检")
    ap.add_argument("--root", type=Path, default=None, help="扫描源码根目录")
    args = ap.parse_args(argv)

    if args.selftest:
        return _selftest()

    rep = check(args.root)
    _print_report(rep)
    if args.report:
        print(f"violations: {len(rep.violations)} (report mode, no verdict)")
        return 0
    if rep.ok:
        print()
        print("[OK] tool path params: all declared")
        return 0
    print()
    print("=== violations ===")
    for v in rep.violations:
        print(f"  [X] {v.where}: {v.detail}")
    print()
    print(f"[X] {len(rep.violations)} violation(s)")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())

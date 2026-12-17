#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""代码复用 / class 化候选的只读测量工具（配 docs/design/code-reuse-and-class-refactoring-survey-20261209.md）。

为什么需要它：
    梳理文档里的数字（层体量 / 重复组 / class 化候选）必须**可复现**。
    并行会话会持续提交 src/ 改动，工作树上的数字会漂 —— 所以工具接受
    一个仓库根路径入参，让人在**固定 commit 的干净树**上跑出同一组数字。

用法：
    python scripts/dev/reuse_probe.py                 # 测当前工作树
    git worktree add <路径> <commit> --detach         # 固定 commit
    python scripts/dev/reuse_probe.py <那个路径>       # 在干净树上测

口径（与文档 §7 一致）：
    1. 层体量：layer_matrix.resolve_layer 判层，与 sync_architecture_diagram.py 同算法；
    2. 重复组：函数体剥 docstring 后 ast.dump —— exact 保留常量 / skeleton 常量归一化；
    3. class 化候选：模块级函数中，剔除「文件外被引用」「注册表成员」「带装饰器」三类。

只读：不写任何文件，不改任何源码。
"""
from __future__ import annotations

import ast
import collections
import json
import sys
from pathlib import Path

ROOT = Path(sys.argv[1] if len(sys.argv) > 1 else Path(__file__).resolve().parents[2]).resolve()
sys.path.insert(0, str(ROOT / "scripts" / "arch"))

import layer_matrix as lm  # noqa: E402

LAYERS = ("interfaces", "apps", "kernel", "foundation")


def _layer_of(rel: str) -> str:
    parts = Path(rel).parts
    rest = parts[parts.index("agentnodes") + 1:] if "agentnodes" in parts else parts
    return rest[0] if rest and rest[0] in LAYERS else "other"


def _dump(node: ast.AST) -> str:
    return ast.dump(node, annotate_fields=False, include_attributes=False)


def _normalize_constants(node: ast.AST) -> ast.AST:
    for item in ast.walk(node):
        if isinstance(item, ast.Constant) and not isinstance(item.value, (bool, type(None))):
            item.value = "C"
    return node


def _is_trivial(body: list[ast.stmt]) -> bool:
    """空壳函数体：`pass` / `...` / `return None` / 裸 raise。"""
    if not body:
        return True
    if len(body) > 1:
        return False
    first = body[0]
    if isinstance(first, ast.Pass):
        return True
    if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
        return True
    if isinstance(first, ast.Return):
        value = first.value
        if value is None or (isinstance(value, ast.Constant) and value.value is None):
            return True
    return isinstance(first, ast.Raise)


def _strip_docstring(body: list[ast.stmt]) -> list[ast.stmt]:
    if (
        body
        and isinstance(body[0], ast.Expr)
        and isinstance(body[0].value, ast.Constant)
        and isinstance(body[0].value.value, str)
    ):
        return body[1:]
    return body


def _collect_sources() -> tuple[dict[str, ast.Module], list[Path]]:
    files = [
        f
        for f in (ROOT / "src" / "agentnodes").rglob("*.py")
        if "__pycache__" not in f.parts
    ]
    trees: dict[str, ast.Module] = {}
    for path in files:
        try:
            trees[str(path.relative_to(ROOT)).replace("\\", "/")] = ast.parse(
                path.read_text(encoding="utf-8")
            )
        except (OSError, SyntaxError):
            continue
    return trees, files


def _layer_stats() -> tuple[dict[str, dict[str, int]], list[dict[str, object]]]:
    stats: dict[str, dict[str, int]] = {}
    uncounted: list[dict[str, object]] = []
    for path in (ROOT / "src").rglob("*.py"):
        if "__pycache__" in path.parts:
            continue
        rel = path.relative_to(ROOT / "src").with_suffix("")
        parts = list(rel.parts)
        if parts and parts[-1] == "__init__":
            parts = parts[:-1]
        layer = lm.resolve_layer(".".join(parts))
        if layer is None:
            uncounted.append(
                {
                    "file": path.relative_to(ROOT).as_posix(),
                    "lines": len(
                        path.read_text(encoding="utf-8", errors="replace").splitlines()
                    ),
                }
            )
            continue
        bucket = stats.setdefault(layer, {"files": 0, "lines": 0})
        bucket["files"] += 1
        bucket["lines"] += len(
            path.read_text(encoding="utf-8", errors="replace").splitlines()
        )
    return stats, uncounted


def main() -> int:
    trees, files = _collect_sources()
    stats, uncounted = _layer_stats()

    total_funcs = nontrivial = 0
    exact: dict[int, list[str]] = collections.defaultdict(list)
    skeleton: dict[int, list[str]] = collections.defaultdict(list)
    defined_in: dict[str, list[str]] = collections.defaultdict(list)
    used_in: dict[str, set[str]] = collections.defaultdict(set)

    for rel, tree in trees.items():
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            total_funcs += 1
            defined_in[node.name].append(rel)
            body = _strip_docstring(list(node.body))
            module = ast.Module(body=body, type_ignores=[])
            exact[hash(_dump(module))].append(node.name)
            if not _is_trivial(body):
                nontrivial += 1
                skeleton[
                    hash(_dump(_normalize_constants(ast.Module(body=body, type_ignores=[]))))
                ].append(node.name)
        for node in ast.walk(tree):
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
                used_in[node.id].add(rel)
            elif isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Load):
                used_in[node.attr].add(rel)

    candidates = 0
    candidates_by_layer: collections.Counter = collections.Counter()
    for rel, tree in trees.items():
        module_funcs = [
            n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
        ]
        if not module_funcs:
            continue
        names = {n.name for n in module_funcs}
        in_registry: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Dict):
                for value in node.values:
                    if isinstance(value, ast.Name) and value.id in names:
                        in_registry.add(value.id)
        decorated = {n.name for n in module_funcs if n.decorator_list}
        local = [
            n
            for n in module_funcs
            if not (used_in.get(n.name, set()) - {rel})
            and n.name not in in_registry
            and n.name not in decorated
        ]
        if local:
            candidates += len(local)
            candidates_by_layer[_layer_of(rel)] += len(local)

    local_only = sum(
        1
        for name, owners in defined_in.items()
        if len(owners) == 1 and not (used_in.get(name, set()) - set(owners))
    )

    report = {
        "repo_root": str(ROOT),
        "layer_stats": stats,
        "layer_total_files": sum(v["files"] for v in stats.values()),
        "layer_total_lines": sum(v["lines"] for v in stats.values()),
        "uncounted_files": uncounted,
        "scanned_files": len(files),
        "total_functions": total_funcs,
        "nontrivial_functions": nontrivial,
        "trivial_functions": total_funcs - nontrivial,
        "exact_dup_groups": sum(1 for v in exact.values() if len(v) >= 2),
        "exact_top_group_sizes": sorted(
            (len(v) for v in exact.values() if len(v) >= 2), reverse=True
        )[:8],
        "skeleton_dup_groups": sum(1 for v in skeleton.values() if len(v) >= 2),
        "skeleton_top_group_sizes": sorted(
            (len(v) for v in skeleton.values() if len(v) >= 2), reverse=True
        )[:8],
        "local_only_functions": local_only,
        "class_candidates": candidates,
        "class_candidates_by_layer": dict(candidates_by_layer),
    }
    print(json.dumps(report, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

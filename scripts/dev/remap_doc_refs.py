#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""doc 引用重锚 —— 代码移动后，docs 里的 file:line 引用该改成哪一行。

**为什么需要它**：本仓的 doc 引用是**行级**的（``path/to/file.py:123``），
代码一旦增删行，引用就指向别的代码 ⇒ 门禁 `scripts/arch/check_doc_code_refs.py`
会报「漂移」，但**只报漂移、不告诉你新行号**；开发者只能手工逐条找。
本工具补上这一半：**给出新行号**（只报告，不改文件，除非显式 --apply）。

**与门禁的关系**：不重写门禁的判定逻辑（符号定位、越界、调用形态）——
直接复用 ``check_doc_code_refs`` 的内部函数，两边口径必然一致。
本工具只多做一件事：**把旧行号映射到新行号**（difflib，按内容未变的行配对）。

用法::

    python scripts/dev/remap_doc_refs.py --base HEAD~1          # 报告
    python scripts/dev/remap_doc_refs.py --base HEAD~1 --apply   # 就地改写

退出码：0 = 没有需要重锚的引用；1 = 有（--apply 改写后仍返回 1，便于复查）。
"""
from __future__ import annotations

import argparse
import difflib
import importlib.util
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GATE = ROOT / "scripts" / "arch" / "check_doc_code_refs.py"


def _load_gate():
    """加载门禁模块（复用它的引用解析与符号定位，不重写）。"""
    spec = importlib.util.spec_from_file_location("dcr", GATE)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["dcr"] = module
    spec.loader.exec_module(module)
    return module


def _git(*args: str) -> str:
    out = subprocess.run(
        ["git", *args],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return out.stdout


def changed_py_files(base: str) -> list:
    """base 提交里改动过的 .py 文件（相对仓库根）。"""
    names = _git("show", "--name-only", "--format=", base).split()
    return sorted({n for n in names if n.endswith(".py")})


def old_lines(path: str, base: str) -> list:
    """base 提交**之前**那版文件的内容行（base^）。"""
    text = _git("show", base + "^:" + path)
    return text.splitlines()


def line_map(old: list, new: list) -> dict:
    """旧行号 -> 新行号（只对**内容未变**的行配对）。"""
    matcher = difflib.SequenceMatcher(
        None, [l.strip() for l in old], [l.strip() for l in new], autojunk=False
    )
    out = {}
    for a, b, size in matcher.get_matching_blocks():
        for k in range(size):
            out[a + k + 1] = b + k + 1
    return out


def collect(base: str, docs_root: Path = None) -> list:
    """扫出所有指向「base 改动过的文件」的 doc 引用及其新行号。

    返回项：(doc 相对路径, doc 内行号, 引用路径, 旧行号, 旧行号上限, 新行号, 新行号上限)。
    """
    if docs_root is None:
        docs_root = ROOT / "docs"
    gate = _load_gate()
    changed = set(changed_py_files(base))
    maps = {}
    for rel in sorted(changed):
        target = ROOT / rel
        if not target.is_file():
            continue
        new = target.read_text(encoding="utf-8", errors="replace").splitlines()
        maps[rel] = line_map(old_lines(rel, base), new)

    index = gate._iter_code_files()
    hits = []
    for md in sorted(docs_root.rglob("*.md")):
        if any(part in gate._SKIP_DOC_DIRS for part in md.relative_to(docs_root).parts):
            continue
        if "adr" in md.parts:
            continue
        text = md.read_text(encoding="utf-8", errors="replace")
        for match in gate._CITE.finditer(text):
            target, status = gate._resolve(match.group("path"), index, {})
            if status != "resolved":
                continue
            rel = target.relative_to(ROOT).as_posix()
            if rel not in maps:
                continue
            start = int(match.group("start"))
            end = int(match.group("end") or match.group("start"))
            new_start = maps[rel].get(start)
            new_end = maps[rel].get(end, end)
            if new_start is None:
                continue
            doc_line = text[: match.start()].count(chr(10)) + 1
            hits.append(
                (
                    md.relative_to(docs_root).as_posix(),
                    doc_line,
                    match.group("path"),
                    start,
                    end,
                    new_start,
                    new_end,
                    match.span(),
                )
            )
    return hits


def _render(hit) -> str:
    doc, doc_line, cited, old, old_end, new, new_end, _ = hit
    old_txt = cited + ":" + str(old) + (("-" + str(old_end)) if old_end != old else "")
    new_txt = cited + ":" + str(new) + (("-" + str(new_end)) if new_end != new else "")
    return doc + ":" + str(doc_line) + "  " + old_txt + "  =>  " + new_txt


def apply_hits(hits: list, docs_root: Path = None) -> int:
    """把引用就地改写成新行号（只改 file:line 那段文本）。返回改写条数。"""
    if docs_root is None:
        docs_root = ROOT / "docs"
    by_doc = {}
    for hit in hits:
        by_doc.setdefault(hit[0], []).append(hit)
    changed = 0
    for doc, items in by_doc.items():
        path = docs_root / doc
        text = path.read_text(encoding="utf-8", errors="replace")
        # 倒序替换：前面的替换不影响后面的偏移
        for hit in sorted(items, key=lambda h: h[7][0], reverse=True):
            start, end = hit[7]
            _, _, cited, _, _, new, new_end, _ = hit
            replacement = cited + ":" + str(new) + (("-" + str(new_end)) if new_end != new else "")
            text = text[:start] + replacement + text[end:]
            changed += 1
        path.write_text(text, encoding="utf-8")
    return changed


def main(argv: list = None) -> int:
    ap = argparse.ArgumentParser(description="doc 引用重锚：给出代码移动后的新行号")
    ap.add_argument(
        "--base",
        required=True,
        help="基准提交（其父版本 = 旧行号；该提交改动的文件 = 需要重锚的引用）",
    )
    ap.add_argument("--apply", action="store_true", help="就地改写 docs 里的引用（默认只报告）")
    args = ap.parse_args(argv)

    hits = collect(args.base)
    if not hits:
        print("[OK] 没有指向改动过文件的 doc 引用，无需重锚")
        return 0
    print("[?] 需要重锚的 doc 引用 (" + str(len(hits)) + " 条):")
    for hit in hits:
        print("  " + _render(hit))
    if args.apply:
        n = apply_hits(hits)
        print("[OK] 已改写 " + str(n) + " 条引用（请复查 diff）")
    else:
        print("（只报告；加 --apply 可就地改写）")
    return 1


if __name__ == "__main__":
    sys.exit(main())

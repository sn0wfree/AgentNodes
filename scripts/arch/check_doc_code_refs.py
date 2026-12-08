# -*- coding: utf-8 -*-
"""docs/ 里 file:line 引用漂移检测。

**为什么需要它**：本仓的规矩是「现状断言都带 file:line，可复核」——但
check_doc_links.py 只判**相对链接**是否存在，且解析前会剥离行内代码
（_INLINE_CODE），**行内 code 里的 file.py:123 根本不进入它的检查范围**；
check_framework_numbers.py 判的是架构体量数字，与引用行号无关。
于是引用行号只能靠人工比对——2026-12-08 写文档时就真实踩到一次
（service.py:525 的 send_message 因并行会话改动漂到 526）。

## 判三类漂移

1. **file_not_found**：引用的文件在仓内零命中（被删或路径写错）。
2. **line_out_of_range**：被引的行超出该文件当前行数。
3. **symbol_drift**：期望符号在该文件里只有一处定义，而被引区间既不含这处定义、
   也不含该符号的任何提及 —— 锚点指错了位置。

## 为什么不猜（三条都遵守）

- 引用路径在仓内**命中多于一处** -> 歧义，跳过，不报「文件不存在」；
- 取不到期望符号 -> 只做存在性与越界检查，跳过符号判定；
- 标识符含点或斜杠（a.b、pkg/mod.py）-> 不是标识符，跳过。

## 期望符号怎么取（关键，取错会满屏假阳性）

取引用**之后**遇到的**第一个**纯标识符，且遇到**下一个 path:line 引用就停**。

- 反例一：表格行「core.py:759-793、engine_adapters.py:107-116、BudgetDecider | ...」
  —— BudgetDecider 是**第三列的独立条目**，不是 core.py 的符号。停下即不误判。
- 反例二：「service.py:223-248 的逻辑（调用 auto_title_session ...）；legacy send_message」
  —— 取**最后一个**标识符会拿到 send_message（错），取**第一个**才是 auto_title_session（对）。

## 扫描范围

docs/**/*.md，**不含**：

- docs/archive/ —— 归档件里的历史引用是历史事实（与 check_doc_links.py 同款口径）；
- docs/design/adr/ —— 决策记录，其文件引用是**决策当时**的上下文。

## 基线（与本仓既有锚点同款契约）

既存漂移记在 tests/baselines/doc_code_refs.json（形态同 collect_anchor.json）：
**门禁只拦新增漂移**，既存条目不拦（否则仓库长期红、门禁被无视）。
基线条目随文档修正而减少，本脚本会顺带报告哪些基线条目已不再漂移。
基线缺失或损坏时检查失败；只有显式传入 --write-baseline 才会写入。

用法：

    python scripts/arch/check_doc_code_refs.py                  # 查（默认）
    python scripts/arch/check_doc_code_refs.py --write-baseline # 重写基线

退出码：0 = 无新增漂移 / 1 = 有新增漂移（与 scripts/arch/ 其余门禁一致）。
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DOCS = ROOT / "docs"
BASELINE = ROOT / "tests" / "baselines" / "doc_code_refs.json"

#: 反引号（用 chr 构造，避免本文件自身出现反引号）
BT = chr(96)

#: 参与判定的代码文件扩展名
CODE_EXTS = (".py", ".cmd", ".ps1", ".sh")

#: 不索引的目录（构建产物 / 临时区）
_SKIP_DIRS = frozenset({
    ".git", ".venv", "venv", "node_modules", "__pycache__", ".pytest_cache",
    ".mypy_cache", ".ruff_cache", "tmp", "build", "dist",
})

#: 不参与扫描的 docs 子目录（历史事实，见文件头说明）
_SKIP_DOC_DIRS = ("archive",)

#: path:line —— 行号可带范围（tools/core.py:658-773）
_CITE = re.compile(
    r"(?P<path>[A-Za-z0-9_][A-Za-z0-9_./-]*\.(?:" + "|".join(e[1:] for e in CODE_EXTS) + r"))"
    r":(?P<start>\d+)(?:-(?P<end>\d+))?"
)

#: 反引号包裹的片段
_SPAN = re.compile(BT + "([^" + BT + "]*)" + BT)

#: 纯标识符（不含点 / 斜杠 —— 排掉 a.b 与 pkg/mod.py，避免误判）
_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

#: 带点的名字（事件名 fork.created 这类）——无法归因到唯一标识符，跳过符号判定
_DOTTED = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)+$")

#: 定义处：def / class（任意缩进）/ **顶格**赋值
#: 顶格规则排掉函数参数与局部变量——它们写成 name: T = None，不是定义
_DEF = re.compile(
    r"^\s*(?:async\s+)?(?:def|class)\s+([A-Za-z_][A-Za-z0-9_]*)"
    r"|^([A-Za-z_][A-Za-z0-9_]*)\s*[:=]"
)


def _iter_code_files() -> list[Path]:
    """索引仓内可被引用的文件。"""
    out: list[Path] = []
    for base in (ROOT / "src", ROOT / "scripts", ROOT / "tests"):
        if not base.is_dir():
            continue
        for p in base.rglob("*"):
            if not p.is_file():
                continue
            if any(part in _SKIP_DIRS for part in p.parts):
                continue
            out.append(p)
    return out


def _resolve(cited, index, doc_map):
    """把引用里的路径解析成目标文件。返回 (路径, 状态)。

    状态：resolved / ambiguous / notfound。

    - 有斜杠：按**路径后缀**匹配——kernel/agent/loop/core.py 命中
      src/agentnodes/kernel/agent/loop/core.py。
    - 裸文件名：先取同文档内已解析出的映射（消歧），再退到全仓同名唯一命中。
    """
    if "/" in cited:
        hits = [p for p in index if p.as_posix().endswith("/" + cited)]
    else:
        mapped = doc_map.get(cited)
        if mapped is not None:
            return mapped, "resolved"
        hits = [p for p in index if p.name == cited]
    if not hits:
        return None, "notfound"
    if len(hits) > 1:
        return None, "ambiguous"
    return hits[0], "resolved"


def _def_sites(lines, symbol):
    """返回该符号在文件里的定义行号（1-based）。"""
    sites = []
    for i, text in enumerate(lines, start=1):
        m = _DEF.match(text)
        if not m:
            continue
        if symbol in (m.group(1), m.group(2)):
            sites.append(i)
    return sites


def _expected_symbol(line, c_start, c_end):
    """取引用**之后**的第一个纯标识符作为期望符号；遇到下一个 path:line 引用即停。

    取不到就返回 None（调用方只做存在性/越界检查，不猜）。
    """
    for m in _SPAN.finditer(line):
        s, e, text = m.start(), m.end(), m.group(1)
        if s < c_end and e > c_start:
            continue  # 这个片段就是引用本身
        if e <= c_start:
            continue  # 只取引用之后的
        if _CITE.search(text):
            return None  # 下一个 path:line 引用 -> 本引用的符号不明
        if text.startswith(("http://", "https://")):
            continue
        if _DOTTED.match(text):
            return None  # 事件名（fork.created）-> 无法归因到唯一标识符
        if not _IDENT.match(text):
            continue
        if "|" in line[c_end:s]:
            continue  # 表格不同列，不是本引用的符号
        return text
    return None


def _check_reference(line, match, doc, lineno, index, doc_map):
    cited = match.group("path")
    start = int(match.group("start"))
    end = int(match.group("end") or match.group("start"))
    target, status = _resolve(cited, index, doc_map)
    if status == "ambiguous":
        return None, True
    if status == "notfound":
        return {"doc": doc, "line": lineno, "ref": cited, "kind": "file_not_found"}, False

    tlines = target.read_text(encoding="utf-8", errors="replace").splitlines()
    if start < 1 or start > len(tlines):
        return {"doc": doc, "line": lineno, "ref": f"{cited}:{start}",
                "kind": "line_out_of_range"}, False
    if end < start or end > len(tlines):
        return {"doc": doc, "line": lineno, "ref": f"{cited}:{start}-{end}",
                "kind": "range_truncated"}, False
    sym = _expected_symbol(line, match.start(), match.end())
    if sym is None:
        return None, True
    sites = _def_sites(tlines, sym)
    if len(sites) != 1:
        return None, True
    window = "\n".join(tlines[start - 1:end])
    if re.search(r"\b" + re.escape(sym) + r"\b", window):
        return None, True
    return {"doc": doc, "line": lineno, "ref": f"{cited}:{start}",
            "kind": "symbol_drift", "symbol": sym, "defined_at": sites[0]}, False


def _scan(docs_root):
    """返回 (漂移列表, 参与判定的引用数, 扫描文件数, skipped 数)。"""
    index = _iter_code_files()
    drifted = []
    total = 0
    files = 0
    skipped = 0
    for md in sorted(docs_root.rglob("*.md")):
        parts = md.relative_to(docs_root).parts
        if any(part in _SKIP_DOC_DIRS for part in parts):
            continue
        if "adr" in parts:
            continue  # 决策记录：文件引用是决策当时的上下文
        raw = md.read_text(encoding="utf-8")
        files += 1
        # 归一化反斜杠（长度不变，不影响后续按列定位）
        lines = raw.replace(chr(92), "/").splitlines()
        rel = md.relative_to(docs_root.parent).as_posix()

        # 同文档内先解析有斜杠的引用，建立「裸文件名 -> 文件」消歧表
        doc_map = {}
        for line in lines:
            for m in _CITE.finditer(line):
                cited = m.group("path")
                if "/" not in cited:
                    continue
                hit, _st = _resolve(cited, index, {})
                if hit is not None:
                    doc_map.setdefault(Path(cited).name, hit)

        for lineno, line in enumerate(lines, start=1):
            for m in _CITE.finditer(line):
                total += 1
                drift, was_skipped = _check_reference(line, m, rel, lineno, index, doc_map)
                if was_skipped:
                    skipped += 1
                if drift is not None:
                    drifted.append(drift)
    return drifted, total, files, skipped


def _key(d):
    """基线条目的键：文档 + 被引目标（不含文档行号，行号会随编辑漂移）。"""
    return d["doc"] + "|" + d["ref"]


def _load_baseline():
    data = json.loads(BASELINE.read_text(encoding="utf-8"))
    entries = data.get("known_drift") if isinstance(data, dict) else None
    if not isinstance(entries, list) or not all(isinstance(x, str) for x in entries):
        raise ValueError(f"invalid doc reference baseline: {BASELINE}")
    return set(entries)


def _write_baseline(drifted, total, files, skipped):
    keys = sorted({_key(d) for d in drifted})
    payload = {
        "note": ("docs/ 里 file:line 引用的**既存漂移**基线。门禁只拦**新增**漂移；"
                 "条目随文档修正而减少（脚本会报告哪些基线条目已不再漂移）。"
                 "键 = 文档路径|被引目标（不含文档行号）。"),
        "checked_references": total,
        "scanned_files": files,
        "skipped": skipped,
        "known_drift": keys,
    }
    BASELINE.parent.mkdir(parents=True, exist_ok=True)
    BASELINE.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                         encoding="utf-8")
    print("[OK] baseline written: " + str(len(keys)) + " known drift(s) -> "
          + BASELINE.relative_to(ROOT).as_posix())
    return 0


def main() -> int:
    if not DOCS.is_dir():
        print("[X] docs/ not found")
        return 1
    if "--write-baseline" in sys.argv:
        drifted, total, files, skipped = _scan(DOCS)
        return _write_baseline(drifted, total, files, skipped)
    drifted, total, files, skipped = _scan(DOCS)
    try:
        baseline = _load_baseline()
    except (OSError, ValueError) as exc:
        print(f"[X] cannot load doc reference baseline: {exc}", file=sys.stderr)
        return 1
    current = {_key(d) for d in drifted}
    known = current & baseline
    new = [d for d in drifted if _key(d) not in baseline]
    stale = sorted(baseline - current)
    if stale:
        print("[i] " + str(len(stale)) + " baseline entr(y/ies) no longer drift "
              "(document fixed -> rewrite baseline)")
    if new:
        print("[X] " + str(len(new)) + " NEW drifted code reference(s) under docs/ ("
              + str(total) + " references checked, " + str(skipped) + " skipped, "
              + str(len(known)) + " known drift):")
        for d in new:
            extra = ""
            if d["kind"] == "symbol_drift":
                extra = (" (symbol " + d["symbol"] + " now at line "
                         + str(d["defined_at"]) + ")")
            print("[X] " + d["doc"] + ":" + str(d["line"]) + " -> " + d["ref"]
                  + ": " + d["kind"] + extra)
        return 1
    print("[OK] docs code references: " + str(total) + " file:line reference(s) resolve ("
          + str(files) + " md files scanned, " + str(skipped) + " skipped, "
          + str(len(known)) + " known drift)")
    return 0


if __name__ == "__main__":
    sys.exit(main())

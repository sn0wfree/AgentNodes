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

import ast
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

#: 调用形态：name(...) / Cls.name(...)
#: 引用后紧跟这种形态时，纯标识符取不到期望符号（_IDENT 不匹配含括号的片段），
#: 引用会退化成「只查存在性与越界」——即门禁对该引用半盲。
_CALL_EXPR = re.compile(
    r"^\s*(?:([A-Za-z_][A-Za-z0-9_]*)\.)?([A-Za-z_][A-Za-z0-9_]*)\s*\(.*\)\s*$"
)

#: 引用与调用形态之间的「邻接」：只允许空白 / 箭头 / 开括号。
#: 夹了正文说明两者不是同一个断言（实测：同一行多个断言时，
#: 夹着正文的符号多属下一处引用）——不猜，跳过。
_ADJACENT = re.compile(r"^[\s\u2192\u2190\uff08\(\[]*$")

#: 带点的名字（事件名 fork.created 这类）——无法归因到唯一标识符，跳过符号判定
_DOTTED = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)+$")

#: 定义处：def / class（任意缩进）/ **顶格**赋值
#: 顶格规则排掉函数参数与局部变量——它们写成 name: T = None，不是定义
_DEF = re.compile(
    r"^\s*(?:async\s+)?(?:def|class)\s+([A-Za-z_][A-Za-z0-9_]*)"
    r"|^([A-Za-z_][A-Za-z0-9_]*)\s*[:=]"
)


def _iter_code_files() -> list[Path]:
    """索引仓内可被引用的文件。

    **跳过目录按「相对 ROOT 的路径分量」判定**（只看仓内的 build/dist/tmp 等），
    不看 ROOT **自身**的祖先目录名——否则 Linux 上 pytest 的 tmp_path
    （/tmp/pytest-of-...）会让**整个临时仓库**被跳过 ⇒ 引用解析全部
    file_not_found（实测：CI 上 11 条 doc_refs 用例因此全红，而本机因为
    临时目录不在 /tmp 下而全绿——典型的「本地绿是环境债掩盖」）。
    """
    root = Path(ROOT)
    out: list[Path] = []
    for base in (root / "src", root / "scripts", root / "tests"):
        if not base.is_dir():
            continue
        for p in base.rglob("*"):
            if not p.is_file():
                continue
            try:
                rel_parts = p.relative_to(root).parts
            except ValueError:  # pragma: no cover - 不在 root 下的路径
                continue
            if any(part in _SKIP_DIRS for part in rel_parts):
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


def _call_symbol(line, c_start, c_end):
    """取引用**紧邻**之后的调用形态符号（`name(...)` / `Cls.name(...)`）。

    返回 (符号名, 接收者名或 None)；取不到返回 None（调用方不猜）。

    为什么单独一路：`_expected_symbol` 只认纯标识符，引用后紧跟
    `symbol(args)` 时取不到期望符号，引用退化为「只查存在性与越界」——
    门禁对它半盲（批次 3 改名后就真实踩到：旧符号消失，引用静默跳过，
    基线条目随之失效）。

    三条硬约束（实测筛出，不是推测）：
    - **邻接**：引用与调用形态之间只允许空白/箭头/开括号；夹正文说明
      不是同一个断言，跳过。
    - **遇下一个 path:line 引用即停**：那个符号多半属于下一处引用。
    - **表格列不跨**：中间有 `|` 说明不在同一列，跳过。
    """
    cite_span_end = c_end
    for m in _SPAN.finditer(line):
        if m.start() < c_end and m.end() > c_start:
            cite_span_end = m.end()  # 引用所在片段的末尾（间隔从这里算起）
            break
    for m in _SPAN.finditer(line):
        s, e, text = m.start(), m.end(), m.group(1)
        if e <= cite_span_end:
            continue  # 只取引用之后的
        if s < c_end and e > c_start:
            continue  # 这个片段就是引用本身
        if _CITE.search(text):
            return None  # 下一个 path:line 引用 -> 本引用的符号不明
        if text.startswith(("http://", "https://")):
            continue
        if _DOTTED.match(text):
            return None  # 事件名（fork.created）-> 无法归因
        mc = _CALL_EXPR.match(text)
        if mc is None:
            return None  # 不是调用形态
        gap = line[cite_span_end:s]
        if "|" in gap:
            return None  # 表格不同列，不是本引用的符号
        if not _ADJACENT.match(gap):
            return None  # 与引用之间夹了正文 -> 不是同一个断言
        return mc.group(2), mc.group(1)
    return None


def _def_ranges(tlines, symbol):
    """用 AST 取符号在文件内的定义行区间 [(start, end), ...]。

    比缩进启发式准：多行签名、装饰器、嵌套函数都不会算错。
    解析失败时返回空列表（调用方按「取不到」处理，不猜）。
    """
    try:
        tree = ast.parse("\n".join(tlines))
    except (SyntaxError, ValueError):
        return []
    out = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        if node.name == symbol:
            out.append((node.lineno, node.end_lineno or node.lineno))
    return out


def _local_names(tlines):
    """文件内定义过的名字（类 / 函数 / 顶格赋值）。

    用于判定 `Cls.name(...)` 的接收者 `Cls` 是否属于本文件——
    属于别的对象（别的模块的实例）时，`name` 不归本文件，不判漂移。
    """
    names = set()
    try:
        tree = ast.parse("\n".join(tlines))
    except (SyntaxError, ValueError):
        tree = None
    if tree is not None:
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                names.add(node.name)
    for t in tlines:
        m = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)\s*[:=]", t)
        if m:
            names.add(m.group(1))
    return names


#: 引用**左侧**紧邻的片段与引用之间只允许空白 / 箭头 / 竖线 / 开括号。
#: 表格里 `| `sym` | `file.py:N` |` 这种形态，符号在引用左边。
_PREV_GAP = re.compile(r"^[\s\u2192\u2190|\uff08\(]*$")


def _prev_symbol(line, c_start, c_end):
    """取引用**左侧**紧邻的符号（表格里符号常写在引用前一格）。

    返回 (符号名, 是否调用形态) 或 None。

    为什么需要：`_expected_symbol` 只向右找，向左找不到的引用就退化成
    「只查存在性与越界」——表格里 `| `sym` | `file.py:N` |` 这种最常见形态
    整片失明（实测：全仓 608 处引用后没有任何反引号片段）。

    三条硬约束（实测筛出）：
    - **邻接**：符号与引用之间只允许空白/箭头/竖线/开括号；夹正文说明
      不是同一个断言，跳过。
    - **遇引用即停**：左边紧邻的若是另一个 path:line 引用，那个符号
      属于那一处，不归本引用。
    - **点号名不取**（事件名 fork.created 无法归因）。
    """
    cite_span_start = c_start
    for m in _SPAN.finditer(line):
        if m.start() < c_end and m.end() > c_start:
            cite_span_start = m.start()
            break
    prev = None
    for m in _SPAN.finditer(line):
        if m.end() <= cite_span_start:
            prev = (m.start(), m.end(), m.group(1))
            continue
        break
    if prev is None:
        return None
    s0, e0, text = prev
    if _CITE.search(text):
        return None  # 左边紧邻的是另一处引用 -> 那个符号不归本引用
    if _DOTTED.match(text):
        return None  # 事件名 -> 无法归因
    if not _PREV_GAP.match(line[e0:cite_span_start]):
        return None  # 与引用之间夹了正文 -> 不是同一个断言
    mc = _CALL_EXPR.match(text)
    if mc:
        return mc.group(2), mc.group(1)
    if _IDENT.match(text):
        return text, None
    return None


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
    if sym is not None:
        # 纯标识符路径（原有行为，不变）
        sites = _def_sites(tlines, sym)
        if len(sites) != 1:
            return None, True
        window = "\n".join(tlines[start - 1:end])
        if re.search(r"\b" + re.escape(sym) + r"\b", window):
            return None, True
        return {"doc": doc, "line": lineno, "ref": f"{cited}:{start}",
                "kind": "symbol_drift", "symbol": sym, "defined_at": sites[0]}, False

    # 调用形态路径：`symbol(args)`
    call = _call_symbol(line, match.start(), match.end())
    if call is not None:
        return _check_call_reference(line, match, doc, lineno, tlines, start, end, cited)

    # 反向路径：符号写在引用左边（表格 `| `sym` | `file.py:N` |` 形态）
    return _check_prev_reference(line, match, doc, lineno, tlines, start, end, cited)


def _check_prev_reference(line, match, doc, lineno, tlines, start, end, cited):
    """判定「符号在引用左边」的引用（表格里 `| `sym` | `file.py:N` |` 形态）。"""
    got = _prev_symbol(line, match.start(), match.end())
    if got is None:
        return None, True
    sym, receiver = got
    if receiver is not None and receiver not in _local_names(tlines):
        return None, True  # 接收者是别的对象 -> 符号不归本文件
    window = "\n".join(tlines[start - 1:end])
    if re.search(r"\b" + re.escape(sym) + r"\b", window):
        return None, True  # 被引区间含该符号 -> 引用正确
    ranges = _def_ranges(tlines, sym)
    if len(ranges) == 1:
        d_start, d_end = ranges[0]
        if d_start <= end and start <= d_end:
            return None, True  # 被引区间落在定义体内 -> 引用正确
        return {"doc": doc, "line": lineno, "ref": f"{cited}:{start}",
                "kind": "symbol_drift", "symbol": sym,
                "defined_at": d_start}, False
    return None, True  # 本文件无定义 / 多处定义 -> 不猜


def _check_call_reference(line, match, doc, lineno, tlines, start, end, cited):
    """判定 `symbol(args)` 形态的引用（见设计文档 §2）。"""
    call = _call_symbol(line, match.start(), match.end())
    if call is None:
        return None, True
    sym, receiver = call
    if receiver is not None and receiver not in _local_names(tlines):
        return None, True  # 接收者是别的对象 -> 符号不归本文件
    window = "\n".join(tlines[start - 1:end])
    if re.search(r"\b" + re.escape(sym) + r"\b", window):
        return None, True  # 被引区间含该符号 -> 引用正确
    ranges = _def_ranges(tlines, sym)
    if len(ranges) == 1:
        d_start, d_end = ranges[0]
        if d_start <= end and start <= d_end:
            return None, True  # 被引区间落在定义体内 -> 引用正确
        return {"doc": doc, "line": lineno, "ref": f"{cited}:{start}",
                "kind": "symbol_drift", "symbol": sym,
                "defined_at": d_start}, False
    if len(ranges) == 0:
        # 改名：旧符号在本文件无定义，但去掉前导下划线后的名字在本文件唯一存在
        # （批次 3 的改名就是这种形状：_coerce_int -> coerce_int）。
        # 只认**本文件内**——跨文件的定义不归本引用管。
        stripped = sym.lstrip("_")
        if stripped != sym:
            renamed = _def_ranges(tlines, stripped)
            if len(renamed) == 1:
                return {"doc": doc, "line": lineno, "ref": f"{cited}:{start}",
                        "kind": "symbol_drift", "symbol": sym,
                        "defined_at": renamed[0][0]}, False
        return None, True
    return None, True  # 本文件多处定义 -> 无法归因，不猜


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

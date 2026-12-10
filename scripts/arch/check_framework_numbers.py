# -*- coding: utf-8 -*-
"""框架文档体量数字核对（v1.2 起）。

**为什么需要它**：`docs/框架与理念 · v1.1.html` 里 4 处体量快照数字（L1 108 /
L2 15 / L3 189 / L4 59 文件）在 3 周内全部被现实推翻，而**没有任何脚本或 CI
校验它** —— 没人发现。本脚本把 v1.2 的体量数字钉在代码上：数字漂了就红。

职责边界：
  - 只核对**自动可算**的数字：层体量（层文件数 / 层行数 / 总计）+ **跨层边数**
    （L1→L2 … L3→L4，用 layer_matrix.collect 实测）
  - W/R 完成度、理念检查栏这类**语义**断言不在本脚本范围（它们需要人判断）
  - 默认只报告偏差、**不修改任何文档**；`--write` 才回写数字（回写后自动复核，
    不过则还原）—— 与 `sync_architecture_diagram.py --write` 同款契约

**为什么连跨层边数一起管**（2026-12-09）：框架 HTML 的「跨层边：…」一行与
`data-fw="total"` 在同一句里 —— total 由本脚本同步，边数却既无人回写也无人校验，
于是它停在 2026-12-07 的快照（L1→L3 152 / L1→L4 75 / L2→L4 21 / L3→L4 109），
实测早已是 153 / 86 / 23 / 121。口径与 `sync_architecture_diagram._edges()`
完全一致（同一个 `layer_matrix.collect`、同一个 src 包根），两处数字不会打架。

**用法**（退出码：默认 0 = 偏差只报告 / --strict 1 = 偏差即失败）：
    python scripts/arch/check_framework_numbers.py          # 只检查，报告差异
    python scripts/arch/check_framework_numbers.py --strict # 只检查，报告差异，有偏差即失败
    python scripts/arch/check_framework_numbers.py --write  # 检查并回写数字

"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import layer_matrix as lm  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
DOC = ROOT / "docs" / "design" / "framework-and-principles-v1.2.md"
HTML = ROOT / "docs" / "框架与理念 · v1.2.html"

#: 层 → 目录名
LAYERS: dict[str, str] = {
    "L1": "interfaces",
    "L2": "apps",
    "L3": "kernel",
    "L4": "foundation",
}

#: md 层体量表行：`| L1 | `interfaces/` | 121 | 23,287 | ... |`
#: 匹配范围与 `_doc_rows` 完全一致 —— 换数与读数走同一套行形。
_DOC_ROW_RE = re.compile(
    r"(?m)^(?P<head>\|\s*(?P<layer>L[1-4])\s*\|\s*\x60[a-z_]+/\x60\s*\|\s*)"
    r"(?P<files>[\d,]+)(?P<mid>\s*\|\s*)(?P<lines>[\d,]+)(?P<tail>\s*\|)"
)

#: md 合计行：`| — | **合计** | **479** | **107142** | ...`
_DOC_TOTAL_RE = re.compile(
    r"(?P<head>\|\s*—\s*\|\s*\*\*合计\*\*\s*\|\s*\*\*)"
    r"(?P<files>[\d,]+)(?P<mid>\*\*\s*\|\s*\*\*)(?P<lines>[\d,]+)(?P<tail>\*\*)"
)

#: HTML 锚点：`<span class="st" data-fw="L1">121 文件 · 23287 行</span>`
#: 只认「文件 · 行」形态 —— 页面上另一处 data-fw 是历史对照表里的文件数，
#: 形态不同不会被误伤。
_HTML_ANCHOR_RE = re.compile(
    r'(?P<head>data-fw="(?P<key>L[1-4]|total)"[^>]*>)'
    r"(?P<files>[\d,]+)(?P<mid>\s*文件\s*·\s*)(?P<lines>[\d,]+)(?P<tail>\s*行)"
)

#: src 包根 —— 跨层 import 边数的实测口径（与 sync_architecture_diagram._edges
#: 完全一致：同一个 layer_matrix.collect、同一个根）。
PKG = ROOT / "src" / "agentnodes"

#: 跨层边序列（L1 在上、L4 在下，只列依赖方向）
EDGE_PAIRS: tuple[tuple[str, str], ...] = (
    ("L1", "L2"), ("L1", "L3"), ("L1", "L4"),
    ("L2", "L3"), ("L2", "L4"), ("L3", "L4"),
)

#: HTML 里「跨层边：L1→L2 77 · L1→L3 153 · …」那一行
_HTML_EDGE_LINE_RE = re.compile(r"跨层边：(?P<body>[^\n]*)")

#: 行内每一对「L1→L2 77」（label 吃掉标签与数字之间的空白，回写时原样保留）
_EDGE_PAIR_RE = re.compile(
    r"(?P<label>(?P<src>L[1-4])→(?P<dst>L[1-4])(?P<sep>\s*))(?P<n>[\d,]+)"
)


def _layer_totals() -> dict[str, dict[str, int]]:
    """按 layer_matrix 的判定原语算每层文件数/行数（与架构图同一算法）。

    口径必须与 `sync_architecture_diagram._layer_stats` 完全一致：从 `src/`
    起算（含 `agentnodes` 包前缀），`__init__.py` 归到其父包。
    """
    out: dict[str, dict[str, int]] = {k: {"files": 0, "lines": 0} for k in LAYERS}
    src = ROOT / "src"
    for path in src.rglob("*.py"):
        if "__pycache__" in path.parts:
            continue
        rel = path.relative_to(src).with_suffix("")
        parts = list(rel.parts)
        if parts and parts[-1] == "__init__":
            parts = parts[:-1]
        layer = lm.resolve_layer(".".join(parts))
        if layer is None or layer not in out:
            continue
        out[layer]["files"] += 1
        try:
            out[layer]["lines"] += len(
                path.read_text(encoding="utf-8", errors="replace").splitlines()
            )
        except OSError:
            pass
    return out


def _doc_rows(text: str) -> dict[str, tuple[int, int]] | None:
    """从文档的层体量表里抽出 (文件, 行数)。

    表形态（见 v1.2 §2.1）：
        | L1 | `interfaces/` | 118 | 27,337 | ... |
    """
    rows: dict[str, tuple[int, int]] = {}
    pat = re.compile(
        r"^\|\s*(L[1-4])\s*\|\s*\x60([a-z_]+)/\x60\s*\|\s*([\d,]+)\s*\|\s*([\d,]+)\s*\|",
        re.M,
    )
    for m in pat.finditer(text):
        layer = m.group(1)
        files = int(m.group(3).replace(",", ""))
        lines = int(m.group(4).replace(",", ""))
        rows[layer] = (files, lines)
    return rows or None


def _html_rows(text: str) -> dict[str, tuple[int, int]]:
    """从 HTML 的 `data-fw` 锚点里抽出 (文件, 行数)。

    HTML 侧用 `<span class="st" data-fw="L1">118 文件 · 27,337 行</span>`
    这类锚点承载数字 —— 与 md 的表格是同一批数字的两种呈现，两边都要核。
    """
    rows: dict[str, tuple[int, int]] = {}
    pat = re.compile(
        r'data-fw="(L[1-4]|total)"[^>]*>([\d,]+)\s*文件\s*·\s*([\d,]+)\s*行',
    )
    for m in pat.finditer(text):
        rows[m.group(1)] = (
            int(m.group(2).replace(",", "")),
            int(m.group(3).replace(",", "")),
        )
    return rows


def _cross_layer_edges() -> dict[tuple[str, str], int]:
    """实测跨层 import 边数（L1→L2 … L3→L4）。

    口径必须与 `sync_architecture_diagram._edges()` 完全一致 —— 同一个
    `layer_matrix.collect`、同一个 src 包根。边数同时写在架构图与框架 HTML
    两处，口径一旦分叉就会互相打架。
    """
    _, edges = lm.collect(PKG)
    return dict(edges)


def _html_edges(text: str) -> dict[tuple[str, str], int] | None:
    """从 HTML 的「跨层边：…」行里抽出 {(src, dst): n}。

    找不到该行时返回 None（页面改过版式 ⇒ 报出来，别当成「0 条边」）。
    """
    m = _HTML_EDGE_LINE_RE.search(text)
    if not m:
        return None
    out: dict[tuple[str, str], int] = {}
    for pm in _EDGE_PAIR_RE.finditer(m.group("body")):
        out[(pm.group("src"), pm.group("dst"))] = int(pm.group("n").replace(",", ""))
    return out or None


def _check_html_edges(
    text: str,
    edges: dict[tuple[str, str], int],
    quiet: bool = False,
) -> list[str]:
    """核对 HTML 的跨层边数行。返回偏差列表。"""
    got = _html_edges(text)
    if got is None:
        return [
            "HTML 里找不到「跨层边：…」行"
            "（期望形如「跨层边：L1→L2 77 · L1→L3 153 · …」）"
        ]

    problems: list[str] = []
    if not quiet:
        print()
        print(f"{'跨层边':10s} {'HTML':>8s} {'实测':>8s}")
    for src, dst in EDGE_PAIRS:
        want = edges.get((src, dst), 0)
        have = got.get((src, dst))
        mark = "OK " if have == want else "BAD"
        if not quiet:
            shown = "(缺失)" if have is None else str(have)
            print(f"{src}→{dst:6s} {shown:>8s} {want:>8d}   [{mark}]")
        if have is None:
            problems.append(f"HTML 跨层边缺 {src}→{dst}")
        elif have != want:
            problems.append(f"HTML 跨层边 {src}→{dst}：写 {have}，实测 {want}")
    return problems


def _show(path: Path) -> Path | str:
    """尽量给出仓库内相对路径；文件不在仓库内时退回绝对路径。"""
    try:
        return path.relative_to(ROOT)
    except ValueError:
        return path  # 合成仓库测试时文件不在仓库内


def _fmt_like(old: str, value: int) -> str:
    """按原字面量的分隔风格写新值（原值带千分位逗号则带，否则不带）。

    页面上的数字格式不统一（md 层行带逗号、合计行不带、HTML 全不带），
    回写时沿用**该处原有**的写法 —— 只换数字，不顺手统一格式。
    """
    return f"{value:,}" if "," in old else str(value)


def _doc_problems(
    text: str,
    doc_rows: dict[str, tuple[int, int]],
    actual: dict[str, dict[str, int]],
    total_files: int,
    total_lines: int,
    quiet: bool = False,
) -> list[str]:
    """核对 md 的层体量表与合计行。返回偏差列表（quiet=True 时不打印）。"""
    problems: list[str] = []

    if not quiet:
        print(f"{'层':4s} {'目录':12s} {'文档':>18s} {'实测':>18s}")
    for layer, dirname in LAYERS.items():
        doc_files, doc_lines = doc_rows.get(layer, (-1, -1))
        act = actual[layer]
        mark = "OK " if (doc_files, doc_lines) == (act["files"], act["lines"]) else "BAD"
        if not quiet:
            print(
                f"{layer:4s} {dirname:12s} "
                f"{doc_files:8d} 文件 {doc_lines:7,d} 行 "
                f"{act['files']:8d} 文件 {act['lines']:7,d} 行   [{mark}]"
            )
        if (doc_files, doc_lines) != (act["files"], act["lines"]):
            problems.append(
                f"{layer} {dirname}/: 文档写 {doc_files} 文件 / {doc_lines:,} 行，"
                f"实测 {act['files']} 文件 / {act['lines']:,} 行"
            )

    # 总计行（文档写 `| — | **合计** | **418** | **91,340** |`）
    m = _DOC_TOTAL_RE.search(text)
    if m:
        doc_tf = int(m.group("files").replace(",", ""))
        doc_tl = int(m.group("lines").replace(",", ""))
        mark = "OK " if (doc_tf, doc_tl) == (total_files, total_lines) else "BAD"
        if not quiet:
            print(f"{'—':4s} {'合计':12s} {doc_tf:8d} 文件 {doc_tl:7,d} 行 "
                  f"{total_files:8d} 文件 {total_lines:7,d} 行   [{mark}]")
        if (doc_tf, doc_tl) != (total_files, total_lines):
            problems.append(
                f"合计：文档写 {doc_tf} 文件 / {doc_tl:,} 行，"
                f"实测 {total_files} 文件 / {total_lines:,} 行"
            )
    else:
        problems.append("缺少「合计」行（期望 `| — | **合计** | **N** | **M** |`）")

    return problems


def _check_html(
    actual: dict[str, dict[str, int]],
    total_files: int,
    total_lines: int,
    edges: dict[tuple[str, str], int] | None = None,
    text: str | None = None,
    quiet: bool = False,
) -> list[str]:
    """核对 HTML 的 data-fw 锚点与跨层边数行（若 HTML 存在）。

    `text` 缺省读 HTML 文件；传入字符串则核对**给定文本**（`--write` 用它
    验证回写结果，避免"写坏了才发现"）。`edges` 缺省按当前工作树实测。
    """
    if text is None:
        if not HTML.exists():
            return []
        text = HTML.read_text(encoding="utf-8", errors="replace")
    if edges is None:
        edges = _cross_layer_edges()
    rows = _html_rows(text)
    if not rows:
        return ["HTML 里找不到 data-fw 锚点（期望 data-fw=\"L1\" + N 文件 · M 行）"]

    problems: list[str] = []
    expect = {k: (v["files"], v["lines"]) for k, v in actual.items()}
    expect["total"] = (total_files, total_lines)
    if not quiet:
        print()
        print(f"{'锚点':6s} {'HTML':>20s} {'实测':>20s}")
    for key in ["L1", "L2", "L3", "L4", "total"]:
        got = rows.get(key)
        want = expect[key]
        if got is None:
            problems.append(f'HTML 缺 data-fw="{key}" 锚点')
            if not quiet:
                print(f"{key:6s} {'(缺失)':>20s} {want[0]:8d} 文件 {want[1]:7,d} 行   [BAD]")
            continue
        mark = "OK " if got == want else "BAD"
        if not quiet:
            print(f"{key:6s} {got[0]:8d} 文件 {got[1]:7,d} 行 "
                  f"{want[0]:8d} 文件 {want[1]:7,d} 行   [{mark}]")
        if got != want:
            problems.append(
                f'HTML data-fw="{key}"：写 {got[0]} 文件 / {got[1]:,} 行，'
                f"实测 {want[0]} 文件 / {want[1]:,} 行"
            )
    problems += _check_html_edges(text, edges, quiet=quiet)
    return problems


def _problems_for(
    doc_text: str,
    html_text: str | None,
    actual: dict[str, dict[str, int]],
    total_files: int,
    total_lines: int,
    edges: dict[tuple[str, str], int] | None = None,
) -> list[str]:
    """用与检查模式**完全相同**的口径判断一份文本是否与实测一致。

    `--write` 回写前与落盘后各调一次 —— 写进去的数字若过不了这个判定，
    说明口径或替换有 bug，宁可还原也不能留下写坏的文件。
    """
    doc_rows = _doc_rows(doc_text)
    if doc_rows is None:
        return ["文档里找不到层体量表（期望形如 `| L1 | `interfaces/` | 118 | 27,337 |`）"]
    problems = _doc_problems(
        doc_text, doc_rows, actual, total_files, total_lines, quiet=True
    )
    if html_text is not None:
        problems += _check_html(
            actual, total_files, total_lines, edges=edges, text=html_text, quiet=True
        )
    return problems


def _rewrite_doc(
    text: str,
    actual: dict[str, dict[str, int]],
    total_files: int,
    total_lines: int,
    missed: list[str],
) -> str:
    """把 md 的层体量表与合计行换成实测值。返回新文本。"""
    seen: set[str] = set()

    def row_repl(m: re.Match) -> str:
        layer = m.group("layer")
        seen.add(layer)
        act = actual[layer]
        return (
            m.group("head")
            + _fmt_like(m.group("files"), act["files"])
            + m.group("mid")
            + _fmt_like(m.group("lines"), act["lines"])
            + m.group("tail")
        )

    text = _DOC_ROW_RE.sub(row_repl, text)
    for layer in LAYERS:
        if layer not in seen:
            missed.append(f"md 层行 {layer}")

    def total_repl(m: re.Match) -> str:
        return (
            m.group("head")
            + _fmt_like(m.group("files"), total_files)
            + m.group("mid")
            + _fmt_like(m.group("lines"), total_lines)
            + m.group("tail")
        )

    new_text, n = _DOC_TOTAL_RE.subn(total_repl, text)
    if n == 0:
        missed.append("md 合计行")
    return new_text


def _rewrite_html(
    text: str,
    actual: dict[str, dict[str, int]],
    total_files: int,
    total_lines: int,
    missed: list[str],
    edges: dict[tuple[str, str], int] | None = None,
) -> str:
    """把 HTML 的 5 个 data-fw 锚点换成实测值。返回新文本。"""
    expect = {k: (v["files"], v["lines"]) for k, v in actual.items()}
    expect["total"] = (total_files, total_lines)
    seen: set[str] = set()

    def anchor_repl(m: re.Match) -> str:
        key = m.group("key")
        seen.add(key)
        want_files, want_lines = expect[key]
        return (
            m.group("head")
            + _fmt_like(m.group("files"), want_files)
            + m.group("mid")
            + _fmt_like(m.group("lines"), want_lines)
            + m.group("tail")
        )

    text = _HTML_ANCHOR_RE.sub(anchor_repl, text)
    for key in ["L1", "L2", "L3", "L4", "total"]:
        if key not in seen:
            missed.append(f'HTML data-fw="{key}" 锚点')
    if edges is None:
        edges = _cross_layer_edges()
    return _rewrite_html_edges(text, edges, missed)


def _rewrite_html_edges(
    text: str,
    edges: dict[tuple[str, str], int],
    missed: list[str],
) -> str:
    """把 HTML 的「跨层边：…」一行换成实测值。返回新文本。

    只换数字：标签（L1→L2）、分隔符（·）、空白原样保留。页面改过版式导致
    该行找不到时，报「零命中」交人工核对，而不是静默跳过。
    """
    found = False

    def repl(m: re.Match) -> str:
        nonlocal found
        found = True

        def pair_repl(pm: re.Match) -> str:
            src, dst = pm.group("src"), pm.group("dst")
            want = edges.get((src, dst), 0)
            return pm.group("label") + _fmt_like(pm.group("n"), want)

        return "跨层边：" + _EDGE_PAIR_RE.sub(pair_repl, m.group("body"))

    new_text = _HTML_EDGE_LINE_RE.sub(repl, text)
    if not found:
        missed.append("HTML 跨层边行")
    return new_text



def _dirty_src_files() -> list[str]:
    """返回 src/ 下有未提交改动的文件列表（空 = 干净）。

    **为什么需要这道护栏**：--write 的实测口径取自**当前工作树**
    （_layer_totals 直接 rglob src/）。若 src/ 脏着，写进文档的数字就
    含并行会话**尚未提交**的改动 —— 与「先提交代码、再按提交树口径刷数字」
    的顺序正好相反：随后只提交文档、不提交 src，文档就会比提交树多出
    若干行。上一提交 bd93747a 的 6 行漂移正是这一族（数字在探针仍在树上时
    同步、提交前探针被移除）。

    判据复用仓内既有模式（scripts/zcode_batch_gate_hook.py）：
    ``git status --porcelain -- src/`` 输出非空 ⇒ src/ 是脏的。

    读不到 git（不在仓库里 / git 不可用）时**不拦** —— 门禁不该因为环境
    缺工具而误报；此时按「干净」处理。
    """
    import subprocess  # 局部导入：避免挪动下方常量的行号（docs 里有 file:line 钉死）

    try:
        proc = subprocess.run(
            ["git", "status", "--porcelain", "--", "src/"],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return []
    if proc.returncode != 0:
        return []
    out: list[str] = []
    for line in proc.stdout.splitlines():
        if len(line) < 4:
            continue
        path_part = line[3:].strip().strip(chr(34)).replace(chr(92), "/")
        if " -> " in path_part:
            path_part = path_part.split(" -> ", 1)[1].strip(chr(34))
        if path_part:
            out.append(path_part)
    return out

def write() -> tuple[bool, list[str]]:
    """把实测体量数字**回写**进框架 md 与 HTML。返回 (是否成功, 报告行)。

    设计约束（与 `sync_architecture_diagram.write()` 同款）：
    1. 只改**数字**，不动版式与文案结构 —— 每条替换都用带上下文的正则锚定，
       避免误伤同名数字（页面上还有历史对照表里的同形态数字）。
    2. 数字格式沿用**该处原有**写法（带不带千分位逗号）—— 只换数字，不统一格式。
    3. 写前先核对**新文本**、写后再核对**落盘内容**；任一次不过就还原原文件，
       宁可不动，也不能留下写坏的文件。
    4. 任何一条替换**零命中**都报出来 —— 说明文档结构变了（版式改过），
       需要人工核对，而不是静默跳过。
    5. 以**字节**为单位读写（不走 read_text/write_text 的换行转换），
       原文件的 CRLF / LF 风格原样保留，不产生整文件行尾 diff。
    6. **src/ 脏则拒写**（先判脏、后落盘，一个文件都不写）—— 实测口径取自
       当前工作树，src/ 有未提交改动时写进去的数字含在途改动，与提交树口径
       不一致（见 _dirty_src_files）。
    """
    dirty = _dirty_src_files()
    if dirty:
        return False, (
            [f"[X] src/ 有未提交改动（{len(dirty)} 个文件），拒绝回写："]
            + [f"    · {p}" for p in dirty]
            + [
                "",
                "  写入的数字会包含这些**未提交**的改动，与提交树口径不一致 ——",
                "  随后只提交文档、不提交 src，文档就会比提交树多出/少掉若干行。",
                "→ 先把 src/ 的改动提交（或 stash）后再回写。",
            ]
        )

    actual = _layer_totals()
    total_files = sum(v["files"] for v in actual.values())
    total_lines = sum(v["lines"] for v in actual.values())
    edges = _cross_layer_edges()

    if not DOC.exists():
        return False, [f"[X] 找不到 {_show(DOC)}"]

    doc_raw = DOC.read_bytes()
    doc_text = doc_raw.decode("utf-8")
    html_raw: bytes | None = None
    html_text: str | None = None
    if HTML.exists():
        html_raw = HTML.read_bytes()
        html_text = html_raw.decode("utf-8")

    report: list[str] = []
    missed: list[str] = []

    new_doc = _rewrite_doc(doc_text, actual, total_files, total_lines, missed)
    new_html = (
        _rewrite_html(html_text, actual, total_files, total_lines, missed, edges)
        if html_text is not None
        else None
    )

    # ── 写前核对：同一套口径判定新文本 ──
    problems = _problems_for(
        new_doc, new_html, actual, total_files, total_lines, edges
    )
    if problems:
        return False, (
            ["[X] 回写内容复核未通过 —— 未写入任何文件，请人工核对："] + problems
        )

    # ── 落盘 ──
    DOC.write_bytes(new_doc.encode("utf-8"))
    if new_html is not None and HTML.exists():
        HTML.write_bytes(new_html.encode("utf-8"))

    # ── 写后核对：落盘内容仍须与实测一致，否则还原 ──
    disk_problems = _problems_for(
        DOC.read_bytes().decode("utf-8"),
        HTML.read_bytes().decode("utf-8") if HTML.exists() else None,
        actual,
        total_files,
        total_lines,
        edges,
    )
    if disk_problems:
        DOC.write_bytes(doc_raw)
        if html_raw is not None and HTML.exists():
            HTML.write_bytes(html_raw)
        return False, (
            ["[X] 落盘后复核未通过 —— 已还原原文件，请人工核对："] + disk_problems
        )

    for path, old, new in [
        (DOC, doc_raw, new_doc.encode("utf-8")),
        (HTML, html_raw, new_html.encode("utf-8") if new_html is not None else None),
    ]:
        if new is None:
            continue
        shown = _show(path)
        if old == new:
            report.append(f"[OK] {shown} 已是最新（无改动）")
        else:
            report.append(f"[OK] 已回写 {shown}")
    report.append("  层体量：" + " · ".join(
        f"{ly} {actual[ly]['files']} 文件/{actual[ly]['lines']:,} 行" for ly in LAYERS
    ))
    report.append(f"  总计：{total_files} 文件 / {total_lines:,} 行")
    if missed:
        report.append("[!] 以下替换**零命中**（文档结构可能变了，需人工核对）：")
        report += [f"    - {m}" for m in missed]
    return True, report


def _print_dirty_hint(dirty: list[str]) -> None:
    """只读检查模式下，若 src/ 脏，提示实测值含在途改动。

    检查本身照常报告偏差（那是事实）；但读者容易把「实测」列当成提交树的
    值。这行提示说清：当前实测取自工作树，src/ 未提交 ⇒ 含在途改动。
    """
    if not dirty:
        return
    print()
    print(f"[!] src/ 有未提交改动（{len(dirty)} 个文件）—— 上面「实测」列含在途改动，"
          "不等同于提交树的值：")


# ── `--strict` 口径（2026-12-10 · 规划 S1 / 存卡 6720fb25）────────────────
# 默认口径 = warn：数字漂了只报告、退出码 0。**为什么**：并行会话在途改
# src/ 时层体量数字必然漂，此时门禁若硬失败会把整条流水线卡死 —— 批次 4/5
# 那样大改 src/ 的批次会被体量数字卡在提交前。
# `--strict` = 硬失败（退出码 1），供提交前与 CI 口径使用。
# 门禁接线（batch_gate 第 9 步、CI architecture-gates job）**显式传 --strict**
# ⇒ CI 与提交前的判定与本开关落地前完全一致；只有「裸跑」默认变成 warn。
# 注意：文档缺失 / 解析不出层体量表属「门禁跑不起来」，不是「偏差」——
# 两种口径都返回 1（见 main() 前两处早退）。

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="框架文档体量数字核对")
    ap.add_argument(
        "--write",
        action="store_true",
        help="把实测数字回写进框架 md 与 HTML（回写后自动复核，不过则还原）",
    )
    ap.add_argument(
        "--strict",
        action="store_true",
        help="有偏差即失败（默认只报告偏差、返回 0：并行窗口用；门禁与 CI 用本开关）",
    )
    # argv 缺省为 []（而不是 None）：测试里直接调 main() 时不该去吃 pytest 的
    # 命令行参数；命令行入口在 __main__ 里显式传 sys.argv[1:]。
    args = ap.parse_args(argv if argv is not None else [])

    if args.write:
        ok, report = write()
        print("\n".join(report))
        if ok:
            print()
            print("[OK] 框架文档（md + HTML）体量数字与跨层边数已按实测回写")
            return 0
        return 1

    if not DOC.exists():
        print(f"[X] 找不到 {DOC.relative_to(ROOT)}")
        return 1

    text = DOC.read_text(encoding="utf-8", errors="replace")
    doc_rows = _doc_rows(text)
    if doc_rows is None:
        print("[X] 文档里找不到层体量表（期望形如 `| L1 | `interfaces/` | 118 | 27,337 |`）")
        return 1

    actual = _layer_totals()
    total_files = sum(v["files"] for v in actual.values())
    total_lines = sum(v["lines"] for v in actual.values())
    edges = _cross_layer_edges()

    problems = _doc_problems(text, doc_rows, actual, total_files, total_lines)
    problems += _check_html(actual, total_files, total_lines, edges=edges)

    dirty = _dirty_src_files()

    print()
    if problems:
        if args.strict:
            print(f"[X] {len(problems)} 处体量数字与代码不一致（含跨层边数）：")
        else:
            print(f"[!] {len(problems)} 处体量数字与代码不一致（含跨层边数）"
                  "—— 默认 warn 口径（未 --strict），不失败：")
        for p in problems:
            print(f"    · {p}")
        print()
        print("→ 更新 docs/design/framework-and-principles-v1.2.md 与 "
              "docs/框架与理念 · v1.2.html 后重跑")
        print("或直接跑：python scripts/arch/check_framework_numbers.py --write")
        if not args.strict:
            print("提交前请用 --strict 复核："
                  "python scripts/arch/check_framework_numbers.py --strict")
        _print_dirty_hint(dirty)
        return 1 if args.strict else 0

    print("[OK] 框架文档（md + HTML）体量数字与跨层边数与代码一致")
    _print_dirty_hint(dirty)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

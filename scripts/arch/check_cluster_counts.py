#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""架构图 L3 子带 / L4 桶的簇内计数核对（只读门禁）。

**为什么需要它**：架构图上的层体量、跨层边数由
scripts/arch/sync_architecture_diagram.py 维护并有门禁，但**层内簇的计数**
（L3 三条子带的标题行与 13 个子框、L4 六个桶）一直靠人手刷新、无人校验：
2026-12-02 -> 2026-12-07 之间 L3 子带标题停在旧快照（15.2k 行 / 44 文件 …），
而当日实测已是 43 / 48 / 139 文件；L4 六桶相加 11.1k 却对不上同一张图上 L4
徽标的 12.6k —— 桶内之和与层徽标自相矛盾，也没有任何门禁报出来。

**本脚本查什么**（只读、只报告，不回写任何文档）：

1. L3 三条子带：每个子框（session / gateway / … / memory+hooks+skills）的
   文件数与行数 == 实测值；子带标题行的文件数 / 行数 == 其子项之和。
2. L4 六个桶（llm / storage / observability / utils / web·git / 其余）：
   每个桶 == 实测值；六桶之和 == 同一张图上 L4 层徽标的文件数 / 行数。

**实测口径**（与 scripts/arch/sync_architecture_diagram.py::_layer_stats 一致）：
从 src/ 起 rglob("*.py")，跳过 __pycache__，行数用
read_text(encoding="utf-8", errors="replace").splitlines()。

**取值方式**：直接解析架构图里的 <text x=".." y=".."> 元素，用坐标锚定
每个子带标题 / 子框 / 桶 —— 图上别处也有 "N 文件 M" 形态的注解（如 L2 区的
"kernel/evolution 19 文件"），只按坐标取才不会误伤同数字的别处。

**退出码**：0 = 全部一致；1 = 有偏差（打印出错处坐标 / 文字与实测值）。
"""
from __future__ import annotations

import argparse
import html
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

# 归属口径与实测在 cluster_layout（sync_architecture_diagram 也用它 ⇒
# 「同步脚本写完的图」与「簇内门禁期望的图」用的是同一套定义，不会各写一份而漂移）。
from cluster_layout import (  # noqa: E402
    L3_STRIPS,
    L4_BADGE_FILES,
    L4_BADGE_LINES,
    L4_BUCKETS,
)
from cluster_layout import count as _count
from cluster_layout import k as _k
from cluster_layout import source_lines as _source_lines

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"
PKG = SRC / "agentnodes"
DIAGRAM = ROOT / "docs" / "architecture-diagram.html"

# Windows 默认控制台是 GBK：不可编码字符（✅ 等）会让 print 直接抛
# UnicodeEncodeError —— 门禁在「全部 [OK]」之后崩掉，退出码 1，看起来像
# 检查失败。errors="replace" 把不可编码字符降级为 '?' 而不是抛异常。
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(errors="replace")




# ── 架构图取值 ────────────────────────────────────────────────────────

_TEXT_RE = re.compile(r"<text\b([^>]*)>(.*?)</text>", re.S)
_X_RE = re.compile(r'\bx="(-?\d+)"')
_Y_RE = re.compile(r'\by="(-?\d+)"')
_BOX_RE = re.compile(r"([0-9]+)\s*文件\s*([0-9,]+)")
_TITLE_RE = re.compile(r"([0-9.]+)k\s*行\s*·\s*([0-9]+)\s*文件")
_K_RE = re.compile(r"([0-9.]+)k\s*行")
_FILES_RE = re.compile(r"([0-9]+)\s*文件")
_K_ONLY_RE = re.compile(r"^([0-9.]+)k$")
_TAG_RE = re.compile(r"<[^>]+>")


def _svg_texts(text: str) -> dict[tuple[int, int], str]:
    """把架构图里的 <text x=".." y=".."> 元素收成 (x, y) -> 文字。"""
    out: dict[tuple[int, int], str] = {}
    for m in _TEXT_RE.finditer(text):
        attrs, inner = m.group(1), m.group(2)
        xm, ym = _X_RE.search(attrs), _Y_RE.search(attrs)
        if not xm or not ym:
            continue
        inner = _TAG_RE.sub("", inner)
        out[(int(xm.group(1)), int(ym.group(1)))] = html.unescape(inner).strip()
    return out




def _box_value(raw: str) -> tuple[int, int] | None:
    """解析 "20 文件 9,065" -> (20, 9065)。"""
    m = _BOX_RE.search(raw)
    if not m:
        return None
    return int(m.group(1)), int(m.group(2).replace(",", ""))


def _k_only_value(raw: str) -> str | None:
    """解析 L4 桶的旧写法 "4.7k"（只有行数、没有文件数）。"""
    m = _K_ONLY_RE.match(raw.strip())
    return f"{m.group(1)}k" if m else None


def _title_value(raw: str) -> tuple[str, int] | None:
    """解析 "15.5k 行 · 43 文件" -> ("15.5k", 43)。"""
    m = _TITLE_RE.search(raw)
    if not m:
        return None
    return f"{m.group(1)}k", int(m.group(2))


def _files_value(raw: str) -> int | None:
    """解析 L4 徽标的 "67 文件"。"""
    m = _FILES_RE.search(raw)
    return int(m.group(1)) if m else None


def _k_value(raw: str) -> str | None:
    """解析 L4 徽标的 "12.9k 行"。"""
    m = _K_RE.search(raw)
    return f"{m.group(1)}k" if m else None


# ── 核对 ──────────────────────────────────────────────────────────────


def _check_box(
    label: str,
    at: tuple[int, int],
    raw: str,
    measured: tuple[int, int],
    problems: list[str],
) -> tuple[int, int]:
    """核对一个子框 / 桶：返回图上写着的 (文件数, 行数)（取不到时返回 (0, 0)）。

    图上两种写法都认：
      "20 文件 9,065" —— 文件数 + 精确行数，逐项比；
      "4.7k"          —— 旧写法只有行数，行数按 k 精度比，文件数无从核对。
    """
    parsed = _box_value(raw)
    if parsed is not None:
        ok = parsed == measured
        if not ok:
            problems.append(
                f"{label} @ {at}：图上写 {parsed[0]} 文件 / {parsed[1]:,} 行，"
                f"实测 {measured[0]} 文件 / {measured[1]:,} 行"
            )
        print(
            f"    {'[OK]' if ok else '[X] '} {label:<22} 图上 {parsed[0]} 文件 /"
            f" {parsed[1]:,} 行   实测 {measured[0]} 文件 / {measured[1]:,} 行"
        )
        return parsed

    only_k = _k_only_value(raw)
    if only_k is None:
        problems.append(
            f"{label} @ {at}：图上取不到「N 文件 M」也取不到「N k」（读到 {raw!r}）"
            " —— 坐标锚点可能已失效，需重新核对本脚本的锚点表"
        )
        print(f"    [X] {label}: 计数缺失 @ {at}")
        return (0, 0)

    ok = only_k == _k(measured[1])
    if not ok:
        problems.append(
            f"{label} @ {at}：图上写 {only_k} 行，实测 {_k(measured[1])} 行"
            f"（{measured[0]} 文件 / {measured[1]:,} 行）"
        )
    print(
        f"    {'[OK]' if ok else '[X] '} {label:<22} 图上 {only_k}（无文件数）"
        f"   实测 {measured[0]} 文件 / {measured[1]:,} 行"
    )
    return (0, 0)


def _check_strip(
    strip: dict,
    texts: dict[tuple[int, int], str],
    files: list[tuple[Path, int]],
    problems: list[str],
) -> None:
    """核对一条 L3 子带：标题行 + 全部子框。"""
    label = strip["label"]
    title_raw = texts.get(strip["title"], "")
    title = _title_value(title_raw)
    if title is None:
        problems.append(
            f"L3 子带 {label}：标题 @ {strip['title']} 取不到「N k 行 · N 文件」"
            f"（读到 {title_raw!r}） —— 坐标锚点可能已失效"
        )
        print(f"  [X] {label}: 标题缺失 @ {strip['title']}")
        return
    title_k, title_files = title

    m_files = m_lines = 0
    d_files = d_lines = 0
    for box_label, at, include, exclude in strip["boxes"]:
        measured = _count(files, include, exclude)
        m_files += measured[0]
        m_lines += measured[1]
        parsed = _check_box(
            f"L3 子框 {label}/{box_label}", at, texts.get(at, ""), measured, problems
        )
        d_files += parsed[0]
        d_lines += parsed[1]

    sum_k = _k(m_lines)
    ok = title_files == m_files and title_k == sum_k
    if not ok:
        problems.append(
            f"L3 子带 {label} 标题 @ {strip['title']}：图上写 {title_files} 文件 /"
            f" {title_k} 行，子项之和 {m_files} 文件 / {sum_k} 行"
        )
    print(
        f"  {'[OK]' if ok else '[X] '} {label} 标题：{title_files} 文件 / {title_k} 行"
        f"   子项之和 {m_files} 文件 / {sum_k} 行"
    )

    # 图内自洽：标题 vs 图上子框之和
    if d_files and (title_files != d_files or title_k != _k(d_lines)):
        problems.append(
            f"L3 子带 {label} 标题与图上子框不自洽：标题 {title_files} 文件 /"
            f" {title_k} 行，子上子框相加 {d_files} 文件 / {_k(d_lines)} 行"
        )


def _check_l4(
    texts: dict[tuple[int, int], str],
    files: list[tuple[Path, int]],
    problems: list[str],
) -> tuple[int, int]:
    """核对 L4 六个桶 + 层徽标，返回实测六桶之和 (文件数, 行数)。"""
    m_files = m_lines = 0
    d_files = d_lines = 0
    exact = True
    for label, at, include, exclude in L4_BUCKETS:
        measured = _count(files, include, exclude)
        m_files += measured[0]
        m_lines += measured[1]
        parsed = _check_box(
            f"L4 桶 {label}", at, texts.get(at, ""), measured, problems
        )
        if parsed[0]:
            d_files += parsed[0]
            d_lines += parsed[1]
        else:
            exact = False

    badge_files = _files_value(texts.get(L4_BADGE_FILES, ""))
    badge_k = _k_value(texts.get(L4_BADGE_LINES, ""))
    if badge_files is None or badge_k is None:
        problems.append(
            f"L4 层徽标 @ {L4_BADGE_FILES}/{L4_BADGE_LINES}：取不到「N 文件 / N k 行」"
        )
        print("  [X] L4 层徽标缺失")
        return (m_files, m_lines)

    sum_k = _k(m_lines)
    ok = badge_files == m_files and badge_k == sum_k
    if not ok:
        problems.append(
            f"L4 层徽标：图上写 {badge_files} 文件 / {badge_k} 行，六桶之和 "
            f"{m_files} 文件 / {sum_k} 行"
        )
    print(
        f"  {'[OK]' if ok else '[X] '} L4 徽标 vs 六桶之和：{badge_files} 文件 /"
        f" {badge_k} 行   实测 {m_files} 文件 / {sum_k} 行"
    )

    # 图内自洽：徽标 vs 图上六桶数字之和（桶内之和 != 层徽标即自相矛盾）
    if exact and (badge_files != d_files or badge_k != _k(d_lines)):
        problems.append(
            f"L4 层徽标与图上六桶数字不自洽：徽标 {badge_files} 文件 / {badge_k} 行，"
            f"桶之和 {d_files} 文件 / {_k(d_lines)} 行"
        )
    return (m_files, m_lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="架构图簇内计数核对")
    ap.add_argument(
        "--diagram",
        default=str(DIAGRAM),
        help="架构图路径（默认 docs/architecture-diagram.html）",
    )
    args = ap.parse_args(argv)

    diagram = Path(args.diagram)
    if not diagram.exists():
        print(f"[X] 架构图不存在: {diagram}")
        return 1

    texts = _svg_texts(diagram.read_text(encoding="utf-8", errors="replace"))
    files = _source_lines()
    problems: list[str] = []

    print(f"架构图: {diagram}")
    print("口径: src/ rglob(*.py) · 跳过 __pycache__ · 行数 = splitlines()")
    print()
    print("L3 子带：")
    for strip in L3_STRIPS:
        _check_strip(strip, texts, files, problems)

    print()
    print("L4 桶：")
    _check_l4(texts, files, problems)

    print()
    if problems:
        print(f"[X] {len(problems)} 处簇内计数与代码不一致：")
        for p in problems:
            print(f"    · {p}")
        print()
        print("→ 按实测刷新架构图上的簇内数字后重跑")
        print("  （层体量 / 跨层边数仍由 sync_architecture_diagram.py --write 维护）")
        return 1

    print("架构图簇内计数与代码一致 [OK]")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

# -*- coding: utf-8 -*-
"""架构图「簇内计数」的归属口径与实测 —— sync 与门禁共用的**唯一真源**。

**为什么抽出来**：L3 三条子带与 L4 六个桶的归属规则（哪些目录算哪个簇、
哪些文件要排除）此前只写在 check_cluster_counts.py 里，而真正维护图上数字的
sync_architecture_diagram.py 看不到这套口径 —— 于是「同步脚本写完的图」与
「簇内门禁期望的图」在簇内计数上永远不一致，只能靠人手改 HTML。

**归属描述**：(src/agentnodes 相对路径, 种类) 三元组：

- ``dir``  = 含子目录的目录（如 kernel/agent）
- ``file`` = 单个文件（如 foundation/utils/git.py）
- ``top``  = 目录下**直接**子文件、不含子目录（如 foundation 顶层 *.py）

**实测口径**（与 sync_architecture_diagram.py::_layer_stats 一致）：
从 src/ 起 rglob("*.py")，跳过 __pycache__，行数用
read_text(encoding="utf-8", errors="replace").splitlines()。

口径沿用 2026-11-04 v9.0 的原始分法：web·git = web/ + utils/git.py，
utils 去掉 git.py，其余 = foundation 顶层 *.py + foundation/config/。
"""
from __future__ import annotations

import html
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"
PKG = SRC / "agentnodes"


# ── 归属描述的三个构造器 ─────────────────────────────────────────────


def _d(*paths: str) -> tuple[tuple[str, str], ...]:
    """目录（含子目录）。"""
    return tuple(("dir", p) for p in paths)


def _f(*paths: str) -> tuple[tuple[str, str], ...]:
    """单个文件。"""
    return tuple(("file", p) for p in paths)


def _t(*paths: str) -> tuple[tuple[str, str], ...]:
    """目录下直接子文件（不含子目录）。"""
    return tuple(("top", p) for p in paths)


#: L3 三条子带：标题坐标 + 子框（标签, 坐标, 归属, 排除）
#: 口径：strip1 = session + gateway + orchestration + events；
#: strip2 = runtimes + workflow + swarm + evolution；
#: strip3 = agent + permission + context + memory + hooks + skills。
L3_STRIPS: list[dict] = [
    {
        "label": "事实源与控制面",
        "title": (196, 992),
        "boxes": [
            ("session", (206, 1092), _d("kernel/session"), ()),
            ("gateway", (206, 1154), _d("kernel/gateway"), ()),
            ("orchestration", (206, 1216), _d("kernel/orchestration"), ()),
            ("events", (206, 1264), _d("kernel/events"), ()),
        ],
    },
    {
        "label": "执行面",
        "title": (632, 992),
        "boxes": [
            ("runtimes", (642, 1056), _d("kernel/runtimes"), ()),
            ("workflow", (642, 1118), _d("kernel/workflow"), ()),
            ("swarm", (642, 1166), _d("kernel/swarm"), ()),
            ("evolution", (642, 1242), _d("kernel/evolution"), ()),
        ],
    },
    {
        "label": "能力面",
        "title": (1068, 992),
        "boxes": [
            (
                "agent/loop+strategy",
                (1078, 1096),
                _d("kernel/agent/loop", "kernel/agent/strategy"),
                (),
            ),
            (
                "agent 其余",
                (1078, 1182),
                _d("kernel/agent"),
                _d("kernel/agent/loop", "kernel/agent/strategy"),
            ),
            ("permission", (1078, 1244), _d("kernel/permission"), ()),
            ("context", (1322, 1244), _d("kernel/context"), ()),
            (
                "memory+hooks+skills",
                (1078, 1288),
                _d("kernel/memory", "kernel/hooks", "kernel/skills"),
                (),
            ),
        ],
    },
]

#: L4 六个桶（标签, 坐标, 归属, 排除）
L4_BUCKETS: list[tuple] = [
    ("llm", (194, 1528), _d("foundation/llm"), ()),
    ("storage", (418, 1528), _d("foundation/storage"), ()),
    ("observability", (866, 1528), _d("foundation/observability"), ()),
    (
        "utils",
        (642, 1528),
        _d("foundation/utils"),
        _f("foundation/utils/git.py"),
    ),
    (
        "web·git",
        (1090, 1528),
        _d("foundation/web") + _f("foundation/utils/git.py"),
        (),
    ),
    ("其余", (1314, 1528), _d("foundation/config") + _t("foundation"), ()),
]

#: L4 层徽标（层体量归 sync_architecture_diagram 维护，这里只当尺子用）
L4_BADGE_FILES = (86, 1520)
L4_BADGE_LINES = (86, 1538)


# ── 实测 ──────────────────────────────────────────────────────────────


def source_lines() -> list[tuple[Path, int]]:
    """实测：src/ 下所有 *.py 的 (路径, 行数)，跳过 __pycache__。"""
    out: list[tuple[Path, int]] = []
    for path in sorted(SRC.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        n = len(path.read_text(encoding="utf-8", errors="replace").splitlines())
        out.append((path, n))
    return out


def rel(path: Path) -> str:
    """src/agentnodes 相对路径（POSIX 风格）。不在包内则空串。"""
    try:
        return path.relative_to(PKG).as_posix()
    except ValueError:
        return ""


def hit(rel_path: str, groups: tuple[tuple[str, str], ...]) -> bool:
    """rel_path 是否命中 groups 里的任一归属。"""
    for kind, target in groups:
        if kind == "dir":
            if rel_path == target or rel_path.startswith(target + "/"):
                return True
        elif kind == "file":
            if rel_path == target:
                return True
        else:  # top：目录下直接子文件，不含子目录
            if rel_path.startswith(target + "/") and rel_path.count("/") == 1:
                return True
    return False


def count(
    files: list[tuple[Path, int]],
    include: tuple[tuple[str, str], ...],
    exclude: tuple[tuple[str, str], ...] = (),
) -> tuple[int, int]:
    """按口径挑出文件集合，返回 (文件数, 行数)。"""
    n_files = n_lines = 0
    for path, n in files:
        rel_path = rel(path)
        if not rel_path or hit(rel_path, exclude):
            continue
        if hit(rel_path, include):
            n_files += 1
            n_lines += n
    return n_files, n_lines


def k(lines: int) -> str:
    """行数 -> 图上的 k 写法（与 sync_architecture_diagram 同格式）。"""
    return f"{lines / 1000:.1f}k"


# ── 架构图取值（按坐标锚定）─────────────────────────────────────────
#: <text> 元素的属性与内容
_TEXT_RE = re.compile(r"<text\b([^>]*)>(.*?)</text>", re.S)
_X_RE = re.compile(r'\bx="(-?\d+)"')
_Y_RE = re.compile(r'\by="(-?\d+)"')
_TAG_RE = re.compile(r"<[^>]+>")


def svg_texts(text: str) -> dict[tuple[int, int], str]:
    """把架构图里的 <text x=".." y=".."> 元素收成 (x, y) -> 文字。

    按坐标取值而不是按文字内容匹配 —— 图上别处也有 "N 文件 M" 形态的注解，
    只按坐标取才不会误伤同数字的别处。
    """
    out: dict[tuple[int, int], str] = {}
    for m in _TEXT_RE.finditer(text):
        attrs, inner = m.group(1), m.group(2)
        xm, ym = _X_RE.search(attrs), _Y_RE.search(attrs)
        if not xm or not ym:
            continue
        inner = _TAG_RE.sub("", inner)
        out[(int(xm.group(1)), int(ym.group(1)))] = html.unescape(inner).strip()
    return out

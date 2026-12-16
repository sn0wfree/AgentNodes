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
utils 去掉 git.py，其余 = foundation 顶层 *.py + foundation/config/ +
foundation/mcp/（外部 MCP client 的协议与传输，2026-12-13 起并入「其余」桶）+
foundation/patch/（patch 语法/应用器，2026-12-14 起并入「其余」桶）。

**新增 foundation 子包必须登记进「其余」桶**，否则「六桶之和 == L4 层体量」
这条恒等校验会报「归属口径有漏」并拒绝写图（实测：漏 5 个文件即整步失败）。

**本模块还承担两件事**（都是「唯一真源」的延伸，避免同一口径各写一份）：

1. **图上回写**（`rewrite_cluster_counts` / `set_text_at`）—— sync 的
   `--write` 与 check_cluster_counts.py 的 `--write` 共用同一份写法
   （按坐标锚定、只换计数片段），两个写入口不会把图改出两种形态。
2. **层体量实测**（`layer_totals`）—— 用 layer_matrix 的层归属判定原语算各层
   文件数 / 行数，与 sync_architecture_diagram._layer_stats 同口径（后者改为
   调用本函数）：「六桶之和 == L4 层体量」这条恒等校验才有意义。
"""
from __future__ import annotations

import html
import re
import subprocess
import sys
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
    (
        "其余",
        (1314, 1528),
        _d("foundation/config")
        + _d("foundation/mcp")
        + _d("foundation/patch")
        + _t("foundation"),
        (),
    ),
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


# ── 层体量实测（layer_matrix 判定原语）───────────────────────────────


def _ensure_arch_on_path() -> None:
    """把 scripts/arch 放进 sys.path（layer_matrix 与本模块同目录）。

    本模块可能被直接按**文件路径**加载（tests 里的 _load），此时同目录的
    layer_matrix 不在 sys.path 上 —— 局部导入前先补一次。
    """
    d = str(Path(__file__).resolve().parent)
    if d not in sys.path:
        sys.path.insert(0, d)


def layer_totals(files: list[tuple[Path, int]]) -> dict[str, dict[str, int]]:
    """各层的文件数 / 行数（层归属 = layer_matrix 的判定原语）。

    口径与 sync_architecture_diagram._layer_stats **完全一致**（同一个
    layer_matrix、一个 src 根、同样的行数口径、同样的 __init__ 归属）——
    「六桶之和 == L4 层体量」这条恒等校验，两边必须用同一把尺子。
    """
    _ensure_arch_on_path()
    import layer_matrix as lm  # 局部导入：见 _ensure_arch_on_path

    out: dict[str, dict[str, int]] = {}
    for path, n in files:
        rel = path.relative_to(SRC).with_suffix("")
        parts = list(rel.parts)
        if parts and parts[-1] == "__init__":
            parts = parts[:-1]
        layer = lm.resolve_layer(".".join(parts))
        if layer is None:
            continue
        slot = out.setdefault(layer, {"files": 0, "lines": 0})
        slot["files"] += 1
        slot["lines"] += n
    return out


# ── 图上回写（簇内计数）────────────────────────────────────────────────


def set_text_at(
    text: str,
    at: tuple[int, int],
    pattern: str,
    value: str,
    missed: list[str],
    label: str,
) -> str:
    """把图上 (x, y) 处 <text> 里的**计数片段**替换成 value。

    只换数字、不动同一行里的其它文字 —— 有的簇计数行前面带说明
    （如 swarm 的「层循环退役 → 编译到 GraphEngine · 6 文件 1,563」），
    整行替换会把说明删掉。门禁侧用同样的正则解析，两边一致。

    按**坐标**锚定而不是按文字内容匹配 —— 图上别处也有 "N 文件 M" 形态的
    注解，只按坐标取才不会误伤同数字的别处。

    零命中（元素不在 / 行内形态不符）时原样保留并记入 missed —— 静默跳过
    会留下一个看着正常、实则过时的数字。
    """
    x, y = at
    pat = re.compile(
        r'(<text\b[^>]*\bx="' + str(x) + r'"[^>]*\by="' + str(y) + r'"[^>]*>)(.*?)(</text>)',
        re.S,
    )

    def repl(m: re.Match) -> str:
        cnt = re.subn(pattern, value, m.group(2), count=1)
        if cnt[1] == 0:
            missed.append(label + "（行内计数形态不符）")
            return m.group(0)
        return m.group(1) + cnt[0] + m.group(3)

    new_text, n = pat.subn(repl, text, count=1)
    if n == 0:
        missed.append(label)
    return new_text


def rewrite_cluster_counts(
    text: str,
    files: list[tuple[Path, int]],
    missed: list[str],
) -> tuple[str, int, int]:
    """把 L3 子带 / L4 六桶的簇内计数写回图上（按坐标锚定）。

    归属口径与 check_cluster_counts.py 共用本模块 —— 否则「同步脚本写完的图」
    与「簇内门禁期望的图」各写一套口径而漂移（此前六桶只能人手改 HTML）。

    写回范围：L3 三条子带的标题行 + 13 个子框、L4 六个桶。L4 层徽标由
    check_cluster_counts.py 按六桶之和刷新（门禁拿它当尺子）。

    返回 (新文本, 六桶文件数, 六桶行数)。
    """
    for strip in L3_STRIPS:
        s_files = s_lines = 0
        for box_label, at, include, exclude in strip["boxes"]:
            n_files, n_lines = count(files, include, exclude)
            s_files += n_files
            s_lines += n_lines
            text = set_text_at(
                text,
                at,
                r"[0-9]+\s*文件\s*[0-9,]+",
                f"{n_files} 文件 {n_lines:,}",
                missed,
                f"L3 子框 {strip['label']}/{box_label}",
            )
        text = set_text_at(
            text,
            strip["title"],
            r"[0-9.]+k\s*行\s*·\s*[0-9]+\s*文件",
            f"{k(s_lines)} 行 · {s_files} 文件",
            missed,
            f"L3 子带标题 {strip['label']}",
        )

    b_files = b_lines = 0
    for bucket_label, at, include, exclude in L4_BUCKETS:
        n_files, n_lines = count(files, include, exclude)
        b_files += n_files
        b_lines += n_lines
        text = set_text_at(
            text, at, r"[0-9.]+k", k(n_lines), missed, f"L4 桶 {bucket_label}"
        )
    return text, b_files, b_lines


def rewrite_l4_badge(text: str, files: int, lines: int, missed: list[str]) -> str:
    """把 L4 层徽标的文件数 / 行数换成实测值。

    徽标本身是「层体量」性质的数字，但簇内门禁拿**六桶之和**当尺子
    （桶漏算 ⇒ 徽标与桶自相矛盾）。六桶之和 ≡ L4 层体量（已实测恒等），
    所以这里用六桶之和写徽标 —— 与 sync_architecture_diagram 写层徽标的
    结果一致，两个写入口不会把同一处徽标改出两种数字。
    """
    text = set_text_at(
        text,
        L4_BADGE_FILES,
        r"[0-9]+\s*文件",
        f"{files} 文件",
        missed,
        "L4 层徽标文件数",
    )
    text = set_text_at(
        text,
        L4_BADGE_LINES,
        r"[0-9.]+k\s*行",
        f"{k(lines)} 行",
        missed,
        "L4 层徽标行数",
    )
    return text


# ── 工作树护栏（src/ 脏则拒写）─────────────────────────────────────────


def dirty_src_files() -> list[str]:
    """返回 src/ 下有未提交改动的文件列表（空 = 干净）。

    **为什么需要这道护栏**：--write 的实测口径取自**当前工作树**
    （source_lines 直接扫 src/）。若 src/ 脏着，写进图里的数字就含并行
    会话**尚未提交**的改动 —— 与「先提交代码、再按提交树口径刷数字」的
    顺序正好相反：随后只提交图、不提交 src，图就会比提交树多出若干行。

    判据复用仓内既有模式（scripts/zcode_batch_gate_hook.py）：
    ``git status --porcelain -- src/`` 输出非空 ⇒ src/ 是脏的。

    读不到 git（不在仓库里 / git 不可用）时**不拦** —— 门禁不该因为环境
    缺工具而误报；此时按「干净」处理。
    """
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


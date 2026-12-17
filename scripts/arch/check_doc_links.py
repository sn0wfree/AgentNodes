# -*- coding: utf-8 -*-
"""文档相对链接可达性核对。

**为什么需要它**：`docs/` 下的文档会随批次被搬迁（`design/` -> `archive/`、
新增专题文件夹等）。相对链接跟着搬就会失效，而仓内没有任何机制会发现死链
——治理方案 G5 已把这条记为待补的缺口（`docs/design/docs-governance-plan-20261204.md`
§G5：`INDEX 与 docs/**/*.md 里的相对链接随搬迁失效`）。

职责边界：
  - 只判定**链接目标是否存在**（路径可达性）
  - 不判定文档内容是否过期、不改任何文档
  - 不校验 `docs/archive/` 里的历史内容时效性（那里引用旧路径是历史事实）

解析口径（已实测校准，改动请同步 INDEX 与本注释）：
  - 先剥离围栏代码块（```）与行内代码（`...`），否则代码块里的
    Rich 标记 `](ctx)` 会被误报成死链
  - 跳过 `http://` / `https://` / `mailto:` / 纯 `#锚点`
  - 目标里的 `%20` 解码为空格；**目标本身可以含空格**（本仓文件名含
    空格与 `·`，不得按空格切分目标）
  - 目标形如 `路径 "标题"` 时只取路径部分
  - 目标含 `{` `}` 视为模板占位，跳过
  - 去掉路径上的 `#锚点` 片段后再判定存在性

退出码：0 = 全部可达 / 1 = 存在死链（与 scripts/arch/ 其余门禁一致）。
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DOCS = ROOT / "docs"

#: Markdown 行内链接：只取 `](目标)` 的目标部分
_LINK = re.compile(r"\]\(([^()]+)\)")
#: 围栏代码块起止行（``` 或 ~~~）
_FENCE = re.compile(r"^\s*(?:```|~~~)")
#: 行内代码
_INLINE_CODE = re.compile(r"`[^`]*`")
#: 形如 `路径 "标题"` / `路径 '标题'`
_TITLE_SUFFIX = re.compile(r'^(.*?)\s+["\'][^"\']*["\']$')
#: 任何带 scheme 的 URI
_URI_SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")


def _strip_code(text: str) -> str:
    """剥离围栏代码块与行内代码，只留可解析的 Markdown 正文。

    **行号保真**：代码块内的行（含围栏标记行本身）替换为**空行**而不是删除，
    否则行号会随代码块长度漂移 —— 死链报告里的行号必须是原文件行号。
    """
    kept: list[str] = []
    in_fence = False
    for line in text.splitlines():
        if _FENCE.match(line):
            in_fence = not in_fence
            kept.append("")
            continue
        if in_fence:
            kept.append("")
            continue
        kept.append(_INLINE_CODE.sub("", line))
    return "\n".join(kept)


def _normalize_target(raw: str) -> str | None:
    """把 Markdown 链接目标规整为可判定的相对路径；不可判定时返回 None。"""
    target = raw.strip()
    if not target:
        return None
    # 纯锚点 / 绝对 URI / 模板占位，一律跳过
    if target.startswith("#"):
        return None
    if _URI_SCHEME.match(target):
        return None
    # `<路径>` 包裹形式
    if target.startswith("<") and target.endswith(">"):
        target = target[1:-1].strip()
    # `路径 "标题"` -> 只取路径
    titled = _TITLE_SUFFIX.match(target)
    if titled:
        target = titled.group(1).strip()
    # 去掉 #锚点 片段
    target = target.split("#", 1)[0].strip()
    if not target:
        return None
    # 模板占位（`{e.path.name}` 之类）不是真实路径
    if "{" in target or "}" in target:
        return None
    # %20 解码 —— 目标可含空格，不得按空格切分
    return target.replace("%20", " ")


def _resolve(md: Path, target: str) -> Path:
    """按「相对于链接所在文件的目录」解析目标；`/` 开头按仓库根解释。"""
    if target.startswith("/"):
        return (ROOT / target.lstrip("/")).resolve()
    return (md.parent / target).resolve()


def _scan(docs_root: Path) -> tuple[list[tuple[str, int, str]], int, int]:
    """扫描 docs 下全部 md。

    返回 (死链列表, 参与判定的相对链接总数, 扫描文件数)；死链元素为
    (相对路径, 行号, 目标)。
    """
    dead: list[tuple[str, int, str]] = []
    total = 0
    files = 0
    for md in sorted(docs_root.rglob("*.md")):
        try:
            raw = md.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        files += 1
        body = _strip_code(raw)
        for lineno, line in enumerate(body.splitlines(), start=1):
            for match in _LINK.finditer(line):
                target = _normalize_target(match.group(1))
                if target is None:
                    continue
                total += 1
                if not _resolve(md, target).exists():
                    rel = md.relative_to(docs_root.parent).as_posix()
                    dead.append((rel, lineno, target))
    return dead, total, files


def find_dead_links(docs_root: Path = DOCS) -> list[tuple[str, int, str]]:
    """扫描 docs 下全部 md，返回 (相对路径, 行号, 目标) 形式的死链列表。"""
    return _scan(docs_root)[0]


def main() -> int:
    if not DOCS.is_dir():
        print("[X] docs/ not found")
        return 1
    dead, total, files = _scan(DOCS)
    if dead:
        print(f"[X] {len(dead)} dead relative link(s) under docs/ "
              f"({total} relative links checked):")
        for rel, lineno, target in dead:
            print(f"[X] {rel}:{lineno} -> {target}")
        return 1
    print(f"[OK] docs relative links: {total} relative links reachable "
          f"({files} md files scanned)")
    return 0


if __name__ == "__main__":
    sys.exit(main())

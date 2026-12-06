# -*- coding: utf-8 -*-
"""基因位点只读盘点（gene locus inventory）。

用途：给 ``AGENTS.md`` 的 10 条核心原则与 ``.rules/rules.md`` 的 20 条 R-规则
分配稳定 locus ID、计算内容哈希、记录来源行号，产出可 diff 的清单。

**只读**：本脚本不写 ``AGENTS.md`` / ``.rules/rules.md``，只读它们并输出清单。

口径（2026-12-06 用户裁决）：
- 原则即最小单元：每条原则 / R-规则 = 1 个 locus，不切 bullet。
- R-规则的四个字段（触发/做法/失败/来源）是结构 slot，不单独编号。
- 内容哈希 = 该 locus 段落的规范化文本（LF、去行尾空白）的 sha256。

用法::

    python scripts/dev/gene_locus_inventory.py            # 打印 JSON
    python scripts/dev/gene_locus_inventory.py --write    # 写入 docs/design/
    python scripts/dev/gene_locus_inventory.py --check    # 与已存清单比对，变了返回 1
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
AGENTS = ROOT / "AGENTS.md"
RULES = ROOT / ".rules" / "rules.md"
OUT_DIR = ROOT / "docs" / "design"
OUT_JSON = OUT_DIR / "gene-locus-manifest-20261206.json"
OUT_MD = OUT_DIR / "gene-locus-manifest-20261206.md"

_PRINCIPLE_RE = re.compile(r"^### (\d+)\.\s*(.+?)\s*$")
_RULE_RE = re.compile(r"^\*\*(R-\d{3})\.\s*(.+?)\*\*\s*·\s*(.+?)\s*$")


def _read(path: Path) -> list[str]:
    return path.read_text(encoding="utf-8").splitlines()


def _normalize(lines: list[str]) -> str:
    """规范化：去行尾空白、去首尾空行、统一 LF。"""
    body = [line.rstrip() for line in lines]
    while body and not body[0]:
        body.pop(0)
    while body and not body[-1]:
        body.pop()
    return "\n".join(body) + "\n"


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _trim_trailing_structure(lines: list[str]) -> list[str]:
    """去掉段落尾部属于「下一节」的结构行：空行 / --- / 顶层 ## 标题。"""
    out = list(lines)
    while out:
        last = out[-1].strip()
        if not last or last == "---" or (last.startswith("## ") and not last.startswith("### ")):
            out.pop()
            continue
        break
    return out


def _segment(lines: list[str], start: int, end_exclusive: int) -> list[str]:
    """取 [start, end_exclusive) 的 1-based 行段，并修剪尾部结构行。"""
    return _trim_trailing_structure(lines[start - 1 : end_exclusive - 1])


def _next_top_section(lines: list[str], start: int) -> int:
    """start 之后的第一个顶层 ``## `` 标题行号（1-based）；没有则 len+1。

    防止「最后一条规则」的段落一路吞到后续章节（实测 R-013 会吞掉 §6/§7）。
    只认 ``## ``，不认 ``### ``（子节属于当前规则）。
    """
    for i in range(start, len(lines) + 1):
        if lines[i - 1].startswith("## ") and not lines[i - 1].startswith("### "):
            return i
    return len(lines) + 1


def collect_principles() -> list[dict]:
    lines = _read(AGENTS)
    # 只在「## 核心原则」与「## Before Acting Checklist」之间找
    try:
        begin = next(i for i, l in enumerate(lines, 1) if l.strip() == "## 核心原则")
        end = next(i for i, l in enumerate(lines, 1) if l.startswith("## Before Acting Checklist"))
    except StopIteration:
        raise SystemExit("AGENTS.md 结构变化：找不到「核心原则」或「Before Acting Checklist」边界")

    heads: list[tuple[int, int, str]] = []
    for i in range(begin + 1, end):
        m = _PRINCIPLE_RE.match(lines[i - 1])
        if m:
            heads.append((i, int(m.group(1)), m.group(2)))

    out: list[dict] = []
    for idx, (line_no, num, title) in enumerate(heads):
        nxt = heads[idx + 1][0] if idx + 1 < len(heads) else end
        nxt = min(nxt, _next_top_section(lines, line_no + 1), end)
        seg = _segment(lines, line_no, nxt)
        text = _normalize(seg)
        out.append({
            "id": f"L0-P{num:02d}",
            "kind": "principle",
            "tier": "stable",
            "source": "AGENTS.md",
            "start_line": line_no,
            "end_line": line_no + len(seg) - 1,
            "title": title,
            "level": None,
            "content_sha256": _sha(text),
            "char_count": len(text),
            "version": 1,
            "status": "active",
        })
    return out


def collect_rules() -> list[dict]:
    lines = _read(RULES)
    heads: list[tuple[int, str, str, str]] = []
    for i, line in enumerate(lines, 1):
        m = _RULE_RE.match(line)
        if m:
            heads.append((i, m.group(1), m.group(2), m.group(3)))

    out: list[dict] = []
    for idx, (line_no, rid, title, level) in enumerate(heads):
        nxt = heads[idx + 1][0] if idx + 1 < len(heads) else len(lines) + 1
        nxt = min(nxt, _next_top_section(lines, line_no + 1))
        seg = _segment(lines, line_no, nxt)
        text = _normalize(seg)
        out.append({
            "id": rid,
            "kind": "rule",
            "tier": "stable",
            "source": ".rules/rules.md",
            "start_line": line_no,
            "end_line": line_no + len(seg) - 1,
            "title": title,
            "level": level,
            "content_sha256": _sha(text),
            "char_count": len(text),
            "version": 1,
            "status": "active",
        })
    return out


def collect_structural() -> list[dict]:
    """两个非原则结构区块：只登记，不计数。"""
    lines = _read(AGENTS)
    blocks = [
        ("L0-S01", "Before Acting Checklist（操作前清单）", 68, 79, "checklist"),
        ("L0-S02", "分层加载 + 晋升细则（元规则）", 82, 112, "meta_rule"),
    ]
    out = []
    for lid, title, start, end, kind in blocks:
        seg = _segment(lines, start, end)
        text = _normalize(seg)
        out.append({
            "id": lid,
            "kind": kind,
            "tier": "meta",
            "source": "AGENTS.md",
            "start_line": start,
            "end_line": start + len(seg) - 1,
            "title": title,
            "level": None,
            "content_sha256": _sha(text),
            "char_count": len(text),
            "version": 1,
            "status": "active",
        })
    return out


def build() -> dict:
    principles = collect_principles()
    rules = collect_rules()
    structural = collect_structural()
    loci = principles + rules
    ids = [x["id"] for x in loci]
    if len(ids) != len(set(ids)):
        raise SystemExit("locus ID 重复")
    fingerprint = _sha("\n".join(f"{x['id']}={x['content_sha256']}" for x in loci))
    return {
        "schema": "gene-locus-manifest/v1",
        "generated_at": "2026-12-06",
        "policy": "原则即最小单元；四字段为结构 slot，不单独编号",
        "source": {
            "AGENTS.md": {"sha256": _sha(AGENTS.read_text(encoding="utf-8")), "lines": len(_read(AGENTS))},
            ".rules/rules.md": {"sha256": _sha(RULES.read_text(encoding="utf-8")), "lines": len(_read(RULES))},
        },
        "counts": {
            "principles": len(principles),
            "rules": len(rules),
            "loci_total": len(loci),
            "structural_blocks": len(structural),
        },
        "locus_set_sha256": fingerprint,
        "loci": loci,
        "structural_blocks": structural,
    }


def render_md(data: dict) -> str:
    lines = [
        "# 基因位点清单（只读盘点）",
        "",
        "> 由 `scripts/dev/gene_locus_inventory.py` 生成；**不修改** `AGENTS.md` / `.rules/rules.md`。",
        f"> 生成日期：{data['generated_at']} · 口径：{data['policy']}",
        f"> 清单指纹：`{data['locus_set_sha256']}`",
        "",
        f"共 **{data['counts']['loci_total']}** 个原则级 locus"
        f"（原则 {data['counts']['principles']} + 规则 {data['counts']['rules']}），"
        f"另登记 {data['counts']['structural_blocks']} 个结构区块（不计数）。",
        "",
        "## 原则（AGENTS.md）",
        "",
        "| locus | 标题 | 行 | 哈希（前 12） | 字符 |",
        "|---|---|---|---|---|",
    ]
    for x in data["loci"]:
        if x["kind"] == "principle":
            lines.append(
                f"| `{x['id']}` | {x['title']} | {x['start_line']}–{x['end_line']} | "
                f"`{x['content_sha256'][:12]}` | {x['char_count']} |"
            )
    lines += ["", "## 规则（.rules/rules.md）", "",
              "| locus | 标题 | 级别 | 行 | 哈希（前 12） | 字符 |",
              "|---|---|---|---|---|---|"]
    for x in data["loci"]:
        if x["kind"] == "rule":
            lines.append(
                f"| `{x['id']}` | {x['title']} | {x['level']} | {x['start_line']}–{x['end_line']} | "
                f"`{x['content_sha256'][:12]}` | {x['char_count']} |"
            )
    lines += ["", "## 结构区块（登记但不计入 30）", "",
              "| locus | 内容 | 行 | 哈希（前 12） |", "|---|---|---|---|"]
    for x in data["structural_blocks"]:
        lines.append(
            f"| `{x['id']}` | {x['title']} | {x['start_line']}–{x['end_line']} | "
            f"`{x['content_sha256'][:12]}` |"
        )
    lines += ["", "## 如何 diff", "",
              "```bash",
              "python scripts/dev/gene_locus_inventory.py --check   # 有变化返回 1",
              "python scripts/dev/gene_locus_inventory.py --write   # 重新生成清单",
              "git diff docs/design/gene-locus-manifest-20261206.json",
              "```",
              "",
              "单条 locus 变化 → 对应 `content_sha256` 变；增删条目 → `loci` 长度与 `locus_set_sha256` 变。"]
    return "\n".join(lines) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true", help="写入 docs/design/ 下的 JSON 与 MD")
    ap.add_argument("--check", action="store_true", help="与已存 JSON 比对，变了返回 1")
    args = ap.parse_args()

    data = build()
    if args.check:
        if not OUT_JSON.exists():
            print(f"清单不存在：{OUT_JSON}", file=sys.stderr)
            return 2
        old = json.loads(OUT_JSON.read_text(encoding="utf-8"))
        # 逐条比对，不只信清单里的聚合指纹——否则改单条哈希会被漏掉
        # （R-011「门禁绿 ≠ 无违规」：聚合字段与条目可以不一致）。
        old_map = {x["id"]: x["content_sha256"] for x in old.get("loci", [])}
        new_map = {x["id"]: x["content_sha256"] for x in data["loci"]}
        changed = False
        for lid in sorted(set(old_map) | set(new_map)):
            if old_map.get(lid) != new_map.get(lid):
                state = "新增" if lid not in old_map else "删除" if lid not in new_map else "内容变化"
                print(f"{state}: {lid}")
                changed = True
        if changed:
            same_fp = old.get("locus_set_sha256") == data["locus_set_sha256"]
            note = "（清单内聚合指纹未同步，可能被手工改动）" if same_fp else ""
            print(f"locus 集合已变：{old.get('locus_set_sha256', '?')[:12]} → "
                  f"{data['locus_set_sha256'][:12]}{note}")
            return 1
        if old.get("locus_set_sha256") != data["locus_set_sha256"]:
            print("聚合指纹不一致（条目相同但指纹字段被改）："
                  f"{old.get('locus_set_sha256', '?')[:12]} → {data['locus_set_sha256'][:12]}")
            return 1
        print(f"locus 集合未变：{data['locus_set_sha256'][:12]}")
        return 0

    if args.write:
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        OUT_JSON.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        OUT_MD.write_text(render_md(data), encoding="utf-8")
        print(f"已写入：{OUT_JSON.relative_to(ROOT)}")
        print(f"已写入：{OUT_MD.relative_to(ROOT)}")
        print(f"loci={data['counts']['loci_total']} 指纹={data['locus_set_sha256'][:12]}")
        return 0

    print(json.dumps(data, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())

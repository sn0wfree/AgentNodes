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
    python scripts/dev/gene_locus_inventory.py --write    # 写入包内 JSON + docs/design/ 的 MD
    python scripts/dev/gene_locus_inventory.py --check    # 与已存清单比对，变了返回 1

``--check`` 覆盖 manifest 的**全部登记条目**：30 条原则级 locus + 2 个结构区块
（L0-S01 / L0-S02）+ ``counts`` + ``source``（两个源文件的 sha256 与行数），
任一登记项与实际不符即返回 1。

``--check`` **已接入自动门禁**：`scripts/batch_gate.cmd` 第 15 步与 CI
（`.github/workflows/tests.yml` 的 `architecture-gates` job）都会调用它，
清单一旦漂移即变红——不再只靠人手执行。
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
#: 清单 JSON 的**唯一副本**：随包分发的运行期数据（消费方 =
#: src/agentnodes/kernel/evolution/locus_registry.py）。放在 docs/ 下等于
#: 把运行期依赖放在不会被安装的位置 ⇒ 装包后 RuleObserver 静默失效。
OUT_JSON = ROOT / "src" / "agentnodes" / "kernel" / "evolution" / "gene-locus-manifest-20261206.json"
#: 人读侧的渲染（不进包；给人看的那一份）。
OUT_MD = OUT_DIR / "gene-locus-manifest-20261206.md"

_PRINCIPLE_RE = re.compile(r"^### (\d+)\.\s*(.+?)\s*$")
_RULE_RE = re.compile(r"^\*\*(R-\d{3})\.\s*(.+?)\*\*\s*·\s*(.+?)\s*$")

# 结构区块锚点：id / 登记标题 / kind / 起始标题（不写死行号）。
# 写死行号时，AGENTS.md 在标题之前任何一次增删都让窗口整体错位——
# 顶部插一行，L0-S01 就丢掉第 6 条「用户确认了吗？」。
_STRUCTURAL_BLOCKS = [
    ("L0-S01", "Before Acting Checklist（操作前清单）", "checklist", "## Before Acting Checklist"),
    ("L0-S02", "分层加载 + 晋升细则（元规则）", "meta_rule", "## 分层加载"),
]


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


def _find_heading(lines: list[str], heading: str) -> int:
    """定位以 heading 开头的行号（1-based）；找不到直接报错。

    结构区块按标题锚定，不依赖行号排布：AGENTS.md 在标题之前增删行时，
    区块仍跟着标题走，而不是整体错位切错窗口。
    """
    for i, line in enumerate(lines, 1):
        if line.startswith(heading):
            return i
    raise SystemExit(f"AGENTS.md 结构变化：找不到「{heading}」标题")


def collect_structural() -> list[dict]:
    """两个非原则结构区块：只登记，不计数。

    边界按标题锚定：起点 = 区块自身的 ``## `` 标题，终点 = 下一个顶层 ``## `` 标题，
    再由 ``_segment`` 修剪尾部结构行。写死行号时，AGENTS.md 顶部插一行就会让窗口
    整体错位——L0-S01 丢掉第 6 条「用户确认了吗？」，标题本身也落在窗口外。
    """
    lines = _read(AGENTS)
    out = []
    for lid, title, kind, heading in _STRUCTURAL_BLOCKS:
        start = _find_heading(lines, heading)
        end = _next_top_section(lines, start + 1)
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
              "git diff src/agentnodes/kernel/evolution/gene-locus-manifest-20261206.json",
              "```",
              "",
              "单条 locus 变化 → 对应 `content_sha256` 变；增删条目 → `loci` 长度与 `locus_set_sha256` 变。",
              "",
              "结构区块（L0-S01 / L0-S02）同样逐条比对：正文变了会打印「内容变化: <ID>」并返回 1；",
              "`counts` 与条目对不上同样算漂移。"]
    return "\n".join(lines) + "\n"


def _compare_entries(old_items: list[dict], new_items: list[dict]) -> list[str]:
    """逐条比对两组登记条目的 content_sha256，打印变化行，返回变化条目的 ID。

    逐条比而不是只比聚合指纹：聚合字段与条目可以不一致（R-011）。
    """
    old_map = {x["id"]: x["content_sha256"] for x in old_items}
    new_map = {x["id"]: x["content_sha256"] for x in new_items}
    changed: list[str] = []
    for lid in sorted(set(old_map) | set(new_map)):
        if old_map.get(lid) == new_map.get(lid):
            continue
        state = "新增" if lid not in old_map else "删除" if lid not in new_map else "内容变化"
        print(f"{state}: {lid}")
        changed.append(lid)
    return changed


def _compare_source(old_source: dict, new_source: dict) -> list[str]:
    """比对 manifest 的 source 登记块：逐个源文件比 sha256 与行数。

    source 是**文件级**指纹：改了不属于任何 locus 的区域（如末尾「变更日志」节）时，
    loci 与结构区块的 content_sha256 全不变，只有这里的比对能抓到漂移——
    登记了内容却没人比对它（R-011「门禁绿 ≠ 无违规」）。
    """
    changed: list[str] = []
    for name in sorted(set(old_source) | set(new_source)):
        old_entry = old_source.get(name) or {}
        new_entry = new_source.get(name) or {}
        diffs: list[str] = []
        if old_entry.get("sha256") != new_entry.get("sha256"):
            diffs.append(
                f"sha256 {str(old_entry.get('sha256') or '未登记')[:12]} → "
                f"{str(new_entry.get('sha256') or '未登记')[:12]}"
            )
        if old_entry.get("lines") != new_entry.get("lines"):
            diffs.append(
                f"行数 {old_entry.get('lines') if old_entry.get('lines') is not None else '未登记'} → "
                f"{new_entry.get('lines') if new_entry.get('lines') is not None else '未登记'}"
            )
        if not diffs:
            continue
        print(f"源文件已变: {name}（{'；'.join(diffs)}）")
        changed.append(name)
    return changed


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
        changed = _compare_entries(old.get("loci", []), data["loci"])
        # 结构区块（L0-S01 / L0-S02）同样是清单登记条目，必须逐条比对——
        # 只比 loci 会漏掉「改了结构区块正文但 --check 仍绿」。
        changed_blocks = _compare_entries(
            old.get("structural_blocks", []), data["structural_blocks"]
        )
        # counts 是登记条目的汇总：条目一致但 counts 被手改，同样算漂移。
        old_counts = old.get("counts") or {}
        new_counts = data["counts"]
        changed_counts = []
        for key in sorted(set(old_counts) | set(new_counts)):
            if old_counts.get(key) != new_counts.get(key):
                print(f"计数变化: {key} {old_counts.get(key)} → {new_counts.get(key)}")
                changed_counts.append(key)
        if changed:
            same_fp = old.get("locus_set_sha256") == data["locus_set_sha256"]
            note = "（清单内聚合指纹未同步，可能被手工改动）" if same_fp else ""
            print(f"locus 集合已变：{old.get('locus_set_sha256', '?')[:12]} → "
                  f"{data['locus_set_sha256'][:12]}{note}")
        if changed_blocks:
            print(f"结构区块已变：{'、'.join(changed_blocks)}")
        # source 是 manifest 登记的**文件级**指纹，放在 loci / 结构区块 / counts
        # 之后比：locus 变了先报主因，再报源文件漂移，输出不掩盖原因。
        changed_source = _compare_source(old.get("source") or {}, data["source"])
        if changed_source and not changed and not changed_blocks:
            print("提示：源文件有改动但 locus 未变——改动可能落在 locus 之外"
                  "（如变更日志节）；是否运行 --write 重新登记由你决定，"
                  "locus 清单本身无需重新生成。")
        if changed or changed_blocks or changed_counts or changed_source:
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

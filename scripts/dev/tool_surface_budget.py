# -*- coding: utf-8 -*-
"""tool_surface_budget —— 工具面（tools 在上下文里的预算）盘点。

**为什么需要**：工具 schema 每次请求都进上下文，是「上下文预算」里最大的一块
且最容易失控。阶段 3 的退出条件要求「同场景 token 降幅有**实测数字**」——
本工具就是产这个数字的东西：把工具面量出来、把不同装载形态的量算出来、把
两次快照做差。

**口径纪律**（与 ``scripts/dev/codebase_stats.py`` 同源）：

- 行数/token 一律用**仓库自己的**估算器
  （``foundation.utils.token_utils.estimate_tokens_text``），
  不引入第二套算法；
- 工具面 = ``ToolRegistry.get_definitions()`` 的 JSON（provider 收到的形态）；
- 数字是**近似值**（按字符数除以 ``CHARS_PER_TOKEN``），前后对照自洽即可，
  **不要当 provider 的真实计费依据**。

**它不是门禁**：永远退出 0（用法错误除外）。判定「漂没漂」看快照对比，
不靠本脚本的退出码。

用法::

    python scripts/dev/tool_surface_budget.py                  # 基线
    python scripts/dev/tool_surface_budget.py --shapes         # 三种装载形态对照
    python scripts/dev/tool_surface_budget.py --signature X    # 某 task_signature 的裁剪面
    python scripts/dev/tool_surface_budget.py --save base.json # 存快照
    python scripts/dev/tool_surface_budget.py --compare base.json  # 与快照做差
    python scripts/dev/tool_surface_budget.py --json           # 机器可读
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from agentnodes.foundation.utils.token_utils import estimate_tokens_text  # noqa: E402
from agentnodes.kernel.agent.builtin_tools import build_default_registry  # noqa: E402
from agentnodes.kernel.agent.tools.core import ToolRegistry  # noqa: E402

#: 默认阶段分组（**本仓假设**，非行业实践；见阶段 3 计划 §7 诚实边界）。
#: 用途只是给「按阶段装载」算一个量级参照——真做之前该重新论证分组。
DEFAULT_PHASES: dict[str, list[str]] = {
    "reason（检索/读）": [
        "read", "list", "grep", "list_history", "list_skills",
        "read_document", "websearch", "webfetch", "tool_help", "show_chart",
    ],
    "act（执行/写）": [
        "edit", "write", "run_bg_command", "shell", "task", "todowrite",
        "skill", "git_diff", "restore_file", "options_pricing", "show_report",
    ],
}

#: 工具卡形态：只给「名字 + 首句描述」（首句是 description 的第一行）。
CARD_DESC_CHARS = 60


def _defs(workspace: Path | None = None) -> list[dict[str, Any]]:
    reg: ToolRegistry = build_default_registry(workspace=workspace)
    return reg.get_definitions()


def _tokens(obj: Any) -> int:
    return estimate_tokens_text(json.dumps(obj, ensure_ascii=False))


def _names(defs: list[dict[str, Any]]) -> list[str]:
    return [d.get("function", {}).get("name", "?") for d in defs]


def _cards(defs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for d in defs:
        fn = d.get("function", {})
        desc = (fn.get("description") or "").strip().split("\n")[0]
        out.append({"name": fn.get("name"), "summary": desc[:CARD_DESC_CHARS]})
    return out


def _search_tool_schema() -> dict[str, Any]:
    """工具卡形态里那个「检索完整 schema」的检索工具自身的 schema。"""
    return {
        "type": "function",
        "function": {
            "name": "tool_search",
            "description": "按关键词检索工具的完整 schema（返回匹配工具的定义）。",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string", "description": "检索关键词"}},
                "required": ["query"],
            },
        },
    }


def measure(workspace: Path | None = None) -> dict[str, Any]:
    """量一次工具面（基线快照的原料）。"""
    defs = _defs(workspace)
    full_json = json.dumps(defs, ensure_ascii=False)
    per_tool = []
    for d in defs:
        fn = d.get("function", {})
        j = json.dumps(fn, ensure_ascii=False)
        per_tool.append({
            "name": fn.get("name", "?"),
            "tokens": estimate_tokens_text(j),
            "chars": len(j),
        })
    per_tool.sort(key=lambda r: -r["tokens"])
    cards = _cards(defs)
    return {
        "tool_count": len(defs),
        "schema_chars": len(full_json),
        "schema_tokens": estimate_tokens_text(full_json),
        "names": sorted(_names(defs)),
        "per_tool": per_tool,
        "cards_tokens": _tokens(cards),
        "cards_plus_search_tokens": _tokens([*cards, _search_tool_schema()]),
        "unclassified": sorted(
            set(_names(defs)) - {n for ns in DEFAULT_PHASES.values() for n in ns}
        ),
    }


def measure_shapes(workspace: Path | None = None,
                    phases: dict[str, list[str]] | None = None) -> dict[str, Any]:
    """三种装载形态的 token 对照（默认分组是**本仓假设**）。"""
    phases = phases or DEFAULT_PHASES
    defs = _defs(workspace)
    full = _tokens(defs)
    by_name = {d.get("function", {}).get("name"): d for d in defs}
    out: dict[str, Any] = {"full_tokens": full, "phases": {}, "cards_plus_search_tokens": _tokens(
        [*_cards(defs), _search_tool_schema()])}
    for label, names in phases.items():
        sub = [by_name[n] for n in names if n in by_name]
        out["phases"][label] = {
            "tool_count": len(sub),
            "tokens": _tokens(sub),
            "ratio": round(_tokens(sub) / full, 4) if full else 0.0,
            "missing": [n for n in names if n not in by_name],
        }
    return out


def compare(current: dict[str, Any], baseline: dict[str, Any]) -> dict[str, Any]:
    """两次快照做差（阶段 3 批 3 的「token 降幅」就靠它）。"""
    cur_t = current.get("schema_tokens", 0)
    base_t = baseline.get("schema_tokens", 0)
    delta = cur_t - base_t
    base_names = set(baseline.get("names", []))
    cur_names = set(current.get("names", []))
    return {
        "base_tokens": base_t,
        "current_tokens": cur_t,
        "delta_tokens": delta,
        "delta_ratio": round(delta / base_t, 4) if base_t else 0.0,
        "added_tools": sorted(cur_names - base_names),
        "removed_tools": sorted(base_names - cur_names),
        "base_tool_count": len(base_names),
        "current_tool_count": len(cur_names),
    }


def _render(m: dict[str, Any], shapes: dict[str, Any] | None) -> str:
    lines = [
        "=== 工具面基线 ===",
        f"  工具数      : {m['tool_count']}",
        f"  schema 字符 : {m['schema_chars']:,}",
        f"  schema 估算 : {m['schema_tokens']:,} tokens（每请求）",
        f"  工具卡形态  : {m['cards_tokens']:,} tokens"
        f"（+检索工具 = {m['cards_plus_search_tokens']:,}）",
    ]
    if m["unclassified"]:
        lines.append(f"  ! 未归类的工具（默认阶段分组漏了）：{m['unclassified']}")
    lines.append("")
    lines.append("=== 最贵的 12 个工具 ===")
    for row in m["per_tool"][:12]:
        lines.append(f"  {row['tokens']:5} tokens  {row['name']:<26} {row['chars']:6,} 字符")
    lines.append("")
    lines.append("=== 工具名清单 ===")
    lines.append("  " + ", ".join(m["names"]))
    if shapes:
        lines.append("")
        lines.append("=== 装载形态对照（默认分组是本仓假设，非行业实践）===")
        lines.append(f"  {'形态':<24}{'工具数':>6}{'tokens':>10}{'相对基线':>10}")
        lines.append(f"  {'全量（基线）':<24}{m['tool_count']:>6}{shapes['full_tokens']:>10,}{'100.0%':>10}")
        for label, info in shapes["phases"].items():
            lines.append(
                f"  {label:<24}{info['tool_count']:>6}{info['tokens']:>10,}"
                f"{info['ratio'] * 100:>9.1f}%"
            )
        lines.append(
            f"  {'工具卡 + 检索':<24}{m['tool_count'] + 1:>6}"
            f"{shapes['cards_plus_search_tokens']:>10,}"
            f"{shapes['cards_plus_search_tokens'] / shapes['full_tokens'] * 100:>9.1f}%"
        )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="工具面上下文预算盘点")
    ap.add_argument("--workspace", default=None, help="工作区目录（影响 combo 工具加载）")
    ap.add_argument("--shapes", action="store_true", help="打印三种装载形态的 token 对照")
    ap.add_argument("--signature", default=None, help="按 task_signature 量裁剪面")
    ap.add_argument("--save", default=None, help="把本次测量存成 JSON 快照")
    ap.add_argument("--compare", default=None, help="与某份快照做差（token 降幅）")
    ap.add_argument("--json", action="store_true", help="输出机器可读 JSON")
    args = ap.parse_args(argv)

    ws = Path(args.workspace) if args.workspace else None
    try:
        m = measure(ws)
        shapes = measure_shapes(ws) if (args.shapes or args.json) else None
    except Exception as exc:  # noqa: BLE001 — 盘点器不因环境问题崩栈
        print(f"[X] 量工具面失败：{type(exc).__name__}: {exc}", file=sys.stderr)
        return 2

    payload: dict[str, Any] = {"measure": m}
    if shapes:
        payload["shapes"] = shapes
    if args.signature is not None:
        reg = build_default_registry(workspace=ws)
        sub = reg.get_definitions_for(args.signature)
        payload["signature"] = {
            "signature": args.signature,
            "tool_count": len(sub),
            "tokens": _tokens(sub),
            "names": sorted(_names(sub)),
        }
    if args.compare:
        base_path = Path(args.compare)
        if not base_path.exists():
            print(f"[X] 快照不存在：{base_path}", file=sys.stderr)
            return 2
        baseline = json.loads(base_path.read_text(encoding="utf-8"))
        payload["compare"] = compare(m, baseline.get("measure", baseline))

    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(_render(m, shapes))
        if args.signature is not None:
            sig = payload["signature"]
            print("")
            print("=== 裁剪面（task_signature）===")
            print(f"  signature={sig['signature']!r} → {sig['tool_count']} 个 · "
                  f"{sig['tokens']:,} tokens")
            print("  " + ", ".join(sig["names"]))
        if args.compare:
            c = payload["compare"]
            print("")
            print("=== 与快照的差 ===")
            print(f"  基线 {c['base_tokens']:,} → 当前 {c['current_tokens']:,} tokens"
                  f"（Δ {c['delta_tokens']:+,} / {c['delta_ratio'] * 100:+.1f}%）")
            if c["added_tools"]:
                print(f"  新增工具: {c['added_tools']}")
            if c["removed_tools"]:
                print(f"  移除工具: {c['removed_tools']}")

    if args.save:
        Path(args.save).write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\n[OK] 快照已存：{args.save}")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())

"""rule_check 观测绑定测试（基因系统仪表②）。

**用真实 trace 样本断言 join 键**（不是构造出来的漂亮输入，R-018）：
生产 trace 的 `tool_result` 用 `iteration` 而非 `iter`，
归一化若漏了这一路，join 会静默丢行为点——这类失败症状是「归因说不清」，
很难定位。

**注入法（R-019）**：锚点必须能被注入样本证伪——
positive 样本必红、negative 样本不红。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from agentnodes.kernel.evolution.rule_check import (
    Anchor,
    BehaviorPoint,
    build_rule_check,
    merge_points,
    normalize_iter,
    read_tool_calls,
    read_tool_results,
)

ROOT = Path(__file__).resolve().parents[1]


def _shell_args(command: str) -> str:
    """构造 shell 工具的 arguments 原文（JSON 字符串）。"""
    return json.dumps({"command": command}, ensure_ascii=False)


def _real_trace_entries() -> list[dict]:
    """仓内真实 trace 样本（含 tool_result 条目）。"""
    hits = []
    for path in ROOT.rglob("trace.jsonl"):
        if "tmp" not in path.parts:
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        entries = []
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                entries.append(json.loads(line))
            except json.JSONDecodeError:
                continue
        if any(e.get("type") == "tool_result" for e in entries):
            hits.append(entries)
    if not hits:
        pytest.skip("仓内没有含 tool_result 的真实 trace 样本")
    return hits[0]


# ── 归一化 ──────────────────────────────────────────────────────────

def test_normalize_iter_reads_both_key_spellings():
    """两个键名都要认（生产写 iteration，TraceWriter 写 iter）。"""
    assert normalize_iter({"iteration": 7}) == 7
    assert normalize_iter({"iter": 7}) == 7
    assert normalize_iter({"iter": 3, "iteration": 9}) == 3
    assert normalize_iter({"iteration": "12"}) == 12
    assert normalize_iter({}) is None
    assert normalize_iter({"iter": None}) is None
    assert normalize_iter({"iter": True}) is None


def test_real_trace_uses_iteration_key_not_iter():
    """**实测断言**：真实 trace 的 tool_result 用 `iteration`。

    如果哪天生产改成写 `iter`，这条会红——那时归一化仍工作，
    但这条断言提醒「键名变过」，别让归一化悄悄成为唯一保障。
    """
    entries = _real_trace_entries()
    tool_results = [e for e in entries if e.get("type") == "tool_result"]
    assert tool_results, "样本里没有 tool_result"
    assert all("iteration" in e for e in tool_results)
    assert all(normalize_iter(e) is not None for e in tool_results)


def test_real_trace_has_no_tool_call_entries():
    """**实测断言**：真实 trace 里没有 tool_call——请求侧不在 trace。

    这是「归因 join 必须两侧取数」的直接证据。
    """
    entries = _real_trace_entries()
    assert not [e for e in entries if e.get("type") == "tool_call"]


# ── 两侧抽取 ────────────────────────────────────────────────────────

def test_read_tool_results_indexes_by_call_id():
    entries = [
        {"type": "tool_result", "tool": "shell", "call_id": "c1",
         "status": "ok", "iteration": 3},
        {"type": "tool_result", "tool": "read", "call_id": "c2",
         "status": "error", "iteration": 4},
        {"type": "loop_start"},
    ]
    out = read_tool_results(entries)
    assert set(out) == {"c1", "c2"}
    assert out["c1"].iter == 3
    assert out["c1"].tool == "shell"
    assert out["c2"].status == "error"


def test_read_tool_calls_ignores_other_event_types():
    events = [
        {"type": "tool_call", "tool": "shell", "call_id": "c1", "iter": 2,
         "arguments": {"command": "git commit -m 'x'"}},
        {"type": "tool_result", "tool": "shell", "call_id": "c1"},
    ]
    out = read_tool_calls(events)
    assert set(out) == {"c1"}
    assert "git commit" in out["c1"].arguments
    assert out["c1"].iter == 2


def test_read_tool_calls_accepts_string_arguments():
    events = [
        {"type": "tool_call", "tool": "shell", "call_id": "c1", "iter": 1,
         "arguments": "git commit -m 'hello'"},
    ]
    out = read_tool_calls(events)
    assert out["c1"].arguments == "git commit -m 'hello'"


# ── 合并 ────────────────────────────────────────────────────────────

def test_merge_points_joins_on_call_id():
    """两侧按 call_id 合成一个行为点（请求侧为主）。"""
    request = read_tool_calls([
        {"type": "tool_call", "tool": "shell", "call_id": "c1", "iter": 5,
         "arguments": {"command": "ls"}},
    ])
    result = read_tool_results([
        {"type": "tool_result", "tool": "shell", "call_id": "c1",
         "status": "ok", "iteration": 5},
    ])
    merged = merge_points(request, result)
    assert len(merged) == 1
    point = merged[0]
    assert point.arguments == _shell_args("ls")
    assert point.status == "ok"
    assert point.iter == 5
    assert point.has_result_side is True


def test_merge_points_keeps_result_only_points():
    """只有结果侧的行为点不能丢——它说明「有行为但没拿到请求侧」。"""
    result = read_tool_results([
        {"type": "tool_result", "tool": "read", "call_id": "c9",
         "status": "ok", "iteration": 1},
    ])
    merged = merge_points({}, result)
    assert len(merged) == 1
    assert merged[0].call_id == "c9"
    assert merged[0].arguments == ""


def test_merge_points_falls_back_to_result_iter():
    """请求侧缺迭代号时回落结果侧（不丢定位信息）。"""
    request = read_tool_calls([
        {"type": "tool_call", "tool": "shell", "call_id": "c1",
         "arguments": {"command": "ls"}},
    ])
    result = read_tool_results([
        {"type": "tool_result", "tool": "shell", "call_id": "c1",
         "status": "ok", "iteration": 8},
    ])
    merged = merge_points(request, result)
    assert merged[0].iter == 8


# ── 锚点 ────────────────────────────────────────────────────────────

def _commit_anchor() -> Anchor:
    """原则 8「commit message 默认中文」的真实工具版锚点。

    **工具名用真实的 `shell`**（不是 M2 草案里的 `Bash`——
    本仓没有 `Bash` 这个工具，照抄草案会 0 命中）。
    """
    return Anchor(
        anchor_id="anchor.L0-P08.commit-lang",
        rule_id="L0-P08",
        kind="tool_call",
        trigger=r"git\s+commit\b",
        compliance=r"-m\s+[\"'][^\"']*[\u4e00-\u9fff]",
        violation=r"-m\s+[\"'][A-Za-z0-9 _.:;'\"()/-]+[\"']",
        tools=("shell",),
    )


def test_anchor_positive_sample_reports_violated():
    """**注入法**：英文 commit message → violated。"""
    point = BehaviorPoint(
        call_id="c1", iter=1, tool="shell",
        arguments=_shell_args("git commit -m 'fix: english only'"),
    )
    check = build_rule_check(_commit_anchor(), point)
    assert check is not None
    assert check.verdict == "violated"


def test_anchor_negative_sample_reports_complied():
    """**注入法**：中文 commit message → complied。"""
    point = BehaviorPoint(
        call_id="c2", iter=1, tool="shell",
        arguments=_shell_args("git commit -m 'fix(核心): 修复解析器'"),
    )
    check = build_rule_check(_commit_anchor(), point)
    assert check is not None
    assert check.verdict == "complied"


def test_anchor_not_triggered_produces_no_entry():
    """**未触发 = 不落条目**（M2 细则 §2 ★）。

    把「没触发」记成 uncertain 会污染遵守率的分母。
    """
    point = BehaviorPoint(
        call_id="c3", iter=1, tool="shell",
        arguments=_shell_args("ls -la"),
    )
    assert build_rule_check(_commit_anchor(), point) is None


def test_anchor_tool_scope_filters_other_tools():
    """工具面限定：别的工具上的 git 文本不算触发。"""
    point = BehaviorPoint(
        call_id="c4", iter=1, tool="edit",
        arguments=json.dumps({"content": "git commit -m 'x'"}, ensure_ascii=False),
    )
    assert build_rule_check(_commit_anchor(), point) is None


def test_anchor_requires_trigger():
    with pytest.raises(ValueError, match="no trigger"):
        Anchor(anchor_id="a", rule_id="R-001", trigger="")
    with pytest.raises(ValueError, match="neither compliance nor violation"):
        Anchor(anchor_id="a", rule_id="R-001", trigger="x")


def test_rule_check_entry_shape():
    check = build_rule_check(
        _commit_anchor(),
        BehaviorPoint(call_id="c5", iter=9, tool="shell",
                     arguments=_shell_args("git commit -m 'x'")),
        registry_sha256="f2dba3f6639c",
    )
    entry = check.to_entry()
    assert entry["type"] == "rule_check"
    assert entry["rule_id"] == "L0-P08"
    assert entry["verdict"] in {"complied", "violated", "uncertain"}
    assert entry["channel"] == "regex"
    assert entry["recorded_by"] == "kernel/regex_hook"
    assert entry["evidence"]["iter"] == 9
    assert entry["evidence"]["call_id"] == "c5"
    assert entry["registry_sha256"] == "f2dba3f6639c"


def test_confidence_distinguishes_two_levels():
    """两级置信必须可区分（报告里分开计数的前提）。"""
    anchored = build_rule_check(
        _commit_anchor(),
        BehaviorPoint(call_id="c6", iter=1, tool="shell",
                     arguments=_shell_args("git commit -m 'x'")),
    )
    assert anchored.confidence == "anchored"
    session_only = build_rule_check(
        _commit_anchor(),
        BehaviorPoint(call_id="", iter=1, tool="shell",
                     arguments=_shell_args("git commit -m 'x'")),
    )
    assert session_only.confidence == "session_only"

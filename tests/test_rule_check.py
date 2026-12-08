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
    HitCounter,
    RuleCheck,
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


def test_session_event_log_replay_can_be_joined_for_attribution(tmp_path):
    from agentnodes.kernel.evolution.attribution import build_attribution
    from agentnodes.kernel.evolution.locus_registry import load_registry
    from agentnodes.kernel.evolution.rule_check import flatten_events
    from agentnodes.kernel.session.state.event_store import EventStore

    registry = load_registry()
    store = EventStore(db_path=tmp_path / "events.db")
    try:
        store.emit("s1", "tool_call", {
            "call_id": "c1", "tool": "shell", "iter": 1,
            "arguments": _shell_args("git commit -m 'fix: message'"),
        })
        store.emit("s1", "rule_check", {
            "type": "incorrect-inner-type", "rule_id": "L0-P08",
            "verdict": "uncertain", "channel": "regex",
            "evidence": {"call_id": "c1"},
            "registry_sha256": registry.locus_set_sha256,
        })
        entries = flatten_events(store.replay("s1"))
        points = read_tool_calls(entries)
        report = build_attribution(registry, entries, behavior_points=points.values())
        rule = report.get("L0-P08")
        assert rule is not None
        assert rule.anchored == 1
        assert rule.unverified == 0
        assert rule.version_mismatch == 0
    finally:
        store.close()


def test_flatten_event_rows_preserve_envelope_type_and_reject_bad_data():
    from agentnodes.kernel.evolution.rule_check import flatten_events

    entries = flatten_events([
        {"type": "tool_call", "data": '{"type":"wrong","call_id":"c1"}'},
        {"type": "rule_check", "rule_id": "L0-P08"},
    ])
    assert entries == [
        {"type": "tool_call", "call_id": "c1"},
        {"type": "rule_check", "rule_id": "L0-P08"},
    ]
    with pytest.raises(ValueError):
        flatten_events([{"type": "tool_call", "data": "[]"}])


def test_flatten_events_expands_platform_store_ledger_rows(tmp_path):
    """**实测断言**：PlatformStore 账本行（type 列 + data_json 列）要摊平成平面条目。

    载荷在 ``data_json`` 列里，不在 ``data`` 键里。此前 dict 分支只取
    ``event.get("data", event)``，账本行退回整行本身——载荷留在
    ``data_json`` 字符串里没展开，产出缺 ``call_id`` 的静默错误条目。
    """
    from agentnodes.foundation.storage.platform_store import PlatformStore
    from agentnodes.kernel.evolution.rule_check import flatten_events

    store = PlatformStore(data_dir=tmp_path)
    store.emit("s1", "tool_call", {
        "call_id": "c1", "tool": "shell", "iter": 2,
        "arguments": _shell_args("git commit -m 'x'"),
    })
    rows = store.replay_rows("s1")
    assert rows and "data_json" in rows[0]

    entries = flatten_events(rows)
    assert len(entries) == 1
    entry = entries[0]
    # 载荷必须已展开——data_json 原样留在条目里就是没展开
    assert "data_json" not in entry
    assert entry["type"] == "tool_call"
    assert entry["call_id"] == "c1"
    assert entry["tool"] == "shell"
    assert entry["iter"] == 2
    assert "git commit" in entry["arguments"]


def test_flatten_events_rejects_corrupt_ledger_payload():
    """**账本行载荷损坏 → 显式抛错**，不产出缺字段的半成品条目。

    静默降级会让归因「说不清」——比报错更难查。
    """
    from agentnodes.kernel.evolution.rule_check import flatten_events

    with pytest.raises(ValueError):
        flatten_events([{"type": "tool_call", "data_json": "{not json"}])
    # 载荷不是 JSON 对象 → 同样抛错
    with pytest.raises(ValueError):
        flatten_events([{"type": "tool_call", "data_json": "[]"}])


def test_flatten_events_requires_type_column():
    """**缺 type 列 → 抛错**（账本行没有类型就无法归因到行为点）。"""
    from agentnodes.kernel.evolution.rule_check import flatten_events

    with pytest.raises(ValueError):
        flatten_events([{"data_json": '{"call_id": "c1"}'}])
    with pytest.raises(ValueError):
        flatten_events([{"type": "", "data_json": '{"call_id": "c1"}'}])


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


# ── 条目形状：可选字段缺席时不得出现空键 ──────────────────────────

def test_entry_omits_absent_optional_fields():
    """可选字段缺席时**不写空键**（空键会被下游当成"有值但为空"）。"""
    entry = RuleCheck(
        rule_id="R-002", verdict="complied", channel="regex",
        recorded_by="kernel/regex_hook",
    ).to_entry()
    assert entry["evidence"] == {}
    assert "registry_sha256" not in entry


def test_entry_includes_span_and_excerpt():
    entry = RuleCheck(
        rule_id="R-002", verdict="violated", channel="regex",
        recorded_by="kernel/regex_hook", iter=3, call_id="c1",
        span="src/foo.py:12", excerpt="os.environ.get(...)",
    ).to_entry()
    assert entry["evidence"] == {
        "iter": 3,
        "call_id": "c1",
        "span": "src/foo.py:12",
        "excerpt": "os.environ.get(...)",
    }


def test_entry_iter_zero_is_kept():
    """iter=0 是合法迭代号，不得被当成"缺席"丢掉（falsy 判断陷阱）。"""
    entry = RuleCheck(
        rule_id="R-002", verdict="complied", channel="regex",
        recorded_by="k", iter=0,
    ).to_entry()
    assert entry["evidence"]["iter"] == 0


# ── 锚点：工具面不限 / uncertain 形态 ─────────────────────────────

def test_anchor_without_tool_restriction_applies_to_any_tool():
    """tools=None = 不限工具面。"""
    anchor = Anchor(
        anchor_id="a", rule_id="R-002",
        trigger="git\\s+commit", compliance="[\\u4e00-\\u9fff]",
    )
    assert anchor.applies_to(BehaviorPoint(call_id="c", iter=1, tool="whatever")) is True


def test_uncertain_when_only_compliance_defined_and_not_matched():
    """前件命中、只定义了合规形态而未匹配 → uncertain（不是 complied）。"""
    anchor = Anchor(
        anchor_id="a", rule_id="L0-P08",
        trigger="git\\s+commit", compliance="[\\u4e00-\\u9fff]",
    )
    point = BehaviorPoint(
        call_id="c", iter=1, tool="shell", arguments='git commit -m "plain"'
    )
    check = build_rule_check(anchor, point)
    assert check is not None
    assert check.verdict == "uncertain"


def test_compliance_wins_when_both_patterns_match():
    """同时匹配合规与违规形态 → complied（合规是正面证据，优先）。"""
    anchor = Anchor(
        anchor_id="a", rule_id="L0-P08",
        trigger="git\\s+commit",
        compliance="[\\u4e00-\\u9fff]",
        violation="git\\s+commit",
    )
    point = BehaviorPoint(
        call_id="c", iter=1, tool="shell", arguments='git commit -m "修复"'
    )
    check = build_rule_check(anchor, point)
    assert check is not None
    assert check.verdict == "complied"


# ── 事件解析：工具名回落 / arguments 形态 ─────────────────────────

def test_tool_name_falls_back_to_name_key():
    """事件里只有 name 键（无 tool）也要能取到工具名。"""
    out = read_tool_calls([
        {"type": "tool_call", "name": "shell", "call_id": "c1", "iter": 1,
         "arguments": {"command": "ls"}},
    ])
    assert out["c1"].tool == "shell"


def test_tool_name_empty_when_absent():
    out = read_tool_calls([
        {"type": "tool_call", "call_id": "c1", "iter": 1},
    ])
    assert out["c1"].tool == ""


def test_arguments_read_from_input_key():
    """arguments 缺席时回落 input 键。"""
    out = read_tool_calls([
        {"type": "tool_call", "tool": "shell", "call_id": "c1", "iter": 1,
         "input": {"command": "pwd"}},
    ])
    assert "pwd" in out["c1"].arguments


def test_arguments_empty_when_absent():
    out = read_tool_calls([
        {"type": "tool_call", "tool": "shell", "call_id": "c1", "iter": 1},
    ])
    assert out["c1"].arguments == ""


def test_arguments_non_string_non_dict_coerced():
    """既非 str 也非 dict 的参数走 str()（不静默丢）。"""
    out = read_tool_calls([
        {"type": "tool_call", "tool": "shell", "call_id": "c1", "iter": 1,
         "arguments": 42},
    ])
    assert out["c1"].arguments == "42"


def test_read_tool_calls_skips_malformed_entries():
    """非 dict 事件 / 非 tool_call 类型 / 无 call_id 都跳过（不崩）。"""
    out = read_tool_calls([
        "not-a-dict",
        {"type": "tool_result", "tool": "shell", "call_id": "c9"},
        {"type": "tool_call", "tool": "shell", "iter": 1},
    ])
    assert out == {}


def test_read_tool_results_skips_malformed_entries():
    out = read_tool_results([
        "not-a-dict",
        {"type": "tool_call", "call_id": "c9"},
        {"type": "tool_result", "tool": "shell", "iteration": 1},
    ])
    assert out == {}


# ── hit_cap 上限检查（M2 细则 §4 第 4 条）────────────────────────

def test_hit_cap_stops_recording_beyond_limit():
    """命中数超过 hit_cap → 告警而不记账（不落条目）。

    锚点失控时（False positive 洪水）继续记账会污染遵守率的分母。
    """
    anchor = Anchor(
        anchor_id="a.hot", rule_id="L0-P08",
        trigger="git\\s+commit", compliance="[\\u4e00-\\u9fff]",
        hit_cap=2,
    )
    counter = HitCounter()
    point = BehaviorPoint(
        call_id="c", iter=1, tool="shell", arguments='git commit -m "修复"'
    )
    # 前两次正常记账
    assert build_rule_check(anchor, point, counter=counter) is not None
    assert build_rule_check(anchor, point, counter=counter) is not None
    # 第三次超限 → 不记账
    assert build_rule_check(anchor, point, counter=counter) is None
    assert counter.counts["a.hot"] == 3


def test_hit_counter_counts_per_anchor_independently():
    """计数按 anchor_id 隔离——一个锚点失控不牵连另一个。"""
    counter = HitCounter()
    hot = Anchor(anchor_id="a.hot", rule_id="R-001", trigger="x",
                 compliance="y", hit_cap=1)
    cold = Anchor(anchor_id="a.cold", rule_id="R-002", trigger="x",
                  compliance="y", hit_cap=10)
    point = BehaviorPoint(call_id="c", iter=1, tool="shell", arguments="x")
    build_rule_check(hot, point, counter=counter)
    assert build_rule_check(hot, point, counter=counter) is None
    assert build_rule_check(cold, point, counter=counter) is not None
    assert counter.counts == {"a.hot": 2, "a.cold": 1}


def test_without_counter_no_cap_is_applied():
    """不传 counter → 不启用上限检查（单次调用的既有行为不变）。"""
    anchor = Anchor(
        anchor_id="a.hot", rule_id="L0-P08",
        trigger="git\\s+commit", compliance="[\\u4e00-\\u9fff]",
        hit_cap=0,
    )
    point = BehaviorPoint(
        call_id="c", iter=1, tool="shell", arguments='git commit -m "修复"'
    )
    assert build_rule_check(anchor, point) is not None
    assert build_rule_check(anchor, point) is not None


def test_over_cap_predicate():
    counter = HitCounter()
    anchor = Anchor(anchor_id="a", rule_id="R-001", trigger="x",
                     compliance="y", hit_cap=1)
    assert counter.over_cap(anchor) is False
    counter.record("a")
    assert counter.over_cap(anchor) is False
    counter.record("a")
    assert counter.over_cap(anchor) is True

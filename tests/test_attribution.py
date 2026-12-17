"""归因 join 测试（基因系统仪表③）。

**正向前提（R-009）**：断言必须有正向前提——
不只测「坏的时候报错」，还要测「好的时候接得上」，
否则链路上两段同时空也会绿。

**注入法（R-019）**：join 的正确性靠「造出真实形状的数据能不能接上」证明，
不靠「当前没有数据所以没报错」。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from agentnodes.kernel.evolution.attribution import (
    build_attribution,
    parse_evidence_refs,
    parse_validation_summary,
)
from agentnodes.kernel.evolution.locus_registry import load_registry

ROOT = Path(__file__).resolve().parents[1]
#: 清单 JSON 的唯一副本（随包分发，与消费方同目录）。
MANIFEST = (
    ROOT / "src" / "agentnodes" / "kernel" / "evolution"
    / "gene-locus-manifest-20261206.json"
)


@pytest.fixture(scope="module")
def registry():
    return load_registry(MANIFEST)


# ── evidence_refs 解析 ──────────────────────────────────────────────

def test_parse_rule_ref_with_hash():
    refs = parse_evidence_refs(["rule:R-002@f6e53199"])
    assert refs.rule_ids == ("R-002",)
    assert refs.rule_refs[0][1] == "f6e53199"


def test_parse_rule_ref_without_hash():
    refs = parse_evidence_refs(["rule:R-002"])
    assert refs.rule_ids == ("R-002",)
    assert refs.rule_refs[0][1] is None


def test_parse_trace_and_eval_refs():
    refs = parse_evidence_refs([
        "trace:sess-1#iter=7&call_id=c1",
        "eval:run-42",
    ])
    assert len(refs.trace_refs) == 1
    assert refs.eval_refs == ("eval:run-42",)


def test_parse_strict_rejects_unknown_scheme():
    """上游要求 fail loud：未知 scheme 必须被拒。"""
    with pytest.raises(ValueError, match="unknown evidence_ref scheme"):
        parse_evidence_refs(["experiment:a1-prime"], strict=True)


def test_parse_lenient_collects_unknown():
    """宽松模式把未知项**显式列出**，不静默吞。"""
    refs = parse_evidence_refs(
        ["experiment:a1-prime", "rule:R-002"], strict=False
    )
    assert refs.rule_ids == ("R-002",)
    assert refs.unknown == ("experiment:a1-prime",)


# ── validation_summary 解析 ─────────────────────────────────────────

def test_parse_validation_summary_reads_metric_pair():
    """实测形态：`metric 0.9150 -> 0.9650; degradation=-5.46%; ...`"""
    before, after, deg = parse_validation_summary(
        "metric 0.9150 -> 0.9650; degradation=-5.46%; heldout=-2.38%; "
        "cost_checked=True; heldout_checked=True"
    )
    assert before == 0.9150
    assert after == 0.9650
    assert deg == -5.46


def test_parse_validation_summary_missing_returns_none():
    """解析不出就返回 None——不填 0（否则「没退化」看起来像「退化 0」）。"""
    assert parse_validation_summary(None) == (None, None, None)
    assert parse_validation_summary("") == (None, None, None)
    assert parse_validation_summary("gate passed") == (None, None, None)


# ── 四段 join ───────────────────────────────────────────────────────

def _events() -> list[dict]:
    """提案事件账本（实测形状）。"""
    return [
        {
            "type": "created",
            "proposal_id": "gpr-1",
            "target_component": "prompt",
            "change": {"researcher": {"text": "X"}},
            "evidence_refs": ["rule:R-002@f6e53199", "experiment:a1-prime"],
            "created_at": "2026-12-06T09:00:00Z",
            "created_by": "rsi",
        },
        {
            "type": "validated",
            "proposal_id": "gpr-1",
            "status": "pending_review",
            "validated_at": "2026-12-06T09:33:35Z",
            "validation_summary": (
                "metric 0.9150 -> 0.9650; degradation=-5.46%; heldout=-2.38%"
            ),
            "rejection_reason": None,
        },
        {
            "type": "approved",
            "proposal_id": "gpr-1",
            "reviewed_by": "a1-prime-operator",
            "review_evidence": ["experiment:a1-prime"],
            "approved_at": "2026-12-06T09:33:35Z",
        },
        {
            "type": "activated",
            "proposal_id": "gpr-1",
            "version_id": "gv-1e6b634e",
            "activated_at": "2026-12-06T09:33:35Z",
        },
    ]


def _rule_checks() -> list[dict]:
    """trace 里的 rule_check 条目。"""
    return [
        {
            "type": "rule_check",
            "rule_id": "R-002",
            "verdict": "complied",
            "channel": "regex",
            "recorded_by": "kernel/regex_hook",
            "evidence": {"iter": 7, "call_id": "toolu-1", "excerpt": "settings.get_str(...)"},
            "registry_sha256": "f2dba3f6639c",
        },
        {
            "type": "rule_check",
            "rule_id": "R-002",
            "verdict": "violated",
            "channel": "regex",
            "recorded_by": "kernel/regex_hook",
            "evidence": {"iter": 9, "call_id": "toolu-2"},
            "registry_sha256": "f2dba3f6639c",
        },
        {
            "type": "rule_check",
            "rule_id": "L0-P08",
            "verdict": "uncertain",
            "channel": "regex",
            "recorded_by": "kernel/regex_hook",
            "evidence": {"iter": 3},
            "registry_sha256": "f2dba3f6639c",
        },
        {"type": "tool_result", "tool": "shell", "call_id": "toolu-1", "iteration": 7},
    ]


def _known_points() -> list[str]:
    """已知行为点的 call_id（核验 anchored 的依据）。"""
    return ["toolu-1", "toolu-2"]


def test_build_attribution_links_four_segments(registry):
    """四段链路接上：规则 → 行为点 → 提案 → 分数。"""
    report = build_attribution(registry, _rule_checks(), _events(), _known_points())
    rule = report.get("R-002")
    assert rule is not None
    assert rule.observations == 2
    assert rule.complied == 1
    assert rule.violated == 1
    assert rule.behavior_points == ("toolu-1", "toolu-2")
    assert rule.proposals == ("gpr-1",)
    score = rule.scores[0]
    assert score.metric_before == 0.9150
    assert score.metric_after == 0.9650
    assert score.degradation == -5.46
    assert score.version_id == "gv-1e6b634e"
    assert score.delta == 0.05


def test_two_confidence_levels_counted_separately(registry):
    """两级置信分开计数（混在一起就是把粗粒度说成精确）。"""
    report = build_attribution(registry, _rule_checks(), _events(), _known_points())
    anchored = report.get("R-002")
    session_only = report.get("L0-P08")
    assert anchored.anchored == 2
    assert anchored.session_only == 0
    assert session_only.session_only == 1
    assert session_only.anchored == 0


def test_uncertain_excluded_from_compliance_denominator(registry):
    """uncertain 不进遵守率分母（它既不是遵守也不是违反）。"""
    report = build_attribution(registry, _rule_checks(), _events(), _known_points())
    rule = report.get("L0-P08")
    assert rule.uncertain == 1
    assert rule.compliance_rate is None


def test_compliance_rate_computed_over_decided_only(registry):
    report = build_attribution(registry, _rule_checks(), _events(), _known_points())
    rule = report.get("R-002")
    assert rule.compliance_rate == 0.5


def test_zero_expression_rules_listed(registry):
    """零表达规则单列（候选降级评审名单）。"""
    report = build_attribution(registry, _rule_checks(), _events(), _known_points())
    assert "R-003" in report.zero_expression
    assert "R-002" not in report.zero_expression
    assert report.get("R-003") is None


def test_unknown_evidence_refs_reported_not_swallowed(registry):
    """自由格式引用被**显式列出**（不是静默丢）。"""
    report = build_attribution(registry, _rule_checks(), _events(), _known_points())
    assert "experiment:a1-prime" in report.unknown_evidence_refs


def test_free_format_refs_do_not_fabricate_rule_link(registry):
    """自由格式引用**不得**被猜成规则关联。"""
    events = _events()
    events[0]["evidence_refs"] = ["experiment:a1-prime"]
    report = build_attribution(registry, _rule_checks(), events, _known_points())
    rule = report.get("R-002")
    assert rule.proposals == ()
    assert report.unknown_evidence_refs == ("experiment:a1-prime",)


def test_no_rule_check_entries_gives_all_zero_expression(registry):
    """没有任何观测时，全部规则进零表达名单（不是空报告）。"""
    report = build_attribution(registry, [], [])
    assert report.rules == ()
    assert len(report.zero_expression) == 32
    assert "R-002" in report.zero_expression


# ── 证据引用形态 ──────────────────────────────────────────────────

def test_evidence_refs_rule_ids_only_lists_rule_scheme():
    refs = parse_evidence_refs([
        "rule:R-002@f6e53199", "trace:s1#iter=3", "eval:run-1",
    ])
    assert refs.rule_ids == ("R-002",)
    assert len(refs.trace_refs) == 1
    assert refs.eval_refs == ("eval:run-1",)


def test_parse_evidence_refs_skips_blank_and_non_string():
    """空串 / 非字符串引用跳过（不炸、不计入 unknown）。"""
    refs = parse_evidence_refs(["", "   ", None, 123, "rule:R-002"], strict=False)
    assert refs.rule_ids == ("R-002",)
    assert refs.unknown == ()


def test_parse_evidence_refs_strict_rejects_free_form():
    """自由格式引用在 strict 下报错（写新提案时要挡住坏 scheme）。"""
    with pytest.raises(ValueError, match="unknown evidence_ref scheme"):
        parse_evidence_refs(["experiment:a1-prime"], strict=True)


def test_parse_evidence_refs_accepts_rule_ref_without_hash():
    refs = parse_evidence_refs(["rule:R-002"])
    assert refs.rule_refs == (("R-002", None),)


def test_rule_ref_with_hash_keeps_hash():
    refs = parse_evidence_refs(["rule:R-002@f6e53199"])
    assert refs.rule_refs == (("R-002", "f6e53199"),)


# ── validation_summary 解析 ────────────────────────────────────────

def test_parse_validation_summary_reads_without_degradation():
    """没有 degradation 字段时该字段为 None（不填 0）。"""
    before, after, deg = parse_validation_summary("metric 0.9 -> 0.95; heldout=-1%")
    assert before == 0.9
    assert after == 0.95
    assert deg is None


def test_parse_validation_summary_reads_negative_degradation():
    """负值（变好）要正确解析——负号不是异常。"""
    before, after, deg = parse_validation_summary(
        "metric 0.9150 -> 0.9650; degradation=-5.46%"
    )
    assert deg == -5.46


def test_proposal_score_delta_is_none_without_metrics():
    """缺分数端点时 delta 为 None（不是 0.0——0 会被读成"没变化"）。"""
    from agentnodes.kernel.evolution.attribution import ProposalScore

    assert ProposalScore(proposal_id="p1").delta is None
    assert ProposalScore(proposal_id="p1", metric_before=0.5).delta is None
    assert ProposalScore(
        proposal_id="p1", metric_before=0.5, metric_after=0.7
    ).delta == 0.2


# ── 归因边界 ──────────────────────────────────────────────────────

def test_build_attribution_ignores_malformed_rule_check_entries(registry):
    """非 dict / 无 rule_id 的条目跳过（不崩、不计数）。"""
    report = build_attribution(
        registry,
        ["not-a-dict", {"type": "rule_check"}, {"type": "rule_check", "rule_id": ""}],
        [],
    )
    assert report.rules == ()
    assert len(report.zero_expression) == 32


def test_build_attribution_ignores_unknown_verdict(registry):
    """未知 verdict 不进三个计数桶（但 observation 总数照记）。"""
    report = build_attribution(
        registry,
        [{"type": "rule_check", "rule_id": "R-002", "verdict": "bogus",
          "channel": "regex", "recorded_by": "k"}],
        [],
    )
    rule = report.get("R-002")
    assert rule.observations == 1
    assert (rule.complied, rule.violated, rule.uncertain) == (0, 0, 0)
    assert rule.compliance_rate is None


def test_build_attribution_handles_proposal_without_activated_event(registry):
    """只有 validated 没有 activated 的提案：分数可读、版本为 None。"""
    events = [
        {"type": "created", "proposal_id": "p1",
         "evidence_refs": ["rule:R-002@f6e53199"]},
        {"type": "validated", "proposal_id": "p1", "status": "pending_review",
         "validation_summary": "metric 0.9 -> 0.95; degradation=-5%"},
    ]
    report = build_attribution(registry, _rule_checks(), events, _known_points())
    score = report.get("R-002").scores[0]
    assert score.version_id is None
    assert score.metric_before == 0.9
    assert score.status == "pending_review"


def test_build_attribution_links_proposal_by_rule_uri_only(registry):
    """trace:/eval: 引用不构成规则关联（只有 rule: 才算）。"""
    events = [
        {"type": "created", "proposal_id": "p1",
         "evidence_refs": ["trace:s1#iter=3", "eval:run-1"]},
    ]
    report = build_attribution(registry, _rule_checks(), events, _known_points())
    assert report.get("R-002").proposals == ()


def test_build_attribution_survives_malformed_proposal_events(registry):
    """脏账本免疫：非 dict 事件、无 proposal_id 的事件都被跳过，不崩。

    提案事件账本是 append-only 的，历史上可能有半写行或旧格式条目；
    归因读它时必须容错——崩了整个报告就出不来。
    """
    events = [
        "not-a-dict",
        {"type": "created", "evidence_refs": ["rule:R-002@f6e53199"]},
        {"type": "created", "proposal_id": "", "evidence_refs": ["rule:R-002"]},
        {"type": "created", "proposal_id": "p1",
         "evidence_refs": ["rule:R-002@f6e53199"]},
    ]
    report = build_attribution(registry, _rule_checks(), events, _known_points())
    assert report.get("R-002").proposals == ("p1",)


def test_build_attribution_deduplicates_behavior_points(registry):
    """同一行为点被多条 rule_check 命中时只记一次（行为点是集合）。"""
    entries = [
        {"type": "rule_check", "rule_id": "R-002", "verdict": "complied",
         "channel": "regex", "recorded_by": "k",
         "evidence": {"iter": 7, "call_id": "toolu-1"}},
        {"type": "rule_check", "rule_id": "R-002", "verdict": "violated",
         "channel": "regex", "recorded_by": "k",
         "evidence": {"iter": 7, "call_id": "toolu-1"}},
    ]
    report = build_attribution(registry, entries, [], ["toolu-1"])
    rule = report.get("R-002")
    assert rule.behavior_points == ("toolu-1",)
    assert rule.observations == 2
    assert rule.anchored == 2


# ── anchored 必须被核验（携带 call_id ≠ 已 join 到行为点）───────────

def test_call_id_not_in_known_points_is_unverified_not_anchored(registry):
    """**核心边界**：携带一个不存在于任何行为点的 call_id → 未核验，不是 anchored。

    「携带 ID」只是声明，不是证据。照着记会把不存在的证据点
    算成精确归因——这会让报告说「这条规则在 X 点起了作用」，
    而 X 根本不存在。
    """
    entries = [
        {"type": "rule_check", "rule_id": "R-002", "verdict": "complied",
         "channel": "regex", "recorded_by": "k",
         "evidence": {"iter": 7, "call_id": "GHOST-NOT-EXIST"}},
    ]
    report = build_attribution(registry, entries, [], ["toolu-1"])
    rule = report.get("R-002")
    assert rule.anchored == 0
    assert rule.unverified == 1
    assert rule.behavior_points == ()
    assert rule.unverified_points == ("GHOST-NOT-EXIST",)
    assert "R-002" in report.unverified_rules


def test_call_id_in_known_points_is_anchored(registry):
    """核验通过 → anchored。"""
    entries = [
        {"type": "rule_check", "rule_id": "R-002", "verdict": "complied",
         "channel": "regex", "recorded_by": "k",
         "evidence": {"iter": 7, "call_id": "toolu-1"}},
    ]
    report = build_attribution(registry, entries, [], ["toolu-1"])
    rule = report.get("R-002")
    assert rule.anchored == 1
    assert rule.unverified == 0
    assert rule.behavior_points == ("toolu-1",)
    assert report.unverified_rules == ()


def test_no_known_points_means_nothing_is_anchored(registry):
    """没有核验依据时，一律记未核验——不能凭「有条目」就宣称已锚定。"""
    entries = [
        {"type": "rule_check", "rule_id": "R-002", "verdict": "complied",
         "channel": "regex", "recorded_by": "k",
         "evidence": {"iter": 7, "call_id": "toolu-1"}},
    ]
    report = build_attribution(registry, entries, [], [])
    rule = report.get("R-002")
    assert rule.anchored == 0
    assert rule.unverified == 1


def test_known_points_accepts_objects_and_dicts(registry):
    """行为点集合接受字符串、带 call_id 属性的对象与 dict。"""
    class _Point:
        call_id = "toolu-1"

    entries = [
        {"type": "rule_check", "rule_id": "R-002", "verdict": "complied",
         "channel": "regex", "recorded_by": "k",
         "evidence": {"iter": 7, "call_id": "toolu-1"}},
        {"type": "rule_check", "rule_id": "R-002", "verdict": "violated",
         "channel": "regex", "recorded_by": "k",
         "evidence": {"iter": 8, "call_id": "toolu-2"}},
    ]
    points = [_Point(), {"call_id": "toolu-2"}]
    report = build_attribution(registry, entries, [], points)
    rule = report.get("R-002")
    assert rule.anchored == 2
    assert rule.unverified == 0


# ── 规则版本核验 ──────────────────────────────────────────────────

def test_version_mismatch_is_counted_when_entry_hash_differs(registry):
    """条目带的 registry_sha256 与当前坐标系不一致 → 判定是在别的版本上做的。"""
    entries = [
        {"type": "rule_check", "rule_id": "R-002", "verdict": "complied",
         "channel": "regex", "recorded_by": "k",
         "evidence": {"iter": 7, "call_id": "toolu-1"},
         "registry_sha256": "deadbeef" * 8},
    ]
    report = build_attribution(registry, entries, [], ["toolu-1"])
    rule = report.get("R-002")
    assert rule.version_mismatch == 1
    assert rule.anchored == 1


def test_matching_registry_hash_has_no_mismatch(registry):
    """指纹一致 → 无版本不符。"""
    entries = [
        {"type": "rule_check", "rule_id": "R-002", "verdict": "complied",
         "channel": "regex", "recorded_by": "k",
         "evidence": {"iter": 7, "call_id": "toolu-1"},
         "registry_sha256": registry.locus_set_sha256},
    ]
    report = build_attribution(registry, entries, [], ["toolu-1"])
    assert report.get("R-002").version_mismatch == 0

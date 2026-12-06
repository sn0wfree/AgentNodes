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
MANIFEST = ROOT / "docs" / "design" / "gene-locus-manifest-20261206.json"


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


def test_build_attribution_links_four_segments(registry):
    """四段链路接上：规则 → 行为点 → 提案 → 分数。"""
    report = build_attribution(registry, _rule_checks(), _events())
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
    report = build_attribution(registry, _rule_checks(), _events())
    anchored = report.get("R-002")
    session_only = report.get("L0-P08")
    assert anchored.anchored == 2
    assert anchored.session_only == 0
    assert session_only.session_only == 1
    assert session_only.anchored == 0


def test_uncertain_excluded_from_compliance_denominator(registry):
    """uncertain 不进遵守率分母（它既不是遵守也不是违反）。"""
    report = build_attribution(registry, _rule_checks(), _events())
    rule = report.get("L0-P08")
    assert rule.uncertain == 1
    assert rule.compliance_rate is None


def test_compliance_rate_computed_over_decided_only(registry):
    report = build_attribution(registry, _rule_checks(), _events())
    rule = report.get("R-002")
    assert rule.compliance_rate == 0.5


def test_zero_expression_rules_listed(registry):
    """零表达规则单列（候选降级评审名单）。"""
    report = build_attribution(registry, _rule_checks(), _events())
    assert "R-003" in report.zero_expression
    assert "R-002" not in report.zero_expression
    assert report.get("R-003") is None


def test_unknown_evidence_refs_reported_not_swallowed(registry):
    """自由格式引用被**显式列出**（不是静默丢）。"""
    report = build_attribution(registry, _rule_checks(), _events())
    assert "experiment:a1-prime" in report.unknown_evidence_refs


def test_free_format_refs_do_not_fabricate_rule_link(registry):
    """自由格式引用**不得**被猜成规则关联。"""
    events = _events()
    events[0]["evidence_refs"] = ["experiment:a1-prime"]
    report = build_attribution(registry, _rule_checks(), events)
    rule = report.get("R-002")
    assert rule.proposals == ()
    assert report.unknown_evidence_refs == ("experiment:a1-prime",)


def test_no_rule_check_entries_gives_all_zero_expression(registry):
    """没有任何观测时，全部规则进零表达名单（不是空报告）。"""
    report = build_attribution(registry, [], [])
    assert report.rules == ()
    assert len(report.zero_expression) == 32
    assert "R-002" in report.zero_expression

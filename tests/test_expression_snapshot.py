"""D8-3：ExpressionSnapshot + effect check。"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from agentnodes.interfaces.rsi_wiring import RsiLoop, _CandidateGenome
from agentnodes.kernel.evolution.expression import (
    snapshot,
    supports_effect_check,
)
from agentnodes.kernel.evolution.genome_proposals import GenomeProposal
from agentnodes.kernel.evolution.holdout import HoldoutSet, Trajectory
from agentnodes.kernel.orchestration.genome_runtime import (
    reset_active_genome,
    set_active_genome,
)


class _Tier1:
    def __init__(self, data):
        self._data = data

    def tier1_active(self):
        return dict(self._data)


def _proposal(component: str, change: dict):
    return GenomeProposal.new(component, change)


def test_prompt_change_is_detected():
    base = _Tier1({"prompt": {"researcher": {"text": "BASE"}}})
    set_active_genome(base)
    try:
        before = snapshot("researcher", "sig")
        candidate = _CandidateGenome(
            base, _proposal("prompt", {"researcher": {"text": "CAND"}})
        )
        set_active_genome(candidate)
        after = snapshot("researcher", "sig")
    finally:
        reset_active_genome()
    assert after.changed_from(before, "prompt") is True


def test_same_prompt_is_no_effect():
    base = _Tier1({"prompt": {"researcher": {"text": "SAME"}}})
    set_active_genome(base)
    try:
        before = snapshot("researcher", "sig")
        candidate = _CandidateGenome(
            base, _proposal("prompt", {"researcher": {"text": "SAME"}})
        )
        set_active_genome(candidate)
        after = snapshot("researcher", "sig")
    finally:
        reset_active_genome()
    assert after.changed_from(before, "prompt") is False


def test_skill_tool_compaction_changes_detected():
    base = _Tier1({
        "skill": ["a"],
        "tool_set": ["read"],
        "compaction": {"collapse_keep_recent": 8},
    })
    set_active_genome(base)
    try:
        before = snapshot("researcher", "sig")
        for component, change in (
            ("skill", {"skills": ["a", "b"]}),
            ("tool_set", {"tools": ["read", "write"]}),
            ("compaction", {"collapse_keep_recent": 4}),
        ):
            candidate = _CandidateGenome(base, _proposal(component, change))
            set_active_genome(candidate)
            after = snapshot("researcher", "sig")
            assert after.changed_from(before, component) is True, component
    finally:
        reset_active_genome()


def test_effect_check_scope():
    assert supports_effect_check("prompt") is True
    assert supports_effect_check("graph_shape") is False


def test_snapshot_reads_the_right_workspace_when_multiple_registered(tmp_path):
    """多 workspace 进程：snapshot 必须按 workspace 读，不能无归属读空。"""
    ws_a = tmp_path / "ws-a"
    ws_b = tmp_path / "ws-b"
    base_a = _Tier1({"tool_set": ["read"]})
    base_b = _Tier1({"tool_set": ["write"]})
    set_active_genome(base_a, workspace=ws_a)
    set_active_genome(base_b, workspace=ws_b)
    try:
        before = snapshot("researcher", "sig", workspace=ws_a)
        candidate = _CandidateGenome(
            base_a, _proposal("tool_set", {"tools": ["read", "write"]})
        )
        set_active_genome(candidate, workspace=ws_a)
        after = snapshot("researcher", "sig", workspace=ws_a)
    finally:
        reset_active_genome()

    assert after.changed_from(before, "tool_set") is True


class _Agent:
    def propose(self, **kwargs):
        return _proposal("prompt", {"researcher": {"text": "SAME"}})


class _Gate:
    def __init__(self):
        self.calls = 0

    def validate(self, proposal, holdout):
        self.calls += 1
        raise AssertionError("gate must not run for a no-effect proposal")


def _holdout():
    return HoldoutSet(
        trajectories=(
            Trajectory(
                event_id="e", assignment_id="a", ticket_id="t",
                run_id="r", status="failed", ts="2026-01-01T00:00:00Z",
            ),
        ),
        seed=1,
        task_signature="sig",
    )


def test_run_once_short_circuits_before_gate(monkeypatch):
    import agentnodes.kernel.evolution.holdout as holdout_mod

    monkeypatch.setattr(holdout_mod, "sample", lambda *a, **kw: _holdout())
    base = _Tier1({"prompt": {"researcher": {"text": "SAME"}}})
    set_active_genome(base)
    gate = _Gate()
    loop = RsiLoop(
        agent=_Agent(), gate=gate, holdout_source=object(), genome=base,
    )
    try:
        result = loop.run_once("sig", role="researcher")
    finally:
        reset_active_genome()
    assert result["ok"] is False
    assert result["requires_review"] is False
    assert "no observable effect" in result["reason"]
    assert gate.calls == 0


def test_rsi_loop_effect_rejection_returns_rejected_for_noop():
    base = _Tier1({"prompt": {"researcher": {"text": "SAME"}}})
    set_active_genome(base)
    loop = RsiLoop(
        agent=None, gate=None, holdout_source=None, genome=base,
    )
    try:
        rejected = loop._effect_rejection(
            _proposal("prompt", {"researcher": {"text": "SAME"}}),
            role="researcher",
            task_signature="sig",
        )
        changed = loop._effect_rejection(
            _proposal("prompt", {"researcher": {"text": "CAND"}}),
            role="researcher",
            task_signature="sig",
        )
    finally:
        reset_active_genome()
    assert rejected is not None
    assert rejected.status.value == "rejected"
    assert "no observable effect" in rejected.rejection_reason
    assert changed is None


def test_effect_rejection_uses_rsi_loop_workspace(tmp_path):
    """多 workspace 下，effect check 必须读 loop 自己的 workspace。

    回归：``snapshot()`` 曾无归属读取；注册两个 workspace 后返回空配置，
    候选与基线相同 → 所有提案被误判为 no-op。
    """
    ws = tmp_path / "ws-a"
    base = _Tier1({"tool_set": ["read"]})
    set_active_genome(base, workspace=ws)
    set_active_genome(
        _Tier1({"tool_set": ["write"]}), workspace=tmp_path / "ws-b"
    )
    loop = RsiLoop(
        agent=None, gate=None, holdout_source=None, genome=base,
        workspace=ws,
    )
    try:
        changed = loop._effect_rejection(
            _proposal("tool_set", {"tools": ["read", "write"]}),
            role="researcher",
            task_signature="sig",
        )
    finally:
        reset_active_genome()

    assert changed is None, "tool_set 真的变了，不得判 no-effect"

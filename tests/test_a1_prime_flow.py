"""A1' 离线全链：prompt proposal → pending → approve → activate → resolve。

不跑真实 LLM；真实 baseline/candidate 读数需 provider，见施工计划 D8-4。
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from agentnodes.kernel.evolution.genome_proposals import GenomeProposal, ProposalStatus
from agentnodes.kernel.evolution.holdout import HoldoutSet, Trajectory
from agentnodes.kernel.evolution.proposal_service import ProposalService
from agentnodes.kernel.evolution.proposal_store import ProposalStore
from agentnodes.kernel.evolution.skill_memory import resolve
from agentnodes.kernel.evolution.validation_gate import ValidationGate
from agentnodes.kernel.orchestration.genome_runtime import (
    reset_active_genome,
    set_active_genome,
)
from agentnodes.kernel.orchestration.genome_version import GenomeVersionStore


class _Emitter:
    def __init__(self):
        self.events = []

    def __call__(self, kind, data):
        self.events.append((kind, data))


def _holdout() -> HoldoutSet:
    return HoldoutSet(
        trajectories=(
            Trajectory(
                event_id="e", assignment_id="a", ticket_id="t", run_id="r",
                status="failed", ts="2026-01-01T00:00:00Z",
            ),
        ),
        seed=42,
        task_signature="sig",
    )


def test_a1_prime_offline_full_flow(tmp_path: Path):
    genome = GenomeVersionStore()
    store = ProposalStore(tmp_path / "genome" / "proposals.jsonl")
    service = ProposalService(genome, store)
    gate = ValidationGate(
        genome=genome,
        emit=_Emitter(),
        replay=lambda proposal, holdout: 1.0,
        baseline_metric=lambda: 1.0,
        heldout_replay=lambda proposal, holdout: 1.0,
        heldout_baseline=lambda: 1.0,
    )

    proposal = service.create(
        "prompt",
        {"researcher": {"text": "CANDIDATE-PROMPT"}},
        evidence_refs=["a1:smoke"],
    )
    pending = gate.validate(proposal, _holdout())
    assert pending.status is ProposalStatus.PENDING_REVIEW
    service.record_validation(pending)

    # 未批准前不可见、不可激活
    set_active_genome(genome)
    try:
        assert resolve("sig").prompt_version == {}
        service.approve_by_id(pending.proposal_id, reviewed_by="maintainer")
        version = service.activate_by_id(pending.proposal_id)
        assert version != "gv-0"
        assert resolve("sig").prompt_version == {
            "researcher": {"text": "CANDIDATE-PROMPT"}
        }
    finally:
        reset_active_genome()

    assert store.activation_version(pending.proposal_id) == version
    assert [e["type"] for e in store.load_all()] == [
        "created", "validated", "approved", "activated",
    ]


def test_a1_prime_wrong_role_shape_is_rejected_before_gate():
    # 顶层 text 是 A1' 计划里最容易写出的 no-op 形状。
    try:
        GenomeProposal.new("prompt", {"text": "CANDIDATE"})
    except ValueError as exc:
        assert "role-keyed" in str(exc)
    else:  # pragma: no cover - 防御：不应走到这里
        raise AssertionError("top-level text must be rejected")

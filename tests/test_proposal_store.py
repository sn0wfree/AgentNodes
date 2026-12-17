"""D7-2：ProposalStore + store-backed ProposalService 契约测试。"""
from __future__ import annotations

import json
import sys
from dataclasses import replace
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from agentnodes.kernel.evolution.genome_proposals import (
    GenomeProposal,
    ProposalStatus,
)
from agentnodes.kernel.evolution.proposal_service import ProposalService
from agentnodes.kernel.evolution.proposal_store import (
    ProposalStore,
    default_proposal_store_path,
)
from agentnodes.kernel.orchestration.genome_version import GenomeVersionStore


@pytest.fixture()
def store(tmp_path: Path) -> ProposalStore:
    return ProposalStore(tmp_path / "genome" / "proposals.jsonl")


@pytest.fixture()
def genome() -> GenomeVersionStore:
    return GenomeVersionStore()


@pytest.fixture()
def service(genome, store) -> ProposalService:
    return ProposalService(genome, store)


def _pending(service: ProposalService):
    proposal = service.create(
        "prompt",
        {"researcher": {"text": "v2"}},
        evidence_refs=["eval:run-1"],
        created_by="rsi",
    )
    proposal = proposal.to_validating().to_pending_review(
        validation_summary="metric 1.0 -> 1.0; degradation=0.00%"
    )
    service.record_validation(proposal)
    return proposal


class TestProposalStore:
    def test_default_path_is_workspace_genome(self, tmp_path: Path):
        path = default_proposal_store_path(tmp_path)
        assert path.parent.name == "genome"
        assert path.name == "proposals.jsonl"
        assert str(tmp_path) in str(path)

    def test_default_path_without_workspace_uses_data_dir_once(self):
        from agentnodes.foundation.config.paths import PathsConfig

        path = default_proposal_store_path(None)
        assert (path
                == Path(PathsConfig.current().data_dir())
                / "genome" / "proposals.jsonl")

    def test_corrupt_line_is_skipped(self, store: ProposalStore):
        store.append_event({
            "type": "created", "proposal_id": "gpr-1",
            "target_component": "prompt", "change": {}, "created_at": "t",
        })
        store.path.write_text(
            store.path.read_text(encoding="utf-8") + "{not json\n",
            encoding="utf-8",
        )
        events = store.load_all()
        assert len(events) == 1
        assert events[0]["proposal_id"] == "gpr-1"

    def test_get_without_created_returns_none(self, store: ProposalStore):
        store.append_event({"type": "validated", "proposal_id": "gpr-x"})
        assert store.get("gpr-x") is None

    def test_load_all_skips_blank_lines(self, store: ProposalStore):
        store.append_event({
            "type": "created", "proposal_id": "gpr-1",
            "target_component": "prompt", "change": {}, "created_at": "t",
        })
        with store.path.open("a", encoding="utf-8") as f:
            f.write("\n   \n")

        assert [e["proposal_id"] for e in store.load_all()] == ["gpr-1"]

    def test_replay_rolled_back_status(self, store: ProposalStore):
        store.append_event({
            "type": "created", "proposal_id": "gpr-1",
            "target_component": "prompt", "change": {}, "created_at": "t",
        })
        store.append_event({
            "type": "rolled_back", "proposal_id": "gpr-1",
            "reason": "rolled back after 3 consecutive failures",
        })

        got = store.get("gpr-1")
        assert got.status is ProposalStatus.ROLLED_BACK
        assert got.rejection_reason == "rolled back after 3 consecutive failures"

    def test_clear_is_idempotent(self, store: ProposalStore):
        store.append_event({
            "type": "created", "proposal_id": "gpr-1",
            "target_component": "prompt", "change": {}, "created_at": "t",
        })
        store.clear()
        store.clear()  # 第二次：路径已不存在，不得抛
        assert store.load_all() == []


class TestProposalStoreValidation:
    @pytest.mark.parametrize("event", [None, [], {}, {"type": ""}])
    def test_append_rejects_malformed_event(self, store: ProposalStore, event):
        with pytest.raises(ValueError, match="'type'"):
            store.append_event(event)

    def test_load_all_skips_non_dict_json_line(self, store: ProposalStore):
        store.append_event({
            "type": "created", "proposal_id": "gpr-1",
            "target_component": "prompt", "change": {}, "created_at": "t",
        })
        with store.path.open("a", encoding="utf-8") as f:
            f.write("[1, 2]\n")

        events = store.load_all()
        assert [e["proposal_id"] for e in events] == ["gpr-1"]

    def test_invalid_status_falls_back_to_pending(self, store: ProposalStore):
        store.append_event({
            "type": "created", "proposal_id": "gpr-1",
            "target_component": "prompt", "change": {}, "created_at": "t",
        })
        store.append_event({
            "type": "validated", "proposal_id": "gpr-1", "status": "bogus",
        })

        got = store.get("gpr-1")
        assert got.status is ProposalStatus.PENDING_REVIEW


class TestProposalServiceStore:
    def test_create_and_restart_sees_pending(self, service, genome, store):
        proposal = _pending(service)
        assert proposal.status is ProposalStatus.PENDING_REVIEW
        assert [p.proposal_id for p in service.list_pending()] == [proposal.proposal_id]

        # 模拟重启：新 service + 同一路径
        reopened = ProposalService(genome, ProposalStore(store.path))
        got = reopened.get(proposal.proposal_id)
        assert got is not None
        assert got.status is ProposalStatus.PENDING_REVIEW
        assert got.validation_summary

    def test_approve_requires_reviewer(self, service):
        proposal = _pending(service)
        with pytest.raises(ValueError, match="reviewed_by"):
            service.approve_by_id(proposal.proposal_id, reviewed_by="")

    def test_pending_cannot_activate(self, service, genome):
        proposal = _pending(service)
        with pytest.raises(ValueError, match="approved before activation"):
            service.activate_by_id(proposal.proposal_id)
        assert genome.current_version_id() == "gv-0"

    def test_approve_then_activate(self, service, genome, store):
        proposal = _pending(service)
        approved = service.approve_by_id(
            proposal.proposal_id,
            reviewed_by="maintainer",
            evidence=["eval:run-1"],
        )
        assert approved.status is ProposalStatus.APPROVED
        assert approved.reviewed_by == "maintainer"
        assert service.list_pending() == []

        version = service.activate_by_id(proposal.proposal_id)
        assert version != "gv-0"
        assert genome.current_version_id() == version
        assert store.activation_version(proposal.proposal_id) == version

    def test_duplicate_activate_rejected(self, service):
        proposal = _pending(service)
        service.approve_by_id(proposal.proposal_id, reviewed_by="maintainer")
        service.activate_by_id(proposal.proposal_id)
        with pytest.raises(ValueError, match="already activated"):
            service.activate_by_id(proposal.proposal_id)

    def test_reject_removes_from_pending(self, service):
        proposal = _pending(service)
        rejected = service.reject_by_id(
            proposal.proposal_id, reason="not useful", reviewed_by="maintainer"
        )
        assert rejected.status is ProposalStatus.REJECTED
        assert service.list_pending() == []
        assert service.get(proposal.proposal_id).rejection_reason == "not useful"

    def test_events_are_append_only(self, service, store):
        proposal = _pending(service)
        service.approve_by_id(proposal.proposal_id, reviewed_by="maintainer")
        service.activate_by_id(proposal.proposal_id)
        types = [e["type"] for e in store.load_all()]
        assert types == ["created", "validated", "approved", "activated"]
        # 事件文件可直接审计（每行一个 JSON）
        lines = store.path.read_text(encoding="utf-8").splitlines()
        assert len(lines) == 4
        assert all(json.loads(line)["type"] for line in lines)


class TestProposalServiceObjectMode:
    """对象形态 / 适配器回退：不依赖 GenomeVersionStore 的完整实现。"""

    def test_get_unknown_raises(self, service):
        with pytest.raises(KeyError, match="unknown proposal"):
            service.get("gpr-missing")

    def test_record_created_rejects_non_draft(self, service):
        proposal = service.create("prompt", {"researcher": {"text": "v2"}})
        with pytest.raises(ValueError, match="expects draft"):
            service.record_created(proposal.to_validating())

    def test_record_created_persists_external_draft(self, service):
        """RSI 驱动在别处建好 draft，落库后必须能按 ID 读回。"""
        proposal = GenomeProposal.new(
            "prompt",
            {"researcher": {"text": "v2"}},
            evidence_refs=["trace:run-1"],
        )

        service.record_created(proposal)

        got = service.get(proposal.proposal_id)
        assert got.status is ProposalStatus.DRAFT
        assert got.evidence_refs == ["trace:run-1"]

    def test_record_validation_rejects_approved(self, service):
        proposal = _pending(service)
        approved = service.approve(proposal, reviewed_by="maintainer")
        with pytest.raises(ValueError, match="expects pending_review"):
            service.record_validation(approved)

    def test_activate_rejects_approved_without_reviewer(self, service):
        proposal = _pending(service)
        approved = service.approve(proposal, reviewed_by="maintainer")
        forged = replace(approved, reviewed_by=None)
        with pytest.raises(ValueError, match="no reviewed_by"):
            service.activate(forged)

    def test_activate_falls_back_without_activate_approved(self, store):
        class _PlainGenome:
            def __init__(self) -> None:
                self.calls: list[tuple[str, dict]] = []

            def activate(self, proposal_id, tier1):
                self.calls.append((proposal_id, tier1))
                return "gv-plain"

        genome = _PlainGenome()
        service = ProposalService(genome, store)
        proposal = _pending(service)
        approved = service.approve(proposal, reviewed_by="maintainer")

        version = service.activate(approved)

        assert version == "gv-plain"
        assert genome.calls == [
            (
                proposal.proposal_id,
                {"prompt": {"researcher": {"text": "v2"}}},
            )
        ]

    def test_object_mode_activate_uses_genome(self):
        class _PlainGenome:
            def __init__(self) -> None:
                self.calls: list[tuple[str, dict]] = []

            def activate(self, proposal_id, tier1):
                self.calls.append((proposal_id, tier1))
                return "gv-object"

        genome = _PlainGenome()
        service = ProposalService(genome)
        proposal = service.create("prompt", {"researcher": {"text": "v2"}})
        pending = proposal.to_validating().to_pending_review(
            validation_summary="ok"
        )
        approved = service.approve(pending, reviewed_by="maintainer")

        assert service.activate(approved) == "gv-object"
        assert genome.calls == [
            (
                proposal.proposal_id,
                {"prompt": {"researcher": {"text": "v2"}}},
            )
        ]

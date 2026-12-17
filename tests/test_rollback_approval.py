"""人工回滚也走审批态（用户裁决：回滚与批准同级）。

**与自动降级回滚的区别**：``validation_gate._rollback``（连续 3 次验证失败退锚）是**安全机制**，
必须保持自动——若也停到审批，退化中的基因组会一直跑在生产上。本文件测的是**人工发起**的回滚：
提出 → 审批 → 执行，三段缺一不可。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from agentnodes.kernel.evolution.proposal_service import ProposalService
from agentnodes.kernel.evolution.proposal_store import ProposalStore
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


class TestRollbackRequest:
    """请求登记：只登记，不执行。"""

    def test_request_records_pending_without_changing_genome(self, service, genome):
        before = genome.current_version_id()
        rollback_id = service.request_rollback(
            "gv-target", requested_by="maintainer", reason="bad rollout",
        )

        assert rollback_id.startswith("rbk-")
        assert genome.current_version_id() == before, "请求登记不得改变生效版本"

        pending = service.list_pending_rollbacks()
        assert len(pending) == 1
        assert pending[0]["rollback_id"] == rollback_id
        assert pending[0]["status"] == "pending"
        assert pending[0]["version_id"] == "gv-target"
        assert pending[0]["requested_by"] == "maintainer"

    def test_request_requires_target_requester_and_reason(self, service):
        with pytest.raises(ValueError, match="version_id"):
            service.request_rollback("", requested_by="m", reason="r")
        with pytest.raises(ValueError, match="requested_by"):
            service.request_rollback("gv-x", requested_by="", reason="r")
        with pytest.raises(ValueError, match="reason"):
            service.request_rollback("gv-x", requested_by="m", reason="")

    def test_rollback_events_do_not_pollute_proposal_replay(self, service):
        """回滚请求是另一类对象：不能混进提案的 get()/list_pending()。"""
        service.request_rollback("gv-target", requested_by="m", reason="r")
        assert service.list_pending() == [], "回滚事件不得被当作提案"


class TestRollbackApproval:
    """审批执行：必须有批准人，执行后留痕。"""

    def test_approve_executes_and_records(self, service, genome):
        target = genome.activate("pA", {"prompt": {"researcher": {"text": "A"}}})
        genome.activate("pB", {"prompt": {"researcher": {"text": "B"}}})
        assert genome.current_version_id() != target

        rollback_id = service.request_rollback(
            target, requested_by="maintainer", reason="bad rollout",
        )
        current = service.approve_rollback(
            rollback_id, reviewed_by="maintainer", evidence=["test:e2e"],
        )

        assert current == target, "批准后必须真的回滚到目标版本"
        assert genome.current_version_id() == target

        record = service._require_store().get_rollback_request(rollback_id)
        assert record["status"] == "approved"
        assert record["reviewed_by"] == "maintainer"
        assert record["review_evidence"] == ["test:e2e"]
        assert record["executed_version_id"] == target

    def test_approve_requires_reviewer(self, service):
        rollback_id = service.request_rollback(
            "gv-target", requested_by="m", reason="r",
        )
        with pytest.raises(ValueError, match="reviewed_by"):
            service.approve_rollback(rollback_id, reviewed_by="")

        assert service._require_store().get_rollback_request(rollback_id)["status"] == "pending", (
            "缺批准人的批准必须不生效"
        )

    def test_cannot_approve_twice(self, service, genome):
        target = genome.activate("pA", {"prompt": {"researcher": {"text": "A"}}})
        genome.activate("pB", {"prompt": {"researcher": {"text": "B"}}})
        rollback_id = service.request_rollback(
            target, requested_by="m", reason="r",
        )
        service.approve_rollback(rollback_id, reviewed_by="m")
        with pytest.raises(ValueError, match="not pending"):
            service.approve_rollback(rollback_id, reviewed_by="m")

    def test_unknown_rollback_id_rejected(self, service):
        with pytest.raises(KeyError):
            service.approve_rollback("rbk-nope", reviewed_by="m")

    def test_reject_keeps_genome_unchanged(self, service, genome):
        target = genome.activate("pA", {"prompt": {"researcher": {"text": "A"}}})
        genome.activate("pB", {"prompt": {"researcher": {"text": "B"}}})
        before = genome.current_version_id()

        rollback_id = service.request_rollback(
            target, requested_by="m", reason="r",
        )
        service.reject_rollback(rollback_id, reason="not now", reviewed_by="m")

        assert genome.current_version_id() == before, "拒绝不得改变生效版本"
        record = service._require_store().get_rollback_request(rollback_id)
        assert record["status"] == "rejected"
        assert record["rejection_reason"] == "not now"


class TestAutomaticRollbackStaysAutomatic:
    """自动降级回滚**不走审批**——它是安全机制，不是人工变更。"""

    def test_gate_rollback_is_not_gated_by_approval(self):
        import inspect

        from agentnodes.kernel.evolution.validation_gate import ValidationGate

        src = inspect.getsource(ValidationGate._rollback)
        assert "approve" not in src, "自动降级回滚必须保持自动（否则退化基因组滞留生产）"
        assert "rollback_to" in src, "自动降级回滚仍须退回本轮锚"

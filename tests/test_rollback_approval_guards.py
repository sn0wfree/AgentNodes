"""回滚审批的守卫与失败路径（补充 ``test_rollback_approval.py``）。

覆盖三类现有用例没碰到的边界：

1. **Store 回放**：孤儿决策事件、提案事件与回滚事件的隔离、待审批过滤。
2. **Service 守门**：目标版本不在链上、genome 不支持回滚、拒绝后不能再批准。
3. **CLI 契约**：缺字段/空白参数、服务异常退出码、argparse 参数注册。

单独成文件是为了让失败路径集中可查；稳定后可合并进主测试文件。
"""
from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from agentnodes.interfaces.cli.commands import rsi as rsi_cmd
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


def _seed_versions(genome: GenomeVersionStore) -> str:
    """建两个版本，返回较旧的那个（回滚目标）。"""
    older = genome.activate(
        "p-old", {"prompt": {"researcher": {"text": "old"}}}
    )
    genome.activate("p-new", {"prompt": {"researcher": {"text": "new"}}})
    return older


# ── Store 回放 ──────────────────────────────────────────────────────


class TestRollbackStoreReplay:
    def test_unknown_request_is_none(self, store: ProposalStore):
        assert store.get_rollback_request("rbk-missing") is None

    def test_decision_without_requested_event_is_none(
        self, store: ProposalStore, caplog
    ):
        """只有 approved/rejected、没有 requested 的事件流不是有效回滚请求。"""
        store.append_event({
            "type": "rollback_approved",
            "rollback_id": "rbk-orphan",
            "version_id": "gv-1",
            "reviewed_by": "maintainer",
        })
        with caplog.at_level(logging.WARNING):
            assert store.get_rollback_request("rbk-orphan") is None
        assert "no requested event" in caplog.text

    def test_proposal_events_do_not_pollute_rollback_replay(
        self, service: ProposalService, store: ProposalStore
    ):
        """提案事件不带 rollback_id，不能被回滚回放看见（反向隔离）。"""
        proposal = service.create(
            "prompt", {"researcher": {"text": "v2"}}
        )
        assert store.get_rollback_request(proposal.proposal_id) is None
        assert store.list_pending_rollbacks() == []

    def test_pending_list_excludes_approved_and_rejected(
        self, service: ProposalService, genome: GenomeVersionStore
    ):
        target = _seed_versions(genome)
        approved = service.request_rollback(
            target, requested_by="m", reason="approved"
        )
        rejected = service.request_rollback(
            target, requested_by="m", reason="rejected"
        )
        pending = service.request_rollback(
            target, requested_by="m", reason="pending"
        )

        service.approve_rollback(approved, reviewed_by="m")
        service.reject_rollback(rejected, reason="not now")

        assert [
            r["rollback_id"] for r in service.list_pending_rollbacks()
        ] == [pending]

    def test_requests_are_independent_and_ordered(
        self, service: ProposalService, store: ProposalStore
    ):
        first = service.request_rollback(
            "gv-a", requested_by="m", reason="a"
        )
        second = service.request_rollback(
            "gv-b", requested_by="m", reason="b"
        )

        records = store.list_pending_rollbacks()
        assert [r["rollback_id"] for r in records] == [first, second]
        assert [r["version_id"] for r in records] == ["gv-a", "gv-b"]


# ── Service 守门 ────────────────────────────────────────────────────


class TestRollbackRequestValidation:
    @pytest.mark.parametrize("field", ["version_id", "requested_by", "reason"])
    def test_blank_fields_are_rejected(self, service: ProposalService, field: str):
        values = {"version_id": "gv-1", "requested_by": "m", "reason": "r"}
        values[field] = "   "

        with pytest.raises(ValueError, match=field):
            service.request_rollback(**values)
        assert service.list_pending_rollbacks() == [], "坏请求不得落库"

    def test_trims_fields_and_stamps_created_at(self, service: ProposalService):
        rollback_id = service.request_rollback(
            "  gv-target  ",
            requested_by="  maintainer  ",
            reason="  bad rollout  ",
        )
        record = service._require_store().get_rollback_request(rollback_id)
        assert record["version_id"] == "gv-target"
        assert record["requested_by"] == "maintainer"
        assert record["reason"] == "bad rollout"
        assert record["created_at"].endswith("Z")


class TestRollbackApprovalGuards:
    def test_unknown_target_fails_without_recording_approval(
        self, service: ProposalService, store: ProposalStore
    ):
        """目标不在链上：批准必须失败，请求保持 pending，不留假批准事件。"""
        rollback_id = service.request_rollback(
            "gv-missing", requested_by="m", reason="r"
        )

        with pytest.raises(KeyError, match="unknown genome version"):
            service.approve_rollback(rollback_id, reviewed_by="m")

        record = store.get_rollback_request(rollback_id)
        assert record["status"] == "pending"
        assert record["executed_version_id"] is None
        assert [e["type"] for e in store.load_all()] == ["rollback_requested"]

    def test_genome_without_rollback_to_fails_loudly(self, store: ProposalStore):
        """genome 适配器不提供 rollback_to 时，不能静默假装回滚成功。"""

        class _NoRollbackGenome:
            def current_version_id(self) -> str:
                return "gv-0"

        service = ProposalService(_NoRollbackGenome(), store)
        rollback_id = service.request_rollback(
            "gv-target", requested_by="m", reason="r"
        )

        with pytest.raises(RuntimeError, match="rollback_to"):
            service.approve_rollback(rollback_id, reviewed_by="m")
        assert store.get_rollback_request(rollback_id)["status"] == "pending"

    def test_approve_after_reject_is_refused(
        self, service: ProposalService, genome: GenomeVersionStore
    ):
        target = _seed_versions(genome)
        rollback_id = service.request_rollback(
            target, requested_by="m", reason="r"
        )
        service.reject_rollback(rollback_id, reason="not now")
        before = genome.current_version_id()

        with pytest.raises(ValueError, match="not pending"):
            service.approve_rollback(rollback_id, reviewed_by="m")

        assert genome.current_version_id() == before

    @pytest.mark.parametrize("reviewer", ["", "   "])
    def test_approve_requires_non_blank_reviewer(
        self, service: ProposalService, reviewer: str
    ):
        rollback_id = service.request_rollback(
            "gv-target", requested_by="m", reason="r"
        )
        with pytest.raises(ValueError, match="reviewed_by"):
            service.approve_rollback(rollback_id, reviewed_by=reviewer)
        assert (
            service._require_store().get_rollback_request(rollback_id)["status"]
            == "pending"
        )

    def test_approve_defaults_evidence_to_empty_list(
        self, service: ProposalService, genome: GenomeVersionStore
    ):
        target = _seed_versions(genome)
        rollback_id = service.request_rollback(
            target, requested_by="m", reason="r"
        )

        service.approve_rollback(rollback_id, reviewed_by="m")

        assert service._require_store().get_rollback_request(rollback_id)[
            "review_evidence"
        ] == []


class TestRollbackPersistence:
    def test_request_survives_service_restart(self, tmp_path: Path, genome):
        path = tmp_path / "genome" / "proposals.jsonl"
        first = ProposalService(genome, ProposalStore(path))
        rollback_id = first.request_rollback(
            "gv-target", requested_by="m", reason="r"
        )

        reopened = ProposalService(genome, ProposalStore(path))
        record = reopened._require_store().get_rollback_request(rollback_id)
        assert record["status"] == "pending"
        assert [
            r["rollback_id"] for r in reopened.list_pending_rollbacks()
        ] == [rollback_id]

    def test_corrupt_line_does_not_hide_pending_request(
        self, tmp_path: Path, genome
    ):
        path = tmp_path / "genome" / "proposals.jsonl"
        service = ProposalService(genome, ProposalStore(path))
        rollback_id = service.request_rollback(
            "gv-target", requested_by="m", reason="r"
        )
        with path.open("a", encoding="utf-8") as f:
            f.write("{not json\n")

        reopened = ProposalService(genome, ProposalStore(path))
        assert [
            r["rollback_id"] for r in reopened.list_pending_rollbacks()
        ] == [rollback_id]

    def test_clear_removes_rollback_requests(
        self, service: ProposalService, store: ProposalStore
    ):
        service.request_rollback("gv-target", requested_by="m", reason="r")
        store.clear()
        assert service.list_pending_rollbacks() == []

    def test_rollback_ids_are_unique(self, service: ProposalService):
        first = service.request_rollback("gv-a", requested_by="m", reason="a")
        second = service.request_rollback("gv-b", requested_by="m", reason="b")
        assert first != second


class TestRollbackObjectMode:
    def test_request_without_store_is_not_persisted(self, genome):
        service = ProposalService(genome)
        rollback_id = service.request_rollback(
            "gv-target", requested_by="m", reason="r"
        )

        assert rollback_id.startswith("rbk-")
        assert service.list_pending_rollbacks() == []
        with pytest.raises(RuntimeError, match="no ProposalStore"):
            service.approve_rollback(rollback_id, reviewed_by="m")


class TestRollbackAuditFields:
    def test_approve_records_trimmed_reviewer_and_timestamp(
        self, service: ProposalService, genome: GenomeVersionStore
    ):
        target = _seed_versions(genome)
        rollback_id = service.request_rollback(
            target, requested_by="m", reason="r"
        )

        service.approve_rollback(
            rollback_id, reviewed_by="  maintainer  ", evidence=["eval:1"],
        )

        record = service._require_store().get_rollback_request(rollback_id)
        assert record["reviewed_by"] == "maintainer"
        assert record["approved_at"].endswith("Z")
        assert record["executed_version_id"] == target

    def test_reject_records_reviewer_and_timestamp(self, service: ProposalService):
        rollback_id = service.request_rollback(
            "gv-target", requested_by="m", reason="r"
        )

        record = service.reject_rollback(
            rollback_id, reason="  not now  ", reviewed_by="maintainer",
        )

        assert record["status"] == "rejected"
        assert record["rejection_reason"] == "not now"
        assert record["reviewed_by"] == "maintainer"
        assert record["approved_at"].endswith("Z")

    def test_approve_to_current_version_is_audited_noop(
        self, service: ProposalService, genome: GenomeVersionStore
    ):
        current = genome.current_version_id()
        rollback_id = service.request_rollback(
            current, requested_by="m", reason="noop"
        )

        assert service.approve_rollback(rollback_id, reviewed_by="m") == current
        assert genome.current_version_id() == current
        assert (
            service._require_store().get_rollback_request(rollback_id)["status"]
            == "approved"
        )

    def test_approve_to_genesis_clears_tier1(
        self, service: ProposalService, genome: GenomeVersionStore
    ):
        genome.activate("p1", {"prompt": {"researcher": {"text": "v2"}}})
        rollback_id = service.request_rollback(
            "gv-0", requested_by="m", reason="reset"
        )

        service.approve_rollback(rollback_id, reviewed_by="m")

        assert genome.current_version_id() == "gv-0"
        assert genome.tier1_active() == {}


class TestRollbackRejectionGuards:
    def test_reject_requires_reason(self, service: ProposalService):
        rollback_id = service.request_rollback(
            "gv-target", requested_by="m", reason="r"
        )

        with pytest.raises(ValueError, match="reason"):
            service.reject_rollback(rollback_id, reason="   ")

        assert (
            service._require_store().get_rollback_request(rollback_id)["status"]
            == "pending"
        )

    def test_reject_unknown_id(self, service: ProposalService):
        with pytest.raises(KeyError):
            service.reject_rollback("rbk-missing", reason="no")

    def test_cannot_reject_twice(self, service: ProposalService):
        rollback_id = service.request_rollback(
            "gv-target", requested_by="m", reason="r"
        )
        service.reject_rollback(rollback_id, reason="not now")

        with pytest.raises(ValueError, match="not pending"):
            service.reject_rollback(rollback_id, reason="again")

    def test_cannot_reject_after_approve(
        self, service: ProposalService, genome: GenomeVersionStore
    ):
        target = _seed_versions(genome)
        rollback_id = service.request_rollback(
            target, requested_by="m", reason="r"
        )
        service.approve_rollback(rollback_id, reviewed_by="m")

        with pytest.raises(ValueError, match="not pending"):
            service.reject_rollback(rollback_id, reason="too late")

    def test_cannot_approve_twice(
        self, service: ProposalService, genome: GenomeVersionStore
    ):
        target = _seed_versions(genome)
        rollback_id = service.request_rollback(
            target, requested_by="m", reason="r"
        )
        service.approve_rollback(rollback_id, reviewed_by="m")

        with pytest.raises(ValueError, match="not pending"):
            service.approve_rollback(rollback_id, reviewed_by="m")


# ── CLI 薄命令 ──────────────────────────────────────────────────────


class _FakeService:
    def __init__(self) -> None:
        self.fail_with: Exception | None = None
        self.requested: list[tuple[str, str, str]] = []
        self.approved: list[tuple[str, str]] = []
        self.approved_evidence: list[list[str]] = []

    def request_rollback(self, version_id, *, requested_by, reason):
        if self.fail_with is not None:
            raise self.fail_with
        self.requested.append((version_id, requested_by, reason))
        return "rbk-test"

    def approve_rollback(self, rollback_id, *, reviewed_by, evidence=None):
        if self.fail_with is not None:
            raise self.fail_with
        self.approved.append((rollback_id, reviewed_by))
        self.approved_evidence.append(list(evidence or []))
        return "gv-restored"


def _args(**kw) -> argparse.Namespace:
    base = dict(
        rsi_command=None, proposal_id=None, seed=0, session_id=None,
        force=False, reviewer=None, evidence=None, reason=None, store=None,
        version_id=None, rollback_id=None, requester=None,
    )
    base.update(kw)
    return argparse.Namespace(**base)


def _patch_service(monkeypatch, service) -> None:
    import agentnodes.interfaces.rsi_host as host

    monkeypatch.setattr(host, "build_proposal_service", lambda **kw: service)


class TestRollbackCliGuards:
    @pytest.mark.parametrize("fields", [
        {"version_id": "gv-1", "requester": "m"},
        {"version_id": "gv-1", "reason": "r"},
        {"requester": "m", "reason": "r"},
        {"version_id": "   ", "requester": "m", "reason": "r"},
        {"version_id": "gv-1", "requester": "m", "reason": "   "},
    ])
    def test_rollback_requires_all_fields(self, monkeypatch, capsys, fields):
        _patch_service(monkeypatch, _FakeService())
        rc = rsi_cmd._dispatch_rsi(_args(rsi_command="rollback", **fields))
        out = capsys.readouterr().out
        assert rc == 2
        assert "usage: agentnodes rsi rollback" in out

    def test_rollback_blank_requester_is_usage_error(self, monkeypatch, capsys):
        _patch_service(monkeypatch, _FakeService())
        rc = rsi_cmd._dispatch_rsi(_args(
            rsi_command="rollback", version_id="gv-1",
            requester="   ", reason="r",
        ))
        assert rc == 2
        assert "requester" in capsys.readouterr().out

    def test_rollback_service_failure_returns_1(self, monkeypatch, capsys):
        service = _FakeService()
        service.fail_with = ValueError("target not on chain")
        _patch_service(monkeypatch, service)

        rc = rsi_cmd._dispatch_rsi(_args(
            rsi_command="rollback", version_id="gv-1",
            requester="m", reason="r",
        ))

        out = capsys.readouterr().out
        assert rc == 1
        assert "rsi rollback failed: target not on chain" in out

    def test_rollback_approve_requires_id_and_reviewer(self, monkeypatch, capsys):
        _patch_service(monkeypatch, _FakeService())

        rc = rsi_cmd._dispatch_rsi(_args(
            rsi_command="rollback-approve", reviewer="m",
        ))
        assert rc == 2
        assert "rollback_id" in capsys.readouterr().out

        rc = rsi_cmd._dispatch_rsi(_args(
            rsi_command="rollback-approve", rollback_id="rbk-test",
            reviewer="   ",
        ))
        assert rc == 2
        assert "reviewer" in capsys.readouterr().out

    def test_rollback_approve_service_failure_returns_1(
        self, monkeypatch, capsys
    ):
        service = _FakeService()
        service.fail_with = KeyError("unknown rollback request")
        _patch_service(monkeypatch, service)

        rc = rsi_cmd._dispatch_rsi(_args(
            rsi_command="rollback-approve", rollback_id="rbk-test",
            reviewer="m",
        ))

        out = capsys.readouterr().out
        assert rc == 1
        assert "rsi rollback-approve failed" in out

    def test_rollback_trims_requester_before_service(self, monkeypatch, capsys):
        service = _FakeService()
        _patch_service(monkeypatch, service)

        rc = rsi_cmd._dispatch_rsi(_args(
            rsi_command="rollback", version_id="gv-1",
            requester="  maintainer  ", reason="r",
        ))

        assert rc == 0
        assert service.requested == [("gv-1", "maintainer", "r")]

    def test_rollback_approve_forwards_evidence(self, monkeypatch, capsys):
        service = _FakeService()
        _patch_service(monkeypatch, service)

        rc = rsi_cmd._dispatch_rsi(_args(
            rsi_command="rollback-approve", rollback_id="rbk-test",
            reviewer="m", evidence=["eval:1", "eval:2"],
        ))

        assert rc == 0
        assert service.approved_evidence == [["eval:1", "eval:2"]]

    def test_proposal_service_receives_store_override(
        self, monkeypatch, capsys
    ):
        captured: dict = {}

        def _build(**kwargs):
            captured.update(kwargs)
            return _FakeService()

        import agentnodes.interfaces.rsi_host as host

        monkeypatch.setattr(host, "build_proposal_service", _build)
        rc = rsi_cmd._dispatch_rsi(_args(
            rsi_command="rollback", version_id="gv-1",
            requester="m", reason="r", store="custom.jsonl",
        ))

        assert rc == 0
        assert captured == {"store_path": "custom.jsonl"}

    def test_unknown_subcommand_usage_lists_rollback(self, capsys):
        rc = rsi_cmd._dispatch_rsi(_args(rsi_command=None))
        out = capsys.readouterr().out
        assert rc == 0
        assert "rollback" in out
        assert "rollback-approve" in out


class TestRollbackCliParser:
    """参数注册：``--version-id`` / ``--rollback-id`` / ``--requester`` 可解析。"""

    def test_parser_accepts_rollback_flags(self):
        from agentnodes.interfaces.cli import _build_parser

        parser, _ = _build_parser()
        args = parser.parse_args([
            "rsi", "rollback",
            "--version-id", "gv-1",
            "--requester", "maintainer",
            "--reason", "bad rollout",
        ])
        assert args.rsi_command == "rollback"
        assert args.version_id == "gv-1"
        assert args.requester == "maintainer"
        assert args.reason == "bad rollout"

    def test_parser_accepts_rollback_approve_flags(self):
        from agentnodes.interfaces.cli import _build_parser

        parser, _ = _build_parser()
        args = parser.parse_args([
            "rsi", "rollback-approve",
            "--rollback-id", "rbk-1",
            "--reviewer", "maintainer",
            "--evidence", "eval:1",
        ])
        assert args.rsi_command == "rollback-approve"
        assert args.rollback_id == "rbk-1"
        assert args.reviewer == "maintainer"
        assert args.evidence == ["eval:1"]

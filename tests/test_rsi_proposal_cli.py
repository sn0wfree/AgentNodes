"""D7-2：``agentnodes rsi`` 审批子命令的薄命令契约。"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from agentnodes.interfaces.cli.commands import rsi as rsi_cmd
from agentnodes.kernel.evolution.genome_proposals import GenomeProposal, ProposalStatus


class _FakeService:
    def __init__(self):
        self.pending = [
            GenomeProposal(
                proposal_id="gpr-1",
                target_component="prompt",
                change={"researcher": {"text": "v2"}},
                status=ProposalStatus.PENDING_REVIEW,
                created_at="2026-12-06T00:00:00Z",
                validated_at="2026-12-06T00:01:00Z",
                validation_summary="metric 1.0 -> 1.0",
            )
        ]
        self.approved: list[tuple[str, str]] = []
        self.rejected: list[tuple[str, str]] = []

    def list_pending(self):
        return list(self.pending)

    def approve_by_id(self, pid, *, reviewed_by, evidence=None):
        self.approved.append((pid, reviewed_by))
        p = self.pending[0]
        return GenomeProposal(
            **{
                **p.__dict__,
                "status": ProposalStatus.APPROVED,
                "reviewed_by": reviewed_by,
                "approved_at": "2026-12-06T00:02:00Z",
            }
        )

    def activate_by_id(self, pid):
        return "gv-test"

    def reject_by_id(self, pid, *, reason, reviewed_by=None):
        self.rejected.append((pid, reason))
        p = self.pending[0]
        return GenomeProposal(
            **{
                **p.__dict__,
                "status": ProposalStatus.REJECTED,
                "rejection_reason": reason,
            }
        )


def _args(**kw):
    base = dict(
        rsi_command=None, proposal_id=None, seed=0, session_id=None,
        force=False, reviewer=None, evidence=None, reason=None, store=None,
    )
    base.update(kw)
    return argparse.Namespace(**base)


def _patch_service(monkeypatch, service):
    import agentnodes.interfaces.rsi_host as host

    monkeypatch.setattr(host, "build_proposal_service", lambda **kw: service)


def test_pending_prints_ids(monkeypatch, capsys):
    service = _FakeService()
    _patch_service(monkeypatch, service)
    rc = rsi_cmd._dispatch_rsi(_args(rsi_command="pending"))
    out = json.loads(capsys.readouterr().out)
    assert rc == 0
    assert [p["proposal_id"] for p in out] == ["gpr-1"]
    assert out[0]["status"] == "pending_review"


def test_approve_requires_reviewer(monkeypatch, capsys):
    _patch_service(monkeypatch, _FakeService())
    rc = rsi_cmd._dispatch_rsi(_args(rsi_command="approve", proposal_id="gpr-1"))
    assert rc == 2
    assert "reviewer" in capsys.readouterr().out


def test_approve_calls_service(monkeypatch, capsys):
    service = _FakeService()
    _patch_service(monkeypatch, service)
    rc = rsi_cmd._dispatch_rsi(_args(
        rsi_command="approve", proposal_id="gpr-1",
        reviewer="maintainer", evidence=["eval:1"],
    ))
    out = json.loads(capsys.readouterr().out)
    assert rc == 0
    assert service.approved == [("gpr-1", "maintainer")]
    assert out["status"] == "approved"
    assert out["reviewed_by"] == "maintainer"


def test_activate_prints_version(monkeypatch, capsys):
    _patch_service(monkeypatch, _FakeService())
    rc = rsi_cmd._dispatch_rsi(_args(rsi_command="activate", proposal_id="gpr-1"))
    out = json.loads(capsys.readouterr().out)
    assert rc == 0
    assert out == {"proposal_id": "gpr-1", "version_id": "gv-test"}


def test_reject_requires_reason(monkeypatch, capsys):
    _patch_service(monkeypatch, _FakeService())
    rc = rsi_cmd._dispatch_rsi(_args(rsi_command="reject", proposal_id="gpr-1"))
    assert rc == 2
    assert "reason" in capsys.readouterr().out


def test_reject_calls_service(monkeypatch, capsys):
    service = _FakeService()
    _patch_service(monkeypatch, service)
    rc = rsi_cmd._dispatch_rsi(_args(
        rsi_command="reject", proposal_id="gpr-1", reason="not useful",
        reviewer="maintainer",
    ))
    out = json.loads(capsys.readouterr().out)
    assert rc == 0
    assert service.rejected == [("gpr-1", "not useful")]
    assert out["status"] == "rejected"

"""``agentnodes rsi rollback`` / ``rollback-approve`` 的薄命令契约。

**与提案审批同纪律**：回滚请求只登记不执行；执行必须有 ``--reviewer``。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from agentnodes.interfaces.cli.commands import rsi as rsi_cmd


class _FakeService:
    def __init__(self):
        self.requested: list[tuple[str, str, str]] = []
        self.approved: list[tuple[str, str]] = []

    def request_rollback(self, version_id, *, requested_by, reason):
        self.requested.append((version_id, requested_by, reason))
        return "rbk-test"

    def approve_rollback(self, rollback_id, *, reviewed_by, evidence=None):
        self.approved.append((rollback_id, reviewed_by))
        return "gv-restored"


def _args(**kw):
    base = dict(
        rsi_command=None, proposal_id=None, seed=0, session_id=None,
        force=False, reviewer=None, evidence=None, reason=None, store=None,
        version_id=None, rollback_id=None, requester=None,
    )
    base.update(kw)
    return argparse.Namespace(**base)


def _patch_service(monkeypatch, service):
    import agentnodes.interfaces.rsi_host as host

    monkeypatch.setattr(host, "build_proposal_service", lambda **kw: service)


def test_rollback_requires_version_requester_reason(monkeypatch, capsys):
    _patch_service(monkeypatch, _FakeService())
    rc = rsi_cmd._dispatch_rsi(_args(rsi_command="rollback"))
    assert rc == 2
    assert "version_id" in capsys.readouterr().out


def test_rollback_registers_request_only(monkeypatch, capsys):
    service = _FakeService()
    _patch_service(monkeypatch, service)
    rc = rsi_cmd._dispatch_rsi(_args(
        rsi_command="rollback", version_id="gv-target",
        requester="maintainer", reason="bad rollout",
    ))
    out = json.loads(capsys.readouterr().out)
    assert rc == 0
    assert service.requested == [("gv-target", "maintainer", "bad rollout")]
    assert out == {"rollback_id": "rbk-test", "version_id": "gv-target",
                  "status": "pending"}


def test_rollback_approve_requires_reviewer(monkeypatch, capsys):
    _patch_service(monkeypatch, _FakeService())
    rc = rsi_cmd._dispatch_rsi(_args(
        rsi_command="rollback-approve", rollback_id="rbk-test",
    ))
    assert rc == 2
    assert "reviewer" in capsys.readouterr().out


def test_rollback_approve_executes(monkeypatch, capsys):
    service = _FakeService()
    _patch_service(monkeypatch, service)
    rc = rsi_cmd._dispatch_rsi(_args(
        rsi_command="rollback-approve", rollback_id="rbk-test",
        reviewer="maintainer", evidence=["eval:1"],
    ))
    out = json.loads(capsys.readouterr().out)
    assert rc == 0
    assert service.approved == [("rbk-test", "maintainer")]
    assert out == {"rollback_id": "rbk-test", "version_id": "gv-restored"}

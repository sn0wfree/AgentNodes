"""阶段 5 批③ 归并审阅（路线 A）：私有 loop 等闸 + HTTP respond 唤醒。

本文件的第一个用例是批③ 的**准入门槛**（设计 §3.6 / §5.3）：``task.execute`` 是同步
工具，归并只能在工具内用 ``_run_coro_in_sync`` 跑「审阅闸」——于是审批 future 活在
**一个私有事件循环**上，而 ``respond`` 来自 uvicorn 主循环。这条链路要么被打通，
要么整批退回路线 B（归并延后到父 loop 收尾）。所以这里用真 app + 真路由 +
真 ``PermissionGateway``，只把工作区与会话库指到 tmp：不 mock 审批、不 mock HTTP。
"""
from __future__ import annotations

import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import pytest
from fastapi.testclient import TestClient

from agentnodes.kernel.agent.builtin_tools.subagent_tool import SubAgentTool
from agentnodes.kernel.agent.changeset.gate import request_review, review_request_id
from agentnodes.kernel.agent.changeset.model import (
    FILE_PENDING,
    SET_PENDING_REVIEW,
    ChangeSet,
    FileChange,
    new_set_id,
    workspace_fingerprint,
)
from agentnodes.kernel.agent.changeset.store import ChangeSetStore
from agentnodes.kernel.agent.runtime.sync_bridge import _run_coro_in_sync
from agentnodes.kernel.agent.tools.core import ToolContext
from agentnodes.kernel.permission.approvals import PermissionGateway
from agentnodes.kernel.permission.schema import PermissionAction, PermissionResponse


@pytest.fixture
def env(tmp_path, monkeypatch):
    """真 app + 登录态 + tmp 工作区（路由与变更集库都指到 tmp）。"""
    from agentnodes.interfaces.api.app import create_app
    from agentnodes.interfaces.api.auth_tokens import create_token
    from agentnodes.interfaces.api.routers import changeset as router_mod

    workspace = tmp_path / "ws"
    workspace.mkdir()
    (workspace / "a.txt").write_text("a0\n", encoding="utf-8")
    (workspace / "b.txt").write_text("b0\n", encoding="utf-8")
    monkeypatch.setattr(router_mod, "_workspace", lambda: workspace)
    monkeypatch.setenv("AGENTNODES_SESSION_DB", str(tmp_path / "session.db"))

    app = create_app(workspace_path=workspace)
    client = TestClient(app)
    client.headers.update({"Authorization": f"Bearer {create_token('tester')}"})
    session_id = client.post("/api/chat/session", json={"title": "merge"}).json()["id"]
    return {
        "client": client,
        "ws": workspace,
        "sid": session_id,
        "store": ChangeSetStore(workspace),
    }


def _two_file_set(env) -> ChangeSet:
    """两个文件的待审变更集（归并的最小多文件形态）。"""
    change_set = ChangeSet(
        set_id=new_set_id(),
        workspace_id=workspace_fingerprint(env["ws"]),
        source="worktree_merge",
        status=SET_PENDING_REVIEW,
        created_at=time.time(),
        changes=(
            FileChange(path="a.txt", op="update", status=FILE_PENDING),
            FileChange(path="b.txt", op="update", status=FILE_PENDING),
        ),
        session_id=env["sid"],
    )
    env["store"].create(change_set)
    return change_set


def _install_gateway(monkeypatch, *, timeout_s: float = 5.0) -> PermissionGateway:
    """把短超时网关装进进程缓存：路由与工具用**同一个**实例。"""
    from agentnodes.interfaces.api import composition

    gateway = PermissionGateway(timeout_s=timeout_s)
    monkeypatch.setitem(composition._permission_gateway_cache, "default", gateway)
    return gateway


def test_private_loop_review_is_woken_by_http_respond(env, monkeypatch):
    """★ 准入门槛：工具线程里 ``_run_coro_in_sync(request_review)`` 等闸，
    HTTP ``POST /api/chat/changeset/{id}/respond`` 能唤醒它（不超时、不卡死）。"""
    gateway = _install_gateway(monkeypatch, timeout_s=5.0)
    change_set = _two_file_set(env)
    ctx = ToolContext(
        workspace=env["ws"],
        session_id=env["sid"],
        tool_call_id="call-merge",
        permission_gateway=gateway,
    )

    box: dict[str, object] = {}

    def _worker() -> None:
        box["result"] = _run_coro_in_sync(request_review(ctx, change_set))

    worker = threading.Thread(target=_worker, daemon=True, name="merge-review")
    worker.start()

    review_id = review_request_id(change_set.set_id)
    deadline = time.time() + 5.0
    while gateway.owner_session_of(review_id) is None and time.time() < deadline:
        time.sleep(0.01)
    assert gateway.owner_session_of(review_id) == env["sid"], "审阅请求没有挂到网关"

    started = time.time()
    response = env["client"].post(
        f"/api/chat/changeset/{change_set.set_id}/respond",
        json={"decisions": [
            {"path": "a.txt", "action": "approve"},
            {"path": "b.txt", "action": "reject"},
        ]},
    )
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "ok"  # ok = 命中挂着的 future（expired 才算失败）

    worker.join(5.0)
    assert not worker.is_alive(), "私有 loop 没有被唤醒（HTTP respond 未打通）"
    approved, error = box["result"]
    assert error is None
    assert approved == frozenset({"a.txt"}), approved
    assert time.time() - started < 5.0



# ── 工具侧接线：_finish_lease（归并入口）与回执字段 ──────────────────


def _git(cwd, *args) -> None:
    subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, text=True,
                   check=True)


@pytest.fixture
def lease_env(tmp_path):
    """真实 git 仓库 + 一支 lease（子 agent 的工作区）。"""
    from agentnodes.kernel.agent.worktree import WorktreeCoordinator

    repo = tmp_path / "ws"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "t@t")
    _git(repo, "config", "user.name", "t")
    (repo / ".gitignore").write_text(".agentnodes/\n", encoding="utf-8")
    (repo / "a.txt").write_text("a0\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "init")
    coordinator = WorktreeCoordinator(repo)
    lease = coordinator.acquire(session_id="s1", tool_call_id="tc1")
    return SimpleNamespace(
        repo=repo, coordinator=coordinator, lease=lease,
        path=Path(lease.path),
    )


class _ApproveGateway:
    """立即回逐文件裁决的审批替身（不真等）。"""

    def __init__(self, decisions: dict[str, str] | None = None) -> None:
        self.decisions = decisions

    async def request(self, *, tool_call_id, tool_name, args, decision):
        paths = [item["path"] for item in args.get("files", [])]
        decisions = self.decisions if self.decisions is not None else {
            path: "approve" for path in paths
        }
        return PermissionResponse(
            action=PermissionAction.ALLOW,
            extra={"decisions": decisions},
            reason="test",
        )


def _tool_ctx(repo: Path, gateway=None) -> tuple[ToolContext, list[tuple[str, dict]]]:
    events: list[tuple[str, dict]] = []
    ctx = ToolContext(
        workspace=repo,
        session_id="s1",
        tool_call_id="call-merge",
        message_id="m1",
        permission_gateway=gateway,
        emit_event=lambda kind, data: events.append((kind, data)),
    )
    return ctx, events


def _child_result(*, success: bool = True, error: str | None = None):
    return SimpleNamespace(
        success=success, error=error, output="done", summary="", metrics={},
    )


class TestFinishLease:
    """``SubAgentTool._finish_lease``：四条路径的 lease 处置 + 归并。"""

    def test_success_with_changes_merges_and_removes_lease(self, lease_env):
        tool = SubAgentTool()
        lease_env.path.joinpath("a.txt").write_text(
            "a1\n", encoding="utf-8", newline="",
        )
        ctx, events = _tool_ctx(lease_env.repo, _ApproveGateway())

        changed, merge = tool._finish_lease(
            ctx=ctx, coordinator=lease_env.coordinator, lease=lease_env.lease,
            failure=None, result=_child_result(),
        )

        assert changed == ["a.txt"]
        assert merge is not None and merge.status == "merged", merge
        assert (lease_env.repo / "a.txt").read_text(encoding="utf-8") == "a1\n"
        record = lease_env.coordinator.record(lease_env.lease.lease_id)
        assert record.status == "removed"
        assert not lease_env.path.exists()
        assert [kind for kind, _ in events] == ["change_set", "change_set_decided"]

    def test_success_without_changes_removes_lease(self, lease_env):
        tool = SubAgentTool()
        ctx, events = _tool_ctx(lease_env.repo)

        changed, merge = tool._finish_lease(
            ctx=ctx, coordinator=lease_env.coordinator, lease=lease_env.lease,
            failure=None, result=_child_result(),
        )

        assert (changed, merge) == ([], None)
        assert events == []  # 零改动不弹审阅闸
        record = lease_env.coordinator.record(lease_env.lease.lease_id)
        assert record.status == "removed"

    def test_child_failure_retains_lease(self, lease_env):
        tool = SubAgentTool()
        ctx, _events = _tool_ctx(lease_env.repo)

        _changed, merge = tool._finish_lease(
            ctx=ctx, coordinator=lease_env.coordinator, lease=lease_env.lease,
            failure=RuntimeError("boom"), result=None,
        )

        assert merge is None
        record = lease_env.coordinator.record(lease_env.lease.lease_id)
        assert record.status == "failed"
        assert lease_env.path.exists(), "失败保留现场（TTL 24h）"


class TestLeaseReceipt:
    """tool_result 回执字段：模型据此判断「改动是否已落主工作区」。"""

    def _lease(self, lease_env):
        return lease_env.lease


    def test_receipt_reports_merged_paths(self, lease_env):
        from agentnodes.kernel.agent.worktree.merge import MergeOutcome

        payload: dict = {}
        SubAgentTool._attach_lease_receipt(
            payload=payload, isolation="worktree", lease=self._lease(lease_env),
            changed_files=["a.txt"],
            merge=MergeOutcome(
                status="merged", merged=("a.txt",), change_set_id="cs1",
                lease_id=lease_env.lease.lease_id,
            ),
        )
        assert payload["merged"] == ["a.txt"]
        assert payload["merge_status"] == "merged"
        assert payload["lease_retained"] is False
        assert payload["change_set_id"] == "cs1"
        assert "reason" not in payload

    def test_receipt_flags_conflict_and_retention(self, lease_env):
        from agentnodes.kernel.agent.worktree.merge import MergeOutcome

        payload: dict = {}
        SubAgentTool._attach_lease_receipt(
            payload=payload, isolation="worktree", lease=self._lease(lease_env),
            changed_files=["a.txt", "b.txt"],
            merge=MergeOutcome(
                status="conflict", merged=("b.txt",),
                conflicts=({"path": "a.txt", "reason": "modified_in_home",
                            "base": "b", "ours": "o", "theirs": "t"},),
                lease_id=lease_env.lease.lease_id, lease_retained=True,
                error="merge_conflict",
            ),
        )
        assert payload["merged"] == ["b.txt"]
        assert payload["conflicts"][0]["path"] == "a.txt"
        assert payload["lease_retained"] is True
        assert payload["reason"] == "merge_conflict"

    def test_receipt_is_noop_without_lease(self, lease_env):
        payload: dict = {}
        SubAgentTool._attach_lease_receipt(
            payload=payload, isolation="none", lease=None,
            changed_files=[], merge=None,
        )
        assert payload == {}

"""G7 审阅闸：工具内阻塞等审批 + 逐文件裁决（Q3 / Q2 连带语义）。

覆盖的硬约束：

1. 只批准部分文件时，**必须传完整批准集合**；无逐文件裁决（通用 ALLOW）⇒ 零落盘；
2. 被拒文件不落盘，其余作为**一组原子**落盘；
3. 超时 / 整体拒绝 ⇒ 零落盘（fail-closed），不是异常；
4. **同步路径**（无异步等待通道）需要审阅时一律拒绝；
5. 审阅期间文件被改动 ⇒ 整批放弃（不静默用旧快照覆盖新内容）；
6. 事件顺序：``change_set``（落盘前）→ ``change_set_decided``（终态）。
"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import pytest

from agentnodes.kernel.agent.builtin_tools.file_tools import EditFileTool
from agentnodes.kernel.agent.changeset.model import (
    FILE_APPLIED,
    FILE_REJECTED,
    SET_PARTIAL,
    SET_REJECTED,
)
from agentnodes.kernel.agent.changeset.store import ChangeSetStore
from agentnodes.kernel.agent.tools.core import ToolContext
from agentnodes.kernel.permission.schema import (
    PermissionAction,
    PermissionResponse,
)


class FakeGateway:
    """模拟 ``PermissionGateway``：记录请求、按预置裁决立即 resolve。"""

    def __init__(
        self, *, decisions=None, action=None, before_reply=None, boom=None
    ) -> None:
        self.decisions = decisions
        self.action = action or (
            PermissionAction.ALLOW if decisions and any(
                value == "approve" for value in decisions.values()
            ) else PermissionAction.DENY
        )
        self.before_reply = before_reply
        self.boom = boom
        self.calls: list[dict] = []

    async def request(self, *, tool_call_id, tool_name, args, decision):
        self.calls.append({
            "tool_call_id": tool_call_id,
            "tool_name": tool_name,
            "args": args,
            "decision": decision,
        })
        if self.boom is not None:
            raise self.boom
        if self.before_reply is not None:
            self.before_reply()
        extra = {"decisions": self.decisions} if self.decisions is not None else {}
        return PermissionResponse(action=self.action, extra=extra)


PATCH_TWO = (
    "*** Begin Patch\n"
    "*** Update File: a.txt\n@@\n-a0\n+a1\n"
    "*** Update File: b.txt\n@@\n-b0\n+b1\n"
    "*** End Patch"
)


@pytest.fixture
def env(tmp_path):
    workspace = tmp_path / "ws"
    workspace.mkdir()
    (workspace / "a.txt").write_text("a0\n", encoding="utf-8")
    (workspace / "b.txt").write_text("b0\n", encoding="utf-8")
    events: list[tuple[str, dict]] = []
    ctx = ToolContext(
        workspace=workspace,
        session_id="s1",
        tool_call_id="call-1",
        message_id="m1",
        emit_event=lambda kind, data: events.append((kind, data)),
    )
    return {
        "ws": workspace,
        "ctx": ctx,
        "tool": EditFileTool(),
        "events": events,
    }


def _review(env, patch: str = PATCH_TWO) -> None:
    """跑异步前钩子（真浏览器/真 chat 里由 ``ainvoke`` 走这一步）。"""
    asyncio.run(env["tool"].apre_execute({"patch": patch}, env["ctx"]))


def _payload(out: str) -> dict:
    return json.loads(out)


def _read(env, name: str) -> str:
    return (env["ws"] / name).read_text(encoding="utf-8")


class TestPartialApproval:
    def test_only_approved_files_are_written(self, env):
        env["ctx"].permission_gateway = FakeGateway(
            decisions={"a.txt": "approve", "b.txt": "reject"}
        )
        _review(env)
        data = _payload(env["tool"].execute(env["ctx"], patch=PATCH_TWO))

        assert data["status"] == "ok"
        assert data["applied"] == ["a.txt"]
        assert data["rejected"] == ["b.txt"]
        assert data["change_set_status"] == SET_PARTIAL
        assert _read(env, "a.txt") == "a1\n"
        assert _read(env, "b.txt") == "b0\n"

        stored = ChangeSetStore(env["ws"]).get(data["change_set_id"])
        assert stored.status == SET_PARTIAL
        assert stored.file("a.txt").status == FILE_APPLIED
        assert stored.file("b.txt").status == FILE_REJECTED

    def test_complete_set_is_passed_to_the_writer(self, env, monkeypatch):
        """接缝约束：审阅后传给落盘段的是**完整**集合，不是 None。"""
        from agentnodes.kernel.agent.builtin_tools import file_tools

        seen: dict = {}
        real = file_tools._write_patch_atomic

        def spy(*args, **kwargs):
            seen["approved"] = args[6]
            return real(*args, **kwargs)

        monkeypatch.setattr(file_tools, "_write_patch_atomic", spy)
        env["ctx"].permission_gateway = FakeGateway(
            decisions={"a.txt": "approve", "b.txt": "reject"}
        )
        _review(env)
        env["tool"].execute(env["ctx"], patch=PATCH_TWO)

        assert seen["approved"] == frozenset({"a.txt"})

    def test_all_rejected_writes_nothing(self, env):
        env["ctx"].permission_gateway = FakeGateway(
            decisions={"a.txt": "reject", "b.txt": "reject"}
        )
        _review(env)
        data = _payload(env["tool"].execute(env["ctx"], patch=PATCH_TWO))

        assert data["status"] == "error"
        assert "no files were approved" in data["error"]
        assert _read(env, "a.txt") == "a0\n"
        assert _read(env, "b.txt") == "b0\n"
        stored = ChangeSetStore(env["ws"]).get(data["change_set_id"])
        assert stored.status == SET_REJECTED

    def test_plain_allow_without_per_file_decisions_writes_nothing(self, env):
        """通用模态的「允许一次」不送逐文件裁决 ⇒ **不能**推定逐文件批准。

        复核缺陷 ②：旧口径把「无裁决 + ALLOW」折算成全批准，于是从
        ``PermissionRequestDialog``（任何 ``permission_request`` 都会弹它）点一下
        就绕过了逐文件审阅。该对话框的 allow 只表达「放行这个工具调用」，既无
        逐文件裁决也无 diff 上下文 ⇒ 一律 fail-closed（零落盘）。
        """
        env["ctx"].permission_gateway = FakeGateway(
            decisions=None, action=PermissionAction.ALLOW
        )
        _review(env)
        data = _payload(env["tool"].execute(env["ctx"], patch=PATCH_TWO))

        assert data["status"] == "error"
        assert "no files were approved" in data["error"]
        assert _read(env, "a.txt") == "a0\n"
        assert _read(env, "b.txt") == "b0\n"
        stored = ChangeSetStore(env["ws"]).get(data["change_set_id"])
        assert stored.status == SET_REJECTED

    def test_timeout_style_deny_writes_nothing(self, env):
        # 网关超时会把 future resolve 成 DENY（approvals.py 的既有语义）
        env["ctx"].permission_gateway = FakeGateway(
            decisions=None, action=PermissionAction.DENY
        )
        _review(env)
        data = _payload(env["tool"].execute(env["ctx"], patch=PATCH_TWO))
        assert data["status"] == "error"
        assert _read(env, "a.txt") == "a0\n"


class TestGateWiring:
    def test_review_request_uses_changeset_key_and_small_args(self, env):
        gateway = FakeGateway(decisions={"a.txt": "approve", "b.txt": "approve"})
        env["ctx"].permission_gateway = gateway
        _review(env)

        assert len(gateway.calls) == 1
        call = gateway.calls[0]
        assert call["tool_call_id"].startswith("changeset:")
        assert call["args"]["change_set_id"] == call["tool_call_id"].split(":", 1)[1]
        assert call["args"]["files"] == [
            {"path": "a.txt", "op": "update"},
            {"path": "b.txt", "op": "update"},
        ]
        assert "__session_id__" in call["args"]
        # diff 不进 args（大载荷走变更集 API），args 里没有 diff_text
        assert "diff_text" not in json.dumps(call["args"])

    def test_single_file_patch_skips_review(self, env):
        gateway = FakeGateway(decisions=None, action=PermissionAction.DENY)
        env["ctx"].permission_gateway = gateway
        patch = (
            "*** Begin Patch\n"
            "*** Update File: a.txt\n@@\n-a0\n+a1\n"
            "*** End Patch"
        )
        _review(env, patch)
        assert gateway.calls == []  # 单文件不做审阅（权限闸已覆盖）
        data = _payload(env["tool"].execute(env["ctx"], patch=patch))
        assert data["status"] == "ok"

    def test_review_channel_error_writes_nothing(self, env):
        env["ctx"].permission_gateway = FakeGateway(
            boom=RuntimeError("sse down")
        )
        _review(env)
        data = _payload(env["tool"].execute(env["ctx"], patch=PATCH_TWO))
        assert data["status"] == "error"
        assert "review" in data["error"]
        assert _read(env, "a.txt") == "a0\n"

    def test_file_changed_during_review_writes_nothing(self, env):
        def mutate():
            (env["ws"] / "a.txt").write_text("a0-edited\n", encoding="utf-8")

        env["ctx"].permission_gateway = FakeGateway(
            decisions={"a.txt": "approve", "b.txt": "approve"},
            before_reply=mutate,
        )
        _review(env)
        data = _payload(env["tool"].execute(env["ctx"], patch=PATCH_TWO))

        assert data["status"] == "error"
        assert "stale" in data["error"]
        assert _read(env, "a.txt") == "a0-edited\n"
        assert _read(env, "b.txt") == "b0\n"

    def test_events_are_emitted_in_order(self, env):
        env["ctx"].permission_gateway = FakeGateway(
            decisions={"a.txt": "approve", "b.txt": "reject"}
        )
        _review(env)
        env["tool"].execute(env["ctx"], patch=PATCH_TWO)

        kinds = [kind for kind, _ in env["events"]]
        # file_edit 仍逐文件发（既有通道，前端 FileEditBlock 继续可用）
        change_kinds = [k for k in kinds if k.startswith("change_set")]
        assert change_kinds == ["change_set", "change_set_decided"]
        assert change_kinds[0] == kinds[0], "变更集事件必须先于落盘可见"
        pending = env["events"][0][1]
        assert pending["status"] == "pending_review"
        assert [f["path"] for f in pending["files"]] == ["a.txt", "b.txt"]
        decided = env["events"][1][1]
        assert decided["status"] == SET_PARTIAL
        by_path = {item["path"]: item for item in decided["files"]}
        assert by_path["a.txt"]["status"] == FILE_APPLIED
        assert by_path["b.txt"]["status"] == FILE_REJECTED
        assert by_path["a.txt"]["diff_text"]
        assert decided["message_id"] == "m1"


class TestSyncFailClosed:
    def test_sync_path_refuses_when_review_required(self, env):
        """同步执行器无等待通道：需要审阅 ⇒ 拒绝，而不是静默全批准。"""
        env["ctx"].permission_gateway = FakeGateway(decisions=None)
        data = _payload(env["tool"].execute(env["ctx"], patch=PATCH_TWO))

        assert data["status"] == "error"
        assert "per-file review" in data["error"]
        assert _read(env, "a.txt") == "a0\n"
        assert _read(env, "b.txt") == "b0\n"
        assert not (env["ws"] / ".agentnodes" / "changesets" / "changesets.db").exists()

    def test_without_gateway_multi_file_patch_still_works(self, env):
        """没有审批通道（CLI / 单测直调）⇒ 行为与批次 ② 逐字一致。"""
        data = _payload(env["tool"].execute(env["ctx"], patch=PATCH_TWO))
        assert data["status"] == "ok"
        assert _read(env, "a.txt") == "a1\n"
        assert _read(env, "b.txt") == "b1\n"

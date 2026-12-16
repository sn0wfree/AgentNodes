"""变更集 L1 路由（G7）：列表 / 详情 / 逐文件裁决 / 回退。

锁定契约：

- 端点只做鉴权 + 字段翻译：模型与存储都在 L3，路由不重复实现回退语义；
- **归属校验**：变更集带 session_id 时必须是本人会话（404/403 与既有会话
  路由同语义）；
- ``respond`` 复用 ``PermissionGateway``，键是 ``changeset:<set_id>``，逐文件
  裁决走 ``extra["decisions"]``；没有挂在等待的审阅 ⇒ ``expired`` 不是错误；
- ``revert`` 逐文件独立（单文件冲突不挡其余），回退本身登记新变更集；
- 详情**不下发快照正文**（``to_dict`` 只给哈希/锚点/diff）。
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import pytest
from fastapi.testclient import TestClient

from agentnodes.kernel.agent.builtin_tools.file_tools import EditFileTool
from agentnodes.kernel.agent.changeset.model import (
    FILE_APPLIED,
    SET_APPLIED,
    ChangeSet,
    FileChange,
    new_set_id,
    workspace_fingerprint,
)
from agentnodes.kernel.agent.changeset.store import ChangeSetStore
from agentnodes.kernel.agent.tools.core import ToolContext
from agentnodes.kernel.permission.schema import PermissionAction

PATCH_TWO = (
    "*** Begin Patch\n"
    "*** Update File: a.txt\n@@\n-a0\n+a1\n"
    "*** Update File: b.txt\n@@\n-b0\n+b1\n"
    "*** End Patch"
)


class FakeGateway:
    """只实现路由用到的 ``respond``：记录键与载荷，按预置命中与否回话。"""

    def __init__(self, *, resolved: bool = True) -> None:
        self.resolved = resolved
        self.calls: list[tuple[str, object]] = []

    def respond(self, review_id: str, response: object) -> bool:
        self.calls.append((review_id, response))
        return self.resolved


@pytest.fixture
def ctx(tmp_path, monkeypatch):
    """app + 登录态 + 独立工作区（路由的 ``_workspace`` 指到 tmp）。"""
    from agentnodes.interfaces.api.app import create_app
    from agentnodes.interfaces.api.auth_tokens import create_token
    from agentnodes.interfaces.api.routers import changeset as router_mod

    workspace = tmp_path / "ws"
    workspace.mkdir()
    monkeypatch.setattr(router_mod, "_workspace", lambda: workspace)
    # 会话库必须**一并**隔离（2026-12-14 复核缺陷 ①）：conftest 的 session 级
    # autouse 把 ``AGENTNODES_WORKSPACE`` 指到共享的 ``session_workspace0``，
    # 所有 ``create_app()`` 因此共用一个 ``.agentnodes_session.db``；本模块每个
    # 用例都 ``POST /api/chat/session``，于是共享库里堆出十几条会话——同批其它
    # 用例（CLI TUI 探针）读到「有历史会话」就 push ``ResumeOrNewModal`` 并撞上
    # 其 Textual 8 导入缺陷 ⇒ 整棵树不再全绿。``AGENTNODES_SESSION_DB`` 在解析
    # 序里优先于 workspace，用它把本模块的会话库钉在 tmp 内，共享库保持空。
    monkeypatch.setenv("AGENTNODES_SESSION_DB", str(tmp_path / "session.db"))

    app = create_app(workspace_path=workspace)
    client = TestClient(app)
    client.headers.update({"Authorization": f"Bearer {create_token('tester')}"})
    session_id = client.post("/api/chat/session", json={"title": "cs"}).json()["id"]
    return {
        "client": client,
        "ws": workspace,
        "sid": session_id,
        "store": ChangeSetStore(workspace),
    }


def _tool_ctx(env, *, session_id=None) -> ToolContext:
    return ToolContext(
        workspace=env["ws"],
        session_id=session_id if session_id is not None else env["sid"],
        tool_call_id="call-1",
        message_id="m1",
        emit_event=lambda kind, data: None,
    )


def _seed_set(env, *, session_id=None, status=SET_APPLIED) -> ChangeSet:
    """直接落一个变更集（回退/裁决测试的夹具，不走工具）。"""
    change_set = ChangeSet(
        set_id=new_set_id(),
        workspace_id=workspace_fingerprint(env["ws"]),
        source="patch",
        status=status,
        created_at=time.time(),
        changes=(FileChange(path="a.txt", op="update", status=FILE_APPLIED),),
        session_id=session_id if session_id is not None else env["sid"],
    )
    env["store"].create(change_set)
    return change_set


class TestList:
    def test_filters_by_session(self, ctx):
        mine = _seed_set(ctx)
        _seed_set(ctx, session_id="other-session")

        res = ctx["client"].get(
            "/api/chat/changeset", params={"session_id": ctx["sid"]}
        )
        assert res.status_code == 200
        body = res.json()
        assert body["status"] == "ok"
        assert [item["set_id"] for item in body["items"]] == [mine.set_id]

    def test_requires_owned_session(self, ctx):
        """别人的 / 不存在的会话一律拒绝（IDOR）。"""
        _seed_set(ctx, session_id="someone-else")
        res = ctx["client"].get(
            "/api/chat/changeset", params={"session_id": "someone-else"}
        )
        assert res.status_code == 404


class TestDetail:
    def test_unknown_set_is_404(self, ctx):
        assert ctx["client"].get("/api/chat/changeset/nope").status_code == 404

    def test_detail_omits_snapshot_bodies(self, ctx):
        change_set = ChangeSet(
            set_id=new_set_id(),
            workspace_id=workspace_fingerprint(ctx["ws"]),
            source="patch",
            status=SET_APPLIED,
            created_at=time.time(),
            changes=(
                FileChange(
                    path="a.txt", op="update", status=FILE_APPLIED,
                    before_hash="b" * 40, after_hash="a" * 40,
                    before_content="secret-before",
                    after_content="secret-after",
                    diff_text="--- a\n+++ b\n",
                    backup_version_id="v1",
                ),
            ),
            session_id=ctx["sid"],
        )
        ctx["store"].create(change_set)

        body = ctx["client"].get(f"/api/chat/changeset/{change_set.set_id}").json()
        payload = body["change_set"]
        assert payload["set_id"] == change_set.set_id
        assert payload["source"] == "patch"
        file_row = payload["changes"][0]
        assert file_row["diff_text"].startswith("--- a")
        assert file_row["backup_version_id"] == "v1"
        assert "before_content" not in file_row
        assert "after_content" not in file_row

    def test_foreign_session_is_rejected(self, ctx):
        change_set = _seed_set(ctx, session_id="someone-else")
        assert ctx["client"].get(
            f"/api/chat/changeset/{change_set.set_id}"
        ).status_code == 404


class TestRespond:
    def _install(self, monkeypatch, gateway):
        from agentnodes.interfaces.api import composition

        monkeypatch.setattr(
            composition, "get_permission_gateway", lambda request=None: gateway
        )

    def test_partial_decisions_carry_full_map(self, ctx, monkeypatch):
        change_set = ChangeSet(
            set_id=new_set_id(),
            workspace_id=workspace_fingerprint(ctx["ws"]),
            source="patch",
            status="pending_review",
            created_at=time.time(),
            changes=(
                FileChange(path="a.txt", op="update"),
                FileChange(path="b.txt", op="update"),
            ),
            session_id=ctx["sid"],
        )
        ctx["store"].create(change_set)
        gateway = FakeGateway(resolved=True)
        self._install(monkeypatch, gateway)

        res = ctx["client"].post(
            f"/api/chat/changeset/{change_set.set_id}/respond",
            json={"decisions": [
                {"path": "a.txt", "action": "approve"},
                {"path": "b.txt", "action": "reject"},
            ]},
        )
        assert res.json() == {"status": "ok", "set_id": change_set.set_id}

        review_id, response = gateway.calls[0]
        assert review_id == f"changeset:{change_set.set_id}"
        assert response.action == PermissionAction.ALLOW
        assert response.extra["decisions"] == {"a.txt": "approve", "b.txt": "reject"}

    def test_all_rejected_is_deny(self, ctx, monkeypatch):
        change_set = _seed_set(ctx)
        gateway = FakeGateway()
        self._install(monkeypatch, gateway)

        ctx["client"].post(
            f"/api/chat/changeset/{change_set.set_id}/respond",
            json={"decisions": [{"path": "a.txt", "action": "reject"}]},
        )
        assert gateway.calls[0][1].action == PermissionAction.DENY

    def test_invalid_action_is_reported_not_raised(self, ctx, monkeypatch):
        change_set = _seed_set(ctx)
        self._install(monkeypatch, FakeGateway())

        body = ctx["client"].post(
            f"/api/chat/changeset/{change_set.set_id}/respond",
            json={"decisions": [{"path": "a.txt", "action": "maybe"}]},
        ).json()
        assert body["status"] == "invalid_action"
        assert body["path"] == "a.txt"

    def test_unknown_path_is_reported(self, ctx, monkeypatch):
        change_set = _seed_set(ctx)
        self._install(monkeypatch, FakeGateway())

        body = ctx["client"].post(
            f"/api/chat/changeset/{change_set.set_id}/respond",
            json={"decisions": [{"path": "ghost.txt", "action": "approve"}]},
        ).json()
        assert body["status"] == "unknown_path"

    def test_no_pending_review_is_expired(self, ctx, monkeypatch):
        """超时 / 已裁决 ⇒ ``expired``（前端以 SSE 终态为准，不当错误）。"""
        change_set = _seed_set(ctx)
        self._install(monkeypatch, FakeGateway(resolved=False))

        body = ctx["client"].post(
            f"/api/chat/changeset/{change_set.set_id}/respond",
            json={"decisions": [{"path": "a.txt", "action": "approve"}]},
        ).json()
        assert body["status"] == "expired"

    def test_empty_decisions_is_deny(self, ctx, monkeypatch):
        """空裁决按拒绝处理（不猜用户意图）。"""
        change_set = _seed_set(ctx)
        gateway = FakeGateway()
        self._install(monkeypatch, gateway)

        ctx["client"].post(
            f"/api/chat/changeset/{change_set.set_id}/respond", json={"decisions": []}
        )
        assert gateway.calls[0][1].action == PermissionAction.DENY
        assert gateway.calls[0][1].extra["decisions"] == {}


class TestRevert:
    def test_unknown_set_is_404(self, ctx):
        assert ctx["client"].post("/api/chat/changeset/nope/revert").status_code == 404

    def test_revert_restores_files_and_records_new_set(self, ctx):
        workspace = ctx["ws"]
        (workspace / "a.txt").write_text("a0\n", encoding="utf-8")
        (workspace / "b.txt").write_text("b0\n", encoding="utf-8")
        out = EditFileTool().execute(_tool_ctx(ctx), patch=PATCH_TWO)
        assert "\"status\": \"ok\"" in out
        assert (workspace / "a.txt").read_text(encoding="utf-8") == "a1\n"

        listed = ctx["client"].get(
            "/api/chat/changeset", params={"session_id": ctx["sid"]}
        ).json()["items"]
        set_id = next(item["set_id"] for item in listed if item["source"] == "patch")

        body = ctx["client"].post(f"/api/chat/changeset/{set_id}/revert").json()
        result = body["result"]
        assert result["status"] == SET_APPLIED
        assert sorted(result["reverted"]) == ["a.txt", "b.txt"]
        assert result["conflicts"] == []
        assert (workspace / "a.txt").read_text(encoding="utf-8") == "a0\n"
        assert (workspace / "b.txt").read_text(encoding="utf-8") == "b0\n"

        restore_sets = [
            item for item in ctx["client"].get(
                "/api/chat/changeset", params={"session_id": ctx["sid"]}
            ).json()["items"]
            if item["source"] == "restore"
        ]
        assert [item["set_id"] for item in restore_sets] == [result["change_set_id"]]

    def test_modified_file_conflicts_without_force(self, ctx):
        workspace = ctx["ws"]
        (workspace / "a.txt").write_text("a0\n", encoding="utf-8")
        (workspace / "b.txt").write_text("b0\n", encoding="utf-8")
        EditFileTool().execute(_tool_ctx(ctx), patch=PATCH_TWO)
        set_id = next(
            item["set_id"] for item in ctx["client"].get(
                "/api/chat/changeset", params={"session_id": ctx["sid"]}
            ).json()["items"]
            if item["source"] == "patch"
        )

        (workspace / "a.txt").write_text("a0\nhand-edited\n", encoding="utf-8")
        body = ctx["client"].post(f"/api/chat/changeset/{set_id}/revert").json()
        result = body["result"]
        assert [item["path"] for item in result["conflicts"]] == ["a.txt"]
        assert result["reverted"] == ["b.txt"]
        assert (workspace / "a.txt").read_text(encoding="utf-8") == "a0\nhand-edited\n"

    def test_force_overrides_conflict(self, ctx):
        workspace = ctx["ws"]
        (workspace / "a.txt").write_text("a0\n", encoding="utf-8")
        (workspace / "b.txt").write_text("b0\n", encoding="utf-8")
        EditFileTool().execute(_tool_ctx(ctx), patch=PATCH_TWO)
        set_id = next(
            item["set_id"] for item in ctx["client"].get(
                "/api/chat/changeset", params={"session_id": ctx["sid"]}
            ).json()["items"]
            if item["source"] == "patch"
        )
        (workspace / "a.txt").write_text("hand-edited\n", encoding="utf-8")

        result = ctx["client"].post(
            f"/api/chat/changeset/{set_id}/revert", json={"force": True}
        ).json()["result"]
        assert result["conflicts"] == []
        assert (workspace / "a.txt").read_text(encoding="utf-8") == "a0\n"

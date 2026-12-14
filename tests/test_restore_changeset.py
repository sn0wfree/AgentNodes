"""回退的变更集口径（G7）：``restore_file`` 自身可审阅、可再回退。

锁定契约：

- ``restore_file`` 成功后必须登记 ``source="restore"`` 的变更集，``backup_version_id``
  指向**回退前**那份快照 ⇒ 变更集与版本链双向可查；
- 簿记失败不影响已生效的回退；没回退成功则**不登记**（不留「已回退」假账）；
- ``revert_change_set`` 以版本链为准（``backup_version_id`` 取内容，缺则用快照副本兜底）；
  当前内容 != ``after_hash`` ⇒ 冲突（除非 force）；
- ``op="add"`` 的变更回退 = 删文件；文件已消失 ⇒ ``file_missing``（除非 force）；
- 回退逐文件独立：单文件冲突不挡其余（状态 partial）；回退自身再登记一个新变更集。
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import pytest

from agentnodes.kernel.agent.builtin_tools import edit_backups
from agentnodes.kernel.agent.builtin_tools.file_tools import EditFileTool, WriteFileTool
from agentnodes.kernel.agent.builtin_tools.restore_tools import RestoreFileTool
from agentnodes.kernel.agent.changeset.model import (
    FILE_APPLIED,
    SET_APPLIED,
    SET_PARTIAL,
    SET_REJECTED,
    ChangeSet,
    FileChange,
    new_set_id,
    workspace_fingerprint,
)
from agentnodes.kernel.agent.changeset.revert import (
    CONFLICT_MISSING,
    CONFLICT_MODIFIED,
    revert_change_set,
)
from agentnodes.kernel.agent.changeset.store import ChangeSetStore
from agentnodes.kernel.agent.tools.core import ToolContext

PATCH_ADD = (
    "*** Begin Patch\n"
    "*** Add File: fresh.txt\n"
    "+hello\n"
    "*** End Patch"
)
PATCH_DELETE = (
    "*** Begin Patch\n"
    "*** Delete File: gone.txt\n"
    "*** End Patch"
)
PATCH_TWO = (
    "*** Begin Patch\n"
    "*** Update File: a.txt\n@@\n-a0\n+a1\n"
    "*** Update File: b.txt\n@@\n-b0\n+b1\n"
    "*** End Patch"
)


@pytest.fixture
def env(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    events: list[tuple[str, dict]] = []
    ctx = ToolContext(
        workspace=ws,
        session_id="s1",
        tool_call_id="call-1",
        message_id="m1",
        emit_event=lambda kind, data: events.append((kind, data)),
    )
    return {
        "ws": ws,
        "ctx": ctx,
        "events": events,
        "store": ChangeSetStore(ws),
    }


def _write(env, path: str, content: str) -> str:
    return WriteFileTool().execute(env["ctx"], path=path, content=content)


def _restore(env, **kw) -> dict:
    return json.loads(RestoreFileTool().execute(env["ctx"], **kw))


def _payload(out: str) -> dict:
    return json.loads(out)


def _read(env, name: str) -> str:
    return (env["ws"] / name).read_text(encoding="utf-8")


class TestRestoreRegistersChangeSet:
    def test_change_set_anchors_the_pre_restore_snapshot(self, env):
        (env["ws"] / "a.txt").write_text("v1\n", encoding="utf-8")
        _write(env, "a.txt", "v2\n")

        data = _restore(env, path="a.txt")
        assert data["status"] == "ok"
        assert _read(env, "a.txt") == "v1\n"

        change_set = env["store"].get(data["change_set_id"])
        assert change_set is not None
        assert change_set.source == "restore"
        assert change_set.status == SET_APPLIED
        assert change_set.session_id == "s1"
        change = change_set.file("a.txt")
        assert change.status == FILE_APPLIED
        assert change.op == "update"
        assert change.before_hash == edit_backups.sha1_text("v2\n")
        assert change.after_hash == edit_backups.sha1_text("v1\n")

        versions = edit_backups.list_versions(env["ws"], "a.txt")
        anchor = next(
            v for v in versions if v.get("version_id") == change.backup_version_id
        )
        assert edit_backups.read_version_content(env["ws"], anchor) == "v2\n"

    def test_emits_decided_event_only(self, env):
        (env["ws"] / "a.txt").write_text("v1\n", encoding="utf-8")
        _write(env, "a.txt", "v2\n")
        env["events"].clear()

        data = _restore(env, path="a.txt")
        kinds = [kind for kind, _ in env["events"]]
        assert "change_set" not in kinds
        assert "file_edit" in kinds
        payload = next(
            body for kind, body in env["events"] if kind == "change_set_decided"
        )
        assert payload["set_id"] == data["change_set_id"]
        assert payload["source"] == "restore"

    def test_no_version_means_no_change_set(self, env):
        (env["ws"] / "a.txt").write_text("v1\n", encoding="utf-8")
        data = _restore(env, path="a.txt")
        assert data["status"] == "error"
        assert env["store"].list_recent() == []


class TestRevertRestore:
    def test_revert_restores_the_post_edit_content(self, env):
        (env["ws"] / "a.txt").write_text("v1\n", encoding="utf-8")
        _write(env, "a.txt", "v2\n")
        data = _restore(env, path="a.txt")

        outcome = revert_change_set(env["ws"], data["change_set_id"])
        assert outcome.status == SET_APPLIED
        assert outcome.reverted == ("a.txt",)
        assert outcome.conflicts == ()
        assert _read(env, "a.txt") == "v2\n"

        recorded = env["store"].get(outcome.change_set_id)
        assert recorded is not None
        assert recorded.source == "restore"
        file_row = recorded.file("a.txt")
        assert file_row.after_hash == edit_backups.sha1_text("v2\n")
        assert file_row.backup_version_id

    def test_conflict_when_file_changed_after_restore(self, env):
        (env["ws"] / "a.txt").write_text("v1\n", encoding="utf-8")
        _write(env, "a.txt", "v2\n")
        data = _restore(env, path="a.txt")
        (env["ws"] / "a.txt").write_text("v1\nhand\n", encoding="utf-8")

        outcome = revert_change_set(env["ws"], data["change_set_id"])
        assert outcome.status == SET_REJECTED
        assert outcome.reverted == ()
        assert outcome.conflicts[0]["reason"] == CONFLICT_MODIFIED
        assert _read(env, "a.txt") == "v1\nhand\n"
        assert outcome.change_set_id is None

    def test_unknown_set_is_none(self, env):
        assert revert_change_set(env["ws"], "nope") is None

    def test_set_without_applied_files_reverts_nothing(self, env):
        (env["ws"] / "a.txt").write_text("v1\n", encoding="utf-8")
        change_set = ChangeSet(
            set_id=new_set_id(),
            workspace_id=workspace_fingerprint(env["ws"]),
            source="patch",
            status=SET_REJECTED,
            created_at=time.time(),
            changes=(FileChange(path="a.txt", op="update", status="rejected"),),
        )
        env["store"].create(change_set)

        outcome = revert_change_set(env["ws"], change_set.set_id)
        assert outcome.status == "nothing_to_revert"
        assert outcome.change_set_id is None


class TestRevertAddedFile:
    def test_add_op_revert_deletes_the_file(self, env):
        out = _payload(EditFileTool().execute(env["ctx"], patch=PATCH_ADD))
        assert out["status"] == "ok"
        assert (env["ws"] / "fresh.txt").exists()

        outcome = revert_change_set(env["ws"], out["change_set_id"])
        assert outcome.status == SET_APPLIED
        assert outcome.reverted == ("fresh.txt",)
        assert not (env["ws"] / "fresh.txt").exists()

        recorded = env["store"].get(outcome.change_set_id)
        assert recorded.file("fresh.txt").op == "delete"

    def test_add_op_conflict_when_content_changed(self, env):
        out = _payload(EditFileTool().execute(env["ctx"], patch=PATCH_ADD))
        (env["ws"] / "fresh.txt").write_text("hello\nmore\n", encoding="utf-8")

        outcome = revert_change_set(env["ws"], out["change_set_id"])
        assert outcome.conflicts[0]["reason"] == CONFLICT_MODIFIED
        assert (env["ws"] / "fresh.txt").exists()


class TestRevertDeletedFile:
    """``op="delete"`` 的回退 = 把内容写回来（复核缺陷 ③）。

    旧实现按「文件缺失 ⇒ ``file_missing`` 冲突」一刀切，而删除型变更落盘后
    文件本来就该消失 ⇒ 非 force 回退恒被拒，界面上删除型变更集永远回退不了。
    """

    def test_delete_op_revert_restores_content_without_force(self, env):
        (env["ws"] / "gone.txt").write_text("bye\n", encoding="utf-8")
        out = _payload(EditFileTool().execute(env["ctx"], patch=PATCH_DELETE))
        assert out["status"] == "ok"
        assert not (env["ws"] / "gone.txt").exists()

        outcome = revert_change_set(env["ws"], out["change_set_id"])
        assert outcome.status == SET_APPLIED
        assert outcome.reverted == ("gone.txt",)
        assert outcome.conflicts == ()
        assert _read(env, "gone.txt") == "bye\n"

        recorded = env["store"].get(outcome.change_set_id)
        assert recorded.file("gone.txt").op == "add"
        assert recorded.file("gone.txt").before_content is None

    def test_reverted_delete_can_be_reverted_again(self, env):
        """回退记录本身也是变更集 ⇒ 二次回退把文件再删掉（可反复）。"""
        (env["ws"] / "gone.txt").write_text("bye\n", encoding="utf-8")
        out = _payload(EditFileTool().execute(env["ctx"], patch=PATCH_DELETE))
        first = revert_change_set(env["ws"], out["change_set_id"])
        assert first.reverted == ("gone.txt",)

        second = revert_change_set(env["ws"], first.change_set_id)
        assert second.status == SET_APPLIED
        assert second.reverted == ("gone.txt",)
        assert not (env["ws"] / "gone.txt").exists()


class TestRevertMissingFile:
    def test_missing_file_needs_force(self, env):
        (env["ws"] / "a.txt").write_text("v1\n", encoding="utf-8")
        _write(env, "a.txt", "v2\n")
        data = _restore(env, path="a.txt")
        (env["ws"] / "a.txt").unlink()

        outcome = revert_change_set(env["ws"], data["change_set_id"])
        assert outcome.conflicts[0]["reason"] == CONFLICT_MISSING

        forced = revert_change_set(env["ws"], data["change_set_id"], force=True)
        assert forced.reverted == ("a.txt",)
        assert _read(env, "a.txt") == "v2\n"


class TestRevertPartial:
    def test_one_conflict_does_not_block_the_other(self, env):
        workspace = env["ws"]
        (workspace / "a.txt").write_text("a0\n", encoding="utf-8")
        (workspace / "b.txt").write_text("b0\n", encoding="utf-8")
        out = _payload(EditFileTool().execute(env["ctx"], patch=PATCH_TWO))
        (workspace / "a.txt").write_text("a1\nhand\n", encoding="utf-8")

        outcome = revert_change_set(workspace, out["change_set_id"])
        assert outcome.status == SET_PARTIAL
        assert outcome.reverted == ("b.txt",)
        assert [item["path"] for item in outcome.conflicts] == ["a.txt"]
        assert _read(env, "b.txt") == "b0\n"
        assert _read(env, "a.txt") == "a1\nhand\n"

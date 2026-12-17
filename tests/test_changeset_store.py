"""变更集存储（L3）单元测试：每工作区独立库、状态回填、裁剪。"""
from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import pytest

from agentnodes.kernel.agent.changeset.model import (
    FILE_APPLIED,
    FILE_PENDING,
    SET_APPLIED,
    SET_PENDING_REVIEW,
    ChangeSet,
    FileChange,
    new_set_id,
    workspace_fingerprint,
)
from agentnodes.kernel.agent.changeset.store import (
    ChangeSetStore,
    changeset_db_path,
)


def _make(workspace: Path, *, path: str = "a.txt", created_at=None, comment=None):
    return ChangeSet(
        set_id=new_set_id(),
        workspace_id=workspace_fingerprint(workspace),
        source="patch",
        status=SET_PENDING_REVIEW,
        created_at=time.time() if created_at is None else created_at,
        changes=(
            FileChange(
                path=path,
                op="update",
                before_hash="before",
                after_hash="after",
                before_content="old\n",
                after_content="new\n",
                diff_text="--- a\n+++ b\n",
                comment=comment,
            ),
        ),
    )


class TestLayout:
    def test_db_lives_under_workspace_changesets_dir(self, tmp_path):
        workspace = tmp_path / "ws"
        workspace.mkdir()
        assert changeset_db_path(workspace) == (
            workspace / ".agentnodes" / "changesets" / "changesets.db"
        )

    def test_schema_is_idempotent(self, tmp_path):
        workspace = tmp_path / "ws"
        workspace.mkdir()
        created = ChangeSetStore(workspace).create(_make(workspace))
        assert ChangeSetStore(workspace).get(created.set_id) is not None


class TestRoundTrip:
    def test_fields_and_files_roundtrip(self, tmp_path):
        workspace = tmp_path / "ws"
        workspace.mkdir()
        store = ChangeSetStore(workspace)
        created = store.create(_make(workspace, comment="why this line"))

        loaded = store.get(created.set_id)
        assert loaded is not None
        assert loaded.source == "patch"
        assert loaded.status == SET_PENDING_REVIEW
        assert loaded.workspace_id == workspace_fingerprint(workspace)
        change = loaded.changes[0]
        assert (change.path, change.op, change.status) == ("a.txt", "update", FILE_PENDING)
        assert change.before_content == "old\n"
        assert change.after_content == "new\n"
        assert change.comment == "why this line"
        assert change.diff_text.startswith("--- a")
        assert loaded.to_dict()["changes"][0]["path"] == "a.txt"

    def test_list_recent_orders_newest_first(self, tmp_path):
        workspace = tmp_path / "ws"
        workspace.mkdir()
        store = ChangeSetStore(workspace)
        store.create(_make(workspace, path="old.txt", created_at=time.time() - 10))
        newest = store.create(_make(workspace, path="new.txt"))
        assert [item.set_id for item in store.list_recent()][0] == newest.set_id

    def test_status_updates_at_both_levels(self, tmp_path):
        workspace = tmp_path / "ws"
        workspace.mkdir()
        store = ChangeSetStore(workspace)
        created = store.create(_make(workspace))

        store.set_file_status(
            created.set_id, "a.txt", FILE_APPLIED, backup_version_id="v1"
        )
        store.set_status(created.set_id, SET_APPLIED)

        loaded = store.get(created.set_id)
        assert loaded.status == SET_APPLIED
        assert loaded.changes[0].status == FILE_APPLIED
        assert loaded.changes[0].backup_version_id == "v1"

    def test_workspaces_are_isolated(self, tmp_path):
        left = tmp_path / "left"
        right = tmp_path / "right"
        left.mkdir()
        right.mkdir()
        created = ChangeSetStore(left).create(_make(left))
        assert ChangeSetStore(right).get(created.set_id) is None
        assert ChangeSetStore(right).list_recent() == []


class TestPrune:
    def test_max_sets_keeps_newest(self, tmp_path):
        workspace = tmp_path / "ws"
        workspace.mkdir()
        store = ChangeSetStore(workspace)
        now = time.time()
        store.create(_make(workspace, path="a.txt", created_at=now - 30))
        store.create(_make(workspace, path="b.txt", created_at=now - 20))
        newest = store.create(_make(workspace, path="c.txt", created_at=now - 10))

        assert store.prune(max_sets=2) == 1
        remaining = [item.set_id for item in store.list_recent()]
        assert len(remaining) == 2
        assert remaining[0] == newest.set_id

    def test_ttl_drops_only_expired(self, tmp_path):
        workspace = tmp_path / "ws"
        workspace.mkdir()
        store = ChangeSetStore(workspace)
        old = store.create(_make(workspace, created_at=time.time() - 2 * 86400))
        fresh = store.create(_make(workspace))

        assert store.prune(ttl_days=1) == 1
        assert store.get(old.set_id) is None
        assert store.get(fresh.set_id) is not None

    def test_zero_ttl_disables_time_pruning(self, tmp_path, monkeypatch):
        workspace = tmp_path / "ws"
        workspace.mkdir()
        store = ChangeSetStore(workspace)
        # create() 会按默认 TTL 自动裁剪，先把这一步关掉，造一条「很旧」的行
        monkeypatch.setattr(ChangeSetStore, "prune", lambda self, **kwargs: 0)
        store.create(_make(workspace, created_at=time.time() - 365 * 86400))
        monkeypatch.undo()
        assert store.prune(ttl_days=0) == 0
        assert len(store.list_recent()) == 1

    def test_negative_ttl_rejected(self, tmp_path):
        workspace = tmp_path / "ws"
        workspace.mkdir()
        with pytest.raises(OSError):
            ChangeSetStore(workspace).prune(ttl_days=-1)

    def test_clear(self, tmp_path):
        workspace = tmp_path / "ws"
        workspace.mkdir()
        store = ChangeSetStore(workspace)
        store.create(_make(workspace))
        store.clear()
        assert store.list_recent() == []

"""lease 簿记（阶段 5 批①）：落点、schema 幂等、状态机、并发不丢写。

三条都是「静默坏掉」的类型：落点写错只会在别的 profile 下炸、schema 不幂等会
在第二次打开时炸、状态机不校验会让 TTL 把已回收的树当成活的重新计时（设计
§7 R1）。并发那条对应验收项「并发 acquire × 8 ⇒ 无丢写、无重号、目录数一致」。
"""
from __future__ import annotations

import os
import sqlite3
import subprocess
import threading
from pathlib import Path

import pytest

from agentnodes.foundation.utils import git as gitmod
from agentnodes.kernel.agent.worktree import (
    LEASE_ACTIVE,
    LEASE_CREATED,
    LEASE_DIRTY,
    LEASE_MERGED,
    LEASE_MERGING,
    LEASE_REMOVED,
    LEASE_RETAINED,
    SCHEMA_VERSION,
    LeaseRecord,
    LeaseStateError,
    LeaseStore,
    WorktreeCoordinator,
    lease_db_path,
    worktree_root,
)


def _git(*args, cwd):
    subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, text=True, check=True)


@pytest.fixture
def repo(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    _git("init", cwd=ws)
    _git("config", "user.email", "t@t", cwd=ws)
    _git("config", "user.name", "t", cwd=ws)
    (ws / ".gitignore").write_text(".agentnodes/\n", encoding="utf-8")
    (ws / "a.txt").write_text("v1", encoding="utf-8")
    _git("add", ".", cwd=ws)
    _git("commit", "-m", "init", cwd=ws)
    return ws


def _record(workspace: Path, lease_id: str = "aaaa11112222") -> LeaseRecord:
    return LeaseRecord(
        lease_id=lease_id,
        path=str(worktree_root(workspace) / lease_id),
        workspace=str(workspace),
        status=LEASE_CREATED,
        base_commit="base",
        head_at_create="base",
        session_id="s1",
        label="unit",
    )


class TestLayout:
    def test_paths_live_under_workspace_agentnodes(self, tmp_path):
        workspace = tmp_path / "ws"
        workspace.mkdir()
        assert worktree_root(workspace) == workspace / ".agentnodes" / "worktrees"
        assert lease_db_path(workspace) == (
            workspace / ".agentnodes" / "worktrees" / "leases.db"
        )

    def test_schema_records_user_version(self, tmp_path):
        workspace = tmp_path / "ws"
        workspace.mkdir()
        LeaseStore(workspace).create(_record(workspace))
        with sqlite3.connect(lease_db_path(workspace)) as conn:
            version = conn.execute("PRAGMA user_version").fetchone()[0]
        assert version == SCHEMA_VERSION

    def test_schema_is_idempotent_across_reopen(self, tmp_path):
        workspace = tmp_path / "ws"
        workspace.mkdir()
        created = LeaseStore(workspace).create(_record(workspace))
        # 第二次打开（同一个库）不炸、数据还在
        assert LeaseStore(workspace).get(created.lease_id) is not None
        assert len(LeaseStore(workspace).list_all()) == 1


class TestRecordRoundTrip:
    def test_create_fills_timestamps_and_roundtrips(self, tmp_path):
        workspace = tmp_path / "ws"
        workspace.mkdir()
        stored = LeaseStore(workspace).create(_record(workspace))
        assert stored.created_at > 0 and stored.updated_at > 0
        loaded = LeaseStore(workspace).get(stored.lease_id)
        assert loaded == stored
        assert loaded.to_dict()["label"] == "unit"

    def test_duplicate_id_raises(self, tmp_path):
        workspace = tmp_path / "ws"
        workspace.mkdir()
        store = LeaseStore(workspace)
        store.create(_record(workspace))
        with pytest.raises(LeaseStateError):
            store.create(_record(workspace))


class TestStateMachine:
    def test_forward_path_is_allowed(self, tmp_path):
        workspace = tmp_path / "ws"
        workspace.mkdir()
        store = LeaseStore(workspace)
        store.create(_record(workspace))
        for status in (LEASE_ACTIVE, LEASE_DIRTY, LEASE_MERGING, LEASE_MERGED,
                       LEASE_REMOVED):
            assert store.update("aaaa11112222", status=status).status == status

    def test_backwards_transition_is_rejected(self, tmp_path):
        workspace = tmp_path / "ws"
        workspace.mkdir()
        store = LeaseStore(workspace)
        store.create(_record(workspace))
        store.update("aaaa11112222", status=LEASE_ACTIVE)
        store.update("aaaa11112222", status=LEASE_DIRTY)
        store.update("aaaa11112222", status=LEASE_MERGING)
        store.update("aaaa11112222", status=LEASE_MERGED)
        with pytest.raises(LeaseStateError):
            store.update("aaaa11112222", status=LEASE_ACTIVE)

    def test_unknown_status_is_rejected(self, tmp_path):
        workspace = tmp_path / "ws"
        workspace.mkdir()
        store = LeaseStore(workspace)
        store.create(_record(workspace))
        with pytest.raises(LeaseStateError):
            store.update("aaaa11112222", status="nonsense")

    def test_error_only_update_keeps_status(self, tmp_path):
        workspace = tmp_path / "ws"
        workspace.mkdir()
        store = LeaseStore(workspace)
        store.create(_record(workspace))
        updated = store.update("aaaa11112222", error="boom")
        assert updated.status == LEASE_CREATED
        assert updated.error == "boom"

    def test_touch_only_moves_last_seen(self, tmp_path):
        workspace = tmp_path / "ws"
        workspace.mkdir()
        store = LeaseStore(workspace)
        store.create(_record(workspace))
        touched = store.touch("aaaa11112222", now=1234.5)
        assert touched.last_seen_at == 1234.5
        assert touched.status == LEASE_CREATED

    def test_count_live_ignores_finished(self, tmp_path):
        workspace = tmp_path / "ws"
        workspace.mkdir()
        store = LeaseStore(workspace)
        store.create(_record(workspace, "aaaaaaaaaaaa"))
        store.create(_record(workspace, "bbbbbbbbbbbb"))
        assert store.count_live() == 2
        store.update("aaaaaaaaaaaa", status=LEASE_ACTIVE)
        store.update("aaaaaaaaaaaa", status=LEASE_RETAINED)
        assert store.count_live() == 1  # retained 不占并发额
        store.update("aaaaaaaaaaaa", status=LEASE_REMOVED)
        assert store.count_live() == 1


class TestConcurrentAcquire:
    def test_eight_threads_keep_book_and_dirs_in_sync(self, repo):
        """验收口径：并发 acquire × 8 ⇒ 无丢写、无重号、目录数一致。

        上限显式放开到 8：默认 4 是**委派**上限，这条测的是簿记在并发下的正确性，
        不是上限本身（上限另有专门的拒绝用例）。
        """
        coordinator = WorktreeCoordinator(repo, max_parallel=8)
        acquired: list[LeaseRecord] = []
        failures: list[BaseException] = []
        barrier = threading.Barrier(8)

        def worker(index: int) -> None:
            try:
                barrier.wait(timeout=60)
                acquired.append(coordinator.acquire(session_id="s1", label=f"t{index}"))
            except BaseException as exc:  # noqa: BLE001 —— 收集到主线程断言
                failures.append(exc)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=180)

        assert failures == []
        assert len(acquired) == 8
        ids = {record.lease_id for record in acquired}
        assert len(ids) == 8  # 无重号
        paths = {os.path.normcase(str(Path(record.path).resolve())) for record in acquired}
        assert len(paths) == 8
        assert all(Path(record.path).exists() for record in acquired)
        # 无丢写：8 行都可读回，且都处于 active
        stored = coordinator.store.list_all()
        assert len(stored) == 8
        assert {record.status for record in stored} == {LEASE_ACTIVE}
        assert coordinator.live_count() == 8
        # 目录数一致：git 侧也是 1 + 8
        listed = {
            os.path.normcase(str(Path(entry.path).resolve()))
            for entry in gitmod.git_worktree_list(repo).worktrees
        }
        assert paths <= listed
        assert len(listed) == 9


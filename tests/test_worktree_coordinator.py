"""lease 生命周期编排（阶段 5 批①）：建 / 收 / fail-closed 语义。

验收口径（设计 §5.3 批①）：真实临时仓库上 acquire ⇒ 目录存在且 HEAD == 基线；
release ⇒ 目录消失且 git worktree list 不再列出。另外两条是「失败也要可解释」：
非 git 工作区与容量上限都必须抛可 actionable 的错（reason），而不是静默回落。
"""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from agentnodes.foundation.utils import git as gitmod
from agentnodes.kernel.agent.worktree import (
    LEASE_ACTIVE,
    LEASE_DIRTY,
    LEASE_MERGED,
    LEASE_MERGING,
    LEASE_REMOVED,
    LEASE_RETAINED,
    LeaseStateError,
    WorktreeCoordinator,
    WorktreeLeaseError,
    lease_db_path,
)


def _git(*args, cwd):
    subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, text=True, check=True)


def _out(*args, cwd) -> str:
    return subprocess.run(
        ["git", *args], cwd=str(cwd), capture_output=True, text=True, check=True
    ).stdout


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


def _listed(workspace: Path) -> set[str]:
    return {
        os.path.normcase(str(Path(entry.path).resolve()))
        for entry in gitmod.git_worktree_list(workspace).worktrees
    }


def _key(path) -> str:
    return os.path.normcase(str(Path(path).resolve()))


class TestAcquire:
    def test_acquire_returns_active_lease_at_base_head(self, repo):
        coordinator = WorktreeCoordinator(repo)
        base = gitmod.git_get_hash(repo, short=False)
        record = coordinator.acquire(session_id="s1", tool_call_id="tc1",
                                     label="unit-lease")
        assert record.status == LEASE_ACTIVE
        assert record.base_commit == base
        assert record.head_at_create == base
        assert record.session_id == "s1"
        assert record.tool_call_id == "tc1"
        assert record.label == "unit-lease"
        lease_path = Path(record.path)
        assert lease_path.exists()
        assert gitmod.git_get_hash(lease_path, short=False) == base
        assert lease_db_path(repo).exists()
        # 簿记与 git 两侧都看得到
        assert _key(lease_path) in _listed(repo)
        assert coordinator.live_count() == 1

    def test_acquire_into_ignored_dir_keeps_status_clean(self, repo):
        coordinator = WorktreeCoordinator(repo)
        coordinator.acquire()
        assert _out("status", "--porcelain", cwd=repo).strip() == ""

    def test_default_capacity_is_four(self, repo):
        assert WorktreeCoordinator(repo).max_parallel == 4
        assert WorktreeCoordinator(repo).ttl_hours == 24

    def test_capacity_comes_from_env_table(self, repo, monkeypatch):
        monkeypatch.setenv("AGENTNODES_WORKTREE_MAX_PARALLEL", "2")
        monkeypatch.setenv("AGENTNODES_WORKTREE_TTL_HOURS", "6")
        coordinator = WorktreeCoordinator(repo)
        assert coordinator.max_parallel == 2
        assert coordinator.ttl_hours == 6

    def test_over_capacity_fails_closed(self, repo):
        coordinator = WorktreeCoordinator(repo, max_parallel=2)
        coordinator.acquire(label="a")
        coordinator.acquire(label="b")
        with pytest.raises(WorktreeLeaseError) as excinfo:
            coordinator.acquire(label="c")
        assert excinfo.value.reason == "capacity"
        assert "isolation=none" in str(excinfo.value)
        assert coordinator.live_count() == 2  # 被拒的那次没有留下任何东西

    def test_outside_git_fails_closed(self, tmp_path):
        plain = tmp_path / "plain"
        plain.mkdir()
        coordinator = WorktreeCoordinator(plain)
        with pytest.raises(WorktreeLeaseError) as excinfo:
            coordinator.acquire()
        assert excinfo.value.reason == "not_a_git_repo"
        assert not coordinator.root.exists()

    def test_bad_base_commit_fails_closed_and_leaves_nothing(self, repo):
        coordinator = WorktreeCoordinator(repo)
        with pytest.raises(WorktreeLeaseError) as excinfo:
            coordinator.acquire(base_commit="0" * 40)
        assert excinfo.value.reason == "worktree_add_failed"
        assert coordinator.store.list_all() == []
        assert _listed(repo) == {_key(repo)}


class TestRelease:
    def test_release_removes_dir_and_marks_removed(self, repo):
        coordinator = WorktreeCoordinator(repo)
        record = coordinator.acquire()
        released = coordinator.release(record.lease_id)
        assert released.status == LEASE_REMOVED
        assert not Path(record.path).exists()
        assert _key(record.path) not in _listed(repo)
        assert coordinator.live_count() == 0

    def test_release_is_idempotent(self, repo):
        coordinator = WorktreeCoordinator(repo)
        record = coordinator.acquire()
        coordinator.release(record.lease_id)
        again = coordinator.release(record.lease_id)
        assert again.status == LEASE_REMOVED

    def test_release_with_error_retains_scene(self, repo):
        coordinator = WorktreeCoordinator(repo)
        record = coordinator.acquire()
        kept = coordinator.release(record.lease_id, error="boom")
        assert kept.status == LEASE_RETAINED
        assert kept.error == "boom"
        assert Path(record.path).exists()  # 现场保留，等人工 / TTL
        assert coordinator.live_count() == 0

    def test_release_unknown_lease_raises(self, repo):
        coordinator = WorktreeCoordinator(repo)
        with pytest.raises(WorktreeLeaseError) as excinfo:
            coordinator.release("ffffffffffff")
        assert excinfo.value.reason == "unknown_lease"


class TestMark:
    def test_mark_walks_the_pipeline(self, repo):
        coordinator = WorktreeCoordinator(repo)
        record = coordinator.acquire()
        for status in (LEASE_DIRTY, LEASE_MERGING, LEASE_MERGED):
            assert coordinator.mark(record.lease_id, status).status == status
        assert coordinator.release(record.lease_id).status == LEASE_REMOVED

    def test_mark_rejects_backwards_transition(self, repo):
        coordinator = WorktreeCoordinator(repo)
        record = coordinator.acquire()
        coordinator.mark(record.lease_id, LEASE_DIRTY)
        coordinator.mark(record.lease_id, LEASE_MERGING)
        coordinator.mark(record.lease_id, LEASE_MERGED)
        with pytest.raises(LeaseStateError):
            coordinator.mark(record.lease_id, LEASE_ACTIVE)


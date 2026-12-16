"""lease 回收保险②③（阶段 5 批①）：TTL 惰性清扫 + 启动对账。

验收口径（设计 §5.3 批①）：手工删目录 / 手工多建一个未登记的树 ⇒ sweep 之后
``leases.db`` 与 ``git worktree list`` 一致。另外两条是安全边界：**别人的**
worktree（不在 lease 根下）一律不碰；非 git 工作区显式失败而不是返回空报告。
"""
from __future__ import annotations

import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from agentnodes.foundation.utils import git as gitmod
from agentnodes.kernel.agent.worktree import (
    LEASE_ACTIVE,
    LEASE_REMOVED,
    WorktreeCoordinator,
    WorktreeLeaseError,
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


def _key(path) -> str:
    return os.path.normcase(str(Path(path).resolve()))


def _booked(coordinator: WorktreeCoordinator) -> set[str]:
    """簿记里「还没收」的 lease 路径。"""
    return {
        _key(record.path)
        for record in coordinator.store.list_all()
        if record.status != LEASE_REMOVED
    }


def _leased(coordinator: WorktreeCoordinator) -> set[str]:
    """git 侧列在 lease 根下的树。"""
    root = coordinator.root
    out: set[str] = set()
    for entry in gitmod.git_worktree_list(coordinator.workspace).worktrees:
        try:
            Path(_key(entry.path)).relative_to(_key(root))
        except ValueError:
            continue
        out.add(_key(entry.path))
    return out


class TestReconcile:
    def test_unbooked_dir_is_adopted_then_reclaimed(self, repo):
        """有目录无簿记（进程死在 add 与 insert 之间）⇒ 收录 orphaned 后回收。"""
        coordinator = WorktreeCoordinator(repo)
        stray = coordinator.root / "manual0001"
        coordinator.root.mkdir(parents=True)
        _git("worktree", "add", "--detach", str(stray), "HEAD", cwd=repo)
        report = coordinator.reconcile()
        assert report.orphaned == ("manual0001",)
        assert not stray.exists()
        assert report.errors == ()
        stored = coordinator.store.get("manual0001")
        assert stored is not None and stored.status == LEASE_REMOVED

    def test_ghost_record_is_marked_removed_and_admin_record_pruned(self, repo):
        """有簿记无目录（人工删了目录）⇒ 置 removed，并清掉 git 侧管理记录。"""
        coordinator = WorktreeCoordinator(repo)
        record = coordinator.acquire()
        shutil.rmtree(record.path)
        report = coordinator.reconcile()
        assert report.missing == (record.lease_id,)
        assert report.pruned == 1
        assert coordinator.store.get(record.lease_id).status == LEASE_REMOVED
        assert _leased(coordinator) == set()

    def test_worktrees_outside_lease_root_are_never_touched(self, repo):
        """安全边界：不属于 lease 根的树（含开发者自己的）一律不碰。"""
        coordinator = WorktreeCoordinator(repo)
        mine = repo / "my-own-worktree"
        _git("worktree", "add", "--detach", str(mine), "HEAD", cwd=repo)
        report = coordinator.reconcile()
        assert report.orphaned == ()
        assert mine.exists()
        assert _key(mine) in {
            _key(entry.path) for entry in gitmod.git_worktree_list(repo).worktrees
        }

    def test_reconcile_outside_git_raises(self, tmp_path):
        plain = tmp_path / "plain"
        plain.mkdir()
        with pytest.raises(WorktreeLeaseError) as excinfo:
            WorktreeCoordinator(plain).reconcile()
        assert excinfo.value.reason == "not_a_git_repo"


class TestSweepTtl:
    def test_fresh_lease_is_kept(self, repo):
        coordinator = WorktreeCoordinator(repo)
        record = coordinator.acquire()
        report = coordinator.sweep(ttl_hours=24)
        assert report.removed == ()
        assert record.lease_id in report.kept
        assert Path(record.path).exists()
        assert coordinator.store.get(record.lease_id).status == LEASE_ACTIVE

    def test_expired_lease_is_reclaimed(self, repo):
        coordinator = WorktreeCoordinator(repo)
        record = coordinator.acquire()
        report = coordinator.sweep(ttl_hours=0, now=time.time() + 5)
        assert report.removed == (record.lease_id,)
        assert not Path(record.path).exists()
        assert coordinator.store.get(record.lease_id).status == LEASE_REMOVED
        assert _leased(coordinator) == set()

    def test_retained_scene_survives_within_ttl_then_is_reclaimed(self, repo):
        """失败现场先留着（可诊断），TTL 到期再收（设计 §3.9 / Q7）。"""
        coordinator = WorktreeCoordinator(repo)
        record = coordinator.acquire()
        coordinator.release(record.lease_id, error="child crashed")
        assert Path(record.path).exists()
        assert coordinator.sweep(ttl_hours=24).removed == ()
        assert Path(record.path).exists()
        report = coordinator.sweep(ttl_hours=0, now=time.time() + 5)
        assert report.removed == (record.lease_id,)
        assert not Path(record.path).exists()
        assert coordinator.store.get(record.lease_id).status == LEASE_REMOVED

    def test_sweep_runs_reconcile_first(self, repo):
        """sweep = 对账 + TTL：未登记的残留不必等 TTL 就能收。"""
        coordinator = WorktreeCoordinator(repo)
        stray = coordinator.root / "manual0002"
        coordinator.root.mkdir(parents=True)
        _git("worktree", "add", "--detach", str(stray), "HEAD", cwd=repo)
        report = coordinator.sweep(ttl_hours=24)
        assert report.reconcile.orphaned == ("manual0002",)
        assert not stray.exists()

    def test_book_and_git_list_agree_after_sweep(self, repo):
        """验收口径：sweep 之后簿记与 git worktree list 两侧一致。"""
        coordinator = WorktreeCoordinator(repo)
        live = coordinator.acquire(label="live")
        expired = coordinator.acquire(label="expired")
        ghost = coordinator.acquire(label="ghost")
        shutil.rmtree(ghost.path)
        stray = coordinator.root / "manual0003"
        _git("worktree", "add", "--detach", str(stray), "HEAD", cwd=repo)
        later = time.time() + 5
        # 把 expired 的活性时间推到 TTL 之外（updated_at 是唯一判据）
        coordinator.store.update(expired.lease_id, now=later - 48 * 3600)
        report = coordinator.sweep(now=later)
        assert report.errors == ()
        assert _booked(coordinator) == _leased(coordinator)
        assert _booked(coordinator) == {_key(live.path)}
        assert Path(live.path).exists()

    def test_sweep_is_idempotent(self, repo):
        coordinator = WorktreeCoordinator(repo)
        record = coordinator.acquire()
        coordinator.sweep(ttl_hours=0, now=time.time() + 5)
        second = coordinator.sweep(ttl_hours=0, now=time.time() + 10)
        assert second.removed == ()
        assert second.errors == ()
        assert coordinator.store.get(record.lease_id).status == LEASE_REMOVED


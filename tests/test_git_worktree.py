"""worktree 薄封装（阶段 5 批①）：add / list / remove / prune 的结构化返回。

为什么单独一个文件：这四个函数是 lease 生命周期的底座，**永不抛 + 结构化**
是它们与 git_commit 那类「返回 bool」原语的唯一区别，也是最容易被后来者改成
check=True 的地方 —— 一改，lease 的 fail-closed 就退化成栈回溯。
"""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from agentnodes.foundation.utils import git as gitmod


def _git(*args, cwd):
    subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, text=True, check=True)


def _out(*args, cwd) -> str:
    return subprocess.run(
        ["git", *args], cwd=str(cwd), capture_output=True, text=True, check=True
    ).stdout


@pytest.fixture
def repo(tmp_path):
    """带一次提交的 tmp 仓库；含 .agentnodes/ 忽略规则（= 生产形态）。"""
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


def _lease_path(repo: Path, name: str = "9f3c1a7b") -> Path:
    """按生产落点拼目标路径（父目录由调用方建：L4 不猜目录语义）。"""
    target = repo / ".agentnodes" / "worktrees" / name
    target.parent.mkdir(parents=True)
    return target


def _key(path) -> str:
    return os.path.normcase(str(Path(path).resolve()))


class TestAdd:
    def test_add_creates_detached_tree_at_head(self, repo):
        target = _lease_path(repo)
        result = gitmod.git_worktree_add(repo, target)
        assert result.ok is True
        assert result.returncode == 0
        assert (target / "a.txt").read_text(encoding="utf-8") == "v1"
        assert gitmod.git_get_hash(target, short=False) == gitmod.git_get_hash(
            repo, short=False
        )
        # detached：不产生任何 ref（设计 §3.4）
        assert _out("rev-parse", "--abbrev-ref", "HEAD", cwd=target).strip() == "HEAD"
        assert result.duration_ms >= 0

    def test_add_into_ignored_workspace_dir_keeps_status_clean(self, repo):
        """落点实测口径：<ws>/.agentnodes/worktrees/<id> 不污染 git status。"""
        target = _lease_path(repo, "abc123def456")
        assert gitmod.git_worktree_add(repo, target).ok is True
        assert _out("status", "--porcelain", cwd=repo).strip() == ""
        listed = {_key(entry.path) for entry in gitmod.git_worktree_list(repo).worktrees}
        assert _key(target) in listed

    def test_add_on_occupied_path_fails_without_raising(self, repo):
        target = _lease_path(repo)
        assert gitmod.git_worktree_add(repo, target).ok is True
        again = gitmod.git_worktree_add(repo, target)
        assert again.ok is False
        assert again.returncode != 0
        assert again.stderr

    def test_add_outside_git_repo_is_structured(self, tmp_path):
        not_a_repo = tmp_path / "plain"
        not_a_repo.mkdir()
        target = not_a_repo / "wt"
        result = gitmod.git_worktree_add(not_a_repo, target)
        assert result.ok is False
        assert result.returncode != 0
        assert result.stderr
        assert not target.exists()


class TestList:
    def test_list_parses_entries_and_flags_detached(self, repo):
        target = _lease_path(repo)
        assert gitmod.git_worktree_add(repo, target).ok is True
        result = gitmod.git_worktree_list(repo)
        assert result.ok is True
        assert len(result.worktrees) == 2
        by_path = {_key(entry.path): entry for entry in result.worktrees}
        lease_entry = by_path[_key(target)]
        assert lease_entry.detached is True
        assert lease_entry.branch == ""
        assert lease_entry.head == gitmod.git_get_hash(repo, short=False)
        assert by_path[_key(repo)].detached is False

    def test_list_outside_git_repo_is_structured(self, tmp_path):
        not_a_repo = tmp_path / "plain"
        not_a_repo.mkdir()
        result = gitmod.git_worktree_list(not_a_repo)
        assert result.ok is False
        assert result.stderr


class TestRemove:
    def test_remove_deletes_dir_and_admin_record(self, repo):
        target = _lease_path(repo)
        assert gitmod.git_worktree_add(repo, target).ok is True
        result = gitmod.git_worktree_remove(repo, target, force=True)
        assert result.ok is True
        assert not target.exists()
        listed = {_key(entry.path) for entry in gitmod.git_worktree_list(repo).worktrees}
        assert _key(target) not in listed

    def test_remove_is_idempotent_but_never_raises(self, repo):
        target = _lease_path(repo)
        assert gitmod.git_worktree_add(repo, target).ok is True
        assert gitmod.git_worktree_remove(repo, target, force=True).ok is True
        second = gitmod.git_worktree_remove(repo, target, force=True)
        assert second.ok is False  # 第二次本来就该失败
        assert not target.exists()  # 但不留副作用、不抛


class TestPrune:
    def test_prune_clears_admin_record_of_missing_dir(self, repo):
        target = _lease_path(repo)
        assert gitmod.git_worktree_add(repo, target).ok is True
        shutil.rmtree(target)
        result = gitmod.git_worktree_prune(repo)
        assert result.ok is True
        assert "Removing" in (result.stdout + result.stderr)  # 实测：走 stderr
        assert len(gitmod.git_worktree_list(repo).worktrees) == 1

    def test_prune_with_nothing_to_do_is_ok(self, repo):
        result = gitmod.git_worktree_prune(repo)
        assert result.ok is True


"""阶段 5 批③ 归并判据与落盘（merge.py）。

验收口径取自设计 §3.5 / §5.3 批③：
  * 三方判据 6 种情形（纯函数，逐条覆盖）；
  * 冲突：主工作区在委派期间改了同一文件 ⇒ 该文件不入落盘集，其余照常，返回三方哈希；
  * needs_manual：二进制 / 超 256 KB 只给路径与哈希；
  * 无冲突归并：批准 2 个文件 ⇒ 主工作区内容 == lease 内容，且 edit_backups 有版本；
  * 逐文件裁决：只批 1 个 ⇒ 只有该文件落盘，变更集 partial；
  * 零部分落盘：第 2 个文件写失败 ⇒ 第 1 个被回滚、无幻影版本；
  * 回收：成功 ⇒ 即删；冲突 / 被拒 / 失败 ⇒ 保留现场（TTL 24h）。

`.agentnodes/` 过滤与二进制判据走 `visible_changes` / 显式 `changed` 清单，避免依赖
「lease 里的 .agentnodes 是否被 gitignore」这种环境细节。
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import pytest

from agentnodes.kernel.agent.builtin_tools.edit_backups import EditBackupStore
from agentnodes.kernel.agent.changeset.model import (
    SET_APPLIED,
    SET_FAILED,
    SET_PARTIAL,
)
from agentnodes.kernel.agent.changeset.store import ChangeSetStore
from agentnodes.kernel.agent.tools.core import ToolContext
from agentnodes.kernel.agent.worktree import WorktreeCoordinator
from agentnodes.kernel.agent.worktree import merge as merge_mod
from agentnodes.kernel.agent.worktree.merge import (
    DECISION_CONFLICT,
    DECISION_MANUAL,
    DECISION_MERGE,
    DECISION_SKIP,
    MERGE_CONFLICT,
    MERGE_FAILED,
    MERGE_MERGED,
    MERGE_PARTIAL,
    MERGE_REJECTED,
    build_merge_plan,
    classify_merge,
    merge_lease,
    visible_changes,
)
from agentnodes.kernel.permission.schema import PermissionAction, PermissionResponse


def _git(cwd, *args) -> None:
    subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, text=True,
                   check=True)


@pytest.fixture
def env(tmp_path):
    """真实 git 仓库 + 一支活动 lease（基线 = HEAD）。"""
    repo = tmp_path / "ws"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "t@t")
    _git(repo, "config", "user.name", "t")
    (repo / ".gitignore").write_text(".agentnodes/\n", encoding="utf-8")
    (repo / "a.txt").write_text("a0\n", encoding="utf-8")
    (repo / "b.txt").write_text("b0\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "init")
    coordinator = WorktreeCoordinator(repo)
    lease = coordinator.acquire(session_id="s1", tool_call_id="tc1")
    return SimpleNamespace(
        repo=repo, coordinator=coordinator, lease=lease,
        base=lease.base_commit, lease_path=Path(lease.path),
    )


def _write(root: Path, rel: str, text: str) -> None:
    """写测试内容：**不做换行翻译**（Windows 上 write_text 默认把 \n 变 CRLF，
    断言会因此失真）。"""
    target = root / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8", newline="")


class _ApproveGateway:
    """同步测试里的异步审批替身：立即返回逐文件裁决（不真等）。"""

    def __init__(self, decisions: dict[str, str] | None = None) -> None:
        self.decisions = decisions
        self.calls: list[dict] = []

    async def request(self, *, tool_call_id, tool_name, args, decision):
        self.calls.append({"tool_call_id": tool_call_id, "args": args})
        paths = [item["path"] for item in args.get("files", [])]
        decisions = self.decisions if self.decisions is not None else {
            path: "approve" for path in paths
        }
        return PermissionResponse(
            action=PermissionAction.ALLOW,
            extra={"decisions": decisions},
            reason="test",
        )


def _ctx(env, gateway=None) -> tuple[ToolContext, list[tuple[str, dict]]]:
    events: list[tuple[str, dict]] = []
    ctx = ToolContext(
        workspace=env.repo,
        session_id="s1",
        tool_call_id="call-merge",
        message_id="m1",
        permission_gateway=gateway,
        emit_event=lambda kind, data: events.append((kind, data)),
    )
    return ctx, events


def _status(env, lease_id: str) -> tuple[str, bool]:
    record = env.coordinator.record(lease_id)
    return record.status, Path(record.path).exists()


class TestClassifyMerge:
    """§3.5 的表：每种情形一条（纯函数，零 I/O）。"""

    def test_untouched_home_takes_lease_version(self):
        assert classify_merge("base", "base", "theirs") == (DECISION_MERGE, "clean")

    def test_identical_is_skipped(self):
        assert classify_merge("base", "same", "same") == (DECISION_SKIP, "identical")

    def test_home_modified_since_base_is_conflict(self):
        assert classify_merge("base", "home", "theirs") == (
            DECISION_CONFLICT, "modified_in_home",
        )

    def test_home_deleted_is_conflict(self):
        assert classify_merge("base", None, "theirs") == (
            DECISION_CONFLICT, "ours_deleted",
        )

    def test_new_file_is_added(self):
        assert classify_merge(None, None, "theirs") == (DECISION_MERGE, "added")

    def test_created_in_both_is_conflict(self):
        assert classify_merge(None, "home", "theirs") == (
            DECISION_CONFLICT, "created_in_both",
        )

    def test_lease_delete_merges_when_home_untouched(self):
        assert classify_merge("base", "base", None) == (
            DECISION_MERGE, "deleted_in_lease",
        )

    def test_lease_delete_conflicts_when_home_changed(self):
        assert classify_merge("base", "home", None) == (
            DECISION_CONFLICT, "ours_modified",
        )

    def test_worktree_bytes_are_judged_by_git_filters(self, env):
        """**实测缺陷回归**：Windows ``core.autocrlf`` 下工作树是 CRLF、对象库是 LF，
        自算 sha1 会把「没动过的文件」判成冲突。判据必须走 git 的 filter 口径
        （``git_file_blob_id`` / ``git rev-parse``），这里钉住「未动 ⇒ skip」。"""
        plan = build_merge_plan(
            env.repo, env.lease_path, base_commit=env.base, changed=["a.txt"],
        )
        item = {i.path: i for i in plan.items}["a.txt"]
        assert item.decision == DECISION_SKIP  # ours == theirs（谁都没改）
        assert item.ours_hash == item.theirs_hash


class TestBuildPlan:
    def _plan(self, env, *, changed=None):
        return build_merge_plan(
            env.repo, env.lease_path, base_commit=env.base, changed=changed,
        )

    def test_clean_update_and_add_are_mergeable(self, env):
        _write(env.lease_path, "a.txt", "a1\n")
        _write(env.lease_path, "new.txt", "n1\n")
        plan = self._plan(env)
        by_path = {item.path: item for item in plan.items}
        assert by_path["a.txt"].decision == DECISION_MERGE
        assert by_path["a.txt"].op == "update"
        assert by_path["a.txt"].after_text == "a1\n"
        assert by_path["new.txt"].decision == DECISION_MERGE
        assert by_path["new.txt"].op == "add"

    def test_lease_delete_is_mergeable_delete(self, env):
        (env.lease_path / "a.txt").unlink()
        plan = self._plan(env)
        item = {i.path: i for i in plan.items}["a.txt"]
        assert (item.decision, item.op) == (DECISION_MERGE, "delete")

    def test_home_change_makes_it_a_conflict_with_three_hashes(self, env):
        _write(env.lease_path, "a.txt", "a1\n")
        _write(env.repo, "a.txt", "home\n")
        plan = self._plan(env)
        item = {i.path: i for i in plan.items}["a.txt"]
        assert item.decision == DECISION_CONFLICT
        conflict = item.to_conflict()
        assert conflict["reason"] == "modified_in_home"
        assert conflict["base"] and conflict["ours"] and conflict["theirs"]
        assert len({conflict["base"], conflict["ours"], conflict["theirs"]}) == 3

    def test_binary_is_needs_manual(self, env):
        (env.lease_path / "a.txt").write_bytes(b"a0\x00\x01")
        plan = self._plan(env)
        item = {i.path: i for i in plan.items}["a.txt"]
        assert item.decision == DECISION_MANUAL
        assert item.reason == "binary_or_too_large"
        assert item.before_text is None and item.after_text is None

    def test_oversize_is_needs_manual(self, env):
        big = "x" * (merge_mod.MAX_INLINE_BYTES + 1)
        _write(env.lease_path, "a.txt", big)
        plan = self._plan(env)
        item = {i.path: i for i in plan.items}["a.txt"]
        assert (item.decision, item.reason) == (
            DECISION_MANUAL, "binary_or_too_large",
        )

    def test_agentnodes_paths_never_enter_the_plan(self, env):
        _write(env.lease_path, "a.txt", "a1\n")
        plan = self._plan(env, changed=[
            "a.txt", ".agentnodes/worktrees/x/leases.db", ".git/index",
            "./b.txt",
        ])
        assert {item.path for item in plan.items} == {"a.txt", "b.txt"}

    def test_visible_changes_is_the_single_filter(self):
        assert visible_changes(["a.py", ".agentnodes/x", ".git/y", "./b.py"]) == [
            "a.py", "b.py",
        ]


class TestMergeLease:
    def test_approved_files_land_with_backup_versions(self, env):
        """无冲突归并：批准 2 个 ⇒ 内容 == lease 内容、有版本、lease 即删。"""
        _write(env.lease_path, "a.txt", "a1\n")
        _write(env.lease_path, "b.txt", "b1\n")
        gateway = _ApproveGateway()
        ctx, events = _ctx(env, gateway)

        outcome = merge_lease(ctx, env.coordinator, env.lease)

        assert outcome.status == MERGE_MERGED, outcome.to_dict()
        assert sorted(outcome.merged) == ["a.txt", "b.txt"]
        assert outcome.lease_retained is False
        assert (env.repo / "a.txt").read_text(encoding="utf-8") == "a1\n"
        assert (env.repo / "b.txt").read_text(encoding="utf-8") == "b1\n"

        # 三段落盘：edit_backups 有版本 + 变更集 applied
        versions = EditBackupStore(env.repo).list_versions("a.txt")
        assert versions, "归并落盘没有留版本（无法回退）"
        change_set = ChangeSetStore(env.repo).get(outcome.change_set_id)
        assert change_set.status == SET_APPLIED, change_set.to_dict()
        assert change_set.source == "worktree_merge"

        # 审阅闸真的被调用，且键是 changeset:<set_id>
        assert gateway.calls[0]["tool_call_id"] == f"changeset:{outcome.change_set_id}"
        kinds = [kind for kind, _data in events]
        assert kinds == ["change_set", "change_set_decided"]

        # 成功即删
        status, exists = _status(env, env.lease.lease_id)
        assert (status, exists) == ("removed", False)

    def test_conflict_skips_only_that_file_and_keeps_lease(self, env):
        """冲突文件不落盘、其余照常、lease 保留、返回三方哈希。"""
        _write(env.lease_path, "a.txt", "a1\n")
        _write(env.lease_path, "b.txt", "b1\n")
        _write(env.repo, "a.txt", "home\n")  # 委派期间主工作区改过 a.txt
        ctx, _events = _ctx(env, _ApproveGateway())

        outcome = merge_lease(ctx, env.coordinator, env.lease)

        assert outcome.status == MERGE_CONFLICT, outcome.to_dict()
        assert outcome.merged == ("b.txt",)
        assert [c["path"] for c in outcome.conflicts] == ["a.txt"]
        assert outcome.conflicts[0]["reason"] == "modified_in_home"
        assert (env.repo / "a.txt").read_text(encoding="utf-8") == "home\n"
        assert (env.repo / "b.txt").read_text(encoding="utf-8") == "b1\n"
        # 冲突 ⇒ 保留现场（TTL 24h）
        status, exists = _status(env, env.lease.lease_id)
        assert (status, exists) == ("conflict", True)

    def test_partial_approval_lands_only_approved(self, env):
        _write(env.lease_path, "a.txt", "a1\n")
        _write(env.lease_path, "b.txt", "b1\n")
        ctx, _events = _ctx(env, _ApproveGateway({
            "a.txt": "approve", "b.txt": "reject",
        }))

        outcome = merge_lease(ctx, env.coordinator, env.lease)

        assert outcome.status == MERGE_PARTIAL, outcome.to_dict()
        assert outcome.merged == ("a.txt",)
        assert outcome.rejected == ("b.txt",)
        assert (env.repo / "a.txt").read_text(encoding="utf-8") == "a1\n"
        assert (env.repo / "b.txt").read_text(encoding="utf-8") == "b0\n"
        assert ChangeSetStore(env.repo).get(
            outcome.change_set_id
        ).status == SET_PARTIAL
        # 被拒的文件还只在 lease 里 ⇒ 保留现场
        assert _status(env, env.lease.lease_id) == ("conflict", True)

    def test_all_rejected_writes_nothing(self, env):
        _write(env.lease_path, "a.txt", "a1\n")
        ctx, _events = _ctx(env, _ApproveGateway({"a.txt": "reject"}))

        outcome = merge_lease(ctx, env.coordinator, env.lease)

        assert outcome.status == MERGE_REJECTED, outcome.to_dict()
        assert outcome.merged == ()
        assert (env.repo / "a.txt").read_text(encoding="utf-8") == "a0\n"
        assert _status(env, env.lease.lease_id) == ("conflict", True)

    def test_write_failure_rolls_back_to_zero(self, env, monkeypatch):
        """零部分落盘：第 2 个文件写失败 ⇒ 第 1 个被回滚、无幻影版本。"""
        _write(env.lease_path, "a.txt", "a1\n")
        _write(env.lease_path, "b.txt", "b1\n")
        real = merge_mod.atomic_write_text
        calls: list[Path] = []

        def _flaky(path, text, *a, **kw):
            calls.append(Path(path))
            if Path(path).name == "b.txt":
                raise OSError("disk full (test)")
            return real(path, text, *a, **kw)

        monkeypatch.setattr(merge_mod, "atomic_write_text", _flaky)
        ctx, events = _ctx(env, _ApproveGateway())

        outcome = merge_lease(ctx, env.coordinator, env.lease)

        assert outcome.status == MERGE_FAILED, outcome.to_dict()
        assert outcome.merged == ()
        assert (env.repo / "a.txt").read_text(encoding="utf-8") == "a0\n"
        assert (env.repo / "b.txt").read_text(encoding="utf-8") == "b0\n"
        assert EditBackupStore(env.repo).list_versions("a.txt") == []
        assert EditBackupStore(env.repo).list_versions("b.txt") == []
        assert ChangeSetStore(env.repo).get(
            outcome.change_set_id
        ).status == SET_FAILED
        assert events[-1][0] == "change_set_decided"
        assert _status(env, env.lease.lease_id) == ("failed", True)

    def test_no_approval_channel_fails_closed(self, env):
        """没有审批通道 ⇒ 归并一律审阅（零落盘 + 保留现场），绝不静默放行。"""
        _write(env.lease_path, "a.txt", "a1\n")
        ctx, _events = _ctx(env, None)

        outcome = merge_lease(ctx, env.coordinator, env.lease)

        assert outcome.status == MERGE_FAILED, outcome.to_dict()
        assert outcome.merged == ()
        assert "review" in (outcome.error or "")
        assert (env.repo / "a.txt").read_text(encoding="utf-8") == "a0\n"
        assert _status(env, env.lease.lease_id) == ("failed", True)

    def test_review_disabled_lands_everything(self, env, monkeypatch):
        """AGENTNODES_WORKTREE_REVIEW=0（只给测试）：不弹闸，直接落盘。"""
        monkeypatch.setenv("AGENTNODES_WORKTREE_REVIEW", "0")
        _write(env.lease_path, "a.txt", "a1\n")
        ctx, _events = _ctx(env, None)

        outcome = merge_lease(ctx, env.coordinator, env.lease)

        assert outcome.status == MERGE_MERGED, outcome.to_dict()
        assert (env.repo / "a.txt").read_text(encoding="utf-8") == "a1\n"
        assert _status(env, env.lease.lease_id) == ("removed", False)

    def test_nothing_to_merge_removes_the_lease(self, env):
        """全 skip（两边改成同一内容）⇒ noop，lease 即删（工作已在主工作区）。"""
        _write(env.lease_path, "a.txt", "same\n")
        _write(env.repo, "a.txt", "same\n")
        ctx, events = _ctx(env, _ApproveGateway())

        outcome = merge_lease(ctx, env.coordinator, env.lease)

        assert outcome.status == "noop", outcome.to_dict()
        assert outcome.skipped == ("a.txt",)
        assert events == [], "noop 不该弹审阅闸"
        assert _status(env, env.lease.lease_id) == ("removed", False)


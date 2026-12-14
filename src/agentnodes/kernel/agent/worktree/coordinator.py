"""lease 生命周期编排（L3，阶段 5 批①）：建 / 收 / 对账。

三道回收保险（设计 §3.3，规划 §7 点名「最容易漏回收」的一环）：

| 保险 | 入口 | 触发 |
|---|---|---|
| ① 内联 | :meth:`WorktreeCoordinator.release` | 调用方 finally（成功 / 异常都走） |
| ② 惰性 | :meth:`WorktreeCoordinator.sweep` | 每轮收尾（批② 挂 arun 结束） |
| ③ 对账 | :meth:`WorktreeCoordinator.reconcile` | 进程启动 / 首次使用（sweep 第一步自动跑） |

**本模块不碰工具面、不碰调度器、不碰归并**（批② / 批③ 才接线）：批① 只交付
「能建、能查、能收、孤儿能对账」。

**为什么 acquire 要持进程内 git 锁**：``git worktree add`` 会写 ``.git/worktrees/``
与 ``.git/config``；同一进程内并发 add 的写者互踩是 git 自身的失败面（报
``could not lock config file``），而不是我们该从上层容错的场景。锁覆盖
「add → 校验 HEAD → 落簿记 → 置 active」整段，使 reconcile 永远看不到
「目录有、簿记无」的半成品（见 R-019 的门禁有效性口径：锁的价值就是消掉
可观测的中间态）。跨进程不在本设计范围（规划 §8 第 4 条：不拆多进程）。
"""
from __future__ import annotations

import logging
import os
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from agentnodes.foundation.config.settings import EnvConfig
from agentnodes.foundation.utils.git import (
    GitResult,
    git_get_hash,
    git_worktree_add,
    git_worktree_list,
    git_worktree_prune,
    git_worktree_remove,
)
from agentnodes.kernel.agent.worktree.lease import (
    LEASE_ACTIVE,
    LEASE_CREATED,
    LEASE_ORPHANED,
    LEASE_REMOVED,
    LEASE_RETAINED,
    RETAINED_STATUSES,
    LeaseRecord,
    LeaseStateError,
    can_transition,
    new_lease_id,
)
from agentnodes.kernel.agent.worktree.store import LeaseStore, worktree_root

logger = logging.getLogger(__name__)

#: 进程内「每工作区一把」git 管理员锁（RLock：acquire 内会重入 _discard）。
_WORKSPACE_LOCKS: dict[str, threading.RLock] = {}
_LOCKS_GUARD = threading.Lock()


def _lock_key(workspace: Path | str) -> str:
    """锁键：绝对路径 + 大小写归一（Windows 大小写不敏感）。"""
    return os.path.normcase(os.path.abspath(str(workspace)))


def _workspace_lock(workspace: Path | str) -> threading.RLock:
    """取本工作区的 git 管理员锁（懒建，进程内共享）。"""
    key = _lock_key(workspace)
    with _LOCKS_GUARD:
        lock = _WORKSPACE_LOCKS.get(key)
        if lock is None:
            lock = threading.RLock()
            _WORKSPACE_LOCKS[key] = lock
        return lock


def _norm(path: Path | str) -> str:
    """路径归一（只做 abspath + normcase，不解析 symlink）。"""
    return os.path.normcase(os.path.abspath(str(path)))


def _is_under(path: Path | str, root: Path | str) -> bool:
    """path 是否在 root 之下（逐段比较，避免前缀撞名 ``a`` / ``ab``）。"""
    try:
        Path(_norm(path)).relative_to(_norm(root))
        return True
    except ValueError:
        return False


class WorktreeLeaseError(RuntimeError):
    """lease 建/收失败（fail-closed）。

    设计 §3.9：**只允许一种降级** —— 显式失败并给替代路径（``isolation=none``），
    绝不静默回落到同工作区。``reason`` 是稳定串，供上层映射成 actionable error。
    """

    def __init__(self, message: str, *, reason: str) -> None:
        super().__init__(message)
        self.reason = reason


@dataclass(frozen=True)
class ReconcileReport:
    """一次对账的结果（保险③）。

    orphaned: 有目录无簿记 ⇒ 收录为 ``orphaned`` 后立刻回收（不删别人的树：只认
    本 lease 根下的）。
    missing: 有簿记无目录 ⇒ 置 ``removed``。
    pruned: ``git worktree prune`` 清掉的 git 管理记录行数。
    """

    orphaned: tuple[str, ...] = ()
    missing: tuple[str, ...] = ()
    pruned: int = 0
    errors: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, object]:
        return {
            "orphaned": list(self.orphaned),
            "missing": list(self.missing),
            "pruned": self.pruned,
            "errors": list(self.errors),
        }


@dataclass(frozen=True)
class SweepReport:
    """一次惰性清扫的结果（保险②：TTL + 对账）。"""

    removed: tuple[str, ...] = ()
    kept: tuple[str, ...] = ()
    errors: tuple[str, ...] = ()
    reconcile: ReconcileReport = ReconcileReport()

    def to_dict(self) -> dict[str, object]:
        return {
            "removed": list(self.removed),
            "kept": list(self.kept),
            "errors": list(self.errors),
            "reconcile": self.reconcile.to_dict(),
        }


class WorktreeCoordinator:
    """一个工作区的 lease 协调器（无全局状态，按工作区新建即可）。"""

    def __init__(
        self,
        workspace: Path | str,
        *,
        store: LeaseStore | None = None,
        ttl_hours: float | None = None,
        max_parallel: int | None = None,
    ) -> None:
        self._workspace = Path(workspace)
        self._store = store if store is not None else LeaseStore(self._workspace)
        self._ttl_override = ttl_hours
        self._max_parallel_override = max_parallel

    @property
    def workspace(self) -> Path:
        return self._workspace

    @property
    def store(self) -> LeaseStore:
        return self._store

    @property
    def root(self) -> Path:
        """本工作区的 lease 根目录（``<workspace>/.agentnodes/worktrees``）。"""
        return worktree_root(self._workspace)

    # ── 配置（R-002：只经 EnvConfig 读，禁直读 os.environ）────────────
    @property
    def ttl_hours(self) -> float:
        """失败/冲突 lease 的保留时长（小时）；0 = 立刻回收。"""
        if self._ttl_override is not None:
            return float(self._ttl_override)
        value = EnvConfig.current().get_int("AGENTNODES_WORKTREE_TTL_HOURS")
        return float(24 if value is None else value)

    @property
    def max_parallel(self) -> int:
        """并行委派上限（acquire 侧兜底；正式上限在批② 调度器）。"""
        if self._max_parallel_override is not None:
            return max(1, int(self._max_parallel_override))
        value = EnvConfig.current().get_int("AGENTNODES_WORKTREE_MAX_PARALLEL")
        return max(1, 4 if value is None else int(value))

    # ── 保险①：建 ─────────────────────────────────────────────────
    def acquire(
        self,
        *,
        session_id: str | None = None,
        agent_id: str | None = None,
        tool_call_id: str | None = None,
        label: str = "",
        base_commit: str | None = None,
    ) -> LeaseRecord:
        """建一个 lease：``git worktree add --detach`` + 落簿记 + 置 active。

        失败一律 :class:`WorktreeLeaseError`（fail-closed，含 ``reason``）。
        任何「目录已建但簿记没落成」的路径都会在抛出前把目录收掉（保险①）。
        """
        # 先判「这座工作区能不能建树」，再碰簿记：反过来的话，非 git 工作区也会
        # 被顺手建出 .agentnodes/worktrees/（在注定失败的路径上留下状态）。
        base = base_commit or git_get_hash(self._workspace, short=False)
        if not base:
            raise WorktreeLeaseError(
                f"{self._workspace} 不是 git 仓库（或没有任何提交），无法建隔离工作树；"
                "改用 isolation=none 在父工作区委派",
                reason="not_a_git_repo",
            )
        if self._store.count_live() >= self.max_parallel:
            raise WorktreeLeaseError(
                f"并行委派已达上限 {self.max_parallel}"
                "（AGENTNODES_WORKTREE_MAX_PARALLEL）；等前几支收尾，"
                "或改用 isolation=none 串行委派",
                reason="capacity",
            )
        with _workspace_lock(self._workspace):
            lease_id = self._unused_lease_id()
            path = self.root / lease_id
            self.root.mkdir(parents=True, exist_ok=True)
            added = git_worktree_add(self._workspace, path, commit=base)
            if not added.ok:
                raise WorktreeLeaseError(
                    f"git worktree add 失败（rc={added.returncode}, {added.duration_ms}ms）: "
                    f"{added.stderr[:400]}",
                    reason="worktree_add_failed",
                )
            head = git_get_hash(path, short=False)
            if head != base:
                self._discard(path)
                raise WorktreeLeaseError(
                    f"lease HEAD 与基线不一致（{head[:12] or '<空>'} != {base[:12]}）；"
                    "已回收该 lease",
                    reason="head_mismatch",
                )
            stamp = time.time()
            record = LeaseRecord(
                lease_id=lease_id,
                path=str(path),
                workspace=str(self._workspace),
                status=LEASE_CREATED,
                base_commit=base,
                head_at_create=head,
                session_id=session_id,
                agent_id=agent_id,
                tool_call_id=tool_call_id,
                label=label,
                created_at=stamp,
                updated_at=stamp,
                last_seen_at=stamp,
            )
            try:
                self._store.create(record)
                return self._store.update(lease_id, status=LEASE_ACTIVE)
            except BaseException:  # noqa: BLE001 —— 簿记失败必须连目录一起收（保险①）
                self._discard(path)
                raise

    # ── 保险①：收 ─────────────────────────────────────────────────
    def release(
        self,
        lease_id: str,
        *,
        status: str | None = None,
        error: str | None = None,
    ) -> LeaseRecord:
        """收一个 lease（finally 入口）。

        - 目标状态属于「保留现场」（failed / retained / conflict）：**只改状态**，
          目录留着等人工看，TTL 到期由 :meth:`sweep` 回收；
        - 否则删目录并置 ``removed``；删不掉则置 ``retained`` 并留错（保险②/③ 兜底）。
        - 已 ``removed`` 的重复调用是幂等空操作（finally 里不该因为重复收尾炸掉）。
        """
        record = self._store.get(lease_id)
        if record is None:
            raise WorktreeLeaseError(
                f"lease {lease_id} 不在本工作区簿记里（{self._store.db_path}）",
                reason="unknown_lease",
            )
        if record.status == LEASE_REMOVED:
            return record
        target = status if status is not None else (
            LEASE_RETAINED if error else LEASE_REMOVED
        )
        if target in RETAINED_STATUSES:
            return self._store.update(lease_id, status=target, error=error)
        with _workspace_lock(self._workspace):
            gone = self._discard(record.path)
        if gone:
            return self._store.update(lease_id, status=LEASE_REMOVED, error=error)
        if can_transition(record.status, LEASE_RETAINED):
            return self._store.update(
                lease_id, status=LEASE_RETAINED,
                error=error or "worktree_remove_failed",
            )
        return self._store.update(lease_id, error=error or "worktree_remove_failed")

    def mark(
        self,
        lease_id: str,
        status: str,
        *,
        error: str | None = None,
    ) -> LeaseRecord:
        """纯状态推进（批② 的 dirty / failed、批③ 的 merging / merged）。"""
        return self._store.update(lease_id, status=status, error=error)

    def record(self, lease_id: str) -> LeaseRecord | None:
        """读一行簿记（不存在返回 None）。"""
        return self._store.get(lease_id)

    def live_count(self) -> int:
        """未收尾的 lease 数（占并发额）。"""
        return self._store.count_live()

    # ── 保险②：TTL 惰性清扫 ────────────────────────────────────────
    def sweep(self, *, now: float | None = None, ttl_hours: float | None = None) -> SweepReport:
        """回收本轮：先对账（保险③），再把超过 TTL 的非 ``removed`` 记录收掉。

        TTL 判据用 ``updated_at``（没有心跳时等于创建时间）：批② 的长任务可以
        :meth:`LeaseStore.touch` 续期，避免把还在跑的活体当死体收掉。
        不在返回里伪造成功——收不动的记录下来，下次再试。
        """
        stamp = time.time() if now is None else float(now)
        ttl_s = float(self.ttl_hours if ttl_hours is None else ttl_hours) * 3600.0
        reconcile = self.reconcile()
        removed: list[str] = []
        kept: list[str] = []
        errors: list[str] = list(reconcile.errors)
        for record in self._store.list_all():
            if record.status == LEASE_REMOVED:
                continue
            last = float(record.updated_at or record.created_at or 0.0)
            if stamp - last <= ttl_s:
                kept.append(record.lease_id)
                continue
            with _workspace_lock(self._workspace):
                gone = self._discard(record.path)
            if not gone:
                errors.append(f"{record.lease_id}: worktree_remove_failed")
                continue
            try:
                self._store.update(record.lease_id, status=LEASE_REMOVED, now=stamp)
            except LeaseStateError as exc:  # 状态机拒收：记下来，别把清扫变成异常
                errors.append(f"{record.lease_id}: {exc}")
                continue
            removed.append(record.lease_id)
        with _workspace_lock(self._workspace):
            git_worktree_prune(self._workspace)
        return SweepReport(
            removed=tuple(removed),
            kept=tuple(kept),
            errors=tuple(errors),
            reconcile=reconcile,
        )

    # ── 保险③：启动对账 ───────────────────────────────────────────
    def reconcile(self) -> ReconcileReport:
        """对账 ``git worktree list`` 与簿记（设计 §3.3 保险③）。

        两个方向都要收：
        - **有目录无簿记**：进程死在 add 与 insert 之间 ⇒ 收录为 ``orphaned`` 后立刻
          回收（只认本 lease 根下的，别人的树一律不碰）；
        - **有簿记无目录**：人工删了目录 / 磁盘被清 ⇒ 置 ``removed``，并让
          ``git worktree prune`` 把 git 侧的管理记录一起清掉。

        非 git 工作区**显式失败**（不返回「一切正常」的空报告）：lease 语义在这里
        不成立，上层据此 fail-closed。
        """
        listed = git_worktree_list(self._workspace)
        if not listed.ok:
            raise WorktreeLeaseError(
                f"读不到 {self._workspace} 的 worktree 列表（rc={listed.returncode}）: "
                f"{listed.stderr[:400]}",
                reason="not_a_git_repo",
            )
        root = self.root
        orphaned: list[str] = []
        missing: list[str] = []
        errors: list[str] = []
        with _workspace_lock(self._workspace):
            known = {_norm(record.path): record for record in self._store.list_all()}
            for entry in listed.worktrees:
                if not _is_under(entry.path, root):
                    continue
                record = known.get(_norm(entry.path))
                if record is not None and record.status != LEASE_REMOVED:
                    continue
                lease_id = record.lease_id if record is not None else Path(entry.path).name
                if record is None:
                    stamp = time.time()
                    try:
                        self._store.create(LeaseRecord(
                            lease_id=lease_id,
                            path=entry.path,
                            workspace=str(self._workspace),
                            status=LEASE_ORPHANED,
                            base_commit=entry.head,
                            head_at_create=entry.head,
                            error="orphaned_at_reconcile",
                            created_at=stamp,
                            updated_at=stamp,
                        ))
                    except LeaseStateError as exc:
                        errors.append(f"{lease_id}: {exc}")
                        continue
                if self._discard(entry.path):
                    try:
                        self._store.update(lease_id, status=LEASE_REMOVED,
                                           error="orphaned_at_reconcile")
                    except LeaseStateError as exc:
                        errors.append(f"{lease_id}: {exc}")
                        continue
                    orphaned.append(lease_id)
                else:
                    errors.append(f"{lease_id}: worktree_remove_failed")
            for record in self._store.list_all():
                if record.status == LEASE_REMOVED:
                    continue
                if Path(record.path).exists():
                    continue
                try:
                    self._store.update(record.lease_id, status=LEASE_REMOVED,
                                       error=record.error or "dir_missing")
                except LeaseStateError as exc:
                    errors.append(f"{record.lease_id}: {exc}")
                    continue
                missing.append(record.lease_id)
            pruned = _pruned_count(git_worktree_prune(self._workspace))
        return ReconcileReport(
            orphaned=tuple(orphaned),
            missing=tuple(missing),
            pruned=pruned,
            errors=tuple(errors),
        )

    # ── 内部 ───────────────────────────────────────────────────────
    def _unused_lease_id(self) -> str:
        """取一个簿记里没出现过的 id（碰撞重试；概率上几乎不发生）。"""
        for _ in range(8):
            candidate = new_lease_id()
            if self._store.get(candidate) is None:
                return candidate
        raise WorktreeLeaseError(
            "连续 8 次 lease id 碰撞（簿记异常？）",
            reason="lease_id_collision",
        )

    def _discard(self, path: Path | str) -> bool:
        """删一个 lease 目录；返回「目录确实不在了」。"""
        if not Path(path).exists():
            return True
        result = git_worktree_remove(self._workspace, path, force=True)
        if result.ok:
            return True
        if not Path(path).exists():
            return True
        logger.warning(
            "worktree remove failed for %s (rc=%s): %s",
            path, result.returncode, result.stderr[:300],
        )
        return False


def _pruned_count(result: GitResult) -> int:
    """``git worktree prune --verbose`` 清掉的记录数。

    **实测（2026-12-14）**：``Removing worktrees/<id>: gitdir file points to
    non-existent location`` 走的是 **stderr**，不是 stdout，所以两路都数。
    """
    if not result.ok:
        return 0
    text = f"{result.stdout}\n{result.stderr}"
    return sum(1 for line in text.splitlines() if line.strip().startswith("Removing "))


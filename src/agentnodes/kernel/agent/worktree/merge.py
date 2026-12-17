"""归并：lease 产物 → 一次可审阅变更集 → 主工作区（L3，阶段 5 批③）。

设计 §3.5 / §3.6 的落点。一次归并 = **三方判据**（base / 主工作区当前 / lease 产物）
+ 一个阶段 4 的 `ChangeSet`（`source="worktree_merge"`）+ 同一个审阅闸
（`kernel/agent/changeset/gate.py`）+ 同一套 `EditBackupStore` 三段落盘。

**为什么不用 `git merge` / `git apply --3way`**：会动主工作区的 index/HEAD，而主
工作区按纪律经常有在途改动；`--3way` 还要求相关路径 index 干净，失败面更大。三方
判据是**纯函数**，可单测，不依赖 git 状态机。

**路线 A（用户 2026-12-14 拍板）**：`task.execute` 是同步工具，归并只能在工具内用
`_run_coro_in_sync` 跑「归并 + 审阅闸」——冲突当轮就回到模型，零新工具。准入门槛
（私有 loop 的 future 能否被 HTTP `respond` 唤醒）已实测通过，见
`tests/test_worktree_merge_tool.py::test_private_loop_review_is_woken_by_http_respond`。

**本模块刻意不 import `builtin_tools/file_tools.py`**：那会让
`worktree → builtin_tools.__init__ → subagent_tool → worktree` 成环
（设计 §3.2 的硬约束）。因此变更集事件载荷在这里按阶段 4 的**同形**重建（约 30 行），
落盘语义也按 `_write_patch_atomic` 的三段契约复刻（stage → 写 → confirm，任一失败
整批回滚到零落盘）。依赖只走同层 `changeset/*` 与 `builtin_tools.edit_backups`。

**哈希口径**：本模块一律用 git 的 blob id（`sha1("blob <len>\0" + content)`）——
它能与 `base` 提交里的对象**直接比对**；阶段 4 的 patch 路径用 `sha1_text`，两者
只是展示口径不同，不互相比较。
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

from agentnodes.foundation.config.settings import EnvConfig
from agentnodes.foundation.patch import unified_diff
from agentnodes.foundation.utils.git import (
    git_blob_id,
    git_changed_paths,
    git_file_blob_id,
)
from agentnodes.foundation.utils.io_utils import atomic_write_text
from agentnodes.kernel.agent.builtin_tools.edit_backups import EditBackupStore
from agentnodes.kernel.agent.changeset import gate as review_gate
from agentnodes.kernel.agent.changeset.model import (
    FILE_APPLIED,
    FILE_FAILED,
    FILE_PENDING,
    FILE_REJECTED,
    SET_APPLIED,
    SET_FAILED,
    SET_PARTIAL,
    SET_PENDING_REVIEW,
    SET_REJECTED,
    ChangeSet,
    FileChange,
    new_set_id,
    workspace_fingerprint,
)
from agentnodes.kernel.agent.changeset.store import ChangeSetStore
from agentnodes.kernel.agent.runtime.sync_bridge import _run_coro_in_sync
from agentnodes.kernel.agent.worktree.lease import (
    LEASE_ACTIVE,
    LEASE_CONFLICT,
    LEASE_DIRTY,
    LEASE_FAILED,
    LEASE_MERGING,
)

logger = logging.getLogger(__name__)

#: 变更集内容列的单文件上限（设计 §3.5）：超过或含 NUL 一律 `needs_manual`。
MAX_INLINE_BYTES = 256 * 1024

#: 事件里单文件 diff 的上限（与 file_tools.MAX_CHANGE_SET_DIFF_CHARS 同值）。
MAX_DIFF_CHARS = 8_000

#: 三方判据的四种结论（设计 §3.5 的表）。
DECISION_MERGE = "merge"
DECISION_SKIP = "skip"
DECISION_CONFLICT = "conflict"
DECISION_MANUAL = "needs_manual"

#: 落盘动作（沿用阶段 4 的 op 词表）。
OP_ADD = "add"
OP_UPDATE = "update"
OP_DELETE = "delete"

#: 归并结论（tool_result / 事件 / lease 收尾共用）。
MERGE_MERGED = "merged"
MERGE_PARTIAL = "partial"
MERGE_NOOP = "noop"
MERGE_CONFLICT = "conflict"
MERGE_REJECTED = "rejected"
MERGE_FAILED = "failed"

#: 不许进变更集的路径前缀（lease 簿记 / git 内部 / 备份目录）。
_INVISIBLE_HEADS = frozenset({".agentnodes", ".git"})


# ── 读取口径（批② 的 visible_changes 迁到这里，单一来源）────────────


def visible_changes(paths: Any) -> list[str]:
    """从 git 改动清单里滤掉「不是子 agent 产物」的路径（设计 §3.5）。

    过滤面：`.agentnodes/`（lease 簿记、变更集库、edit-backups 的锁文件）与
    `.git/`。批② 用它汇报 `changed_files`，批③ 归并用**同一个**函数——
    这些路径永远不该进变更集。
    """
    visible: list[str] = []
    for raw in paths or ():
        path = str(raw).replace("\\", "/")
        while path.startswith("./"):
            path = path[2:]
        head = path.split("/", 1)[0]
        if head in _INVISIBLE_HEADS:
            continue
        if path:
            visible.append(path)
    return visible



def _decode_text(data: bytes | None) -> str | None:
    """把文件内容解成**统一换行**的文本（None 原样返回）。

    为什么统一成 LF：落盘走 ``atomic_write_text``（文本模式，写入时按平台换行
    翻译），读侧若保留 CRLF 就会在「读 → 写回」时变成 ``\r\r\n`` —— 回滚会把文件写坏
    （实测踩到）。阶段 4 的 patch 路径一直用 ``read_text``（universal newlines）读，
    这里与它保持同一口径，同时也让 diff 里不出现 ``\r`` 噪声。
    """
    if data is None:
        return None
    return data.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")


def _is_inlineable(data: bytes) -> bool:
    """能否把内容塞进变更集内容列（文本 + 不超上限）。"""
    return b"\0" not in data and len(data) <= MAX_INLINE_BYTES


def classify_merge(
    base: str | None, ours: str | None, theirs: str | None
) -> tuple[str, str]:
    """三方判据（**纯函数**，设计 §3.5 的表逐条落地）。

    `base` = lease 基线提交里的 blob id；`ours` = 主工作区当前；`theirs` =
    lease 产物。返回 `(decision, reason)`：

    | 情形 | 结论 |
    |---|---|
    | ours == base | merge（主工作区没动过，取 lease 版本）|
    | ours == theirs | skip（无实质差异）|
    | ours ∉ {base, theirs} | conflict（主工作区被别的线改过，不猜不覆盖）|
    | base 有、ours 无、theirs 有 | conflict（`ours_deleted`）|
    | base 无、ours 无、theirs 有 | merge（新增）|
    | base 无、ours 有、theirs 有 | conflict（`created_in_both`）|
    | theirs 无（lease 删了）| merge（ours == base）或 conflict（`ours_modified`）|
    """
    if theirs is None:
        if ours is None:
            return DECISION_SKIP, "already_gone"
        if base is None:
            return DECISION_SKIP, "not_in_base"
        if ours == base:
            return DECISION_MERGE, "deleted_in_lease"
        return DECISION_CONFLICT, "ours_modified"
    if ours is None:
        if base is None:
            return DECISION_MERGE, "added"
        return DECISION_CONFLICT, "ours_deleted"
    if ours == theirs:
        return DECISION_SKIP, "identical"
    if base is None:
        return DECISION_CONFLICT, "created_in_both"
    if ours == base:
        return DECISION_MERGE, "clean"
    return DECISION_CONFLICT, "modified_in_home"


@dataclass(frozen=True)
class MergeItem:
    """一个路径的三方判据结果（判据 + 内容，落盘段只认这个）。"""

    path: str
    op: str
    decision: str
    reason: str
    base_hash: str | None = None
    ours_hash: str | None = None
    theirs_hash: str | None = None
    before_text: str | None = None
    after_text: str | None = None
    diff_text: str | None = None

    @property
    def mergeable(self) -> bool:
        return self.decision == DECISION_MERGE

    def to_conflict(self) -> dict[str, str]:
        """冲突载荷（验收口径「归并冲突有明确报错」：带三方哈希）。"""
        return {
            "path": self.path,
            "reason": self.reason,
            "base": self.base_hash or "",
            "ours": self.ours_hash or "",
            "theirs": self.theirs_hash or "",
        }


@dataclass(frozen=True)
class MergePlan:
    """一次归并的判据结论（**零写盘**，可直接单测）。"""

    items: tuple[MergeItem, ...] = ()
    base_commit: str = ""

    @property
    def mergeable(self) -> tuple[MergeItem, ...]:
        return tuple(item for item in self.items if item.decision == DECISION_MERGE)

    @property
    def conflicts(self) -> tuple[MergeItem, ...]:
        return tuple(item for item in self.items if item.decision == DECISION_CONFLICT)

    @property
    def manual(self) -> tuple[MergeItem, ...]:
        return tuple(item for item in self.items if item.decision == DECISION_MANUAL)

    @property
    def skipped(self) -> tuple[MergeItem, ...]:
        return tuple(item for item in self.items if item.decision == DECISION_SKIP)


@dataclass(frozen=True)
class MergeOutcome:
    """归并的终态（tool_result 里如实给模型看）。"""

    status: str
    merged: tuple[str, ...] = ()
    rejected: tuple[str, ...] = ()
    conflicts: tuple[dict[str, str], ...] = ()
    needs_manual: tuple[str, ...] = ()
    skipped: tuple[str, ...] = ()
    change_set_id: str | None = None
    lease_id: str = ""
    lease_retained: bool = False
    error: str | None = None

    @property
    def landed(self) -> tuple[str, ...]:
        return self.merged

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "merged": list(self.merged),
            "rejected": list(self.rejected),
            "conflicts": [dict(item) for item in self.conflicts],
            "needs_manual": list(self.needs_manual),
            "skipped": list(self.skipped),
            "change_set_id": self.change_set_id,
            "lease_id": self.lease_id,
            "lease_retained": self.lease_retained,
            "error": self.error,
        }


# ── 判据：读三方 ─────────────────────────────────────────────────────


def _read_side(root: Path, rel: str) -> tuple[bytes | None, str | None]:
    """读一侧的内容；`(content, error)` 恰有一个非空（不存在 ⇒ (None, None)）。"""
    target = root / rel
    try:
        if not target.is_file():
            return None, None
        return target.read_bytes(), None
    except OSError as exc:  # noqa: BLE001 — 读不动要如实标 needs_manual，不能当「不存在」
        return None, f"{type(exc).__name__}: {exc}"


def _safe_rel(rel: str) -> bool:
    """路径必须留在工作区内（绝对路径 / `..` 一律不认）。"""
    parts = Path(rel).parts
    return bool(parts) and not Path(rel).is_absolute() and ".." not in parts


def build_merge_plan(
    workspace: Path | str,
    lease_path: Path | str,
    *,
    base_commit: str,
    changed: Iterable[str] | None = None,
) -> MergePlan:
    """把 lease 的改动清单折成三方判据（**零写盘**）。

    `changed` 缺省时走 `git_changed_paths(lease)` —— 与批② 汇报
    `changed_files` 用的是**同一个** L4 函数，不另写一份 `git status` 解析。
    """
    workspace = Path(workspace)
    lease_path = Path(lease_path)
    raw = tuple(git_changed_paths(lease_path)) if changed is None else tuple(changed)
    items: list[MergeItem] = []
    for rel in visible_changes(raw):
        if not _safe_rel(rel):
            items.append(MergeItem(
                path=rel, op=OP_UPDATE, decision=DECISION_MANUAL,
                reason="path_outside_workspace",
            ))
            continue
        theirs, theirs_err = _read_side(lease_path, rel)
        ours, ours_err = _read_side(workspace, rel)
        base_hash = git_blob_id(workspace, base_commit, rel)
        if theirs_err or ours_err:
            items.append(MergeItem(
                path=rel, op=OP_UPDATE, decision=DECISION_MANUAL,
                reason="unreadable", base_hash=base_hash,
                ours_hash=git_file_blob_id(workspace, rel),
                theirs_hash=git_file_blob_id(lease_path, rel),
            ))
            continue

        ours_hash = git_file_blob_id(workspace, rel)
        theirs_hash = git_file_blob_id(lease_path, rel)
        decision, reason = classify_merge(base_hash, ours_hash, theirs_hash)
        op = (
            OP_DELETE if theirs is None
            else OP_ADD if ours is None
            else OP_UPDATE
        )
        if decision == DECISION_MERGE:
            for side in (ours, theirs):
                if side is not None and not _is_inlineable(side):
                    decision, reason = DECISION_MANUAL, "binary_or_too_large"
                    break

        if decision != DECISION_MERGE:
            items.append(MergeItem(
                path=rel, op=op, decision=decision, reason=reason,
                base_hash=base_hash, ours_hash=ours_hash,
                theirs_hash=theirs_hash,
            ))
            continue
        before_text = _decode_text(ours)
        after_text = _decode_text(theirs)
        items.append(MergeItem(
            path=rel, op=op, decision=decision, reason=reason,
            base_hash=base_hash, ours_hash=ours_hash,
            theirs_hash=theirs_hash,
            before_text=before_text, after_text=after_text,
            diff_text=unified_diff(before_text, after_text, path=rel),
        ))
    return MergePlan(items=tuple(items), base_commit=base_commit)


# ── 变更集与事件 ────────────────────────────────────────────────────


def build_change_set(
    ctx: Any, workspace: Path, plan: MergePlan, *, lease_id: str
) -> ChangeSet:
    """只把**可归并**的文件装成变更集。

    冲突 / `needs_manual` 不进来 —— 它们不落盘，让用户批准一个注定不落盘的文件
    只会制造误解（它们改在 tool_result 的 `conflicts` / `needs_manual` 里如实报出）。
    """
    changes = tuple(
        FileChange(
            path=item.path,
            op=item.op,
            before_hash=item.ours_hash,
            after_hash=item.theirs_hash,
            before_content=item.before_text,
            after_content=item.after_text,
            diff_text=item.diff_text,
            status=FILE_PENDING,
        )
        for item in plan.mergeable
    )
    return ChangeSet(
        set_id=new_set_id(),
        workspace_id=workspace_fingerprint(workspace),
        source="worktree_merge",
        status=SET_PENDING_REVIEW,
        created_at=time.time(),
        changes=changes,
        session_id=getattr(ctx, "session_id", None),
        tool_call_id=getattr(ctx, "tool_call_id", None),
        extra={"lease_id": lease_id, "base_commit": plan.base_commit},
    )


def _change_set_files(
    change_set: ChangeSet,
    *,
    applied: Iterable[str] = (),
    rejected: Iterable[str] = (),
    failed: Iterable[str] = (),
    versions: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    """逐文件事件载荷（与阶段 4 `_change_set_files` 同形）。"""
    versions = versions or {}
    applied_set, rejected_set, failed_set = set(applied), set(rejected), set(failed)
    files: list[dict[str, Any]] = []
    for change in change_set.changes:
        if change.path in applied_set:
            status, error = FILE_APPLIED, change.error
        elif change.path in failed_set:
            status, error = FILE_FAILED, "write failed; batch rolled back"
        elif change.path in rejected_set:
            status, error = FILE_REJECTED, "not approved"
        else:
            status, error = change.status, change.error
        diff_text = change.diff_text
        if diff_text and len(diff_text) > MAX_DIFF_CHARS:
            diff_text = diff_text[:MAX_DIFF_CHARS] + "\n... (truncated)"
        files.append({
            "path": change.path,
            "op": change.op,
            "status": status,
            "diff_text": diff_text,
            "before_hash": change.before_hash,
            "after_hash": change.after_hash,
            "backup_version_id": versions.get(change.path)
            or change.backup_version_id,
            "error": error or None,
            "comment": change.comment,
        })
    return files


def _emit_change_set(
    ctx: Any,
    change_set: ChangeSet,
    kind: str,
    *,
    status: str | None = None,
    files: list[dict[str, Any]] | None = None,
) -> None:
    """发 `change_set` / `change_set_decided`（best-effort，同阶段 4 载荷）。

    载荷与 `file_tools.change_set_event_payload` **逐字同形**（模块 docstring 已
    说明为何不复用那个函数：跨模块 import 会成环）。
    """
    emit = getattr(ctx, "emit_event", None)
    if emit is None:
        return
    try:
        emit(kind, {
            "id": change_set.set_id,
            "type": "change_set",
            "set_id": change_set.set_id,
            "source": change_set.source,
            "status": status or change_set.status,
            "files": (
                files if files is not None else _change_set_files(change_set)
            ),
            "message_id": getattr(ctx, "message_id", "") or "",
        })
    except Exception:  # noqa: BLE001 — worktree 归并 change_set 事件发射失败只 warning：不影响归并结论
        logger.warning("worktree merge change_set emit failed: %s",
                       change_set.set_id, exc_info=True)


def _record_change_set(workspace: Path, change_set: ChangeSet) -> ChangeSetStore | None:
    """登记变更集；簿记失败**不阻断**已批准的归并（返回 None + warning）。"""
    try:
        store = ChangeSetStore(workspace)
        store.create(change_set)
        return store
    except Exception:  # noqa: BLE001 — 簿记故障不能把已批准的落盘变成失败
        logger.warning("worktree merge change_set record failed: %s",
                       change_set.set_id, exc_info=True)
        return None


def _finalize_change_set(
    store: ChangeSetStore | None,
    set_id: str | None,
    *,
    applied: Iterable[str] = (),
    rejected: Iterable[str] = (),
    failed: Iterable[str] = (),
    versions: dict[str, str] | None = None,
    status: str,
) -> None:
    """回填逐文件结论与终态（同阶段 4；失败只记 warning）。"""
    if store is None or set_id is None:
        return
    versions = versions or {}
    try:
        for path in applied:
            store.set_file_status(
                set_id, path, FILE_APPLIED,
                backup_version_id=versions.get(path),
            )
        for path in rejected:
            store.set_file_status(set_id, path, FILE_REJECTED, error="not approved")
        for path in failed:
            store.set_file_status(
                set_id, path, FILE_FAILED, error="write failed; batch rolled back"
            )
        store.set_status(set_id, status)
    except Exception:  # noqa: BLE001 — 终态回填失败不撤销已写内容
        logger.warning("worktree merge change_set update failed: %s", set_id,
                       exc_info=True)


# ── 落盘：stage → 写 → confirm（任一失败整批回滚到零落盘）──────────────


def _apply_writes(
    workspace: Path, store: EditBackupStore, items: Iterable[MergeItem]
) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    """按序写盘；任一步**任何异常** ⇒ 还原已写文件 + 丢弃全部 staged。

    为什么捕 `Exception` 而不是 `OSError`：落盘段还会碰备份库（SQLite）与
    内容校验（`ValueError` / `TypeError`），只捕 `OSError` 会在写了若干文件
    后逃逸、留下**部分落盘**（与阶段 4 `_apply_patch_writes` 同一理由）。
    """
    written: list[dict[str, Any]] = []
    staged: list[tuple[str, str]] = []
    current: MergeItem | None = None
    try:
        for item in items:
            current = item
            target = workspace / item.path
            if item.op == OP_ADD:
                target.parent.mkdir(parents=True, exist_ok=True)
                atomic_write_text(target, item.after_text or "")
                written.append({
                    "path": item.path, "op": item.op, "target": target,
                    "before": None, "version_id": None,
                })
                continue
            meta = store.stage(
                item.path,
                item.before_text or "",
                after_hash=item.theirs_hash,
            )
            staged.append((item.path, meta["version_id"]))
            if item.op == OP_DELETE:
                target.unlink()
            else:
                atomic_write_text(target, item.after_text or "")
            written.append({
                "path": item.path, "op": item.op, "target": target,
                "before": item.before_text, "version_id": meta["version_id"],
            })
    except Exception as exc:  # noqa: BLE001 — 落盘阶段任何异常都必须回滚
        rollback_errors = _rollback(written, staged, store)
        return written, {
            "path": current.path if current is not None else "",
            "error": f"{type(exc).__name__}: {exc}",
            "rollback_errors": rollback_errors,
        }
    return written, None


def _rollback(
    written: list[dict[str, Any]],
    staged: list[tuple[str, str]],
    store: EditBackupStore,
) -> list[str]:
    """把已写文件还原为改前内容（add 则删除），并丢弃全部 staged 版本。"""
    errors: list[str] = []
    for item in reversed(written):
        target = item["target"]
        try:
            if item["before"] is None:
                target.unlink(missing_ok=True)
            else:
                atomic_write_text(target, item["before"])
        except Exception as exc:  # noqa: BLE001 —— 回滚写回文件失败记入 errors 并继续处理其余文件：不能中断回滚
            errors.append(f"{item['path']}: {type(exc).__name__}: {exc}")
    for rel, version_id in staged:
        try:
            store.discard(rel, version_id)
        except Exception as exc:  # noqa: BLE001 —— 回滚丢弃 staged 版本失败记入 errors：别吞成静默幻影版本
            errors.append(f"{rel}: {type(exc).__name__}: {exc}")
    return errors


def _confirm_writes(
    workspace: Path, store: EditBackupStore, written: list[dict[str, Any]]
) -> tuple[dict[str, str], list[dict[str, Any]]]:
    """写成功后逐个 confirm（纳入 index + 裁剪）；失败如实收集，不回滚。"""
    versions: dict[str, str] = {}
    errors: list[dict[str, Any]] = []
    for item in written:
        version_id = item["version_id"]
        if not version_id:
            continue
        rel = Path(item["target"]).relative_to(workspace).as_posix()
        try:
            store.confirm(rel, version_id)
            versions[item["path"]] = version_id
        except Exception as exc:  # noqa: BLE001 — 已写文件不回滚，版本登记失败如实上报
            errors.append({
                "path": item["path"],
                "staged_version": version_id,
                "error": f"{type(exc).__name__}: {exc}",
            })
    return versions, errors


# ── 审阅裁决 ────────────────────────────────────────────────────────


def review_enabled() -> bool:
    """归并是否走审阅闸（`AGENTNODES_WORKTREE_REVIEW`，默认 1）。

    `0` 只给测试 / 无审批通道的脚本用 —— 设计 §7.2 明确「不作生产开关」。
    """
    value = EnvConfig.current().get_int("AGENTNODES_WORKTREE_REVIEW")
    return True if value is None else int(value) != 0


def _ask_review(ctx: Any, change_set: ChangeSet) -> tuple[frozenset[str] | None, str | None]:
    """在同步工具里阻塞等审阅闸（路线 A）。

    返回 `(approved, error)`：`approved is None` ⇒ 这条路径**没有**审阅通道，
    调用方必须 fail-closed（归并一律审阅，用户 2026-12-14 口径）。
    """
    try:
        return _run_coro_in_sync(review_gate.request_review(ctx, change_set))
    except Exception as exc:  # noqa: BLE001 — 审阅通道故障必须上报，不能静默放行
        logger.warning("worktree merge review failed for %s", change_set.set_id,
                       exc_info=True)
        return None, f"review channel error: {type(exc).__name__}: {exc}"


# ── 主流程 ──────────────────────────────────────────────────────────


def _begin_merge(coordinator: Any, lease_id: str) -> None:
    """把 lease 推进到 ``merging``（设计 §3.3 的轨迹：active → dirty → merging）。

    为什么不能一步到位：``active -> merging`` 不是合法迁移 —— 状态机把 ``dirty``
    当作「子 agent 真的写过」的判据，跳过它等于放弃「回收靠状态推进」这条记账
    （批① 的设计取舍）。批② 没标 dirty，批③ 在归并入口补上这一步。
    """
    record = coordinator.record(lease_id)
    if record is not None and record.status == LEASE_ACTIVE:
        coordinator.mark(lease_id, LEASE_DIRTY)
    coordinator.mark(lease_id, LEASE_MERGING)


def _release_lease(coordinator: Any, outcome: MergeOutcome) -> MergeOutcome:
    """按归并结论收尾 lease（用户口径：成功即删、失败或冲突保留 24h）。"""
    retained = outcome.status in {
        MERGE_PARTIAL, MERGE_CONFLICT, MERGE_REJECTED, MERGE_FAILED,
    } or bool(outcome.needs_manual)
    try:
        if retained:
            target = LEASE_FAILED if outcome.status == MERGE_FAILED else LEASE_CONFLICT
            coordinator.release(
                outcome.lease_id, status=target,
                error=outcome.error or outcome.status,
            )
        else:
            coordinator.release(outcome.lease_id)
    except Exception:  # noqa: BLE001 — 收不动交给保险②（sweep），不改写归并结论
        logger.warning("lease %s 归并后收尾失败（交给 TTL sweep）",
                       outcome.lease_id, exc_info=True)
        return outcome
    return MergeOutcome(**{**outcome.__dict__, "lease_retained": retained})


def merge_lease(
    ctx: Any,
    coordinator: Any,
    lease: Any,
    *,
    changed: Iterable[str] | None = None,
) -> MergeOutcome:
    """把一支 lease 的产物归并回主工作区（含审阅闸与 lease 收尾）。

    调用方只在「子 agent 成功且有改动」时进来；失败路径直接 `release(FAILED)`。
    本函数**不抛**：任何异常都折成 `status=failed` 并保留 lease（现场不丢）。
    """
    workspace = Path(coordinator.workspace)
    lease_id = lease.lease_id
    base_commit = getattr(lease, "base_commit", "") or ""
    try:
        plan = build_merge_plan(
            workspace, lease.path, base_commit=base_commit, changed=changed,
        )
    except Exception as exc:  # noqa: BLE001 — 判据本身失败也要留下可解释结论
        logger.warning("worktree merge plan failed for %s", lease_id, exc_info=True)
        return _release_lease(coordinator, MergeOutcome(
            status=MERGE_FAILED, lease_id=lease_id,
            error=f"merge plan failed: {type(exc).__name__}: {exc}",
        ))

    conflicts = tuple(item.to_conflict() for item in plan.conflicts)
    manual = tuple(item.path for item in plan.manual)
    skipped = tuple(item.path for item in plan.skipped)

    if not plan.mergeable:
        # 没东西可落盘：全 skip ⇒ 收掉；有冲突 / needs_manual ⇒ 留现场
        if not (conflicts or manual):
            return _release_lease(coordinator, MergeOutcome(
                status=MERGE_NOOP, skipped=skipped, lease_id=lease_id,
            ))
        # 与真正走归并的路径保持同一条状态轨迹（见 _begin_merge）。
        _begin_merge(coordinator, lease_id)
        return _release_lease(coordinator, MergeOutcome(
            status=MERGE_CONFLICT, conflicts=conflicts, needs_manual=manual,
            skipped=skipped, lease_id=lease_id, error="merge_conflict",
        ))

    _begin_merge(coordinator, lease_id)
    change_set = build_change_set(ctx, workspace, plan, lease_id=lease_id)
    store = _record_change_set(workspace, change_set)
    _emit_change_set(ctx, change_set, "change_set")

    if review_enabled():
        approved, review_error = _ask_review(ctx, change_set)
        if review_error is not None or approved is None:
            # 无审阅通道 / 通道故障 ⇒ 零落盘（fail-closed），lease 保留现场
            error = review_error or (
                "merge requires per-file review but this execution path has no "
                "approval channel; nothing was written"
            )
            paths = [c.path for c in change_set.changes]
            _finalize_change_set(store, change_set.set_id, failed=paths,
                                 status=SET_FAILED)
            _emit_change_set(ctx, change_set, "change_set_decided",
                             status=SET_FAILED,
                             files=_change_set_files(change_set, failed=paths))
            return _release_lease(coordinator, MergeOutcome(
                status=MERGE_FAILED, conflicts=conflicts, needs_manual=manual,
                skipped=skipped, change_set_id=change_set.set_id,
                lease_id=lease_id, error=error,
            ))
    else:
        approved = frozenset(item.path for item in plan.mergeable)

    todo = [item for item in plan.mergeable if item.path in approved]
    rejected = [item.path for item in plan.mergeable if item.path not in approved]

    if not todo:
        _finalize_change_set(store, change_set.set_id, rejected=rejected,
                             status=SET_REJECTED)
        _emit_change_set(ctx, change_set, "change_set_decided",
                         status=SET_REJECTED,
                         files=_change_set_files(change_set, rejected=rejected))
        return _release_lease(coordinator, MergeOutcome(
            status=MERGE_REJECTED, rejected=tuple(rejected),
            conflicts=conflicts, needs_manual=manual, skipped=skipped,
            change_set_id=change_set.set_id, lease_id=lease_id,
            error="no files were approved",
        ))

    backup_store = EditBackupStore(workspace)
    written, failure = _apply_writes(workspace, backup_store, todo)
    if failure is not None:
        paths = [c.path for c in change_set.changes]
        _finalize_change_set(store, change_set.set_id, failed=paths,
                             status=SET_FAILED)
        _emit_change_set(ctx, change_set, "change_set_decided", status=SET_FAILED,
                         files=_change_set_files(change_set, failed=paths))
        return _release_lease(coordinator, MergeOutcome(
            status=MERGE_FAILED, conflicts=conflicts, needs_manual=manual,
            skipped=skipped, change_set_id=change_set.set_id, lease_id=lease_id,
            error=(
                f"merge write failed at {failure['path']}: {failure['error']}; "
                "the batch was rolled back — no file was written"
            ),
        ))

    versions, confirm_errors = _confirm_writes(workspace, backup_store, written)
    applied = [item["path"] for item in written]
    set_status = SET_APPLIED if not (rejected or confirm_errors) else SET_PARTIAL
    _finalize_change_set(
        store, change_set.set_id, applied=applied, rejected=rejected,
        versions=versions, status=set_status,
    )
    _emit_change_set(ctx, change_set, "change_set_decided", status=set_status,
                     files=_change_set_files(change_set, applied=applied,
                                             rejected=rejected, versions=versions))

    merge_status = (
        MERGE_CONFLICT if (conflicts or manual)
        else MERGE_PARTIAL if rejected
        else MERGE_MERGED
    )
    return _release_lease(coordinator, MergeOutcome(
        status=merge_status, merged=tuple(applied), rejected=tuple(rejected),
        conflicts=conflicts, needs_manual=manual, skipped=skipped,
        change_set_id=change_set.set_id, lease_id=lease_id,
        error="merge_conflict" if conflicts else None,
    ))


__all__ = [
    "DECISION_CONFLICT",
    "DECISION_MANUAL",
    "DECISION_MERGE",
    "DECISION_SKIP",
    "MAX_INLINE_BYTES",
    "MERGE_CONFLICT",
    "MERGE_FAILED",
    "MERGE_MERGED",
    "MERGE_NOOP",
    "MERGE_PARTIAL",
    "MERGE_REJECTED",
    "MergeItem",
    "MergeOutcome",
    "MergePlan",
    "build_change_set",
    "build_merge_plan",
    "classify_merge",
    "merge_lease",
    "review_enabled",
    "visible_changes",
]

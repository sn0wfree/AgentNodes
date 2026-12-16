"""变更集回退（L3）：把一次变更集里**已落盘**的文件回退到改前状态。

权威来源是 ``edit-backups`` 版本链（设计 §4.3.6）：每个 ``FileChange`` 的
``backup_version_id`` 指向写前那份快照，回退时读它而不是用变更集里的
``before_content`` 副本（副本只在前者为空时兜底）。冲突判定沿用
``restore_file`` 的 ``after_hash`` 语义：当前内容 != 改后哈希 ⇒ 已被人改动 ⇒
**拒绝**（除非 ``force``）。文件缺失只有 ``update`` 型变更才算冲突：
``op="delete"`` 的变更落盘后文件本就该消失，回退要做的正是把它写回来
（2026-12-14 复核修正：旧实现一律判 ``file_missing`` ⇒ 删除型变更集在界面上
回退不了）。

回退**本身也登记一个变更集**（``source="restore"``）⇒ 「回退动作可审阅」
（阶段 4 验收口径）。回退逐文件独立、失败如实上报：目标是「恢复已知内容」，
某个文件冲突不应挡住其余文件——这是审阅 UI 的逐文件交互语义，与 patch 落盘的
「全或无」不同。

结构（R-007 复杂度）：单文件的两条路径（``add`` 的回退 = 删文件、其余 = 按版本
链写回）各自成函数，主流程只做「解析路径 → 分派 → 汇总登记」，避免把全部
分支摊在一个函数里超过 C901 阈值。
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from agentnodes.foundation.patch import unified_diff
from agentnodes.foundation.utils.io_utils import atomic_write_text
from agentnodes.kernel.agent.builtin_tools import edit_backups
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
from agentnodes.kernel.agent.changeset.store import ChangeSetStore

logger = logging.getLogger(__name__)

CONFLICT_MODIFIED = "modified_after_change"
CONFLICT_MISSING = "file_missing"
CONFLICT_NO_BEFORE = "no_before_content"
CONFLICT_PATH = "path_outside_workspace"
CONFLICT_UNREADABLE = "unreadable"


@dataclass(frozen=True)
class RevertOutcome:
    """一次变更集回退的结果（逐文件：已回退 / 冲突 / 出错）。"""

    status: str
    change_set_id: Optional[str]
    reverted: tuple[str, ...] = ()
    conflicts: tuple[dict[str, Any], ...] = ()
    errors: tuple[dict[str, Any], ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "change_set_id": self.change_set_id,
            "reverted": list(self.reverted),
            "conflicts": [dict(item) for item in self.conflicts],
            "errors": [dict(item) for item in self.errors],
        }


@dataclass
class _RevertState:
    """逐文件累积的结论（回退是逐文件独立的，所以边做边记）。"""

    reverted: list[str] = field(default_factory=list)
    conflicts: list[dict[str, Any]] = field(default_factory=list)
    errors: list[dict[str, Any]] = field(default_factory=list)
    new_changes: list[FileChange] = field(default_factory=list)


def _resolve(workspace: Path, rel: str) -> Optional[Path]:
    """工作区内的绝对路径；越界返回 None（DB 里的路径只在写入时校验过）。"""
    try:
        target = (workspace / rel).resolve()
        target.relative_to(workspace.resolve())
    except (ValueError, OSError):
        return None
    return target


def _read_current(target: Path) -> tuple[Optional[str], Optional[str]]:
    """返回 ``(内容, 错误)``；文件不存在 ⇒ ``(None, None)``。"""
    if not target.exists():
        return None, None
    if not target.is_file():
        return None, "not a regular file"
    try:
        return target.read_text(encoding="utf-8"), None
    except (OSError, UnicodeDecodeError) as exc:
        return None, f"{type(exc).__name__}: {exc}"


def _version_content(
    workspace: Path, rel: str, version_id: Optional[str]
) -> Optional[str]:
    """从版本链读回退目标内容（校验 backup_hash）；不可用 ⇒ None。"""
    if not version_id:
        return None
    try:
        versions = edit_backups.list_versions(workspace, rel)
    except OSError:
        return None
    target = next((item for item in versions if item.get("version_id") == version_id), None)
    if target is None:
        return None
    try:
        return edit_backups.read_version_content(workspace, target)
    except (OSError, UnicodeDecodeError):
        return None


def _conflict(
    state: _RevertState, path: str, reason: str, detail: str
) -> None:
    state.conflicts.append({"path": path, "reason": reason, "detail": detail})


def _changed_since_write(current: Optional[str], after_hash: Optional[str]) -> bool:
    """当前内容是否已偏离「写入完成后」的哈希（无哈希 ⇒ 判不了，按未偏离）。"""
    if current is None or not after_hash:
        return False
    return edit_backups.sha1_text(current) != after_hash


def _revert_added(
    state: _RevertState, change: FileChange, target: Path, *, force: bool
) -> None:
    """``op="add"`` 的回退 = 删掉变更集创建的文件。"""
    current, read_error = _read_current(target)
    if read_error is not None:
        _conflict(state, change.path, CONFLICT_UNREADABLE, read_error)
        return
    if current is None:
        return  # 文件已经不在了 ⇒ 目标态已达成
    if not force and _changed_since_write(current, change.after_hash):
        _conflict(
            state, change.path, CONFLICT_MODIFIED,
            "file changed after the change set was applied",
        )
        return
    try:
        target.unlink()
    except OSError as exc:
        state.errors.append({"path": change.path, "error": str(exc)})
        return
    state.reverted.append(change.path)
    state.new_changes.append(FileChange(
        path=change.path,
        op="delete",
        before_hash=edit_backups.sha1_text(current),
        before_content=current,
        diff_text=unified_diff(current, "", path=change.path),
        status=FILE_APPLIED,
    ))


def _write_restored(
    state: _RevertState,
    change: FileChange,
    target: Path,
    current: Optional[str],
    restored: str,
    backup_store: edit_backups.EditBackupStore,
) -> None:
    """把回退内容原子写回（写前留快照，失败丢弃 staged 并如实报错）。"""
    staged = None
    try:
        if current is not None:
            staged = backup_store.stage(
                change.path, current,
                after_hash=edit_backups.sha1_text(restored),
            )
        target.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_text(target, restored, mode=0o644)
        if staged is not None:
            backup_store.confirm(change.path, staged["version_id"])
    except Exception as exc:  # noqa: BLE001 — 单文件失败不能吞成静默半回退
        if staged is not None:
            try:
                backup_store.discard(change.path, staged["version_id"])
            except Exception:  # noqa: BLE001 — 回滚时备份丢弃失败只 warning：不掩盖原始回滚错误
                logger.warning("revert discard failed", exc_info=True)
        state.errors.append({
            "path": change.path,
            "error": f"{type(exc).__name__}: {exc}",
        })
        return
    state.reverted.append(change.path)
    state.new_changes.append(FileChange(
        path=change.path,
        # 回退把不存在的文件写回来 ⇒ 这份回退记录是 ``add``（UI 上不该显示
        # update：那是「改已有文件」的语义）。
        op="add" if current is None else "update",
        before_hash=edit_backups.sha1_text(current or ""),
        after_hash=edit_backups.sha1_text(restored),
        before_content=current,
        after_content=restored,
        diff_text=unified_diff(current, restored, path=change.path),
        backup_version_id=staged["version_id"] if staged else None,
        status=FILE_APPLIED,
    ))


def _revert_updated(
    state: _RevertState,
    change: FileChange,
    target: Path,
    workspace: Path,
    backup_store: edit_backups.EditBackupStore,
    *,
    force: bool,
) -> None:
    """``update`` / ``delete`` 的回退 = 把版本链里的内容写回去。"""
    restored = _version_content(workspace, change.path, change.backup_version_id)
    if restored is None:
        restored = change.before_content
    if restored is None:
        _conflict(
            state, change.path, CONFLICT_NO_BEFORE,
            "no version-chain content and no snapshot copy",
        )
        return
    current, read_error = _read_current(target)
    if read_error is not None:
        _conflict(state, change.path, CONFLICT_UNREADABLE, read_error)
        return
    if current is None and not force and change.op != "delete":
        # ``op="delete"`` 的变更落盘后，文件消失正是**期望态**（变更就是删它）
        # ⇒ 回退 = 把内容写回去，不是冲突。只有 ``update`` 型变更的文件凭空
        # 消失才需要 force（内容已被别处改动，写回会盖掉未知内容）。
        _conflict(
            state, change.path, CONFLICT_MISSING,
            "file is gone; pass force=true to recreate it",
        )
        return
    if not force and _changed_since_write(current, change.after_hash):
        _conflict(
            state, change.path, CONFLICT_MODIFIED,
            "file changed after the change set was applied",
        )
        return
    _write_restored(state, change, target, current, restored, backup_store)


def _record_revert(
    workspace: Path, store: ChangeSetStore, change_set: ChangeSet, state: _RevertState
) -> tuple[str, Optional[str]]:
    """把回退动作登记成新变更集。返回 ``(状态, 新 set_id)``。"""
    if not state.reverted:
        return SET_REJECTED, None
    status = SET_APPLIED if not (state.conflicts or state.errors) else SET_PARTIAL
    new_set = ChangeSet(
        set_id=new_set_id(),
        workspace_id=workspace_fingerprint(workspace),
        source="restore",
        status=status,
        created_at=time.time(),
        changes=tuple(state.new_changes),
        session_id=change_set.session_id,
        tool_call_id=change_set.tool_call_id,
    )
    try:
        store.create(new_set)
        return status, new_set.set_id
    except Exception:  # noqa: BLE001 — 簿记失败不撤销已完成的回退
        logger.warning("revert change set record failed", exc_info=True)
        return status, None


def revert_change_set(
    workspace: Path | str,
    set_id: str,
    *,
    force: bool = False,
    store: Optional[ChangeSetStore] = None,
) -> Optional[RevertOutcome]:
    """回退一个变更集里所有 ``applied`` 的文件（冲突即拒，除非 force）。

    返回 ``None`` = 变更集不存在；否则逐文件结论 + 新登记的变更集 id。
    """
    workspace = Path(workspace)
    store = store or ChangeSetStore(workspace)
    change_set = store.get(set_id)
    if change_set is None:
        return None

    applicable = [c for c in change_set.changes if c.status == FILE_APPLIED]
    if not applicable:
        return RevertOutcome(status="nothing_to_revert", change_set_id=None)

    backup_store = edit_backups.EditBackupStore(workspace)
    state = _RevertState()
    for change in applicable:
        target = _resolve(workspace, change.path)
        if target is None:
            _conflict(
                state, change.path, CONFLICT_PATH,
                "stored path escapes the workspace",
            )
            continue
        if change.op == "add":
            _revert_added(state, change, target, force=force)
        else:
            _revert_updated(
                state, change, target, workspace, backup_store, force=force
            )

    status, recorded = _record_revert(workspace, store, change_set, state)
    return RevertOutcome(
        status=status,
        change_set_id=recorded,
        reverted=tuple(state.reverted),
        conflicts=tuple(state.conflicts),
        errors=tuple(state.errors),
    )

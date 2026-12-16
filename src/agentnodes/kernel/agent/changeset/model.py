"""变更集模型（L3）：agent 一次「改动尝试」的聚合视图。

**变更集 ≠ 事件 ≠ 版本链**（设计 §3.1）：变更集是有状态、需审批的聚合，
引用版本链（每文件一个 ``backup_version_id``）但**不复制**版本链；不进
``event_log``，也不进会话主链。

状态机（变更集级）：``draft → pending_review → applied | partial | rejected | failed``；
逐文件：``pending → approved | rejected → applied | failed``。
"""
from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

#: 逐文件状态。
FILE_PENDING = "pending"
FILE_APPROVED = "approved"
FILE_REJECTED = "rejected"
FILE_APPLIED = "applied"
FILE_FAILED = "failed"
FILE_STATUSES = frozenset(
    {FILE_PENDING, FILE_APPROVED, FILE_REJECTED, FILE_APPLIED, FILE_FAILED}
)

#: 变更集状态。
SET_DRAFT = "draft"
SET_PENDING_REVIEW = "pending_review"
SET_APPLIED = "applied"
SET_REJECTED = "rejected"
SET_PARTIAL = "partial"
SET_FAILED = "failed"
SET_STATUSES = frozenset(
    {SET_DRAFT, SET_PENDING_REVIEW, SET_APPLIED, SET_REJECTED, SET_PARTIAL, SET_FAILED}
)

#: 来源：谁发起的这批改动（patch / write / edit / restore / worktree_merge）。
#: ``worktree_merge`` 是阶段 5 批③ 的归并（一支 lease 的产物经审阅落到主工作区）；
#: 读 ``source`` 做分支的前端/脚本必须容错（前端只做展示）。
SOURCES = frozenset({"patch", "write", "edit", "restore", "worktree_merge"})


@dataclass(frozen=True)
class FileChange:
    """变更集里的一个文件条目（内容快照 + 回退锚点 + 审批状态）。"""

    path: str
    op: str
    before_hash: Optional[str] = None
    after_hash: Optional[str] = None
    before_content: Optional[str] = None
    after_content: Optional[str] = None
    diff_text: Optional[str] = None
    backup_version_id: Optional[str] = None
    status: str = FILE_PENDING
    error: Optional[str] = None
    comment: Optional[str] = None  # Q6：批注列预留，本轮不做 UI

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "op": self.op,
            "before_hash": self.before_hash,
            "after_hash": self.after_hash,
            "diff_text": self.diff_text,
            "backup_version_id": self.backup_version_id,
            "status": self.status,
            "error": self.error,
            "comment": self.comment,
        }


@dataclass(frozen=True)
class ChangeSet:
    """一次改动尝试的聚合（身份 + 来源 + 状态 + 逐文件结论）。"""

    set_id: str
    workspace_id: str
    source: str
    status: str
    created_at: float
    changes: tuple[FileChange, ...] = ()
    session_id: Optional[str] = None
    attempt_id: Optional[str] = None
    tool_call_id: Optional[str] = None
    updated_at: float = 0.0
    extra: dict[str, Any] = field(default_factory=dict)

    def file(self, path: str) -> Optional[FileChange]:
        for change in self.changes:
            if change.path == path:
                return change
        return None

    def to_dict(self) -> dict[str, Any]:
        return {
            "set_id": self.set_id,
            "workspace_id": self.workspace_id,
            "source": self.source,
            "status": self.status,
            "session_id": self.session_id,
            "attempt_id": self.attempt_id,
            "tool_call_id": self.tool_call_id,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "changes": [c.to_dict() for c in self.changes],
        }


def new_set_id() -> str:
    """新的变更集 id（uuid4 hex，与 edit_backups 的 version_id 同形态）。"""
    return uuid.uuid4().hex


def workspace_fingerprint(workspace: Path | str) -> str:
    """工作区路径指纹（防跨工作区回退；只做字符串指纹，不解析 symlink）。"""
    return hashlib.sha1(str(Path(workspace).resolve()).encode("utf-8")).hexdigest()

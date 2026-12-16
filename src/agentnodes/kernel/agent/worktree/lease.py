"""lease 状态机与记录形状（L3，阶段 5 批①）。

一次委派 = 一个 lease：一个 detached HEAD 的 git worktree + 一行簿记。本模块
只管**状态语义**（谁能转到谁、哪些状态占并发额）与**记录形状**；落盘在
``store.py``，建/删在 ``coordinator.py``。

状态机照设计 §3.3 的图逐条落地：

    created ──▶ active ──▶ dirty ──▶ merging ──▶ merged ──▶ removed
                  │          │          └────▶ conflict ──▶ retained ──▶ removed
                  │          └────────────▶ failed ──▶ retained ──▶ removed
                  └───────────────────────────────────────────────────▶ removed
    orphaned（进程被杀 / 目录残留）──▶ removed

**为什么严格校验迁移**：回收靠状态推进记账 —— 允许 ``merged → active`` 这类
倒退，TTL 清扫会把已回收的树当成活的重新计时，泄漏就再也不被发现（§7 R1）。
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

#: 目录已建、簿记未交付（acquire 的瞬态；进程死在这里会留下孤儿）。
LEASE_CREATED = "created"
#: 已交付给子 agent（目录 + 簿记都在）。
LEASE_ACTIVE = "active"
#: 子 agent 写过文件（批② 接线）。
LEASE_DIRTY = "dirty"
#: 正在归并回主工作区（批③ 接线）。
LEASE_MERGING = "merging"
#: 已归并（目录可删）。
LEASE_MERGED = "merged"
#: 归并有冲突（保留现场，等人工看）。
LEASE_CONFLICT = "conflict"
#: 子 agent 失败（保留现场）。
LEASE_FAILED = "failed"
#: 到期前保留的收尾态（失败 / 冲突 / 收不动）。
LEASE_RETAINED = "retained"
#: 目录与簿记都已清（终态）。
LEASE_REMOVED = "removed"
#: 有目录无簿记（进程被杀），等对账 / TTL 回收。
LEASE_ORPHANED = "orphaned"

LEASE_STATUSES = frozenset({
    LEASE_CREATED,
    LEASE_ACTIVE,
    LEASE_DIRTY,
    LEASE_MERGING,
    LEASE_MERGED,
    LEASE_CONFLICT,
    LEASE_FAILED,
    LEASE_RETAINED,
    LEASE_REMOVED,
    LEASE_ORPHANED,
})

#: 「没收尾」的状态：占并发额，也是 TTL 清扫与对账的作用面。
LIVE_STATUSES = frozenset({LEASE_CREATED, LEASE_ACTIVE, LEASE_DIRTY, LEASE_MERGING})

#: 需要**保留目录**等人工检查的状态（TTL 到期才回收，§3.9）。
RETAINED_STATUSES = frozenset({LEASE_FAILED, LEASE_RETAINED, LEASE_CONFLICT})

#: 合法迁移表：键 = 源状态，值 = 可去的目标状态。终态是空集。
ALLOWED_TRANSITIONS: dict[str, frozenset[str]] = {
    LEASE_CREATED: frozenset({LEASE_ACTIVE, LEASE_FAILED, LEASE_ORPHANED, LEASE_REMOVED}),
    LEASE_ACTIVE: frozenset({LEASE_DIRTY, LEASE_FAILED, LEASE_RETAINED, LEASE_REMOVED}),
    LEASE_DIRTY: frozenset({LEASE_MERGING, LEASE_FAILED, LEASE_RETAINED, LEASE_REMOVED}),
    LEASE_MERGING: frozenset({LEASE_MERGED, LEASE_CONFLICT, LEASE_FAILED, LEASE_REMOVED}),
    LEASE_MERGED: frozenset({LEASE_REMOVED}),
    LEASE_CONFLICT: frozenset({LEASE_RETAINED, LEASE_REMOVED}),
    LEASE_FAILED: frozenset({LEASE_RETAINED, LEASE_REMOVED}),
    LEASE_RETAINED: frozenset({LEASE_REMOVED}),
    LEASE_ORPHANED: frozenset({LEASE_REMOVED}),
    LEASE_REMOVED: frozenset(),
}


class LeaseStateError(ValueError):
    """非法的 lease 状态迁移（或未知状态名）。"""


def can_transition(source: str, target: str) -> bool:
    """source 能否迁到 target（未知源状态一律 False）。"""
    return target in ALLOWED_TRANSITIONS.get(source, frozenset())


def require_transition(source: str, target: str) -> None:
    """校验迁移，非法则抛 :class:`LeaseStateError`。"""
    if target not in LEASE_STATUSES:
        raise LeaseStateError(f"未知 lease 状态: {target!r}")
    if source not in LEASE_STATUSES:
        raise LeaseStateError(f"未知 lease 状态: {source!r}")
    if not can_transition(source, target):
        raise LeaseStateError(
            f"非法 lease 状态迁移: {source} -> {target}"
            "（回收记账靠状态推进，倒退会让 TTL 把已收的树当成活的重新计时）"
        )


def new_lease_id() -> str:
    """新的 lease id：12 位 hex，兼作目录名（规避 Windows MAX_PATH）。"""
    return uuid.uuid4().hex[:12]


@dataclass(frozen=True)
class LeaseRecord:
    """一行 lease 簿记（不可变；改状态走 :class:`LeaseStore` 的 update）。"""

    lease_id: str
    path: str
    workspace: str
    status: str
    base_commit: str = ""
    head_at_create: str = ""
    session_id: str | None = None
    agent_id: str | None = None
    tool_call_id: str | None = None
    label: str = ""
    error: str | None = None
    created_at: float = 0.0
    updated_at: float = 0.0
    last_seen_at: float | None = None

    def to_dict(self) -> dict[str, Any]:
        """事件 / tool_result 用的形状（批② 起随 subagent_* 事件带出去）。"""
        return {
            "lease_id": self.lease_id,
            "path": self.path,
            "workspace": self.workspace,
            "status": self.status,
            "base_commit": self.base_commit,
            "head_at_create": self.head_at_create,
            "session_id": self.session_id,
            "agent_id": self.agent_id,
            "tool_call_id": self.tool_call_id,
            "label": self.label,
            "error": self.error,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "last_seen_at": self.last_seen_at,
        }


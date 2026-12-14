"""worktree 隔离（L3，阶段 5）：lease 簿记 + 生命周期 + 三道回收保险。

阶段 5 三批的能力分层：

| 批 | 交付 | 本包的文件 |
|---|---|---|
| ① 底座（本次） | 建 / 收 / TTL 清扫 / 孤儿对账 | ``lease`` / ``store`` / ``coordinator`` |
| ② 委派隔离 | ``task.isolation`` + 受控并行 | 复用本包（不改） |
| ③ 归并审阅 | 三方判据 + 变更集 + 审阅闸 | ``merge``（客户端导入该模块，不经本包转发） |

**import 方向（设计 §3.2，``check_kernel_scc`` 会拦）**：本包只向 L4 与同层不
成环的方向依赖 —— ``foundation/utils/git``（L4）与 ``foundation/config``（L4）。
**绝不可** import ``kernel/agent/builtin_tools/subagent_tool.py``（那是消费者，
反向依赖会成环）。

**与开发者 ``.worktrees/`` 的区别**（设计 §3.1 / §10）：本包的 lease 落在
``<workspace>/.agentnodes/worktrees/<lease_id>``（``.gitignore`` 忽略、随工作区
走）；``.worktrees/`` 是本机 ``.git/info/exclude`` 忽略的人工施工区。两者语义不同，
本包**绝不**读写 ``.worktrees/``。
"""
from agentnodes.kernel.agent.worktree.coordinator import (
    ReconcileReport,
    SweepReport,
    WorktreeCoordinator,
    WorktreeLeaseError,
)
from agentnodes.kernel.agent.worktree.lease import (
    ALLOWED_TRANSITIONS,
    LEASE_ACTIVE,
    LEASE_CONFLICT,
    LEASE_CREATED,
    LEASE_DIRTY,
    LEASE_FAILED,
    LEASE_MERGED,
    LEASE_MERGING,
    LEASE_ORPHANED,
    LEASE_REMOVED,
    LEASE_RETAINED,
    LEASE_STATUSES,
    LIVE_STATUSES,
    RETAINED_STATUSES,
    LeaseRecord,
    LeaseStateError,
    can_transition,
    new_lease_id,
    require_transition,
)
from agentnodes.kernel.agent.worktree.store import (
    LEASE_DB_NAME,
    SCHEMA_VERSION,
    WORKTREE_DIR,
    LeaseStore,
    lease_db_path,
    read_lease,
    worktree_root,
)

__all__ = [
    "ALLOWED_TRANSITIONS",
    "LEASE_ACTIVE",
    "LEASE_CONFLICT",
    "LEASE_CREATED",
    "LEASE_DB_NAME",
    "LEASE_DIRTY",
    "LEASE_FAILED",
    "LEASE_MERGED",
    "LEASE_MERGING",
    "LEASE_ORPHANED",
    "LEASE_REMOVED",
    "LEASE_RETAINED",
    "LEASE_STATUSES",
    "LIVE_STATUSES",
    "LeaseRecord",
    "LeaseStateError",
    "LeaseStore",
    "RETAINED_STATUSES",
    "ReconcileReport",
    "SCHEMA_VERSION",
    "SweepReport",
    "WORKTREE_DIR",
    "WorktreeCoordinator",
    "WorktreeLeaseError",
    "can_transition",
    "lease_db_path",
    "new_lease_id",
    "read_lease",
    "require_transition",
    "worktree_root",
]

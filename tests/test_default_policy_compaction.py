"""3a 回归锁：default_policy 的 compaction 分支必须产出**真实生效**的字段。

此前该分支产出 ``collapse_keep_recent`` —— 该字段运行期被忽略，
提案看似生效、实际零效果；3a 收紧白名单后它会被显式拒绝（而这条分支
当时**没有测试覆盖**，所以回归没被发现）。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from agentnodes.kernel.evolution.default_policy import default_policy
from agentnodes.kernel.evolution.holdout import HoldoutSet, Trajectory


@dataclass
class _Ctx:
    """default_policy 需要的最小上下文（只看 holdout / failure_rate / validation）。"""

    holdout: Any
    validation: list[dict[str, Any]] = field(default_factory=list)

    @property
    def failure_rate(self) -> float:
        if not len(self.holdout):
            return 0.0
        failed = sum(1 for t in self.holdout if t.status == "failed")
        return failed / len(self.holdout)


def _traj(status: str, i: int) -> Trajectory:
    return Trajectory(
        event_id=f"e{i}",
        assignment_id=f"a{i}",
        ticket_id=f"t{i}",
        run_id=f"r{i}",
        status=status,
        ts=f"2026-12-08T00:00:0{i}",
        task_signature="sig",
    )


def _holdout() -> HoldoutSet:
    """6 条 holdout，失败率 2/6 ≈ 0.333 ∈ (LOW, HIGH) ⇒ 走 ③ 分支。

    （失败率必须落在 (0.2, 0.5) 区间：>0.5 走 ①、<0.2 走 ②，
    两条都是 tool_set 分支，永远到不了 compaction 分支。）
    """
    return HoldoutSet(
        trajectories=(
            _traj("failed", 0),
            _traj("failed", 1),
            _traj("ok", 2),
            _traj("ok", 3),
            _traj("ok", 4),
            _traj("ok", 5),
        ),
        seed=7,
        task_signature="sig",
    )


def _proposal(n_rollbacks: int):
    ctx = _Ctx(
        holdout=_holdout(),
        validation=[{"reason": "genome.rollback: gpr-%d" % i} for i in range(n_rollbacks)],
    )
    return default_policy(ctx)


class TestCompactionProposalIsEffective:
    def test_rollback_branch_produces_live_behavior_axis_field(self):
        """有回滚历史 → 提案的 compaction 字段必须**行为轴**且真能生效。"""
        proposal = _proposal(2)
        assert proposal is not None, "③ 分支未产出提案"
        assert proposal.target_component == "compaction"

        from agentnodes.foundation.compact_config import PROPOSABLE_COMPACTION_FIELDS

        outside = set(proposal.change) - set(PROPOSABLE_COMPACTION_FIELDS)
        assert not outside, f"提案字段 {sorted(outside)} 不在行为轴内 —— 会被提案层拒"

        from dataclasses import replace

        from agentnodes.foundation.compact_config import CompactConfig

        base = CompactConfig()
        applied = replace(base, **proposal.change)
        changed = [f for f in proposal.change if getattr(applied, f) != getattr(base, f)]
        assert changed, "提案字段写进 CompactConfig 后没有任何变化 = 白改"

    def test_rollback_branch_is_not_a_runtime_ignored_field(self):
        """回归钉：不得再产出 DEPRECATED / 运行期忽略的字段。"""
        from agentnodes.foundation.compact_config import RUNTIME_IGNORED_FIELDS

        proposal = _proposal(1)
        assert proposal is not None
        reused = set(proposal.change) & set(RUNTIME_IGNORED_FIELDS)
        assert not reused, f"提案又用回了运行期忽略的字段：{sorted(reused)}"


class TestRollbackBranchDirection:
    def test_more_rollbacks_shrink_the_window(self):
        """回滚越多 ⇒ 保留的上下文越少 ⇒ 窗口越窄（方向不能反）。"""
        one = _proposal(1)
        three = _proposal(3)
        assert one is not None and three is not None

        key = next(iter(three.change))
        assert three.change[key] < one.change[key], (
            f"回滚更多却没有把窗口收窄：{one.change} → {three.change}"
        )

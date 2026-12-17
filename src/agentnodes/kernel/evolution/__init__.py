"""Evolution — RSI Tier 1 闭环（施工方案 §4）。

模块职责：

    holdout.py             只读的验证轨迹集（H5）+ 确定性抽样
    locus_targets.py       locus ↔ target_component 映射（治理 locus 不是提案靶面）
    genome_proposals.py    GenomeProposal / Tier 划分 / 状态机
    validation_gate.py     验证、±20% 阈值、连续 3 次失败回滚（通过→pending_review）
    proposal_service.py    审批/生效三段式（D7：approve 必须带 reviewed_by）
    skill_memory.py        装配期解析生效的 Tier 1 配置
    evolution_agent.py     只读证据 → 单个提案

**H3（Tier 0 冻结）在两处结构性地保证**：
1. ``GenomeProposal.new()`` 构造时拒绝 Tier 0
2. ``validation_gate`` 对野生对象（如从 DB 反序列化）再拒一次
3. ``SkillMemoryResolver`` 从 tier1_active 里丢弃 Tier 0 键

三层而不是一层，是因为"不可改"这种约束一旦只靠一处检查，绕过路径
总是会以意想不到的方式出现。
"""

from __future__ import annotations

from agentnodes.kernel.evolution.evolution_agent import EVOLUTION_TOOLS, EvolutionAgent, EvolutionContext
from agentnodes.kernel.evolution.genome_proposals import (
    TIER0_COMPONENTS,
    TIER1_COMPONENTS,
    GenomeProposal,
    ProposalStatus,
    TierViolation,
)
from agentnodes.kernel.evolution.holdout import (
    HOLDOUT_STATUSES,
    HoldoutSet,
    Trajectory,
    compute_task_signature,
    sample,
)
from agentnodes.kernel.evolution.isolated_replay import IsolatedSlotReplay, SlotUnavailable
from agentnodes.kernel.evolution.locus_targets import (
    FROZEN_TARGET,
    LOCUS_TARGET_COMPONENT,
    is_locus_id,
    resolve_locus_component,
)
from agentnodes.kernel.evolution.proposal_service import ProposalService
from agentnodes.kernel.evolution.proposal_store import ProposalStore
from agentnodes.kernel.evolution.skill_memory import EffectiveHarnessConfig
from agentnodes.kernel.evolution.skill_memory import resolve as resolve_harness
from agentnodes.kernel.evolution.validation_gate import (
    COST_DEGRADATION_THRESHOLD,
    COST_TRADE_ESCALATION_THRESHOLD,
    DEGRADATION_THRESHOLD,
    MIN_COST_SAMPLES,
    ROLLBACK_AFTER_FAILURES,
    ReplayOutcome,
    ValidationGate,
    ValidationResult,
)

__all__ = [
    "COST_DEGRADATION_THRESHOLD",
    "COST_TRADE_ESCALATION_THRESHOLD",
    "DEGRADATION_THRESHOLD",
    "EVOLUTION_TOOLS",
    "FROZEN_TARGET",
    "EffectiveHarnessConfig",
    "EvolutionAgent",
    "EvolutionContext",
    "GenomeProposal",
    "HOLDOUT_STATUSES",
    "HoldoutSet",
    "IsolatedSlotReplay",
    "LOCUS_TARGET_COMPONENT",
    "MIN_COST_SAMPLES",
    "ProposalService",
    "ProposalStore",
    "ProposalStatus",
    "ROLLBACK_AFTER_FAILURES",
    "ReplayOutcome",
    "SlotUnavailable",
    "TIER0_COMPONENTS",
    "TIER1_COMPONENTS",
    "TierViolation",
    "Trajectory",
    "ValidationGate",
    "ValidationResult",
    "compute_task_signature",
    "is_locus_id",
    "resolve_harness",
    "resolve_locus_component",
    "sample",
]

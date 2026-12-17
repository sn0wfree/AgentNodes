"""GenomeProposal — Tier 1 基因组的变更提案（施工方案 §4.4）。

**为什么提案与实践分离**：EvolutionAgent 只能"提"，不能"改"。
提案先落库（status=draft），再由 validation_gate 在隔离 slot 里用
只读 holdout 验证；通过只进入 ``pending_review``，须维护者显式批准后
由 ``ProposalService`` 激活。这条链路是 RSI 防奖励黑客的结构性保证——
如果 Agent 能直接改配置，它总能把指标调好看而学不到东西。

**Tier 划分（H3）**：
- Tier 0（冻结，不可提）：预算 / 停止 / 状态机 / 方法论
- Tier 1（可提，需验证）：prompt / skill / 图形状
- 治理 locus（**不是提案靶面**）：30 个 locus 是治理文本的身份，
  不是组件——提它们一律被拒（2026-12-13，见 ``locus_targets``）
- Tier 2（研究产物）：strategy.py 等，由研究域自改，不经 validation_gate
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field, replace
from enum import Enum
from typing import Any

from agentnodes.kernel.evolution.locus_targets import (
    is_locus_id,
    resolve_locus_component,
)


class ProposalStatus(str, Enum):
    DRAFT = "draft"
    VALIDATING = "validating"
    PENDING_REVIEW = "pending_review"
    APPROVED = "approved"
    REJECTED = "rejected"
    ROLLED_BACK = "rolled_back"


#: Tier 0 受保护组件（H3）。提案落在这些上必须被 validation_gate 拒绝。
TIER0_COMPONENTS: frozenset[str] = frozenset(
    {
        "budget",           # 预算（token/turn/time 上限）
        "stop_policy",      # 停止策略
        "state_machine",    # 状态机（Ticket/Assignment 转移规则）
        "methodology",      # 方法论（研究铁律）
    }
)

#: Tier 1 可提案组件（需 holdout 验证）。
TIER1_COMPONENTS: frozenset[str] = frozenset(
    {
        "prompt",       # role prompt 内容
        "skill",        # skill 技能包
        "tool_set",     # 工具白名单
        "compaction",   # 压缩配置（**按字段分轴**：只有行为轴字段可提案）
        # 2026-12-07 裁决：``graph_shape`` 移出可提案面——全仓无任何代码读
        # ``tier1["graph_shape"]``（只有白名单/组件列表/docstring 提到它）
        # ⇒ 提案它 = 白改，且与 ``supports_effect_check`` 的口径本就不一致。
    }
)


class TierViolation(ValueError):
    """Raised when a proposal targets a Tier 0 component."""


class ChangeShapeError(ValueError):
    """Raised when ``change`` cannot affect the target component (D8-2)."""


def validate_change(target_component: str, change: dict[str, Any]) -> None:
    """校验 ``change`` 是否是目标组件能消费的形状（D8-2）。

    **最重要的拒绝**：``prompt`` 的顶层 ``{"text": ...}``。resolver 期望
    ``{role: {"text": ...}}``；前者会被 ``prompt_version.get(role)`` 取成
    ``{}``，候选静默 no-op，gate 却可能判「无退化」。
    """
    if target_component in {"skill", "tool_set"} and isinstance(change, list):
        pass
    elif not isinstance(change, dict):
        raise ChangeShapeError(f"{target_component} change must be a dict")
    if not change:
        raise ChangeShapeError(f"{target_component} change must not be empty")

    if target_component == "prompt":
        _validate_prompt_change(change)
    elif target_component == "skill":
        _validate_skill_change(change)
    elif target_component == "tool_set":
        _validate_tool_set_change(change)
    elif target_component == "compaction":
        _validate_compaction_change(change)


def _validate_compaction_change(change: Any) -> None:
    """compaction 提案的字段必须是 CompactConfig 的**真实生效字段**。

    **为什么必须显式校验**：消费方（``harness_resolver.apply_compaction_overrides``）
    按 ``__dataclass_fields__`` 过滤覆盖项，未知键**静默丢弃**——提案会激活、
    会进版本链，但运行期一个字节都不变（= 白改，且没有任何信号）。
    运行期被忽略的 DEPRECATED 字段同理。

    这里与 prompt / skill / tool_set 用同一把尺子（``ChangeShapeError``，D8-2）。
    """
    from dataclasses import fields as _fields

    from agentnodes.foundation.compact_config import (
        PROPOSABLE_COMPACTION_FIELDS,
        RUNTIME_IGNORED_FIELDS,
        CompactConfig,
    )

    known = {f.name for f in _fields(CompactConfig)}
    unknown = sorted(set(change) - known)
    if unknown:
        raise ChangeShapeError(
            f"compaction change has unknown fields: {unknown}; "
            f"known fields: {sorted(known)}"
        )
    ignored = sorted(set(change) & set(RUNTIME_IGNORED_FIELDS))
    if ignored:
        raise ChangeShapeError(
            f"compaction change targets runtime-ignored (DEPRECATED) fields: "
            f"{ignored} — 它们会被运行期忽略，等于白改"
        )
    # **按字段分轴**（2026-12-07 裁决）：只有行为 / 内容倾向轴可提案；
    # 资源 / 预算 / 测量口径 / 安全护栏轴归 Agent 运行侧。
    off_axis = sorted(set(change) - set(PROPOSABLE_COMPACTION_FIELDS))
    if off_axis:
        raise ChangeShapeError(
            f"compaction change targets non-proposable fields: {off_axis} — "
            f"只有行为轴字段可提案（{sorted(PROPOSABLE_COMPACTION_FIELDS)}）；"
            f"资源/预算/测量/护栏轴归 Agent 运行侧"
        )


def _validate_prompt_change(change: Any) -> None:
    if "text" in change:
        raise ChangeShapeError(
            "prompt change must be role-keyed: {role: {'text': ...}}; "
            "top-level 'text' is a no-op for the resolver"
        )
    for role, value in change.items():
        if not isinstance(value, dict) or not isinstance(value.get("text"), str):
            raise ChangeShapeError(
                f"prompt change for role {role!r} must be {{'text': str}}"
            )
        if not value["text"].strip():
            raise ChangeShapeError(f"prompt change for role {role!r} has empty text")


def _validate_skill_change(change: Any) -> None:
    if isinstance(change, dict):
        if "skills" not in change or not isinstance(change["skills"], list):
            raise ChangeShapeError("skill change must be a list or {'skills': list}")
    elif not isinstance(change, list):
        raise ChangeShapeError("skill change must be a list or {'skills': list}")


def _validate_tool_set_change(change: Any) -> None:
    if isinstance(change, dict):
        if "tools" not in change:
            raise ChangeShapeError(
                "tool_set change must be a list or {'tools': list|None}"
            )
        tools = change["tools"]
        if tools is not None and not isinstance(tools, list):
            raise ChangeShapeError("tool_set 'tools' must be a list or None")
    elif not isinstance(change, list):
        raise ChangeShapeError(
            "tool_set change must be a list or {'tools': list|None}"
        )


@dataclass(frozen=True)
class GenomeProposal:
    proposal_id: str
    target_component: str
    change: dict[str, Any]
    evidence_refs: list[str] = field(default_factory=list)
    status: ProposalStatus = ProposalStatus.DRAFT
    created_at: str = ""
    validated_at: str | None = None
    rejection_reason: str | None = None
    #: 审批留痕（2026-12-06 新增）：校验通过**不等于**批准，
    #: 必须由维护者显式批准后才允许生效。
    reviewed_by: str | None = None
    review_evidence: list[str] = field(default_factory=list)
    approved_at: str | None = None
    #: 校验结果摘要（审批时提交给维护者的读数依据）。
    validation_summary: str | None = None

    @classmethod
    def new(
        cls,
        target_component: str,
        change: dict[str, Any],
        *,
        evidence_refs: list[str] | None = None,
        now: str = "",
        proposal_id: str | None = None,
    ) -> "GenomeProposal":
        """Create a draft proposal. Tier 0 targets raise immediately.

        在**构造时**就拒绝 Tier 0，而不是等 validation_gate——让违规
        在最靠近源头的地方暴露，而不是跨进程/跨阶段后才被发现。

        **治理 locus 同样在构造时被拒**（2026-12-13）：30 个 locus 是
        治理文本的**身份**（``L0-P01..P10`` / ``R-001..R-020``），不是
        提案靶面。判定读 ``locus_targets`` 的**映射表**，不读 manifest
        的 ``tier`` 标签——那是标签，不是真相（改它不改变任何行为）。
        """
        if target_component in TIER0_COMPONENTS:
            raise TierViolation(
                f"Tier 0 component is frozen and cannot be proposed: "
                f"{target_component!r} (allowed: {sorted(TIER1_COMPONENTS)})"
            )
        # 治理 locus 不是提案靶面（2026-12-13）：映射表是判定源。
        if is_locus_id(target_component):
            locus_component = resolve_locus_component(target_component)
            if locus_component is None:
                raise TierViolation(
                    f"locus {target_component!r} is not a proposal target: "
                    f"frozen governance locus (definition source is "
                    f"read-only); proposable targets: {sorted(TIER1_COMPONENTS)}"
                )
            if locus_component not in TIER1_COMPONENTS:
                raise TierViolation(
                    f"locus {target_component!r} maps to unknown component "
                    f"{locus_component!r} "
                    f"(allowed Tier 1: {sorted(TIER1_COMPONENTS)})"
                )
            # 归某个可提案组件管辖 → 按该组件提案（target_component 归一）
            target_component = locus_component
        elif target_component not in TIER1_COMPONENTS:
            raise TierViolation(
                f"unknown target_component {target_component!r} "
                f"(allowed Tier 1: {sorted(TIER1_COMPONENTS)})"
            )
        if isinstance(change, list):
            if target_component == "skill":
                change = {"skills": change}
            elif target_component == "tool_set":
                change = {"tools": change}
        validate_change(target_component, change)
        return cls(
            proposal_id=proposal_id or f"gpr-{uuid.uuid4()}",
            target_component=target_component,
            change=dict(change),
            evidence_refs=list(evidence_refs or []),
            status=ProposalStatus.DRAFT,
            created_at=now or _now_iso(),
            validated_at=None,
            rejection_reason=None,
        )

    # ── 状态转移 ────────────────────────────────────────────────────

    def to_validating(self, *, now: str = "") -> "GenomeProposal":
        if self.status is not ProposalStatus.DRAFT:
            raise ValueError(f"cannot validate from {self.status.value}")
        return replace(self, status=ProposalStatus.VALIDATING)

    def to_pending_review(
        self, *, validation_summary: str = "", now: str = ""
    ) -> "GenomeProposal":
        """校验通过 -> **待维护者评审**（2026-12-06 新增）。

        **为什么校验通过不直接批准**：用户裁决「初期所有选项可由 RSI 提案，
        但不能由 Agent 自行修改或生效，须维护者评审后再处理」。校验只证明
        「没退化」，不证明「该生效」——两者是不同的事实，必须分开留痕。

        :param validation_summary: 校验结果摘要，作为审批时提交给维护者的读数依据
        """
        if self.status is not ProposalStatus.VALIDATING:
            raise ValueError(f"cannot move to pending_review from {self.status.value}")
        return replace(
            self,
            status=ProposalStatus.PENDING_REVIEW,
            validated_at=now or _now_iso(),
            validation_summary=validation_summary or None,
        )

    def to_approved(
        self,
        *,
        reviewed_by: str,
        review_evidence: list[str] | None = None,
        now: str = "",
    ) -> "GenomeProposal":
        """待评审 -> **已批准**。必须由维护者显式调用，且必须留下批准人与证据。

        :param reviewed_by: 批准人标识（必填——没有批准人的批准等于自批）
        :param review_evidence: 审批依据（提案 ID + 校验结果摘要等引用）
        """
        if self.status is not ProposalStatus.PENDING_REVIEW:
            raise ValueError(f"cannot approve from {self.status.value}")
        if not str(reviewed_by or "").strip():
            raise ValueError("approval requires reviewed_by (no anonymous approval)")
        return replace(
            self,
            status=ProposalStatus.APPROVED,
            reviewed_by=str(reviewed_by).strip(),
            review_evidence=list(review_evidence or []),
            approved_at=now or _now_iso(),
        )

    def to_rejected(self, reason: str, *, now: str = "") -> "GenomeProposal":
        return replace(
            self,
            status=ProposalStatus.REJECTED,
            validated_at=now or _now_iso(),
            rejection_reason=reason,
        )

    def to_rolled_back(self, reason: str, *, now: str = "") -> "GenomeProposal":
        return replace(
            self,
            status=ProposalStatus.ROLLED_BACK,
            validated_at=now or _now_iso(),
            rejection_reason=reason,
        )

    @property
    def is_tier0(self) -> bool:
        return self.target_component in TIER0_COMPONENTS


def _now_iso() -> str:
    import datetime as _dt

    return (
        _dt.datetime.now(_dt.timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )


__all__ = [
    "ChangeShapeError",
    "GenomeProposal",
    "ProposalStatus",
    "TIER0_COMPONENTS",
    "TIER1_COMPONENTS",
    "TierViolation",
    "validate_change",
]

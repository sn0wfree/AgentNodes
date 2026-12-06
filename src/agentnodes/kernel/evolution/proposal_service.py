"""ProposalService — 提案审批与生效的最小守门人（D7，2026-12-06）。

**为什么需要它**：``ValidationGate`` 只回答「有没有退化」，不回答
「该不该生效」。用户裁决要求「所有选项可由 RSI 提案，但初期不得由 Agent
自行修改或生效，须维护者评审后再处理」。因此把三步拆开：

    validate  -> pending_review   （ValidationGate；只给证据）
    approve   -> approved         （维护者；必须留 reviewed_by / evidence）
    activate  -> new version      （本服务；只接受 approved 提案）

**两种调用形态**：

- 对象形态（无 store，测试/单进程）：``approve(proposal)`` / ``activate(proposal)``；
- store 形态（生产/跨进程）：``create`` / ``get`` / ``list_pending`` /
  ``approve_by_id`` / ``activate_by_id`` / ``reject_by_id``；状态从
  ``ProposalStore`` 的事件回放得到。

**边界**：

- 本服务不做校验、不跑 replay、不改 gate；它只推进状态并调用 genome。
- 它不实现提案内容校验（D8-2 的 ``validate_change`` 负责）。
- 生产路径应经本服务；``GenomeVersionStore.activate()`` 仍是底层原语，
  测试可直接调用，但不能作为对外审批入口。
"""
from __future__ import annotations

from typing import Any, Iterable

from agentnodes.kernel.evolution.genome_proposals import (
    GenomeProposal,
    ProposalStatus,
)
from agentnodes.kernel.evolution.proposal_store import ProposalStore


class ProposalService:
    """审批/生效三段式。

    :param genome: ``GenomeVersionStore`` 或满足 ``activate(proposal_id, tier1)`` 的适配器
    :param store: ``ProposalStore``；None = 纯对象模式（测试/单进程）
    """

    def __init__(self, genome: Any, store: ProposalStore | None = None) -> None:
        self._genome = genome
        self._store = store

    @property
    def store(self) -> ProposalStore | None:
        return self._store

    # ── 创建 / 查询（store 形态）────────────────────────────────────

    def create(
        self,
        target_component: str,
        change: dict[str, Any],
        *,
        evidence_refs: Iterable[str] | None = None,
        created_by: str = "rsi",
    ) -> GenomeProposal:
        """创建 draft 提案并落一条 ``created`` 事件。"""
        proposal = GenomeProposal.new(
            target_component,
            change,
            evidence_refs=list(evidence_refs or []),
        )
        self._append({
            "type": "created",
            "proposal_id": proposal.proposal_id,
            "target_component": proposal.target_component,
            "change": proposal.change,
            "evidence_refs": proposal.evidence_refs,
            "created_at": proposal.created_at,
            "created_by": str(created_by),
        })
        return proposal

    def get(self, proposal_id: str) -> GenomeProposal:
        """按 ID 读取当前状态；不存在抛 ``KeyError``。"""
        proposal = self._require_store().get(proposal_id)
        if proposal is None:
            raise KeyError(f"unknown proposal: {proposal_id!r}")
        return proposal

    def record_created(self, proposal: GenomeProposal) -> None:
        """把外部已创建的提案落一条 ``created`` 事件（RSI 驱动用）。"""
        if proposal.status is not ProposalStatus.DRAFT:
            raise ValueError(
                f"record_created expects draft, got {proposal.status.value}"
            )
        self._append({
            "type": "created",
            "proposal_id": proposal.proposal_id,
            "target_component": proposal.target_component,
            "change": proposal.change,
            "evidence_refs": proposal.evidence_refs,
            "created_at": proposal.created_at,
            "created_by": "rsi",
        })

    def list_pending(self) -> list[GenomeProposal]:
        """列出所有 ``pending_review`` 提案。"""
        store = self._store
        return [] if store is None else store.list_pending()

    def record_validation(self, proposal: GenomeProposal) -> None:
        """把 gate 的验证结果落一条 ``validated`` 事件（pending/rejected/rolled_back）。"""
        if proposal.status not in (
            ProposalStatus.PENDING_REVIEW,
            ProposalStatus.REJECTED,
            ProposalStatus.ROLLED_BACK,
        ):
            raise ValueError(
                "record_validation expects pending_review/rejected/rolled_back, "
                f"got {proposal.status.value}"
            )
        self._append({
            "type": "validated",
            "proposal_id": proposal.proposal_id,
            "status": proposal.status.value,
            "validated_at": proposal.validated_at,
            "validation_summary": proposal.validation_summary,
            "rejection_reason": proposal.rejection_reason,
        })

    # ── 批准 / 拒绝（对象形态；store 存在时同时落事件）──────────────

    def approve(
        self,
        proposal: GenomeProposal,
        *,
        reviewed_by: str,
        evidence: Iterable[str] | None = None,
    ) -> GenomeProposal:
        """``pending_review`` → ``approved``；必须给出非空 ``reviewed_by``。"""
        approved = proposal.to_approved(
            reviewed_by=reviewed_by,
            review_evidence=list(evidence or []),
        )
        self._append({
            "type": "approved",
            "proposal_id": approved.proposal_id,
            "reviewed_by": approved.reviewed_by,
            "review_evidence": approved.review_evidence,
            "approved_at": approved.approved_at,
        })
        return approved

    def reject(
        self,
        proposal: GenomeProposal,
        *,
        reason: str,
        reviewed_by: str | None = None,
    ) -> GenomeProposal:
        """拒绝提案（pending/validating 均可）；可记录拒绝人。"""
        rejected = proposal.to_rejected(reason)
        self._append({
            "type": "rejected",
            "proposal_id": rejected.proposal_id,
            "reason": rejected.rejection_reason,
            "reviewed_by": reviewed_by,
            "at": rejected.validated_at,
        })
        return rejected

    # ── 激活（对象形态）────────────────────────────────────────────

    def activate(self, proposal: GenomeProposal) -> str:
        """``approved`` → 写入 genome，返回新 ``version_id``。

        拒绝两种调用：
        - 未批准（draft/validating/pending_review/rejected/rolled_back）
        - 批准人缺失（防止手工构造的 approved 对象绕过审批）
        """
        if proposal.status is not ProposalStatus.APPROVED:
            raise ValueError(
                "proposal must be approved before activation: "
                f"{proposal.status.value}"
            )
        if not str(proposal.reviewed_by or "").strip():
            raise ValueError("approved proposal has no reviewed_by; refusing activation")
        if self._store is not None:
            existing = self._store.activation_version(proposal.proposal_id)
            if existing is not None:
                raise ValueError(
                    f"proposal already activated as {existing}; refusing duplicate"
                )
        activator = getattr(self._genome, "activate_approved", None)
        if callable(activator):
            version = activator(proposal)
        else:
            version = self._genome.activate(
                proposal.proposal_id,
                {proposal.target_component: proposal.change},
            )
        self._append({
            "type": "activated",
            "proposal_id": proposal.proposal_id,
            "version_id": version,
            "activated_at": proposal.approved_at or proposal.validated_at,
        })
        return version

    def approve_and_activate(
        self,
        proposal: GenomeProposal,
        *,
        reviewed_by: str,
        evidence: Iterable[str] | None = None,
    ) -> tuple[GenomeProposal, str]:
        """便捷路径：返回 ``(approved_proposal, new_version_id)``。"""
        approved = self.approve(
            proposal, reviewed_by=reviewed_by, evidence=evidence
        )
        return approved, self.activate(approved)

    # ── ID 形态（store 形态；CLI / 跨进程）──────────────────────────

    def approve_by_id(
        self,
        proposal_id: str,
        *,
        reviewed_by: str,
        evidence: Iterable[str] | None = None,
    ) -> GenomeProposal:
        return self.approve(
            self.get(proposal_id), reviewed_by=reviewed_by, evidence=evidence
        )

    def activate_by_id(self, proposal_id: str) -> str:
        return self.activate(self.get(proposal_id))

    def reject_by_id(
        self,
        proposal_id: str,
        *,
        reason: str,
        reviewed_by: str | None = None,
    ) -> GenomeProposal:
        return self.reject(
            self.get(proposal_id), reason=reason, reviewed_by=reviewed_by
        )

    # ── 内部 ────────────────────────────────────────────────────────

    def _require_store(self) -> ProposalStore:
        if self._store is None:
            raise RuntimeError("ProposalService has no ProposalStore")
        return self._store

    def _append(self, event: dict[str, Any]) -> None:
        if self._store is not None:
            self._store.append_event(event)


__all__ = ["ProposalService"]

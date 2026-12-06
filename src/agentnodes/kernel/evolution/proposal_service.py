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

import uuid
from typing import Any, Iterable

from agentnodes.kernel.evolution.genome_proposals import (
    GenomeProposal,
    ProposalStatus,
)
from agentnodes.kernel.evolution.proposal_store import ProposalStore


def _now_iso() -> str:
    import datetime as _dt

    return (
        _dt.datetime.now(_dt.timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )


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

    # ── 回滚请求（用户裁决：回滚与批准同级，也走审批态）──────────────
    #
    # **为什么人工回滚也要审批**：回滚是「换掉当前生效的基因组」，
    # 与激活同样改变生产行为。裁决「回滚与批准同级」意味着它不能是
    # 一条绕过审批的捷径——必须有提出人、理由、批准人和留痕。
    #
    # **与自动降级回滚的区别**（两者不是一回事，不要混）：
    # - 自动降级回滚（``validation_gate._rollback``）是**安全机制**：连续 3 次
    #   验证失败时把基因组退回到本轮锚点。它必须保持自动——若也停到审批，
    #   退化中的基因组会一直跑在生产上。
    # - 本节是**人工发起**的回滚：走提出 → 审批 → 执行。

    def request_rollback(
        self,
        version_id: str,
        *,
        requested_by: str,
        reason: str,
    ) -> str:
        """登记一个待审批的回滚请求，返回 ``rollback_id``。

        **只登记，不执行**：回滚的真正执行在 ``approve_rollback()``。

        :param version_id: 要回滚到的目标版本（批准时校验必须在链上）
        :param requested_by: 提出人（必填——回滚必须可追溯到人）
        :param reason: 回滚理由（必填）
        """
        if not str(version_id or "").strip():
            raise ValueError("rollback request requires a target version_id")
        if not str(requested_by or "").strip():
            raise ValueError("rollback request requires requested_by")
        if not str(reason or "").strip():
            raise ValueError("rollback request requires a reason")

        rollback_id = f"rbk-{uuid.uuid4().hex[:8]}"
        self._append({
            "type": "rollback_requested",
            "rollback_id": rollback_id,
            "version_id": str(version_id).strip(),
            "requested_by": str(requested_by).strip(),
            "reason": str(reason).strip(),
            "created_at": _now_iso(),
        })
        return rollback_id

    def list_pending_rollbacks(self) -> list[dict[str, Any]]:
        """所有待审批的回滚请求。"""
        store = self._store
        return [] if store is None else store.list_pending_rollbacks()

    def approve_rollback(
        self,
        rollback_id: str,
        *,
        reviewed_by: str,
        evidence: Iterable[str] | None = None,
    ) -> str:
        """批准并执行回滚，返回回滚后的 ``version_id``。

        与 ``activate()`` 同一套授权纪律：必须有非空 ``reviewed_by``，
        否则就是「谁都能把基因组换掉」。
        """
        if not str(reviewed_by or "").strip():
            raise ValueError("rollback approval requires reviewed_by")
        request = self._require_store().get_rollback_request(rollback_id)
        if request is None:
            raise KeyError(f"unknown rollback request: {rollback_id!r}")
        if request["status"] != "pending":
            raise ValueError(
                f"rollback request {rollback_id!r} is {request['status']}, not pending"
            )

        version_id = str(request["version_id"])
        rollback_to = getattr(self._genome, "rollback_to", None)
        if not callable(rollback_to):
            raise RuntimeError("genome does not support rollback_to")
        current = rollback_to(version_id)

        self._append({
            "type": "rollback_approved",
            "rollback_id": rollback_id,
            "version_id": version_id,
            "reviewed_by": str(reviewed_by).strip(),
            "review_evidence": list(evidence or []),
            "approved_at": _now_iso(),
            "executed_version_id": current,
        })
        return current

    def reject_rollback(
        self,
        rollback_id: str,
        *,
        reason: str,
        reviewed_by: str | None = None,
    ) -> dict[str, Any]:
        """拒绝一个待审批的回滚请求。"""
        if not str(reason or "").strip():
            raise ValueError("rollback rejection requires a reason")
        request = self._require_store().get_rollback_request(rollback_id)
        if request is None:
            raise KeyError(f"unknown rollback request: {rollback_id!r}")
        if request["status"] != "pending":
            raise ValueError(
                f"rollback request {rollback_id!r} is {request['status']}, not pending"
            )
        self._append({
            "type": "rollback_rejected",
            "rollback_id": rollback_id,
            "reason": str(reason).strip(),
            "reviewed_by": reviewed_by,
            "at": _now_iso(),
        })
        return self._require_store().get_rollback_request(rollback_id) or {}

    # ── 内部 ────────────────────────────────────────────────────────

    def _require_store(self) -> ProposalStore:
        if self._store is None:
            raise RuntimeError("ProposalService has no ProposalStore")
        return self._store

    def _append(self, event: dict[str, Any]) -> None:
        if self._store is not None:
            self._store.append_event(event)


__all__ = ["ProposalService"]

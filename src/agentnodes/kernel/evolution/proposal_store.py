"""ProposalStore — 提案生命周期事件的 append-only 持久化（D7，2026-12-06）。

**为什么是事件日志而不是可变行**：提案状态机（draft → validating →
pending_review → approved/rejected → activated/rolled_back）本身是审计对象。
每次转移追加一行事件，回放事件即可得到当前状态；不 UPDATE、不覆盖历史。

**为什么与 genome 同目录**：提案必须在“哪个工作区、哪个基因组”上生效。
默认路径 ``<workspace>/<profile-home>/genome/proposals.jsonl``，与
``GenomeStore`` 的 ``chain.jsonl`` 同目录；避免 A 工作区的提案批准到
B 工作区的基因组。

**损坏语义**：半写行跳过并显式告警；整个文件不可读时抛错（不静默当成空库）。
"""
from __future__ import annotations

import json
import logging
import os
import threading
from pathlib import Path
from typing import Any

from agentnodes.foundation.config.paths import PathsConfig
from agentnodes.kernel.evolution.genome_proposals import (
    GenomeProposal,
    ProposalStatus,
)

logger = logging.getLogger(__name__)

_FILENAME = "proposals.jsonl"


def default_proposal_store_path(workspace: str | Path | None = None) -> Path:
    """默认提案库路径（与 GenomeStore 的 ``genome/`` 目录对齐）。

    :param workspace: 工作区根；None = 用户数据目录（``~/.agentnodes``）
    """
    if workspace is not None:
        base = Path(workspace) / PathsConfig.current().active_profile().home_dir_name
    else:
        base = Path(PathsConfig.current().data_dir())
    return base / "genome" / _FILENAME


class ProposalStore:
    """提案事件的 JSONL 追加存储 + 事件回放。"""

    def __init__(self, path: str | Path) -> None:
        self._path = Path(path)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()

    @property
    def path(self) -> Path:
        return self._path

    # ── 写 ──────────────────────────────────────────────────────────

    def append_event(self, event: dict[str, Any]) -> None:
        """追加一条事件（不校验状态机；状态机由 ProposalService 负责）。"""
        if not isinstance(event, dict) or not event.get("type"):
            raise ValueError("proposal event must be a dict with a 'type'")
        line = json.dumps(event, ensure_ascii=False, sort_keys=True, default=str)
        with self._lock:
            with self._path.open("a", encoding="utf-8") as f:
                f.write(line + "\n")
                f.flush()
                os.fsync(f.fileno())

    # ── 读 ──────────────────────────────────────────────────────────

    def load_all(self) -> list[dict[str, Any]]:
        """按写入顺序读回全部事件；损坏行跳过并告警。"""
        if not self._path.exists():
            return []
        out: list[dict[str, Any]] = []
        skipped = 0
        with self._lock:
            for line in self._path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    skipped += 1
                    continue
                if isinstance(event, dict):
                    out.append(event)
                else:
                    skipped += 1
        if skipped:
            logger.warning(
                "proposal store: skipped %d corrupt line(s); recovered %d event(s)",
                skipped, len(out),
            )
        return out

    def get(self, proposal_id: str) -> GenomeProposal | None:
        """按事件回放一个提案；不存在返回 None。"""
        events = [e for e in self.load_all() if e.get("proposal_id") == proposal_id]
        if not events:
            return None

        created = next((e for e in events if e.get("type") == "created"), None)
        if created is None:
            logger.warning("proposal %s has events but no created event", proposal_id)
            return None

        status = ProposalStatus.DRAFT
        validated_at: str | None = None
        rejection_reason: str | None = None
        reviewed_by: str | None = None
        review_evidence: list[str] = []
        approved_at: str | None = None
        validation_summary: str | None = None

        for event in events:
            kind = event.get("type")
            if kind == "validated":
                status = _status(event.get("status"), ProposalStatus.PENDING_REVIEW)
                validated_at = event.get("validated_at")
                validation_summary = event.get("validation_summary")
                rejection_reason = event.get("rejection_reason")
            elif kind == "approved":
                status = ProposalStatus.APPROVED
                reviewed_by = event.get("reviewed_by")
                review_evidence = list(event.get("review_evidence") or [])
                approved_at = event.get("approved_at")
            elif kind == "rejected":
                status = ProposalStatus.REJECTED
                rejection_reason = event.get("reason") or event.get("rejection_reason")
                validated_at = event.get("at") or validated_at
                reviewed_by = event.get("reviewed_by")
            elif kind == "rolled_back":
                status = ProposalStatus.ROLLED_BACK
                rejection_reason = event.get("reason") or rejection_reason

        return GenomeProposal(
            proposal_id=str(created["proposal_id"]),
            target_component=str(created["target_component"]),
            change=dict(created.get("change") or {}),
            evidence_refs=list(created.get("evidence_refs") or []),
            status=status,
            created_at=str(created.get("created_at") or ""),
            validated_at=validated_at,
            rejection_reason=rejection_reason,
            reviewed_by=reviewed_by,
            review_evidence=review_evidence,
            approved_at=approved_at,
            validation_summary=validation_summary,
        )

    def list_pending(self) -> list[GenomeProposal]:
        """所有 ``pending_review`` 提案（按创建顺序）。"""
        ids: list[str] = []
        for event in self.load_all():
            pid = event.get("proposal_id")
            if isinstance(pid, str) and pid not in ids:
                ids.append(pid)
        out = [p for p in (self.get(pid) for pid in ids) if p is not None]
        return [p for p in out if p.status is ProposalStatus.PENDING_REVIEW]

    # ── 回滚请求（用户裁决：回滚与批准同级，也走审批态）──────────────
    #
    # 回滚请求是**另一类对象**（目标是版本号，不是组件+change），
    # 但与提案共用同一个 append-only 事件账本：同一工作区、同一基因组、
    # 同样可回放审计。事件用 ``rollback_id`` 键，**不带** ``proposal_id``，
    # 因此不会混入提案的 ``get()`` / ``list_pending()`` 回放。

    def get_rollback_request(self, rollback_id: str) -> dict[str, Any] | None:
        """按 ID 回放一个回滚请求；不存在返回 None。"""
        events = [e for e in self.load_all() if e.get("rollback_id") == rollback_id]
        if not events:
            return None

        requested = next((e for e in events if e.get("type") == "rollback_requested"), None)
        if requested is None:
            logger.warning(
                "rollback request %s has events but no requested event", rollback_id
            )
            return None

        status = "pending"
        reviewed_by: str | None = None
        review_evidence: list[str] = []
        approved_at: str | None = None
        executed_version_id: str | None = None
        rejection_reason: str | None = None

        for event in events:
            kind = event.get("type")
            if kind == "rollback_approved":
                status = "approved"
                reviewed_by = event.get("reviewed_by")
                review_evidence = list(event.get("review_evidence") or [])
                approved_at = event.get("approved_at")
                executed_version_id = event.get("executed_version_id")
            elif kind == "rollback_rejected":
                status = "rejected"
                rejection_reason = event.get("reason")
                reviewed_by = event.get("reviewed_by")
                approved_at = event.get("at")

        return {
            "rollback_id": str(requested["rollback_id"]),
            "version_id": str(requested.get("version_id") or ""),
            "requested_by": str(requested.get("requested_by") or ""),
            "reason": str(requested.get("reason") or ""),
            "created_at": str(requested.get("created_at") or ""),
            "status": status,
            "reviewed_by": reviewed_by,
            "review_evidence": review_evidence,
            "approved_at": approved_at,
            "executed_version_id": executed_version_id,
            "rejection_reason": rejection_reason,
        }

    def list_pending_rollbacks(self) -> list[dict[str, Any]]:
        """所有待审批的回滚请求（按创建顺序）。"""
        ids: list[str] = []
        for event in self.load_all():
            rid = event.get("rollback_id")
            if isinstance(rid, str) and rid not in ids:
                ids.append(rid)
        out = [r for r in (self.get_rollback_request(i) for i in ids) if r is not None]
        return [r for r in out if r["status"] == "pending"]

    def activation_version(self, proposal_id: str) -> str | None:
        """最后一次 activated 事件里的 version_id（没有则 None）。"""
        version = None
        for event in self.load_all():
            if event.get("proposal_id") == proposal_id and event.get("type") == "activated":
                version = event.get("version_id")
        return None if version is None else str(version)

    def clear(self) -> None:
        """清空存储（测试用）。"""
        with self._lock:
            if self._path.exists():
                self._path.unlink()


def _status(raw: Any, default: ProposalStatus) -> ProposalStatus:
    try:
        return ProposalStatus(str(raw))
    except ValueError:
        return default


__all__ = ["ProposalStore", "default_proposal_store_path"]

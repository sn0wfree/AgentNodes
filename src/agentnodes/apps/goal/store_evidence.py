"""GoalStore 证据 / 条件 / 快照 / 进度 mixin（从 store.py 拆出，W-split）。

条件、主张、证据读写与快照、证据校验、进度计算。调用方仍经 GoalStore 访问，
实例 monkeypatch（_get_evidence / get_goal / append_evidence）保持有效。
"""
from __future__ import annotations

import hashlib
import sqlite3
from pathlib import Path
from typing import Any

from agentnodes.apps.goal.models import (
    EvidenceInput,
    EvidenceRecord,
    GoalClaim,
    GoalCriterion,
)
from agentnodes.apps.goal.policy import normalize_required_text
from agentnodes.apps.goal.store_rows import (
    claim_from_row,
    criterion_from_row,
    evidence_from_row,
    goal_from_row,
)
from agentnodes.apps.goal.store_utils import (
    _safe_artifact_path,
    _safe_run_id,
    _to_json_dict,
)
from agentnodes.foundation.storage.sqlite import (
    json_dumps,
    new_id,
    now_iso,
    synchronized,
    write_transaction,
)


class GoalEvidenceMixin:
    """Host surface：由 GoalStore 提供。"""

    _conn: sqlite3.Connection
    _lock: Any
    get_goal: Any
    get_current_goal: Any
    _require_mutable_goal: Any

    @synchronized
    def list_criteria(self, goal_id: str) -> list[GoalCriterion]:
        """Return criteria for a goal."""
        rows = self._conn.execute(
            """
            SELECT * FROM goal_criteria
            WHERE goal_id = ?
            ORDER BY
                CASE
                    WHEN protocol_step GLOB 'step_[0-9]*' THEN CAST(substr(protocol_step, 6) AS INTEGER)
                    ELSE 2147483647
                END,
                created_at,
                criterion_id
            """,
            (normalize_required_text(goal_id, "goal_id"),),
        ).fetchall()
        return [criterion_from_row(row) for row in rows]

    @synchronized
    def list_claims(self, goal_id: str) -> list[GoalClaim]:
        """Return claims for a goal."""
        rows = self._conn.execute(
            """
            SELECT * FROM goal_claims
            WHERE goal_id = ?
            ORDER BY created_at, claim_id
            """,
            (normalize_required_text(goal_id, "goal_id"),),
        ).fetchall()
        return [claim_from_row(row) for row in rows]

    @synchronized
    def list_evidence(self, goal_id: str, limit: int | None = None) -> list[EvidenceRecord]:
        """Return evidence rows for a goal."""
        goal_id = normalize_required_text(goal_id, "goal_id")
        if limit is not None and limit <= 0:
            raise ValueError("evidence limit must be positive")
        if limit is not None:
            rows = self._conn.execute(
                """
                SELECT * FROM (
                    SELECT * FROM goal_evidence
                    WHERE goal_id = ?
                    ORDER BY created_at DESC, evidence_id DESC
                    LIMIT ?
                )
                ORDER BY created_at, evidence_id
                """,
                (goal_id, limit),
            ).fetchall()
            return [evidence_from_row(row) for row in rows]
        rows = self._conn.execute(
            """
            SELECT * FROM goal_evidence
            WHERE goal_id = ?
            ORDER BY created_at, evidence_id
            """,
            (goal_id,),
        ).fetchall()
        return [evidence_from_row(row) for row in rows]

    @synchronized
    def count_evidence(self, goal_id: str) -> int:
        """Return the total evidence row count for a goal."""
        row = self._conn.execute(
            "SELECT COUNT(*) FROM goal_evidence WHERE goal_id = ?",
            (normalize_required_text(goal_id, "goal_id"),),
        ).fetchone()
        return int(row[0]) if row else 0

    @synchronized
    def get_current_snapshot(self, session_id: str) -> dict | None:
        """Return the current goal plus ledger rows for a session."""
        goal = self.get_current_goal(session_id)
        if goal is None:
            return None
        return self.get_goal_snapshot(goal.goal_id)

    @synchronized
    def get_goal_snapshot(self, goal_id: str, evidence_limit: int | None = 50) -> dict | None:
        """Return a JSON-safe goal snapshot."""
        goal = self.get_goal(goal_id)
        if goal is None:
            return None
        evidence = self.list_evidence(goal.goal_id, limit=evidence_limit)
        return {
            "goal": _to_json_dict(goal),
            "claims": [_to_json_dict(item) for item in self.list_claims(goal.goal_id)],
            "criteria": [_to_json_dict(item) for item in self.list_criteria(goal.goal_id)],
            "evidence": [_to_json_dict(item) for item in evidence],
            "evidence_count": self.count_evidence(goal.goal_id),
        }

    @synchronized
    def append_evidence(
        self,
        *,
        session_id: str,
        goal_id: str,
        expected_goal_id: str,
        evidence: EvidenceInput,
    ) -> EvidenceRecord:
        """Append traceable evidence after stale-goal validation.

        Args:
            session_id: Owning session id.
            goal_id: Goal being mutated.
            expected_goal_id: Goal id captured at the start of the agent turn.
            evidence: Evidence payload.

        Returns:
            Persisted evidence record.

        Raises:
            StaleGoalError: If the expected goal id does not match or goal is not current.
            ValueError: If evidence text is empty or references an unknown criterion.
        """
        evidence_id = new_id("ev")
        with write_transaction(self._conn):
            goal = self._require_mutable_goal(session_id, goal_id, expected_goal_id)
            session_id = goal.session_id
            goal_id = goal.goal_id
            text = evidence.text.strip()
            if not text:
                raise ValueError("evidence text cannot be empty")
            if evidence.criterion_id is not None:
                self._require_criterion(goal.goal_id, evidence.criterion_id)
            if evidence.claim_id is not None:
                self._require_claim(goal.goal_id, evidence.claim_id)

            now = now_iso()
            freshness_status = "fresh" if evidence.data_as_of else "unknown"
            verification_status = self._verification_status(evidence)
            self._conn.execute(
                """
                INSERT INTO goal_evidence (
                    evidence_id, goal_id, session_id, criterion_id, claim_id,
                    evidence_type, text, tool_call_id, run_id, source_provider,
                    source_type, source_uri, symbol_universe_json, benchmark_json,
                    timeframe, method, assumptions_json, artifact_path,
                    artifact_hash, retrieved_at, data_as_of, freshness_status,
                    verification_status, confidence, caveat,
                    contradicts_claim_ids_json, hypothesis_id, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    evidence_id,
                    goal_id,
                    session_id,
                    evidence.criterion_id,
                    evidence.claim_id,
                    evidence.evidence_type,
                    text,
                    evidence.tool_call_id,
                    evidence.run_id,
                    evidence.source_provider,
                    evidence.source_type,
                    evidence.source_uri,
                    json_dumps(evidence.symbol_universe),
                    json_dumps(evidence.benchmark),
                    evidence.timeframe,
                    evidence.method,
                    json_dumps(evidence.assumptions),
                    evidence.artifact_path,
                    evidence.artifact_hash,
                    now,
                    evidence.data_as_of,
                    freshness_status,
                    verification_status,
                    evidence.confidence,
                    evidence.caveat,
                    json_dumps(evidence.contradicts_claim_ids),
                    evidence.hypothesis_id,
                    now,
                ),
            )
            if evidence.criterion_id is not None:
                self._conn.execute(
                    """
                    UPDATE goal_criteria
                    SET status = 'covered', updated_at = ?
                    WHERE goal_id = ? AND session_id = ? AND criterion_id = ?
                        AND status IN ('pending', 'open', 'unsatisfied')
                    """,
                    (now, goal_id, session_id, evidence.criterion_id),
                )

            # P3-B: Recompute progress_percent after evidence addition
            self._update_progress(goal_id)

        record = self._get_evidence(evidence_id)
        if record is None:
            raise RuntimeError("created evidence could not be reloaded")
        return record

    @staticmethod
    def _verification_status(evidence: EvidenceInput) -> str:
        """Return whether evidence has a traceable local artifact/run source."""
        if evidence.artifact_path:
            artifact = _safe_artifact_path(evidence.artifact_path)
            if artifact and artifact.is_file():
                if GoalEvidenceMixin._artifact_hash_matches(artifact, evidence.artifact_hash):
                    return "verified"
        if evidence.run_id:
            run_dir = _safe_run_id(evidence.run_id)
            if run_dir and run_dir.is_dir():
                return "verified"
        return "unverified"

    @staticmethod
    def _artifact_hash_matches(path: Path, expected_hash: str | None) -> bool:
        if not expected_hash:
            return False
        try:
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
        except OSError:
            return False
        return digest == expected_hash.lower().removeprefix("sha256:")

    def _require_criterion(self, goal_id: str, criterion_id: str) -> GoalCriterion:
        # Normalize criterion_id: remove leading colon if present
        criterion_id = criterion_id.lstrip(':')
        row = self._conn.execute(
            """
            SELECT * FROM goal_criteria
            WHERE goal_id = ? AND criterion_id = ?
            """,
            (goal_id, criterion_id),
        ).fetchone()
        if row is None:
            raise ValueError(f"unknown criterion_id: {criterion_id}")
        return criterion_from_row(row)

    def _require_claim(self, goal_id: str, claim_id: str) -> GoalClaim:
        row = self._conn.execute(
            """
            SELECT * FROM goal_claims
            WHERE goal_id = ? AND claim_id = ?
            """,
            (goal_id, claim_id),
        ).fetchone()
        if row is None:
            raise ValueError(f"unknown claim_id: {claim_id}")
        return claim_from_row(row)

    def _get_evidence(self, evidence_id: str) -> EvidenceRecord | None:
        row = self._conn.execute(
            "SELECT * FROM goal_evidence WHERE evidence_id = ?",
            (evidence_id,),
        ).fetchone()
        return evidence_from_row(row) if row else None

    def _compute_progress(self, goal_id: str) -> float:
        """Compute progress_percent for a goal based on covered required criteria.

        Returns:
            Float in [0.0, 100.0]. Goals with no required criteria return 100.0.
        """

        # Read-only queries — use direct connection access (no transaction needed)
        goal_row = self._conn.execute(
            "SELECT * FROM goals WHERE goal_id = ?", (goal_id,)
        ).fetchone()
        if goal_row is None:
            return 0.0

        criteria_rows = self._conn.execute(
            "SELECT * FROM goal_criteria WHERE goal_id = ? ORDER BY created_at",
            (goal_id,),
        ).fetchall()
        evidence_rows = self._conn.execute(
            "SELECT * FROM goal_evidence WHERE goal_id = ? ORDER BY created_at",
            (goal_id,),
        ).fetchall()

        covered = 0
        required_total = 0
        for crit_row in criteria_rows:
            if not crit_row["required"]:
                continue
            required_total += 1
            criterion_id = crit_row["criterion_id"]
            if crit_row["status"] not in {"", "pending", "open", "unsatisfied", "missing", "stale", "too_weak"}:
                covered += 1
                continue
            for ev_row in evidence_rows:
                if ev_row["criterion_id"] == criterion_id:
                    covered += 1
                    break

        if required_total == 0:
            return 100.0
        return round(min(100.0, max(0.0, covered / required_total * 100.0)), 2)

    def _update_progress(self, goal_id: str) -> None:
        """Recompute and persist progress_percent for a goal.

        Must be called within an open write transaction (BEGIN IMMEDIATE).
        """
        pct = self._compute_progress(goal_id)
        self._conn.execute(
            "UPDATE goals SET progress_percent = ?, updated_at = ? WHERE goal_id = ?",
            (pct, now_iso(), goal_id),
        )

    def get_current_snapshot_by_id(self, goal_id: str) -> dict[str, Any] | None:
        """Return a snapshot dict for any goal by id (not just current)."""
        goal_row = self._conn.execute(
            "SELECT * FROM goals WHERE goal_id = ?", (goal_id,)
        ).fetchone()
        if goal_row is None:
            return None
        goal = goal_from_row(goal_row)
        criteria_rows = self._conn.execute(
            "SELECT * FROM goal_criteria WHERE goal_id = ? ORDER BY created_at",
            (goal_id,),
        ).fetchall()
        evidence_rows = self._conn.execute(
            "SELECT * FROM goal_evidence WHERE goal_id = ? ORDER BY created_at",
            (goal_id,),
        ).fetchall()
        return {
            "goal": _to_json_dict(goal),
            "criteria": [dict(r) for r in criteria_rows],
            "evidence": [dict(r) for r in evidence_rows],
            "evidence_count": len(evidence_rows),
        }

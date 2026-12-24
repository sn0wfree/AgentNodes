"""SQLite-backed store for finance research goals.

GoalStore 是唯一公开门面：本文件保留构造/关闭、目标 CRUD、子目标层级与写守卫；
schema 迁移（store_schema）、行映射（store_rows）、证据/快照/进度（store_evidence）、
状态机/完成/用量（store_lifecycle）、AEGIS journal（store_journal）按职责拆到同包模块。
"""

from __future__ import annotations

import sqlite3
import threading
from pathlib import Path

from agentnodes.apps.goal.models import (
    AuditRow,
    EvidenceRecord,
    GoalClaim,
    GoalCriterion,
    GoalRecord,
    GoalStatus,
    JournalEntry,
    RiskTier,
    StaleGoalError,
)
from agentnodes.apps.goal.policy import normalize_required_text, reject_live_execution_objective
from agentnodes.apps.goal.store_evidence import GoalEvidenceMixin
from agentnodes.apps.goal.store_journal import GoalJournalMixin
from agentnodes.apps.goal.store_lifecycle import GoalLifecycleMixin
from agentnodes.apps.goal.store_rows import (
    claim_from_row,
    criterion_from_row,
    evidence_from_row,
    goal_from_row,
    journal_from_row,
)
from agentnodes.apps.goal.store_schema import (
    init_schema,
    migrate_claims,
    migrate_p3b,
    migrate_user_id,
    resolve_session_owners,
)
from agentnodes.apps.goal.store_utils import (  # noqa: F401  兼容 re-export
    _default_db_path,
    _label_similarity,
    _safe_artifact_path,
    _safe_run_id,
    _to_json_dict,
)
from agentnodes.foundation.storage.sqlite import (
    connect,
    new_id,
    now_iso,
    synchronized,
    write_transaction,
)

_DB_PATH_ENV = "QUANTNODES_RESEARCH_GOAL_DB_PATH"

_CURRENT_STATUSES = {
    GoalStatus.ACTIVE,
    GoalStatus.PAUSED,
    GoalStatus.WAITING_USER,
    GoalStatus.NEEDS_REFRESH,
    GoalStatus.INSUFFICIENT_EVIDENCE,
    GoalStatus.COMPLIANCE_BLOCKED,
    GoalStatus.BUDGET_LIMITED,
}

_COMPLETION_RESULTS = {
    "satisfied",
    "satisfied_with_caveat",
    "not_applicable_user_accepted",
}


class GoalStore(GoalEvidenceMixin, GoalLifecycleMixin, GoalJournalMixin):
    """SQLite-backed store for finance research goals."""

    def __init__(self, db_path: Path | None = None) -> None:
        """Initialize the goal store.

        Args:
            db_path: SQLite database path. When omitted,
                ``QUANTNODES_RESEARCH_GOAL_DB_PATH`` can override the default.
        """
        self.db_path = Path(db_path) if db_path is not None else _default_db_path()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = connect(self.db_path)
        self._closed = False
        self._lock = threading.RLock()
        self._init_db()

    def close(self) -> None:
        """Close the underlying SQLite connection (idempotent).

        GoalStore owns one connection for its lifetime; always close
        instances created per-request (or use the context manager).
        Module-level long-lived stores (e.g. the agent loop's cached
        snapshot store) stay open for the process lifetime.
        """
        with self._lock:
            if not self._closed:
                try:
                    self._conn.close()
                except sqlite3.Error:
                    pass
                self._closed = True

    def __enter__(self) -> "GoalStore":
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def _init_db(self) -> None:
        """Create goal tables and indexes if they do not exist."""
        with self._lock:
            init_schema(self._conn)
        # P3-B migration: add progress_percent and parent_goal_id columns if missing
        self._migrate_p3b()
        # Isolation migration: add user_id column and backfill ownership (D1).
        self._migrate_user_id()
        # Claims tracking: predictions + outcome columns on goal_journal.
        self._migrate_claims()

    def _migrate_claims(self) -> None:
        """Add predictions_json / prediction_outcome_json to goal_journal."""
        migrate_claims(self._conn)

    def _migrate_p3b(self) -> None:
        """Add progress_percent and parent_goal_id columns to existing goals table."""
        migrate_p3b(self._conn)

    def _migrate_user_id(self) -> None:
        """Add user_id column to goals and backfill ownership (isolation D1)."""
        migrate_user_id(self._conn)

    @staticmethod
    def _resolve_session_owners() -> dict[str, str]:
        """Map session_id -> user_id across the unified session DB (best-effort)."""
        return resolve_session_owners()

    @synchronized
    def replace_goal(
        self,
        *,
        session_id: str,
        objective: str,
        criteria: list[str],
        supersede: bool = True,
        ui_summary: str = "",
        source: str = "api",
        protocol: str = "thesis_review",
        risk_tier: RiskTier = RiskTier.RESEARCH_GENERAL,
        token_budget: int | None = None,
        turn_budget: int | None = None,
        time_budget_seconds: int | None = None,
        parent_goal_id: str | None = None,
        workflow_id: str | None = None,
        user_id: str = "anonymous",
    ) -> GoalRecord:
        """Supersede the current goal and create a new active goal.

        Args:
            session_id: Owning session id — the isolation domain. chat
                sessions keep one active goal (supersede=True, default);
                a study passes its study_id with supersede=False so
                parallel studies never invalidate each other's goals.
            objective: Research objective.
            criteria: Required criteria generated by the finance protocol.
            supersede: When True (default), the session's existing active
                goals are marked SUPERSEDED (chat 1:1 semantics). When
                False the new goal coexists with any existing active goal
                in the same session domain (study parallel semantics).
            ui_summary: Optional compact summary.
            source: Source of goal creation.
            protocol: Finance research protocol name.
            risk_tier: Risk classification.
            token_budget: Optional token budget.
            turn_budget: Optional turn budget.
            time_budget_seconds: Optional wall-clock budget.
            parent_goal_id: Optional parent goal for sub-goal decomposition.
            workflow_id: Optional workflow config name绑定到 goal.

        Returns:
            The newly active goal.

        Raises:
            ValueError: If objective or criteria are empty or live-execution.
        """
        session_id = normalize_required_text(session_id, "session_id")
        objective = normalize_required_text(objective, "goal objective")
        reject_live_execution_objective(objective)
        if risk_tier is RiskTier.LIVE_TRADING_OR_EXECUTION:
            raise ValueError("live trading or execution goals are not supported")
        cleaned_criteria = [item.strip() for item in criteria if item.strip()]
        if not cleaned_criteria:
            raise ValueError("at least one goal criterion is required")
        for criterion in cleaned_criteria:
            reject_live_execution_objective(criterion)
        budgets = {
            "token_budget": token_budget,
            "turn_budget": turn_budget,
            "time_budget_seconds": time_budget_seconds,
        }
        for name, value in budgets.items():
            if value is not None and value <= 0:
                raise ValueError(f"{name} must be positive")

        now = now_iso()
        goal_id = new_id("goal")
        summary = ui_summary.strip() or objective[:80]
        current_values = [status.value for status in _CURRENT_STATUSES]
        placeholders = ",".join("?" for _ in current_values)

        with write_transaction(self._conn):
            if supersede:
                self._conn.execute(
                    f"""
                    UPDATE goals
                    SET status = ?, updated_at = ?, completed_at = COALESCE(completed_at, ?)
                    WHERE session_id = ? AND status IN ({placeholders})
                    """,
                    [GoalStatus.SUPERSEDED.value, now, now, session_id, *current_values],
                )
            self._conn.execute(
                """
                INSERT INTO goals (
                    goal_id, session_id, status, objective, ui_summary, source,
                    protocol, risk_tier, token_budget, turn_budget,
                    time_budget_seconds, created_at, updated_at, progress_percent,
                    parent_goal_id, workflow_id, user_id
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    goal_id,
                    session_id,
                    GoalStatus.ACTIVE.value,
                    objective,
                    summary,
                    source,
                    protocol,
                    risk_tier.value,
                    token_budget,
                    turn_budget,
                    time_budget_seconds,
                    now,
                    now,
                    0.0,
                    parent_goal_id,
                    workflow_id,
                    user_id,
                ),
            )
            self._conn.execute(
                """
                INSERT INTO goal_claims (
                    claim_id, goal_id, session_id, claim_type, text,
                    status, created_at, updated_at
                )
                VALUES (?, ?, ?, 'thesis', ?, 'active', ?, ?)
                """,
                (new_id("claim"), goal_id, session_id, objective, now, now),
            )
            for index, text in enumerate(cleaned_criteria):
                self._conn.execute(
                    """
                    INSERT INTO goal_criteria (
                        criterion_id, goal_id, session_id, text, required,
                        status, protocol_step, created_at, updated_at
                    )
                    VALUES (?, ?, ?, ?, 1, 'pending', ?, ?, ?)
                    """,
                    (
                        new_id("crit"),
                        goal_id,
                        session_id,
                        text,
                        f"step_{index + 1}",
                        now,
                        now,
                    ),
                )

        goal = self.get_goal(goal_id)
        if goal is None:
            raise RuntimeError("created goal could not be reloaded")
        return goal

    @synchronized
    def update_goal(
        self,
        *,
        session_id: str,
        goal_id: str,
        expected_goal_id: str,
        objective: str | None = None,
        ui_summary: str | None = None,
    ) -> GoalRecord:
        """Edit mutable goal metadata without superseding the active goal.

        Args:
            session_id: Owning session id.
            goal_id: Goal being mutated.
            expected_goal_id: Stale-write guard captured by the caller.
            objective: Optional replacement research objective.
            ui_summary: Optional compact display summary.

        Returns:
            Updated goal record.

        Raises:
            StaleGoalError: If the goal is stale or not current.
            ValueError: If the new objective is empty or unsafe.
        """
        with write_transaction(self._conn):
            goal = self._require_mutable_goal(session_id, goal_id, expected_goal_id)
            session_id = goal.session_id
            goal_id = goal.goal_id
            next_objective = goal.objective
            if objective is not None:
                next_objective = normalize_required_text(objective, "goal objective")
                reject_live_execution_objective(next_objective)
            next_summary = goal.ui_summary
            if ui_summary is not None:
                next_summary = ui_summary.strip() or next_objective[:80]
            elif objective is not None and goal.ui_summary == goal.objective[:80]:
                next_summary = next_objective[:80]
            now = now_iso()
            self._conn.execute(
                """
                UPDATE goals
                SET objective = ?, ui_summary = ?, updated_at = ?
                WHERE goal_id = ? AND session_id = ?
                """,
                (next_objective, next_summary, now, goal_id, session_id),
            )
            if objective is not None:
                self._conn.execute(
                    """
                    UPDATE goal_claims
                    SET text = ?, updated_at = ?
                    WHERE goal_id = ? AND session_id = ?
                        AND claim_type = 'thesis'
                        AND status = 'active'
                    """,
                    (next_objective, now, goal_id, session_id),
                )

        updated = self.get_goal(goal_id)
        if updated is None:
            raise RuntimeError("updated goal could not be reloaded")
        return updated

    @synchronized
    def get_goal(self, goal_id: str) -> GoalRecord | None:
        """Return a goal by id."""
        row = self._conn.execute(
            "SELECT * FROM goals WHERE goal_id = ?",
            (normalize_required_text(goal_id, "goal_id"),),
        ).fetchone()
        return self._goal_from_row(row) if row else None

    @synchronized
    def get_current_goal(self, session_id: str) -> GoalRecord | None:
        """Return the current goal for a session."""
        current_values = [status.value for status in _CURRENT_STATUSES]
        session_id = normalize_required_text(session_id, "session_id")
        placeholders = ",".join("?" for _ in current_values)
        row = self._conn.execute(
            f"""
            SELECT * FROM goals
            WHERE session_id = ? AND status IN ({placeholders})
            ORDER BY updated_at DESC
            LIMIT 1
            """,
            [session_id, *current_values],
        ).fetchone()
        return self._goal_from_row(row) if row else None

    @synchronized
    def list_goals(
        self,
        session_id: str | None = None,
        status: GoalStatus | None = None,
        limit: int = 100,
        user_id: str | None = None,
    ) -> list[GoalRecord]:
        """List goals, optionally filtered by session_id and/or status.

        Args:
            session_id: If provided, filter to this session only.
            status: If provided, filter to this status only.
            limit: Maximum number of goals to return (default 100).
            user_id: If provided and ``session_id`` is None, filter to this
                owner's goals only (isolation listing).

        Returns:
            List of GoalRecord objects, ordered by created_at DESC.
        """
        query = "SELECT * FROM goals WHERE 1=1"
        params: list = []
        if session_id:
            query += " AND session_id = ?"
            params.append(session_id)
        if not session_id and user_id:
            query += " AND user_id = ?"
            params.append(user_id)
        if status:
            query += " AND status = ?"
            params.append(status.value)
        query += " ORDER BY created_at DESC LIMIT ?"
        params.append(limit)

        with self._lock:
            rows = self._conn.execute(query, params).fetchall()
        return [self._goal_from_row(row) for row in rows]

    def delete_session_goals(self, session_id: str) -> int:
        """Delete all goal ledger rows for a session.

        Args:
            session_id: Session whose goal ledger should be removed.

        Returns:
            Number of goal rows deleted.
        """
        session_id = normalize_required_text(session_id, "session_id")
        with write_transaction(self._conn):
            row = self._conn.execute(
                "SELECT COUNT(*) FROM goals WHERE session_id = ?",
                (session_id,),
            ).fetchone()
            count = int(row[0]) if row else 0
            for table in (
                "goal_audits",
                "goal_evidence",
                "goal_criteria",
                "goal_claims",
                "goals",
            ):
                self._conn.execute(f"DELETE FROM {table} WHERE session_id = ?", (session_id,))
        return count

    def _require_mutable_goal(
        self,
        session_id: str,
        goal_id: str,
        expected_goal_id: str,
    ) -> GoalRecord:
        """Validate a goal is writable (stale + status guards only).

        v2 (decision D): the session is NOT part of the write guard — any
        executor identity (e.g. a study's micro session "study:{id}") may
        write to a goal it holds the goal_id/expected_goal_id for. Session
        remains a record field (query convenience); IDOR protection lives
        at the API layer (_fetch_session_owned).
        """
        if expected_goal_id != goal_id:
            raise StaleGoalError("expected_goal_id does not match target goal")
        session_id = normalize_required_text(session_id, "session_id")
        goal_id = normalize_required_text(goal_id, "goal_id")
        goal = self.get_goal(goal_id)
        if goal is None:
            raise StaleGoalError("goal not found")
        if goal.status not in _CURRENT_STATUSES:
            raise StaleGoalError(f"goal status {goal.status.value!r} is not mutable")
        return goal

    def _validate_completion_audit(
        self,
        goal: GoalRecord,
        audit: list[AuditRow],
    ) -> None:
        criteria = self.list_criteria(goal.goal_id)
        rows_by_criterion = {row.criterion_id: row for row in audit}
        for criterion in criteria:
            if not criterion.required:
                continue
            row = rows_by_criterion.get(criterion.criterion_id)
            if row is None:
                raise ValueError(f"missing audit row for criterion {criterion.criterion_id}")
            if row.result not in _COMPLETION_RESULTS:
                raise ValueError(f"criterion {criterion.criterion_id} is not satisfied")
            if row.result in {"satisfied", "satisfied_with_caveat"} and not row.evidence_ids:
                raise ValueError("complete goals require verified evidence")
            if row.result == "not_applicable_user_accepted" and not row.notes.strip():
                raise ValueError("not-applicable criteria require acceptance notes")
            has_verified_evidence = False
            for evidence_id in row.evidence_ids:
                evidence = self._get_evidence(evidence_id)
                if evidence is None or evidence.goal_id != goal.goal_id:
                    raise ValueError(f"unknown evidence_id: {evidence_id}")
                if evidence.criterion_id != criterion.criterion_id:
                    raise ValueError(
                        f"evidence {evidence_id} does not match criterion {criterion.criterion_id}"
                    )
                if evidence.verification_status == "verified":
                    has_verified_evidence = True
            if row.result in {"satisfied", "satisfied_with_caveat"} and not has_verified_evidence:
                raise ValueError("complete goals require verified evidence")

    @synchronized
    def decompose_goal(
        self,
        *,
        parent_goal_id: str,
        sub_objectives: list[str],
        default_criteria: list[str] | None = None,
    ) -> list[GoalRecord]:
        """Decompose a parent goal into multiple sub-goals.

        Each sub-objective becomes a new active goal with the parent_goal_id set.
        Sub-goals share the parent's session_id.

        Args:
            parent_goal_id: The goal to decompose.
            sub_objectives: List of sub-goal objectives (must be non-empty).
            default_criteria: Criteria applied to each sub-goal. Defaults to
                ``default_goal_criteria()``.

        Returns:
            List of newly created sub-goals.
        """
        parent_row = self._conn.execute(
            "SELECT * FROM goals WHERE goal_id = ?", (parent_goal_id,)
        ).fetchone()
        if parent_row is None:
            raise ValueError(f"unknown parent_goal_id: {parent_goal_id}")
        parent = self._goal_from_row(parent_row)

        if not sub_objectives:
            raise ValueError("sub_objectives cannot be empty")

        from agentnodes.apps.goal.context import default_goal_criteria
        criteria = default_criteria or default_goal_criteria()

        sub_goals: list[GoalRecord] = []
        for obj in sub_objectives:
            sub = self.replace_goal(
                session_id=parent.session_id,
                objective=obj,
                criteria=criteria,
                ui_summary=f"[sub of {parent_goal_id}] {obj[:60]}",
                source="decomposition",
                protocol=parent.protocol,
                risk_tier=parent.risk_tier,
                token_budget=parent.token_budget,
                turn_budget=parent.turn_budget,
                time_budget_seconds=parent.time_budget_seconds,
                parent_goal_id=parent_goal_id,
            )
            sub_goals.append(sub)
        return sub_goals

    @synchronized
    def list_sub_goals(self, parent_goal_id: str) -> list[GoalRecord]:
        """Return all sub-goals of a parent goal (any status)."""
        rows = self._conn.execute(
            "SELECT * FROM goals WHERE parent_goal_id = ? ORDER BY created_at",
            (parent_goal_id,),
        ).fetchall()
        return [self._goal_from_row(r) for r in rows]

    def list_parent_goals(self, child_goal_id: str) -> list[GoalRecord]:
        """Return the chain of ancestors for a sub-goal (parent, grandparent, ...)."""
        chain: list[GoalRecord] = []
        current_id: str | None = child_goal_id
        seen: set[str] = set()
        while current_id and current_id not in seen:
            seen.add(current_id)
            row = self._conn.execute(
                "SELECT * FROM goals WHERE goal_id = ?", (current_id,)
            ).fetchone()
            if row is None:
                break
            goal = self._goal_from_row(row)
            if goal.parent_goal_id is None:
                break
            parent_row = self._conn.execute(
                "SELECT * FROM goals WHERE goal_id = ?", (goal.parent_goal_id,)
            ).fetchone()
            if parent_row is None:
                break
            parent = self._goal_from_row(parent_row)
            chain.append(parent)
            current_id = parent.goal_id
        return chain

    # ── Row mappers (delegates to store_rows) ────────────────

    @staticmethod
    def _goal_from_row(row: sqlite3.Row) -> GoalRecord:
        return goal_from_row(row)

    @staticmethod
    def _criterion_from_row(row: sqlite3.Row) -> GoalCriterion:
        return criterion_from_row(row)

    @staticmethod
    def _claim_from_row(row: sqlite3.Row) -> GoalClaim:
        return claim_from_row(row)

    @staticmethod
    def _evidence_from_row(row: sqlite3.Row) -> EvidenceRecord:
        return evidence_from_row(row)

    def _journal_from_row(self, row: sqlite3.Row) -> JournalEntry:
        return journal_from_row(row)

"""GoalStore 状态机 / 完成 / 用量 mixin（从 store.py 拆出，W-split）。

update_status / complete_lite / _on_goal_complete / account_usage。
写守卫 _require_mutable_goal、完成审计校验与进度更新仍由 GoalStore 组合提供；
get_goal 的调用次数契约（守卫 1 次 + 重载 1 次）保持不变。
"""
from __future__ import annotations

import logging
import sqlite3
from typing import Any

from agentnodes.apps.goal.models import AuditRow, GoalRecord, GoalStatus
from agentnodes.foundation.storage.sqlite import (
    json_dumps,
    new_id,
    now_iso,
    synchronized,
    write_transaction,
)

# 日志通道名保持原 store.py 的 logger 名（caplog / 日志过滤契约）
logger = logging.getLogger("agentnodes.apps.goal.store")


class GoalLifecycleMixin:
    """Host surface：由 GoalStore 提供。"""

    _conn: sqlite3.Connection
    _lock: Any
    get_goal: Any
    list_criteria: Any
    list_evidence: Any
    _require_mutable_goal: Any
    _validate_completion_audit: Any
    _update_progress: Any

    @synchronized
    def update_status(
        self,
        *,
        session_id: str,
        goal_id: str,
        expected_goal_id: str,
        status: GoalStatus,
        audit: list[AuditRow] | None = None,
        recap: str | None = None,
    ) -> GoalRecord:
        """Update a goal status with stale-goal and completion validation."""
        with write_transaction(self._conn):
            goal = self._require_mutable_goal(session_id, goal_id, expected_goal_id)
            session_id = goal.session_id
            goal_id = goal.goal_id
            if status is GoalStatus.COMPLETE:
                self._validate_completion_audit(goal, audit or [])

            now = now_iso()
            completed_at = now if status in {
                GoalStatus.COMPLETE,
                GoalStatus.BLOCKED,
                GoalStatus.CANCELLED,
                GoalStatus.SUPERSEDED,
                GoalStatus.USAGE_LIMITED,
            } else None
            self._conn.execute(
                """
                UPDATE goals
                SET status = ?, updated_at = ?, completed_at = COALESCE(?, completed_at),
                    recap = COALESCE(?, recap)
                WHERE goal_id = ? AND session_id = ?
                """,
                (status.value, now, completed_at, recap, goal_id, session_id),
            )
            if audit:
                self._conn.execute(
                    """
                    INSERT INTO goal_audits (
                        audit_id, goal_id, session_id, audit_type, result,
                        rows_json, created_at
                    )
                    VALUES (?, ?, ?, 'completion', ?, ?, ?)
                    """,
                    (
                        new_id("audit"),
                        goal_id,
                        session_id,
                        status.value,
                        json_dumps([row.__dict__ for row in audit]),
                        now,
                    ),
                )
            if audit and status is GoalStatus.COMPLETE:
                for row in audit:
                    self._conn.execute(
                        """
                        UPDATE goal_criteria
                        SET status = ?, updated_at = ?
                        WHERE goal_id = ? AND session_id = ? AND criterion_id = ?
                        """,
                        (row.result, now, goal_id, session_id, row.criterion_id),
                    )

            # P3-B: Recompute progress_percent after status update
            self._update_progress(goal_id)

            # P3-D2: On COMPLETE, trigger goal completion hooks (hypothesis monitoring)
            if status is GoalStatus.COMPLETE:
                self._on_goal_complete(session_id, goal_id)

        updated = self.get_goal(goal_id)
        if updated is None:
            raise RuntimeError("updated goal could not be reloaded")
        return updated

    def complete_lite(
        self,
        *,
        session_id: str,
        goal_id: str,
        expected_goal_id: str,
        recap: str | None = None,
    ) -> GoalRecord:
        """Complete a goal in lite mode — evidence coverage only, no audit.

        Lite mode verifies that every required criterion has at least one
        linked evidence record, but does NOT require audit rows or verified
        status.  Suitable for quick research and exploratory analysis.

        Args:
            session_id: Owning session id.
            goal_id: Goal to complete.
            expected_goal_id: Stale-write guard (must match goal_id).
            recap: Optional completion summary.

        Returns:
            Updated GoalRecord.

        Raises:
            StaleGoalError: If goal is not current or id mismatch.
            ValueError: If required criteria lack evidence.
        """
        with write_transaction(self._conn):
            goal = self._require_mutable_goal(session_id, goal_id, expected_goal_id)
            session_id = goal.session_id
            goal_id = goal.goal_id

            # Lite validation: every required criterion must have evidence
            criteria = self.list_criteria(goal_id)
            evidence = self.list_evidence(goal_id)
            evidence_by_criterion: dict[str, list] = {}
            for ev in evidence:
                cid = ev.criterion_id
                if cid:
                    evidence_by_criterion.setdefault(cid, []).append(ev)

            for criterion in criteria:
                if not criterion.required:
                    continue
                if not evidence_by_criterion.get(criterion.criterion_id):
                    raise ValueError(
                        f"Criterion {criterion.criterion_id} ({criterion.text}) "
                        "lacks evidence — cannot complete in lite mode"
                    )

            now = now_iso()
            self._conn.execute(
                """
                UPDATE goals
                SET status = ?, updated_at = ?, completed_at = COALESCE(?, completed_at),
                    recap = COALESCE(?, recap)
                WHERE goal_id = ? AND session_id = ?
                """,
                (GoalStatus.COMPLETE.value, now, now, recap, goal_id, session_id),
            )

            # Write a synthetic audit row for record-keeping
            self._conn.execute(
                """
                INSERT INTO goal_audits (
                    audit_id, goal_id, session_id, audit_type, result,
                    rows_json, created_at
                )
                VALUES (?, ?, ?, 'completion_lite', ?, ?, ?)
                """,
                (
                    new_id("audit"),
                    goal_id,
                    session_id,
                    GoalStatus.COMPLETE.value,
                    json_dumps([{
                        "criterion_id": c.criterion_id,
                        "result": "satisfied",
                        "evidence_ids": [
                            ev.evidence_id for ev in evidence
                            if ev.criterion_id == c.criterion_id
                        ],
                        "notes": "(lite completion)",
                    } for c in criteria if c.required]),
                    now,
                ),
            )

            self._update_progress(goal_id)
            self._on_goal_complete(session_id, goal_id)

        updated = self.get_goal(goal_id)
        if updated is None:
            raise RuntimeError("updated goal could not be reloaded")
        return updated

    def _on_goal_complete(self, session_id: str, goal_id: str) -> None:
        """Hook fired when a goal reaches COMPLETE status.

        P3-D2: Auto-transition linked hypotheses to monitoring.
        Failures are swallowed (logged at most) to avoid breaking the loop.

        **可选依赖（R1 恢复期）**：``apps.hypothesis`` 已在做减法批次 2
        归档，``HypothesisRegistry`` 运行期不存在。按 W1 理念三，依赖
        缺失**不静默**：显式记一条 debug 说明「hypothesis 域不可用，跳过
        linked hypothesis 转换」，goal 完成流程继续。其余异常仍吞掉，
        但日志降噪为 ``logger.info(..., exc_info=False)``——这里不是错误
        路径，不需要 traceback 噪音。
        """
        try:
            from agentnodes.apps.hypothesis import HypothesisRegistry  # dangling-import: ok
        except ImportError:
            logger.debug(
                "Goal-complete hook: hypothesis domain unavailable, "
                "skipping linked-hypothesis transition (goal_id=%s)",
                goal_id,
            )
            return
        try:
            registry = HypothesisRegistry()
            linked = registry.list_by_goal(goal_id)
            for hyp in linked:
                # Only transition if in a continuable state
                if hyp.status in ("validated", "testing"):
                    try:
                        registry.update(
                            hyp.hypothesis_id,
                            status="monitoring",
                            invalidation_notes=(
                                f"{hyp.invalidation_notes}\nGoal {goal_id} completed"
                                if hyp.invalidation_notes
                                else f"Goal {goal_id} completed"
                            ),
                        )
                        logger.info(
                            "Goal-complete hook: hypothesis %s -> monitoring",
                            hyp.hypothesis_id,
                        )
                    except ValueError as exc:
                        logger.debug(
                            "Hypothesis %s transition skipped: %s",
                            hyp.hypothesis_id, exc,
                        )
        except Exception as exc:  # noqa: BLE001
            logger.info(
                "Goal-complete hook failed: %s", exc, exc_info=False,
            )

    @synchronized
    def account_usage(
        self,
        *,
        session_id: str,
        goal_id: str,
        expected_goal_id: str,
        token_delta: int = 0,
        time_delta_seconds: int = 0,
        turn_delta: int = 0,
    ) -> GoalRecord:
        """Account usage and move the goal to budget_limited if needed."""
        if min(token_delta, time_delta_seconds, turn_delta) < 0:
            raise ValueError("usage deltas must be non-negative")

        with write_transaction(self._conn):
            goal = self._require_mutable_goal(session_id, goal_id, expected_goal_id)
            session_id = goal.session_id
            goal_id = goal.goal_id
            tokens_used = goal.tokens_used + token_delta
            time_used_seconds = goal.time_used_seconds + time_delta_seconds
            turns_used = goal.turns_used + turn_delta
            crosses_budget = (
                (goal.token_budget is not None and tokens_used >= goal.token_budget)
                or (
                    goal.time_budget_seconds is not None
                    and time_used_seconds >= goal.time_budget_seconds
                )
                or (goal.turn_budget is not None and turns_used >= goal.turn_budget)
            )
            next_status = GoalStatus.BUDGET_LIMITED if crosses_budget else goal.status
            now = now_iso()
            self._conn.execute(
                """
                UPDATE goals
                SET tokens_used = ?, time_used_seconds = ?, turns_used = ?,
                    status = ?, updated_at = ?
                WHERE goal_id = ? AND session_id = ?
                """,
                (
                    tokens_used,
                    time_used_seconds,
                    turns_used,
                    next_status.value,
                    now,
                    goal_id,
                    session_id,
                ),
            )

        updated = self.get_goal(goal_id)
        if updated is None:
            raise RuntimeError("usage-updated goal could not be reloaded")
        return updated

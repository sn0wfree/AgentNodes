"""GoalStore AEGIS journal mixin（从 store.py 拆出，W-split）。

goal_journal 表读写、新颖性 / 回归检查与跨轮次上下文构建；独立于目标状态机。
"""
from __future__ import annotations

import logging
import sqlite3
from typing import Any

from agentnodes.apps.goal.models import JournalEntry
from agentnodes.apps.goal.store_rows import journal_from_row
from agentnodes.apps.goal.store_utils import _label_similarity
from agentnodes.foundation.storage.sqlite import (
    json_dumps,
    new_id,
    now_iso,
    synchronized,
    write_transaction,
)

# 日志通道名保持原 store.py 的 logger 名（caplog / 日志过滤契约）
logger = logging.getLogger("agentnodes.apps.goal.store")


class GoalJournalMixin:
    """Host surface：由 GoalStore 提供。"""

    _conn: sqlite3.Connection
    _lock: Any

    @synchronized
    def append_journal_entry(
        self,
        goal_id: str,
        session_id: str,
        round_num: int,
        hypothesis_id: str,
        label: str,
        levers: list[str] | None = None,
        predicted_affected: list[str] | None = None,
        changeset: dict | None = None,
        retry_rationale: str | None = None,
        predictions: dict | None = None,
    ) -> "JournalEntry":
        """Append a journal entry for a round's hypothesis.

        ``predictions`` carries the falsifiable claims captured BEFORE the
        backtest runs (at the novelty gate). Missing/empty predictions are
        stored as ``{}`` — claims tracking is optional by design.
        """
        now = now_iso()
        entry_id = new_id("journal")
        with write_transaction(self._conn):
            self._conn.execute(
                """
                INSERT INTO goal_journal (
                    entry_id, goal_id, session_id, round_num,
                    hypothesis_id, label, levers_json,
                    predicted_affected_json, gating_outcome,
                    gating_attribution_json, changeset_json,
                    retry_rationale, archived_reason,
                    predictions_json, prediction_outcome_json,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', '{}', ?, ?, NULL, ?, '{}', ?, ?)
                """,
                (
                    entry_id, goal_id, session_id, round_num,
                    hypothesis_id, label, json_dumps(levers or []),
                    json_dumps(predicted_affected or []),
                    json_dumps(changeset) if changeset else None,
                    retry_rationale,
                    json_dumps(predictions or {}),
                    now, now,
                ),
            )
        return JournalEntry(
            entry_id=entry_id, goal_id=goal_id, session_id=session_id,
            round_num=round_num, hypothesis_id=hypothesis_id, label=label,
            levers=levers or [], predicted_affected=predicted_affected or [],
            predictions=dict(predictions or {}),
            gating_outcome="pending", changeset=changeset,
            retry_rationale=retry_rationale, created_at=now, updated_at=now,
        )

    @synchronized
    def fill_journal_attribution(
        self,
        goal_id: str,
        session_id: str,
        round_num: int,
        outcome: str,
        attribution: dict,
        levers: list[str] | None = None,
        changeset: dict | None = None,
    ) -> bool:
        """Update the latest journal entry for a round with attribution result.

        ``levers`` / ``changeset`` optionally backfill fields left empty by
        the pre-backtest claims capture (two-phase write pattern).
        """
        now = now_iso()
        with write_transaction(self._conn):
            cur = self._conn.execute(
                """
                UPDATE goal_journal
                SET gating_outcome = ?, gating_attribution_json = ?,
                    levers_json = COALESCE(?, levers_json),
                    changeset_json = COALESCE(?, changeset_json),
                    updated_at = ?
                WHERE goal_id = ? AND session_id = ? AND round_num = ?
                  AND gating_outcome = 'pending'
                """,
                (outcome, json_dumps(attribution),
                 json_dumps(levers) if levers is not None else None,
                 json_dumps(changeset) if changeset else None,
                 now, goal_id, session_id, round_num),
            )
        return cur.rowcount > 0

    @synchronized
    def fill_journal_prediction_outcome(
        self,
        goal_id: str,
        session_id: str,
        round_num: int,
        outcome: dict,
    ) -> bool:
        """Backfill the prediction outcome on a round's journal entry.

        Called post-backtest with ``validate_predictions`` output, e.g.
        ``{"sharpe": {"actual": 0.55, "abs_error": 0.25,
        "direction_correct": true, "within_tolerance": true}}``.
        Returns False when the round has no pending journal entry.
        """
        now = now_iso()
        with write_transaction(self._conn):
            cur = self._conn.execute(
                """
                UPDATE goal_journal
                SET prediction_outcome_json = ?, updated_at = ?
                WHERE goal_id = ? AND session_id = ? AND round_num = ?
                  AND prediction_outcome_json = '{}'
                """,
                (json_dumps(outcome), now, goal_id, session_id, round_num),
            )
        return cur.rowcount > 0

    @synchronized
    def list_journal_entries(
        self, goal_id: str, limit: int = 50
    ) -> list["JournalEntry"]:
        """Return journal entries for a goal, newest first."""
        rows = self._conn.execute(
            "SELECT * FROM goal_journal WHERE goal_id = ? "
            "ORDER BY round_num DESC, created_at DESC LIMIT ?",
            (goal_id, limit),
        ).fetchall()
        return [journal_from_row(r) for r in rows]

    @synchronized
    def get_latest_journal_entry(
        self, goal_id: str
    ) -> "JournalEntry | None":
        """Return the most recent journal entry for a goal."""
        row = self._conn.execute(
            "SELECT * FROM goal_journal WHERE goal_id = ? "
            "ORDER BY round_num DESC, created_at DESC LIMIT 1",
            (goal_id,),
        ).fetchone()
        return journal_from_row(row) if row else None

    @synchronized
    def check_novelty(
        self,
        goal_id: str,
        hypothesis_id: str,
        levers: list[str],
        predicted_affected: list[str],
    ) -> tuple[bool, str | None]:
        """Check if a hypothesis is novel enough to proceed.

        Returns (is_novel, reason). Blocks if:
        1. Exact hypothesis_id duplicate
        2. Signature duplicate (same levers + predicted_affected, needs retry_rationale)
        3. Label similarity > 0.85
        """
        entries = self.list_journal_entries(goal_id, limit=50)
        for entry in entries:
            if entry.hypothesis_id == hypothesis_id:
                return False, f"duplicate hypothesis_id: {hypothesis_id}"
            if (set(entry.levers) == set(levers)
                    and set(entry.predicted_affected) == set(predicted_affected)):
                if entry.gating_outcome == "reverted":
                    return False, (
                        f"signature duplicate (reverted): "
                        f"levers={levers}, tasks={predicted_affected}"
                    )
            # Label similarity > 0.85
            if entry.label and hypothesis_id:
                if _label_similarity(entry.label, hypothesis_id) > 0.85:
                    return False, f"similar label: {entry.label[:40]}"
        return True, None

    @synchronized
    def check_regression(
        self,
        goal_id: str,
        attribution: dict[str, str],
    ) -> tuple[bool, list[str]]:
        """Check if attribution reveals any regression of previously-solved tasks.

        Returns (passes, regressed_tasks). If any predicted task regressed,
        the round is soft-flagged (not hard-rejected per user decision).
        """
        regressed = [
            tid for tid, outcome in attribution.items()
            if outcome == "regressed"
        ]
        return len(regressed) == 0, regressed

    @synchronized
    def archive_rejected_edit(
        self,
        goal_id: str,
        round_num: int,
        hypothesis_id: str,
        reason: str,
        detail: str,
    ) -> bool:
        """Archive a rejected edit by setting archived_reason on the latest entry."""
        now = now_iso()
        with write_transaction(self._conn):
            cur = self._conn.execute(
                """
                UPDATE goal_journal
                SET archived_reason = ?, updated_at = ?
                WHERE goal_id = ? AND round_num = ? AND hypothesis_id = ?
                  AND archived_reason IS NULL
                """,
                (f"{reason}: {detail}", now, goal_id, round_num, hypothesis_id),
            )
        return cur.rowcount > 0

    @synchronized
    def build_journal_context(
        self,
        goal_id: str,
        current_round: int,
        recent_window: int = 5,
    ) -> str:
        """Build a Markdown context string from recent journal entries.

        Injected into the researcher prompt so the LLM sees what has
        been tried and what worked/failed.
        """
        entries = self.list_journal_entries(goal_id, limit=recent_window)
        if not entries:
            return ""
        lines = ["<journal-history>", "跨轮次进化记忆（最近实验）："]
        for e in entries:
            outcome_tag = f"[{e.gating_outcome}]" if e.gating_outcome != "pending" else ""
            regressed = [
                tid for tid, out in (e.gating_attribution or {}).items()
                if out == "regressed"
            ]
            regressed_tag = f" ⚠回归: {','.join(regressed)}" if regressed else ""
            lines.append(
                f"  R{e.round_num} {outcome_tag} "
                f"hypothesis: {e.label[:60]}; "
                f"levers: {','.join(e.levers)}; "
                f"tasks: {','.join(e.predicted_affected)}"
                f"{regressed_tag}"
            )
        # Claims calibration (F: falsifiable-prediction self-calibration)
        #
        # **可选依赖（R1 恢复期）**：``agentnodes.apps.study`` 已在做减法
        # 批次 3 **直删无档案**，``study.method.claims`` 永久不可用。此段
        # 只是可选的统计增强（预测命中率 / 平均绝对误差），不是必需——
        # 导入失败时**跳过该段**（不追加到 lines），记一条 debug 即可，
        # 不能抛 ImportError 打断整个 journal context 构建。
        # 保留这段代码作为**未来恢复 study 域时的锚点**：若将来重建
        # claims calibration，只需让 ``summarize_prediction_accuracy`` 再次
        # 可导入，本段即自动生效。
        try:
            from agentnodes.apps.study.method.claims import (  # dangling-import: ok
                summarize_prediction_accuracy,
            )
        except ImportError:
            logger.debug(
                "build_journal_context: study.method.claims unavailable, "
                "skipping claims calibration section (goal_id=%s)",
                goal_id,
            )
        else:
            stats = summarize_prediction_accuracy(entries)
            if stats["n_predictions"]:
                hit = stats["direction_hit_rate"]
                err = stats["mean_abs_error"]
                lines.append(
                    f"  <claims-calibration n={stats['n_predictions']}"
                    f" validated={stats['n_validated']}"
                    f" direction_hit_rate={hit}"
                    f" mean_abs_error={err}>"
                    "你过去的预测命中率如上——据此校准本轮 predictions 的方向与幅度。"
                )
        lines.append("</journal-history>")
        return "\n".join(lines)

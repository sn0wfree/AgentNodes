"""GoalStore 行映射纯函数（从 store.py 拆出，W-split）。"""
from __future__ import annotations

import sqlite3
from typing import cast

from agentnodes.apps.goal.models import (
    EvidenceRecord,
    GoalClaim,
    GoalCriterion,
    GoalRecord,
    GoalStatus,
    JournalEntry,
    RiskTier,
)
from agentnodes.foundation.storage.sqlite import json_loads


def goal_from_row(row: sqlite3.Row) -> GoalRecord:
    return GoalRecord(
        goal_id=row["goal_id"],
        session_id=row["session_id"],
        status=GoalStatus(row["status"]),
        objective=row["objective"],
        ui_summary=row["ui_summary"],
        source=row["source"],
        protocol=row["protocol"],
        risk_tier=RiskTier(row["risk_tier"]),
        token_budget=row["token_budget"],
        tokens_used=row["tokens_used"],
        turn_budget=row["turn_budget"],
        turns_used=row["turns_used"],
        time_budget_seconds=row["time_budget_seconds"],
        time_used_seconds=row["time_used_seconds"],
        budget_wrapup_sent=bool(row["budget_wrapup_sent"]),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        completed_at=row["completed_at"],
        recap=row["recap"],
        progress_percent=float(row["progress_percent"]) if row["progress_percent"] is not None else 0.0,
        parent_goal_id=row["parent_goal_id"] if "parent_goal_id" in row.keys() else None,
        workflow_id=row["workflow_id"] if "workflow_id" in row.keys() else None,
        user_id=row["user_id"] if "user_id" in row.keys() else None,
    )


def criterion_from_row(row: sqlite3.Row) -> GoalCriterion:
    return GoalCriterion(
        criterion_id=row["criterion_id"],
        goal_id=row["goal_id"],
        session_id=row["session_id"],
        text=row["text"],
        required=bool(row["required"]),
        status=row["status"],
        freshness_requirement=row["freshness_requirement"],
        protocol_step=row["protocol_step"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def claim_from_row(row: sqlite3.Row) -> GoalClaim:
    return GoalClaim(
        claim_id=row["claim_id"],
        goal_id=row["goal_id"],
        session_id=row["session_id"],
        claim_type=row["claim_type"],
        text=row["text"],
        status=row["status"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def evidence_from_row(row: sqlite3.Row) -> EvidenceRecord:
    return EvidenceRecord(
        evidence_id=row["evidence_id"],
        goal_id=row["goal_id"],
        session_id=row["session_id"],
        text=row["text"],
        criterion_id=row["criterion_id"],
        claim_id=row["claim_id"],
        evidence_type=row["evidence_type"],
        tool_call_id=row["tool_call_id"],
        run_id=row["run_id"],
        source_provider=row["source_provider"],
        source_type=row["source_type"],
        source_uri=row["source_uri"],
        symbol_universe=cast(list, json_loads(row["symbol_universe_json"], [])),
        benchmark=cast(list, json_loads(row["benchmark_json"], [])),
        timeframe=row["timeframe"],
        method=row["method"],
        assumptions=cast(dict, json_loads(row["assumptions_json"], {})),
        artifact_path=row["artifact_path"],
        artifact_hash=row["artifact_hash"],
        retrieved_at=row["retrieved_at"],
        data_as_of=row["data_as_of"],
        freshness_status=row["freshness_status"],
        verification_status=row["verification_status"],
        confidence=row["confidence"],
        caveat=row["caveat"],
        contradicts_claim_ids=cast(list, json_loads(row["contradicts_claim_ids_json"], [])),
        hypothesis_id=row["hypothesis_id"] if "hypothesis_id" in row.keys() else None,
        created_at=row["created_at"],
    )


def journal_from_row(row: sqlite3.Row) -> "JournalEntry":
    return JournalEntry(
        entry_id=row["entry_id"],
        goal_id=row["goal_id"],
        session_id=row["session_id"],
        round_num=row["round_num"],
        hypothesis_id=row["hypothesis_id"],
        label=row["label"],
        levers=cast(list, json_loads(row["levers_json"], [])),
        predicted_affected=cast(list, json_loads(row["predicted_affected_json"], [])),
        predictions=cast(dict, json_loads(row["predictions_json"], {})),
        prediction_outcome=cast(dict, json_loads(row["prediction_outcome_json"], {})),
        gating_outcome=row["gating_outcome"],
        gating_attribution=cast(dict, json_loads(row["gating_attribution_json"], {})),
        changeset=json_loads(row["changeset_json"], None),
        retry_rationale=row["retry_rationale"],
        archived_reason=row["archived_reason"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )

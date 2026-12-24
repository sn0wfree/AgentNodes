"""GoalStore schema DDL 与迁移（从 store.py 拆出，W-split）。

建表语句与迁移顺序保持原样：init_schema -> migrate_p3b -> migrate_user_id -> migrate_claims。
"""
from __future__ import annotations

import sqlite3

from agentnodes.foundation.storage.sqlite import (
    set_user_version,
    table_columns,
    user_version,
)

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS goals (
    goal_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    status TEXT NOT NULL,
    objective TEXT NOT NULL,
    ui_summary TEXT NOT NULL,
    source TEXT NOT NULL,
    protocol TEXT NOT NULL,
    risk_tier TEXT NOT NULL,
    token_budget INTEGER,
    tokens_used INTEGER NOT NULL DEFAULT 0,
    turn_budget INTEGER,
    turns_used INTEGER NOT NULL DEFAULT 0,
    time_budget_seconds INTEGER,
    time_used_seconds INTEGER NOT NULL DEFAULT 0,
    budget_wrapup_sent INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    completed_at TEXT,
    recap TEXT,
    progress_percent REAL NOT NULL DEFAULT 0.0,
    parent_goal_id TEXT,
    workflow_id TEXT
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_goals_one_current_per_session
    ON goals(session_id)
    WHERE status IN (
        'active',
        'paused',
        'waiting_user',
        'needs_refresh',
        'insufficient_evidence',
        'compliance_blocked',
        'budget_limited'
    );

CREATE TABLE IF NOT EXISTS goal_claims (
    claim_id TEXT PRIMARY KEY,
    goal_id TEXT NOT NULL,
    session_id TEXT NOT NULL,
    claim_type TEXT NOT NULL,
    text TEXT NOT NULL,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY(goal_id) REFERENCES goals(goal_id)
);

CREATE INDEX IF NOT EXISTS idx_goal_claims_goal
    ON goal_claims(goal_id, status);

CREATE TABLE IF NOT EXISTS goal_criteria (
    criterion_id TEXT PRIMARY KEY,
    goal_id TEXT NOT NULL,
    session_id TEXT NOT NULL,
    text TEXT NOT NULL,
    required INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL DEFAULT 'pending',
    freshness_requirement TEXT,
    protocol_step TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY(goal_id) REFERENCES goals(goal_id)
);

CREATE INDEX IF NOT EXISTS idx_goal_criteria_goal
    ON goal_criteria(goal_id, status);

CREATE TABLE IF NOT EXISTS goal_evidence (
    evidence_id TEXT PRIMARY KEY,
    goal_id TEXT NOT NULL,
    session_id TEXT NOT NULL,
    criterion_id TEXT,
    claim_id TEXT,
    evidence_type TEXT NOT NULL,
    text TEXT NOT NULL,
    tool_call_id TEXT,
    run_id TEXT,
    source_provider TEXT,
    source_type TEXT,
    source_uri TEXT,
    symbol_universe_json TEXT NOT NULL DEFAULT '[]',
    benchmark_json TEXT NOT NULL DEFAULT '[]',
    timeframe TEXT,
    method TEXT,
    assumptions_json TEXT NOT NULL DEFAULT '{}',
    artifact_path TEXT,
    artifact_hash TEXT,
    retrieved_at TEXT NOT NULL,
    data_as_of TEXT,
    freshness_status TEXT NOT NULL DEFAULT 'unknown',
    verification_status TEXT NOT NULL DEFAULT 'unverified',
    confidence TEXT,
    caveat TEXT,
    contradicts_claim_ids_json TEXT NOT NULL DEFAULT '[]',
    hypothesis_id TEXT,
    created_at TEXT NOT NULL,
    FOREIGN KEY(goal_id) REFERENCES goals(goal_id)
);

CREATE INDEX IF NOT EXISTS idx_goal_evidence_goal
    ON goal_evidence(goal_id, created_at);

CREATE TABLE IF NOT EXISTS goal_audits (
    audit_id TEXT PRIMARY KEY,
    goal_id TEXT NOT NULL,
    session_id TEXT NOT NULL,
    audit_type TEXT NOT NULL,
    result TEXT NOT NULL,
    rows_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    FOREIGN KEY(goal_id) REFERENCES goals(goal_id)
);

CREATE TABLE IF NOT EXISTS goal_journal (
    entry_id                TEXT PRIMARY KEY,
    goal_id                 TEXT NOT NULL,
    session_id              TEXT NOT NULL,
    round_num               INTEGER NOT NULL,
    hypothesis_id           TEXT NOT NULL,
    label                   TEXT NOT NULL,
    levers_json             TEXT NOT NULL DEFAULT '[]',
    predicted_affected_json TEXT NOT NULL DEFAULT '[]',
    gating_outcome          TEXT NOT NULL DEFAULT 'pending',
    gating_attribution_json TEXT NOT NULL DEFAULT '{}',
    changeset_json          TEXT,
    retry_rationale         TEXT,
    archived_reason         TEXT,
    created_at              TEXT NOT NULL,
    updated_at              TEXT NOT NULL,
    FOREIGN KEY(goal_id) REFERENCES goals(goal_id)
);
"""


def init_schema(conn: sqlite3.Connection) -> None:
    """Create goal tables and indexes if they do not exist."""
    conn.executescript(SCHEMA_SQL)
    if user_version(conn) < 1:
        set_user_version(conn, 1)
    conn.commit()


def migrate_claims(conn: sqlite3.Connection) -> None:
    """Add predictions_json / prediction_outcome_json to goal_journal."""
    cols = table_columns(conn, "goal_journal")
    if "predictions_json" not in cols:
        conn.execute(
            "ALTER TABLE goal_journal ADD COLUMN predictions_json TEXT NOT NULL DEFAULT '{}'"
        )
    if "prediction_outcome_json" not in cols:
        conn.execute(
            "ALTER TABLE goal_journal ADD COLUMN prediction_outcome_json TEXT NOT NULL DEFAULT '{}'"
        )
    conn.commit()


def migrate_p3b(conn: sqlite3.Connection) -> None:
    """Add progress_percent and parent_goal_id columns to existing goals table."""
    cols = table_columns(conn, "goals")
    if "progress_percent" not in cols:
        conn.execute(
            "ALTER TABLE goals ADD COLUMN progress_percent REAL NOT NULL DEFAULT 0.0"
        )
    if "parent_goal_id" not in cols:
        conn.execute(
            "ALTER TABLE goals ADD COLUMN parent_goal_id TEXT"
        )
    if "workflow_id" not in cols:
        conn.execute(
            "ALTER TABLE goals ADD COLUMN workflow_id TEXT"
        )

    # P3-C: hypothesis_id on goal_evidence
    ev_cols = table_columns(conn, "goal_evidence")
    if "hypothesis_id" not in ev_cols:
        conn.execute(
            "ALTER TABLE goal_evidence ADD COLUMN hypothesis_id TEXT"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_goal_evidence_hypothesis "
            "ON goal_evidence(hypothesis_id) WHERE hypothesis_id IS NOT NULL"
        )
    conn.commit()


def migrate_user_id(conn: sqlite3.Connection) -> None:
    """Add user_id column to goals and backfill ownership (isolation D1).

    Goals are owned through their session: resolve each goal's
    ``session_id`` to the owning ``user_id`` via the unified session
    DB. Resolve failures default to ``anonymous`` so legacy rows never
    block listing.
    """
    cols = table_columns(conn, "goals")
    if "user_id" not in cols:
        conn.execute(
            "ALTER TABLE goals ADD COLUMN user_id TEXT NOT NULL DEFAULT 'anonymous'"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_goals_user "
            "ON goals(user_id, created_at)"
        )
        rows = conn.execute(
            "SELECT goal_id, session_id FROM goals"
        ).fetchall()
        if rows:
            session_to_user = resolve_session_owners()
            for goal_id, session_id in rows:
                user_id = session_to_user.get(session_id, "anonymous")
                conn.execute(
                    "UPDATE goals SET user_id = ? WHERE goal_id = ?",
                    (user_id, goal_id),
                )
    conn.commit()


def resolve_session_owners() -> dict[str, str]:
    """Map session_id -> user_id across the unified session DB.

    Best-effort: reads the same session DB resolved by the web_session
    projector (``SR_SESSIONS_DB`` / workspace / home fallback). Returns
    an empty dict if the DB is unreadable so callers default to
    "anonymous".
    """
    try:
        from agentnodes.kernel.session.state.memory_manager import resolve_session_db_path

        db_path = resolve_session_db_path()
        conn = sqlite3.connect(str(db_path))
        try:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                "SELECT id, user_id FROM sessions"
            ).fetchall()
            return {r["id"]: (r["user_id"] or "anonymous") for r in rows}
        finally:
            conn.close()
    except Exception:  # noqa: BLE001  跨库解析 session 归属是 best-effort 增强，失败退回「无归属」空映射，不阻断 goal 查询
        return {}

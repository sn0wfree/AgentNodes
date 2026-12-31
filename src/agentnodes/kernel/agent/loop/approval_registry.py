"""Process-local read-only registry of pending no-progress agent approvals.

The approval gate in ``AgentLoop._check_no_progress`` waits in-memory for an
external ``approve_loop()`` decision. After a page refresh / SSE replay the
frontend suppresses the historical ``agent_approval_requested`` event, so it
needs a read-only way to ask "is this session still waiting for an approval
right now?".

This registry only mirrors currently-waiting gates for that query. It never
resolves a gate, never changes timeout/decision semantics, and never emits
events. Entries are removed in ``finally`` when the wait ends (user decision,
timeout, cancellation, or error).
"""
from __future__ import annotations

import re
import threading
import time
import uuid
from typing import Any

_LOCK = threading.Lock()
_PENDING: dict[str, dict[str, Any]] = {}

# Round sessions are ``study:{study_id}:round:{n}``; the study detail page
# subscribes to the study channel (bare id or ``study:{id}`` depending on
# caller). We keep aliases so recovery matches whichever frontend key is used.
_ROUND_CHANNEL_RE = re.compile(r"^study:(?P<sid>[^:]+):round:\d+$")


def _resolve_study_id(session_id: str, explicit: str | None) -> str | None:
    if explicit:
        return str(explicit)
    # Existing study runner binds study_id in the request trace ContextVar.
    try:
        from agentnodes.foundation.observability.trace import get_trace_context
        ctx_study_id = (get_trace_context() or {}).get("study_id")
        if ctx_study_id:
            return str(ctx_study_id)
    except Exception:  # noqa: BLE001 — best-effort fallback
        pass
    match = _ROUND_CHANNEL_RE.match(session_id or "")
    if match:
        return match.group("sid")
    if (session_id or "").startswith("study:"):
        tail = session_id[len("study:"):]
        if tail and ":" not in tail:
            return tail
    return None


def _record_aliases(record: dict[str, Any]) -> set[str]:
    aliases: set[str] = set()
    session_id = record.get("session_id")
    if session_id:
        aliases.add(session_id)
        match = _ROUND_CHANNEL_RE.match(session_id)
        if match:
            bare = match.group("sid")
            aliases.add(bare)
            aliases.add(f"study:{bare}")
        elif session_id.startswith("study:"):
            tail = session_id[len("study:"):]
            if tail and ":" not in tail:
                aliases.add(tail)
    study_id = record.get("study_id")
    if study_id:
        aliases.add(study_id)
        if not study_id.startswith("study:"):
            aliases.add(f"study:{study_id}")
    return aliases


def _approval_key(session_id: str, role: Any, iteration: Any) -> str:
    # Unique per waiting gate: same session/role/iteration on two concurrent
    # loops must not overwrite each other's entry or clear the wrong one.
    return (
        f"{session_id}::{role or ''}::{iteration if iteration is not None else 0}"
        f"::{uuid.uuid4().hex}"
    )


def register_pending_approval(
    *,
    session_id: str,
    study_id: str | None = None,
    role: str | None = None,
    tool_hash: str = "",
    window: int = 3,
    iteration: int = 0,
    timeout_s: float = 1800.0,
    on_timeout: str = "continue",
    message: str = "",
) -> str:
    """Record a gate that is about to wait; returns the cleanup key."""
    key = _approval_key(session_id, role, iteration)
    resolved_study_id = _resolve_study_id(session_id, study_id)
    record: dict[str, Any] = {
        "session_id": session_id,
        "study_id": resolved_study_id,
        "role": role,
        "tool_hash": tool_hash,
        "window": window,
        "iteration": iteration,
        "timeout_s": timeout_s,
        "on_timeout": on_timeout,
        "message": message,
        "requested_at": int(time.time() * 1000),
    }
    with _LOCK:
        _PENDING[key] = record
    return key


def clear_pending_approval(key: str) -> None:
    """Drop a finished gate (idempotent)."""
    with _LOCK:
        _PENDING.pop(key, None)


def latest_pending_approval(session_id: str) -> dict[str, Any] | None:
    """Return the newest still-waiting approval for a session, or None."""
    if not session_id:
        return None
    with _LOCK:
        items = [
            dict(record)
            for record in _PENDING.values()
            if session_id in _record_aliases(record)
        ]
    if not items:
        return None
    items.sort(key=lambda record: (record.get("requested_at", 0), record.get("iteration", 0)))
    return items[-1]

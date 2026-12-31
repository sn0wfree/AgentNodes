"""GET /api/chat/approvals/pending — read-only pending approval query.

Used only for reload / SSE-replay recovery: after the frontend suppresses a
historical ``agent_approval_requested`` event it asks the server whether this
session is still waiting on an agent-loop approval right now. This endpoint
does not approve/reject anything and does not change the approval semantics or
event stream.
"""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, Query, Request

router = APIRouter()


@router.get("/pending")
async def pending_agent_approval(
    request: Request,
    session_id: str = Query(..., min_length=1),
) -> dict:
    from agentnodes.interfaces.api.authz import enforce_session_owned
    from agentnodes.kernel.agent.loop.approval_registry import latest_pending_approval

    await asyncio.to_thread(enforce_session_owned, request, session_id)
    approval = latest_pending_approval(session_id)
    if approval is not None and not approval.get("study_id"):
        approval["study_id"] = session_id
    return {"status": "ok", "session_id": session_id, "approval": approval}

"""POST /api/chat/permission/respond — front-end answer to a
``permission_request`` SSE event.

The PermissionGateway (one per process, held by chat router) owns
the in-flight asyncio.Future keyed by ``tool_call_id``. This router
just relays the user's choice back to the gateway.
"""

from __future__ import annotations

import asyncio
import logging

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)

router = APIRouter()


@router.get("/history")
async def permission_history(
    request: Request,
    session_id: str = Query(..., min_length=1),
    limit: int = Query(50, ge=1, le=200),
    status: str | None = Query(None),
) -> dict:
    """M2-C：查询会话的审批历史（时间倒序，归属校验）。

    每行：tool_call_id / tool_name / target / status(pending|resolved|
    interrupted) / action / reason / source(user|timeout|cancelled|
    interrupted) / created_at / resolved_at。
    """
    from agentnodes.interfaces.api.authz import enforce_session_owned
    from agentnodes.interfaces.api.composition import (
        get_permission_gateway,
        query_permission_history,
    )

    await asyncio.to_thread(enforce_session_owned, request, session_id)
    items = await asyncio.to_thread(
        query_permission_history, session_id, limit=limit, status=status,
    )
    # Recovery must still see a waiting request when the best-effort SQLite
    # persister missed its pending row. Only current in-memory waiters are
    # merged; resolved history rows remain what the DB says.
    if status in (None, "pending"):
        live_items: list[dict] = []
        try:
            gateway = get_permission_gateway(request)
            pending_requests = getattr(gateway, "pending_requests", None)
            if callable(pending_requests):
                live_rows = await asyncio.to_thread(pending_requests, session_id)
                if isinstance(live_rows, list):
                    live_items = [row for row in live_rows if isinstance(row, dict)]
        except Exception:  # noqa: BLE001 — recovery merge is best-effort
            live_items = []
        if live_items:
            live_by_id = {item["tool_call_id"]: item for item in live_items}
            merged = list(live_items)
            for item in items:
                if item.get("tool_call_id") in live_by_id:
                    continue
                merged.append(item)
            merged.sort(
                key=lambda item: str(item.get("created_at") or ""),
                reverse=True,
            )
            items = merged
    return {"status": "ok", "session_id": session_id, "items": items}


class PermissionResponseRequest(BaseModel):
    tool_call_id: str = Field(..., min_length=1)
    action: str = Field(..., description="'allow' | 'deny'")
    permanent: bool = Field(
        default=False,
        description="True when the user picked 'always' / 'always reject'.",
    )
    reason: str = Field(default="", description="Optional user-supplied note.")


@router.post("/respond")
async def respond_permission(
    body: PermissionResponseRequest,
    request: Request,
) -> dict[str, str]:
    """Resolve a pending permission handshake.

    The user-facing UI (PermissionRequestDialog) POSTs this when the
    user clicks one of {Allow once, Allow always, Reject, Reject
    always}. The gateway translates the verdict into a tool-side
    outcome:

    * allow (one-shot or always) -> tool executes
    * deny (one-shot or always) -> tool errors out with the user's
      reason; agent loop surfaces the denial as a tool error
    """
    # C3：单例归 composition（原自 routers.chat 私有穿透）
    from agentnodes.interfaces.api.composition import get_permission_gateway
    from agentnodes.kernel.permission import PermissionAction, PermissionResponse

    gateway = get_permission_gateway(request)
    if gateway is None:
        # Gateway not wired up (e.g. test fixtures, sync-only
        # builds). Treat as no-op so the UI doesn't loop on retries.
        logger.warning("permission respond: gateway not available")
        return {"status": "no_gateway"}

    # P5-5①: ownership — a permission answer mutates the process-wide
    # ruleset (permanent=true persists rules), so only the session
    # owner may answer. Unknown/expired ids fall through to the
    # gateway's expired path (no oracle).
    owner_session = gateway.owner_session_of(body.tool_call_id)
    if owner_session:
        from agentnodes.interfaces.api.authz import enforce_session_owned
        await asyncio.to_thread(enforce_session_owned, request, owner_session)

    try:
        action_enum = PermissionAction(body.action.lower())
    except ValueError:
        logger.warning("permission respond: invalid action=%s", body.action)
        return {"status": "invalid_action"}

    # G13：plan:<id> 键复用本端点。permanent 对 plan 无意义——必须显式短路，
    # 否则 gateway 会 save_rule 把 plan 写进权限规则集。强制 permanent=False。
    from agentnodes.kernel.session.plan import is_plan_request_id

    permanent = False if is_plan_request_id(body.tool_call_id) else body.permanent
    response = PermissionResponse(
        action=action_enum,
        permanent=permanent,
        reason=body.reason,
    )
    resolved = gateway.respond(body.tool_call_id, response)
    return {"status": "ok" if resolved else "expired"}

"""变更集审阅与回退 API（L1 哑适配器，G7）。

三个读/写端点 + 一个回退端点：

- ``GET  /api/chat/changeset``                   列本会话的变更集
- ``GET  /api/chat/changeset/{set_id}``          取详情（逐文件 diff）
- ``POST /api/chat/changeset/{set_id}/respond``  提交逐文件裁决
- ``POST /api/chat/changeset/{set_id}/revert``   按版本链回退整个变更集

本层只做鉴权/字段翻译/错误映射：模型与存储都在 L3 ``kernel.agent.changeset``，
回退的落盘语义在 L3 ``revert.py``（逐文件冲突判定 + 新变更集登记）。

**阻塞调用一律进工作线程**：``enforce_session_owned`` 是阻塞 SELECT，变更集
库是同步 sqlite，回退是同步文件 I/O——``async def`` 端点里直调会卡住事件循环
（``authz.py`` 模块 docstring 的硬要求）。
"""
from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)

router = APIRouter()


def _workspace() -> Path:
    """工作区口径与 CLI / 会话库一致：``AGENTNODES_WORKSPACE`` 否则 cwd。"""
    from agentnodes.foundation.config.settings import EnvConfig

    raw = (EnvConfig.current().get_str("AGENTNODES_WORKSPACE") or "").strip()
    return Path(raw) if raw else Path.cwd()


def _store(workspace: Path):
    from agentnodes.kernel.agent.changeset.store import ChangeSetStore

    return ChangeSetStore(workspace)


async def _owned_set(request: Request, set_id: str) -> Any:
    """取变更集 + 归属校验（有 session_id 就必须是本人的会话）。"""

    def _load() -> Any:
        from agentnodes.interfaces.api.authz import enforce_session_owned

        change_set = _store(_workspace()).get(set_id)
        if change_set is None:
            raise HTTPException(status_code=404, detail="change set not found")
        if change_set.session_id:
            enforce_session_owned(request, change_set.session_id)
        return change_set

    return await asyncio.to_thread(_load)


@router.get("")
async def list_change_sets(
    request: Request,
    session_id: str = Query(..., min_length=1),
    limit: int = Query(20, ge=1, le=100),
) -> dict:
    """列本会话最近的变更集（时间倒序；归属校验走 ``enforce_session_owned``）。"""

    def _load() -> list[dict]:
        from agentnodes.interfaces.api.authz import enforce_session_owned

        enforce_session_owned(request, session_id)
        store = _store(_workspace())
        return [
            change_set.to_dict()
            for change_set in store.list_recent(limit=limit)
            if change_set.session_id == session_id
        ]

    items = await asyncio.to_thread(_load)
    return {"status": "ok", "session_id": session_id, "items": items}


@router.get("/{set_id}")
async def get_change_set(set_id: str, request: Request) -> dict:
    """取变更集详情（逐文件 diff / 状态 / 版本锚点）。"""
    change_set = await _owned_set(request, set_id)
    return {"status": "ok", "change_set": change_set.to_dict()}


class FileDecision(BaseModel):
    path: str = Field(..., min_length=1)
    action: str = Field(..., description="'approve' | 'reject'")


class ChangeSetResponseRequest(BaseModel):
    decisions: list[FileDecision] = Field(default_factory=list)


@router.post("/{set_id}/respond")
async def respond_change_set(
    set_id: str,
    body: ChangeSetResponseRequest,
    request: Request,
) -> dict:
    """提交逐文件裁决（解析挂在审阅闸上的 future）。

    与 ``/api/chat/permission/respond`` 同构：这里是同一个
    ``PermissionGateway``，只是键换成 ``changeset:<set_id>``，载荷多一组
    ``extra["decisions"]``（逐文件 approve/reject）。

    没有挂着等待的审阅（已超时 / 已裁决）⇒ ``status=expired``，不报错——
    前端以 SSE ``change_set_decided`` 为准。
    """
    from agentnodes.interfaces.api.composition import get_permission_gateway
    from agentnodes.kernel.agent.changeset.gate import (
        DECISION_APPROVE,
        DECISION_REJECT,
        review_request_id,
    )
    from agentnodes.kernel.permission import PermissionAction, PermissionResponse

    change_set = await _owned_set(request, set_id)
    gateway = get_permission_gateway(request)
    if gateway is None:
        logger.warning("changeset respond: gateway not available")
        return {"status": "no_gateway", "set_id": set_id}

    decisions: dict[str, str] = {}
    for item in body.decisions:
        action = (item.action or "").strip().lower()
        if action not in (DECISION_APPROVE, DECISION_REJECT):
            return {"status": "invalid_action", "path": item.path}
        if change_set.file(item.path) is None:
            return {"status": "unknown_path", "path": item.path}
        decisions[item.path] = action

    approved_any = any(v == DECISION_APPROVE for v in decisions.values())
    response = PermissionResponse(
        action=PermissionAction.ALLOW if approved_any else PermissionAction.DENY,
        permanent=False,
        reason="change set review",
        extra={"decisions": decisions},
    )
    resolved = gateway.respond(review_request_id(set_id), response)
    return {"status": "ok" if resolved else "expired", "set_id": set_id}


class ChangeSetRevertRequest(BaseModel):
    force: bool = False


@router.post("/{set_id}/revert")
async def revert_change_set_endpoint(
    set_id: str,
    request: Request,
    body: ChangeSetRevertRequest | None = None,
) -> dict:
    """按版本链把变更集里已落盘的文件回退（冲突即拒，除非 force）。

    回退本身登记一个新变更集（``source=restore``）⇒ 回退动作可审阅。
    逐文件独立：某个文件冲突不挡住其余文件。
    """
    from agentnodes.kernel.agent.changeset.revert import revert_change_set

    await _owned_set(request, set_id)
    workspace = _workspace()
    outcome = await asyncio.to_thread(
        revert_change_set,
        workspace,
        set_id,
        force=bool(body.force) if body else False,
        store=_store(workspace),
    )
    if outcome is None:
        raise HTTPException(status_code=404, detail="change set not found")
    return {"status": "ok", "result": outcome.to_dict(), "set_id": set_id}

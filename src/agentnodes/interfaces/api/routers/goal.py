"""Goal API router — /api/goal/*"""

from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from agentnodes.foundation.compact_config import CompactConfig
from agentnodes.foundation.config.settings import EnvConfig

router = APIRouter()


def _session_owned(request: Request, session_id: str) -> None:
    """Enforce that ``session_id`` belongs to the requesting user (IDOR).

    Reuses web_session's ownership check so goal endpoints scoped to a
    session can't read/mutate another user's goals.

    M2-A / G2（2026-11-30）：**唯一** opt-out =
    ``AGENTNODES_ENFORCE_STUDY_IDOR=0``（canonical，未设 = 强制校验）。
    旧的 ``..._LEGACY`` / ``SR_ENFORCE_STUDY_IDOR`` 旁路已删除（复核定性：
    默认本来就强制，是显式逃生门而非默认漏洞；只保留 canonical 一门，
    残留旧名由 lifespan 启动时打 warning）。关闭校验仅限可信内网排障。
    """
    if EnvConfig.current().get_str("AGENTNODES_ENFORCE_STUDY_IDOR").strip() == "0":
        return
    from agentnodes.interfaces.api.authz import enforce_session_owned
    enforce_session_owned(request, session_id)


class GoalStartRequest(BaseModel):
    session_id: str
    objective: str
    risk_tier: str = "research_general"
    criteria: Optional[list[str]] = None


class GoalEvidenceRequest(BaseModel):
    session_id: str
    evidence: str
    source: str = "api"
    hypothesis_id: Optional[str] = None
    criterion_id: Optional[str] = None
    run_id: Optional[str] = None


class GoalCompleteRequest(BaseModel):
    session_id: str
    outcome: str = "complete"
    summary: Optional[str] = None


@router.post("/start")
async def goal_start(req: GoalStartRequest, request: Request):
    """创建新 research goal。"""
    try:
        from agentnodes.apps.goal import GoalStore, RiskTier
        from agentnodes.apps.goal.context import default_goal_criteria
        from agentnodes.apps.goal.events import (
            CHANGE_TYPE_CREATE,
        )

        db_path = getattr(request.app.state, "goal_db_path", None)
        criteria = req.criteria or default_goal_criteria()
        risk_tier = RiskTier(req.risk_tier)
        _session_owned(request, req.session_id)

        with GoalStore(db_path=db_path) as store:
            goal = store.replace_goal(
                session_id=req.session_id,
                objective=req.objective,
                criteria=criteria,
                risk_tier=risk_tier,
                user_id=getattr(request.state, "user_id", "anonymous"),
            )
            # Full-snapshot SSE so the chat panel + message stream
            # update immediately (same event as the chat-tool path).
            _emit_goal_updated(
                request, store, req.session_id, CHANGE_TYPE_CREATE,
            )
        return {"status": "ok", "goal_id": goal.goal_id}
    except HTTPException:
        raise
    except Exception as e:  # noqa: BLE001  router 边界把任意领域异常转 HTTP 500（已补 from e 保留链）；HTTPException 由前置 except HTTPException: raise 原样放行
        raise HTTPException(status_code=500, detail=str(e)) from e


@router.get("/status")
async def goal_status(session_id: str, request: Request):
    """获取当前 goal 状态（含 criteria / evidence_count / progress 完整快照）。"""
    try:
        from agentnodes.apps.goal import GoalStore

        _session_owned(request, session_id)
        db_path = getattr(request.app.state, "goal_db_path", None)
        with GoalStore(db_path=db_path) as store:
            snapshot = store.get_current_snapshot(session_id)
        if snapshot is None:
            return {"status": "no_goal", "session_id": session_id}

        goal = snapshot.get("goal", {})
        criteria = snapshot.get("criteria", [])
        return {
            "status": "ok",
            "goal_id": goal.get("goal_id"),
            "goal_status": goal.get("status"),
            "objective": goal.get("objective"),
            "progress_percent": goal.get("progress_percent", 0),
            "recap": goal.get("recap"),
            "session_id": session_id,
            "criteria": [
                {
                    "criterion_id": c.get("criterion_id"),
                    "text": c.get("text"),
                    "status": c.get("status"),
                    "required": c.get("required", True),
                }
                for c in criteria
            ],
            "criteria_count": len(criteria),
            "evidence_count": snapshot.get("evidence_count", 0),
        }
    except HTTPException:
        raise
    except Exception as e:  # noqa: BLE001  goal_status 边界：任意领域异常转 HTTP 500（已 from e）；HTTPException 由前置分支原样放行
        raise HTTPException(status_code=500, detail=str(e)) from e


@router.get("/list")
async def goal_list(
    request: Request,
    session_id: Optional[str] = None,
    status: Optional[str] = None,
    limit: int = 50,
):
    """列出 goals。"""
    try:
        from agentnodes.apps.goal import GoalStatus, GoalStore

        if session_id is not None:
            # P1-22：按会话列目标必须校验会话归属（此前只靠 user_id 过滤，
            # 传他人 session_id 仍可列出）。
            _session_owned(request, session_id)
        db_path = getattr(request.app.state, "goal_db_path", None)
        status_filter = GoalStatus(status) if status else None
        with GoalStore(db_path=db_path) as store:
            goals = store.list_goals(
                session_id=session_id,
                status=status_filter,
                limit=limit,
                user_id=getattr(request.state, "user_id", "anonymous"),
            )
        return {
            "status": "ok",
            "goals": [
                {
                    "goal_id": g.goal_id,
                    "session_id": g.session_id,
                    "goal_status": g.status.value,
                    "objective": g.objective,
                    "workflow_id": g.workflow_id,
                    "created_at": g.created_at,
                }
                for g in goals
            ],
        }
    except HTTPException:
        raise
    except Exception as e:  # noqa: BLE001  router 边界把任意领域异常转 HTTP 500（已补 from e）；HTTPException 由前置分支原样放行
        raise HTTPException(status_code=500, detail=str(e)) from e


@router.post("/evidence")
async def goal_evidence(req: GoalEvidenceRequest, request: Request):
    """添加 evidence。"""
    try:
        from agentnodes.apps.goal import EvidenceInput, GoalStore
        from agentnodes.apps.goal.events import (
            CHANGE_TYPE_EVIDENCE,
        )

        db_path = getattr(request.app.state, "goal_db_path", None)
        _session_owned(request, req.session_id)
        evidence_input = EvidenceInput(
            text=req.evidence,
            source_type=req.source,
            run_id=req.run_id,
            criterion_id=req.criterion_id,
        )
        with GoalStore(db_path=db_path) as store:
            current = store.get_current_goal(req.session_id)
            if current is None:
                raise HTTPException(status_code=404, detail="No active goal for this session")
            evidence_record = store.append_evidence(
                session_id=req.session_id,
                goal_id=current.goal_id,
                expected_goal_id=current.goal_id,
                evidence=evidence_input,
            )
            _emit_goal_updated(
                request, store, req.session_id, CHANGE_TYPE_EVIDENCE,
                evidence_text=req.evidence,
            )
        return {
            "status": "ok",
            "goal_id": current.goal_id,
            "evidence_id": evidence_record.evidence_id,
        }
    except HTTPException:
        raise
    except Exception as e:  # noqa: BLE001  goal_evidence 边界：任意领域异常转 HTTP 500（已 from e）；HTTPException 由前置分支原样放行
        raise HTTPException(status_code=500, detail=str(e)) from e


@router.post("/complete")
async def goal_complete(req: GoalCompleteRequest, request: Request):
    """完成 goal。"""
    from agentnodes.apps.goal import GoalStatus, GoalStore, StaleGoalError
    from agentnodes.apps.goal.events import CHANGE_TYPE_COMPLETE

    try:
        db_path = getattr(request.app.state, "goal_db_path", None)
        _session_owned(request, req.session_id)
        try:
            target_status = GoalStatus(req.outcome)
        except ValueError:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid outcome: {req.outcome}",
            )

        with GoalStore(db_path=db_path) as store:
            current = store.get_current_goal(req.session_id)
            if current is None:
                raise HTTPException(status_code=404, detail="No active goal for this session")
            if target_status is GoalStatus.COMPLETE:
                # P1-11：outcome=complete 走完成策略（合成审计行），不再必然 400。
                updated = await _complete_goal_via_strategy(store, req, current.goal_id)
            else:
                updated = store.update_status(
                    session_id=req.session_id,
                    goal_id=current.goal_id,
                    expected_goal_id=current.goal_id,
                    status=target_status,
                    recap=req.summary,
                )
            _emit_goal_updated(
                request, store, req.session_id, CHANGE_TYPE_COMPLETE,
            )
        return {
            "status": "ok",
            "goal_id": updated.goal_id,
            "new_status": updated.status.value,
        }
    except HTTPException:
        raise
    except StaleGoalError as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except Exception as e:  # noqa: BLE001  goal_complete 边界：任意领域异常转 HTTP 500（已 from e）；HTTPException 由前置分支原样放行
        raise HTTPException(status_code=500, detail=str(e)) from e


async def _complete_goal_via_strategy(store: Any, req: GoalCompleteRequest, goal_id: str) -> Any:
    """P1-11：outcome=complete 走完成策略（AutoCompleteStrategy 合成审计行）。

    此前直接 update_status 不传 audit，而完成闸要求每个 required criterion
    都有审计行 → outcome=complete 必然 400。策略内部仍走同一完成闸：
    证据不足抛 ValueError（→ 400），stale 抛 StaleGoalError（→ 409）。
    """
    from agentnodes.apps.goal.completion_strategy import (
        AutoCompleteStrategy,
        CompletionContext,
    )

    snapshot = store.get_current_snapshot(req.session_id)
    if snapshot is None:
        raise HTTPException(status_code=404, detail="No active goal for this session")
    context = CompletionContext(
        store=store,
        session_id=req.session_id,
        goal_id=goal_id,
        snapshot=snapshot,
        mode="auto",
        workflow_name="api",
        recap=req.summary,
    )
    await AutoCompleteStrategy().complete(context)
    updated = store.get_goal(goal_id)
    if updated is None:
        raise HTTPException(status_code=404, detail="No active goal for this session")
    return updated


def _goal_evidence_truncate_chars() -> int:
    """goal 事件证据文本的**生效截断长度**（真值源：llm.json 的 `compact` 段）。

    取值链与 API 层其它 LLM 配置读取同源（``routers/chat.py::_build_llm_config``
    → ``LLMConfig.load()``），读失败返回 ``None`` ⇒ 回落 ``CompactConfig`` 的
    dataclass 默认值（100）⇒ **与 2026-12-08 接线前行为逐字一致**。

    为什么在 router 读而不是在 ``apps/goal/events.py`` 读：apps(L2) 不 import
    L4 之外的层、也不该知道 llm.json 的存在；apps 只负责「按给定长度截断」。
    """
    try:
        from agentnodes.interfaces.api.routers.chat import _build_llm_config

        cfg = _build_llm_config()
        return CompactConfig.effective_goal_evidence_truncate_chars(
            getattr(cfg, "compact_config", None)
        )
    except Exception:  # noqa: BLE001 —— 配置读不到 ⇒ 用默认值，不影响事件投递
        return CompactConfig.effective_goal_evidence_truncate_chars(None)


def _emit_goal_updated(
    request: Request,
    store,
    session_id: str,
    change_type: str,
    *,
    evidence_text: Optional[str] = None,
) -> None:
    """Emit the full-snapshot ``goal_updated`` event on the session bus.

    Best-effort: the mutation has already committed; a failure here
    only loses the live push (the projector / next loadSessionState
    will still surface the new state).
    """
    try:
        from agentnodes.apps.goal.events import build_goal_updated_payload
        from agentnodes.interfaces.api.routers.chat import _get_session_service

        service = _get_session_service()
        bus = getattr(service, "event_bus", None)
        if bus is None:
            return
        payload = build_goal_updated_payload(
            session_id,
            store,
            change_type,
            truncate_chars=_goal_evidence_truncate_chars(),
            evidence_text=evidence_text,
        )
        if payload is not None:
            bus.emit(session_id, "goal_updated", payload)
    except Exception:  # noqa: BLE001
        import logging

        logging.getLogger(__name__).debug(
            "goal SSE emit failed for %s", session_id, exc_info=True
        )

"""Scheduled research API router — ``/api/schedule/*``.

CRUD + run for ``ScheduledResearchJob`` rows. Jobs dispatch to the
in-process study system (``target='study'``): at trigger time a study is
created via the shared bootstrap and submitted to ``StudyScheduler``.

Ownership (IDOR): every job carries ``owner_session_id`` (the creating
chat session); mutations verify the caller owns the session.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from agentnodes.interfaces.api.routers._task_utils import log_task_exception

router = APIRouter()
logger = logging.getLogger(__name__)


class ScheduleCreateRequest(BaseModel):
    session_id: str
    objective: str = Field(..., description="研究目标（映射 study objective）")
    workspace_path: str
    strategy_name: str
    cron: str = ""
    interval_seconds: int = 0
    max_rounds: int = 1
    metric_targets: Optional[list[dict]] = None
    budget_token: Optional[int] = None
    budget_turn: Optional[int] = None
    budget_time_seconds: Optional[int] = None
    monitor_interval_seconds: Optional[int] = None
    guidance_md: Optional[str] = None
    behavior: Optional[str] = None


def _require_owner(request: Request, session_id: str) -> None:
    """Enforce that the caller owns the chat session (IDOR)."""
    from agentnodes.interfaces.api.authz import enforce_session_owned
    enforce_session_owned(request, session_id)


def _load_job_owned(request: Request, job_id: str, session_id: str):
    """Load a job and verify ownership; returns the job or raises 404/403.

    2026-11-19 批1（三前端一核心 #1）：先校验 **session 归属调用者**，再校验
    job↔session 链。此前 show/cancel/delete/run 四端点只比
    ``job.owner_session_id == session_id``，而 ``session_id`` 来自请求参数、
    未与认证用户核对——任何登录用户拿他人 session_id 即可操作其 job（IDOR）。
    校验链：调用者 → session（_require_owner）→ job。
    """
    _require_owner(request, session_id)
    from agentnodes.apps.scheduled_research.store import ScheduledResearchStore

    with ScheduledResearchStore() as store:
        job = store.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail=f"job not found: {job_id}")
        # CLI-created jobs have no owner → not mutable via the API
        if job.owner_session_id != session_id:
            raise HTTPException(status_code=403, detail="job belongs to another session")
        return job


def _shape(job) -> dict:
    return {
        "job_id": job.id,
        "workspace": job.workspace,
        "strategy_name": job.strategy_name,
        "prompt": job.prompt,
        "target": job.target,
        "cron": job.cron,
        "interval_ms": job.interval_ms,
        "next_run_at": job.next_run_at,
        "last_run_at": job.last_run_at,
        "last_run_id": job.last_run_id,
        "status": job.status.value,
        "config": job.config,
        "max_rounds": job.max_rounds,
        "owner_session_id": job.owner_session_id,
        "created_at": job.created_at,
    }


# ── CRUD ────────────────────────────────────────────────────────────


@router.post("/create")
async def schedule_create(req: ScheduleCreateRequest, request: Request):
    """Create a scheduled job (dispatches to the study system at trigger)."""
    from agentnodes.apps.scheduled_research.cron_parser import (
        next_cron_trigger,
        validate_cron,
    )
    from agentnodes.apps.scheduled_research.models import ScheduledResearchJob
    from agentnodes.apps.scheduled_research.store import ScheduledResearchStore

    _require_owner(request, req.session_id)

    from agentnodes.foundation.utils.path_scope import resolve_workspace
    try:
        workspace_path = resolve_workspace(req.workspace_path)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if not req.cron and not req.interval_seconds:
        raise HTTPException(status_code=400, detail="must set cron or interval_seconds")
    if req.cron and not validate_cron(req.cron):
        raise HTTPException(status_code=400, detail=f"invalid cron: {req.cron}")

    if req.cron:
        next_run = next_cron_trigger(req.cron)
    else:
        import time
        next_run = time.time() + req.interval_seconds

    config = {
        "metric_targets": req.metric_targets,
        "budget_token": req.budget_token,
        "budget_turn": req.budget_turn,
        "budget_time_seconds": req.budget_time_seconds,
        "monitor_interval_seconds": req.monitor_interval_seconds,
        "guidance_md": req.guidance_md,
        "behavior": req.behavior,
    }
    config = {k: v for k, v in config.items() if v is not None}

    job = ScheduledResearchJob(
        workspace=str(workspace_path),
        strategy_name=req.strategy_name,
        prompt=req.objective,
        cron=req.cron,
        interval_ms=req.interval_seconds * 1000 if req.interval_seconds else 0,
        next_run_at=next_run,
        max_rounds=req.max_rounds or 1,
        target="study",
        owner_session_id=req.session_id,
        config=config,
    )
    with ScheduledResearchStore() as store:
        store.add(job)
    logger.info("scheduled job created id=%s owner=%s", job.id, req.session_id)
    return {"status": "ok", "job_id": job.id, "next_run_at": job.next_run_at}


@router.get("/list")
async def schedule_list(request: Request, session_id: str):
    """List the caller's scheduled jobs."""
    from agentnodes.apps.scheduled_research.store import ScheduledResearchStore

    _require_owner(request, session_id)
    with ScheduledResearchStore() as store:
        jobs = store.list_jobs(owner_session_id=session_id)
    return {"status": "ok", "jobs": [_shape(j) for j in jobs]}


@router.get("/show/{job_id}")
async def schedule_show(request: Request, job_id: str, session_id: str):
    """Show a single job (ownership-checked)."""
    job = _load_job_owned(request, job_id, session_id)
    return {"status": "ok", "job": _shape(job)}


@router.post("/cancel/{job_id}")
async def schedule_cancel(request: Request, job_id: str, session_id: str):
    """Cancel a scheduled job (stops future triggers)."""
    from agentnodes.apps.scheduled_research.models import JobStatus
    from agentnodes.apps.scheduled_research.store import ScheduledResearchStore

    job = _load_job_owned(request, job_id, session_id)
    job.status = JobStatus.CANCELLED
    with ScheduledResearchStore() as store:
        store.update(job)
    return {"status": "ok", "job_id": job.id}


@router.post("/delete/{job_id}")
async def schedule_delete(request: Request, job_id: str, session_id: str):
    """Delete a scheduled job."""
    from agentnodes.apps.scheduled_research.store import ScheduledResearchStore

    job = _load_job_owned(request, job_id, session_id)
    with ScheduledResearchStore() as store:
        store.delete(job.id)
    return {"status": "ok", "job_id": job.id}


@router.post("/run/{job_id}")
async def schedule_run(request: Request, job_id: str, session_id: str):
    """Immediately dispatch a job once (background).

    2026-11-05 批次 3：``apps/study`` 已移除，不再注入 study scheduler。
    ``target='study'`` 的 job 会在 executor 里抛明确错误（不静默 no-op）。
    """
    from agentnodes.apps.scheduled_research.executor import ScheduledResearchExecutor
    from agentnodes.apps.scheduled_research.store import ScheduledResearchStore

    job = _load_job_owned(request, job_id, session_id)

    # 2026-12-12（缺陷 A）：store 的生命周期必须覆盖后台 task 的执行期。
    # 原实现在 ``with ScheduledResearchStore()`` **块内**建 task —— with 退出
    # 即 close()，而 task 尚未开跑，``run_once_async`` 第一行 ``store.get()``
    # 就撞上已关闭的连接（sqlite3.ProgrammingError: Cannot operate on a closed
    # database）。端点照样返回 ok/dispatched=true，但派发根本没发生，失败只落
    # 在日志里。现在把 store 的关闭交给 task 自己的 finally。
    store = ScheduledResearchStore()
    executor = ScheduledResearchExecutor(store)

    async def _dispatch() -> None:
        try:
            await executor.run_once_async(job.id)
        finally:
            store.close()

    task = asyncio.create_task(_dispatch())
    task.add_done_callback(log_task_exception)
    return {"status": "ok", "job_id": job.id, "dispatched": True}

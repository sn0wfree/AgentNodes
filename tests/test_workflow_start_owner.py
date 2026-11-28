"""Regression: POST /api/goal/workflow/start must not raise NameError.

P0 修复：`workflow_start` 此前把 `user_id` 写进 `_active_runners` 条目，
但**从未定义**该变量 —— 任何一次 /start 调用都会 `NameError`（HTTP 500）。
本测试锁定两件事：

1. 端点返回 200 且带 goal_id（修复前必然失败）；
2. `_active_runners` 条目的 `owner` 等于调用者身份（沿用同文件其余端点
   的 `getattr(request.state, "user_id", None) or "anonymous"` 取法）。
"""
from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from agentnodes.interfaces.api.auth_tokens import create_token


def _build_app():
    from fastapi import FastAPI

    from agentnodes.interfaces.api.middleware import AuthMiddleware
    from agentnodes.interfaces.api.routers import workflow

    app = FastAPI()
    app.add_middleware(AuthMiddleware)
    app.include_router(workflow.router, prefix="/api/goal/workflow")
    return app


def _client(app, user: str = "tester"):
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
        headers={"Authorization": f"Bearer {create_token(user)}"},
    )


class _FakeRunner:
    """Minimal GoalWorkflowRunner stand-in — only `start` is used by /start."""

    def __init__(self, **kwargs):
        self.kwargs = kwargs

    async def start(self, objective: str) -> str:
        return "goal-test-1"

    def get_progress(self):
        return {"status": "running"}

    def pause(self, **kwargs):
        return None

    def resume(self):
        return None


@pytest.fixture()
def env(tmp_path: Path, monkeypatch):
    """App + a session owned by `tester`, plus stubs for the workflow runner."""
    import agentnodes.interfaces.api.routers.workflow as wf
    import agentnodes.kernel.session.db as wsdb  # B2: patch 实现模块

    monkeypatch.setenv("AGENTNODES_WORKSPACE", str(tmp_path))
    monkeypatch.setenv("AGENTNODES_ADMIN_TOKEN", "test-admin-token")
    monkeypatch.setattr(wsdb, "_get_db_path", lambda: str(tmp_path / "sessions.db"))
    wf._run_store = None
    wf._run_registry = None
    wf._active_runners.clear()

    # Stub the two imports the endpoint performs lazily inside the handler.
    import agentnodes.apps.goal.workflow as goal_workflow
    import agentnodes.apps.goal.workflow_config as workflow_config

    monkeypatch.setattr(goal_workflow, "GoalWorkflowRunner", _FakeRunner)
    monkeypatch.setattr(
        workflow_config, "load_goal_workflow", lambda name, **kw: SimpleNamespace(name=name)
    )
    monkeypatch.setattr(
        "agentnodes.interfaces.api.routers.chat._get_session_service", lambda: SimpleNamespace()
    )
    monkeypatch.setattr(
        "agentnodes.interfaces.api.routers.chat._get_gateway",
        lambda: SimpleNamespace(execution_lease=None),
    )

    async def _seed() -> None:
        from agentnodes.interfaces.api.routers.web_session import (
            WebSessionCreate,
            create_session,
        )

        request = SimpleNamespace(state=SimpleNamespace(user_id="tester"))
        await create_session(WebSessionCreate(id="s1", title="t"), request)

    asyncio.run(_seed())
    yield wf
    wf._active_runners.clear()
    wf._run_store = None
    wf._run_registry = None


def test_workflow_start_does_not_raise_name_error(env):
    """核心回归：/start 必须成功返回 goal_id。"""
    app = _build_app()

    async def _run():
        async with _client(app) as c:
            return await c.post(
                "/api/goal/workflow/start",
                json={"session_id": "s1", "workflow_name": "wf", "objective": "go"},
            )

    resp = asyncio.run(_run())
    assert resp.status_code == 200, resp.text
    assert resp.json()["goal_id"] == "goal-test-1"


def test_workflow_start_stamps_owner_with_caller_identity(env):
    """owner 必须来自调用者身份（与同文件其余端点同一取法）。"""
    app = _build_app()

    async def _run():
        async with _client(app, user="tester") as c:
            return await c.post(
                "/api/goal/workflow/start",
                json={"session_id": "s1", "workflow_name": "wf", "objective": "go"},
            )

    asyncio.run(_run())
    entry = env._active_runners.get("goal-test-1")
    assert entry is not None
    assert entry["owner"] == "tester"

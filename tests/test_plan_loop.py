"""G13 plan 闭环：状态机 + 审批键 + 下一轮转 build 前缀（阶段 6 批⑤）。

覆盖 §5.6 九条验收 + 状态机穷举 + 配置登记 + permission.py permanent 短路。
"""
from __future__ import annotations

import asyncio
import json
import logging
import sqlite3
import time
from types import SimpleNamespace

import pytest

from agentnodes.kernel.permission import PermissionGateway
from agentnodes.kernel.permission.schema import (
    PermissionAction,
    PermissionResponse,
)
from agentnodes.kernel.session import plan as plan_mod
from agentnodes.kernel.session.plan import (
    APPROVED_PLAN_INSTRUCTION,
    NO_CHANNEL_NOTE,
    PLAN_EVENTS,
    TERMINAL_STATES,
    TRANSITIONS,
    PlanRecord,
    PlanState,
    PlanStore,
    apply_approved_plan,
    begin_plan_turn,
    consume_approved_plan,
    default_approval_timeout,
    extract_plan,
    get_plan_store,
    is_plan_request_id,
    plan_id_from_request_id,
    plan_request_id,
    render_approved_plan_prefix,
    request_plan_approval,
    reset_plan_store,
    summarize_plan,
    transition_plan,
)


@pytest.fixture(autouse=True)
def _clean_plan_store():
    reset_plan_store()
    yield
    reset_plan_store()


def auth_header(user_id: str = "tester") -> dict:
    from agentnodes.interfaces.api.auth_tokens import create_token

    return {"Authorization": f"Bearer {create_token(user_id)}"}


# ═════════════════════════════════════════════════════════════════════
# 1. schema 收紧 / 未知 mode 告警 / 白名单（budget 容忍未注册）
# ═════════════════════════════════════════════════════════════════════


class TestModeValidation:
    def test_planx_rejected_by_schema(self):
        from pydantic import ValidationError

        from agentnodes.interfaces.api.schemas.chat import ChatMessageRequest

        with pytest.raises(ValidationError):
            ChatMessageRequest(session_id="s1", content="hi", mode="planX")

    def test_valid_modes_and_normalization(self):
        from agentnodes.interfaces.api.schemas.chat import ChatMessageRequest

        assert ChatMessageRequest(session_id="s1", content="hi").mode is None
        assert ChatMessageRequest(session_id="s1", content="hi", mode="plan").mode == "plan"
        assert ChatMessageRequest(session_id="s1", content="hi", mode="build").mode == "build"
        # 既有 strip/lower 归一保留（" PLAN " → "plan"）
        assert ChatMessageRequest(session_id="s1", content="hi", mode=" PLAN ").mode == "plan"

    def test_send_async_mode_planx_returns_422(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        from agentnodes.interfaces.api.middleware import AuthMiddleware
        from agentnodes.interfaces.api.routers.chat import router as chat_router

        app = FastAPI()
        app.add_middleware(AuthMiddleware)
        app.include_router(chat_router, prefix="/api/chat")
        client = TestClient(app)
        res = client.post(
            "/api/chat/send_async",
            headers=auth_header(),
            json={"session_id": "s1", "content": "hi", "mode": "planX"},
        )
        assert res.status_code == 422

    def test_plan_mode_allowed_tools_unknown_warns_and_build(self, caplog):
        from agentnodes.kernel.session.loop_events import _plan_mode_allowed_tools

        with caplog.at_level(logging.WARNING):
            assert _plan_mode_allowed_tools("planX") is None
        assert any("unknown chat mode" in r.message for r in caplog.records)
        assert _plan_mode_allowed_tools("build") is None

    def test_plan_readonly_has_budget_and_no_write_tools(self):
        from agentnodes.kernel.session.loop_events import (
            _PLAN_READONLY_TOOLS,
            _plan_mode_allowed_tools,
        )

        allowed = set(_plan_mode_allowed_tools("plan"))
        assert allowed == set(_PLAN_READONLY_TOOLS)
        assert "budget" in allowed
        for write_tool in ("write", "edit", "shell", "delete_file", "apply_patch", "run_command"):
            assert write_tool not in allowed

    def test_budget_tolerated_when_unregistered_in_baseline(self):
        from agentnodes.kernel.agent.builtin_tools import build_default_registry
        from agentnodes.kernel.agent.loop.core import _resolve_tool_registry
        from agentnodes.kernel.session.loop_events import _plan_mode_allowed_tools

        registry = build_default_registry()
        filtered = _resolve_tool_registry(
            registry,
            allowed_tools=_plan_mode_allowed_tools("plan"),
            toolset=None,
            readonly=False,
        )
        names = set(filtered._tools)
        # 基线（756fb351）注册表无 budget 也能正常过滤（白名单与注册表求交）
        assert names <= set(_plan_mode_allowed_tools("plan"))
        assert not ({"write", "edit", "shell"} & names)
        assert ("budget" in names) == ("budget" in set(registry._tools))


# ═════════════════════════════════════════════════════════════════════
# 2. 状态机穷举 + 计划检测/渲染
# ═════════════════════════════════════════════════════════════════════


def _record_in_state(state: PlanState) -> PlanRecord:
    return PlanRecord(
        plan_id="p1",
        session_id="s1",
        message_id="m1",
        plan_text="## 计划\n1. step",
        summary="计划",
        state=state,
    )


class TestStateMachine:
    def test_five_terminal_states(self):
        assert len(TERMINAL_STATES) == 5
        assert TERMINAL_STATES == frozenset({
            PlanState.EXECUTING,
            PlanState.REJECTED,
            PlanState.EXPIRED,
            PlanState.CLOSED,
            PlanState.NO_CHANNEL,
        })
        assert all(s in PlanState for s in TERMINAL_STATES)

    def test_transition_table_targets_are_valid(self):
        for (src, event), dst in TRANSITIONS.items():
            assert src in PlanState and event in PLAN_EVENTS
            assert dst in PlanState
            assert src not in TERMINAL_STATES, f"terminal state {src} has outgoing transition"

    @pytest.mark.parametrize("state", list(PlanState))
    @pytest.mark.parametrize("event", PLAN_EVENTS)
    def test_exhaustive_transition_matrix(self, state, event):
        record = _record_in_state(state)
        expected = TRANSITIONS.get((state, event))
        if expected is None:
            with pytest.raises(ValueError):
                transition_plan(record, event)
            assert record.state is state
        else:
            transition_plan(record, event)
            assert record.state is expected
            assert record.history[-1] == (event, expected.value)

    def test_begin_turn_plan_vs_ordinary(self):
        store = PlanStore()
        plan_rec = store.begin_turn("s1", "m1", "## 实施计划\n1. 只读调研")
        assert plan_rec is not None and plan_rec.state is PlanState.PENDING_REVIEW
        assert plan_rec.summary == "实施计划"
        ordinary = store.begin_turn("s1", "m2", "这是普通回答，没有计划结构。")
        assert ordinary is not None and ordinary.state is PlanState.CLOSED
        assert store.begin_turn("s1", "m3", "   ") is None

    def test_duplicate_observation_is_idempotent(self):
        store = PlanStore()
        first = store.begin_turn("s1", "m1", "## 计划\n1. a")
        second = store.begin_turn("s1", "m1", "## 计划\n1. a")
        assert first is second
        assert len(store.records("s1")) == 1

    def test_consume_approved_is_one_shot(self):
        store = PlanStore()
        rec = store.begin_turn("s1", "m1", "## 计划\n1. a")
        store.transition(rec.plan_id, "approve")
        got = store.consume_approved("s1")
        assert got is rec
        assert rec.state is PlanState.EXECUTING and rec.consumed is True
        assert store.consume_approved("s1") is None

    def test_consume_skips_unapproved(self):
        store = PlanStore()
        rec = store.begin_turn("s1", "m1", "## 计划\n1. a")
        store.transition(rec.plan_id, "reject")
        assert store.consume_approved("s1") is None


class TestPlanDetectionAndRendering:
    def test_extract_tag_heading_line_and_ordinary(self):
        assert extract_plan("先说一句\n<plan>1. 读代码\n2. 改代码</plan>") == "1. 读代码\n2. 改代码"
        assert extract_plan("## 实施计划\n1. a") == "## 实施计划\n1. a"
        assert extract_plan("# Plan\n- step") == "# Plan\n- step"
        assert extract_plan("计划：先读后改") == "计划：先读后改"
        assert extract_plan("这是一个普通回答，没有标题。") is None
        assert extract_plan("") is None

    def test_prefix_contains_plan_and_user_content(self):
        prefix = render_approved_plan_prefix("1. 改 A")
        assert APPROVED_PLAN_INSTRUCTION in prefix
        assert "1. 改 A" in prefix
        body = apply_approved_plan("1. 改 A", "开始执行")
        assert body.startswith(APPROVED_PLAN_INSTRUCTION)
        assert body.endswith("开始执行")
        assert "1. 改 A" in body

    def test_summary_strips_heading_and_truncates(self):
        assert summarize_plan("## My Plan\nbody") == "My Plan"
        long_line = "x" * 300
        assert len(summarize_plan(long_line)) == 120
        assert summarize_plan(long_line).endswith("…")

    def test_plan_key_helpers(self):
        assert plan_request_id("abc") == "plan:abc"
        assert plan_id_from_request_id("plan:abc") == "abc"
        assert plan_id_from_request_id("plan:") is None
        assert plan_id_from_request_id("changeset:x") is None
        assert is_plan_request_id("plan:abc") is True
        assert is_plan_request_id("tc-1") is False


# ═════════════════════════════════════════════════════════════════════
# 3. 审批结果 → 状态（approve/deny/timeout/no_gateway/error）
# ═════════════════════════════════════════════════════════════════════


class RecordingGateway:
    def __init__(self, response=None, *, exc=None):
        self.response = response
        self.exc = exc
        self.calls: list[dict] = []

    async def request(self, *, tool_call_id, tool_name, args, decision, timeout=None):
        self.calls.append({
            "tool_call_id": tool_call_id,
            "tool_name": tool_name,
            "args": args,
            "decision": decision,
            "timeout": timeout,
        })
        if self.exc is not None:
            raise self.exc
        return self.response or PermissionResponse(action=PermissionAction.ALLOW)


def _pending_record(session_id: str = "s1") -> PlanRecord:
    rec = begin_plan_turn(session_id, "m-plan", "## 计划\n1. 读代码\n2. 改代码")
    assert rec is not None and rec.state is PlanState.PENDING_REVIEW
    return rec


class TestApprovalTransitions:
    async def test_approve_sets_approved_and_uses_plan_key(self):
        rec = _pending_record()
        gw = RecordingGateway(PermissionResponse(action=PermissionAction.ALLOW))
        result = await request_plan_approval(gw, rec)

        assert result.state is PlanState.APPROVED
        assert len(gw.calls) == 1
        call = gw.calls[0]
        assert call["tool_call_id"] == plan_request_id(rec.plan_id)
        assert call["tool_call_id"].startswith("plan:")
        assert call["tool_name"] == "plan"
        assert call["args"]["plan_id"] == rec.plan_id
        assert call["args"]["message_id"] == "m-plan"
        assert call["args"]["summary"] == "计划"
        assert call["args"]["__session_id__"] == "s1"
        assert call["args"]["__tool_name__"] == "plan"
        assert call["decision"].action is PermissionAction.ASK
        assert call["timeout"] == 1800.0

    async def test_deny_sets_rejected_and_no_approved_plan(self):
        rec = _pending_record()
        gw = RecordingGateway(
            PermissionResponse(action=PermissionAction.DENY, reason="user rejected")
        )
        result = await request_plan_approval(gw, rec)
        assert result.state is PlanState.REJECTED
        assert result.reason == "user rejected"
        assert consume_approved_plan("s1") is None

    @pytest.mark.parametrize("response", [
        PermissionResponse(action=PermissionAction.DENY, reason="timeout after 1800s"),
    ])
    async def test_gateway_timeout_reason_sets_expired(self, response):
        rec = _pending_record()
        result = await request_plan_approval(RecordingGateway(response), rec)
        assert result.state is PlanState.EXPIRED
        assert consume_approved_plan("s1") is None

    async def test_timeout_exception_sets_expired(self):
        rec = _pending_record()
        gw = RecordingGateway(exc=asyncio.TimeoutError())
        result = await request_plan_approval(gw, rec)
        assert result.state is PlanState.EXPIRED

    async def test_real_gateway_timeout_sets_expired(self, tmp_path):
        rec = _pending_record()
        gateway = PermissionGateway(rules_path=tmp_path / "permissions.yaml", timeout_s=5.0)
        result = await request_plan_approval(gateway, rec, timeout=0.01)
        assert result.state is PlanState.EXPIRED
        assert "timeout" in result.reason.lower()

    async def test_no_gateway_fail_closed_no_channel(self):
        rec = _pending_record()
        result = await request_plan_approval(None, rec)
        assert result.state is PlanState.NO_CHANNEL
        assert consume_approved_plan("s1") is None

    async def test_gateway_exception_fail_closed_rejected(self):
        rec = _pending_record()
        gw = RecordingGateway(exc=RuntimeError("channel broken"))
        result = await request_plan_approval(gw, rec)
        assert result.state is PlanState.REJECTED
        assert "channel broken" in result.reason

    async def test_non_pending_record_not_requested(self):
        rec = _record_in_state(PlanState.REJECTED)
        gw = RecordingGateway()
        assert (await request_plan_approval(gw, rec)).state is PlanState.REJECTED
        assert gw.calls == []


class TestObservePlanAnswer:
    def test_ordinary_answer_no_approval_no_event(self):
        gw = RecordingGateway()
        events: list[tuple] = []
        rec = plan_mod.observe_plan_answer(
            session_id="s1", message_id="m1", answer="普通回答",
            gateway=gw, emit=lambda *a: events.append(a),
        )
        assert rec is not None and rec.state is PlanState.CLOSED
        assert gw.calls == []
        assert events == []

    def test_no_gateway_emits_plan_drafted_no_channel(self):
        events: list[tuple] = []
        rec = plan_mod.observe_plan_answer(
            session_id="s1", message_id="m1", answer="## 计划\n1. x",
            gateway=None, emit=lambda *a: events.append(a),
        )
        assert rec is not None and rec.state is PlanState.NO_CHANNEL
        assert len(events) == 1
        sid, kind, payload = events[0]
        assert sid == "s1" and kind == "plan.drafted"
        assert payload["plan_id"] == rec.plan_id
        assert payload["state"] == "no_channel"
        assert consume_approved_plan("s1") is None

    def test_background_approval_reaches_approved(self):
        gw = RecordingGateway(PermissionResponse(action=PermissionAction.ALLOW))
        events: list[tuple] = []
        rec = plan_mod.observe_plan_answer(
            session_id="s1", message_id="m1", answer="## 计划\n1. x",
            gateway=gw, emit=lambda *a: events.append(a),
        )
        assert rec is not None
        assert events and events[0][1] == "plan.drafted"
        deadline = time.time() + 3.0
        while time.time() < deadline and rec.state is PlanState.PENDING_REVIEW:
            time.sleep(0.01)
        assert rec.state is PlanState.APPROVED
        assert gw.calls[0]["tool_call_id"] == plan_request_id(rec.plan_id)


# ═════════════════════════════════════════════════════════════════════
# 4. 配置登记与消费者
# ═════════════════════════════════════════════════════════════════════


class TestPlanSettings:
    def test_env_table_has_plan_timeout_default(self):
        from agentnodes.foundation.config.settings import EnvConfig

        setting = EnvConfig.ENV_TABLE["AGENTNODES_PLAN_APPROVAL_TIMEOUT"]
        assert setting.kind == "float"
        assert setting.default == 1800.0
        assert setting.domain == "orch"

    def test_default_approval_timeout_reads_env(self, monkeypatch):
        monkeypatch.delenv("AGENTNODES_PLAN_APPROVAL_TIMEOUT", raising=False)
        assert default_approval_timeout() == 1800.0
        monkeypatch.setenv("AGENTNODES_PLAN_APPROVAL_TIMEOUT", "12.5")
        assert default_approval_timeout() == 12.5
        monkeypatch.setenv("AGENTNODES_PLAN_APPROVAL_TIMEOUT", "0")
        assert default_approval_timeout() == 1800.0


# ═════════════════════════════════════════════════════════════════════
# 5. permission.py 对 plan 键永久短路（不写规则集、不落 permanent）
# ═════════════════════════════════════════════════════════════════════


class _StubGateway:
    def __init__(self):
        self.seen: dict = {}

    def owner_session_of(self, tool_call_id):
        return None

    def respond(self, tool_call_id, response):
        self.seen["tool_call_id"] = tool_call_id
        self.seen["response"] = response
        return True


class _FakePersister:
    def __init__(self):
        self.created: list[dict] = []
        self.resolved: list[dict] = []

    def on_created(self, entry):
        self.created.append(entry)

    def on_resolved(self, tool_call_id, *, action, reason, permanent, source):
        self.resolved.append({
            "tool_call_id": tool_call_id, "action": action,
            "reason": reason, "permanent": permanent, "source": source,
        })

    def recover_pending(self):
        return 0


class TestPermissionShortCircuit:
    def test_router_forces_permanent_false_for_plan_key(self, monkeypatch):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        from agentnodes.interfaces.api import composition as composition_mod
        from agentnodes.interfaces.api.middleware import AuthMiddleware
        from agentnodes.interfaces.api.routers.permission import router as permission_router

        app = FastAPI()
        app.add_middleware(AuthMiddleware)
        app.include_router(permission_router, prefix="/api/chat/permission")
        client = TestClient(app)

        stub = _StubGateway()
        monkeypatch.setattr(composition_mod, "get_permission_gateway", lambda request: stub)

        res = client.post(
            "/api/chat/permission/respond", headers=auth_header(),
            json={"tool_call_id": "plan:abc", "action": "allow", "permanent": True},
        )
        assert res.status_code == 200 and res.json() == {"status": "ok"}
        assert stub.seen["response"].action is PermissionAction.ALLOW
        assert stub.seen["response"].permanent is False

        res2 = client.post(
            "/api/chat/permission/respond", headers=auth_header(),
            json={"tool_call_id": "tc-normal", "action": "allow", "permanent": True},
        )
        assert res2.status_code == 200
        assert stub.seen["response"].permanent is True

    async def test_real_gateway_no_rule_written_and_not_permanent(self, tmp_path, monkeypatch):
        from agentnodes.interfaces.api import composition as composition_mod
        from agentnodes.interfaces.api.routers.permission import (
            PermissionResponseRequest,
            respond_permission,
        )

        rules_path = tmp_path / "permissions.yaml"
        persister = _FakePersister()
        gateway = PermissionGateway(
            rules_path=rules_path, timeout_s=5.0, persister=persister,
        )
        rec = _pending_record(session_id="")
        task = asyncio.create_task(request_plan_approval(gateway, rec))
        key = plan_request_id(rec.plan_id)
        for _ in range(200):
            if key in gateway.pending:
                break
            await asyncio.sleep(0.01)
        assert key in gateway.pending

        monkeypatch.setattr(composition_mod, "get_permission_gateway", lambda request: gateway)
        request_obj = SimpleNamespace(state=SimpleNamespace(user_id="anonymous"))
        body = PermissionResponseRequest(
            tool_call_id=key, action="allow", permanent=True, reason="approve",
        )
        out = await respond_permission(body, request_obj)
        assert out == {"status": "ok"}
        result = await asyncio.wait_for(task, timeout=2.0)
        assert result is rec and result.state is PlanState.APPROVED
        # 不写规则集（permanent=True 被显式短路成 False）
        assert not rules_path.exists()
        assert persister.created and persister.created[0]["tool_name"] == "plan"
        resolved = persister.resolved[-1]
        assert resolved["action"] == "allow" and resolved["permanent"] is False


# ═════════════════════════════════════════════════════════════════════
# 6. SessionService 回合收尾 / 下一轮 / 持久化行
# ═════════════════════════════════════════════════════════════════════


class _EventCollector:
    def __init__(self):
        self.events: list[tuple[str, str, dict]] = []

    def emit(self, session_id: str, kind: str, data: dict) -> None:
        self.events.append((session_id, kind, data))

    def kinds(self):
        return [k for _, k, _ in self.events]

    def of(self, kind: str):
        return [d for _, k, d in self.events if k == kind]


class _FakeLLMConfig:
    def __init__(self):
        self.model = "fake"
        self.provider = "fake"
        self.max_tokens = 1024
        self.compact_config = None


@pytest.fixture
def svc(tmp_path, monkeypatch):
    from agentnodes.kernel.session.db import _get_db_at
    from agentnodes.kernel.session.service import SessionService
    from agentnodes.kernel.session.store import SessionStore

    db_path = tmp_path / "sessions.db"
    monkeypatch.setenv("AGENTNODES_SESSION_DB", str(db_path))
    _get_db_at(str(db_path))
    store = SessionStore(str(db_path))
    bus = _EventCollector()
    service = SessionService(store=store, event_bus=bus)
    service.events = bus
    yield service, db_path
    for task in list(service._active_loops.values()):
        task.cancel()
    for task in list(service._queue_consumers.values()):
        task.cancel()


def _stub_llm(monkeypatch):
    import agentnodes.foundation.llm.config as cfg_mod

    monkeypatch.setattr(cfg_mod.LLMConfig, "load", classmethod(lambda cls: _FakeLLMConfig()))


def _make_attempt(svc, session_id: str, mode: str, prompt: str = "请先给计划"):
    from agentnodes.kernel.session.models import Attempt, AttemptStatus

    attempt = Attempt(
        session_id=session_id,
        prompt=prompt,
        message_id="m-plan",
        status=AttemptStatus.PENDING,
        created_at="2026-12-15T00:00:00",
        mode=mode,
    )
    svc.store.create_attempt(attempt)
    return attempt


async def _idle_consumer(session_id: str) -> None:
    await asyncio.sleep(3600)


class TestServicePlanFlow:
    async def test_plan_turn_persists_row_approve_then_next_turn_build(self, svc, monkeypatch):
        from agentnodes.interfaces.api import composition as composition_mod
        from agentnodes.interfaces.api.composition import _SqlitePermissionPersister
        from agentnodes.interfaces.api.routers.permission import (
            PermissionResponseRequest,
            respond_permission,
        )

        service, db_path = svc
        session_id = "sess-plan"
        service.create_session(session_id, title="plan", user_id="anonymous")
        rules_path = db_path.parent / "permissions.yaml"
        gateway = PermissionGateway(
            rules_path=rules_path, timeout_s=10.0, persister=_SqlitePermissionPersister(),
        )
        service.permission_gateway = gateway
        _stub_llm(monkeypatch)

        plan_answer = "## 计划\n1. 读代码\n2. 改代码"
        async def fake_run_with_agent(**kw):
            return {
                "status": "success", "content": plan_answer,
                "finished_reason": "stop", "metrics": {},
            }
        service._run_with_agent = fake_run_with_agent
        attempt = _make_attempt(service, session_id, "plan")

        run_task = asyncio.create_task(service._run_attempt(
            session_id=session_id, attempt=attempt, model=None,
            max_iterations=1, system_prompt=None, allow_shell_tools=False,
            mode="plan",
        ))
        # 等审批请求挂起（plan:<id> 在 gateway.pending 里）
        key = None
        for _ in range(300):
            pending = list(gateway.pending)
            if pending:
                key = pending[0]
                break
            await asyncio.sleep(0.01)
        assert key is not None and key.startswith("plan:"), f"pending={gateway.pending}"
        plan_id = key.split(":", 1)[1]

        record = get_plan_store().get(plan_id)
        assert record is not None and record.state is PlanState.PENDING_REVIEW

        conn = sqlite3.connect(str(db_path))
        try:
            row = conn.execute(
                "SELECT tool_call_id, session_id, tool_name, args_json, status "
                "FROM permission_requests WHERE tool_call_id = ?", (key,),
            ).fetchone()
        finally:
            conn.close()
        assert row is not None
        assert row[0] == key and row[1] == session_id
        assert row[2] == "plan" and row[4] == "pending"
        args = json.loads(row[3])
        assert args["plan_id"] == plan_id and args["message_id"] == "m-plan"
        assert args["summary"] == "计划"

        assert "plan.drafted" in service.events.kinds()
        drafted = service.events.of("plan.drafted")[-1]
        assert drafted["plan_id"] == plan_id and drafted["state"] == "pending_review"

        # 经既有 permission/respond 端点批准（permanent=True 也应被短路）
        monkeypatch.setattr(composition_mod, "get_permission_gateway", lambda request: gateway)
        request_obj = SimpleNamespace(state=SimpleNamespace(user_id="anonymous"))
        out = await respond_permission(
            PermissionResponseRequest(tool_call_id=key, action="allow", permanent=True),
            request_obj,
        )
        assert out == {"status": "ok"}
        await asyncio.wait_for(run_task, timeout=3.0)

        from agentnodes.kernel.session.models import AttemptStatus

        assert attempt.status == AttemptStatus.COMPLETED
        assert record.state is PlanState.APPROVED
        assert not rules_path.exists()

        conn = sqlite3.connect(str(db_path))
        try:
            resolved = conn.execute(
                "SELECT status, action, permanent, source FROM permission_requests "
                "WHERE tool_call_id = ?", (key,),
            ).fetchone()
        finally:
            conn.close()
        assert resolved == ("resolved", "allow", 0, "user")

        # 下一轮：仍传 mode=plan，但应被批准计划消费成 build + 前缀
        monkeypatch.setattr(service, "_process_session_queue", _idle_consumer)
        res = await service.send_message(session_id, "开始执行", mode="plan")
        stored = service.store.get_attempt(session_id, res["attempt_id"])
        assert stored is not None
        assert stored.mode == "build"
        assert stored.prompt.startswith(APPROVED_PLAN_INSTRUCTION)
        assert "1. 读代码" in stored.prompt and stored.prompt.endswith("开始执行")
        msg = service.events.of("message_received")[-1]
        assert msg["content"] == stored.prompt
        assert record.state is PlanState.EXECUTING and record.consumed is True

        # 一次性消费：再下一轮不再带前缀，且保持显式传入的 plan
        res2 = await service.send_message(session_id, "继续规划", mode="plan")
        stored2 = service.store.get_attempt(session_id, res2["attempt_id"])
        assert stored2.mode == "plan"
        assert stored2.prompt == "继续规划"

    async def test_denied_plan_next_turn_stays_plan_without_prefix(self, svc, monkeypatch):
        service, _ = svc
        session_id = "sess-deny"
        service.create_session(session_id, user_id="anonymous")
        _stub_llm(monkeypatch)
        rec = _pending_record(session_id=session_id)
        gw = RecordingGateway(
            PermissionResponse(action=PermissionAction.DENY, reason="user rejected")
        )
        await request_plan_approval(gw, rec)
        assert rec.state is PlanState.REJECTED
        assert consume_approved_plan(session_id) is None

        monkeypatch.setattr(service, "_process_session_queue", _idle_consumer)
        res = await service.send_message(session_id, "再来", mode="plan")
        stored = service.store.get_attempt(session_id, res["attempt_id"])
        assert stored.mode == "plan"
        assert stored.prompt == "再来"

    async def test_ordinary_plan_answer_no_prompt_and_no_drafted_event(self, svc, monkeypatch):
        service, _ = svc
        session_id = "sess-ordinary"
        service.create_session(session_id, user_id="anonymous")
        gw = RecordingGateway()
        service.permission_gateway = gw
        _stub_llm(monkeypatch)

        async def fake_run(**kw):
            return {
                "status": "success", "content": "这是一个普通回答，不是计划。",
                "finished_reason": "stop", "metrics": {},
            }
        service._run_with_agent = fake_run
        attempt = _make_attempt(service, session_id, "plan")

        await service._run_attempt(
            session_id=session_id, attempt=attempt, model=None,
            max_iterations=1, system_prompt=None, allow_shell_tools=False,
            mode="plan",
        )
        assert gw.calls == []
        assert "plan.drafted" not in service.events.kinds()
        records = get_plan_store().records(session_id)
        assert records and records[-1].state is PlanState.CLOSED

    async def test_no_gateway_plan_fail_closed_note_and_stays_plan(self, svc, monkeypatch):
        service, _ = svc
        session_id = "sess-no-gw"
        service.create_session(session_id, user_id="anonymous")
        service.permission_gateway = None
        _stub_llm(monkeypatch)

        async def fake_run(**kw):
            return {
                "status": "success", "content": "## 计划\n1. 只读调研",
                "finished_reason": "stop", "metrics": {},
            }
        service._run_with_agent = fake_run
        attempt = _make_attempt(service, session_id, "plan")

        await service._run_attempt(
            session_id=session_id, attempt=attempt, model=None,
            max_iterations=1, system_prompt=None, allow_shell_tools=False,
            mode="plan",
        )
        records = get_plan_store().records(session_id)
        assert records and records[-1].state is PlanState.NO_CHANNEL
        assistant = service.events.of("assistant_message")[-1]
        assert assistant["content"].endswith(NO_CHANNEL_NOTE)
        drafted = service.events.of("plan.drafted")[-1]
        assert drafted["state"] == "no_channel"
        assert consume_approved_plan(session_id) is None

        monkeypatch.setattr(service, "_process_session_queue", _idle_consumer)
        res = await service.send_message(session_id, "下一步", mode="plan")
        stored = service.store.get_attempt(session_id, res["attempt_id"])
        assert stored.mode == "plan"
        assert stored.prompt == "下一步"

    def test_event_type_registered_and_passthrough(self):
        from agentnodes.apps.chat.events import ChatEvent, translate_engine_event
        from agentnodes.kernel.events.event_v2 import EventType

        assert EventType.PLAN_DRAFTED == "plan.drafted"
        assert ChatEvent.PLAN_DRAFTED == "plan.drafted"
        assert translate_engine_event("plan.drafted") == "plan.drafted"

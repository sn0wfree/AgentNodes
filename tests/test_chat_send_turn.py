# -*- coding: utf-8 -*-
"""3a.3a：send_turn 深模块的直测（穿过唯一外部 seam）。

验收（决策 5/6/7）：历史预检失败零 Attempt 事件、成功路径、错误类型映射、
单例观察器幂等——全部用 fake adapter 直测，不戳内部同步原语。
"""
from __future__ import annotations

import pytest

from agentnodes.apps.chat.send_turn import (
    HistoryDeps,
    HistoryUnavailable,
    QueueFull,
    SendTurnDeps,
    SendTurnInput,
    SendTurnResult,
    precheck_history,
    send_turn,
)
from agentnodes.kernel.orchestration.contracts import QueueMode, RejectReason


class FakeHistory:
    """C2：load_history callable fake——不再复制 SessionService 内部形状。"""

    def __init__(self, messages=None, fail_history=False):
        self.messages = messages or []
        self.fail_history = fail_history
        self.calls = {"n": 0}

    def __call__(self, session_id, keep_all_compactions=False):
        self.calls["n"] += 1
        if self.fail_history:
            raise RuntimeError("db down")
        return [{"role": m["role"], "content": m["content"]} for m in self.messages]


class FakeReceipt:
    def __init__(self, accepted=True, reason=None, session_id="s1", current_size=0):
        self.accepted = accepted
        self.reason = reason
        self.session_id = session_id
        self.current_size = current_size


class FakeMailbox:
    def peek_depth(self):
        return 2


class FakeEntry:
    def __init__(self, receipt):
        self._receipt = receipt
        self.submitted = []

    def submit(self, request, max_pending=None):
        self.submitted.append((request, max_pending))
        return self._receipt


class FakeGateway:
    def __init__(self, receipt=None):
        self.entry = FakeEntry(receipt or FakeReceipt())
        self._sinks = []
        self._sink_keys = set()
        self._mailbox = FakeMailbox()

    def add_sink(self, sink):
        self._sinks.append(sink)
        return lambda: None

    def ensure_sink(self, key, factory):
        """C5：与 kernel Gateway 同契约的幂等注册（fake 侧镜像）。"""
        if key in self._sink_keys:
            return False
        self._sink_keys.add(key)
        self._sinks.append(factory())
        return True

    def consumer_running(self):
        return False

    def entry_mailbox_for(self, key):
        return self._mailbox


def _deps(gw, history, emitted, pushed):
    return SendTurnDeps(
        gateway=gw,
        load_history=history,
        update_attempt_status=lambda *a, **k: None,
        emit=lambda sid, kind, data: emitted.append((sid, kind, data)),
        publish_sse=lambda kind, data, sid: pushed.append((sid, kind, data)),
        build_llm_config=lambda: None,
        wait_timeout=lambda: 1.0,
    )


def test_bridge_persists_rule_check_with_its_tool_call(tmp_path):
    from agentnodes.apps.chat.send_turn import _event_bridge
    from agentnodes.foundation.llm.config import LLMConfig
    from agentnodes.foundation.llm.parser import ToolCall
    from agentnodes.interfaces.api.routers.chat import _persist_rule_check
    from agentnodes.kernel.agent.loop.core import AgentLoop, LoopResult
    from agentnodes.kernel.agent.tools.core import BaseTool, ToolRegistry
    from agentnodes.kernel.evolution.attribution import build_attribution
    from agentnodes.kernel.evolution.locus_registry import load_registry
    from agentnodes.kernel.evolution.rule_check import flatten_events, read_tool_calls
    from agentnodes.kernel.evolution.rule_observer import RuleObserver
    from agentnodes.kernel.session.state.event_store import EventStore

    class Shell(BaseTool):
        name = "shell"
        description = "shell"

        def execute(self, **kwargs):
            return '{"status":"ok"}'

        def enforce_permission_sync(self, arguments, ctx):
            pass

    gw = FakeGateway()
    store = EventStore(db_path=tmp_path / "events.db")
    try:
        deps = _deps(gw, FakeHistory(), [], [])
        deps.emit = lambda sid, kind, data: store.emit(sid, kind, data)
        deps.emit_rule_check = lambda sid, data: _persist_rule_check(store, sid, data)
        deps.publish_sse = lambda kind, data, sid: None
        _event_bridge(
            gw, deps=deps, session_id="s1", assistant_mid_holder={},
            event_correlation_id="corr", terminal_observer=None, seed_user=None,
        )
        sink = gw._sinks[-1]
        registry_tools = ToolRegistry()
        registry_tools.register(Shell())
        loop = AgentLoop(
            config=LLMConfig(), registry=registry_tools,
            on_event=lambda kind, data: sink(kind, {**data, "event_correlation_id": "corr"}),
        )
        loop._rule_observer = RuleObserver()
        call = ToolCall(id="c1", name="shell", arguments={"command": "git commit -F msg.txt"})
        coroutine = loop._execute_tool_call_core(call, LoopResult(), async_mode=False)
        with pytest.raises(StopIteration):
            coroutine.send(None)
        registry = load_registry()
        entries = flatten_events(store.replay("s1"))
        checks = [entry for entry in entries if entry["type"] == "rule_check"]
        report = build_attribution(
            registry, checks, behavior_points=read_tool_calls(entries).values(),
        )
        rule = report.get("L0-P08")
        assert rule is not None and rule.anchored == 1
        assert len([entry for entry in entries if entry["type"] == "rule_behavior"]) == 1
        assert "git commit" not in str(entries)
        assert "event_correlation_id" not in checks[0]
    finally:
        store.close()


def test_bridge_rule_check_persistence_failure_does_not_break_turn(caplog):
    from agentnodes.apps.chat.send_turn import _event_bridge

    gw = FakeGateway()
    deps = _deps(gw, FakeHistory(), [], [])

    def fail(_sid, _data):
        raise RuntimeError("storage unavailable")

    deps.emit_rule_check = fail
    _event_bridge(
        gw, deps=deps, session_id="s1", assistant_mid_holder={},
        event_correlation_id="corr", terminal_observer=None, seed_user=None,
    )
    gw._sinks[-1]("rule_check", {
        "event_correlation_id": "corr", "anchor_id": "commit-message",
    })
    assert "rule check persistence failed" in caplog.text


def test_gateway_controller_routes_rule_evidence_to_chat_session(tmp_path, monkeypatch):
    from agentnodes.apps.chat.send_turn import _event_bridge
    from agentnodes.foundation.llm.parser import ToolCall
    from agentnodes.interfaces.api.routers.chat import _persist_rule_check
    from agentnodes.kernel.agent.loop.core import LoopResult
    from agentnodes.kernel.agent.tools.core import BaseTool, ToolRegistry
    from agentnodes.kernel.evolution.rule_observer import RuleObserver
    from agentnodes.kernel.gateway import api_chat_request
    from agentnodes.kernel.gateway.gateway import Gateway
    from agentnodes.kernel.runtimes import graph_engine
    from agentnodes.kernel.runtimes.nodes import agent_loop_node
    from agentnodes.kernel.session.state.event_store import EventStore

    class Shell(BaseTool):
        name = "shell"
        description = "shell"

        def execute(self, **kwargs):
            return '{"status":"ok"}'

        def enforce_permission_sync(self, arguments, ctx):
            pass

    def make_node(loop):
        def run(state):
            call = ToolCall(id="c1", name="shell", arguments={"command": "git commit -F msg"})
            coroutine = loop._execute_tool_call_core(call, LoopResult(), async_mode=False)
            with pytest.raises(StopIteration):
                coroutine.send(None)
            return {**state, "answer": "done"}
        return run

    monkeypatch.setattr(agent_loop_node, "make_agent_loop_node", make_node)
    monkeypatch.setattr(
        graph_engine.GraphEngine, "run",
        lambda engine, state: engine._fns["react"](state),
    )
    registry = ToolRegistry()
    registry.register(Shell())
    sessions = []
    gateway = Gateway(
        client=object(), registry=registry, workspace=tmp_path,
        rule_observer_for_session=lambda sid: sessions.append(sid) or RuleObserver(),
    )
    store = EventStore(db_path=tmp_path / "events.db")
    try:
        deps = _deps(gateway, FakeHistory(), [], [])
        deps.emit_rule_check = lambda sid, data: _persist_rule_check(store, sid, data)
        _event_bridge(
            gateway, deps=deps, session_id="business-session", assistant_mid_holder={},
            event_correlation_id="corr", terminal_observer=None, seed_user=None,
        )
        gateway.entry.submit(api_chat_request(
            "business-session", "go", event_correlation_id="corr",
        ))
        [result] = gateway.controller.run_pending()
        assert result.ok
        assert sessions == ["business-session"]
        events = store.replay("business-session")
        assert [event.type for event in events] == ["rule_behavior", "rule_check"]
        assert events[0].data["call_id"] == events[1].data["evidence"]["call_id"] == "c1"
        assert "git commit" not in str([event.to_dict() for event in events])
    finally:
        store.close()


def test_rule_check_adapter_limits_pairs_and_rejects_mismatched_evidence(tmp_path, caplog):
    from agentnodes.interfaces.api.routers.chat import _persist_rule_check
    from agentnodes.kernel.session.state.event_store import EventStore

    store = EventStore(db_path=tmp_path / "events.db")
    try:
        for index in range(21):
            payload = {
                "anchor_id": "commit-message", "rule_id": "L0-P08",
                "evidence": {"call_id": f"c{index}", "iter": 1},
                "_observed_behavior": {
                    "call_id": f"c{index}", "iter": 1, "tool": "shell",
                    "arguments": "secret command",
                },
            }
            _persist_rule_check(store, "s1", payload)
        assert "session cap reached" in caplog.text
        events = store.replay("s1")
        assert len(events) == 40
        assert "secret command" not in str([event.to_dict() for event in events])
        _persist_rule_check(store, "s2", payload)
        assert len(store.replay("s2")) == 2
        payload["_observed_behavior"]["call_id"] = "wrong"
        with pytest.raises(ValueError, match="does not match"):
            _persist_rule_check(store, "s2", payload)
        payload["_observed_behavior"]["call_id"] = "c20"
        payload["anchor_id"] = "unknown"
        with pytest.raises(ValueError, match="unknown rule check anchor"):
            _persist_rule_check(store, "s2", payload)
        assert len(store.replay("s2")) == 2
    finally:
        store.close()


@pytest.mark.asyncio
async def test_history_failure_raises_before_any_gateway_submit():
    """决策 5：历史预检失败 → HistoryUnavailable，Gateway 零 submit、
    零 emit（尤其无 attempt.created 半提交事件）。"""
    gw = FakeGateway()
    emitted, pushed = [], []
    deps = _deps(gw, FakeHistory(fail_history=True), emitted, pushed)
    inp = SendTurnInput(session_id="s1", content="hello", receipt_only=True)

    with pytest.raises(HistoryUnavailable) as exc:
        await send_turn(inp, deps)

    assert exc.value.detail["error"] == "history_unavailable"
    assert gw.entry.submitted == []
    assert emitted == [] and pushed == []
    assert gw._sinks == []


@pytest.mark.asyncio
async def test_receipt_only_result_fields():
    """receipt 路径：SendTurnResult 字段与现网响应逐字对齐。"""
    gw = FakeGateway()
    emitted, pushed = [], []
    deps = _deps(gw, FakeHistory(), emitted, pushed)
    inp = SendTurnInput(
        session_id="s1", content="hello", receipt_only=True,
        user_message_id="u1", assistant_message_id="a1", attempt_id="at1",
        queue_mode=QueueMode.FOLLOWUP,
    )
    result = await send_turn(inp, deps)
    assert isinstance(result, SendTurnResult)
    assert result.accepted is True
    assert result.as_dict() == {
        "accepted": True, "message_id": "u1", "user_message_id": "u1",
        "assistant_message_id": "a1", "attempt_id": "at1", "session_id": "s1",
    }
    assert len(gw.entry.submitted) == 1


@pytest.mark.asyncio
async def test_queue_full_error_type():
    """queue-full → 应用层 QueueFull（detail 与现网 HTTP body 一致）。"""
    gw = FakeGateway(FakeReceipt(accepted=False, reason=RejectReason.QUEUE_FULL, current_size=10))
    emitted, pushed = [], []
    deps = _deps(gw, FakeHistory(), emitted, pushed)
    inp = SendTurnInput(session_id="s1", content="hello", receipt_only=True, max_pending=10)

    with pytest.raises(QueueFull) as exc:
        await send_turn(inp, deps)

    assert exc.value.detail == {"error": "queue_full", "limit": 10, "current_size": 10}


@pytest.mark.asyncio
async def test_answer_persister_installed_once():
    """决策 7 资源不变量：一个 Gateway 仅安装一个答案持久化观察器。"""
    gw = FakeGateway()
    emitted, pushed = [], []
    deps = _deps(gw, FakeHistory(), emitted, pushed)
    inp = SendTurnInput(session_id="s1", content="hello", receipt_only=True)

    await send_turn(inp, deps)
    await send_turn(inp, deps)

    # 一个 persister + 每次 receipt 一个桥（桥在收尾事件自注销，fake 无事件
    # 故累积）——只断言 persister 幂等：所有 sink 中只一个处理 run.answer
    answer_sinks = [s for s in gw._sinks
                    if getattr(s, "__name__", "") == "_persist_answer"]
    assert len(answer_sinks) == 1


def test_ensure_sink_idempotent():
    """C5：ensure_sink 同 key 恰装一次（幂等键归 Gateway 所有）。"""
    from agentnodes.kernel.gateway.gateway import Gateway

    gw = Gateway(client=object(), engine_factory=lambda: None)
    installed = []

    def factory():
        def sink(kind, data):
            installed.append((kind, data))

        return sink

    assert gw.ensure_sink("k", factory) is True
    assert gw.ensure_sink("k", factory) is False  # 二次注册不重复安装
    assert len(installed) == 0  # 未广播前不触发
    gw._combined_sink("run.answer", {"run_id": "r1"})
    assert len(installed) == 1, "同 key 恰一个 sink 实例收到事件"
    # 不同 key 各自注册
    assert gw.ensure_sink("other", factory) is True


def test_ensure_sink_and_add_sink_coexist():
    """C5：ensure_sink 的一次性 sink 与 add_sink 的外部 sink 共存——
    广播时两类都收到事件（persister 与桥互不挤占）。"""
    from agentnodes.kernel.gateway.gateway import Gateway

    gw = Gateway(client=object(), engine_factory=lambda: None)
    seen = []
    gw.add_sink(lambda kind, data: seen.append(("bridge", kind)))
    gw.ensure_sink("answer_persister", lambda: (
        lambda kind, data: seen.append(("persister", kind))
    ))

    gw._combined_sink("run.answer", {"run_id": "r1"})
    assert ("bridge", "run.answer") in seen
    assert ("persister", "run.answer") in seen


@pytest.mark.asyncio
async def test_prevalidated_history_skips_second_read():
    """重复 A 修复：调用方已预检并传入 history 时，send_turn 不再二次
    读库（预检只读幂等，但两次读成本翻倍）。"""
    gw = FakeGateway()
    emitted, pushed = [], []
    history = FakeHistory()
    deps = _deps(gw, history, emitted, pushed)

    # 入口侧预检一次（send_async 的做法）——经 HistoryDeps 窄接口
    pre = precheck_history(
        SendTurnInput(session_id="s1", content="hello"),
        HistoryDeps(load_history=history, build_llm_config=lambda: None),
    )
    assert history.calls["n"] == 1

    # 传入预检结果 → send_turn 跳过二次读取
    result = await send_turn(
        SendTurnInput(
            session_id="s1", content="hello", receipt_only=True,
            prevalidated_history=pre,
        ),
        deps,
    )
    assert result.accepted is True
    assert history.calls["n"] == 1, "send_turn 不应二次读历史"

    # 未提供时仍自包含预检（兼容旧调用）
    await send_turn(
        SendTurnInput(session_id="s1", content="hello", receipt_only=True),
        deps,
    )
    assert history.calls["n"] == 2

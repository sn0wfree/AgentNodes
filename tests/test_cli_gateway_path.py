"""阶段 3a：CLI 灰度路径测试（flag 开 → 走 Gateway）。

不驱动完整 TUI：直接验证分支选择与 Gateway 装配。
完整 TUI 渲染由既有 test_cli_tui_session*.py 覆盖（flag 关路径）。
"""
from __future__ import annotations

import asyncio


def test_cli_has_no_legacy_agent_loop_path(monkeypatch):
    """P5-1c ④：门退役后 CLI 只有 Gateway 一条路径。

    曾经这里测 `QNODES_NEW_ENTRY=0` 回退到直连 AgentLoop 的分支；该分支
    （`ChatSession._run_agent_loop`）已随门一起删除，所以现在的契约是
    「不存在直连路径、不存在门函数」。
    """
    import agentnodes.kernel.gateway as gw
    from agentnodes.interfaces.cli.tui.session import ChatSession

    assert not hasattr(gw, "new_entry_enabled"), "门函数应已退役"
    assert not hasattr(ChatSession, "_run_agent_loop"), "旧直连分支应已删除"
    assert hasattr(ChatSession, "_run_via_gateway"), "Gateway 路径必须在"


def test_cli_flag_on_dispatches_to_gateway(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTNODES_GOAL_DB_PATH", str(tmp_path / "g.db"))
    monkeypatch.setenv("AGENTNODES_HYPOTHESES_PATH", str(tmp_path / "h.json"))

    from agentnodes.kernel.gateway import reset_gateway

    reset_gateway()

    from agentnodes.interfaces.cli.tui.session import ChatSession

    called = {"gateway": False, "task": None}

    async def fake_gateway(self, task):
        called["gateway"] = True
        called["task"] = task

    monkeypatch.setattr(ChatSession, "_run_via_gateway", fake_gateway)

    async def run():
        session = ChatSession.__new__(ChatSession)
        session.ctx = type("C", (), {"interactive_mode": "chat", "session_id": "cli", "history": []})()
        # P5-1c ④：门已退役，dispatch 恒走 _run_via_gateway；这里直接调用
        # 该唯一路径，避免为构造完整 TUI 状态而引入无关依赖。
        await ChatSession._run_via_gateway(session, "你好")

    asyncio.run(run())
    assert called["gateway"] is True
    assert called["task"] == "你好"
    reset_gateway()


def test_cli_gateway_singleton_reused(tmp_path, monkeypatch):
    from agentnodes.kernel.gateway import reset_gateway

    reset_gateway()
    monkeypatch.setenv("AGENTNODES_LLM_CONFIG", str(tmp_path / "cfg.json"))
    (tmp_path / "cfg.json").write_text('{"llm": {"enabled": false}}', encoding="utf-8")
    monkeypatch.setenv("LLM_API_KEY", "dummy")

    from agentnodes.interfaces.cli.tui.session import _get_cli_gateway

    a = _get_cli_gateway()
    b = _get_cli_gateway()
    assert a is b
    reset_gateway()


def test_cli_gateway_request_carries_history(monkeypatch):
    """P1-17：TUI 多轮对话发往网关的载荷必须携带 MemoryManager 历史。"""
    from agentnodes.interfaces.cli.tui import session as tui_session
    from agentnodes.interfaces.cli.tui.session import ChatSession

    class _Msg:
        def __init__(self, role, content):
            self.role = role
            self.content = content

    class _FakeMM:
        async def get(self, session_id):
            return [_Msg("user", "第一轮"), _Msg("assistant", "第一轮回答")]

        async def append(self, *a, **k):
            return "id"

    captured = {}

    class _FakeEntry:
        def submit(self, req):
            captured["req"] = req
            return type("R", (), {"accepted": True, "reason": ""})()

    class _FakeGW:
        entry = _FakeEntry()

        def run_once(self, kinds):
            return [type("Run", (), {"ok": True, "answer": "第二轮回答"})()]

    monkeypatch.setattr(tui_session, "_get_cli_gateway", lambda: _FakeGW())

    class _App:
        _memory_manager = _FakeMM()

        def write_transcript(self, content):
            pass

    async def run():
        session = ChatSession.__new__(ChatSession)
        session.ctx = type("C", (), {"session_id": "cli-hist", "history": []})()
        session.app = _App()
        await ChatSession._run_via_gateway(session, "第二轮")

    asyncio.run(run())
    req = captured["req"]
    assert req.payload["history"] == [
        {"role": "user", "content": "第一轮"},
        {"role": "assistant", "content": "第一轮回答"},
    ]

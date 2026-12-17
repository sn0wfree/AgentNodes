"""admin 的 metrics / hangs 端点不得在事件循环上摸 sqlite（2026-12-09）。

**这个缺陷是什么**：该端点是 ``async def``，却在事件循环线程上直接
``EventStore(...)`` 构造（打开 SQLite 后端）、``store.health_report()``、
``store.close()``（其 docstring：Release the SQLite backend handle）。
全是阻塞 I/O，会把同一进程内其它并发请求一起卡住。

**为什么单独成文件**：AST 门禁（``test_api_routers_nonblocking_db.py``）只认
``sqlite3.connect`` / ``*.execute`` 这类**字面**形态；本处的 sqlite 访问藏在
``EventStore`` 对象里，字面扫描天然看不见。行为断言补这个盲区。

**关键约束**：``try/finally`` 必须与构造在同一线程成对发生 —— close 释放的是
构造时打开的后端句柄，跨线程会破坏它的生命周期语义。
"""
from __future__ import annotations

import asyncio
import threading
import time

import pytest

from agentnodes.interfaces.api.routers import admin as admin_mod


class _FakeStore:
    """假 EventStore：记录三个动作各自落在哪个线程，可注入延迟/异常。"""

    def __init__(self, path, flush_to_messages=True, delay=0.0, boom=None):
        self.events = list(_FakeStore.events)
        self.events.append(("init", threading.get_ident()))
        self.delay = delay
        self.boom = boom

    events = []

    def health_report(self):
        self.events.append(("health", threading.get_ident()))
        if self.delay:
            time.sleep(self.delay)
        if self.boom is not None:
            raise self.boom
        return {"backend": "sqlite", "degraded": False}

    def close(self):
        self.events.append(("close", threading.get_ident()))


def _patch(monkeypatch, **kwargs):
    """把 EventStore 与路径解析换成受控版本；admin 鉴权置为 no-op。"""
    from agentnodes.kernel.session.state import event_store as es_mod
    from agentnodes.kernel.session.state import memory_manager as mm_mod

    holder = {}

    class _Store(_FakeStore):
        def __init__(self, path, flush_to_messages=True):
            super().__init__(path, flush_to_messages, **kwargs)
            holder["store"] = self

    monkeypatch.setattr(es_mod, "EventStore", _Store)
    monkeypatch.setattr(mm_mod, "resolve_session_db_path", lambda: "unused-in-test")
    monkeypatch.setattr(admin_mod, "_verify_admin", lambda token: None)
    return holder


def test_event_store_runs_off_event_loop_thread(monkeypatch):
    """构造 / 自报 / close 三件事都不在事件循环线程上。"""
    holder = _patch(monkeypatch)
    main = threading.get_ident()

    data = asyncio.run(admin_mod.get_session_metrics(20, "tok"))

    events = holder["store"].events
    assert [k for k, _ in events] == ["init", "health", "close"], events
    assert all(t != main for _, t in events), (
        "EventStore 仍在事件循环线程上操作：" + str(events)
    )
    assert data["health"]["backend"] == "sqlite"


def test_does_not_block_event_loop(monkeypatch):
    """**并发证据**：health_report 阻塞 0.15s 期间，事件循环仍能推进别的协程。"""
    _patch(monkeypatch, delay=0.15)
    ticks = {"n": 0}

    async def scenario():
        async def ticker():
            while True:
                ticks["n"] += 1
                await asyncio.sleep(0.01)

        task = asyncio.create_task(ticker())
        try:
            await admin_mod.get_session_metrics(20, "tok")
        finally:
            task.cancel()

    asyncio.run(scenario())

    assert ticks["n"] >= 5, (
        "事件循环在 EventStore 操作期间被阻塞（ticker 推进次数不足）：" + str(ticks)
    )


def test_close_still_runs_when_health_report_raises(monkeypatch):
    """**行为不变**：health_report 抛错时 close 仍被调用（try/finally 语义保留）。"""
    holder = _patch(monkeypatch, boom=RuntimeError("db down"))

    with pytest.raises(RuntimeError):
        asyncio.run(admin_mod.get_session_metrics(20, "tok"))

    kinds = [k for k, _ in holder["store"].events]
    assert "close" in kinds, "close 没有在异常路径上执行：" + str(kinds)
    assert kinds.index("close") > kinds.index("health")


def test_response_shape_unchanged(monkeypatch):
    """**行为不变**：返回结构仍是 status / health / recent。"""
    _patch(monkeypatch)

    data = asyncio.run(admin_mod.get_session_metrics(20, "tok"))

    assert set(data) == {"status", "health", "recent"}
    assert data["status"] == "ok"
    assert data["recent"] == []


# ── get_hangs_report：HangingEventsStore 同一类漏点 ──────────────────────
#
# HangingEventsStore.__init__ 直接 sqlite3.connect(...)（hanging_events.py:79），
# __exit__ 再 close()。端点用 with 块包着，所以构造 / 查询 / close 三段必须
# **同一线程内成对发生** —— 这也是为什么修法是整段 to_thread，而不是拆开包。


def _patch_hanging(monkeypatch, delay=0.0, boom=None):
    """把 HangingEventsStore 换成受控版本；admin 鉴权置为 no-op。"""
    from agentnodes.foundation.observability import hanging_events as he_mod

    holder = {}

    class _Store:
        def __init__(self, *args, **kwargs):
            self.events = [("init", threading.get_ident())]
            holder["store"] = self

        def __enter__(self):
            self.events.append(("enter", threading.get_ident()))
            return self

        def __exit__(self, *exc_info):
            self.close()

        def report(self, hours, limit):
            self.events.append(("report", threading.get_ident()))
            if delay:
                time.sleep(delay)
            if boom is not None:
                raise boom
            return {"total": 7, "hours": hours, "limit": limit}

        def close(self):
            self.events.append(("close", threading.get_ident()))

    monkeypatch.setattr(he_mod, "HangingEventsStore", _Store)
    monkeypatch.setattr(admin_mod, "_verify_admin", lambda token: None)
    return holder


def test_hangs_report_runs_store_off_event_loop_thread(monkeypatch):
    """构造 / 查询 / close 三件事都不在事件循环线程上。"""
    holder = _patch_hanging(monkeypatch)
    main = threading.get_ident()

    data = asyncio.run(admin_mod.get_hangs_report(24, 50, "tok"))

    events = holder["store"].events
    kinds = [k for k, _ in events]
    assert kinds[0] == "init"
    assert "report" in kinds, events
    assert "close" in kinds, events
    assert all(t != main for _, t in events), (
        "HangingEventsStore 仍在事件循环线程上操作：" + str(events)
    )
    assert data["report"]["total"] == 7


def test_hangs_report_does_not_block_event_loop(monkeypatch):
    """**并发证据**：report 阻塞 0.15s 期间，事件循环仍能推进别的协程。"""
    _patch_hanging(monkeypatch, delay=0.15)
    ticks = {"n": 0}

    async def scenario():
        async def ticker():
            while True:
                ticks["n"] += 1
                await asyncio.sleep(0.01)

        task = asyncio.create_task(ticker())
        try:
            await admin_mod.get_hangs_report(24, 50, "tok")
        finally:
            task.cancel()

    asyncio.run(scenario())

    assert ticks["n"] >= 5, (
        "事件循环在 HangingEventsStore 操作期间被阻塞（ticker 推进次数不足）：" + str(ticks)
    )


def test_hangs_report_closes_when_report_raises(monkeypatch):
    """**行为不变**：report 抛错时 close 仍被调用（with 的清理语义保留）。"""
    holder = _patch_hanging(monkeypatch, boom=RuntimeError("db down"))

    with pytest.raises(RuntimeError):
        asyncio.run(admin_mod.get_hangs_report(24, 50, "tok"))

    kinds = [k for k, _ in holder["store"].events]
    assert "close" in kinds, "close 没有在异常路径上执行：" + str(kinds)


def test_hangs_report_response_shape_unchanged(monkeypatch):
    """**行为不变**：返回结构仍是 status / window_hours / report。"""
    _patch_hanging(monkeypatch)

    data = asyncio.run(admin_mod.get_hangs_report(24, 50, "tok"))

    assert set(data) == {"status", "window_hours", "report"}
    assert data["status"] == "ok"
    assert data["window_hours"] == 24

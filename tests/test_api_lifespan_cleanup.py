"""lifespan 收尾契约：调度 store 必须显式 close（缺陷收尾项 1）。

**缺陷**（interfaces/api/app.py 的 lifespan）：finally 块只停了 executor
与 close_resources，没有关掉 ScheduledResearchStore 自带的 SQLite 连接
——进程退出时连接不显式关闭，数据滞留 WAL，Windows 上还会留下
-wal/-shm 残留文件。

**测试策略**：把 lifespan 的外部依赖（store / executor / 启动钩子 /
close_resources）全换成记录器，只断言契约：

1. 退出上下文后 store.close() 被调用恰好一次（修复前确定性失败）；
2. close 发生在 executor.stop() 之后——tick 可能正在读 store，
   先关连接会让 tick 拿到 closed database。
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient


class _Recorder:
    """记录器基类：把调用顺序记在共享的 list 里。"""

    def __init__(self, events: list, name: str) -> None:
        self._events = events
        self._name = name

    def _record(self, what: str) -> None:
        self._events.append(self._name + "." + what)


class _FakeStore(_Recorder):
    def __init__(self, events: list) -> None:
        super().__init__(events, "store")
        self.close_count = 0

    def migrate_from_json(self) -> int:
        self._record("migrate")
        return 0

    def close(self) -> None:
        self.close_count += 1
        self._record("close")


class _FakeExecutor(_Recorder):
    def __init__(self, events: list, store: object) -> None:
        super().__init__(events, "executor")
        self.store = store

    def start(self, loop=None) -> None:
        self._record("start")

    def stop(self) -> None:
        self._record("stop")


@pytest.fixture
def lifespan_events(monkeypatch):
    """把 lifespan 的外部依赖换成记录器，返回 (事件序列, fake store)。"""
    from agentnodes.apps.scheduled_research import executor as executor_mod
    from agentnodes.apps.scheduled_research import store as store_mod
    from agentnodes.interfaces.api import app as app_mod
    from agentnodes.interfaces.api import composition as composition_mod
    from agentnodes.interfaces.api.routers import agents as agents_mod

    events: list = []
    fake_store = _FakeStore(events)

    monkeypatch.setattr(store_mod, "ScheduledResearchStore", lambda *a, **k: fake_store)
    monkeypatch.setattr(
        executor_mod,
        "ScheduledResearchExecutor",
        lambda store, *a, **k: _FakeExecutor(events, store),
    )
    # 启动钩子全部静音：与本契约无关，且会碰真实 DB / 网络。
    monkeypatch.setattr(app_mod, "_startup_recover_attempts", lambda: None)
    monkeypatch.setattr(app_mod, "_startup_warn_legacy_goal_env", lambda: None)
    # 不触碰真实 tool-results 目录：启动期过期落盘清理与本契约无关。
    monkeypatch.setattr(app_mod, "_startup_prune_tool_results", lambda: None)
    # _agents_warmup 是 create_app 内的局部名（来自 routers.agents），
    # 所以要打在源模块上。
    monkeypatch.setattr(agents_mod, "startup_warmup", lambda *a, **k: None)

    async def _no_refresh():
        return None

    monkeypatch.setattr(app_mod, "_refresh_model_catalog_async", _no_refresh)
    monkeypatch.setattr(
        composition_mod,
        "close_resources",
        lambda container: events.append("close_resources"),
    )
    return events, fake_store


def test_schedule_store_is_closed_on_shutdown(lifespan_events):
    """退出 lifespan 后，调度 store 的连接必须被显式关闭。"""
    events, fake_store = lifespan_events
    from agentnodes.interfaces.api.app import create_app

    app = create_app()
    with TestClient(app):
        pass

    assert fake_store.close_count == 1, (
        "lifespan 退出时必须 close 调度 store（修复前：连接不显式关闭）"
    )
    assert "store.close" in events


def test_store_is_closed_after_executor_stop(lifespan_events):
    """close 必须晚于 executor.stop()——tick 可能正在读 store。"""
    events, _ = lifespan_events
    from agentnodes.interfaces.api.app import create_app

    app = create_app()
    with TestClient(app):
        pass

    assert "executor.stop" in events
    assert events.index("executor.stop") < events.index("store.close")

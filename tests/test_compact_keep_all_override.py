"""压缩历史保留紧急开关的回归测试（2026-12-07）。

缺陷背景：``kernel/agent/compact/core.py`` 的 `_KEEP_ALL_COMPACTIONS_OVERRIDE`
只有定义与写入、**零读取点**；真正的判定读的是
``cfg.compact_config.keep_all_compactions_in_history` ⇒
``AGENTNODES_COMPACT_KEEP_ALL`` 与 admin API 的运行期切换都不生效。

本文件覆盖三条断言：

1. **env=1 生效** —— 三个消费点算出的 keep_all 都是 True；
2. **admin 切换即时生效** —— 同一进程内立刻翻转，不需重启；
3. **关闭后回落** —— 恢复开启前的判定。

真值源：``agentnodes.foundation.compact_config``（L4）。两个强制源彼此独立：
env（部署级，实时读环境变量）与 admin（运行期，进程内状态），任一为真即强制
保留全部压缩历史；两者都关掉时判定精确回到配置字段本身。
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from agentnodes.foundation.compact_config import CompactConfig

ENV_KEEP_ALL = "AGENTNODES_COMPACT_KEEP_ALL"
ADMIN_TOKEN = "test-admin-secret-123"


@pytest.fixture(autouse=True)
def _isolate_switch(monkeypatch):
    """每个用例前后清空 env 与运行期开关——紧急开关是**进程级**状态。"""
    monkeypatch.delenv(ENV_KEEP_ALL, raising=False)
    CompactConfig.set_keep_all_override(False)
    yield
    CompactConfig.set_keep_all_override(False)


# ── Fakes ────────────────────────────────────────────────────────────


class _FakeStore:
    """SessionStore 的最小替身：只提供被测路径用到的方法。"""

    def get_messages(self, session_id, limit=100):
        return []

    def update_attempt(self, attempt):
        return None


class _FakeEventBus:
    def emit(self, session_id, event, payload=None):
        return None


# ── 三个消费点的 keep_all 抓取 ───────────────────────────────────────


def _precheck_keep_all() -> bool:
    """apps/chat/send_turn.py —— 抓它交给 load_history 的 keep_all。"""
    from agentnodes.apps.chat.send_turn import (
        HistoryDeps,
        SendTurnInput,
        precheck_history,
    )

    captured: dict[str, bool] = {}

    def _load_history(session_id, keep_all):
        captured["keep_all"] = bool(keep_all)
        return []

    deps = HistoryDeps(
        load_history=_load_history,
        build_llm_config=lambda: SimpleNamespace(compact_config=None),
    )
    precheck_history(SendTurnInput(session_id="s1", content="hi"), deps)
    return captured["keep_all"]


async def _compact_history_keep_all(config) -> bool:
    """kernel/session/service.py —— 抓 compact_history 算出的 keep_all。"""
    from agentnodes.kernel.session.service import SessionService

    svc = SessionService.__new__(SessionService)
    svc.store = _FakeStore()
    captured: dict[str, bool] = {}

    def _convert(messages, *, keep_all_compactions=False):
        captured["keep_all"] = bool(keep_all_compactions)
        return []

    svc._convert_messages_to_history = _convert
    await svc.compact_history("s1", config=config)
    return captured["keep_all"]


async def _run_attempt_keep_all() -> bool:
    """kernel/session/service.py —— 抓 _run_attempt 算出的 keep_all。"""
    from agentnodes.kernel.session.models import Attempt
    from agentnodes.kernel.session.service import SessionService

    svc = SessionService.__new__(SessionService)
    svc.store = _FakeStore()
    svc.event_bus = _FakeEventBus()
    svc.permission_gateway = None
    svc._attempt_events = {}
    svc._attempt_results = {}
    captured: dict[str, bool] = {}

    class _Stop(Exception):
        """拿到 keep_all 之后中止 _run_attempt 的后续流程。"""

    def _convert(messages, *, keep_all_compactions=False):
        captured["keep_all"] = bool(keep_all_compactions)
        raise _Stop()

    svc._convert_messages_to_history = _convert
    await svc._run_attempt(
        session_id="s1",
        attempt=Attempt(session_id="s1", prompt="hi"),
        model=None,
        max_iterations=1,
        system_prompt=None,
        allow_shell_tools=False,
    )
    return captured["keep_all"]


# ── 断言 1：env=1 生效 ───────────────────────────────────────────────


class TestEnvVarTakesEffect:
    async def test_env_one_enables_all_three_consumption_points(self, monkeypatch):
        """env=1 ⇒ 三个消费点算出的 keep_all 都是 True。"""
        monkeypatch.setenv(ENV_KEEP_ALL, "1")

        assert CompactConfig.effective_keep_all(CompactConfig()) is True
        assert await _run_attempt_keep_all() is True
        assert await _compact_history_keep_all(None) is True
        assert _precheck_keep_all() is True

    async def test_env_unset_keeps_field_determination(self, monkeypatch):
        """没有 env 时判定仍由 keep_all_compactions_in_history 字段决定。"""
        monkeypatch.delenv(ENV_KEEP_ALL, raising=False)

        assert CompactConfig.effective_keep_all(CompactConfig()) is False
        assert await _run_attempt_keep_all() is False
        assert await _compact_history_keep_all(None) is False
        assert _precheck_keep_all() is False

        # 字段为真 ⇒ 即使没有紧急开关也保留全部压缩历史。
        cfg = CompactConfig(keep_all_compactions_in_history=True)
        assert CompactConfig.effective_keep_all(cfg) is True
        assert await _compact_history_keep_all(cfg) is True


# ── 断言 2：admin 切换即时生效 ───────────────────────────────────────


class TestAdminToggleTakesEffect:
    @pytest.fixture
    def client(self, monkeypatch):
        monkeypatch.setenv("AGENTNODES_ADMIN_TOKEN", ADMIN_TOKEN)
        from agentnodes.interfaces.api.app import create_app

        return TestClient(create_app())

    async def test_admin_api_flips_effective_value_in_same_process(self, client):
        """admin API 切换 ⇒ 同一进程内立刻生效，不需重启。"""
        assert CompactConfig.effective_keep_all(CompactConfig()) is False
        assert await _run_attempt_keep_all() is False

        r = client.post(
            "/api/admin/compaction/keep-all/true?confirm=yes",
            headers={"X-Admin-Token": ADMIN_TOKEN},
        )
        assert r.status_code == 200
        assert r.json()["keep_all_compactions"] is True
        assert r.json()["effective_keep_all"] is True

        assert CompactConfig.get_keep_all_override() is True
        assert CompactConfig.effective_keep_all(CompactConfig()) is True
        assert await _run_attempt_keep_all() is True
        assert await _compact_history_keep_all(None) is True
        assert _precheck_keep_all() is True

    async def test_admin_api_false_restores_original_determination(self, client):
        """admin 关掉 ⇒ 判定精确回到开启前的值（回落）。"""
        client.post(
            "/api/admin/compaction/keep-all/true?confirm=yes",
            headers={"X-Admin-Token": ADMIN_TOKEN},
        )
        assert CompactConfig.effective_keep_all(CompactConfig()) is True

        r = client.post(
            "/api/admin/compaction/keep-all/false?confirm=yes",
            headers={"X-Admin-Token": ADMIN_TOKEN},
        )
        assert r.status_code == 200
        assert r.json()["keep_all_compactions"] is False
        assert r.json()["effective_keep_all"] is False

        assert CompactConfig.get_keep_all_override() is False
        assert CompactConfig.effective_keep_all(CompactConfig()) is False
        assert await _run_attempt_keep_all() is False
        assert await _compact_history_keep_all(None) is False
        assert _precheck_keep_all() is False

    async def test_env_and_admin_are_independent_sources(self, client, monkeypatch):
        """env=1 时 admin 关掉仍生效——紧急开关只能靠改环境变量撤销。"""
        monkeypatch.setenv(ENV_KEEP_ALL, "1")
        client.post(
            "/api/admin/compaction/keep-all/true?confirm=yes",
            headers={"X-Admin-Token": ADMIN_TOKEN},
        )
        client.post(
            "/api/admin/compaction/keep-all/false?confirm=yes",
            headers={"X-Admin-Token": ADMIN_TOKEN},
        )

        assert CompactConfig.get_keep_all_override() is True
        assert CompactConfig.effective_keep_all(CompactConfig()) is True
        assert await _run_attempt_keep_all() is True

    def test_audit_records_real_previous_state(self, client):
        """audit 的 previous 反映切换前的真实强制状态（不是 not enabled）。"""
        client.post(
            "/api/admin/compaction/keep-all/true?confirm=yes",
            headers={"X-Admin-Token": ADMIN_TOKEN},
        )
        r = client.get(
            "/api/admin/audit-log",
            headers={"X-Admin-Token": ADMIN_TOKEN},
        )
        details = r.json()["entries"][-1]["details"]
        assert details["enabled"] is True
        assert details["previous"] is False
        assert details["effective"] is True

        client.post(
            "/api/admin/compaction/keep-all/true?confirm=yes",
            headers={"X-Admin-Token": ADMIN_TOKEN},
        )
        r = client.get(
            "/api/admin/audit-log",
            headers={"X-Admin-Token": ADMIN_TOKEN},
        )
        details = r.json()["entries"][-1]["details"]
        assert details["previous"] is True
        assert details["effective"] is True

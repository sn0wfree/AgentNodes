"""Tests for admin API: kill switch, metrics, audit log, auth."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from agentnodes.interfaces.api.app import create_app
from agentnodes.kernel.agent.compact.core import (
    reset_compaction_metrics,
)


@pytest.fixture
def client_with_admin_token(monkeypatch):
    """Create test client with admin token enabled."""
    monkeypatch.setenv("AGENTNODES_ADMIN_TOKEN", "test-admin-secret-123")
    reset_compaction_metrics()
    app = create_app()
    return TestClient(app)


@pytest.fixture
def client_no_admin_token(monkeypatch):
    """Create test client with admin token DISABLED."""
    monkeypatch.delenv("AGENTNODES_ADMIN_TOKEN", raising=False)
    app = create_app()
    return TestClient(app)


@pytest.fixture(autouse=True)
def _reset_state():
    """Reset metrics and audit log before each test (autouse).

    Uses fresh module references to handle cases where other test files
    reloaded the module via importlib.reload().
    """
    # Re-import to get current module reference (handles reload from
    # other test files like test_compact_safety.py)
    from agentnodes.kernel.agent.compact import core as compact_mod
    compact_mod.reset_compaction_metrics()
    # Clear audit log
    from agentnodes.interfaces.api.routers import admin as admin_mod
    admin_mod._audit_log.clear()
    # Reset keep_all override
    compact_mod.set_keep_all_override(False)
    yield


# ── Auth tests ───────────────────────────────────────────────────────


class TestAdminAuth:
    def test_health_check_no_auth_required(self, client_no_admin_token):
        """Health endpoint accessible without token."""
        r = client_no_admin_token.get("/api/admin/health")
        assert r.status_code == 200
        assert r.json() == {"admin_enabled": False}

    def test_health_check_shows_enabled(self, client_with_admin_token):
        """Health endpoint shows admin is enabled."""
        r = client_with_admin_token.get("/api/admin/health")
        assert r.status_code == 200
        assert r.json() == {"admin_enabled": True}

    def test_protected_endpoint_without_token_401(self, client_with_admin_token):
        r = client_with_admin_token.get("/api/admin/compaction/metrics")
        assert r.status_code == 401

    def test_protected_endpoint_wrong_token_401(self, client_with_admin_token):
        r = client_with_admin_token.get(
            "/api/admin/compaction/metrics",
            headers={"X-Admin-Token": "wrong"},
        )
        assert r.status_code == 401

    def test_admin_disabled_503(self, client_no_admin_token):
        """When AGENTNODES_ADMIN_TOKEN unset, admin endpoints return 503."""
        r = client_no_admin_token.get("/api/admin/compaction/metrics")
        assert r.status_code == 503


# ── Keep-all toggle tests ────────────────────────────────────────────


class TestKeepAllToggle:
    def test_toggle_to_true(self, client_with_admin_token):
        r = client_with_admin_token.post(
            "/api/admin/compaction/keep-all/true?confirm=yes",
            headers={"X-Admin-Token": "test-admin-secret-123"},
        )
        assert r.status_code == 200
        body = r.json()
        assert body["status"] == "ok"
        assert body["keep_all_compactions"] is True
        # 真值源在 foundation（L4）：断言真值源的绝对值，不再断言已删除的 kernel 镜像。
        from agentnodes.foundation.compact_config import CompactConfig

        assert CompactConfig.get_keep_all_override() is True

    def test_toggle_to_false(self, client_with_admin_token):
        # Set true first
        client_with_admin_token.post(
            "/api/admin/compaction/keep-all/true?confirm=yes",
            headers={"X-Admin-Token": "test-admin-secret-123"},
        )
        # Then false
        r = client_with_admin_token.post(
            "/api/admin/compaction/keep-all/false?confirm=yes",
            headers={"X-Admin-Token": "test-admin-secret-123"},
        )
        assert r.status_code == 200
        assert r.json()["keep_all_compactions"] is False

    def test_toggle_requires_confirm(self, client_with_admin_token):
        r = client_with_admin_token.post(
            "/api/admin/compaction/keep-all/true",  # no confirm
            headers={"X-Admin-Token": "test-admin-secret-123"},
        )
        assert r.status_code == 400

    def test_toggle_wrong_confirm_value(self, client_with_admin_token):
        r = client_with_admin_token.post(
            "/api/admin/compaction/keep-all/true?confirm=no",
            headers={"X-Admin-Token": "test-admin-secret-123"},
        )
        assert r.status_code == 400


# ── 真值源回归：生产真值源是唯一答案 ──────────────────────────────


class TestKeepAllTruthSource:
    """admin 响应的两个 keep_all 字段必须与生产真值源一致。

    2026-12-08：kernel 侧那份**只写不读**的历史兼容镜像已删除（它与真值在
    「env 在 import 之后设置」或「admin 关掉」时都会分叉，而既有测试断言的正是
    镜像 ⇒ 紧急开关的测试给的是假保证）。本类锁住替换后的不变量：

    * keep_all_compactions = **本次请求值**（admin 运行期层被写成什么）；
    * effective_keep_all = **实际生效值**（生产三个消费点真正用的值）。

    两者语义不同、可以不同（这正是「请求」与「生效」的差别），但**都不再是**
    第二份判定——它们都来自 foundation 的真值源。
    """

    def test_env_one_admin_off_keeps_production_effective_true(
        self, client_with_admin_token, monkeypatch
    ):
        """env=1 + admin 关掉 ⇒ 生产生效值仍为 True（env 是独立强制源）。

        这条是本卡的核心回归：镜像量在这里会报 False，而生产实际仍强制保留
        全部压缩历史 ⇒ 读镜像的测试全绿而生产行为相反。
        """
        from agentnodes.foundation.compact_config import CompactConfig

        monkeypatch.setenv("AGENTNODES_COMPACT_KEEP_ALL", "1")
        r = client_with_admin_token.post(
            "/api/admin/compaction/keep-all/false?confirm=yes",
            headers={"X-Admin-Token": "test-admin-secret-123"},
        )
        assert r.status_code == 200
        body = r.json()
        # 本次请求值 = False（admin 层被写成 false）
        assert body["keep_all_compactions"] is False
        # 实际生效值 = True（env 仍在强制）
        assert body["effective_keep_all"] is True

        # 生产真值源同答案
        assert CompactConfig.get_keep_all_override() is True
        assert CompactConfig.effective_keep_all(None) is True

    def test_config_baseline_keeps_production_effective_true(
        self, client_with_admin_token, monkeypatch
    ):
        """llm.json 基线 keep_all_compactions_in_history=true ⇒ admin 关掉也不改生效值。

        基线是「唯一判据」的组成部分，紧急开关只做加法（不把显式打开的值压回去）
        ⇒ admin 关掉后生产仍保留全部压缩历史，响应必须如实报 True。
        """
        from agentnodes.foundation.compact_config import CompactConfig
        from agentnodes.foundation.llm.config import LLMConfig
        from agentnodes.interfaces.api.routers import chat as chat_mod

        baseline = CompactConfig(keep_all_compactions_in_history=True)
        monkeypatch.setattr(
            chat_mod,
            "_build_llm_config",
            lambda: LLMConfig(compact_config=baseline),
        )

        r = client_with_admin_token.post(
            "/api/admin/compaction/keep-all/false?confirm=yes",
            headers={"X-Admin-Token": "test-admin-secret-123"},
        )
        assert r.status_code == 200
        body = r.json()
        # 本次请求值 = False（admin 层被写成 false）
        assert body["keep_all_compactions"] is False
        # 实际生效值 = True（基线仍开着）
        assert body["effective_keep_all"] is True

        # 与生产消费点同一算法
        assert CompactConfig.effective_keep_all(baseline) is True


# ── Metrics tests ────────────────────────────────────────────────────


class TestCompactionMetrics:
    def test_get_initial_metrics(self, client_with_admin_token):
        r = client_with_admin_token.get(
            "/api/admin/compaction/metrics",
            headers={"X-Admin-Token": "test-admin-secret-123"},
        )
        assert r.status_code == 200
        body = r.json()
        assert "metrics" in body
        assert body["metrics"]["total_hidden"] == 0
        assert body["metrics"]["total_kept"] == 0
        assert body["metrics"]["l4_aborts"] == 0
        assert body["metrics"]["filter_calls"] == 0

    def test_metrics_reflect_changes(self, client_with_admin_token):
        # Directly bump metrics (use fresh module reference)
        from agentnodes.kernel.agent.compact import core as compact_mod
        compact_mod._compaction_metrics["total_hidden"] = 5
        compact_mod._compaction_metrics["total_kept"] = 1
        compact_mod._compaction_metrics["l4_aborts"] = 2
        r = client_with_admin_token.get(
            "/api/admin/compaction/metrics",
            headers={"X-Admin-Token": "test-admin-secret-123"},
        )
        body = r.json()
        assert body["metrics"]["total_hidden"] == 5
        assert body["metrics"]["total_kept"] == 1
        assert body["metrics"]["l4_aborts"] == 2

    def test_reset_metrics(self, client_with_admin_token):
        from agentnodes.kernel.agent.compact import core as compact_mod
        compact_mod._compaction_metrics["total_hidden"] = 99
        r = client_with_admin_token.post(
            "/api/admin/compaction/metrics/reset?confirm=yes",
            headers={"X-Admin-Token": "test-admin-secret-123"},
        )
        assert r.status_code == 200
        assert compact_mod._compaction_metrics["total_hidden"] == 0

    def test_reset_requires_confirm(self, client_with_admin_token):
        r = client_with_admin_token.post(
            "/api/admin/compaction/metrics/reset",
            headers={"X-Admin-Token": "test-admin-secret-123"},
        )
        assert r.status_code == 400


# ── Audit log tests ──────────────────────────────────────────────────


class TestAuditLog:
    def test_audit_log_records_toggle(self, client_with_admin_token):
        client_with_admin_token.post(
            "/api/admin/compaction/keep-all/true?confirm=yes",
            headers={"X-Admin-Token": "test-admin-secret-123"},
        )
        r = client_with_admin_token.get(
            "/api/admin/audit-log",
            headers={"X-Admin-Token": "test-admin-secret-123"},
        )
        assert r.status_code == 200
        body = r.json()
        assert body["count"] >= 1
        actions = [e["action"] for e in body["entries"]]
        assert "compaction.keep_all.toggle" in actions

    def test_audit_log_records_reset(self, client_with_admin_token):
        client_with_admin_token.post(
            "/api/admin/compaction/metrics/reset?confirm=yes",
            headers={"X-Admin-Token": "test-admin-secret-123"},
        )
        r = client_with_admin_token.get(
            "/api/admin/audit-log",
            headers={"X-Admin-Token": "test-admin-secret-123"},
        )
        body = r.json()
        actions = [e["action"] for e in body["entries"]]
        assert "compaction.metrics.reset" in actions

    def test_audit_log_limit(self, client_with_admin_token):
        r = client_with_admin_token.get(
            "/api/admin/audit-log?limit=5",
            headers={"X-Admin-Token": "test-admin-secret-123"},
        )
        assert r.status_code == 200
        body = r.json()
        assert body["count"] <= 5


# ── Module-level functions ──────────────────────────────────────────


class TestModuleFunctions:
    def test_get_compaction_metrics_returns_copy(self):
        from agentnodes.kernel.agent.compact import core as compact_mod
        m = compact_mod.get_compaction_metrics()
        assert isinstance(m, dict)
        m["total_hidden"] = 999
        # Original should not be modified
        assert compact_mod._compaction_metrics["total_hidden"] != 999

    def test_set_keep_all_override(self, monkeypatch):
        # env 紧急开关会让真值恒为 True ⇒ 先摘掉，才能断言「关掉后回落」。
        monkeypatch.delenv("AGENTNODES_COMPACT_KEEP_ALL", raising=False)
        from agentnodes.foundation.compact_config import CompactConfig
        from agentnodes.kernel.agent.compact import core as compact_mod

        compact_mod.set_keep_all_override(True)
        assert CompactConfig.get_keep_all_override() is True
        compact_mod.set_keep_all_override(False)
        assert CompactConfig.get_keep_all_override() is False

    def test_reset_compaction_metrics(self):
        from agentnodes.kernel.agent.compact import core as compact_mod
        compact_mod._compaction_metrics["total_hidden"] = 100
        compact_mod._compaction_metrics["total_kept"] = 10
        compact_mod._compaction_metrics["l4_aborts"] = 5
        compact_mod._compaction_metrics["filter_calls"] = 20
        compact_mod.reset_compaction_metrics()
        assert compact_mod._compaction_metrics["total_hidden"] == 0
        assert compact_mod._compaction_metrics["total_kept"] == 0
        assert compact_mod._compaction_metrics["l4_aborts"] == 0
        assert compact_mod._compaction_metrics["filter_calls"] == 0


# ── Integration: filter updates metrics ──────────────────────────────


class TestMetricsIntegration:
    def test_filter_increments_metrics(self):
        """_convert_messages_to_history should increment filter_calls."""
        from agentnodes.interfaces.api.session.models import Message
        from agentnodes.interfaces.api.session.service import SessionService
        from agentnodes.kernel.agent.compact import core as compact_mod

        compact_mod.reset_compaction_metrics()
        messages = [
            Message(message_id=f"m{i}", session_id="s1", role="user",
                   content=f"m{i}", message_type="user")
            for i in range(5)
        ]
        # Add 3 compactions
        for i in range(3):
            messages.insert(
                i * 2 + 1,
                Message(message_id=f"c{i}", session_id="s1", role="user",
                       content=f"s{i}", message_type="compaction"),
            )
        # Don't include the last message (current turn)
        SessionService._convert_messages_to_history(messages[:-1])
        # Verify metrics incremented
        assert compact_mod._compaction_metrics["filter_calls"] == 1
        # 3 compactions: 1 kept, 2 hidden
        assert compact_mod._compaction_metrics["total_kept"] == 1
        assert compact_mod._compaction_metrics["total_hidden"] == 2


# ── 路径文案（M1 · 讨论纪要裁决 F）────────────────────────────────────


def test_keep_all_note_points_at_active_profile_path():
    """admin 响应的 note 必须指向**实际** llm.json 位置。

    回归：note 曾硬编码 ``~/.quantnodes/llm.json``，而实测默认档是
    ``~/.agentnodes/`` —— 用户照提示去那个目录排查会白跑一趟。
    """
    from agentnodes.foundation.config.paths import PathsConfig
    from agentnodes.interfaces.api.routers.admin import _llm_json_display

    shown = _llm_json_display()
    assert shown == PathsConfig.current().display_llm_json_path()
    assert "quantnodes" not in shown, f"note 仍指向 legacy 目录: {shown}"

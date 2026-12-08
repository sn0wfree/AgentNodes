"""Tests for the /api/system/info model_info field and refresh endpoint."""

from __future__ import annotations

import json
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def client():
    from agentnodes.interfaces.api.app import create_app

    app = create_app(workspace_path=None)
    return TestClient(app)


@pytest.fixture
def auth_headers(client):
    """Signed token for the seeded admin (POST /system/* needs auth)."""
    resp = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "admin"},
    )
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def _make_llm_config(provider="minimax", model="minimax-M3", **overrides):
    """Build a mock LLMConfig for patching."""
    from agentnodes.foundation.llm.config import LLMConfig

    # Build directly to avoid the bridge layer
    defaults = dict(
        provider=provider,
        model=model,
        base_url="https://example.com",
        api_key="",
    )
    defaults.update(overrides)
    return LLMConfig(**defaults)


def test_info_includes_model_info_when_llm_configured(client):
    """When LLM is configured, system/info includes model_info."""
    fake_llm = {
        "configured": True,
        "provider": "minimax",
        "model": "minimax-M3",
        "api_key_source": "env",
    }
    cfg = _make_llm_config(provider="minimax", model="minimax-M3")
    with patch(
        "agentnodes.interfaces.cli.llm_config_check.check_llm_config",
        return_value=fake_llm,
    ), patch(
        "agentnodes.foundation.llm.config.LLMConfig.load",
        return_value=cfg,
    ):
        resp = client.get("/api/system/info")
    assert resp.status_code == 200
    body = resp.json()
    assert body["llm"]["provider"] == "minimax"
    assert body["model_info"] is not None
    info = body["model_info"]
    assert info["provider"] == "minimax"
    assert info["context_tokens"] > 0
    assert "source" in info


def test_info_exposes_max_retries_from_llm_config(client):
    """R-014：/system/info 下发统一重试上限（llm.json max_retries 单一事实源），
    前端 AppShell 据此决定会话初始化重试次数（服务不可达时才走兜底）。"""
    fake_llm = {
        "configured": True,
        "provider": "minimax",
        "model": "minimax-M3",
        "api_key_source": "env",
    }
    cfg = _make_llm_config(provider="minimax", model="minimax-M3", max_retries=10)
    with patch(
        "agentnodes.interfaces.cli.llm_config_check.check_llm_config",
        return_value=fake_llm,
    ), patch(
        "agentnodes.foundation.llm.config.LLMConfig.load",
        return_value=cfg,
    ):
        resp = client.get("/api/system/info")
    assert resp.status_code == 200
    body = resp.json()
    assert body["llm"]["max_retries"] == 10


def test_info_model_info_none_when_unconfigured(client):
    """When LLM is not configured, model_info is null."""
    fake_llm = {
        "configured": False,
        "provider": "unknown",
        "model": "unknown",
        "api_key_source": "unknown",
    }
    cfg = _make_llm_config(provider="auto", model="unknown")
    with patch(
        "agentnodes.interfaces.cli.llm_config_check.check_llm_config",
        return_value=fake_llm,
    ), patch(
        "agentnodes.foundation.llm.config.LLMConfig.load",
        return_value=cfg,
    ):
        resp = client.get("/api/system/info")
    assert resp.status_code == 200
    assert resp.json()["model_info"] is None


def test_info_respects_user_config_override(client):
    """User-configured model_context_tokens appears in model_info."""
    from agentnodes.foundation.llm.config import LLMConfig

    fake_llm = {
        "configured": True,
        "provider": "minimax",
        "model": "minimax-M3",
        "api_key_source": "env",
    }
    cfg = LLMConfig(
        provider="minimax",
        model="minimax-M3",
        model_context_tokens=2_500_000,
    )
    with patch(
        "agentnodes.interfaces.cli.llm_config_check.check_llm_config",
        return_value=fake_llm,
    ), patch(
        "agentnodes.foundation.llm.config.LLMConfig.load",
        return_value=cfg,
    ):
        resp = client.get("/api/system/info")
    assert resp.status_code == 200
    body = resp.json()
    assert body["model_info"]["context_tokens"] == 2_500_000
    # The legacy dict also reflects the override
    assert body["llm"]["model_context_tokens"] == 2_500_000


def test_refresh_endpoint_returns_model_info(client, auth_headers):
    """POST /api/system/model-info/refresh returns ModelInfo."""
    fake_llm = {
        "configured": True,
        "provider": "openai",
        "model": "gpt-4o-mini",
        "api_key_source": "env",
    }
    cfg = _make_llm_config(provider="openai", model="gpt-4o-mini")
    with patch(
        "agentnodes.interfaces.cli.llm_config_check.check_llm_config",
        return_value=fake_llm,
    ), patch(
        "agentnodes.foundation.llm.config.LLMConfig.load",
        return_value=cfg,
    ):
        resp = client.post(
            "/api/system/model-info/refresh",
            headers=auth_headers,
            json={"provider": "openai", "model": "gpt-4o-mini"},
        )
    assert resp.status_code == 200
    body = resp.json()
    assert body["provider"] == "openai"
    assert body["model"] == "gpt-4o-mini"
    assert body["context_tokens"] > 0


def test_refresh_endpoint_uses_current_config_when_no_body(client, auth_headers):
    """POST /api/system/model-info/refresh with empty body uses current LLM."""
    fake_llm = {
        "configured": True,
        "provider": "minimax",
        "model": "minimax-M3",
        "api_key_source": "env",
    }
    cfg = _make_llm_config(provider="minimax", model="minimax-M3")
    with patch(
        "agentnodes.interfaces.cli.llm_config_check.check_llm_config",
        return_value=fake_llm,
    ), patch(
        "agentnodes.foundation.llm.config.LLMConfig.load",
        return_value=cfg,
    ):
        resp = client.post("/api/system/model-info/refresh", headers=auth_headers, json={})
    assert resp.status_code == 200
    body = resp.json()
    assert body["provider"] == "minimax"


def test_refresh_endpoint_400_when_no_llm(client, auth_headers):
    """POST /api/system/model-info/refresh without LLM config returns 400."""
    fake_llm = {
        "configured": False,
        "provider": "unknown",
        "model": "unknown",
        "api_key_source": "unknown",
    }
    cfg = _make_llm_config(provider="auto", model="unknown")
    with patch(
        "agentnodes.interfaces.cli.llm_config_check.check_llm_config",
        return_value=fake_llm,
    ), patch(
        "agentnodes.foundation.llm.config.LLMConfig.load",
        return_value=cfg,
    ):
        resp = client.post("/api/system/model-info/refresh", headers=auth_headers, json={})
    assert resp.status_code == 400

# ── 模型元数据刷新：用户声明只对它声明的那个模型生效 ────────────────
#
# 2026-12-08 缺陷：body 刷别的模型时，当前 LLM 为 model-a 声明的窗口会被
# 套到被刷新的模型上（返回值错），还随落盘长期留在模型目录的磁盘缓存里。
#
# 罐头 TOML + 缓存隔离：让刷新走「真的拉到数据」那条路径（拉不到数据就不
# 落盘，测不到缓存被污染），同时不写用户的真实缓存目录，也不打真网。
_CANNED_OTHER_MODEL_TOML = """\
[limit]
context = 111111
output = 22222

[modalities]
input = ["text"]

tool_call = true
description = "canned other-model for tests"
"""


@pytest.fixture
def isolated_catalog_refresh(monkeypatch, tmp_path):
    """隔离模型目录磁盘缓存，并让刷新命中罐头 TOML（不打真网）。"""
    from agentnodes.foundation.llm import model_catalog

    cache_dir = tmp_path / "catalog"
    cache_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(model_catalog, "_user_cache_dir", lambda: cache_dir)

    async def fake_fetch(self, dev_id, model):
        return _CANNED_OTHER_MODEL_TOML

    monkeypatch.setattr(model_catalog.ModelCatalog, "_fetch_toml", fake_fetch)
    model_catalog.reset_cache_for_tests()
    yield cache_dir
    model_catalog.reset_cache_for_tests()


def test_refresh_endpoint_ignores_overrides_declared_for_another_model(
    client, auth_headers, isolated_catalog_refresh
):
    """body 刷别的模型 ⇒ 不得套用当前 LLM 的声明，也不得写进磁盘缓存。"""
    cache_dir = isolated_catalog_refresh
    fake_llm = {
        "configured": True,
        "provider": "openai",
        "model": "model-a",
        "api_key_source": "env",
    }
    cfg = _make_llm_config(
        provider="openai", model="model-a", model_context_tokens=2_500_000
    )
    with patch(
        "agentnodes.interfaces.cli.llm_config_check.check_llm_config",
        return_value=fake_llm,
    ), patch(
        "agentnodes.foundation.llm.config.LLMConfig.load",
        return_value=cfg,
    ):
        resp = client.post(
            "/api/system/model-info/refresh",
            headers=auth_headers,
            json={"provider": "openai", "model": "other-model"},
        )

    assert resp.status_code == 200
    body = resp.json()
    assert body["model"] == "other-model"
    # 被刷新模型的目录值——不是当前配置为 model-a 声明的 250 万
    assert body["context_tokens"] == 111_111
    assert body["max_output_tokens"] == 22_222

    # 磁盘缓存里同样不能有错配的值
    cache = json.loads(
        (cache_dir / "model_catalog.json").read_text(encoding="utf-8")
    )
    assert cache["openai/other-model"]["context_tokens"] == 111_111


def test_refresh_endpoint_keeps_overrides_for_the_configured_model(
    client, auth_headers, isolated_catalog_refresh
):
    """刷的就是当前配置那个模型 ⇒ 用户声明照旧生效（不回归）。"""
    fake_llm = {
        "configured": True,
        "provider": "openai",
        "model": "model-a",
        "api_key_source": "env",
    }
    cfg = _make_llm_config(
        provider="openai", model="model-a", model_context_tokens=2_500_000
    )
    with patch(
        "agentnodes.interfaces.cli.llm_config_check.check_llm_config",
        return_value=fake_llm,
    ), patch(
        "agentnodes.foundation.llm.config.LLMConfig.load",
        return_value=cfg,
    ):
        resp = client.post(
            "/api/system/model-info/refresh",
            headers=auth_headers,
            json={"provider": "openai", "model": "model-a"},
        )

    assert resp.status_code == 200
    body = resp.json()
    assert body["model"] == "model-a"
    assert body["context_tokens"] == 2_500_000


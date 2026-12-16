"""G-15：模型调用失败后的 provider 回退链。

覆盖口径（与 ``docs/design/llm-fallback-chain-20261213.md`` 一一对应）：

- **默认路径不变**：没配回退链时，请求数 / 异常类型 / 异常消息与改造前一致；
- **可回退**：网络错误、超时、5xx、限流 → 自动退到下一个并成功返回；
- **不可回退**：鉴权失败、配置错误 → 原样报错，不退到下一个；
- **可观测**：日志里看得到退了几次、退到了哪个 provider、原始失败原因；
- **跨协议**：OpenAI 兼容 → Anthropic 原生 Messages API；
- **链长上限 3**：超出的条目被截断且告警。
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

import httpx
import pytest

from agentnodes.foundation.llm import (
    LLMAuthError,
    LLMConfig,
    LLMConfigError,
    LLMFallbackExhaustedError,
    LLMRateLimitError,
    LLMServerError,
    OpenAICompatClient,
)
from agentnodes.foundation.llm import openai_client as oc_mod
from agentnodes.foundation.llm.config import (
    MAX_FALLBACK_CHAIN_LEN,
    FallbackSpec,
)

# ── Helpers ──────────────────────────────────────────────────────────

PRIMARY_HOST = "primary.example"
BACKUP_HOST = "backup.example"


def _openai_body(text: str = "ok") -> dict[str, Any]:
    """OpenAI 形状的响应体。"""
    return {
        "choices": [
            {
                "message": {"role": "assistant", "content": text},
                "finish_reason": "stop",
            }
        ],
        "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
    }


def _anthropic_body(text: str = "from anthropic") -> dict[str, Any]:
    """Anthropic Messages API 形状的响应体。"""
    return {
        "id": "msg_test",
        "type": "message",
        "role": "assistant",
        "model": "claude-sonnet-4-6",
        "content": [{"type": "text", "text": text}],
        "stop_reason": "end_turn",
        "usage": {"input_tokens": 5, "output_tokens": 3},
    }


def _sse_body(text: str = "hi") -> str:
    """OpenAI 形状的 SSE 流。"""
    chunks = [
        {
            "id": "1",
            "object": "chat.completion.chunk",
            "choices": [{"index": 0, "delta": {"content": text}, "finish_reason": None}],
        },
        {
            "id": "1",
            "object": "chat.completion.chunk",
            "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
        },
    ]
    lines = [f"data: {json.dumps(c)}\n\n" for c in chunks]
    lines.append("data: [DONE]\n\n")
    return "".join(lines)


def _base_config(**kw: Any) -> LLMConfig:
    """主 provider 配置（OpenAI 兼容）。"""
    params: dict[str, Any] = {
        "api_key": "sk-primary",
        "provider": "openai",
        "model": "gpt-4o-mini",
        "base_url": f"https://{PRIMARY_HOST}/v1",
    }
    params.update(kw)
    return LLMConfig(**params)


def _backup_spec(**kw: Any) -> FallbackSpec:
    """备选 provider 条目（OpenAI 兼容、另一个 host）。"""
    params: dict[str, Any] = {
        "provider": "deepseek",
        "model": "deepseek-chat",
        "base_url": f"https://{BACKUP_HOST}/v1",
        "api_key": "sk-backup",
    }
    params.update(kw)
    return FallbackSpec(**params)


def _client(config: LLMConfig, handler: Any) -> OpenAICompatClient:
    """带 mock transport 的客户端（回退目标共享同一个 transport）。"""
    return OpenAICompatClient(config, transport=httpx.MockTransport(handler))


@pytest.fixture(autouse=True)
def _fast_backoff(monkeypatch):
    """把重试退避压到 0——回退测试要跑满「重试 → 耗尽 → 回退」这条路径。"""
    monkeypatch.setattr(oc_mod, "_compute_retry_delay", lambda *a, **k: 0.0)
    monkeypatch.setattr(oc_mod, "_backoff_delay", lambda *a, **k: 0.0)
    monkeypatch.setattr(oc_mod, "_jitter_backoff", lambda *a, **k: 0.0)


# ── 默认路径（未配置回退链）行为完全不变 ────────────────────────────


class TestDefaultPathUnchanged:
    def test_default_config_has_empty_chain(self):
        cfg = _base_config()
        assert cfg.fallback_chain == ()
        client = OpenAICompatClient(cfg)
        assert client._fallback_chain() == ()

    def test_no_chain_keeps_single_request_and_error_type(self):
        """没配链时：一次请求、异常类型与消息与改造前一致。"""
        calls: list[str] = []

        def handler(req: httpx.Request) -> httpx.Response:
            calls.append(str(req.url))
            return httpx.Response(401, json={"error": {"message": "bad key"}})

        client = _client(_base_config(), handler)
        with pytest.raises(LLMAuthError) as excinfo:
            client.chat([{"role": "user", "content": "hi"}])
        assert len(calls) == 1
        assert "401" in str(excinfo.value)

    def test_no_chain_request_payload_unchanged(self):
        """没配链时：请求体 / 鉴权头与改造前一致。"""
        seen: dict[str, Any] = {}

        def handler(req: httpx.Request) -> httpx.Response:
            seen["url"] = str(req.url)
            seen["auth"] = req.headers.get("authorization")
            seen["body"] = json.loads(req.content)
            return httpx.Response(200, json=_openai_body("hello"))

        client = _client(_base_config(), handler)
        resp = client.chat([{"role": "user", "content": "hi"}])
        assert resp.content == "hello"
        assert seen["url"] == f"https://{PRIMARY_HOST}/v1/chat/completions"
        assert seen["auth"] == "Bearer sk-primary"
        assert seen["body"]["model"] == "gpt-4o-mini"
        assert seen["body"]["stream"] is False

    def test_no_chain_retry_count_unchanged(self):
        """没配链时：5xx 仍按 max_retries 重试，耗尽后抛原异常（不退到别处）。"""
        calls: list[str] = []

        def handler(req: httpx.Request) -> httpx.Response:
            calls.append(str(req.url))
            return httpx.Response(503, json={"error": "unavailable"})

        client = _client(_base_config(), handler)
        with pytest.raises(LLMServerError):
            client.chat([{"role": "user", "content": "hi"}])
        assert len(calls) == 3      # max_retries=3

    def test_no_chain_stream_unchanged(self):
        calls: list[str] = []

        def handler(req: httpx.Request) -> httpx.Response:
            calls.append(str(req.url))
            return httpx.Response(200, text=_sse_body("hello"))

        client = _client(_base_config(), handler)
        chunks = list(client.stream([{"role": "user", "content": "hi"}]))
        assert len(calls) == 1
        assert "".join(c.delta_content or "" for c in chunks) == "hello"


# ── 可回退：退到下一个并成功返回 ────────────────────────────────────


class TestFallbackOnRetryableErrors:
    def test_fallback_on_server_error(self):
        calls: list[str] = []

        def handler(req: httpx.Request) -> httpx.Response:
            host = req.url.host
            calls.append(host)
            if host == PRIMARY_HOST:
                return httpx.Response(500, json={"error": "boom"})
            return httpx.Response(200, json=_openai_body("from backup"))

        cfg = _base_config(fallback_chain=[_backup_spec()])
        client = _client(cfg, handler)
        resp = client.chat([{"role": "user", "content": "hi"}])
        assert resp.content == "from backup"
        # 主 provider 先按 max_retries 重试 3 次，耗尽后才回退
        assert calls.count(PRIMARY_HOST) == 3
        assert calls.count(BACKUP_HOST) == 1

    def test_fallback_on_network_error(self):
        calls: list[str] = []

        def handler(req: httpx.Request) -> httpx.Response:
            host = req.url.host
            calls.append(host)
            if host == PRIMARY_HOST:
                raise httpx.ConnectError("connection refused")
            return httpx.Response(200, json=_openai_body("from backup"))

        cfg = _base_config(fallback_chain=[_backup_spec()])
        client = _client(cfg, handler)
        resp = client.chat([{"role": "user", "content": "hi"}])
        assert resp.content == "from backup"
        assert PRIMARY_HOST in calls and BACKUP_HOST in calls

    def test_fallback_on_rate_limit(self):
        calls: list[str] = []

        def handler(req: httpx.Request) -> httpx.Response:
            host = req.url.host
            calls.append(host)
            if host == PRIMARY_HOST:
                return httpx.Response(429, json={"error": "rate limited"})
            return httpx.Response(200, json=_openai_body("from backup"))

        cfg = _base_config(fallback_chain=[_backup_spec()])
        client = _client(cfg, handler)
        resp = client.chat([{"role": "user", "content": "hi"}])
        assert resp.content == "from backup"
        assert BACKUP_HOST in calls

    def test_fallback_on_timeout(self):
        calls: list[str] = []

        def handler(req: httpx.Request) -> httpx.Response:
            host = req.url.host
            calls.append(host)
            if host == PRIMARY_HOST:
                raise httpx.ReadTimeout("timed out")
            return httpx.Response(200, json=_openai_body("from backup"))

        cfg = _base_config(fallback_chain=[_backup_spec()])
        client = _client(cfg, handler)
        resp = client.chat([{"role": "user", "content": "hi"}])
        assert resp.content == "from backup"
        assert BACKUP_HOST in calls

    async def test_async_fallback(self):
        calls: list[str] = []

        async def handler(req: httpx.Request) -> httpx.Response:
            host = req.url.host
            calls.append(host)
            if host == PRIMARY_HOST:
                return httpx.Response(500, json={"error": "boom"})
            return httpx.Response(200, json=_openai_body("from backup"))

        cfg = _base_config(fallback_chain=[_backup_spec()])
        client = _client(cfg, handler)
        resp = await client.achat([{"role": "user", "content": "hi"}])
        assert resp.content == "from backup"
        assert BACKUP_HOST in calls

    def test_stream_fallback_before_first_chunk(self):
        calls: list[str] = []

        def handler(req: httpx.Request) -> httpx.Response:
            host = req.url.host
            calls.append(host)
            if host == PRIMARY_HOST:
                return httpx.Response(500, json={"error": "boom"})
            return httpx.Response(200, text=_sse_body("from backup"))

        cfg = _base_config(fallback_chain=[_backup_spec()])
        client = _client(cfg, handler)
        chunks = list(client.stream([{"role": "user", "content": "hi"}]))
        assert "".join(c.delta_content or "" for c in chunks) == "from backup"
        assert BACKUP_HOST in calls

    def test_second_fallback_used_when_first_also_fails(self):
        """链上第一个备选也失败 → 继续退到第二个。"""
        calls: list[str] = []

        def handler(req: httpx.Request) -> httpx.Response:
            host = req.url.host
            calls.append(host)
            if host == BACKUP_HOST:
                return httpx.Response(500, json={"error": "still down"})
            if host == "third.example":
                return httpx.Response(200, json=_openai_body("from third"))
            return httpx.Response(500, json={"error": "boom"})

        cfg = _base_config(
            fallback_chain=[
                _backup_spec(),
                _backup_spec(provider="openai", base_url="https://third.example/v1"),
            ]
        )
        client = _client(cfg, handler)
        resp = client.chat([{"role": "user", "content": "hi"}])
        assert resp.content == "from third"
        assert "third.example" in calls


# ── 不可回退：鉴权 / 配置类错误直接报错 ──────────────────────────────


class TestNonFallbackableErrors:
    def test_auth_error_is_not_fallbackable(self):
        """401 不退回：换 provider 通常同样失败，只会把真实错误掩盖。"""
        calls: list[str] = []

        def handler(req: httpx.Request) -> httpx.Response:
            host = req.url.host
            calls.append(host)
            if host == PRIMARY_HOST:
                return httpx.Response(401, json={"error": {"message": "bad key"}})
            return httpx.Response(200, json=_openai_body("from backup"))

        cfg = _base_config(fallback_chain=[_backup_spec()])
        client = _client(cfg, handler)
        with pytest.raises(LLMAuthError) as excinfo:
            client.chat([{"role": "user", "content": "hi"}])
        assert calls == [PRIMARY_HOST]          # 备选**没被调用**
        assert "401" in str(excinfo.value)       # 原异常消息未被改写

    def test_config_error_is_not_fallbackable(self):
        """缺 key（配置错误）不退回。"""
        calls: list[str] = []

        def handler(req: httpx.Request) -> httpx.Response:
            calls.append(str(req.url))
            return httpx.Response(200, json=_openai_body("from backup"))

        cfg = _base_config(api_key="", fallback_chain=[_backup_spec()])
        client = _client(cfg, handler)
        with pytest.raises(LLMConfigError):
            client.chat([{"role": "user", "content": "hi"}])
        assert calls == []

    def test_bad_request_is_not_fallbackable(self):
        """400（未列入白名单）不退回。"""
        calls: list[str] = []

        def handler(req: httpx.Request) -> httpx.Response:
            host = req.url.host
            calls.append(host)
            return httpx.Response(400, json={"error": "bad request"})

        cfg = _base_config(fallback_chain=[_backup_spec()])
        client = _client(cfg, handler)
        with pytest.raises(Exception) as excinfo:
            client.chat([{"role": "user", "content": "hi"}])
        assert not isinstance(excinfo.value, LLMFallbackExhaustedError)
        assert calls == [PRIMARY_HOST]


# ── 可观测 ──────────────────────────────────────────────────────────


class TestObservability:
    def test_fallback_is_logged_with_provider_count_and_reason(self, caplog):
        def handler(req: httpx.Request) -> httpx.Response:
            if req.url.host == PRIMARY_HOST:
                return httpx.Response(500, json={"error": "boom"})
            return httpx.Response(200, json=_openai_body("from backup"))

        cfg = _base_config(fallback_chain=[_backup_spec()])
        client = _client(cfg, handler)
        with caplog.at_level(
            logging.WARNING, logger="agentnodes.foundation.llm.openai_client"
        ):
            client.chat([{"role": "user", "content": "hi"}])

        text = "\n".join(rec.getMessage() for rec in caplog.records)
        assert "LLM 回退" in text
        assert PRIMARY_HOST in text              # 谁失败（端点）
        assert BACKUP_HOST in text               # 退到谁（端点）
        assert "provider=openai" in text         # 谁失败（provider 名）
        assert "provider=deepseek" in text       # 退到谁（provider 名）
        assert "LLMServerError" in text          # 原始失败原因
        assert "回退 1/1" in text                # 第几次 / 共几次

    def test_exhausted_error_carries_attempts(self):
        def handler(req: httpx.Request) -> httpx.Response:
            return httpx.Response(500, json={"error": "boom"})

        cfg = _base_config(fallback_chain=[_backup_spec()])
        client = _client(cfg, handler)
        with pytest.raises(LLMFallbackExhaustedError) as excinfo:
            client.chat([{"role": "user", "content": "hi"}])
        err = excinfo.value
        assert len(err.attempts) == 2
        assert {a["provider"] for a in err.attempts} == {"openai", "deepseek"}
        assert all(a["error_type"] == "LLMServerError" for a in err.attempts)
        assert isinstance(err.__cause__, LLMServerError)

    def test_non_fallbackable_error_is_not_wrapped(self):
        """不可回退错误不包壳——类型与消息原样。"""

        def handler(req: httpx.Request) -> httpx.Response:
            return httpx.Response(401, json={"error": "bad key"})

        cfg = _base_config(fallback_chain=[_backup_spec()])
        client = _client(cfg, handler)
        with pytest.raises(LLMAuthError) as excinfo:
            client.chat([{"role": "user", "content": "hi"}])
        assert not isinstance(excinfo.value, LLMFallbackExhaustedError)


# ── 跨协议回退 ──────────────────────────────────────────────────────


class TestCrossProtocolFallback:
    def test_fallback_across_protocol_to_anthropic(self):
        """主 provider 是 OpenAI 兼容、备选是 Anthropic 原生 Messages API。"""
        calls: list[httpx.Request] = []

        def handler(req: httpx.Request) -> httpx.Response:
            calls.append(req)
            if req.url.host == PRIMARY_HOST:
                return httpx.Response(500, json={"error": "boom"})
            return httpx.Response(200, json=_anthropic_body())

        cfg = _base_config(
            fallback_chain=[
                FallbackSpec(
                    provider="anthropic",
                    model="claude-sonnet-4-6",
                    base_url="https://api.anthropic.com/v1",
                    api_key="sk-ant",
                )
            ]
        )
        client = _client(cfg, handler)
        resp = client.chat([{"role": "user", "content": "hi"}])
        assert resp.content == "from anthropic"

        anthropic_req = calls[-1]
        assert str(anthropic_req.url) == "https://api.anthropic.com/v1/messages"
        assert anthropic_req.headers.get("x-api-key") == "sk-ant"
        assert anthropic_req.headers.get("authorization") is None
        body = json.loads(anthropic_req.content)
        assert body["model"] == "claude-sonnet-4-6"
        # Anthropic 请求体形状：content 是 block 数组（OpenAI 是纯字符串）
        assert isinstance(body["messages"][0]["content"], list)
        # Anthropic 是严格 schema——不接受 OpenAI 的 stream_options
        assert "stream_options" not in body


# ── 配置层：解析、链长上限、掩码 ────────────────────────────────────


class TestConfigLayer:
    def test_chain_length_capped_at_three(self):
        cfg = LLMConfig(
            api_key="k",
            provider="openai",
            fallback_chain=[{"provider": f"p{i}"} for i in range(5)],
        )
        assert len(cfg.fallback_chain) == MAX_FALLBACK_CHAIN_LEN == 3
        assert [s.provider for s in cfg.fallback_chain] == ["p0", "p1", "p2"]

    def test_cap_logs_warning(self, caplog):
        with caplog.at_level(logging.WARNING, logger="agentnodes.foundation.llm.config"):
            LLMConfig(api_key="k", fallback_chain=[{"provider": f"p{i}"} for i in range(4)])
        assert any("fallback_chain" in rec.getMessage() for rec in caplog.records)

    def test_string_entry_uses_registry_defaults(self):
        cfg = LLMConfig(
            api_key="k",
            provider="openai",
            fallback_chain=["deepseek"],
        )
        spec = cfg.fallback_chain[0]
        assert spec.provider == "deepseek"
        assert spec.model is None      # 由 provider 层解析成 registry 默认

    def test_unknown_key_is_warned_not_silent(self, caplog):
        with caplog.at_level(logging.WARNING, logger="agentnodes.foundation.llm.config"):
            LLMConfig(api_key="k", fallback_chain=[{"provider": "x", "modle": "typo"}])
        assert any("未知键" in rec.getMessage() for rec in caplog.records)

    def test_invalid_entry_is_skipped_with_warning(self, caplog):
        with caplog.at_level(logging.WARNING, logger="agentnodes.foundation.llm.config"):
            cfg = LLMConfig(api_key="k", fallback_chain=[{"model": "no-provider"}])
        assert cfg.fallback_chain == ()
        assert any("缺 provider" in rec.getMessage() for rec in caplog.records)

    def test_masked_dict_masks_fallback_keys(self):
        cfg = LLMConfig(
            api_key="sk-primary",
            fallback_chain=[
                FallbackSpec(provider="anthropic", api_key="sk-ant-secret"),
            ],
        )
        masked = cfg.masked_dict()
        assert masked["fallback_chain"][0]["api_key"] == "***"
        assert masked["api_key"] != "sk-primary"

    def test_llm_json_fallback_chain_is_loaded(self, tmp_path: Path, monkeypatch):
        """llm.json 的 llm 段（既有落点，不新增加载方式）。"""
        p = tmp_path / "llm.json"
        p.write_text(
            json.dumps(
                {
                    "llm": {
                        "provider": "openai",
                        "model": "gpt-4o-mini",
                        "api_key": "env:OPENAI_API_KEY",
                        "fallback_chain": [
                            "ollama",
                            {
                                "provider": "anthropic",
                                "model": "claude-sonnet-4-6",
                                "api_key": "env:ANTHROPIC_API_KEY",
                            },
                        ],
                    }
                }
            ),
            encoding="utf-8",
        )
        monkeypatch.setattr(
            "agentnodes.foundation.llm.config.LLMConfig.resolve_bridge_path",
            lambda env: p,
        )
        monkeypatch.setenv("OPENAI_API_KEY", "sk-openai")
        monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant")
        cfg = LLMConfig.load()
        assert [s.provider for s in cfg.fallback_chain] == ["ollama", "anthropic"]
        assert cfg.fallback_chain[0].api_key is None
        assert cfg.fallback_chain[1].api_key == "env:ANTHROPIC_API_KEY"

    def test_profile_level_fallback_chain_is_loaded(self, tmp_path: Path, monkeypatch):
        """profile 级 fallback_chain 覆盖 base 级（与既有合并口径一致）。"""
        p = tmp_path / "llm.json"
        p.write_text(
            json.dumps(
                {
                    "llm": {
                        "active_profile": "with-fallback",
                        "fallback_chain": ["ollama"],
                        "profiles": {
                            "with-fallback": {
                                "provider": "openai",
                                "model": "gpt-4o-mini",
                                "api_key": "env:OPENAI_API_KEY",
                                "fallback_chain": [{"provider": "deepseek"}],
                            }
                        },
                    }
                }
            ),
            encoding="utf-8",
        )
        monkeypatch.setattr(
            "agentnodes.foundation.llm.config.LLMConfig.resolve_bridge_path",
            lambda env: p,
        )
        monkeypatch.setenv("OPENAI_API_KEY", "sk-openai")
        cfg = LLMConfig.load()
        assert [s.provider for s in cfg.fallback_chain] == ["deepseek"]


# ── provider 层：目标解析 ───────────────────────────────────────────


class TestTargetResolution:
    def test_target_uses_registry_defaults(self):
        from agentnodes.foundation.llm.provider.fallback_chain import (
            resolve_fallback_targets,
        )

        cfg = LLMConfig(
            api_key="sk-primary",
            provider="openai",
            model="gpt-4o-mini",
            fallback_chain=["deepseek"],
        )
        targets = resolve_fallback_targets(cfg)
        assert len(targets) == 1
        target = targets[0]
        assert target.provider == "deepseek"
        assert target.base_url.startswith("https://")
        assert target.model
        # 目标自身不再带链（避免递归）
        assert target.config.fallback_chain == ()

    def test_target_inherits_primary_key_when_not_given(self):
        from agentnodes.foundation.llm.provider.fallback_chain import (
            resolve_fallback_targets,
        )

        cfg = LLMConfig(
            api_key="sk-primary",
            provider="openai",
            fallback_chain=["deepseek"],
        )
        targets = resolve_fallback_targets(cfg)
        assert targets[0].api_key == "sk-primary"

    def test_target_expands_env_reference(self, monkeypatch):
        from agentnodes.foundation.llm.provider.fallback_chain import (
            resolve_fallback_targets,
        )

        monkeypatch.setenv("BACKUP_KEY", "sk-from-env")
        cfg = LLMConfig(
            api_key="sk-primary",
            provider="openai",
            fallback_chain=[
                FallbackSpec(provider="deepseek", api_key="env:BACKUP_KEY")
            ],
        )
        targets = resolve_fallback_targets(cfg)
        assert targets[0].api_key == "sk-from-env"

    def test_no_chain_resolves_to_empty(self):
        from agentnodes.foundation.llm.provider.fallback_chain import (
            resolve_fallback_targets,
        )

        cfg = LLMConfig(api_key="sk", provider="openai")
        assert resolve_fallback_targets(cfg) == ()

    def test_error_classification(self):
        from agentnodes.foundation.llm.errors import (
            LLMQuotaError,
            LLMTimeoutError,
        )
        from agentnodes.foundation.llm.provider.fallback_chain import (
            is_fallbackable_error,
        )

        assert is_fallbackable_error(httpx.ConnectError("x"))
        assert is_fallbackable_error(httpx.ReadTimeout("x"))
        assert is_fallbackable_error(LLMTimeoutError("x"))
        assert is_fallbackable_error(LLMServerError("x"))
        assert is_fallbackable_error(LLMRateLimitError("x"))
        assert is_fallbackable_error(LLMQuotaError("x"))
        assert not is_fallbackable_error(LLMAuthError("x"))
        assert not is_fallbackable_error(LLMConfigError("x"))

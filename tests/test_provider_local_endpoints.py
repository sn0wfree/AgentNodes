"""Tests for the local OpenAI-compatible endpoints (Ollama / LM Studio)
and for the OpenRouter relay.

Local endpoints differ from cloud providers in two ways that matter:
they need **no API key**, and their OpenAI-compatible path lives under
``/v1`` (a missing ``/v1`` prefix is a 404, not a fallback).
"""

from __future__ import annotations

import json

import httpx

from agentnodes.foundation.llm.config import LLMConfig
from agentnodes.foundation.llm.openai_client import OpenAICompatClient
from agentnodes.foundation.llm.provider import (
    LMStudioAdapter,
    OllamaAdapter,
    OpenRouterAdapter,
    get_provider,
    get_provider_defaults,
)


def _capture(config: LLMConfig) -> dict:
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["headers"] = dict(request.headers)
        captured["body"] = json.loads(request.content.decode("utf-8"))
        body = {"choices": [{"message": {"role": "assistant", "content": "local hi"}, "finish_reason": "stop"}]}
        return httpx.Response(200, json=body)

    client = OpenAICompatClient(config, transport=httpx.MockTransport(handler))
    response = client.chat([{"role": "user", "content": "hi"}])
    captured["content"] = response.content
    return captured


class TestLocalProviderRegistration:

    def test_ollama_registered(self):
        assert isinstance(get_provider("ollama"), OllamaAdapter)

    def test_lmstudio_registered(self):
        assert isinstance(get_provider("lmstudio"), LMStudioAdapter)

    def test_openrouter_registered(self):
        assert isinstance(get_provider("openrouter"), OpenRouterAdapter)

    def test_local_base_urls_carry_v1_prefix(self):
        """OpenAI 兼容端点在 ``/v1`` 下——少写前缀就是 404。"""
        assert get_provider_defaults("ollama")["base_url"] == "http://localhost:11434/v1"
        assert get_provider_defaults("lmstudio")["base_url"] == "http://localhost:1234/v1"


class TestLocalEndpointsNeedNoApiKey:
    """本地端点免鉴权——缺 key 不能在发请求前就炸。"""

    def test_requires_api_key_is_false(self):
        assert get_provider("ollama").requires_api_key() is False
        assert get_provider("lmstudio").requires_api_key() is False

    def test_request_without_key_succeeds(self):
        config = LLMConfig(
            provider="ollama",
            model="qwen2.5:32b",
            base_url="http://localhost:11434/v1",
            api_key="",
        )
        captured = _capture(config)
        assert captured["url"] == "http://localhost:11434/v1/chat/completions"
        assert captured["content"] == "local hi"

    def test_no_authorization_header_is_sent(self):
        config = LLMConfig(
            provider="lmstudio",
            model="qwen/qwen3-coder-30b",
            base_url="http://localhost:1234/v1",
            api_key="",
        )
        captured = _capture(config)
        assert "authorization" not in captured["headers"]


class TestLocalBaseUrlOverride:
    """baseURL 覆盖——用户在 llm.json 里写的端点必须生效。"""

    def test_custom_host_is_used(self):
        config = LLMConfig(
            provider="ollama",
            model="qwen2.5:32b",
            base_url="http://10.0.0.9:11434/v1",
            api_key="",
        )
        captured = _capture(config)
        assert captured["url"] == "http://10.0.0.9:11434/v1/chat/completions"

    def test_override_without_v1_prefix_is_user_choice(self):
        """端点完全由用户决定——框架不擅自改写（改写反而会打错代理路径）。"""
        config = LLMConfig(
            provider="ollama",
            model="qwen2.5:32b",
            base_url="http://10.0.0.9:11434",
            api_key="",
        )
        captured = _capture(config)
        assert captured["url"] == "http://10.0.0.9:11434/chat/completions"


class TestOpenRouterRelay:

    def test_uses_bearer_auth(self):
        config = LLMConfig(
            provider="openrouter",
            model="deepseek/deepseek-chat",
            base_url="https://openrouter.ai/api/v1",
            api_key="sk-or-test",
        )
        captured = _capture(config)
        assert captured["url"] == "https://openrouter.ai/api/v1/chat/completions"
        assert captured["headers"]["authorization"] == "Bearer sk-or-test"

    def test_defaults(self):
        defaults = get_provider_defaults("openrouter")
        assert defaults["base_url"] == "https://openrouter.ai/api/v1"
        assert defaults["model"] == "deepseek/deepseek-chat"


class TestLocalProvidersInCliListing:
    """``llm --list`` / ``llm --use`` 要如实反映「本地端点免 key」。"""

    def test_needs_key_follows_adapter(self):
        from agentnodes.interfaces.cli.commands.llm import _needs_key

        assert _needs_key("ollama") is False
        assert _needs_key("lmstudio") is False
        assert _needs_key("openai") is True

    def test_profile_defaults_omit_api_key_for_local(self):
        from agentnodes.interfaces.cli.commands.llm import _profile_defaults

        local = _profile_defaults("ollama")
        assert "api_key" not in local
        assert local["base_url"] == "http://localhost:11434/v1"
        cloud = _profile_defaults("openai")
        assert cloud["api_key"] == "env:OPENAI_API_KEY"

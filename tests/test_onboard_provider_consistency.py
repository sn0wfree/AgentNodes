"""The onboarding wizard must not offer providers the runtime cannot use.

The regression this guards: the wizard listed ``anthropic`` /
``openrouter`` / ``ollama``, but none of them was registered in the
provider registry — so they silently degraded to ``FallbackAdapter``
(OpenAI-compatible path) and the anthropic preset could not talk to
the Anthropic API at all.
"""

from __future__ import annotations

import httpx
import pytest

from agentnodes.foundation.llm.config import LLMConfig
from agentnodes.foundation.llm.openai_client import OpenAICompatClient
from agentnodes.foundation.llm.provider import FallbackAdapter, get_provider
from agentnodes.interfaces.cli.onboard import PROVIDERS


def _capture(config: LLMConfig) -> str:
    """发一次假请求，返回实际请求的 URL。"""
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        body = {"choices": [{"message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}]}
        return httpx.Response(200, json=body)

    client = OpenAICompatClient(config, transport=httpx.MockTransport(handler))
    client.chat([{"role": "user", "content": "hi"}])
    return captured["url"]


class TestOnboardProvidersAreRegistered:

    @pytest.mark.parametrize("preset", PROVIDERS, ids=lambda p: p.key)
    def test_preset_has_a_real_adapter(self, preset):
        adapter = get_provider(preset.key)
        assert not isinstance(adapter, FallbackAdapter), (
            f"onboard 预设 {preset.key!r} 没有注册 adapter（落到 FallbackAdapter）"
        )

    @pytest.mark.parametrize("preset", PROVIDERS, ids=lambda p: p.key)
    def test_preset_base_url_matches_adapter(self, preset):
        """向导写的端点必须与 adapter 的默认端点一致（否则用户改不动）。"""
        assert preset.base_url == get_provider(preset.key).default_base_url

    @pytest.mark.parametrize("preset", PROVIDERS, ids=lambda p: p.key)
    def test_key_requirement_matches_adapter(self, preset):
        """向导说「要 key」就必须真要；说「不要 key」就必须真不要。"""
        assert preset.key_required == get_provider(preset.key).requires_api_key()

    @pytest.mark.parametrize("preset", PROVIDERS, ids=lambda p: p.key)
    def test_preset_model_is_usable(self, preset):
        adapter = get_provider(preset.key, preset.default_model)
        assert preset.default_model
        assert adapter.default_model


class TestOnboardPresetsCanActuallyTalk:

    @pytest.mark.parametrize("preset", PROVIDERS, ids=lambda p: p.key)
    def test_preset_produces_a_request_to_its_own_endpoint(self, preset):
        config = LLMConfig(
            provider=preset.key,
            model=preset.default_model,
            base_url=preset.base_url or "",
            api_key="sk-test-0123456789" if preset.key_required else "",
        )
        url = _capture(config)
        assert url.startswith(preset.base_url)


class TestAnthropicPresetUsesNativeApi:

    def test_preset_does_not_use_openai_compat_path(self):
        """Anthropic 没有 OpenAI 兼容端点——预设不能再指向 /chat/completions。"""
        preset = next(p for p in PROVIDERS if p.key == "anthropic")
        config = LLMConfig(
            provider="anthropic",
            model=preset.default_model,
            base_url=preset.base_url or "",
            api_key="sk-ant-test-0123456789",
        )
        url = _capture(config)
        assert url.endswith("/messages")


class TestLocalPresetPaths:

    @pytest.mark.parametrize("key", ["ollama", "lmstudio"])
    def test_local_base_url_carries_v1(self, key):
        """本地 OpenAI 兼容端点在 /v1 下——少写前缀就是 404。"""
        preset = next(p for p in PROVIDERS if p.key == key)
        assert preset.base_url.endswith("/v1")

    @pytest.mark.parametrize("key", ["ollama", "lmstudio"])
    def test_local_preset_needs_no_key(self, key):
        preset = next(p for p in PROVIDERS if p.key == key)
        assert preset.key_required is False
        assert preset.key_prefix is None

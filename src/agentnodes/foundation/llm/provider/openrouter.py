"""OpenRouter provider adapter。

OpenRouter 是 **OpenAI 兼容**的中转（``https://openrouter.ai/api/v1/chat/completions``），
所以协议路径与其他 OpenAI 兼容渠道一致——本 adapter 只补渠道身份：
默认端点、默认模型、思考字段（推理模型用 ``reasoning`` 或
``reasoning_content``，两个都认）。
"""

from __future__ import annotations

from agentnodes.foundation.llm.provider.channel import ChannelAdapter, ChannelSpec

__all__ = ["OpenRouterAdapter"]


class OpenRouterAdapter(ChannelAdapter):
    """OpenRouter——一个 key 调多家模型。"""

    fallback_spec = ChannelSpec(
        thinking_fields=("reasoning", "reasoning_content"),
        stream_options={"include_usage": True},
        configured=True,
    )

    @property
    def name(self) -> str:
        return "openrouter"

    @property
    def default_base_url(self) -> str:
        return "https://openrouter.ai/api/v1"

    @property
    def default_model(self) -> str:
        return "deepseek/deepseek-chat"

    #: 模型 toml 缺失时的渠道级默认输出预算。
    fallback_max_tokens = 16_384


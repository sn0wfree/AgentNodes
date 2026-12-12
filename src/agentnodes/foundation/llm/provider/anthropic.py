"""Anthropic provider adapter（**原生 Messages API**）。

**它不是 OpenAI 兼容**：端点是 ``/v1/messages``（不是 ``/chat/completions``）、
鉴权是 ``x-api-key`` + ``anthropic-version``（不是 ``Authorization: Bearer``）、
请求体里 ``system`` 是顶层参数、工具用 ``input_schema``、响应体是 ``content[]``
blocks、``max_tokens`` 必填、流式是 ``event:`` 型 SSE——五处都不同。

所以本 adapter 覆盖 5 个协议钩子（``auth_headers`` / ``chat_url`` /
``custom_payload`` / ``normalize_response`` / ``normalize_stream_payload``），
把 Anthropic 协议翻译成框架内部统一的 **OpenAI Chat Completions 形状**
（翻译逻辑在 ``_anthropic_protocol.py``）。这样重试、错误映射、工具调用
累积、agent loop 装配全部原样复用，不用为 Anthropic 改一条核心流程。
"""

from __future__ import annotations

from typing import Any

from agentnodes.foundation.llm.provider._anthropic_protocol import (
    ANTHROPIC_VERSION,
    convert_payload,
    convert_response,
    convert_stream_event,
)
from agentnodes.foundation.llm.provider.channel import ChannelAdapter, ChannelSpec

__all__ = ["AnthropicAdapter"]


class AnthropicAdapter(ChannelAdapter):
    """Anthropic Claude——原生 Messages API。

    **思考内容**在 Anthropic 是独立的 ``thinking`` content block
    （流式是 ``thinking_delta`` 事件），翻译层把它落到 OpenAI 的
    ``reasoning_content`` 字段，因此思考提取照常走 ``[channel]`` 配置。
    """

    #: 渠道默认行为（模型 toml 缺失时用）。
    fallback_spec = ChannelSpec(
        thinking_fields=("reasoning_content",),
        configured=True,
    )

    def __init__(self, spec: ChannelSpec | None = None) -> None:
        super().__init__(spec)
        #: 流式累计 usage——Anthropic 把 input/output tokens 拆在
        #: ``message_start`` / ``message_delta`` 两条事件里。
        self._stream_usage: dict[str, int] = {}

    @property
    def name(self) -> str:
        return "anthropic"

    @property
    def default_base_url(self) -> str:
        return "https://api.anthropic.com/v1"

    @property
    def default_model(self) -> str:
        return "claude-sonnet-4-6"

    #: 模型 toml 缺失时的渠道级默认输出预算。
    #:
    #: **刻意保守**（8192）：Claude 各代模型的输出上限差异很大
    #: （8k ~ 64k），而 ``max_tokens`` 超出模型上限会被 Anthropic
    #: 直接判 400。精确上限来自模型 toml / models.dev 目录——
    #: 查不到时宁可给小的。
    fallback_max_tokens = 8_192

    # ── 协议钩子 ──────────────────────────────────────────────

    def requires_api_key(self) -> bool:
        return True

    def auth_headers(self, config: Any) -> dict[str, str]:
        """Anthropic 用 ``x-api-key``——不能同时带 ``Authorization: Bearer``
        （它把 Bearer 解释成 OAuth token，两种鉴权并存语义未定义）。
        """
        return {"x-api-key": config.api_key or ""}

    def custom_headers(self, config: Any) -> dict[str, str]:
        headers = dict(self.spec.headers)
        headers.setdefault("anthropic-version", ANTHROPIC_VERSION)
        return headers

    def chat_url(self, base_url: str) -> str:
        return f"{base_url.rstrip('/')}/messages"

    def supports_stream_options(self) -> bool:
        """Messages API 是严格 schema——``stream_options`` 会直接 400。"""
        return False

    def custom_payload(self, payload: dict[str, Any], config: Any) -> dict[str, Any]:
        """OpenAI 形状请求体 → Anthropic Messages 请求体。"""
        return convert_payload(payload)

    def normalize_response(self, raw: dict[str, Any]) -> dict[str, Any]:
        """Anthropic 响应 → OpenAI Chat Completions 形状。"""
        return convert_response(raw)

    def normalize_stream_payload(
        self, payload: dict[str, Any]
    ) -> dict[str, Any] | None:
        """Anthropic 流式事件 → OpenAI chunk 形状。"""
        return convert_stream_event(payload, self._stream_usage)


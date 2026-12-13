"""本地 OpenAI 兼容端点的公共基类（Ollama / LM Studio）。

**协议与 OpenAI 完全一致**（``/v1/chat/completions``），差异只有两点：

1. **不需要 API key**——``requires_api_key()`` 返回 False，缺 key 不在
   发请求之前就炸；
2. **base_url 带 ``/v1`` 后缀**——Ollama / LM Studio 的 OpenAI 兼容
   端点挂在 ``/v1`` 下（``http://host:11434/v1/chat/completions``），
   少写这个前缀就是 404。

其余（思考字段、错误映射、窗口上限）照旧走 ``[channel]`` 配置。
"""

from __future__ import annotations

from typing import Any

from agentnodes.foundation.llm.provider.channel import ChannelAdapter, ChannelSpec

__all__ = ["LocalOpenAIAdapter"]


class LocalOpenAIAdapter(ChannelAdapter):
    """本地 OpenAI 兼容端点的公共基类。"""

    #: 本地端点不返回 OpenAI 的 ``reasoning`` 字段，但推理模型（Ollama
    #: 上的 deepseek-r1 等）会用 ``reasoning_content``——两个都认。
    fallback_spec = ChannelSpec(
        thinking_fields=("reasoning_content", "reasoning"),
        configured=True,
    )

    def requires_api_key(self) -> bool:
        """本地端点不需要鉴权。"""
        return False

    def auth_headers(self, config: Any) -> dict[str, str]:
        """不发鉴权头（本地端点不校验；发了反而可能被当成错误的 token）。"""
        return {}


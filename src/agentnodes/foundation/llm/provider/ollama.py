"""Ollama provider adapter（本地，OpenAI 兼容端点）。

**base_url 必须带 ``/v1``**——Ollama 的 OpenAI 兼容端点在
``http://<host>:11434/v1/chat/completions``，直接写 host:11434 会 404。
（Ollama 自己的原生端点是 ``/api/chat``，与本框架的 OpenAI 兼容路径
不是一回事。）
"""

from __future__ import annotations

from agentnodes.foundation.llm.provider._local_openai import LocalOpenAIAdapter

__all__ = ["OllamaAdapter"]


class OllamaAdapter(LocalOpenAIAdapter):
    """Ollama（本地）——免费、无需 API key。"""

    @property
    def name(self) -> str:
        return "ollama"

    @property
    def default_base_url(self) -> str:
        return "http://localhost:11434/v1"

    @property
    def default_model(self) -> str:
        return "qwen2.5:32b"

    #: 模型 toml 缺失时的渠道级默认输出预算。
    fallback_max_tokens = 8_192


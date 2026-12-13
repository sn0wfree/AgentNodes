"""LM Studio provider adapter（本地，OpenAI 兼容端点）。

LM Studio 的本地 server 默认监听 ``127.0.0.1:1234``，OpenAI 兼容端点在
``/v1`` 下。**模型 id 是 LM Studio 里加载的模型 key**（如
``qwen/qwen3-coder-30b``）——不是 HuggingFace 仓库名。
"""

from __future__ import annotations

from agentnodes.foundation.llm.provider._local_openai import LocalOpenAIAdapter

__all__ = ["LMStudioAdapter"]


class LMStudioAdapter(LocalOpenAIAdapter):
    """LM Studio（本地）——免费、无需 API key。"""

    @property
    def name(self) -> str:
        return "lmstudio"

    @property
    def default_base_url(self) -> str:
        return "http://localhost:1234/v1"

    @property
    def default_model(self) -> str:
        return "qwen/qwen3-coder-30b"

    #: 模型 toml 缺失时的渠道级默认输出预算。
    fallback_max_tokens = 8_192


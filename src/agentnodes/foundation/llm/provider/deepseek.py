"""DeepSeek provider adapter（批次 14 · V5：配置驱动 + 保留 DSML 状态机）。

**渠道专属的 Python 部分只有 DSML 过滤器**（`StreamDsmlFixer` /
`strip_dsml_text`）——DeepSeek 推理模型会把 `<tools>...</tools>` /
`[DSML | ...<]` 伪工具调用泄漏进正文/思考里，而 SSE 按 BPE token
切分会让标签跨 chunk，单 chunk 正则匹配不上。这是真正的行为，必须留
Python。

**该过滤逻辑已收敛到公共基类** `DsmlFilteringAdapter`
（2026-12-10 实测：与 SiliconFlow 的同名方法逐字相同）——本类只保留
DeepSeek 的身份信息。

其余全部配置化（`data/providers/deepseek/deepseek-chat.toml` 的
`[channel]`）：思考字段 `reasoning_content`、`include_usage`、
输出预算下限 4096（思考 token 先于正文）。
"""

from __future__ import annotations

from agentnodes.foundation.llm.provider._dsml_adapter import DsmlFilteringAdapter


class DeepSeekAdapter(DsmlFilteringAdapter):
    """DeepSeek；思考字段见 toml `[channel]`，DSML 过滤见基类。"""

    @property
    def name(self) -> str:
        return "deepseek"

    @property
    def default_base_url(self) -> str:
        return "https://api.deepseek.com/v1"

    @property
    def default_model(self) -> str:
        return "deepseek-chat"

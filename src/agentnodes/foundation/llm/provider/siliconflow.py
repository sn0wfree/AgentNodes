"""SiliconFlow（硅基流动）provider adapter（批次 14 · V5：配置驱动 + DSML 状态机）。

https://platform.siliconflow.cn — OpenAI Chat Completions 兼容端点。

**渠道专属的 Python 部分只有 DSML 过滤器**：平台上多数推理模型
（DeepSeek-R1 / V4-Flash、QwQ-32B、GLM-Z1）会往 `reasoning_content` /
`content` 里泄漏 `<tools>...</tools>` / `[DSML | ...<]` 伪工具调用，
而 SSE 按 BPE token 切分 → 标签跨 chunk → 单 chunk 正则匹配不上。
真实工具调用走结构化的 `delta.tool_calls`，那些块纯属 UI 噪声。

**该过滤逻辑已收敛到公共基类** `DsmlFilteringAdapter`
（2026-12-10 实测：与 DeepSeek 的同名方法逐字相同）——本类只保留
SiliconFlow 的身份信息与渠道级 max_tokens 兜底。

其余全部配置化（`[channel]`）：思考字段 `reasoning_content`、
`include_usage`、输出预算下限 4096（DeepSeek-V4-Flash 先思考后正文）。
"""

from __future__ import annotations

from agentnodes.foundation.llm.provider._dsml_adapter import DsmlFilteringAdapter


class SiliconFlowAdapter(DsmlFilteringAdapter):
    """SiliconFlow；思考字段见 toml `[channel]`，DSML 过滤见基类。"""

    @property
    def name(self) -> str:
        return "siliconflow"

    @property
    def default_base_url(self) -> str:
        return "https://api.siliconflow.cn/v1"

    @property
    def default_model(self) -> str:
        return "deepseek-ai/DeepSeek-V4-Flash"

    #: 模型 toml 缺失时的渠道级默认。
    fallback_max_tokens = 16384

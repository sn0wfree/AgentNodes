"""DSML 过滤型渠道适配器基类（DeepSeek + SiliconFlow 共用）。

**为什么有这一层**：这两个渠道的推理模型都会把 DSML 伪工具调用块泄漏进
`reasoning_content` / `content`，而 SSE 按 BPE token 切分会让标签跨 chunk，
单 chunk 正则永远匹配不上 ⇒ 必须有跨 chunk 状态机（见
`agentnodes.foundation.llm.provider._dsml_patterns`）。

2026-12-10 AST 实测：两个适配器的 **6 个方法逐字相同**（`__init__` /
`fix_delta` / `extract_thinking_from_delta` /
`extract_thinking_from_message` / `sanitize_delta` / `sanitize_message`），
连渠道默认 `fallback_spec` 也逐字相同 ⇒ 收敛到本基类。

**这是模板方法（Template Method）**：基类定下「fix_delta → extract → sanitize」
三步流水线与 DSML 状态机，渠道子类只提供身份信息（name / base_url / model）。
新增同类渠道时**不再复制这 6 个方法**。

**不属于本基类**：OpenAI / Qwen / Kimi / MiniMax 不泄漏 DSML，走
`ChannelAdapter` 的透传默认路径（见 `tests/test_provider_dsml.py` 的
「其他 provider 不受影响」回归用例）。
"""
from __future__ import annotations

from agentnodes.foundation.llm.provider._dsml_patterns import StreamDsmlFixer, strip_dsml_text
from agentnodes.foundation.llm.provider.channel import ChannelAdapter, ChannelSpec

__all__ = ["DsmlFilteringAdapter"]


class DsmlFilteringAdapter(ChannelAdapter):
    """带 DSML 伪工具调用过滤的渠道适配器基类。"""

    #: 渠道默认（未绑定模型时的旧行为）—— DeepSeek / SiliconFlow 同款。
    #: SiliconFlow 侧额外说明：该平台暂无 bundled toml。
    fallback_spec = ChannelSpec(
        thinking_fields=("reasoning_content",),
        stream_options={"include_usage": True},
        min_output_tokens=4096,
        configured=True,
    )

    def __init__(self) -> None:
        super().__init__()
        # Per-field cross-chunk DSML state machines (fix_delta hook).
        # The client creates a fresh adapter per request, so these
        # stream states are naturally request-scoped.
        self._reasoning_fixer = StreamDsmlFixer()
        self._content_fixer = StreamDsmlFixer()

    # ── DSML filter（reasoning_content / content 泄漏）─────────────

    def fix_delta(self, delta):
        """Pipeline Step 1：跨 chunk 的 DSML 块移除。

        这些推理模型每个 SSE chunk 最多一个 BPE token，标签会被切开，
        单 chunk 正则永远匹配不上——这个状态机缓冲半个标记、跨 chunk
        丢弃整块。
        """
        out = dict(delta)
        v = out.get("reasoning_content")
        if isinstance(v, str) and v:
            out["reasoning_content"] = self._reasoning_fixer.fix(v)
        v = out.get("content")
        if isinstance(v, str) and v:
            out["content"] = self._content_fixer.fix(v)
        return out

    def extract_thinking_from_delta(self, delta):
        """思考提取——先剥 DSML 噪声（提取必须读干净文本）。"""
        content = delta.get("reasoning_content")
        if content:
            return self.normalize_thinking(
                strip_dsml_text(content, strip_edges=False),
                strip_edges=False,
            )
        return super().extract_thinking_from_delta(delta)

    def extract_thinking_from_message(self, message):
        """思考提取（整条消息路径）——同样先剥 DSML 噪声。"""
        content = message.get("reasoning_content")
        if content:
            return self.normalize_thinking(strip_dsml_text(content))
        return super().extract_thinking_from_message(message)

    def sanitize_delta(self, delta):
        """从交付给下游的 `content` 字段里剥掉 DSML 块。"""
        out = dict(delta)
        v = out.get("content")
        if isinstance(v, str) and v:
            out["content"] = strip_dsml_text(v, strip_edges=False)
        return out

    def sanitize_message(self, message):
        """消息级 :meth:`sanitize_delta`（整条消息路径）。"""
        out = dict(message)
        v = out.get("content")
        if isinstance(v, str) and v:
            out["content"] = strip_dsml_text(v)
        return out

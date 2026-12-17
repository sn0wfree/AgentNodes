"""视觉能力 fail-closed 门禁（P1-6 补测批 · 2026-12-03）。

依据：``docs/design/test-coverage-audit-and-plan-20261203.md`` §5-P1。

**为什么补这里**：``foundation/llm/vision.py`` 实测覆盖 83.0%（31 语句 /
4 未覆盖），未覆盖的正是**三条 fail-closed 分支**：

- ``split_image_message_content`` 的三种非法输入
  （part 不是 dict / image URL 非法 / part 类型不支持）→ **必须抛
  ValueError**，不能静默丢掉图片（静默 = 模型以为看到了图，其实没有）；
- ``model_supports_images`` 的 ``config is None`` → False
  （**fail-closed**：没有配置 = 不支持图片，绝不 fail-open）。

M3-D 刚把这条链进主干（审计 §2.4 点名它是 A 档唯一明显的新缺口），
语义权重高但语句少——正是「补覆盖率性价比低、回归保护价值高」的那类。

诚实边界：不覆盖 provider 侧的多模态请求组装（``foundation/llm/provider/``）
与 loop 级图片注入（属 M3-D D3 端到端范围）。
"""

from __future__ import annotations

import pytest

from agentnodes.foundation.llm.config import LLMConfig
from agentnodes.foundation.llm.model_catalog import ModelInfo
from agentnodes.foundation.llm.vision import (
    image_message_content,
    model_supports_images,
    split_image_message_content,
)


class _StubCatalog:
    """catalog 替身：只提供 get_info。"""

    def __init__(self, info: ModelInfo) -> None:
        self._info = info
        self.calls: list[tuple[str, str]] = []

    def get_info(self, provider: str, model: str, **kwargs) -> ModelInfo:  # noqa: ANN003
        self.calls.append((provider, model))
        return self._info


def _info(*, supports_vision: bool, source: str = "bundled") -> ModelInfo:
    return ModelInfo(
        context_tokens=1000,
        max_output_tokens=100,
        supports_vision=supports_vision,
        supports_audio=False,
        supports_pdf=False,
        supports_tools=True,
        supports_reasoning=False,
        supports_structured_output=False,
        cost_input=0.0,
        cost_output=0.0,
        cost_cache_read=None,
        cost_cache_write=None,
        description="",
        release_date=None,
        provider="p",
        model="m",
        models_dev_id="",
        source=source,
        fetched_at=None,
    )


class TestSplitImageMessageContent:
    """多模态 part 拆解：非法输入必须抛（不得静默丢图）。"""

    def test_splits_text_and_images(self):
        text, images = split_image_message_content([
            {"type": "text", "text": "看这张图"},
            {"type": "image_url", "image_url": {"url": "http://x/a.png"}},
            {"type": "image_url", "image_url": {"url": "http://x/b.png"}},
        ])
        assert text == "看这张图"
        assert images == ["http://x/a.png", "http://x/b.png"]

    def test_concatenates_multiple_text_parts(self):
        text, images = split_image_message_content([
            {"type": "text", "text": "a"},
            {"type": "text", "text": "b"},
        ])
        assert text == "ab"
        assert images == []

    def test_non_dict_part_raises(self):
        with pytest.raises(ValueError, match="invalid multimodal message part"):
            split_image_message_content(["not a dict"])

    def test_invalid_image_url_raises(self):
        with pytest.raises(ValueError, match="invalid image URL"):
            split_image_message_content([
                {"type": "image_url", "image_url": {"url": ""}},
            ])

    def test_non_string_image_url_raises(self):
        with pytest.raises(ValueError, match="invalid image URL"):
            split_image_message_content([
                {"type": "image_url", "image_url": {"url": 123}},
            ])

    def test_unsupported_part_type_raises(self):
        with pytest.raises(ValueError, match="unsupported multimodal message part"):
            split_image_message_content([{"type": "video_url", "url": "x"}])


class TestImageMessageContent:
    def test_builds_parts(self):
        parts = image_message_content("描述", ["http://x/a.png"])
        assert parts == [
            {"type": "text", "text": "描述"},
            {"type": "image_url", "image_url": {"url": "http://x/a.png"}},
        ]

    def test_empty_text_is_omitted(self):
        parts = image_message_content("", ["http://x/a.png"])
        assert parts == [
            {"type": "image_url", "image_url": {"url": "http://x/a.png"}},
        ]


class TestModelSupportsImages:
    """能力 gating：默认 fail-closed（不支持就是不支持）。"""

    def test_none_config_is_closed(self):
        """没有配置 → 不支持图片（绝不放行）。"""
        catalog = _StubCatalog(_info(supports_vision=True))
        assert model_supports_images(None, catalog) is False
        assert catalog.calls == [], "config=None 时不该查 catalog"

    def test_override_true_wins(self):
        catalog = _StubCatalog(_info(supports_vision=False))
        cfg = LLMConfig(
            api_key="k", provider="p", model="m", model_supports_vision=True,
        )
        assert model_supports_images(cfg, catalog) is True

    def test_override_false_wins(self):
        """显式声明不支持 → 不支持（即便 catalog 说支持）。"""
        catalog = _StubCatalog(_info(supports_vision=True))
        cfg = LLMConfig(
            api_key="k", provider="p", model="m", model_supports_vision=False,
        )
        assert model_supports_images(cfg, catalog) is False
        assert catalog.calls == [], "有 override 时不该查 catalog"

    def test_missing_provider_or_model_is_closed(self):
        catalog = _StubCatalog(_info(supports_vision=True))
        cfg = LLMConfig(api_key="k", provider="", model="")
        assert model_supports_images(cfg, catalog) is False

    def test_catalog_vision_supported(self):
        catalog = _StubCatalog(_info(supports_vision=True))
        cfg = LLMConfig(api_key="k", provider="p", model="m")
        assert model_supports_images(cfg, catalog) is True
        assert catalog.calls == [("p", "m")]

    def test_catalog_vision_unsupported(self):
        catalog = _StubCatalog(_info(supports_vision=False))
        cfg = LLMConfig(api_key="k", provider="p", model="m")
        assert model_supports_images(cfg, catalog) is False

    def test_fallback_source_is_closed(self):
        """catalog 只给出 fallback 兜底条目 → 视为未知 → 不支持。"""
        catalog = _StubCatalog(_info(supports_vision=True, source="fallback"))
        cfg = LLMConfig(api_key="k", provider="p", model="m")
        assert model_supports_images(cfg, catalog) is False


if __name__ == "__main__":  # pragma: no cover
    pytest.main([__file__, "-q"])

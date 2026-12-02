"""Fail-closed vision capability lookup for a resolved model."""

from __future__ import annotations

from typing import Any

from agentnodes.foundation.llm.config import LLMConfig
from agentnodes.foundation.llm.model_catalog import ModelCatalog


def image_message_content(text: str, images: list[str]) -> list[dict[str, Any]]:
    return (
        ([{"type": "text", "text": text}] if text else [])
        + [{"type": "image_url", "image_url": {"url": url}} for url in images]
    )


def split_image_message_content(parts: list[Any]) -> tuple[str, list[str]]:
    texts: list[str] = []
    images: list[str] = []
    for part in parts:
        if not isinstance(part, dict):
            raise ValueError("invalid multimodal message part")
        if part.get("type") == "text" and isinstance(part.get("text"), str):
            texts.append(part["text"])
        elif part.get("type") == "image_url" and isinstance(part.get("image_url"), dict):
            url = part["image_url"].get("url")
            if not isinstance(url, str) or not url:
                raise ValueError("invalid image URL")
            images.append(url)
        else:
            raise ValueError("unsupported multimodal message part")
    return "".join(texts), images


def model_supports_images(config: LLMConfig | None, catalog: ModelCatalog) -> bool:
    if config is None:
        return False
    override = config.model_supports_vision
    if override is not None:
        return override is True
    if not config.provider or not config.model:
        return False
    info = catalog.get_info(config.provider, config.model)
    return info.source != "fallback" and info.supports_vision

"""Validation for user-supplied chat image data URLs."""

from __future__ import annotations

import base64
import binascii

MAX_IMAGES = 4
MAX_IMAGE_BYTES = 5 * 1024 * 1024
MAX_TOTAL_IMAGE_BYTES = 20 * 1024 * 1024


class ImageValidationError(ValueError):
    """Image input is malformed, unsupported, or exceeds the size limit."""


def _matches_type(media_type: str, data: bytes) -> bool:
    if media_type == "image/png":
        return data.startswith(b"\x89PNG\r\n\x1a\n")
    if media_type == "image/jpeg":
        return data.startswith(b"\xff\xd8\xff")
    if media_type == "image/gif":
        return data.startswith((b"GIF87a", b"GIF89a"))
    if media_type == "image/webp":
        return data.startswith(b"RIFF") and data[8:12] == b"WEBP"
    return False


def validate_images(images: list[str]) -> list[str]:
    """Validate bounded data URLs without exposing their contents in errors."""
    if len(images) > MAX_IMAGES:
        raise ImageValidationError(f"每次最多上传 {MAX_IMAGES} 张图片。")
    total = 0
    for image in images:
        header, separator, encoded = image.partition(",")
        if not separator or not header.startswith("data:") or not header.endswith(";base64"):
            raise ImageValidationError("图片必须是 base64 data URL。")
        media_type = header[5:-7]
        if len(encoded) > ((MAX_IMAGE_BYTES + 2) // 3) * 4:
            raise ImageValidationError("单张图片不能超过 5 MiB。")
        try:
            content = base64.b64decode(encoded, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise ImageValidationError("图片 base64 编码无效。") from exc
        if len(content) > MAX_IMAGE_BYTES:
            raise ImageValidationError("单张图片不能超过 5 MiB。")
        total += len(content)
        if total > MAX_TOTAL_IMAGE_BYTES:
            raise ImageValidationError("图片总大小不能超过 20 MiB。")
        if not _matches_type(media_type, content):
            raise ImageValidationError("图片类型不支持或文件签名与类型不一致。")
    return images

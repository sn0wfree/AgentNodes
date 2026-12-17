"""PDF text extraction (optional dependency: PyMuPDF)."""

from __future__ import annotations

import json
import logging
from pathlib import Path

logger = logging.getLogger(__name__)


def _check_fitz() -> bool:
    try:
        import fitz  # noqa: F401
        return True
    except ImportError:
        return False


def read_document(
    path: str,
    max_pages: int = 50,
) -> str:
    """Extract text from a PDF document.

    Args:
        path: Path to the PDF file.
        max_pages: Maximum pages to extract (default 50).

    Returns:
        JSON string with extracted text.

    **错误优先级（批 C 修正）**：先校验**调用方给的东西**（path 是否存在、
    是否普通文件），再校验**环境**（PyMuPDF 是否可用）。

    原实现把 `_check_fitz()` 放在路径校验之前——在"环境缺依赖"的机器上，
    `read_document("/nonexistent.pdf")` 会返回"PyMuPDF not installed"，
    把"你的路径写错了"这个**真正可修的原因**掩盖掉。用户按提示装了
    PyMuPDF，错误就变成"not found"——多一轮无谓排查。
    """
    if not path or not path.strip():
        return json.dumps({
            "status": "error",
            "error": "path is required",
        }, ensure_ascii=False)

    # 先查"你给的路径对不对"——这类错误不经依赖就能判定。
    file_path = Path(path).expanduser()
    if not file_path.exists():
        return json.dumps({
            "status": "error",
            "error": f"file not found: {path}",
        }, ensure_ascii=False)
    if not file_path.is_file():
        return json.dumps({
            "status": "error",
            "error": f"not a regular file: {path}",
        }, ensure_ascii=False)

    if not _check_fitz():
        return json.dumps({
            "status": "error",
            "error": "PyMuPDF not installed. Install with: pip install PyMuPDF",
        }, ensure_ascii=False)

    file_path = file_path.resolve()
    if not file_path.exists():
        return json.dumps({
            "status": "error",
            "error": f"file not found: {path}",
        }, ensure_ascii=False)
    if not file_path.is_file():
        return json.dumps({
            "status": "error",
            "error": f"not a regular file: {path}",
        }, ensure_ascii=False)

    try:
        import fitz

        doc = fitz.open(str(file_path))
        total_pages = len(doc)
        pages_to_read = min(total_pages, max_pages)

        texts = []
        for i in range(pages_to_read):
            page = doc[i]
            text = page.get_text()
            if text.strip():
                texts.append(f"--- Page {i + 1} ---\n{text}")

        doc.close()

        full_text = "\n\n".join(texts)
        truncated = False
        # 截断到 50K 字符
        max_total = 50_000
        if len(full_text) > max_total:
            full_text = full_text[:max_total] + "\n... [truncated]"
            truncated = True

        return json.dumps({
            "status": "ok",
            "path": str(file_path),
            "total_pages": total_pages,
            "pages_read": pages_to_read,
            "text": full_text,
            "char_count": len(full_text),
            "truncated": truncated,
        }, ensure_ascii=False)

    except Exception as exc:  # noqa: BLE001  PDF 抽取任意失败（fitz 缺失、文件损坏、加密）作为 JSON 值返回给 LLM
        logger.warning("read_document failed for %r: %s", path, exc)
        return json.dumps({
            "status": "error",
            "error": f"PDF extraction failed: {exc}",
            "path": str(file_path),
        }, ensure_ascii=False)

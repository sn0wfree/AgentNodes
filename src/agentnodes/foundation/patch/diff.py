"""统一 diff 生成（L4 纯函数）：给变更集审阅用的展示文本。

不做 diff 语法解析——只产出 ``---/+++`` 头的 unified diff 文本（供前端与
审阅 API 展示）。**不是** patch 输入形态（Q8：只支持 ``*** Begin Patch``）。
"""
from __future__ import annotations

import difflib
from typing import Optional


def unified_diff(
    before: Optional[str],
    after: Optional[str],
    *,
    path: str,
    context_lines: int = 3,
) -> str:
    """``before → after`` 的 unified diff（空内容视为新增/删除整文件）。"""
    old = (before or "").splitlines(keepends=True)
    new = (after or "").splitlines(keepends=True)
    chunks = difflib.unified_diff(
        old,
        new,
        fromfile=f"a/{path}",
        tofile=f"b/{path}",
        n=max(0, int(context_lines)),
    )
    return "".join(chunks)

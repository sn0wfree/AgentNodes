"""装配期治理文档（AGENTS.md）加载器 —— 阶段 1：单文件显式路径。

职责边界（见 docs/design/agents-md-loader-upgrade-20261205.md）：

- 只从 settings 读路径与上限，不直接读环境变量；
- 只读一份 AGENTS.md，生成带稳定标记 / 源路径 / sha256 / 截断状态的治理块；
- 幂等去重：传入的 prompt 已含标记时原样返回；
- 失败降级：文件缺失 / 不可读 / 超限均不抛异常，告警一次后继续装配。

不解析条款、不选规则子集、不与 RSI ``task_signature`` 交互、不写文件。
ZCode 与本模块读取同一份文件，保持单一事实来源。
"""

from __future__ import annotations

import hashlib
import logging
from pathlib import Path
from typing import Any

from agentnodes.foundation.config.settings import EnvConfig

logger = logging.getLogger(__name__)

#: 治理块起始标记（幂等判据，测试与运行时共用）。
GOVERNANCE_MARKER = "<!-- agentnodes:governance:agents-md -->"
_END_MARKER = "<!-- /agentnodes:governance:agents-md -->"

_warned: set[str] = set()

__all__ = [
    "GOVERNANCE_MARKER",
    "apply_governance_block",
    "load_governance_block",
    "reset_warnings",
]


def reset_warnings() -> None:
    """清空告警去重集合（测试用）。"""
    _warned.clear()


def _warn_once(key: str, message: str, *args: Any) -> None:
    if key in _warned:
        return
    _warned.add(key)
    logger.warning(message, *args)


def _resolve_path(raw: str | None, workspace: Path | None) -> Path | None:
    text = (raw or "").strip()
    if not text:
        return None
    path = Path(text).expanduser()
    if path.is_absolute():
        return path
    base = workspace if workspace is not None else Path.cwd()
    return Path(base) / path


def load_governance_block(*, workspace: Path | None = None) -> str | None:
    """读取 AGENTS.md 并渲染治理块；未启用或失败时返回 ``None``。

    ``sha256`` 始终基于**原始文件字节**，截断只影响注入正文；这样 trace
    中的哈希仍能与磁盘文件逐字节核对。
    """
    # 字面量调用形态：tests/test_settings.py 的扫描器只认 `EnvConfig.current().get_*("NAME")`，
    # 用常量间接传名会逃过「死声明」门禁（R-011 的已知盲区）。
    raw = EnvConfig.current().get_str("AGENTNODES_GOVERNANCE_AGENTS_PATH")
    path = _resolve_path(raw, workspace)
    if path is None:
        return None

    try:
        if not path.is_file():
            _warn_once(
                f"missing:{path}",
                "[governance] AGENTS.md not found: %s (injection skipped)",
                path,
            )
            return None
        payload = path.read_bytes()
    except OSError as exc:
        _warn_once(
            f"unreadable:{path}",
            "[governance] cannot read AGENTS.md %s: %s (injection skipped)",
            path, exc,
        )
        return None

    max_bytes = EnvConfig.current().get_int("AGENTNODES_GOVERNANCE_MAX_BYTES")
    limit = int(max_bytes) if max_bytes is not None and max_bytes > 0 else None
    shown = payload
    truncated = False
    if limit is not None and len(payload) > limit:
        cut = payload[:limit]
        newline = cut.rfind(b"\n")
        if newline > 0:
            cut = cut[: newline + 1]
        shown = cut
        truncated = True
        _warn_once(
            f"truncated:{path}:{len(payload)}",
            "[governance] AGENTS.md %s exceeds %d bytes (%d actual); "
            "injecting marked prefix only",
            path, limit, len(payload),
        )

    try:
        text = shown.decode("utf-8")
    except UnicodeDecodeError:
        text = shown.decode("utf-8", errors="replace")
        _warn_once(
            f"decode:{path}",
            "[governance] AGENTS.md %s is not valid UTF-8; "
            "invalid bytes replaced",
            path,
        )
    # 统一注入换行：Windows 上 write_text 会把 \n 写成 \r\n，
    # 提示词正文不应随平台变化；哈希仍按原始字节计算。
    text = text.replace("\r\n", "\n").replace("\r", "\n")

    digest = hashlib.sha256(payload).hexdigest()
    if truncated:
        status = (
            f"status: TRUNCATED (injected {len(shown)}/{len(payload)} bytes)"
        )
    else:
        status = f"status: FULL ({len(payload)} bytes)"
    header = "\n".join((
        GOVERNANCE_MARKER,
        f"source: {path}",
        f"sha256: {digest}",
        status,
    ))
    return f"{header}\n{text.rstrip()}\n{_END_MARKER}"


def apply_governance_block(
    system_prompt: str | None, *, workspace: Path | None = None
) -> str | None:
    """把治理块追加到 system prompt 末尾；已含标记时原样返回。"""
    block = load_governance_block(workspace=workspace)
    if not block:
        return system_prompt
    if system_prompt and GOVERNANCE_MARKER in system_prompt:
        return system_prompt
    if system_prompt:
        return f"{system_prompt}\n\n{block}"
    return block

"""G8 · 上下文预算可见化（阶段 6 批④）.

把已经算好的三个数字压成一条**瞬态**预算提示，追加到每次 LLM 请求的
消息副本末尾（不改 ``messages`` 本体、不改缓存的系统提示）。

口径同源（不新算公式）：
    - window：``config.model_context_tokens``（用户覆盖 → catalog 回落）
    - used：最近一次真实请求的 ``prompt_tokens``（与 ``context_used`` 同语义）
    - threshold：``compact.core._resolve_threshold_tokens(...)``（自动压缩阈值，
      或 loop 显式 ``threshold_tokens`` 覆盖）——与压缩器同一函数，不复制公式。

开关：
    - ``AGENTNODES_CONTEXT_BUDGET_NOTICE``（默认关）：关时 ``with_budget_notice``
      原样返回**同一对象**（零拷贝）⇒ 请求逐字节不变。
    - ``AGENTNODES_CONTEXT_BUDGET_WARN_RATIO``（默认 0.85）：已用 ≥ 阈值 × 比例
      时首行加 ``WARNING:``。

为什么不塞系统提示：``ContextBuilder.build_system_prompt`` 在构造期缓存，
``build_initial_messages`` 每个 loop 只调一次 ⇒ 长回合里数字会冻结失真
（设计 §2.9 E5）。
"""

from __future__ import annotations

import threading
from typing import Any

from agentnodes.foundation.config.settings import EnvConfig
from agentnodes.kernel.agent.compact.core import _resolve_threshold_tokens

#: 预算块的起止标记（持久化断言用；消息幂等判定也认它）。
BUDGET_MARKER = "<!-- agentnodes:context-budget -->"
BUDGET_MARKER_END = "<!-- /agentnodes:context-budget -->"

_DEFAULT_WARN_RATIO = 0.85


# ── 开关与配置 ───────────────────────────────────────────────────────


def is_budget_notice_enabled() -> bool:
    """预算提示总开关（默认关；关 ⇒ 请求消息与今天逐字节相同）。"""
    return bool(
        EnvConfig.current().get_bool("AGENTNODES_CONTEXT_BUDGET_NOTICE", False)
    )


def get_warn_ratio() -> float:
    """阈值告警比例（默认 0.85；非法值回落默认）。"""
    raw = EnvConfig.current().get_float(
        "AGENTNODES_CONTEXT_BUDGET_WARN_RATIO", _DEFAULT_WARN_RATIO
    )
    try:
        ratio = float(raw) if raw is not None else _DEFAULT_WARN_RATIO
    except (TypeError, ValueError):
        return _DEFAULT_WARN_RATIO
    if ratio <= 0:
        return _DEFAULT_WARN_RATIO
    return ratio


# ── 同源口径 ─────────────────────────────────────────────────────────


def resolve_threshold_tokens(
    compact_config: Any,
    model_context_tokens: int | None,
    model_max_output_tokens: int | None,
    *,
    threshold_tokens: int | None = None,
    recent_turn_tokens: list[int] | None = None,
) -> int:
    """自动压缩阈值——**直接调用** ``compact.core._resolve_threshold_tokens``。

    显式 ``threshold_tokens``（loop 构造参数）优先，与 ``make_compactor``
    传给 ``compact_messages`` 的覆盖语义一致；否则走同源函数。
    """
    if threshold_tokens is not None:
        return int(threshold_tokens)
    if compact_config is None:
        from agentnodes.foundation.compact_config import CompactConfig

        compact_config = CompactConfig()
    return int(
        _resolve_threshold_tokens(
            compact_config,
            model_context_tokens,
            model_max_output_tokens,
            recent_turn_tokens=recent_turn_tokens,
        )
    )


def is_warning(used: int, threshold: int, warn_ratio: float | None = None) -> bool:
    """已用是否达到告警线（``used ≥ warn_ratio × threshold``）。"""
    ratio = get_warn_ratio() if warn_ratio is None else float(warn_ratio)
    if threshold <= 0:
        return False
    return used >= ratio * threshold


# ── 渲染 ─────────────────────────────────────────────────────────────


def render_budget_notice(
    *,
    window: int | None,
    used: int,
    threshold: int,
    warn_ratio: float | None = None,
) -> str:
    """渲染预算块文本（``used`` > 0 才应调用）。

    ``remaining = threshold - used``；百分比以 window 为分母（window 未知时 0）。
    ``used ≥ warn_ratio × threshold`` ⇒ 首行以 ``WARNING:`` 开头。
    """
    used_i = int(used)
    threshold_i = int(threshold)
    window_i = int(window) if window else 0
    remaining = threshold_i - used_i
    if window_i > 0:
        rem_pct = remaining / window_i * 100.0
        threshold_pct = threshold_i / window_i * 100.0
        window_label = str(window_i)
    else:
        rem_pct = 0.0
        threshold_pct = 0.0
        window_label = "unknown"

    lines: list[str] = []
    if is_warning(used_i, threshold_i, warn_ratio):
        used_pct = (used_i / threshold_i * 100.0) if threshold_i > 0 else 0.0
        lines.append(
            f"WARNING: context budget used {used_i} ({used_pct:.1f}% of "
            f"auto-compact threshold {threshold_i}; remaining {remaining} tokens)"
        )
    lines.append(BUDGET_MARKER)
    lines.append(
        f"window: {window_label} · used: {used_i} · "
        f"remaining: {remaining} ({rem_pct:.1f}%)"
    )
    lines.append(
        f"auto-compact at: {threshold_i} ({threshold_pct:.1f}%) — "
        f"距触发还剩 {remaining} tokens"
    )
    lines.append(BUDGET_MARKER_END)
    return "\n".join(lines)


# ── 瞬态注入（幂等 + 零拷贝关闭）─────────────────────────────────────


def _message_has_marker(message: Any) -> bool:
    if not isinstance(message, dict):
        return False
    content = message.get("content")
    if isinstance(content, str):
        return BUDGET_MARKER in content
    if isinstance(content, list):
        return any(
            isinstance(part, dict)
            and isinstance(part.get("text"), str)
            and BUDGET_MARKER in part["text"]
            for part in content
        )
    return False


def has_budget_notice(messages: list[dict[str, Any]]) -> bool:
    """消息列表里是否已经带预算块（幂等判定）。"""
    return any(_message_has_marker(m) for m in messages or [])


def with_budget_notice(
    messages: list[dict[str, Any]],
    *,
    used: int = 0,
    window: int | None = None,
    threshold: int | None = None,
    warn_ratio: float | None = None,
    enabled: bool | None = None,
) -> list[dict[str, Any]]:
    """返回「附加了瞬态预算消息」的请求副本。

    以下任一条件成立时返回**同一对象**（``messages_for_call is messages``）：
    开关关 / ``used <= 0``（provider 无 usage，不显示误导值）/ 无阈值 /
    已带预算标记（幂等）。成功注入时返回新列表（末尾一条 user 预算消息），
    不修改入参列表与其中的消息 dict。
    """
    if enabled is None:
        enabled = is_budget_notice_enabled()
    if not enabled:
        return messages
    try:
        used_i = int(used or 0)
    except (TypeError, ValueError):
        used_i = 0
    if used_i <= 0:
        return messages
    if threshold is None:
        return messages
    if has_budget_notice(messages):
        return messages
    content = render_budget_notice(
        window=window, used=used_i, threshold=threshold, warn_ratio=warn_ratio
    )
    return [*messages, {"role": "user", "content": content}]


# ── 会话快照（供第 22 个 budget 工具按需自查）────────────────────────
#
# 不改动 ToolContext（批③ 文件面），用进程内按 session_id 键控的快照：
# AgentLoop 在每次响应后刷新，budget 工具按 ctx.session_id 读取。

_snapshot_lock = threading.Lock()
_snapshots: dict[str, dict[str, Any]] = {}


def record_budget_snapshot(
    session_id: str | None,
    *,
    window: int | None,
    used: int,
    threshold: int,
) -> None:
    """记录某会话最近一次预算快照（``used == 0`` 表示尚无有效用量）。"""
    try:
        used_i = int(used or 0)
    except (TypeError, ValueError):
        used_i = 0
    with _snapshot_lock:
        _snapshots[str(session_id or "")] = {
            "window": window,
            "used": used_i,
            "threshold": int(threshold),
        }


def get_budget_snapshot(session_id: str | None = None) -> dict[str, Any] | None:
    """取某会话最近一次预算快照（副本；无则 None）。"""
    with _snapshot_lock:
        snap = _snapshots.get(str(session_id or ""))
        return dict(snap) if snap is not None else None


def clear_budget_snapshot(session_id: str | None = None) -> None:
    """清除某会话快照（测试/新回合开始用）。"""
    with _snapshot_lock:
        _snapshots.pop(str(session_id or ""), None)


def clear_all_budget_snapshots() -> None:
    """清空全部会话快照（测试用）。"""
    with _snapshot_lock:
        _snapshots.clear()


__all__ = [
    "BUDGET_MARKER",
    "BUDGET_MARKER_END",
    "clear_all_budget_snapshots",
    "clear_budget_snapshot",
    "get_budget_snapshot",
    "get_warn_ratio",
    "has_budget_notice",
    "is_budget_notice_enabled",
    "is_warning",
    "record_budget_snapshot",
    "render_budget_notice",
    "resolve_threshold_tokens",
    "with_budget_notice",
]

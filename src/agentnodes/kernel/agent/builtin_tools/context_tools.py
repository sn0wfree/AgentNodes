"""上下文预算自查工具（阶段 6 批④ · G8 第 22 个工具）.

单一事实源：数字来自 ``kernel.agent.context.budget_notice`` 的记录与渲染，
阈值与压缩器同源（``compact.core._resolve_threshold_tokens``）。
"""

from __future__ import annotations

from agentnodes.kernel.agent.builtin_tools.utils import tool_ok
from agentnodes.kernel.agent.context import budget_notice
from agentnodes.kernel.agent.tools.core import BaseTool, ToolContext


class BudgetTool(BaseTool):
    """自查当前上下文预算：窗口、已用、自动压缩阈值与剩余（只读）。

    # ── 工具说明书 ──────────────────────────────────────────────
    # 版本: 1.0.0
    # 变更: v1.0.0 新增（阶段 6 批④ · G8 破例新增第 22 个工具）
    #
    # ## 用途
    # 在当前回合内随时查询上下文预算：模型窗口、已用（上一次真实请求的
    # prompt tokens）、自动压缩阈值、剩余 tokens、是否已达告警线，以及与
    # 请求末尾预算提示同源渲染的文本块。每次 LLM 请求末尾也会自动附带
    # 预算提示（受 AGENTNODES_CONTEXT_BUDGET_NOTICE 开关控制），本工具用于
    # 按需主动确认。
    #
    # ## 参数
    # 无参数（不需要传任何字段）。
    #
    # ## 示例
    # {}
    #
    # ## 边界
    # 只读工具，不修改任何状态；数字来自最近一次 provider 返回的 usage，
    # 本回合尚无真实用量时 available=false（不返回估算的误导值）。
    # 阈值与自动压缩器同源（_resolve_threshold_tokens），不复制公式。
    #
    # ## 错误处理范式
    # - 本回合尚无 provider usage → 返回 status=ok, available=false 及原因
    # - 参数全部可省略；本工具始终可安全重复调用
    #
    # ## 相关工具
    # tool_help: 查看本工具说明书原文
    # ─────────────────────────────────────────────────────────────
    """

    name = "budget"
    category = "agent"
    description = (
        "自查当前上下文预算：窗口 / 已用（上一次真实请求的 prompt tokens）/ "
        "自动压缩阈值 / 剩余。只读，无参数；每轮预算提示之外可按需主动查询。"
    )
    parameters = {
        "type": "object",
        "properties": {},
        "additionalProperties": False,
    }
    repeatable = True

    def execute(self, ctx: ToolContext | None = None) -> str:
        session_id = getattr(ctx, "session_id", None)
        snapshot = budget_notice.get_budget_snapshot(session_id)
        if snapshot is None or int(snapshot.get("used") or 0) <= 0:
            return tool_ok(
                {
                    "available": False,
                    "reason": "no provider usage recorded yet for this session",
                }
            )
        used = int(snapshot["used"])
        window = snapshot.get("window")
        threshold = int(snapshot["threshold"])
        notice = budget_notice.render_budget_notice(
            window=window, used=used, threshold=threshold
        )
        return tool_ok(
            {
                "available": True,
                "window": window,
                "used": used,
                "threshold": threshold,
                "remaining": threshold - used,
                "warn": budget_notice.is_warning(used, threshold),
                "notice": notice,
            }
        )


__all__ = ["BudgetTool"]

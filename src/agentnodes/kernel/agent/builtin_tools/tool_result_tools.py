"""读取本会话落盘的超大工具结果（只读；``read_tool_result``）.

分段摘要/截断会把本次处理拿到的工具结果文本落盘到
``<数据目录>/tool-results/<会话>/``；本工具按会话落盘目录内的相对路径
按需读回，单次最多返回约 4000 字符。只读工具，不修改任何状态。
"""

from __future__ import annotations

from agentnodes.kernel.agent.builtin_tools.utils import err_actionable, tool_ok
from agentnodes.kernel.agent.compact.overflow import (
    resolve_session_tool_result_path,
)
from agentnodes.kernel.agent.tools.core import BaseTool, ToolContext

#: 单次 read_tool_result 返回的字符上限（超出截断并标记 truncated）。
READ_TOOL_RESULT_MAX_CHARS = 4_000


class ReadToolResultTool(BaseTool):
    """读取本会话落盘的超大工具结果文件（只读，单次最多约 4000 字符）。

    # ── 工具说明书 ──────────────────────────────────────────────
    # 版本: 1.0.0
    # 变更: v1.0.0 新增（超大工具结果落盘读回，第 23 个内置工具）
    #
    # ## 用途
    # 读取本会话在上下文压缩时落盘到 <数据目录>/tool-results/<会话>/ 的工具
    # 结果文件。只能访问本会话的落盘目录，用于按需取回被摘要/截断的工具结果。
    #
    # ## 参数
    # - path: 本会话落盘目录内的相对路径（通常是落盘说明里给出的文件名）(必填)
    #
    # ## 示例
    # {"path": "call_abc123-0123456789abcdef.txt"}
    #
    # ## 边界
    # 只读工具；只接受本会话落盘目录内的相对路径，拒绝绝对路径、..、UNC、
    # 盘符与 ~；单次最多返回约 4000 字符（超出截断并标记 truncated）。
    # 落盘文件是当时处理拿到的文本，可能本身已是上游截断/摘要后的副本。
    #
    # ## 错误处理范式
    # - 缺 path / 路径越界 → error + fix 提示使用落盘说明里的相对路径
    # - 文件不存在（未落盘、已过期清理或写错）→ error + fix 核对落盘说明
    # - 所有失败均可安全重试（文件未过期时）
    #
    # ## 相关工具
    # tool_help: 查看本工具说明书原文
    # ─────────────────────────────────────────────────────────────
    """

    name = "read_tool_result"
    category = "文件"
    description = (
        "读取本会话落盘的超大工具结果文件（只读）。只接受本会话落盘目录内的"
        "相对路径；单次最多返回约 4000 字符。"
    )
    parameters = {
        "type": "object",
        "properties": {
            "path": {
                "type": "string",
                "description": "本会话落盘目录内的相对路径（落盘说明里的文件名）",
            }
        },
        "required": ["path"],
        "additionalProperties": False,
    }
    repeatable = True
    path_params = ("path",)

    def execute(self, ctx: ToolContext | None = None, path: str = "") -> str:
        session_id = getattr(ctx, "session_id", None)
        if not session_id:
            return err_actionable(
                "missing session context",
                fix="AgentLoop 注入 session_id；直接调用时传 ctx=ToolContext(session_id=...)",
                tool="read_tool_result",
            )
        if not isinstance(path, str) or not path.strip():
            return err_actionable(
                "missing or invalid 'path'",
                received=path,
                expected="a relative path inside this session's tool-results directory",
                fix="pass path='<file name from the truncation/summary note>'",
                tool="read_tool_result",
            )
        try:
            resolved = resolve_session_tool_result_path(session_id, path)
        except ValueError as exc:
            return err_actionable(
                f"path rejected: {exc}",
                received=path,
                expected="a relative path inside this session's tool-results directory",
                fix=(
                    "use the file name from the truncation/summary note; "
                    "absolute paths, '..', UNC, drive letters and '~' are rejected"
                ),
                tool="read_tool_result",
            )
        if not resolved.exists():
            return err_actionable(
                f"tool result file not found: {path}",
                received=path,
                fix=(
                    "check the relative path in the truncation/summary note; "
                    "spilled files expire after the retention period (default 7 days)"
                ),
                tool="read_tool_result",
            )
        if not resolved.is_file():
            return err_actionable(
                f"not a regular file: {path}",
                received=path,
                fix="pass the file name from the truncation/summary note",
                tool="read_tool_result",
            )
        try:
            with resolved.open("r", encoding="utf-8", errors="strict") as fh:
                data = fh.read(READ_TOOL_RESULT_MAX_CHARS + 1)
        except UnicodeDecodeError:
            return err_actionable(
                f"tool result file is not valid UTF-8: {path}",
                received=path,
                fix="this file is not a readable spilled tool result",
                tool="read_tool_result",
            )
        except OSError as exc:
            return err_actionable(
                f"read failed: {exc}",
                received=path,
                fix="check file permissions",
                tool="read_tool_result",
            )
        truncated = len(data) > READ_TOOL_RESULT_MAX_CHARS
        content = data[:READ_TOOL_RESULT_MAX_CHARS]
        return tool_ok(
            {
                "path": path,
                "content": content,
                "chars": len(content),
                "truncated": truncated,
                "max_chars": READ_TOOL_RESULT_MAX_CHARS,
                "file_bytes": resolved.stat().st_size,
            }
        )


__all__ = ["READ_TOOL_RESULT_MAX_CHARS", "ReadToolResultTool"]

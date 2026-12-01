"""grep 工具：工作区内容搜索（M3-A，2026-12-01）。

纯 Python 实现（os.walk + 行级 regex）——不依赖 ripgrep/git；
跳过 .git/.agentnodes/node_modules/__pycache__ 与二进制文件；
只读工具（effects 无 fs/net），进 plan 只读集与 evaluator R0。
"""
from __future__ import annotations

import logging
import re

from agentnodes.kernel.agent.builtin_tools.utils import err_actionable, tool_ok
from agentnodes.kernel.agent.tools.core import BaseTool, ToolContext

logger = logging.getLogger(__name__)

#: 跳过的目录名（构建产物 / VCS / 凭据区）。
_SKIP_DIRS = {".git", ".agentnodes", "node_modules", "__pycache__", ".venv"}
#: 行输出最大长度（超出截断，防超大 minified 行撑爆上下文）。
_LINE_CLIP = 240


class GrepTool(BaseTool):
    """工作区内容搜索（正则，行级结果，只读）。

    # ── 工具说明书 ──────────────────────────────
    # 版本: 1.0.0 (M3-A)
    #
    # ## 用途
    # 在工作区文件内容里搜正则（类 grep）。定位代码/配置先 grep 再 read，
    # 避免逐文件翻页。跳过 .git/.agentnodes/node_modules/__pycache__ 与
    # 二进制文件；UTF-8（errors=replace）。
    #
    # ## 参数
    # - pattern: Python 正则 (必填)
    # - path: 搜索起始目录, 相对 workspace (默认 '.')
    # - glob: 文件名过滤 (可选, 如 '*.py'——匹配文件名而非路径)
    # - max_results: 结果上限 1..200 (默认 50, 达到即停并标记 truncated)
    # - case_sensitive: 默认 false (忽略大小写)
    #
    # ## 示例
    # {"pattern": "PARAMS\\s*=", "glob": "*.py"}
    #
    # ## 边界
    # 只读; 仅 workspace 内; 结果按文件名排序、每文件按行号升序;
    # 达上限标记 truncated=true——收窄 pattern/path/glob 再搜。
    #
    # ## 相关工具
    # read_file (读命中文件); list_files (按名浏览)
    # ─────────────────────────────────────────────
    """

    name = "grep"
    description = (
        "工作区内容搜索 (正则, 行级结果, 只读): pattern 必填, "
        "可按目录/文件名 glob 过滤, 默认忽略大小写, 上限 50 条。"
    )
    repeatable = True
    category = "文件"

    def _validate(
        self, pattern: str, path: str, max_results: int, case_sensitive: bool
    ):
        """参数校验；返回 (regex, root, max_results) 或 err_actionable 字符串。"""
        if not isinstance(pattern, str) or not pattern:
            return err_actionable(
                "missing or invalid 'pattern'",
                received=type(pattern).__name__,
                expected="a Python regex string, e.g. 'PARAMS\\s*='",
                tool="grep",
            )
        try:
            flags = 0 if case_sensitive else re.IGNORECASE
            rx = re.compile(pattern, flags)
        except re.error as exc:
            return err_actionable(
                f"invalid regex: {exc}",
                received=pattern,
                fix="check the pattern (unbalanced bracket/quantifier)",
                tool="grep",
            )
        root = (self._ws / (path or ".")).resolve()
        if not root.exists() or not root.is_dir():
            return err_actionable(
                f"path not found or not a directory: {path or '.'}",
                received=path,
                fix="use list_files to confirm the directory exists",
                tool="grep",
            )
        return rx, root, max(1, min(int(max_results), 200))

    @staticmethod
    def _glob_regex(glob: str):
        return re.compile(
            "^" + re.escape(glob).replace(r"\*", ".*").replace(r"\?", ".") + "$"
        )

    def execute(
        self,
        ctx: ToolContext,
        pattern: str,
        path: str = ".",
        glob: str | None = None,
        max_results: int = 50,
        case_sensitive: bool = False,
    ) -> str:
        if ctx.workspace is None:
            return err_actionable(
                "missing workspace context",
                fix="AgentLoop 注入 workspace; 直接调用时传 ctx",
                tool="grep",
            )
        self._ws = ctx.workspace
        checked = self._validate(pattern, path, max_results, case_sensitive)
        if isinstance(checked, str):
            return checked
        rx, root, cap = checked
        glob_rx = self._glob_regex(glob) if glob else None

        results: list[dict] = []
        truncated = False
        files_scanned = 0
        for f in sorted(root.rglob("*")):
            if truncated:
                break
            if not f.is_file():
                continue
            rel_parts = f.relative_to(root).parts
            if any(part in _SKIP_DIRS for part in rel_parts[:-1]) or (
                f.name in _SKIP_DIRS
            ):
                continue
            if glob_rx is not None and not glob_rx.match(f.name):
                continue
            try:
                head = f.open("rb").read(4096)
            except OSError:
                continue
            if b"\0" in head:
                continue  # binary
            files_scanned += 1
            try:
                text = f.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            for line_no, line in enumerate(
                text.splitlines(), start=1
            ):
                if rx.search(line):
                    results.append({
                        "file": str(f.relative_to(self._ws)),
                        "line": line_no,
                        "text": line[:_LINE_CLIP],
                    })
                    if len(results) >= cap:
                        truncated = True
                        break

        return tool_ok({
            "pattern": pattern,
            "matches": results,
            "count": len(results),
            "truncated": truncated,
            "files_scanned": files_scanned,
        })

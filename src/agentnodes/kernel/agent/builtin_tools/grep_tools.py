"""grep 工具：工作区内容搜索（M3-A，2026-12-01）。

纯 Python 实现（os.walk + 行级 regex）——不依赖 ripgrep/git；
跳过 .git/.agentnodes/node_modules/__pycache__ 与二进制文件；
搜索根和候选文件均限定在 workspace；候选文件还要通过 read 权限判定；
只读工具（effects 无 fs/net），进 plan 只读集与 evaluator R0。
"""
from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import TYPE_CHECKING, Any

from agentnodes.kernel.agent.builtin_tools.utils import err_actionable, tool_ok
from agentnodes.kernel.agent.tools.core import BaseTool, ToolContext

if TYPE_CHECKING:
    from agentnodes.kernel.permission.evaluator import PermissionEvaluator
    from agentnodes.kernel.permission.schema import PermissionAction

logger = logging.getLogger(__name__)

#: 跳过的目录名（构建产物 / VCS / 凭据区）。
_SKIP_DIRS = {".git", ".agentnodes", "node_modules", "__pycache__", ".venv"}
#: 行输出最大长度（超出截断，防超大 minified 行撑爆上下文）。
_LINE_CLIP = 240


def _contained_file(
    path: Path, workspace_root: Path,
) -> tuple[Path | None, bool]:
    try:
        resolved = path.resolve()
    except (OSError, RuntimeError):
        return None, False
    try:
        relative = resolved.relative_to(workspace_root)
    except ValueError:
        return None, True
    if not resolved.is_file():
        return None, False
    return relative, False


def _matches_file_filter(
    relative: Path, candidate: Path, glob_rx: re.Pattern[str] | None,
) -> bool:
    if any(part in _SKIP_DIRS for part in relative.parts[:-1]):
        return False
    if relative.name in _SKIP_DIRS:
        return False
    return glob_rx is None or bool(glob_rx.match(candidate.name))


def _grep_owner(ctx: Any) -> str:
    """P1-20：grep 判定的用户属主（无 session_id / 查询失败返回 ""）。"""
    session_id = getattr(ctx, "session_id", None)
    if not session_id:
        return ""
    try:
        from agentnodes.kernel.session.db import get_session_owner

        return get_session_owner(str(session_id))
    except Exception:  # noqa: BLE001 — 属主查询失败按匿名作用域（仅全局规则生效）
        return ""


def _read_permission_action(
    relative: Path,
    default_evaluator: PermissionEvaluator,
    evaluator: PermissionEvaluator | None,
    owner: str = "",
) -> PermissionAction:
    from agentnodes.kernel.permission.schema import PermissionAction

    args = {"path": relative.as_posix()}
    decision = default_evaluator.evaluate("read", args, owner=owner)
    if decision.action != PermissionAction.ALLOW:
        return decision.action
    if evaluator is None:
        return PermissionAction.ALLOW
    return evaluator.evaluate("read", args, owner=owner).action


def _read_text_candidate(path: Path) -> str | None:
    """读文本候选；二进制或读失败返回 None。"""
    try:
        with path.open("rb") as fh:
            if b"\0" in fh.read(4096):
                return None
    except OSError:
        return None
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def _find_line_matches(
    relative: Path, text: str, rx: re.Pattern[str], limit: int,
) -> list[dict]:
    matches: list[dict] = []
    for line_no, line in enumerate(text.splitlines(), start=1):
        if rx.search(line):
            matches.append({
                "file": str(relative),
                "line": line_no,
                "text": line[:_LINE_CLIP],
            })
            if len(matches) >= limit:
                break
    return matches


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
    # 只读; 搜索根/文件仅限 workspace 且受 read 权限约束;
    # 被拒绝的文件计入 files_skipped; 结果按文件名排序、每文件按行号升序;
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
    path_params = ("path",)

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
        from agentnodes.kernel.agent.sandbox import PathValidationError, PathWhitelist

        wl = PathWhitelist(
            workspace=self._ws,
            write_roots=getattr(self, "_write_roots", None),
            read_roots=getattr(self, "_read_roots", None),
        )
        try:
            root = wl.resolve_read(path or ".")
        except PathValidationError as exc:
            return err_actionable(
                f"search path must stay within the workspace: {exc}",
                received=path,
                fix="use a workspace-relative directory inside allowed read roots",
                tool="grep",
            )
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
        self._write_roots = getattr(ctx, "write_roots", None)
        self._read_roots = getattr(ctx, "read_roots", None)
        checked = self._validate(pattern, path, max_results, case_sensitive)
        if isinstance(checked, str):
            return checked
        rx, root, cap = checked
        glob_rx = self._glob_regex(glob) if glob else None
        from agentnodes.kernel.permission.evaluator import (
            PermissionEvaluator,
            credential_path_denied,
        )
        from agentnodes.kernel.permission.schema import PermissionAction

        default_evaluator = PermissionEvaluator()
        evaluator = ctx.permission_evaluator

        results: list[dict] = []
        truncated = False
        files_scanned = 0
        files_skipped = 0
        workspace_root = self._ws.resolve()
        for f in sorted(root.rglob("*")):
            relative, outside_workspace = _contained_file(f, workspace_root)
            if relative is None:
                files_skipped += int(outside_workspace)
                continue
            if not _matches_file_filter(relative, f, glob_rx):
                continue
            if credential_path_denied(relative.as_posix()):
                files_skipped += 1
                continue
            action = _read_permission_action(
                relative, default_evaluator, evaluator,
                owner=_grep_owner(ctx),
            )
            if action == PermissionAction.DENY:
                files_skipped += 1
                continue
            if action == PermissionAction.ASK:
                return err_actionable(
                    "search includes a file requiring user approval",
                    fix="search an approved workspace path or use read after approval",
                    tool="grep",
                )
            text = _read_text_candidate(workspace_root / relative)
            if text is None:
                continue
            files_scanned += 1
            results.extend(_find_line_matches(
                relative, text, rx, cap - len(results),
            ))
            if len(results) >= cap:
                truncated = True
                break

        return tool_ok({
            "pattern": pattern,
            "matches": results,
            "count": len(results),
            "truncated": truncated,
            "files_scanned": files_scanned,
            "files_skipped": files_skipped,
        })

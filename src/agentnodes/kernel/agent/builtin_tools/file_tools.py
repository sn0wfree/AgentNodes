"""文件工具: read_file / list_files / write_file / edit_file（沙箱 + AST 守卫）。

M3-A（2026-12-01）：read 带行号+大小上限、list 递归+上限、write 原子写+
写前备份、新增 edit_file 精确编辑工具。
"""

from __future__ import annotations

import logging
import uuid
from pathlib import Path

from agentnodes.foundation.utils.io_utils import atomic_write_text
from agentnodes.kernel.agent.builtin_tools import edit_backups
from agentnodes.kernel.agent.builtin_tools.utils import err_actionable, tool_ok
from agentnodes.kernel.agent.sandbox import (
    PathValidationError,
    PathWhitelist,
    validate_python_source,
)
from agentnodes.kernel.agent.tools.core import (
    EFFECT_FS,
    BaseTool,
    ToolContext,
)

logger = logging.getLogger(__name__)

#: M3-A：单次 read 的最大字符量（超过即拒，提示分片）。
MAX_READ_CHARS = 256_000
#: M3-A：list 单次返回的最大条目数（超出截断并标记）。
MAX_LIST_ENTRIES = 200
#: M3-B：file_edit 事件里 old/new 内容各上限（超出截断，防 SSE 膨胀）。
MAX_DIFF_CHARS = 64_000
#: M3-A：write/edit 写前备份目录（工作区内、.agentnodes hard-deny 区）。
EDIT_BACKUP_DIR = ".agentnodes/edit-backups"


def _backup_existing(
    workspace: Path, resolved: Path, *, after_content: str | None = None
) -> tuple[str, str | None] | None:
    """M3-C1：**staged** 备份原文（不更新 index、不裁剪——C1 两段式阶段一）。

    返回 ``(version_id, 原文内容)``；目标不存在时返回 ``None``。
    调用方在目标写成功后必须 ``edit_backups.confirm_version(...)``（成功点：
    纳入 index + 裁剪）；目标写失败时 ``edit_backups.discard_staged(...)``
    丢弃 staged（无幻影版本、旧历史不被裁剪）。

    备份是**工具内部系统行为**：`.agentnodes/**` 在工具 hard-deny 区
    （防 LLM 通过工具读写凭据），本函数由 write/edit 在服务端调用，
    不经 PathWhitelist，属受控内部写。
    """
    if not resolved.exists():
        return None
    try:
        content = resolved.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise OSError(f"cannot back up non-UTF-8 file: {resolved}") from exc
    rel = resolved.relative_to(workspace).as_posix()
    meta = edit_backups.stage_backup(
        workspace,
        rel,
        content,
        after_hash=(
            edit_backups.sha1_text(after_content)
            if after_content is not None else None
        ),
    )
    return meta["version_id"], content


def _emit_file_edit(
    ctx: ToolContext,
    file_path: str,
    old_content: str,
    new_content: str,
) -> None:
    """M3-B：emit ``file_edit`` 事件（断头管线接通——前端 FileEditBlock 早已就绪）。

    载荷与前端 ``FileEditPart``（webui/frontend/src/stores/chat.ts:47-52）
    严格同形；走既有 ``ctx.emit_event`` 通道（事件名直进 event_bus →
    投影 → SSE → 前端）。**best-effort**：事件失败不影响工具成功。

    大内容护栏：old/new 各限 ``MAX_DIFF_CHARS``，超出截断并置
    ``truncated``——避免整文件进 SSE 与 event_log。
    """
    emit = getattr(ctx, "emit_event", None)
    if emit is None:
        return

    def _clip(text: str) -> tuple[str, bool]:
        if len(text) <= MAX_DIFF_CHARS:
            return text, False
        return text[:MAX_DIFF_CHARS], True

    old_clipped, old_trunc = _clip(old_content)
    new_clipped, new_trunc = _clip(new_content)
    payload = {
        "id": f"file_edit_{uuid.uuid4().hex[:12]}",
        "type": "file_edit",
        "file_path": file_path,
        "old_content": old_clipped,
        "new_content": new_clipped,
        # 投影需要父 assistant message（_ensure_assistant_message 读
        # data["message_id"]）——ctx.message_id 由 AgentLoop 注入。
        "message_id": getattr(ctx, "message_id", "") or "",
    }
    if old_trunc or new_trunc:
        payload["truncated"] = True
    try:
        emit("file_edit", payload)
    except Exception:  # noqa: BLE001 — file_edit 事件发射失败只 warning：文件已改好，事件是旁路观测，不影响工具成功
        logger.warning("file_edit emit failed for %s", file_path, exc_info=True)


def _write_atomic(resolved: Path, content: str) -> None:
    """M3-A：原子写入（temp + os.replace，复用 foundation 实现）。"""
    atomic_write_text(resolved, content, mode=0o644)


def _confirm_and_backup_path(
    workspace: Path, resolved: Path, staged: tuple[str, str] | None, tool: str
) -> tuple[str | None, str | None]:
    """M3-C1 两段式阶段三：confirm staged 版本，返回 (backup_path, partial_err)。

    成功 → (内容路径, None)；confirm 失败 → (None, 部分成功错误——目标已
    写入，如实返回；staged 保留供诊断)。
    """
    if staged is None:
        return None, None
    rel = resolved.relative_to(workspace).as_posix()
    try:
        edit_backups.confirm_version(workspace, rel, staged[0])
        return str(edit_backups._content_path(workspace, rel, staged[0])), None
    except OSError as exc:
        return None, err_actionable(
            f"file written but version recording failed: {exc}",
            fix="写入已生效；版本链或清理可能未完成（备份保留在 "
                ".agentnodes/edit-backups，请检查后再操作）",
            tool=tool,
            extra={"staged_version": staged[0]},
        )


def _discard_staged_on_failure(
    workspace: Path, resolved: Path, staged: tuple[str, str] | None
) -> None:
    """目标写失败时丢弃 staged（目标未变，无幻影版本）。"""
    if staged is not None:
        edit_backups.discard_staged(
            workspace,
            resolved.relative_to(workspace).as_posix(),
            staged[0],
        )




# ── 1. ReadFileTool ─────────────────────────────────────────────────


class ReadFileTool(BaseTool):
    """读取工作区文件内容（只读，可限制行数）。

    # ── 工具说明书 ──────────────────────────────
    # 版本: 1.1.0
    # 变更: v1.1.0 迁移 v2 (显式签名 + ToolContext; schema 自动派生)
    #
    # ## 用途
    # 读取工作区内文件内容, 支持 limit/offset 分片。路径相对 workspace,
    # 必须位于允许的读取根目录 (strategies/templates/memory/logs/data/docs/.)。
    #
    # ## 参数
    # - path: 相对 workspace 的文件路径 (必填)
    # - limit: 返回的最大行数 (可选)
    # - offset: 起始行偏移, 0 起 (可选)
    #
    # ## 示例
    # {"path": "strategies/momentum_20d/strategy.py"}
    #
    # ## 边界
    # 只读工具; 白名单外路径/绝对路径/.. 会被拒绝; 二进制/非 UTF-8 文件报错。
    #
    # ## 错误处理范式
    # - 缺 path → error + expected 示例
    # - 白名单外 → error + fix 提示允许根目录
    # - 文件不存在/是目录 → error + fix 用 list_files 确认
    # - 非 UTF-8 → 提示用 read_document 或跳过
    # - 所有失败均可安全重试
    #
    # ## 相关工具
    # list_files: 浏览目录; write_file: 写入
    # ─────────────────────────────────────────────
    """

    name = "read"
    description = (
        "读取工作区内文件内容 (行数限制可选); 路径相对 workspace, "
        "限允许根目录 (strategies/templates/memory/logs/data/docs/.)。"
    )
    repeatable = True
    category = "文件"

    def execute(
        self,
        ctx: ToolContext,
        path: str,
        limit: int | None = None,
        offset: int = 0,
    ) -> str:
        if ctx.workspace is None:
            return err_actionable(
                "missing workspace context",
                fix="AgentLoop 注入 workspace; 直接调用时传 ctx",
                tool="read",
            )
        workspace = ctx.workspace

        if not isinstance(path, str) or not path:
            return err_actionable(
                "missing or invalid 'path'",
                received=path,
                expected="non-empty string path relative to workspace, e.g. 'strategies/momentum_20d/strategy.py'",
                fix="pass path='strategies/<name>/strategy.py' or 'templates/strategy.py'",
                tool="read",
            )

        # v2: ctx roots override the default white-list roots
        # (study scenario: agents may write/read under study/<id>/)
        wl = PathWhitelist(
            workspace=workspace,
            write_roots=ctx.write_roots,
            read_roots=ctx.read_roots,
        )
        try:
            resolved = wl.resolve_read(path)
        except PathValidationError as exc:
            return err_actionable(
                str(exc),
                received=path,
                expected="a relative path inside the workspace",
                fix="use a workspace-relative path (e.g. 'docs/notes.md'); "
                    "absolute paths and '..' escapes are rejected",
                tool="read",
            )

        if not resolved.exists():
            return err_actionable(
                f"file not found: {path}",
                received=path,
                fix="verify the path exists with list_files(workspace=..., path='<dir>')",
                tool="read",
                extra={"resolved_path": str(resolved)},
            )
        if not resolved.is_file():
            return err_actionable(
                f"not a regular file: {path}",
                received=path,
                fix="use list_files to list a directory, read_file on a file",
                tool="read",
                extra={"resolved_path": str(resolved)},
            )

        # M3-A：先 stat 拒超限（不再整文件读入后才发现过大）。
        size = resolved.stat().st_size
        if size > MAX_READ_CHARS:
            return err_actionable(
                f"file too large: {size} chars > limit {MAX_READ_CHARS}",
                received=path,
                fix="read in slices with offset/limit "
                    "(e.g. limit=500, offset=0 then offset=500)",
                tool="read",
                extra={"size_bytes": size, "max_chars": MAX_READ_CHARS},
            )

        try:
            content = resolved.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            return err_actionable(
                f"file is not valid UTF-8: {path}",
                fix="file may be binary; use read_document for PDF, or skip this file",
                tool="read",
            )
        except OSError as exc:
            return err_actionable(
                f"read failed: {exc}",
                fix="check file permissions",
                tool="read",
            )

        all_lines = content.splitlines()
        total = len(all_lines)
        if offset:
            all_lines = all_lines[offset:]
        if limit is not None:
            all_lines = all_lines[: int(limit)]
        # M3-A：cat -n 风格行号——LLM 可引用行号配合 edit_file 精确编辑。
        numbered = [
            f"{idx:>5}\t{text}"
            for idx, text in enumerate(all_lines, start=(offset or 0) + 1)
        ]
        output = "\n".join(numbered)

        return tool_ok({
            "path": str(resolved),
            "content": output,
            "total_lines": total,
            "returned_lines": len(all_lines),
        })


# ── 1b. ListFilesTool ─────────────────────────────────────────────


class ListFilesTool(BaseTool):
    """列出工作区目录内容（文件/子目录，支持 glob）。

    # ── 工具说明书 ──────────────────────────────
    # 版本: 1.1.0
    # 变更: v1.1.0 迁移 v2 (显式签名 + ToolContext)
    #
    # ## 用途
    # 浏览工作区目录结构: 文件与子目录清单 (含大小)。读文件前先用它探索。
    #
    # ## 参数
    # - path: 目录路径, 相对 workspace (默认 '.')
    # - pattern: glob 过滤 (可选, 如 '*.py' / 'strategies/*')
    #
    # ## 示例
    # {"path": "strategies"}
    #
    # ## 边界
    # 只读工具; 仅限 workspace 内目录; 文件路径会报错 (用 read_file)。
    #
    # ## 错误处理范式
    # - 路径不存在 → error + fix 提示顶层结构
    # - 目标是文件 → error + fix 用 read_file
    # - 均可安全重试
    #
    # ## 相关工具
    # read_file: 读文件内容; write_file: 写入
    # ─────────────────────────────────────────────
    """

    name = "list"
    description = (
        "列出工作区目录内容 (文件/子目录, 含大小); path 相对 workspace, "
        "可用 glob pattern 过滤。"
    )
    repeatable = True
    category = "文件"

    def execute(
        self,
        ctx: ToolContext,
        path: str = ".",
        pattern: str | None = None,
        recursive: bool = False,
    ) -> str:
        if ctx.workspace is None:
            return err_actionable(
                "missing workspace context",
                fix="AgentLoop 注入 workspace; 直接调用时传 ctx",
                tool="list",
            )
        workspace = ctx.workspace

        rel_path = path or "."

        target = (workspace / rel_path).resolve()
        if not target.exists():
            return err_actionable(
                f"path not found: {rel_path}",
                received=rel_path,
                expected="directory path relative to workspace, e.g. 'strategies' or '.' for root",
                fix="verify the path exists; use list_files(path='.') to see top-level dirs",
                tool="list",
            )
        if not target.is_dir():
            return err_actionable(
                f"not a directory: {rel_path}",
                received=rel_path,
                fix="use read_file for files, list_files for directories",
                tool="list",
            )

        # M3-A：recursive=True 走 rglob（pattern 含 ** 时生效）；
        # .gitignore 解析首版不做（噪声由 max_entries 截断兜底）。
        if pattern:
            it = target.rglob(pattern) if recursive else target.glob(pattern)
        else:
            it = target.rglob("*") if recursive else target.iterdir()

        truncated = False
        entries: list[dict] = []
        for p in sorted(it):
            if len(entries) >= MAX_LIST_ENTRIES:
                truncated = True
                break
            entries.append({
                "name": str(p.relative_to(target)) if recursive else p.name,
                "type": "dir" if p.is_dir() else "file",
                "size": p.stat().st_size if p.is_file() else None,
            })
        return tool_ok({
            "path": str(target),
            "entries": entries,
            "count": len(entries),
            "truncated": truncated,
        })


# ── 2. WriteFileTool ────────────────────────────────────────────────


class WriteFileTool(BaseTool):
    """写入工作区文件（沙箱路径白名单 + .py AST 安全检查）。

    # ── 工具说明书 ──────────────────────────────
    # 版本: 1.1.0
    # 变更: v1.1.0 迁移 v2 (显式签名 + ToolContext; 副作用改 effects)
    #
    # ## 用途
    # 写入文件内容到工作区。路径限允许写根目录
    # (strategies/templates/memory/logs); .py 文件做 AST 校验,
    # 危险代码 (exec/eval、受限 import、dunder 访问) 会被拒绝。
    #
    # ## 参数
    # - path: 相对 workspace 的文件路径 (必填, 限写白名单)
    # - content: 文件内容 (必填, 字符串)
    #
    # ## 示例
    # {"path": "strategies/momentum_20d/strategy.py", "content": "..."}
    #
    # ## 边界
    # 写工具 (effects=fs); 自动创建父目录; 覆盖已有文件。
    #
    # ## 错误处理范式
    # - 缺 path/content → error + expected 示例
    # - AST 校验失败 → error 含具体危险代码说明
    # - 白名单外 → error + fix 允许根目录
    # - 写入失败 → error + fix 检查权限
    # - 幂等: 重跑覆盖同一路径, 安全
    #
    # ## 相关工具
    # read_file: 读回校验; list_files: 浏览
    # ─────────────────────────────────────────────
    """

    name = "write"
    description = (
        "写入文件到工作区 (限 strategies/templates/memory/logs 写白名单); "
        ".py 做 AST 安全检查, 危险代码被拒。"
    )
    repeatable = True
    strict = True  # All params required, no dict-shape → strict-safe
    category = "文件"
    effects = frozenset({EFFECT_FS})

    @edit_backups.workspace_locked
    def execute(self, ctx: ToolContext, path: str, content: str) -> str:
        if ctx.workspace is None:
            return err_actionable(
                "missing workspace context",
                fix="AgentLoop 注入 workspace; 直接调用时传 ctx",
                tool="write",
            )
        workspace = ctx.workspace

        if not isinstance(path, str) or not path:
            return err_actionable(
                "missing or invalid 'path'",
                received=path,
                expected="non-empty string path, e.g. 'strategies/momentum_20d/strategy.py'",
                fix="pass a non-empty path",
                tool="write",
            )
        if not isinstance(content, str):
            return err_actionable(
                "missing or invalid 'content'",
                received=type(content).__name__,
                expected="string content for the file",
                fix="pass content as a string, e.g. content='# strategy parameters\\nPARAMS = {...}'",
                tool="write",
            )

        # AST guard for .py files
        if path.endswith(".py"):
            ok, msg = validate_python_source(content)
            if not ok:
                return err_actionable(
                    f"AST validation failed: {msg}",
                    received=content[:200],
                    fix="remove dangerous code (exec/eval, blocked imports, dunder access); see sandbox rules",
                    tool="write",
                )

        # v2: ctx roots override the default white-list roots
        # (study scenario: agents may write/read under study/<id>/)
        wl = PathWhitelist(
            workspace=workspace,
            write_roots=ctx.write_roots,
            read_roots=ctx.read_roots,
        )
        try:
            resolved = wl.resolve_write(path)
        except PathValidationError as exc:
            return err_actionable(
                str(exc),
                received=path,
                expected="a relative path inside the workspace",
                fix="use a workspace-relative path (e.g. 'src/main.py'); "
                    "absolute paths and '..' escapes are rejected",
                tool="write",
            )

        # M3-C1 两段式：stage（写前原文，不动 index/不裁剪）→ 目标原子写 →
        # confirm（纳入 index + 裁剪，成功点）。
        # - stage 失败 → error，目标不变；
        # - 目标写失败 → discard staged，error，目标不变，**无幻影版本**；
        # - confirm 失败 → 目标**已写入**，如实返回错误并保留 staged 供诊断。
        staged = None
        try:
            staged = _backup_existing(
                workspace, resolved, after_content=content
            )
            resolved.parent.mkdir(parents=True, exist_ok=True)
            _write_atomic(resolved, content)
        except OSError as exc:
            _discard_staged_on_failure(workspace, resolved, staged)
            return err_actionable(
                f"write failed: {exc}",
                fix="check filesystem permissions and disk space",
                tool="write",
            )

        old_content = staged[1] if staged is not None else None
        backup_path, partial_err = _confirm_and_backup_path(
            workspace, resolved, staged, "write"
        )
        if partial_err:
            return partial_err

        # M3-B：覆盖写 → emit file_edit（首写无旧内容 = 无 diff，不发）。
        if old_content is not None and old_content != content:
            _emit_file_edit(ctx, str(resolved), old_content, content)

        return tool_ok({
            "path": str(resolved),
            "bytes_written": len(content.encode("utf-8")),
            "backup": backup_path,
            "backup_version": staged[0] if staged is not None else None,
        })


# ── 3. EditFileTool（M3-A / D6=a，2026-12-01）───────────────────────


class EditFileTool(BaseTool):
    """精确编辑：old_string → new_string 唯一匹配替换（带备份 + 原子写回）。

    # ── 工具说明书 ──────────────────────────────
    # 版本: 1.0.0 (M3-A / D6=a)
    #
    # ## 用途
    # 对工作区内已存在的文件做**精确片段替换**（先 read 取行号与原文，
    # 再用本工具替换片段）——避免 write 整文件覆盖在大文件上丢内容。
    #
    # ## 参数
    # - path: 相对 workspace 的文件路径 (必填, 限写白名单)
    # - old_string: 要替换的精确原文 (必填, 唯一匹配除非 replace_all)
    # - new_string: 替换后的新文本 (必填, 可为空串=删除片段)
    # - replace_all: 替换全部出现 (默认 false=必须唯一匹配)
    #
    # ## 示例
    # {"path": "strategies/m/strategy.py",
    #  "old_string": "PARAMS = {}", "new_string": "PARAMS = {'n': 20}"}
    #
    # ## 边界
    # 写工具 (effects=fs); .py 走 AST 守卫; 写前自动备份原文;
    # old_string 不存在/多处出现且未 replace_all → error (actionable)。
    #
    # ## 相关工具
    # read_file (取行号与原文); write_file (整文件覆盖)
    # ─────────────────────────────────────────────
    """

    name = "edit"
    description = (
        "精确替换文件片段: old_string→new_string (须唯一匹配, 或 "
        "replace_all=true 全部替换); .py 做 AST 检查; 写前自动备份。"
    )
    repeatable = True
    strict = True
    category = "文件"
    effects = frozenset({EFFECT_FS})

    @edit_backups.workspace_locked
    def execute(
        self,
        ctx: ToolContext,
        path: str,
        old_string: str,
        new_string: str,
        replace_all: bool = False,
    ) -> str:
        if ctx.workspace is None:
            return err_actionable(
                "missing workspace context",
                fix="AgentLoop 注入 workspace; 直接调用时传 ctx",
                tool="edit",
            )
        workspace = ctx.workspace

        for pname, val in (("path", path), ("old_string", old_string),
                           ("new_string", new_string)):
            if not isinstance(val, str) or not val:
                if not (pname == "new_string" and val == ""):
                    return err_actionable(
                        f"missing or invalid '{pname}'",
                        received=type(val).__name__,
                        expected="non-empty string "
                                 "(new_string may be empty = delete snippet)",
                        tool="edit",
                    )

        # AST guard for .py files (same as write)
        if path.endswith(".py"):
            wl_probe = PathWhitelist(
                workspace=workspace,
                write_roots=ctx.write_roots,
                read_roots=ctx.read_roots,
            )
            try:
                _probe = wl_probe.resolve_read(path)
                current_for_ast = _probe.read_text(encoding="utf-8")
            except (PathValidationError, OSError, UnicodeDecodeError):
                current_for_ast = ""
            ok, msg = validate_python_source(
                current_for_ast.replace(old_string, new_string)
            )
            if not ok:
                return err_actionable(
                    f"AST validation failed after edit: {msg}",
                    fix="remove dangerous code (exec/eval, blocked imports); "
                        "see sandbox rules",
                    tool="edit",
                )

        wl = PathWhitelist(
            workspace=workspace,
            write_roots=ctx.write_roots,
            read_roots=ctx.read_roots,
        )
        try:
            resolved = wl.resolve_write(path)
        except PathValidationError as exc:
            return err_actionable(
                str(exc),
                received=path,
                expected="a relative path inside the workspace",
                fix="use a workspace-relative path; absolute paths and "
                    "'..' escapes are rejected",
                tool="edit",
            )
        if not resolved.exists() or not resolved.is_file():
            return err_actionable(
                f"file not found: {path} (edit requires an existing file; "
                "use write_file to create one)",
                received=path,
                fix="read the file first, then edit; create new files with write_file",
                tool="edit",
            )
        try:
            current = resolved.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            return err_actionable(
                f"file is not valid UTF-8: {path}",
                fix="binary files are not editable with edit_file",
                tool="edit",
            )

        occurrences = current.count(old_string)
        if occurrences == 0:
            return err_actionable(
                "old_string not found in file",
                received=old_string[:200],
                fix="read_file first and copy the exact text (whitespace "
                    "matters); snippets must match byte-for-byte",
                tool="edit",
            )
        if occurrences > 1 and not replace_all:
            return err_actionable(
                f"old_string matches {occurrences} locations",
                received=old_string[:200],
                fix="include more surrounding context to make it unique, "
                    "or pass replace_all=true to replace every occurrence",
                tool="edit",
            )

        count = occurrences if replace_all else 1
        new_content = current.replace(old_string, new_string)

        # M3-C1 两段式（同 write）：stage → 目标原子写 → confirm。
        staged = None
        try:
            staged = _backup_existing(
                workspace, resolved, after_content=new_content
            )
            _write_atomic(resolved, new_content)
        except OSError as exc:
            _discard_staged_on_failure(workspace, resolved, staged)
            return err_actionable(
                f"edit failed: {exc}",
                fix="check filesystem permissions and disk space",
                tool="edit",
            )

        backup_path, partial_err = _confirm_and_backup_path(
            workspace, resolved, staged, "edit"
        )
        if partial_err:
            return partial_err

        # M3-B：emit file_edit（old=编辑前全文，new=编辑后全文）。
        _emit_file_edit(ctx, str(resolved), current, new_content)

        return tool_ok({
            "path": str(resolved),
            "replacements": count,
            "total_lines": len(new_content.splitlines()),
            "backup": backup_path,
            "backup_version": staged[0] if staged is not None else None,
        })

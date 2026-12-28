"""restore_file 工具：把工作区文件回退到历史版本（M3-C / A6 有限回退）。

**范围（D7=a）**：只回退**工具侧写**（write/edit）留下的版本。shell 侧改动、
数据库与网络副作用**不在回退范围**——本工具不声称「一键回滚一切」。

**冲突判定**：备份元数据记 ``after_hash``（写入完成后内容的 sha1）。回退时
把当前文件哈希与之比较：相等 → 备份后无人改动 → 安全回退；不等 → 已被
后续修改 → **拒绝**（除非 ``force=true``）。
"""
from __future__ import annotations

import logging
import time
from pathlib import Path

from agentnodes.foundation.patch import unified_diff
from agentnodes.kernel.agent.builtin_tools import edit_backups
from agentnodes.kernel.agent.builtin_tools.file_tools import (
    _emit_file_edit,
    _record_patch_change_set,
    emit_change_set,
)
from agentnodes.kernel.agent.builtin_tools.utils import err_actionable, tool_ok
from agentnodes.kernel.agent.changeset.model import (
    FILE_APPLIED,
    SET_APPLIED,
    ChangeSet,
    FileChange,
    new_set_id,
    workspace_fingerprint,
)
from agentnodes.kernel.agent.sandbox import (
    PathValidationError,
    PathWhitelist,
)
from agentnodes.kernel.agent.tools.core import (
    EFFECT_FS,
    BaseTool,
    ToolContext,
)

logger = logging.getLogger(__name__)


def _stage_pre_restore_snapshot(
    workspace: Path, rel: str, current: str, old_content: str
) -> tuple[str | None, str | None]:
    """回退前快照（两段式阶段一）。返回 (version_id, pre_err)。"""
    try:
        meta = edit_backups.stage_backup(
            workspace,
            rel,
            current,
            after_hash=edit_backups.sha1_text(old_content),
        )
        return meta["version_id"], None
    except OSError as exc:
        return None, err_actionable(
            f"restore pre-snapshot failed: {exc}",
            fix="check backup storage permissions and disk space",
            tool="restore_file",
        )


def _confirm_pre_restore_snapshot(
    workspace: Path, rel: str, staged: str
) -> tuple[str | None, str | None]:
    """两段式阶段三：确认回退前快照。返回 (backup_path, partial_err)。

    回退已生效、记录失败 → 如实返回部分成功（staged 保留供诊断）。
    """
    try:
        edit_backups.confirm_version(workspace, rel, staged)
        return str(edit_backups._content_path(workspace, rel, staged)), None
    except OSError as exc:
        return None, err_actionable(
            f"restore applied but version recording failed: {exc}",
            fix="回退已生效；版本链或清理可能未完成（备份保留在 "
                ".agentnodes/edit-backups，请检查后再操作）",
            tool="restore_file",
            extra={"staged_version": staged},
        )


def _discard_staged(workspace: Path, rel: str, staged: str | None) -> None:
    """回退写失败时丢弃 staged（目标未变）。"""
    if staged is not None:
        edit_backups.discard_staged(workspace, rel, staged)


def _record_restore_change_set(
    ctx, workspace: Path, rel: str, current: str, restored: str,
    version_id: str | None,
) -> str:
    """把**回退动作本身**登记成变更集（G7 验收口径：回退可审阅）。

    ``backup_version_id`` 指向回退前那份快照（内容 == 回退前状态）⇒ 变更集
    与版本链双向可查；簿记失败只 warning，不影响已生效的回退。
    """
    change = FileChange(
        path=rel,
        op="update",
        before_hash=edit_backups.sha1_text(current),
        after_hash=edit_backups.sha1_text(restored),
        before_content=current,
        after_content=restored,
        diff_text=unified_diff(current, restored, path=rel),
        backup_version_id=version_id,
        status=FILE_APPLIED,
    )
    change_set = ChangeSet(
        set_id=new_set_id(),
        workspace_id=workspace_fingerprint(workspace),
        source="restore",
        status=SET_APPLIED,
        created_at=time.time(),
        changes=(change,),
        session_id=getattr(ctx, "session_id", None),
        tool_call_id=getattr(ctx, "tool_call_id", None),
    )
    _record_patch_change_set(workspace, change_set)
    emit_change_set(
        ctx, change_set, "change_set_decided", status=SET_APPLIED
    )
    return change_set.set_id


class RestoreFileTool(BaseTool):
    """把文件回退到历史版本（冲突即拒绝，除非 force）。

    # ── 工具说明书 ──────────────────────────────
    # 版本: 1.0.0 (M3-C / A6)
    #
    # ## 用途
    # 把被误改的文件回退到之前的版本。版本来自 write/edit 工具的写前
    # 自动备份（.agentnodes/edit-backups）。回退前比对哈希：文件在备份
    # 之后被改过 → **拒绝**（不静默覆盖），需显式 force。
    #
    # ## 参数
    # - path: 相对 workspace 的文件路径 (必填)
    # - version: 回退到第几个历史版本 (可选, 默认 0 = 最近一次)
    # - force: 冲突时强制覆盖 (默认 false)
    #
    # ## 示例
    # {"path": "strategies/m/strategy.py"}
    # {"path": "strategies/m/strategy.py", "version": 1, "force": true}
    #
    # ## 边界
    # 写工具 (effects=fs); **只覆盖工具侧写的文件**——shell 改动、数据库
    # 与网络副作用不可回退; 目标文件不存在时按「恢复为创建」处理;
    # 回退本身也留一份快照（可再回退）。
    #
    # ## 相关工具
    # read_file / edit_file / write_file
    # ─────────────────────────────────────────────
    """

    name = "restore_file"
    description = (
        "把文件回退到历史版本 (工具侧写入的自动备份); 文件在备份后被改过"
        "则拒绝覆盖, 需 force=true 强制。"
    )
    repeatable = True
    category = "文件"
    effects = frozenset({EFFECT_FS})
    path_params = ("path",)

    @edit_backups.workspace_locked
    def execute(
        self,
        ctx: ToolContext,
        path: str,
        version: int = 0,
        force: bool = False,
    ) -> str:
        if ctx.workspace is None:
            return err_actionable(
                "missing workspace context",
                fix="AgentLoop 注入 workspace; 直接调用时传 ctx",
                tool="restore_file",
            )
        workspace = ctx.workspace

        if not isinstance(path, str) or not path:
            return err_actionable(
                "missing or invalid 'path'",
                received=path,
                expected="non-empty string path relative to workspace",
                tool="restore_file",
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
                tool="restore_file",
            )

        rel = resolved.relative_to(workspace).as_posix()
        try:
            versions = edit_backups.list_versions(workspace, rel)
        except OSError as exc:
            return err_actionable(
                f"backup versions unavailable: {exc}",
                fix="repair the backup index or manually verify ambiguous legacy backups; "
                    "force cannot resolve path ambiguity",
                tool="restore_file",
            )
        if not versions:
            return err_actionable(
                f"no backup version available for {rel}",
                received=path,
                fix="该文件没有工具侧写入的历史版本（只有 write/edit 的写前备份）",
                tool="restore_file",
            )

        idx = max(0, int(version))
        if idx >= len(versions):
            return err_actionable(
                f"version {idx} out of range (have {len(versions)})",
                received=version,
                fix=f"version 取 0..{len(versions) - 1}（0=最近一次）",
                tool="restore_file",
            )
        target = versions[idx]
        try:
            old_content = edit_backups.read_version_content(workspace, target)
        except (OSError, UnicodeDecodeError) as exc:
            return err_actionable(
                f"backup content unreadable: {exc}",
                fix="该版本备份已损坏或不可解码",
                tool="restore_file",
            )
        # 冲突判定：当前内容 vs 备份时的写后哈希
        current = ""
        if resolved.exists() and resolved.is_file():
            try:
                current = resolved.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError) as exc:
                return err_actionable(
                    f"current file unreadable: {exc}",
                    fix="restore only readable UTF-8 files",
                    tool="restore_file",
                )
        after_hash = target.get("after_hash")
        conflicted = False
        if after_hash:
            conflicted = (
                edit_backups.sha1_text(current) != after_hash
            )
        else:
            # legacy 版本无写后哈希：无法判定 → 视为冲突（需 force）
            conflicted = True

        if conflicted and not force:
            return err_actionable(
                f"restore conflict: {rel} was modified after the backup",
                received=path,
                fix="文件在备份之后被修改过——先确认内容再决定；"
                    "确需覆盖请重试并传 force=true",
                tool="restore_file",
                extra={
                    "current_sha1": edit_backups.sha1_text(current),
                    "backup_after_sha1": after_hash,
                    "versions_available": len(versions),
                },
            )

        # 回退前也留一份快照（M3-C1 两段式：stage → 回退写 → confirm，可逆）
        staged, pre_err = _stage_pre_restore_snapshot(
            workspace, rel, current, old_content
        )
        if pre_err:
            return pre_err

        try:
            resolved.parent.mkdir(parents=True, exist_ok=True)
            from agentnodes.foundation.utils.io_utils import atomic_write_text

            atomic_write_text(resolved, old_content, mode=0o644)
        except OSError as exc:
            _discard_staged(workspace, rel, staged)
            return err_actionable(
                f"restore failed: {exc}",
                fix="check filesystem permissions and disk space",
                tool="restore_file",
            )

        backup_path, partial_err = _confirm_pre_restore_snapshot(
            workspace, rel, staged
        )
        if partial_err:
            return partial_err

        # 审阅可见：复用 M3-B 的 file_edit 通道
        _emit_file_edit(ctx, str(resolved), current, old_content)
        # G7：回退动作本身进变更集（可审阅 / 可再回退）
        change_set_id = _record_restore_change_set(
            ctx, workspace, rel, current, old_content, staged
        )

        return tool_ok({
            "path": str(resolved),
            "change_set_id": change_set_id,
            "restored_from": target.get("version_id"),
            "version_index": idx,
            "forced": bool(conflicted and force),
            "bytes_restored": len(old_content.encode("utf-8")),
            "pre_restore_backup": backup_path,
        })

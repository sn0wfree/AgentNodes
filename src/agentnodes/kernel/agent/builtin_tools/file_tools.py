"""文件工具: read_file / list_files / write_file / edit_file（沙箱 + AST 守卫）。

M3-A（2026-12-01）：read 带行号+大小上限、list 递归+上限、write 原子写+
写前备份、新增 edit_file 精确编辑工具。
"""

from __future__ import annotations

import logging
import sqlite3
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agentnodes.foundation.patch import apply_plan, parse_patch, unified_diff
from agentnodes.foundation.patch.model import CHANGE_ADD, CHANGE_DELETE, PatchParseError
from agentnodes.foundation.utils.io_utils import atomic_write_text
from agentnodes.kernel.agent.builtin_tools import edit_backups
from agentnodes.kernel.agent.builtin_tools.utils import err_actionable, tool_ok
from agentnodes.kernel.agent.changeset import gate as review_gate
from agentnodes.kernel.agent.changeset.model import (
    FILE_APPLIED,
    FILE_FAILED,
    FILE_PENDING,
    FILE_REJECTED,
    SET_APPLIED,
    SET_FAILED,
    SET_PARTIAL,
    SET_PENDING_REVIEW,
    SET_REJECTED,
    ChangeSet,
    FileChange,
    new_set_id,
    workspace_fingerprint,
)
from agentnodes.kernel.agent.changeset.store import ChangeSetStore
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
#: G7：变更集事件里单文件 diff 的上限（event_log / SSE 不该背 64k × N）。
MAX_CHANGE_SET_DIFF_CHARS = 8_000

# ── G3 patch 编辑：批量落盘编排（stage → 写 → confirm 三段契约）──────────
#
# 设计 §4.2.4：解析与冲突检测全在内存（零读写）→ 全部无冲突才进入落盘；
# 任一写失败 ⇒ 用 stage 出来的原文还原已写文件 + 丢弃全部 staged ⇒ **零落盘**。
# 锁不在这里加：``workspace_locked`` 已挂在工具调用边界，一次 patch = 一把锁。


def _patch_conflicts_payload(conflicts) -> list[dict]:
    """冲突 → 可 JSON 化的载荷（路径 / 原因码 / hunk 下标 / 候选行号）。"""
    return [
        {
            "path": conflict.path,
            "reason": conflict.reason,
            "detail": conflict.detail,
            "hunk_index": conflict.hunk_index,
            "candidates": list(conflict.candidates),
        }
        for conflict in conflicts
    ]


@dataclass
class _PatchPrepared:
    """patch 的「零写盘」准备结果（解析 → 路径 → 现状 → 冲突 → AST）。

    批次 ③ 的审阅闸在**异步前钩子**里先做这一步（此时不持锁、不写盘），
    把变更集登记给用户审阅；``execute`` 拿回同一份准备结果在锁内落盘。
    """

    plan: Any
    result: Any
    resolved: dict[str, Path]
    before: dict[str, str | None]


@dataclass
class _PatchReview:
    """异步前钩子（审阅闸）留给 ``execute`` 的一次性结论。"""

    change_set: Any
    store: Any
    prepared: _PatchPrepared | None
    approved: frozenset[str]
    error: str | None = None


def _prepare_patch(
    ctx: ToolContext, patch: str
) -> tuple[_PatchPrepared | None, str | None]:
    """把 patch 应用到内存：解析 → 路径白名单 → 读现状 → 冲突 → AST 守卫。

    **全程零写盘**：语法错 / 路径越界 / 上下文冲突 / AST 不合法都在这里
    返回错误，因此「整批不落盘并报出冲突位置」是结构保证。返回
    ``(prepared, error_json)``，两者恰有一个非空。
    """
    workspace = ctx.workspace
    try:
        plan = parse_patch(patch)
    except PatchParseError as exc:
        return None, err_actionable(
            f"patch syntax error: {exc}",
            expected="*** Begin Patch ... *** End Patch, with "
                "'*** Add File:' / '*** Update File:' / '*** Delete File:' sections",
            fix="re-send the patch with the documented markers "
                "(unified diff is not supported)",
            tool="edit",
            extra={"line": exc.line},
        )

    wl = PathWhitelist(
        workspace=workspace,
        write_roots=ctx.write_roots,
        read_roots=ctx.read_roots,
    )
    resolved: dict[str, Path] = {}
    for op in plan.ops:
        try:
            resolved[op.path] = wl.resolve_write(op.path)
        except PathValidationError as exc:
            return None, err_actionable(
                f"patch path rejected: {op.path}: {exc}",
                fix="patch paths must stay inside the workspace write roots",
                tool="edit",
                extra={"path": op.path},
            )

    before: dict[str, str | None] = {}
    for op in plan.ops:
        target = resolved[op.path]
        if not target.exists() or not target.is_file():
            before[op.path] = None
            continue
        try:
            before[op.path] = target.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            return None, err_actionable(
                f"file is not valid UTF-8: {op.path}",
                fix="patch only edits UTF-8 text files",
                tool="edit",
                extra={"path": op.path},
            )
        except OSError as exc:
            return None, err_actionable(
                f"read failed: {op.path}: {exc}",
                fix="check file permissions",
                tool="edit",
            )

    result = apply_plan(plan, before.get)
    if not result.ok:
        return None, err_actionable(
            "patch conflicts; nothing was written",
            fix="read the files again and regenerate the patch "
                "with exact context lines",
            tool="edit",
            extra={"conflicts": _patch_conflicts_payload(result.conflicts)},
        )

    for file_result in result.results:
        if file_result.new_content is None:
            continue
        if not file_result.path.endswith(".py"):
            continue
        ok, msg = validate_python_source(file_result.new_content)
        if not ok:
            return None, err_actionable(
                f"AST validation failed after patch: "
                f"{file_result.path}: {msg}",
                fix="remove dangerous code (exec/eval, blocked imports); "
                    "nothing was written",
                tool="edit",
                extra={"path": file_result.path},
            )

    return _PatchPrepared(
        plan=plan, result=result, resolved=resolved, before=before
    ), None


def _verify_prepared_current(prepared: _PatchPrepared) -> list[dict]:
    """审阅等待期间文件被改动？——落盘前重新对齐（改动则整批放弃）。

    审阅闸在锁外等待（可能几分钟），这段窗口里别人可能改了文件。落盘段用
    的是审阅时的快照，因此必须先逐文件复核当前内容仍等于快照：不等 ⇒
    **零写盘**并报 ``stale_preview``（不静默用旧快照覆盖新内容）。
    """
    stale: list[dict] = []
    for path, target in prepared.resolved.items():
        saved = prepared.before.get(path)
        current: str | None = None
        if target.exists() and target.is_file():
            try:
                current = target.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError) as exc:
                stale.append({
                    "path": path,
                    "reason": "unreadable",
                    "detail": f"{type(exc).__name__}: {exc}",
                })
                continue
        if current != saved:
            stale.append({
                "path": path,
                "reason": "changed_since_review",
                "detail": "file changed while the change set awaited review",
            })
    return stale


def _change_set_files(
    change_set: ChangeSet,
    *,
    applied=(),
    rejected=(),
    failed=(),
    versions: dict[str, str] | None = None,
    errors: dict[str, str] | None = None,
) -> list[dict]:
    """逐文件事件/展示载荷（status 用本次落盘结论覆盖持久化状态）。"""
    versions = versions or {}
    errors = errors or {}
    applied_set = set(applied)
    rejected_set = set(rejected)
    failed_set = set(failed)
    files: list[dict] = []
    for change in change_set.changes:
        if change.path in applied_set:
            status = FILE_APPLIED
            error = errors.get(change.path)
        elif change.path in failed_set:
            status = FILE_FAILED
            error = "write failed; batch rolled back"
        elif change.path in rejected_set:
            status = FILE_REJECTED
            error = "not approved"
        else:
            status = change.status
            error = change.error
        diff_text = change.diff_text
        if diff_text and len(diff_text) > MAX_CHANGE_SET_DIFF_CHARS:
            diff_text = diff_text[:MAX_CHANGE_SET_DIFF_CHARS] + "\n... (truncated)"
        files.append({
            "path": change.path,
            "op": change.op,
            "status": status,
            "diff_text": diff_text,
            "before_hash": change.before_hash,
            "after_hash": change.after_hash,
            "backup_version_id": versions.get(change.path)
            or change.backup_version_id,
            "error": error or None,
            "comment": change.comment,
        })
    return files


def change_set_event_payload(
    ctx,
    change_set: ChangeSet,
    *,
    status: str | None = None,
    files: list[dict] | None = None,
) -> dict:
    """``change_set`` / ``change_set_decided`` 的事件载荷（与前端 part 同形）。"""
    return {
        "id": change_set.set_id,
        "type": "change_set",
        "set_id": change_set.set_id,
        "source": change_set.source,
        "status": status or change_set.status,
        "files": files if files is not None else _change_set_files(change_set),
        "message_id": getattr(ctx, "message_id", "") or "",
    }


def emit_change_set(
    ctx,
    change_set: ChangeSet,
    kind: str,
    *,
    status: str | None = None,
    files: list[dict] | None = None,
) -> None:
    """发变更集事件（best-effort：事件失败不影响落盘结论）。

    ``kind`` 为 ``change_set``（落盘前，status=pending_review）或
    ``change_set_decided``（终态）。两步打同一个 part id（= set_id），
    投影器就地更新。
    """
    emit = getattr(ctx, "emit_event", None)
    if emit is None:
        return
    try:
        emit(kind, change_set_event_payload(
            ctx, change_set, status=status, files=files
        ))
    except Exception:  # noqa: BLE001 — change_set 事件发射失败只 warning：观测失败不影响工具成功
        logger.warning("change_set emit failed for %s", change_set.set_id, exc_info=True)


def _build_patch_change_set(
    ctx, workspace, plan, by_path, before, rejected_paths
) -> ChangeSet:
    """把 patch 的逐文件内容快照装成变更集（**此时还没落盘**）。"""
    changes = []
    for op in plan.ops:
        file_result = by_path.get(op.path)
        new_content = file_result.new_content if file_result is not None else None
        old_content = before.get(op.path)
        changes.append(
            FileChange(
                path=op.path,
                op=op.kind,
                before_hash=(
                    edit_backups.sha1_text(old_content)
                    if old_content is not None else None
                ),
                after_hash=(
                    edit_backups.sha1_text(new_content)
                    if new_content is not None else None
                ),
                before_content=old_content,
                after_content=new_content,
                diff_text=unified_diff(old_content, new_content, path=op.path),
                status=(
                    FILE_REJECTED if op.path in rejected_paths else FILE_PENDING
                ),
            )
        )
    return ChangeSet(
        set_id=new_set_id(),
        workspace_id=workspace_fingerprint(workspace),
        source="patch",
        status=SET_PENDING_REVIEW,
        created_at=time.time(),
        changes=tuple(changes),
        session_id=getattr(ctx, "session_id", None),
        attempt_id=getattr(ctx, "attempt_id", None),
        tool_call_id=getattr(ctx, "tool_call_id", None),
    )


def _record_patch_change_set(workspace, change_set) -> ChangeSetStore | None:
    """登记变更集；**簿记失败不阻断已批准的编辑**（返回 None + warning）。"""
    try:
        store = ChangeSetStore(workspace)
        store.create(change_set)
        return store
    except (OSError, sqlite3.Error):
        logger.warning(
            "changeset record failed for %s", change_set.set_id, exc_info=True
        )
        return None


def _finalize_patch_change_set(
    store,
    set_id,
    applied,
    rejected,
    versions,
    confirm_errors,
    status,
    *,
    failed=(),
) -> None:
    """回填逐文件结论与终态（簿记失败只记 warning，不撤销已写内容）。"""
    if store is None or set_id is None:
        return
    try:
        for path in applied:
            store.set_file_status(
                set_id, path, FILE_APPLIED,
                backup_version_id=versions.get(path),
            )
        for path in rejected:
            store.set_file_status(set_id, path, FILE_REJECTED, error="not approved")
        for path in failed:
            store.set_file_status(
                set_id, path, FILE_FAILED, error="write failed; batch rolled back"
            )
        for item in confirm_errors:
            store.set_file_status(
                set_id, item["path"], FILE_APPLIED, error=item["error"]
            )
        store.set_status(set_id, status)
    except (OSError, sqlite3.Error):
        logger.warning("changeset update failed for %s", set_id, exc_info=True)


def _apply_patch_writes(
    workspace, store, todo, by_path, resolved, before
) -> tuple[list[dict], dict | None]:
    """按序写盘；任一步**任何异常** ⇒ 还原已写文件 + 丢弃全部 staged（零落盘）。

    为什么不是只捕 ``OSError``：落盘阶段还会碰两处非文件系统错误 ——
    ``EditBackupStore.stage()`` 的内容/参数校验会抛 ``ValueError`` / ``TypeError``，
    备份库（SQLite）会抛 ``sqlite3.Error``。只捕 ``OSError`` 会让这些异常在已写
    若干文件后逃逸，留下**部分落盘**，违反「任一写失败整体回滚到零落盘」的契约。

    返回 ``(written, failure)``；``failure`` 为 None 表示全部写成功。
    """
    written: list[dict] = []
    staged: list[tuple[str, str]] = []
    current = None
    try:
        for op in todo:
            current = op
            target = resolved[op.path]
            new_content = by_path[op.path].new_content
            if op.kind == CHANGE_ADD:
                target.parent.mkdir(parents=True, exist_ok=True)
                _write_atomic(target, new_content or "")
                written.append({
                    "path": op.path,
                    "op": op.kind,
                    "resolved": target,
                    "before": None,
                    "version_id": None,
                })
                continue
            rel = target.relative_to(workspace).as_posix()
            meta = store.stage(
                rel,
                before[op.path],
                after_hash=(
                    edit_backups.sha1_text(new_content)
                    if new_content is not None else None
                ),
            )
            staged.append((rel, meta["version_id"]))
            if op.kind == CHANGE_DELETE:
                target.unlink()
            else:
                _write_atomic(target, new_content or "")
            written.append({
                "path": op.path,
                "op": op.kind,
                "resolved": target,
                "before": before[op.path],
                "version_id": meta["version_id"],
            })
    except Exception as exc:  # noqa: BLE001 — 落盘阶段任何异常都必须回滚，不然留下部分落盘
        rollback_errors = _rollback_patch(written, staged, store)
        return written, {
            "path": current.path if current is not None else "",
            "error": f"{type(exc).__name__}: {exc}",
            "rollback_errors": rollback_errors,
        }
    return written, None


def _rollback_patch(written, staged, store) -> list[str]:
    """把已写文件还原为改前内容（add 则删除），并丢弃全部 staged 版本。"""
    errors: list[str] = []
    for item in reversed(written):
        target = item["resolved"]
        try:
            if item["before"] is None:
                target.unlink(missing_ok=True)
            else:
                _write_atomic(target, item["before"])
        except Exception as exc:  # noqa: BLE001 — 还原失败不能中断回滚，继续还原剩余文件
            errors.append(f"{item['path']}: {type(exc).__name__}: {exc}")
    for rel, version_id in staged:
        try:
            store.discard(rel, version_id)
        except Exception as exc:  # noqa: BLE001 — 丢弃失败同样记为回滚错误，别吞成静默幻影版本
            errors.append(f"{rel}: {type(exc).__name__}: {exc}")
    return errors


def _confirm_patch_writes(workspace, store, written) -> tuple[dict, list[dict]]:
    """写成功后逐个 confirm（纳入 index + 裁剪）。失败如实收集，不回滚。"""
    versions: dict[str, str] = {}
    errors: list[dict] = []
    for item in written:
        version_id = item["version_id"]
        if not version_id:
            continue
        rel = item["resolved"].relative_to(workspace).as_posix()
        try:
            store.confirm(rel, version_id)
            versions[item["path"]] = version_id
        except Exception as exc:  # noqa: BLE001 — 已写文件不回滚，版本登记失败如实上报
            errors.append({
                "path": item["path"],
                "staged_version": version_id,
                "error": f"{type(exc).__name__}: {exc}",
            })
    return versions, errors


def _emit_patch_events(ctx, written, by_path, before) -> None:
    """逐文件 emit ``file_edit``（add 首写无旧内容 = 不发，与 write 一致）。"""
    for item in written:
        old_content = before.get(item["path"])
        if old_content is None:
            continue
        new_content = by_path[item["path"]].new_content or ""
        if old_content != new_content:
            _emit_file_edit(ctx, str(item["resolved"]), old_content, new_content)


def _write_patch_atomic(
    ctx, workspace, plan, result, resolved, before, approved, *,
    change_set=None, store=None,
) -> str:
    """patch 落盘主流程：按 approved 过滤 → 变更集 → 原子批量写 → confirm。

    ``approved`` 为 None 表示「不按文件过滤」（无审阅闸时的默认）；给定时
    未列入的文件**不落盘**并记为 rejected——其余文件作为**一组原子**落盘
    （任一写失败整体回滚）。

    **审阅闸路径**（``change_set`` 非 None）：变更集已在异步前钩子里登记并
    发过 ``change_set`` 事件，这里只做落盘 + 终态回填 + 发
    ``change_set_decided``——不重复登记，避免一个 patch 两个变更集。
    """
    by_path = {item.path: item for item in result.results}
    approved_all = approved is None
    todo = [
        op for op in plan.ops
        if approved_all or op.path in approved
    ]
    rejected = [
        op for op in plan.ops
        if not approved_all and op.path not in approved
    ]
    if change_set is None:
        change_set = _build_patch_change_set(
            ctx, workspace, plan, by_path, before, {op.path for op in rejected}
        )
        store = _record_patch_change_set(workspace, change_set)
        emit_change_set(ctx, change_set, "change_set")
    set_id = change_set.set_id

    if not todo:
        _finalize_patch_change_set(
            store, set_id, [], [op.path for op in rejected], {}, [], SET_REJECTED
        )
        emit_change_set(
            ctx, change_set, "change_set_decided", status=SET_REJECTED,
            files=_change_set_files(
                change_set, rejected=[op.path for op in rejected]
            ),
        )
        return err_actionable(
            "patch rejected: no files were approved; nothing was written",
            fix="re-submit a patch for the files you want, or approve at least one",
            tool="edit",
            extra={"change_set_id": set_id, "rejected": [op.path for op in rejected]},
        )

    backup_store = edit_backups.EditBackupStore(workspace)
    written, failure = _apply_patch_writes(
        workspace, backup_store, todo, by_path, resolved, before
    )
    if failure is not None:
        _finalize_patch_change_set(
            store, set_id, [], [], {}, [], SET_FAILED,
            failed=[op.path for op in plan.ops],
        )
        emit_change_set(
            ctx, change_set, "change_set_decided", status=SET_FAILED,
            files=_change_set_files(
                change_set, failed=[op.path for op in plan.ops]
            ),
        )
        return err_actionable(
            f"patch failed at {failure['path']}: {failure['error']}; "
            "the batch was rolled back — no file was written",
            fix="inspect the error (permissions / disk space), then retry",
            tool="edit",
            extra={
                "change_set_id": set_id,
                "failed_path": failure["path"],
                "rolled_back": True,
                "rollback_errors": failure["rollback_errors"],
            },
        )

    versions, confirm_errors = _confirm_patch_writes(
        workspace, backup_store, written
    )
    status = SET_APPLIED if not rejected else SET_PARTIAL
    applied_paths = [item["path"] for item in written]
    _finalize_patch_change_set(
        store, set_id, applied_paths,
        [op.path for op in rejected], versions, confirm_errors, status,
    )
    emit_change_set(
        ctx, change_set, "change_set_decided", status=status,
        files=_change_set_files(
            change_set,
            applied=applied_paths,
            rejected=[op.path for op in rejected],
            versions=versions,
            errors={item["path"]: item["error"] for item in confirm_errors},
        ),
    )
    _emit_patch_events(ctx, written, by_path, before)

    if confirm_errors:
        return err_actionable(
            "files written but version recording failed for "
            + ", ".join(item["path"] for item in confirm_errors),
            fix="写入已生效；版本链或清理可能未完成（备份保留在 "
                ".agentnodes/edit-backups，请检查后再操作）",
            tool="edit",
            extra={"change_set_id": set_id, "staged_versions": confirm_errors},
        )
    return tool_ok({
        "change_set_id": set_id,
        "source": "patch",
        "change_set_status": status,
        "applied": applied_paths,
        "rejected": [op.path for op in rejected],
        "files": [
            {
                "path": item["path"],
                "op": item["op"],
                "backup_version": versions.get(item["path"]),
            }
            for item in written
        ],
    })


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
    path_params = ("path",)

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
    path_params = ("path",)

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

        wl = PathWhitelist(
            workspace=workspace,
            write_roots=ctx.write_roots,
            read_roots=ctx.read_roots,
        )
        try:
            target = wl.resolve_read(rel_path)
        except PathValidationError as exc:
            return err_actionable(
                str(exc),
                received=path,
                expected="a relative directory path inside the workspace",
                fix="use a workspace-relative path (e.g. 'strategies' or '.'); "
                    "absolute paths and '..' escapes are rejected",
                tool="list",
            )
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
    path_params = ("path",)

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
    """精确编辑：片段替换（old_string→new_string）或 patch 批量改（多文件）。

    # ── 工具说明书 ──────────────────────────────
    # 版本: 1.1.0 (G3 patch 编辑, 2026-12-14)
    # 变更: v1.1.0 加可选 patch 参数（*** Begin Patch 批量形态）；
    #       old_string 片段替换路径**逐字不变**
    #
    # ## 用途
    # 两种改法，**二选一**：
    # ① 片段替换：old_string → new_string（唯一匹配；大文件局部改）
    # ② patch 批量改：patch 传 *** Begin Patch 文本，一次改多个文件
    #    （add / update / delete）；全部无冲突才落盘，任一写失败整体回滚。
    #
    # ## 参数
    # - path: 相对 workspace 的文件路径 (① 必填, 限写白名单)
    # - old_string: 要替换的精确原文 (① 必填, 唯一匹配除非 replace_all)
    # - new_string: 替换后的新文本 (① 必填, 可为空串=删除片段)
    # - replace_all: 替换全部出现 (① 默认 false=必须唯一匹配)
    # - patch: freeform patch 文本 (②)；给了 patch 就不要给 path/old_string
    #
    # ## patch 语法
    # *** Begin Patch
    # *** Update File: src/a.py
    # @@ def f():
    #  context line
    # -old line
    # +new line
    # *** Add File: docs/new.md
    # +text
    # *** Delete File: docs/old.md
    # *** End Patch
    #
    # ## 示例
    # {"path": "strategies/m/strategy.py",
    #  "old_string": "PARAMS = {}", "new_string": "PARAMS = {'n': 20}"}
    #
    # ## 边界
    # 写工具 (effects=fs); .py 走 AST 守卫（patch 在应用后逐文件校验）;
    # 写前自动备份原文; patch 上下文按**整行**精确匹配，多处命中不猜 →
    # 冲突并零落盘；不落盘的文件记 rejected，其余作为一组原子落盘。
    #
    # ## 相关工具
    # read_file (取行号与原文); write_file (整文件覆盖)
    # ─────────────────────────────────────────────
    """

    name = "edit"
    description = (
        "精确替换文件片段 (old_string→new_string, 唯一匹配或 replace_all) "
        "或按 patch 文本批量改多文件 (*** Begin Patch, add/update/delete); "
        ".py 做 AST 检查; 写前自动备份。"
    )
    repeatable = True
    # strict=False：path/old_string 与 patch 是**二选一**——strict 会把全部
    # 属性塞进 required，无法表达「二选一」（G3, 2026-12-14）。
    strict = False
    category = "文件"
    effects = frozenset({EFFECT_FS})
    path_params = ("path",)

    @edit_backups.workspace_locked
    def execute(
        self,
        ctx: ToolContext,
        path: str = "",
        old_string: str = "",
        new_string: str = "",
        replace_all: bool = False,
        patch: str = "",
    ) -> str:
        """``patch`` 非空走批量路径；否则走原有片段替换路径（行为不变）。"""
        if ctx.workspace is None:
            return err_actionable(
                "missing workspace context",
                fix="AgentLoop 注入 workspace; 直接调用时传 ctx",
                tool="edit",
            )
        workspace = ctx.workspace

        review = self._consume_patch_review(ctx)
        patch_result = self._dispatch_patch(
            ctx, path, old_string, patch, review=review
        )
        if patch_result is not None:
            return patch_result

        invalid = self._validate_fragment_args(path, old_string, new_string)
        if invalid is not None:
            return invalid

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

    def _validate_fragment_args(self, path, old_string, new_string):
        """片段替换形态的必填校验（返回 error 串；None = 通过）。"""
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
        return None

    # ── G3：patch 批量路径 ──────────────────────────────────────────

    def _dispatch_patch(self, ctx: ToolContext, path, old_string, patch, *, review=None):
        """二选一分流：patch 非空走批量路径（返回 None = 走片段替换路径）。

        ``review`` 是异步前钩子留下的审阅结论（``_PatchReview``）：给它就
        直接按「完整批准集合」落盘，不再重复准备/登记。
        """
        patch_text = patch if isinstance(patch, str) else ""
        if not patch_text.strip():
            return None
        if (isinstance(path, str) and path.strip()) or (
            isinstance(old_string, str) and old_string
        ):
            return err_actionable(
                "pass either 'patch' or 'path'+'old_string', not both",
                fix="call edit with patch='*** Begin Patch ...' only",
                tool="edit",
            )
        if review is not None:
            if review.error is not None:
                return err_actionable(
                    f"patch review unavailable: {review.error}",
                    fix="re-run the turn through the chat approval gateway",
                    tool="edit",
                    extra={"change_set_id": review.change_set.set_id},
                )
            return self._execute_patch(
                ctx, patch_text,
                approved_paths=review.approved,
                prepared=review.prepared,
                change_set=review.change_set,
                store=review.store,
            )
        return self._execute_patch(ctx, patch_text)

    def _execute_patch(
        self,
        ctx: ToolContext,
        patch: str,
        *,
        approved_paths: frozenset[str] | None = None,
        prepared: _PatchPrepared | None = None,
        change_set: ChangeSet | None = None,
        store: ChangeSetStore | None = None,
    ) -> str:
        """准备（零写盘）→ 复核/过滤 → 原子落盘。

        ``approved_paths`` 是**审阅闸接缝**：给定即视为**完整**批准集合。
        ``None`` 在落盘段等于「不按文件过滤 ⇒ 全批准」，所以只批准一部分时
        必须传完整集合（未列入的即拒绝），否则逐文件裁决会退化成全批准。
        ``None`` 的另一含义是「没有审阅闸」——此时按权限层逐文件过滤。

        ``prepared`` / ``change_set`` / ``store`` 由异步前钩子（审阅闸）传入：
        准备与登记只做一次；这里先复核文件在审阅期间未被改动，再落盘。

        准备阶段**零写盘**：语法错 / 路径越界 / 上下文冲突 / AST 不合法都在
        落盘之前返回，因此「整批不落盘并报出冲突位置」是结构保证，不是尽力。
        """
        workspace = ctx.workspace
        if prepared is None:
            prepared, error = _prepare_patch(ctx, patch)
            if error is not None:
                return error
        else:
            stale = _verify_prepared_current(prepared)
            if stale:
                return err_actionable(
                    "patch preview is stale: the files changed while the "
                    "change set awaited review; nothing was written",
                    fix="read the files again and regenerate the patch",
                    tool="edit",
                    extra={"stale": stale, "change_set_id": change_set.set_id},
                )

        plan = prepared.plan
        result = prepared.result

        if approved_paths is None and review_gate.review_required(
            ctx, len(plan.ops)
        ):
            # 同步路径没有等待通道：需要审阅就必须拒绝（fail-closed），
            # 不能按「规则没拦 ⇒ 全批准」静默写盘。
            return err_actionable(
                "patch requires per-file review but this execution path has "
                "no approval channel; nothing was written",
                fix="run the patch through the async agent loop (SSE approval "
                    "gateway), or retry with a single-file edit",
                tool="edit",
                extra={"paths": [op.path for op in plan.ops]},
            )

        approved = (
            approved_paths
            if approved_paths is not None
            else self._approved_patch_paths(ctx, result)
        )
        return _write_patch_atomic(
            ctx, workspace, plan, result, prepared.resolved, prepared.before,
            approved, change_set=change_set, store=store,
        )

    # ── G7：审阅闸（异步前钩子，Q3 拍板）──────────────────────────

    async def apre_execute(self, kwargs, ctx) -> None:
        """patch 的审阅闸：登记变更集 → 等逐文件裁决 → 暂存结论。

        只在「patch 非空 + 有审批网关 + 多文件」时生效；其余情形立即返回，
        ``execute`` 走既有路径（零行为变化）。语法错 / 冲突 / AST 不合法也
        立即返回——由 ``execute`` 给出与既有逐字相同的错误（零写盘）。

        为什么在异步钩子而不是 ``execute`` 里等：``execute`` 跑在事件循环
        线程上，同步等审批会冻住 SSE（审批结果要靠同一个循环送达）⇒ 死锁。
        """
        if ctx is None or getattr(ctx, "workspace", None) is None:
            return
        patch_text = kwargs.get("patch")
        if not isinstance(patch_text, str) or not patch_text.strip():
            return
        if str(kwargs.get("path") or "").strip() or kwargs.get("old_string"):
            return  # 二选一冲突由 execute 报错
        try:
            parsed = parse_patch(patch_text)
        except PatchParseError:
            return  # 语法错由 execute 报（不重复造第二套文案）
        if not review_gate.review_required(ctx, len(parsed.ops)):
            return
        prepared, error = _prepare_patch(ctx, patch_text)
        if error is not None or prepared is None:
            return  # 冲突 / 越界 / AST：由 execute 返回同一个错误（零写盘）

        workspace = ctx.workspace
        by_path = {item.path: item for item in prepared.result.results}
        change_set = _build_patch_change_set(
            ctx, workspace, prepared.plan, by_path, prepared.before, frozenset()
        )
        store = _record_patch_change_set(workspace, change_set)
        emit_change_set(ctx, change_set, "change_set")

        approved, review_error = await review_gate.request_review(ctx, change_set)
        if review_error is not None:
            failed = [change.path for change in change_set.changes]
            _finalize_patch_change_set(
                store, change_set.set_id, [], [], {}, [], SET_FAILED,
                failed=failed,
            )
            emit_change_set(
                ctx, change_set, "change_set_decided", status=SET_FAILED,
                files=_change_set_files(change_set, failed=failed),
            )
            ctx.patch_review = _PatchReview(
                change_set=change_set, store=store, prepared=None,
                approved=frozenset(), error=review_error,
            )
            return
        ctx.patch_review = _PatchReview(
            change_set=change_set, store=store, prepared=prepared,
            approved=approved if approved is not None else frozenset(),
        )

    def _consume_patch_review(self, ctx):
        """取走异步钩子留下的审阅结论（一次性，避免下一次调用误用）。"""
        review = getattr(ctx, "patch_review", None)
        if review is None:
            return None
        ctx.patch_review = None
        return review

    def _approved_patch_paths(self, ctx: ToolContext, result) -> frozenset[str] | None:
        """逐文件权限过滤（Q2）：规则 deny 的文件不进这一批。

        ``None`` = 没有可用 evaluator（直接调用 / 单测）⇒ 不过滤。hard deny 已在
        调用级闸门整批拒绝，走不到这里；这里只处理**可按文件拒绝**的规则 deny。
        """
        evaluator = getattr(ctx, "permission_evaluator", None)
        query = getattr(evaluator, "evaluate_paths", None)
        if query is None:
            return None
        from agentnodes.kernel.permission.schema import PermissionAction

        decisions = query(
            self.name, [item.path for item in result.results], audit=False
        )
        return frozenset(
            path
            for path, decision in decisions.items()
            if decision.action != PermissionAction.DENY
        )

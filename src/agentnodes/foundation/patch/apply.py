"""应用 patch 计划（L4 纯函数）：``PatchPlan`` × 现有内容 → 新内容 + 冲突。

**全或无**：任一文件冲突 ⇒ 整体 ``ok=False``，且不回填任何文件的 new_content
（调用方拿不到「部分可写」的入口）。

**不猜的匹配口径**（设计 §4.2.2 最关键一条）：hunk 的 ``old_lines`` 在当前
文件里做**行级滑窗精确匹配**——不是子串匹配。命中 0 处 → context_not_found；
命中多处 → ambiguous_context（带候选行号）。``@@`` anchor 只在锚点行之后找，
用于消歧；锚点找不到同样算 context_not_found。
"""
from __future__ import annotations

from typing import Callable, Optional

from agentnodes.foundation.patch.model import (
    CHANGE_ADD,
    CHANGE_DELETE,
    CHANGE_UPDATE,
    CONFLICT_AMBIGUOUS_CONTEXT,
    CONFLICT_CONTEXT_NOT_FOUND,
    CONFLICT_DUPLICATE_PATH,
    CONFLICT_FILE_EXISTS,
    CONFLICT_FILE_MISSING,
    ApplyResult,
    Conflict,
    FileOp,
    FileResult,
    Hunk,
    PatchPlan,
)

#: 读某个工作区相对路径的当前内容；None = 文件不存在。
ReadFile = Callable[[str], Optional[str]]


class _HunkError(ValueError):
    def __init__(
        self,
        reason: str,
        detail: str,
        hunk_index: int,
        candidates: tuple[int, ...] = (),
    ) -> None:
        super().__init__(detail)
        self.reason = reason
        self.detail = detail
        self.hunk_index = hunk_index
        self.candidates = candidates


def _anchor_index(
    lines: list[str],
    anchor: str,
    cursor: int,
    hunk_index: int,
    *,
    require_unique: bool = False,
) -> int:
    matches = [i for i in range(cursor, len(lines)) if anchor in lines[i]]
    if require_unique and len(matches) > 1:
        raise _HunkError(
            CONFLICT_AMBIGUOUS_CONTEXT,
            f"anchor {anchor!r} matches {len(matches)} lines; use more context",
            hunk_index,
            tuple(i + 1 for i in matches[:10]),
        )
    if not matches:
        raise _HunkError(
            CONFLICT_CONTEXT_NOT_FOUND,
            f"anchor {anchor!r} not found from line {cursor + 1}",
            hunk_index,
        )
    return matches[0]


def _insert_index(lines: list[str], hunk: Hunk, cursor: int, hunk_index: int) -> int:
    """纯插入 hunk 的落点：anchor 之后，或文件尾（跳过末尾空行哨兵）。"""
    if hunk.anchor:
        return _anchor_index(lines, hunk.anchor, cursor, hunk_index, require_unique=True) + 1
    if lines and lines[-1] == "":
        return len(lines) - 1
    return len(lines)


def _apply_hunks(content: str, op: FileOp) -> tuple[str, int]:
    """按顺序应用 op 的全部 hunk；返回 (新内容, 应用的 hunk 数)。"""
    lines = content.split("\n")
    cursor = 0
    for hunk_index, hunk in enumerate(op.hunks):
        if hunk.old_lines:
            old = list(hunk.old_lines)
            starts = [
                i
                for i in range(cursor, len(lines) - len(old) + 1)
                if lines[i : i + len(old)] == old
            ]
            if hunk.anchor:
                anchor_at = _anchor_index(lines, hunk.anchor, cursor, hunk_index)
                starts = [start for start in starts if start >= anchor_at]
            if not starts:
                raise _HunkError(
                    CONFLICT_CONTEXT_NOT_FOUND,
                    f"hunk context not found from line {cursor + 1} "
                    f"(first line {old[0]!r})",
                    hunk_index,
                )
            if len(starts) > 1:
                raise _HunkError(
                    CONFLICT_AMBIGUOUS_CONTEXT,
                    f"hunk context matches {len(starts)} locations; "
                    "add more context lines or an '@@' anchor",
                    hunk_index,
                    tuple(start + 1 for start in starts[:10]),
                )
            start = starts[0]
            lines[start : start + len(old)] = list(hunk.new_lines)
            cursor = start + len(hunk.new_lines)
        else:
            insert_at = _insert_index(lines, hunk, cursor, hunk_index)
            lines[insert_at:insert_at] = list(hunk.new_lines)
            cursor = insert_at + len(hunk.new_lines)
    return "\n".join(lines), len(op.hunks)


def _file_result(op: FileOp, current: Optional[str]) -> tuple[Optional[FileResult], Optional[Conflict]]:
    """单文件：返回 (结果, 冲突)，二者恰有一个非 None。"""
    if op.kind == CHANGE_ADD:
        if current is not None:
            return None, Conflict(op.path, CONFLICT_FILE_EXISTS, "add target already exists")
        return FileResult(op.path, op.kind, new_content=op.new_content or ""), None
    if op.kind == CHANGE_UPDATE:
        if current is None:
            return None, Conflict(
                op.path, CONFLICT_FILE_MISSING, "update target does not exist"
            )
        try:
            new_content, applied = _apply_hunks(current, op)
        except _HunkError as exc:
            return None, Conflict(
                op.path, exc.reason, exc.detail, exc.hunk_index, exc.candidates
            )
        return FileResult(op.path, op.kind, new_content, applied_hunks=applied), None
    if op.kind == CHANGE_DELETE:
        if current is None:
            return None, Conflict(
                op.path, CONFLICT_FILE_MISSING, "delete target does not exist"
            )
        return FileResult(op.path, op.kind), None
    return None, Conflict(op.path, CONFLICT_CONTEXT_NOT_FOUND, f"unknown op kind {op.kind!r}")


def apply_plan(plan: PatchPlan, read_file: ReadFile) -> ApplyResult:
    """把计划应用到现有内容上；**任一冲突 ⇒ 整体不应用**。"""
    conflicts: list[Conflict] = []
    results: list[FileResult] = []
    seen: dict[str, int] = {}
    for op in plan.ops:
        if op.path in seen:
            conflicts.append(
                Conflict(
                    op.path,
                    CONFLICT_DUPLICATE_PATH,
                    f"path declared twice (patch lines {seen[op.path]} and {op.line})",
                    candidates=(seen[op.path], op.line),
                )
            )
            continue
        seen[op.path] = op.line
        result, conflict = _file_result(op, read_file(op.path))
        if conflict is not None:
            conflicts.append(conflict)
        elif result is not None:
            results.append(result)
    if conflicts:
        # 全或无：冲突时所有文件按「未应用」返回（new_content=None）。
        return ApplyResult(
            ok=False,
            results=tuple(FileResult(op.path, op.kind) for op in plan.ops),
            conflicts=tuple(conflicts),
        )
    return ApplyResult(ok=True, results=tuple(results))

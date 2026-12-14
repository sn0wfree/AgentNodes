"""patch 语法包（L4）：解析 / 应用 / diff 的纯函数集合。

分层：本包属 L4 foundation（``scripts/arch/layer_matrix.py`` 已登记），
L3 的 ``kernel/agent/builtin_tools/file_tools.py`` 消费它。**零 IO**。
"""
from agentnodes.foundation.patch.apply import apply_plan
from agentnodes.foundation.patch.diff import unified_diff
from agentnodes.foundation.patch.grammar import iter_patch_paths, parse_patch
from agentnodes.foundation.patch.model import (
    CHANGE_ADD,
    CHANGE_DELETE,
    CHANGE_KINDS,
    CHANGE_UPDATE,
    CONFLICT_AMBIGUOUS_CONTEXT,
    CONFLICT_CONTEXT_NOT_FOUND,
    CONFLICT_DUPLICATE_PATH,
    CONFLICT_FILE_EXISTS,
    CONFLICT_FILE_MISSING,
    MAX_HUNKS_PER_FILE,
    MAX_PATCH_CHARS,
    MAX_PATCH_FILES,
    ApplyResult,
    Conflict,
    FileOp,
    FileResult,
    Hunk,
    PatchParseError,
    PatchPlan,
)

__all__ = [
    "CHANGE_ADD",
    "CHANGE_DELETE",
    "CHANGE_KINDS",
    "CHANGE_UPDATE",
    "CONFLICT_AMBIGUOUS_CONTEXT",
    "CONFLICT_CONTEXT_NOT_FOUND",
    "CONFLICT_DUPLICATE_PATH",
    "CONFLICT_FILE_EXISTS",
    "CONFLICT_FILE_MISSING",
    "MAX_HUNKS_PER_FILE",
    "MAX_PATCH_CHARS",
    "MAX_PATCH_FILES",
    "ApplyResult",
    "Conflict",
    "FileOp",
    "FileResult",
    "Hunk",
    "PatchParseError",
    "PatchPlan",
    "apply_plan",
    "iter_patch_paths",
    "parse_patch",
    "unified_diff",
]

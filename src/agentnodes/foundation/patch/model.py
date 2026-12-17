"""patch 语法模型（L4）：纯数据 + 冲突/结果契约。

只放数据结构与常量：解析在 ``grammar``，应用在 ``apply``，审阅展示的 diff 在
``diff``。本包**零 IO、零业务语义**（阶段 4 设计方案 §4.2.2：L4 纯函数），
被 L3 的 edit 工具消费。

patch 形态（抄 Codex/OpenCode 的 freeform，**不做 unified diff**）：:

    *** Begin Patch
    *** Add File: path/to/new.py
    +line1
    +line2
    *** Update File: path/to/existing.py
    @@ def some_function():
     context line
    -removed line
    +added line
    *** Delete File: path/to/old.py
    *** End Patch
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

#: 三种文件操作（与变更集的 ``FileChange.op`` 同词表）。
CHANGE_ADD = "add"
CHANGE_UPDATE = "update"
CHANGE_DELETE = "delete"
CHANGE_KINDS = frozenset({CHANGE_ADD, CHANGE_UPDATE, CHANGE_DELETE})

#: 冲突原因码。文案由调用方组装，这里只保证**判定口径**可测。
CONFLICT_FILE_MISSING = "file_missing"
CONFLICT_FILE_EXISTS = "file_exists"
CONFLICT_CONTEXT_NOT_FOUND = "context_not_found"
CONFLICT_AMBIGUOUS_CONTEXT = "ambiguous_context"
CONFLICT_DUPLICATE_PATH = "duplicate_path"

#: 单次 patch 的输入上限（与 ``MAX_READ_CHARS`` 对齐，防 agent 发超大 payload）。
MAX_PATCH_CHARS = 256_000
#: 单次 patch 的文件数上限。
MAX_PATCH_FILES = 64
#: 单文件 hunk 数上限。
MAX_HUNKS_PER_FILE = 200


@dataclass(frozen=True)
class Hunk:
    """一个 ``@@`` 分节：旧行序列 → 新行序列。

    ``old_lines`` = 上下文行 + 删除行（**保持原文相间顺序**）；``new_lines`` =
    上下文行 + 新增行。应用时用 ``old_lines`` 做**行级精确匹配**（不是子串
    匹配），命中 0 处 → ``context_not_found``；命中多处 → ``ambiguous_context``。

    ``anchor`` 是 ``@@`` 之后的文本（Codex 形态，可省略行号）：给了就只在锚点
    行**之后**找，用于消歧。``old_lines`` 为空的 hunk 表示「纯插入」。
    """

    old_lines: tuple[str, ...] = ()
    new_lines: tuple[str, ...] = ()
    anchor: Optional[str] = None
    line: int = 0


@dataclass(frozen=True)
class FileOp:
    """一个文件的变更声明（add 带全文，update 带 hunks，delete 无载荷）。"""

    kind: str
    path: str
    hunks: tuple[Hunk, ...] = ()
    new_content: Optional[str] = None
    line: int = 0


@dataclass(frozen=True)
class PatchPlan:
    """一次 patch 的完整计划（解析产物；**此时不碰盘**）。"""

    ops: tuple[FileOp, ...] = ()
    source_lines: int = 0


@dataclass(frozen=True)
class Conflict:
    """一个冲突点：路径 + 原因码 + 可读细节 + hunk 下标 / 候选行号。"""

    path: str
    reason: str
    detail: str
    hunk_index: int = -1
    candidates: tuple[int, ...] = ()


@dataclass(frozen=True)
class FileResult:
    """一个文件的应用结果（delete 的 ``new_content`` 为 None）。"""

    path: str
    op: str
    new_content: Optional[str] = None
    applied_hunks: int = 0
    conflict: Optional[Conflict] = None


@dataclass(frozen=True)
class ApplyResult:
    """``apply_plan`` 的结果。

    **全或无**：``ok=False`` 时所有 ``new_content`` 都是 None——调用方不得从
    冲突结果里取内容落盘（设计 §4.2.4 第 2 步）。
    """

    ok: bool
    results: tuple[FileResult, ...] = ()
    conflicts: tuple[Conflict, ...] = ()

    @property
    def paths(self) -> tuple[str, ...]:
        return tuple(r.path for r in self.results)


class PatchParseError(ValueError):
    """patch 文本语法错误（带 1-based 行号；抛出时没有任何文件被读写）。"""

    def __init__(self, message: str, *, line: int = 0) -> None:
        super().__init__(f"line {line}: {message}" if line else message)
        self.message = message
        self.line = line

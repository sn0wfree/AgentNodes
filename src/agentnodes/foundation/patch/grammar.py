"""patch 文本解析（L4 纯函数）：文本 → ``PatchPlan``，不碰盘。

语法（freeform，抄 Codex/OpenCode）：

- 首尾必须是 ``*** Begin Patch`` / ``*** End Patch``（允许前后空行）；
- 分节头：``*** Add File: <path>`` / ``*** Update File: <path>`` /
  ``*** Delete File: <path>``；
- add 段内容行必须以 ``+`` 开头（其余前缀是语法错）；
- update 段按 ``@@ [anchor]`` 切 hunk；hunk 内 ` `=上下文、`-`=删除、`+`=新增；
- 纯插入 hunk：只有 `+` 行（无上下文/删除行）——按 anchor 或文件尾插入；
- 空行 = hunk 边界（不参与匹配），单空格行 `" "` = 空上下文行。

**不猜**：路径非法（绝对路径 / `..`）、前缀错、标记缺失、空 hunk 一律
``PatchParseError``（此时零读写）。
"""
from __future__ import annotations

import re
from typing import Optional

from agentnodes.foundation.patch.model import (
    CHANGE_ADD,
    CHANGE_DELETE,
    CHANGE_UPDATE,
    MAX_HUNKS_PER_FILE,
    MAX_PATCH_CHARS,
    MAX_PATCH_FILES,
    FileOp,
    Hunk,
    PatchParseError,
    PatchPlan,
)

BEGIN_MARKER = "*** Begin Patch"
END_MARKER = "*** End Patch"

_SECTION_RE = re.compile(r"^\*\*\* (Add File|Update File|Delete File):\s*(.+?)\s*$")
_KIND_BY_WORD = {
    "Add File": CHANGE_ADD,
    "Update File": CHANGE_UPDATE,
    "Delete File": CHANGE_DELETE,
}
_DRIVE_RE = re.compile(r"^[A-Za-z]:")
#: hunk 行前缀（空格 = 上下文；"-" = 删除；"+" = 新增）。
_HUNK_PREFIXES = " -+"


def _normalise_path(raw: str, *, line: int) -> str:
    """工作区相对 POSIX 路径；绝对路径 / 盘符 / ``..`` 一律语法错。"""
    path = raw.strip().replace("\\", "/")
    while path.startswith("./"):
        path = path[2:]
    if not path:
        raise PatchParseError("empty file path", line=line)
    if path.startswith("/") or _DRIVE_RE.match(path):
        raise PatchParseError(f"absolute paths are not allowed: {raw!r}", line=line)
    parts = path.split("/")
    if any(part == ".." for part in parts):
        raise PatchParseError(f"'..' is not allowed in a patch path: {raw!r}", line=line)
    if any(part in ("", ".") for part in parts):
        raise PatchParseError(f"invalid path segment in {raw!r}", line=line)
    return path


def _finish_hunk(parts: dict, fallback_line: int) -> Hunk:
    old = tuple(parts["old"])
    new = tuple(parts["new"])
    if not old and not new:
        raise PatchParseError("empty hunk", line=parts.get("line") or fallback_line)
    return Hunk(
        old_lines=old,
        new_lines=new,
        anchor=parts.get("anchor"),
        line=parts.get("line") or fallback_line,
    )


def _parse_add(body: list[str], index: int, path: str, start: int) -> tuple[FileOp, int]:
    """add 段：每行必须以 ``+`` 开头；空行是分隔/尾部填充（丢弃）。"""
    header_line = start + 1 + index
    collected: list[Optional[str]] = []
    while index < len(body):
        raw = body[index]
        if _SECTION_RE.match(raw.strip()) or raw.strip() == END_MARKER:
            break
        if raw == "":
            collected.append(None)
        elif raw.startswith("+"):
            collected.append(raw[1:])
        else:
            raise PatchParseError(
                "add-file content lines must start with '+'", line=start + 2 + index
            )
        index += 1
    while collected and collected[-1] is None:
        collected.pop()
    while collected and collected[0] is None:
        collected.pop(0)
    content = "\n".join("" if part is None else part for part in collected)
    if content:
        content += "\n"
    return FileOp(kind=CHANGE_ADD, path=path, new_content=content, line=header_line), index


def _parse_update(
    body: list[str], index: int, path: str, start: int, max_hunks: int
) -> tuple[FileOp, int]:
    """update 段：``@@`` 切 hunk；空行=边界；其余前缀必须是空格/-/+。"""
    header_line = start + 1 + index
    hunks: list[Hunk] = []
    current: Optional[dict] = None
    while index < len(body):
        raw = body[index]
        lineno = start + 2 + index
        if _SECTION_RE.match(raw.strip()):
            break
        if raw.startswith("@@"):
            if current is not None:
                hunks.append(_finish_hunk(current, lineno))
            current = {
                "anchor": raw[2:].strip() or None,
                "old": [],
                "new": [],
                "line": lineno,
            }
        elif raw == "":
            if current is not None:
                hunks.append(_finish_hunk(current, lineno))
                current = None
        elif raw[0] in _HUNK_PREFIXES:
            if current is None:
                current = {"anchor": None, "old": [], "new": [], "line": lineno}
            prefix, text = raw[0], raw[1:]
            if prefix == " ":
                current["old"].append(text)
                current["new"].append(text)
            elif prefix == "-":
                current["old"].append(text)
            else:
                current["new"].append(text)
        else:
            raise PatchParseError(
                "unexpected line in update section (prefix must be ' ', '-', or '+', "
                "or start a new '@@' hunk)",
                line=lineno,
            )
        index += 1
    if current is not None:
        hunks.append(_finish_hunk(current, start + 2 + index))
    if not hunks:
        raise PatchParseError("update section has no hunks", line=header_line)
    if len(hunks) > max_hunks:
        raise PatchParseError(
            f"too many hunks for one file (> {max_hunks})", line=header_line
        )
    return FileOp(kind=CHANGE_UPDATE, path=path, hunks=tuple(hunks), line=header_line), index


def _parse_delete(body: list[str], index: int, path: str, start: int) -> tuple[FileOp, int]:
    """delete 段：不带内容（只允许空行，直到下一分节）。"""
    header_line = start + 1 + index
    while index < len(body):
        raw = body[index]
        if _SECTION_RE.match(raw.strip()) or raw.strip() == END_MARKER:
            break
        if raw.strip():
            raise PatchParseError(
                "delete section must not carry content", line=start + 2 + index
            )
        index += 1
    return FileOp(kind=CHANGE_DELETE, path=path, line=header_line), index


def parse_patch(
    text: str,
    *,
    max_chars: int = MAX_PATCH_CHARS,
    max_files: int = MAX_PATCH_FILES,
    max_hunks: int = MAX_HUNKS_PER_FILE,
) -> PatchPlan:
    """解析 patch 文本。语法错 → ``PatchParseError``（含行号，零读写）。"""
    if not isinstance(text, str) or not text.strip():
        raise PatchParseError("empty patch")
    if len(text) > max_chars:
        raise PatchParseError(f"patch too large: {len(text)} chars > limit {max_chars}")
    lines = text.splitlines()
    first = next((i for i, line in enumerate(lines) if line.strip()), None)
    if first is None or lines[first].strip() != BEGIN_MARKER:
        raise PatchParseError(
            f"missing '{BEGIN_MARKER}' header", line=(first or 0) + 1
        )
    last = next((i for i in range(len(lines) - 1, first, -1) if lines[i].strip()), None)
    if last is None or lines[last].strip() != END_MARKER:
        raise PatchParseError(
            f"missing '{END_MARKER}' trailer", line=len(lines)
        )
    body = lines[first + 1 : last]
    ops: list[FileOp] = []
    index = 0
    while index < len(body):
        raw = body[index]
        lineno = first + 2 + index
        if not raw.strip():
            index += 1
            continue
        match = _SECTION_RE.match(raw.strip())
        if match is None:
            raise PatchParseError(
                "expected '*** Add File:' / '*** Update File:' / "
                "'*** Delete File:'",
                line=lineno,
            )
        kind = _KIND_BY_WORD[match.group(1)]
        path = _normalise_path(match.group(2), line=lineno)
        if kind == CHANGE_ADD:
            op, index = _parse_add(body, index + 1, path, first)
        elif kind == CHANGE_UPDATE:
            op, index = _parse_update(body, index + 1, path, first, max_hunks)
        else:
            op, index = _parse_delete(body, index + 1, path, first)
        ops.append(op)
        if len(ops) > max_files:
            raise PatchParseError(
                f"too many files in one patch (> {max_files})", line=lineno
            )
    if not ops:
        raise PatchParseError("patch contains no file operations", line=first + 1)
    return PatchPlan(ops=tuple(ops), source_lines=len(lines))


def iter_patch_paths(text: str) -> list[tuple[str, str]]:
    """**宽松**扫出 ``(kind, path)`` 列表（权限层用；不校验语法）。

    权限判定必须在**语法解析失败时也能看见**「打算动哪些文件」——否则多文件
    patch 会退化成只判工具名，按路径的 deny 规则整片失效（R-018）。
    """
    if not isinstance(text, str):
        return []
    out: list[tuple[str, str]] = []
    for raw in text.splitlines():
        match = _SECTION_RE.match(raw.strip())
        if match is None:
            continue
        path = match.group(2).strip().replace("\\", "/")
        out.append((_KIND_BY_WORD[match.group(1)], path))
    return out

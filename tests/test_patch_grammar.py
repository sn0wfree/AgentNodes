"""G3 patch 语法解析（L4 foundation）单元测试。

锁定契约：freeform ``*** Begin Patch`` 三分节（add/update/delete）、``@@`` 可省
行号、空白语义（空行=边界 / 单空格=空上下文行）、路径规则（相对 POSIX）、
语法错带行号，以及权限层用的宽松路径扫描（语法坏掉也要看见目标路径）。
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import pytest

from agentnodes.foundation.patch.grammar import iter_patch_paths, parse_patch
from agentnodes.foundation.patch.model import (
    CHANGE_ADD,
    CHANGE_DELETE,
    CHANGE_UPDATE,
    PatchParseError,
)


def _plan(text: str):
    return parse_patch(text)


class TestSections:
    def test_add_file_body(self):
        plan = _plan("*** Begin Patch\n*** Add File: docs/a.md\n+hello\n+world\n*** End Patch")
        assert len(plan.ops) == 1
        op = plan.ops[0]
        assert op.kind == CHANGE_ADD
        assert op.path == "docs/a.md"
        assert op.new_content == "hello\nworld\n"

    def test_update_hunk_keeps_line_order(self):
        text = (
            "*** Begin Patch\n"
            "*** Update File: src/a.py\n"
            "@@ def f():\n"
            " ctx\n"
            "-old\n"
            "+new\n"
            " ctx2\n"
            "*** End Patch"
        )
        op = _plan(text).ops[0]
        assert op.kind == CHANGE_UPDATE
        hunk = op.hunks[0]
        assert hunk.anchor == "def f():"
        assert hunk.old_lines == ("ctx", "old", "ctx2")
        assert hunk.new_lines == ("ctx", "new", "ctx2")

    def test_delete_carries_no_content(self):
        op = _plan("*** Begin Patch\n*** Delete File: a.txt\n*** End Patch").ops[0]
        assert op.kind == CHANGE_DELETE
        assert op.new_content is None
        assert op.hunks == ()

    def test_three_sections_in_one_patch(self):
        text = (
            "*** Begin Patch\n"
            "*** Update File: a.py\n@@\n-x\n+y\n"
            "*** Add File: b.py\n+z\n"
            "*** Delete File: c.py\n"
            "*** End Patch"
        )
        plan = _plan(text)
        assert [op.path for op in plan.ops] == ["a.py", "b.py", "c.py"]
        assert [op.kind for op in plan.ops] == [
            CHANGE_UPDATE,
            CHANGE_ADD,
            CHANGE_DELETE,
        ]

    def test_blank_line_ends_hunk(self):
        text = (
            "*** Begin Patch\n*** Update File: a.txt\n"
            "@@\n a\n b\n\n c\n+d\n"
            "*** End Patch"
        )
        hunks = _plan(text).ops[0].hunks
        assert len(hunks) == 2
        assert hunks[0].old_lines == ("a", "b")
        assert hunks[1].old_lines == ("c",)
        assert hunks[1].new_lines == ("c", "d")

    def test_single_space_is_empty_context_line(self):
        text = "*** Begin Patch\n*** Update File: a.txt\n@@\n \n+x\n*** End Patch"
        hunk = _plan(text).ops[0].hunks[0]
        assert hunk.old_lines == ("",)
        assert hunk.new_lines == ("", "x")

    def test_pure_insert_hunk(self):
        text = "*** Begin Patch\n*** Update File: a.txt\n@@ marker\n+new line\n*** End Patch"
        hunk = _plan(text).ops[0].hunks[0]
        assert hunk.old_lines == ()
        assert hunk.new_lines == ("new line",)


class TestPaths:
    def test_windows_separator_and_dot_prefix_normalised(self):
        plan = _plan("*** Begin Patch\n*** Add File: ./docs\\a.md\n+x\n*** End Patch")
        assert plan.ops[0].path == "docs/a.md"

    @pytest.mark.parametrize(
        "bad",
        ["/abs/a.txt", "C:/a.txt", "../a.txt", "a/../../b.txt", "a//b.txt"],
    )
    def test_illegal_paths_are_syntax_errors(self, bad):
        text = "*** Begin Patch\n*** Add File: " + bad + "\n+x\n*** End Patch"
        with pytest.raises(PatchParseError):
            _plan(text)


class TestSyntaxErrors:
    @pytest.mark.parametrize(
        "text",
        [
            "",
            "   \n",
            "*** Add File: a.txt\n+x\n",
            "*** Begin Patch\n*** Add File: a.txt\n+x\n",
            "*** Begin Patch\n*** End Patch",
            "*** Begin Patch\n*** Update File: a.txt\n\tbad prefix\n*** End Patch",
            "*** Begin Patch\n*** Add File: a.txt\n-no plus\n*** End Patch",
            "*** Begin Patch\n*** Update File: a.txt\n*** End Patch",
            "*** Begin Patch\n*** Delete File: a.txt\ncontent\n*** End Patch",
        ],
    )
    def test_rejected(self, text):
        with pytest.raises(PatchParseError):
            _plan(text)

    def test_error_carries_line_number(self):
        with pytest.raises(PatchParseError) as excinfo:
            _plan("*** Begin Patch\n*** Add File: a.txt\nnot prefixed\n*** End Patch")
        assert excinfo.value.line == 3

    def test_size_limit(self):
        with pytest.raises(PatchParseError):
            parse_patch("*** Begin Patch\n*** Add File: a\n+x\n*** End Patch", max_chars=10)

    def test_file_count_limit(self):
        text = (
            "*** Begin Patch\n"
            + "".join(f"*** Add File: f{index}.txt\n+x\n" for index in range(4))
            + "*** End Patch"
        )
        with pytest.raises(PatchParseError):
            parse_patch(text, max_files=2)


class TestIterPatchPaths:
    def test_extracts_paths_even_when_body_is_broken(self):
        text = (
            "*** Begin Patch\n"
            "*** Update File: src/a.py\n"
            "@@\n- x\n+ y\n"
            "*** Add File: .env\n"
        )
        assert iter_patch_paths(text) == [
            (CHANGE_UPDATE, "src/a.py"),
            (CHANGE_ADD, ".env"),
        ]

    def test_non_patch_text_yields_nothing(self):
        assert iter_patch_paths("--- a\n+++ b\n@@ -1 +1 @@\n") == []

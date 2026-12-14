"""G3 patch 应用器（L4 foundation）单元测试：全或无 + 行级精确匹配。"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from agentnodes.foundation.patch import apply_plan, parse_patch, unified_diff


def _apply(text: str, files: dict):
    return apply_plan(parse_patch(text), files.get)


class TestApplyHappyPath:
    def test_add(self):
        result = _apply("*** Begin Patch\n*** Add File: a.txt\n+hi\n*** End Patch", {})
        assert result.ok
        assert result.results[0].new_content == "hi\n"

    def test_update_replaces_exact_lines(self):
        result = _apply(
            "*** Begin Patch\n*** Update File: a.txt\n@@\n keep\n-old\n+new\n keep2\n"
            "*** End Patch",
            {"a.txt": "keep\nold\nkeep2\n"},
        )
        assert result.ok
        assert result.results[0].new_content == "keep\nnew\nkeep2\n"
        assert result.results[0].applied_hunks == 1

    def test_delete(self):
        result = _apply(
            "*** Begin Patch\n*** Delete File: a.txt\n*** End Patch", {"a.txt": "x\n"}
        )
        assert result.ok
        assert result.results[0].new_content is None

    def test_two_hunks_apply_in_order(self):
        text = (
            "*** Begin Patch\n*** Update File: a.txt\n"
            "@@\n-two\n+TWO\n"
            "@@\n-four\n+FOUR\n"
            "*** End Patch"
        )
        result = _apply(text, {"a.txt": "one\ntwo\nthree\nfour\n"})
        assert result.results[0].new_content == "one\nTWO\nthree\nFOUR\n"

    def test_trailing_newline_state_preserved(self):
        patch = "*** Begin Patch\n*** Update File: a.txt\n@@\n-b\n+B\n*** End Patch"
        assert _apply(patch, {"a.txt": "a\nb"}).results[0].new_content == "a\nB"
        assert _apply(patch, {"a.txt": "a\nb\n"}).results[0].new_content == "a\nB\n"

    def test_pure_insert_at_eof_keeps_final_newline(self):
        result = _apply(
            "*** Begin Patch\n*** Update File: a.txt\n@@\n+tail\n*** End Patch",
            {"a.txt": "a\nb\n"},
        )
        assert result.results[0].new_content == "a\nb\ntail\n"

    def test_pure_insert_after_anchor(self):
        result = _apply(
            "*** Begin Patch\n*** Update File: a.txt\n@@ [section]\n+tail\n*** End Patch",
            {"a.txt": "a\n[section]\nb\n"},
        )
        assert result.results[0].new_content == "a\n[section]\ntail\nb\n"


class TestConflicts:
    def test_context_not_found(self):
        result = _apply(
            "*** Begin Patch\n*** Update File: a.txt\n@@\n-nope\n+y\n*** End Patch",
            {"a.txt": "a\nb\n"},
        )
        assert not result.ok
        assert result.conflicts[0].reason == "context_not_found"
        assert all(item.new_content is None for item in result.results)

    def test_line_level_matching_not_substring(self):
        result = _apply(
            "*** Begin Patch\n*** Update File: a.txt\n@@\n-alp\n+y\n*** End Patch",
            {"a.txt": "alpha\n"},
        )
        assert not result.ok
        assert result.conflicts[0].reason == "context_not_found"

    def test_ambiguous_context_reports_candidates(self):
        result = _apply(
            "*** Begin Patch\n*** Update File: a.txt\n@@\n-same\n+y\n*** End Patch",
            {"a.txt": "same\nmid\nsame\n"},
        )
        assert not result.ok
        conflict = result.conflicts[0]
        assert conflict.reason == "ambiguous_context"
        assert conflict.candidates == (1, 3)

    def test_anchor_disambiguates(self):
        content = "def a():\n    x = 1\n\ndef b():\n    x = 1\n"
        anchored = (
            "*** Begin Patch\n*** Update File: a.py\n@@ def b():\n"
            "-    x = 1\n+    x = 2\n*** End Patch"
        )
        assert _apply(anchored, {"a.py": content}).ok
        unanchored = (
            "*** Begin Patch\n*** Update File: a.py\n@@\n"
            "-    x = 1\n+    x = 2\n*** End Patch"
        )
        assert _apply(unanchored, {"a.py": content}).conflicts[0].reason == (
            "ambiguous_context"
        )

    def test_missing_anchor_is_context_not_found(self):
        result = _apply(
            "*** Begin Patch\n*** Update File: a.py\n@@ no such anchor\n"
            "-x = 1\n+x = 2\n*** End Patch",
            {"a.py": "x = 1\n"},
        )
        assert result.conflicts[0].reason == "context_not_found"

    def test_update_missing_file(self):
        result = _apply(
            "*** Begin Patch\n*** Update File: ghost.txt\n@@\n-a\n+b\n*** End Patch",
            {},
        )
        assert result.conflicts[0].reason == "file_missing"

    def test_delete_missing_file(self):
        result = _apply("*** Begin Patch\n*** Delete File: ghost.txt\n*** End Patch", {})
        assert result.conflicts[0].reason == "file_missing"

    def test_add_existing_file(self):
        result = _apply(
            "*** Begin Patch\n*** Add File: a.txt\n+x\n*** End Patch", {"a.txt": ""}
        )
        assert result.conflicts[0].reason == "file_exists"

    def test_duplicate_path_in_one_patch(self):
        text = (
            "*** Begin Patch\n"
            "*** Add File: a.txt\n+x\n"
            "*** Delete File: a.txt\n"
            "*** End Patch"
        )
        result = _apply(text, {})
        assert not result.ok
        assert result.conflicts[0].reason == "duplicate_path"

    def test_whole_batch_rejected_when_one_conflicts(self):
        text = (
            "*** Begin Patch\n"
            "*** Add File: ok.txt\n+ok\n"
            "*** Update File: ghost.txt\n@@\n-a\n+b\n"
            "*** End Patch"
        )
        result = _apply(text, {})
        assert not result.ok
        assert [item.new_content for item in result.results] == [None, None]


class TestUnifiedDiff:
    def test_diff_has_headers_and_lines(self):
        text = unified_diff("a\n", "b\n", path="a.txt")
        assert "--- a/a.txt" in text
        assert "+++ b/a.txt" in text
        assert "-a" in text and "+b" in text

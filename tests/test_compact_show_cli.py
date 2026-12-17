"""Tests for the `compact show` CLI command."""
from __future__ import annotations

import io
from contextlib import redirect_stdout

from agentnodes.interfaces.cli.commands.compact_show import cmd_compact_show


class TestCompactShow:
    def test_returns_zero_exit_code(self):
        ret = cmd_compact_show()
        assert ret == 0

    def test_output_includes_all_fields(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            cmd_compact_show()
        output = buf.getvalue()
        # Should mention every field
        for field in [
            "enabled",
            "threshold_tokens",
            "compaction_buffer_tokens",
            "microcompact_ratio",
            "llm_summarize_ratio",
            "hard_truncate_ratio",
            "overflow_ratio",
            "microcompact_tool_result_chars",
            "tool_truncate_chars",
            "collapse_keep_recent",
            "preserve_recent_tokens",
            "tail_turns",
            "summary_output_tokens",
            "enable_incremental_summary",
        ]:
            assert field in output, f"Missing field: {field}"

    def test_output_shows_default_ratios(self):
        """Default ratios should match user-specified values."""
        buf = io.StringIO()
        with redirect_stdout(buf):
            cmd_compact_show()
        output = buf.getvalue()
        assert "0.9" in output  # microcompact_ratio
        assert "0.8" in output  # llm_summarize_ratio (opencode-aligned default)
        assert "0.99" in output  # hard_truncate_ratio / overflow_ratio

    def test_output_shows_opencode_defaults(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            cmd_compact_show()
        output = buf.getvalue()
        # opencode-aligned: buffer=20K, summary cap=4096, chars=2K
        assert "20,000" in output
        assert "4,096" in output
        assert "2,000" in output

    def test_sources_table_marks_explicit_default_and_deprecated(self, monkeypatch):
        """M1 · 每项标出生效值来源（显式配置 / 代码默认 / 运行期不读）。"""
        import agentnodes.interfaces.cli.commands.compact_show as mod

        monkeypatch.setattr(
            mod,
            "_raw_compact_section",
            lambda: ("llm.json", {"threshold_tokens": 8000, "collapse_keep_recent": 3}),
        )
        buf = io.StringIO()
        with redirect_stdout(buf):
            cmd_compact_show()
        output = buf.getvalue()
        assert "Effective value sources" in output
        assert "llm.json (explicit)" in output       # 用户写了的
        assert "code default" in output               # 没写的
        assert "deprecated — not read at runtime" in output  # 废弃键

    def test_sources_marks_behavior_axis(self, monkeypatch):
        """行为轴 4 项标出真值源已归基因域（M3 已落地）。"""
        import agentnodes.interfaces.cli.commands.compact_show as mod

        monkeypatch.setattr(mod, "_raw_compact_section", lambda: ("llm.json", {}))
        buf = io.StringIO()
        with redirect_stdout(buf):
            cmd_compact_show()
        output = buf.getvalue()
        assert "behavior-axis" in output
        # 归属说明在表注里（不进 Source 列，避免折行）；表注会按终端宽度折行
        # ⇒ 断言前先去掉所有空白，否则子串可能被折断。
        flat = "".join(output.split())
        assert "已迁往基因域" in flat
        assert "退役" in flat

    def test_sources_marks_behavior_axis_as_gene_domain(self, monkeypatch):
        """M3：行为轴 4 项来源标基因域；文件里写过 ⇒ 标 ignored in file。"""
        import agentnodes.interfaces.cli.commands.compact_show as mod

        monkeypatch.setattr(
            mod,
            "_raw_compact_section",
            lambda: ("llm.json", {"tail_turns": 5}),
        )
        buf = io.StringIO()
        with redirect_stdout(buf):
            cmd_compact_show()
        output = buf.getvalue()
        assert "gene domain" in output
        assert "ignored in file" in output
        # 退役键不再被标成「用户显式配置」
        assert "llm.json (explicit)" not in output

    def test_threshold_tokens_none_shows_derived(self):
        """When threshold_tokens is None, the derived value is shown."""
        buf = io.StringIO()
        with redirect_stdout(buf):
            cmd_compact_show()
        output = buf.getvalue()
        # Should mention the derived threshold
        assert "derived_threshold" in output or "→ derived" in output
        assert "opencode" in output.lower()

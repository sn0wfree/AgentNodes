"""Tests for the 2026-12-29 threshold/overflow-fallback batch:

- trigger = ratio × (window − expected_output from last 3 turns actual新增)
- stuck compaction → truncate oversized tool results (original preserved)
- safety net → stop with visible error, never drop oldest messages
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from agentnodes.foundation.compact_config import CompactConfig
from agentnodes.foundation.utils.token_utils import (
    cjk_char_count,
    content_text_and_image_count,
    estimate_tokens,
    estimate_tokens_weighted,
)
from agentnodes.kernel.agent.compact.core import compact_messages
from agentnodes.kernel.agent.compact.overflow import (
    OVERFLOW_TOOL_RESULT_MAX_CHARS,
    truncate_overflow_tool_results,
)
from agentnodes.kernel.agent.strategy.loop_context import LoopContext
from agentnodes.kernel.agent.strategy.steps.compaction import DefaultCompactionStep


def _tool_pair(content: str, *, call_id: str = "c1"):
    return [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "run tool"},
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {
                    "id": call_id,
                    "type": "function",
                    "function": {"name": "big_tool", "arguments": "{}"},
                }
            ],
        },
        {"role": "tool", "tool_call_id": call_id, "content": content},
    ]


def _reference_tokens(messages):
    """测试参考密度模型（假设，不是真实 tokenizer）：CJK 1.0 token/字，
    其它 0.25 token/字（公开 BPE 经验值）；长空白/重复 run 视为普通字符密度。
    仅用于对比估算误差，不代表任意 provider 的真实 tokenizer 输出。"""
    total = 0.0
    for msg in messages:
        text, images = content_text_and_image_count(msg.get("content"))
        cjk = cjk_char_count(text)
        total += cjk * 1.0 + (len(text) - cjk) * 0.25
        total += images * 256
        for tc in msg.get("tool_calls") or []:
            fn = tc.get("function") or {}
            blob = json.dumps(fn.get("arguments", ""), ensure_ascii=False)
            c = cjk_char_count(blob)
            total += c * 1.0 + (len(blob) - c) * 0.25
        if msg.get("role") == "tool":
            total += 100 * 0.25
    return max(1, int(total))


def _mixed_msgs(body: str, tool_content: str):
    return [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": body},
        {"role": "assistant", "content": "", "tool_calls": [
            {"id": "c1", "type": "function", "function": {"name": "big_tool", "arguments": "{}"}},
        ]},
        {"role": "tool", "tool_call_id": "c1", "content": tool_content},
    ]


_VARIED_CJK_CYCLE = "上下文压缩截断回归测试中英混合密度保守上界估算值"


def _varied_cjk(n: int) -> str:
    """No-runs CJK text (avoids long repeated-char runs in gate tests)."""
    return (_VARIED_CJK_CYCLE * (n // len(_VARIED_CJK_CYCLE) + 1))[:n]


class TestOverflowTruncation:
    def test_truncates_oversized_tool_result_and_preserves_original(self, tmp_path):
        full = "A" * 20_000 + "TAIL"
        original_msgs = _tool_pair(full)
        res = truncate_overflow_tool_results(
            original_msgs,
            threshold_tokens=500,
            session_id="sess-1",
            spill_dir=tmp_path,
        )
        assert len(res.truncated) == 1
        assert res.tokens_after < res.tokens_before
        # original list / original message object untouched
        assert original_msgs[3]["content"] == full
        msg = res.messages[3]
        assert msg["role"] == "tool"
        assert msg["tool_call_id"] == "c1"
        assert msg["content"].startswith("[工具结果已截断以适配上下文]")
        assert "落盘文件:" in msg["content"]
        assert "read_tool_result 路径:" in msg["content"]
        assert "截断前文本长度:" in msg["content"]
        assert "（口径：本次处理拿到的文本长度" in msg["content"]
        # 不得再声称"完整原文/原始全文/仍保存在会话数据库原消息中"
        assert "原始全文" not in msg["content"]
        assert "原始长度" not in msg["content"]
        assert "完整原文" not in msg["content"]
        assert "会话数据库原消息" not in msg["content"]
        assert "不等同于最早原文" in msg["content"]
        assert "预览（前" in msg["content"]
        assert "说明:" in msg["content"]
        assert "TAIL" not in msg["content"]  # preview is prefix only
        # assistant tool_call pairing intact
        assert res.messages[2]["tool_calls"][0]["id"] == "c1"
        # full text spilled to disk
        path = Path(res.truncated[0].path)
        assert path.exists()
        assert path.read_text(encoding="utf-8") == full

    def test_falls_back_to_db_reference_when_spill_unavailable(self, tmp_path):
        full = "B" * 20_000
        res = truncate_overflow_tool_results(
            _tool_pair(full),
            threshold_tokens=500,
            session_id="sess-1",
            spill_dir=tmp_path,
            spiller=lambda *a, **k: None,
        )
        assert len(res.truncated) == 1
        assert res.truncated[0].path == ""
        content = res.messages[3]["content"]
        assert "本次落盘失败，未写入文件" in content
        assert "工具调用 ID: c1" in content
        assert "会话数据库原消息" not in content
        assert "原始全文" not in content

    def test_skips_small_tool_results(self, tmp_path):
        small = "x" * (OVERFLOW_TOOL_RESULT_MAX_CHARS - 10)
        res = truncate_overflow_tool_results(
            _tool_pair(small),
            threshold_tokens=10,
            session_id="sess-1",
            spill_dir=tmp_path,
        )
        assert res.truncated == []
        assert res.messages[3]["content"] == small

    def test_stops_once_under_threshold_largest_first(self, tmp_path):
        big = "X" * 30_000
        medium = "Y" * 6_000
        msgs = [
            {"role": "system", "content": "sys"},
            {"role": "user", "content": "u"},
            {"role": "assistant", "content": "", "tool_calls": [
                {"id": "c1", "type": "function", "function": {"name": "t", "arguments": "{}"}},
                {"id": "c2", "type": "function", "function": {"name": "t", "arguments": "{}"}},
            ]},
            {"role": "tool", "tool_call_id": "c1", "content": big},
            {"role": "tool", "tool_call_id": "c2", "content": medium},
        ]
        before = estimate_tokens(msgs)
        res = truncate_overflow_tool_results(
            msgs,
            threshold_tokens=before - 1_000,  # need to save ~1k tokens
            session_id="sess-1",
            spill_dir=tmp_path,
        )
        assert len(res.truncated) == 1
        assert res.truncated[0].tool_call_id == "c1"
        assert res.tokens_after < before - 1_000
        assert res.messages[4]["content"] == medium


class _FakeStepLoop:
    """Minimal host surface for DefaultCompactionStep policy tests."""

    def __init__(self, *, threshold: int, compact_fn, occupancy_override: int | None = None):
        self.threshold = threshold
        self.compact_fn = compact_fn
        self.occupancy_override = occupancy_override
        self.compact_calls = 0
        self.events: list[tuple[str, dict]] = []
        self.compaction_events: list[tuple] = []
        self.iter_events: list[tuple] = []
        self.session_id = "sess-step"
        self._compaction_stuck = False

    def _resolve_compaction_threshold(self):
        return self.threshold

    def _current_context_occupancy(self, messages):
        if self.occupancy_override is not None:
            return self.occupancy_override
        return estimate_tokens(messages)

    def _invalidate_measured_occupancy(self):
        pass

    async def _amaybe_compact(self, messages):
        self.compact_calls += 1
        return self.compact_fn(messages)

    def _emit(self, event_type, data=None):
        self.events.append((event_type, data or {}))

    def _emit_compaction(self, applied, iteration, result, **kw):
        self.compaction_events.append((applied, iter, result, kw))

    def _emit_iter_start(self, iteration, messages):
        self.iter_events.append((iteration, messages))


def _step_result(loop, ctx):
    step = DefaultCompactionStep()
    step.bind_agent_loop(loop)
    return asyncio.run(step.handle(None, ctx))


class TestMeasuredVsEstimateOverflow:
    def test_truncates_even_when_estimate_under_threshold_but_measured_over(self, tmp_path):
        # estimate_tokens ≈ 2000 (< 10000), measured occupancy = 20000 (> 10000)
        msgs = _tool_pair("T" * 6_000)
        assert estimate_tokens(msgs) < 10_000
        res = truncate_overflow_tool_results(
            msgs,
            threshold_tokens=10_000,
            occupancy_tokens=20_000,
            session_id="sess-m",
            spill_dir=tmp_path,
        )
        assert len(res.truncated) == 1
        assert res.tokens_before == 20_000
        assert res.tokens_after < res.tokens_before

    def test_no_tool_result_measured_over_estimate_under_is_not_success(self):
        # Exact reviewer reproduction: estimate=1000, measured=20000, threshold=10000.
        msgs = [{"role": "user", "content": "U" * 3000}]
        assert estimate_tokens(msgs) == 1000
        ctx = LoopContext(task="t", messages=msgs, iteration=1)
        result = SimpleNamespace(compression_applied=[], finished_reason="stop", error=None)
        ctx.result = result
        loop = _FakeStepLoop(
            threshold=10_000,
            compact_fn=lambda m: (m, []),
            occupancy_override=20_000,
        )
        step_res = _step_result(loop, ctx)
        assert not step_res.success
        assert "context_overflow" in (step_res.error or "")
        assert "20000 >= 10000" in (step_res.error or "")
        assert ctx.should_stop is True
        assert ctx.stop_reason == "context_overflow"
        assert result.finished_reason == "error"
        assert loop._compaction_stuck is True
        failed = [e for e in loop.events if e[0] == "compact_failed"]
        assert failed and failed[-1][1]["stage"] == "overflow"
        assert not [e for e in loop.events if e[0] == "compact_truncated"]
        assert ctx.messages[0]["content"] == "U" * 3000

    def test_measured_over_truncates_then_still_over_emits_truncated_and_fails(self, tmp_path, monkeypatch):
        import agentnodes.kernel.agent.compact.overflow as ov

        monkeypatch.setattr(ov, "default_spill_dir", lambda sid: tmp_path)
        msgs = _tool_pair("T" * 6_000)
        assert estimate_tokens(msgs) < 10_000
        ctx = LoopContext(task="t", messages=msgs, iteration=1)
        result = SimpleNamespace(compression_applied=[], finished_reason="stop", error=None)
        ctx.result = result
        # 阈值取 3_000：截断后保守上界仍不足以降到该阈值以下 → 仍必须失败停机。
        loop = _FakeStepLoop(
            threshold=3_000,
            compact_fn=lambda m: (m, []),
            occupancy_override=20_000,
        )
        step_res = _step_result(loop, ctx)
        events = [e[0] for e in loop.events]
        assert "compact_truncated" in events  # truncation truly executed
        assert "compact_failed" in events
        assert not step_res.success
        assert "context_overflow" in (step_res.error or "")
        assert "本轮已截断 1 条超大工具结果（累计 1 条）" in (step_res.error or "")
        assert ctx.should_stop is True
        assert result.finished_reason == "error"

    def test_mixed_dense_tool_improved_estimate_is_accurate_and_gate_stops_conservatively(self, tmp_path, monkeypatch):
        """英文主体 + 中文工具 50k 字（工具比正文更密，阈值 90k）。

        参考模型值（假设 CJK 1.0 / 其它 0.25 token/字）after≈76.1k < 90k；
        改进后的字符类别估算与参考一致，但保守上界
        ≈125.0k 仍 ≥ 90k → 按密度假设的保守上界停机（残余误停如实断言）。
        旧缩放公式在此报 ~107.6k（高估 ~31.5k）。
        """
        import agentnodes.kernel.agent.compact.overflow as ov

        monkeypatch.setattr(ov, "default_spill_dir", lambda sid: tmp_path)
        msgs = _mixed_msgs("A" * 300_000, "中" * 50_000)
        measured = _reference_tokens(msgs)
        res = truncate_overflow_tool_results(
            msgs, threshold_tokens=90_000, occupancy_tokens=measured,
            session_id="sess-mix-dense", spill_dir=tmp_path,
        )
        ref_after = _reference_tokens(res.messages)
        assert len(res.truncated) == 1
        assert ref_after < 90_000  # 真实可容纳，但保守策略宁可停机
        assert abs(res.tokens_after - ref_after) <= 5  # 改进估算误差≈0
        assert res.tokens_after_upper >= ref_after
        assert res.tokens_after_upper >= 90_000

        ctx = LoopContext(task="t", messages=msgs, iteration=1)
        result = SimpleNamespace(compression_applied=[], finished_reason="stop", error=None)
        ctx.result = result
        loop = _FakeStepLoop(
            threshold=90_000, compact_fn=lambda m: (m, []), occupancy_override=measured,
        )
        step_res = _step_result(loop, ctx)
        names = [e[0] for e in loop.events]
        assert not step_res.success
        assert "context_overflow" in (step_res.error or "")
        assert ctx.should_stop is True
        assert result.finished_reason == "error"
        assert "compact_truncated" in names
        assert "compact_failed" in names
        payload = [e[1] for e in loop.events if e[0] == "compact_truncated"][-1]
        assert payload["tokens_after_upper"] >= 90_000
        assert payload["tokens_after"] < 90_000  # 准确估算 ≠ 放行依据

    def test_mixed_sparse_tool_blocks_under_density_assumption(self, tmp_path, monkeypatch):
        """中文主体 + 英文工具 80k 字（工具比正文更稀，阈值 200k）。

        参考模型值（假设 CJK 1.0 / 其它 0.25 token/字）after≈210.4k ≥ 200k；
        旧缩放公式报 ~167.5k（低估 ~42.8k 会放行
        超限请求），新保守上界 ≥ 阈值 → 按密度假设的保守上界停机。
        """
        import agentnodes.kernel.agent.compact.overflow as ov

        monkeypatch.setattr(ov, "default_spill_dir", lambda sid: tmp_path)
        msgs = _mixed_msgs("中" * 210_000, "B" * 80_000)
        measured = _reference_tokens(msgs)
        res = truncate_overflow_tool_results(
            msgs, threshold_tokens=200_000, occupancy_tokens=measured,
            session_id="sess-mix-sparse", spill_dir=tmp_path,
        )
        ref_after = _reference_tokens(res.messages)
        assert len(res.truncated) == 1
        assert ref_after >= 200_000
        assert abs(res.tokens_after - ref_after) <= 5
        assert res.tokens_after_upper >= ref_after
        assert res.tokens_after_upper >= 200_000

        ctx = LoopContext(task="t", messages=msgs, iteration=1)
        result = SimpleNamespace(compression_applied=[], finished_reason="stop", error=None)
        ctx.result = result
        loop = _FakeStepLoop(
            threshold=200_000, compact_fn=lambda m: (m, []), occupancy_override=measured,
        )
        step_res = _step_result(loop, ctx)
        names = [e[0] for e in loop.events]
        assert not step_res.success
        assert "context_overflow" in (step_res.error or "")
        assert ctx.should_stop is True
        assert ctx.stop_reason == "context_overflow"
        assert result.finished_reason == "error"
        assert "compact_truncated" in names
        assert "compact_failed" in names

    def test_conservative_gate_releases_only_when_upper_bound_under_threshold(self, tmp_path, monkeypatch):
        """同一混合密集场景阈值放宽到 110k：保守上界 ~102.3k < 110k 才允许放行。"""
        import agentnodes.kernel.agent.compact.overflow as ov

        monkeypatch.setattr(ov, "default_spill_dir", lambda sid: tmp_path)
        msgs = _mixed_msgs("A" * 300_000, _varied_cjk(50_000))
        measured = _reference_tokens(msgs)
        res = truncate_overflow_tool_results(
            msgs, threshold_tokens=110_000, occupancy_tokens=measured,
            session_id="sess-mix-ok", spill_dir=tmp_path,
        )
        ref_after = _reference_tokens(res.messages)
        assert res.tokens_after_upper < 110_000
        assert res.tokens_after_upper >= ref_after

        ctx = LoopContext(task="t", messages=msgs, iteration=1)
        ctx.result = SimpleNamespace(compression_applied=[], finished_reason="stop", error=None)
        loop = _FakeStepLoop(
            threshold=110_000, compact_fn=lambda m: (m, []), occupancy_override=measured,
        )
        step_res = _step_result(loop, ctx)
        names = [e[0] for e in loop.events]
        assert step_res.success
        assert "compact_truncated" in names
        assert "compact_failed" not in names
        assert loop._compaction_stuck is True

    def test_blocks_when_reference_after_at_or_above_threshold(self, tmp_path, monkeypatch):
        """多组混合密度：按密度假设的参考模型，after >= 阈值时保守上界也 >= 阈值。"""
        import agentnodes.kernel.agent.compact.overflow as ov

        monkeypatch.setattr(ov, "default_spill_dir", lambda sid: tmp_path)
        scenarios = [
            ("A" * 300_000, "中" * 50_000),
            ("中" * 210_000, "B" * 80_000),
            ("中" * 100_000 + "A" * 100_000, "中" * 20_000 + "B" * 20_000),
        ]
        for n, (body, tool) in enumerate(scenarios):
            msgs = _mixed_msgs(body, tool)
            measured = _reference_tokens(msgs)
            full = truncate_overflow_tool_results(
                msgs, threshold_tokens=1, occupancy_tokens=measured,
                session_id=f"sess-prop-{n}", spill_dir=tmp_path,
            )
            ref_after = _reference_tokens(full.messages)
            for threshold in (ref_after, max(1, ref_after - 1_000)):
                res = truncate_overflow_tool_results(
                    msgs, threshold_tokens=threshold, occupancy_tokens=measured,
                    session_id=f"sess-prop-{n}-{threshold}", spill_dir=tmp_path,
                )
                assert _reference_tokens(res.messages) >= threshold
                assert res.tokens_after_upper >= threshold, (
                    n, threshold, res.tokens_after_upper
                )

    def test_measured_prefix_bounds_delta_pessimistically_and_blocks(self, tmp_path, monkeypatch):
        """实测只覆盖前缀（steering/新工具结果在实测之后）：不得把 delta 当实测。"""
        import agentnodes.kernel.agent.compact.overflow as ov

        monkeypatch.setattr(ov, "default_spill_dir", lambda sid: tmp_path)
        msgs = [
            {"role": "system", "content": "sys"},
            {"role": "user", "content": "hi"},
            {"role": "assistant", "content": "", "tool_calls": [
                {"id": "c1", "type": "function", "function": {"name": "big_tool", "arguments": "{}"}},
            ]},
            {"role": "tool", "tool_call_id": "c1", "content": "中" * 50_000},
        ]
        res = truncate_overflow_tool_results(
            msgs, threshold_tokens=5_000, measured_prefix=(4_500, 2),
            session_id="sess-prefix", spill_dir=tmp_path,
        )
        assert len(res.truncated) == 1
        # 前缀 4500 精确 + delta 占位符悲观上界 → 仍 >= 5000 → 停机
        assert res.tokens_after_upper >= 5_000

        ctx = LoopContext(task="t", messages=msgs, iteration=1)
        ctx.result = SimpleNamespace(compression_applied=[], finished_reason="stop", error=None)
        loop = _FakeStepLoop(threshold=5_000, compact_fn=lambda m: (m, []), occupancy_override=21_200)
        loop._measured_occupancy_prefix = lambda messages: (4_500, 2)
        step_res = _step_result(loop, ctx)
        assert not step_res.success
        assert "context_overflow" in (step_res.error or "")
        assert ctx.should_stop is True


class TestCompactionStepOverflow:
    def test_stuck_truncates_oversized_tool_result_and_emits_notice(self, tmp_path, monkeypatch):
        # route spill into tmp_path under default_spill_dir
        import agentnodes.kernel.agent.compact.overflow as ov

        monkeypatch.setattr(ov, "default_spill_dir", lambda sid: tmp_path)
        tool_result = _varied_cjk(60_000)
        msgs = _tool_pair(tool_result)
        ctx = LoopContext(task="t", messages=msgs, iteration=2)
        result = SimpleNamespace(compression_applied=[])
        ctx.result = result
        loop = _FakeStepLoop(
            threshold=10_000,
            compact_fn=lambda m: (m, []),  # L4 no progress
        )
        step_res = _step_result(loop, ctx)

        assert step_res.success
        assert loop._compaction_stuck is True
        assert loop.compact_calls == 1
        out_msgs = step_res.output["messages"]
        assert len(out_msgs) == len(msgs)
        assert out_msgs[3]["role"] == "tool"
        assert out_msgs[3]["tool_call_id"] == "c1"
        assert out_msgs[3]["content"].startswith("[工具结果已截断以适配上下文]")
        assert "落盘文件:" in out_msgs[3]["content"]
        assert str(tmp_path) in out_msgs[3]["content"]
        # original ctx messages untouched (DB original copy never modified)
        assert ctx.messages[3]["content"] == tool_result
        trunc_events = [e for e in loop.events if e[0] == "compact_truncated"]
        assert len(trunc_events) == 1
        payload = trunc_events[0][1]
        assert payload["count"] == 1
        assert payload["tokens_after"] < payload["tokens_before"]
        assert payload["threshold"] == 10_000

    def test_stuck_flag_skips_l4_retry_in_later_iteration(self, tmp_path, monkeypatch):
        import agentnodes.kernel.agent.compact.overflow as ov

        monkeypatch.setattr(ov, "default_spill_dir", lambda sid: tmp_path)
        msgs = _tool_pair(_varied_cjk(20_000))
        ctx = LoopContext(task="t", messages=msgs, iteration=3)
        ctx.result = SimpleNamespace(compression_applied=[])
        loop = _FakeStepLoop(threshold=5_000, compact_fn=lambda m: (m, []))
        loop._compaction_stuck = True
        step_res = _step_result(loop, ctx)
        assert step_res.success
        assert loop.compact_calls == 0

    def test_progress_but_still_over_repeats_compaction(self):
        calls = {"n": 0}

        def shrinking(messages):
            calls["n"] += 1
            if calls["n"] == 1:
                return [{"role": "user", "content": "x" * 9000}], ["llm_summarize(a)"]
            if calls["n"] == 2:
                return [{"role": "user", "content": "x" * 5000}], ["llm_summarize(b)"]
            return [{"role": "user", "content": "x"}], ["llm_summarize(c)"]

        ctx = LoopContext(task="t", messages=[{"role": "user", "content": "x" * 12000}])
        ctx.result = SimpleNamespace(compression_applied=[])
        loop = _FakeStepLoop(threshold=1000, compact_fn=shrinking)
        step_res = _step_result(loop, ctx)
        assert step_res.success
        assert loop.compact_calls == 3  # no "once per iteration" cap
        assert len(step_res.output["messages"]) == 1
        assert step_res.output["messages"][0]["content"] == "x"

    def test_safety_net_stops_with_error_and_keeps_all_messages(self):
        msgs = [
            {"role": "system", "content": "sys"},
            {"role": "user", "content": "U" * 30_000},  # not a tool result
        ]
        ctx = LoopContext(task="t", messages=msgs, iteration=1)
        result = SimpleNamespace(compression_applied=[], finished_reason="stop", error=None)
        ctx.result = result
        loop = _FakeStepLoop(threshold=500, compact_fn=lambda m: (m, []))
        step_res = _step_result(loop, ctx)

        assert not step_res.success
        assert "context_overflow" in (step_res.error or "")
        assert ctx.should_stop is True
        assert ctx.stop_reason == "context_overflow"
        assert result.finished_reason == "error"
        assert "context_overflow" in (result.error or "")
        failed = [e for e in loop.events if e[0] == "compact_failed"]
        assert failed and failed[-1][1]["stage"] == "overflow"
        assert "本轮无可截断的超大工具结果" in (step_res.error or "")
        assert "0 条" not in (step_res.error or "")
        # no oldest message dropped
        assert len(ctx.messages) == 2
        assert ctx.messages[1]["content"] == "U" * 30_000

    def test_later_round_without_new_truncation_reports_cumulative(self):
        msgs = [
            {"role": "system", "content": "sys"},
            {"role": "user", "content": "U" * 30_000},
        ]
        ctx = LoopContext(task="t", messages=msgs, iteration=2)
        ctx.result = SimpleNamespace(compression_applied=[], finished_reason="stop", error=None)
        loop = _FakeStepLoop(threshold=500, compact_fn=lambda m: (m, []))
        loop._overflow_truncated_total = 2
        step_res = _step_result(loop, ctx)
        err = step_res.error or ""
        assert not step_res.success
        assert "本轮无新增可截断的超大工具结果（累计已截断 2 条）" in err
        assert "本轮已截断 0 条" not in err

    def test_truncation_invalidates_measurement_with_new_messages(self, tmp_path, monkeypatch):
        import agentnodes.kernel.agent.compact.overflow as ov

        monkeypatch.setattr(ov, "default_spill_dir", lambda sid: tmp_path)
        msgs = _tool_pair(_varied_cjk(60_000))
        ctx = LoopContext(task="t", messages=msgs, iteration=1)
        ctx.result = SimpleNamespace(compression_applied=[])
        loop = _FakeStepLoop(threshold=10_000, compact_fn=lambda m: (m, []))
        invalidated: list = []
        loop._invalidate_measured_occupancy = lambda messages=None: invalidated.append(messages)
        step_res = _step_result(loop, ctx)
        assert step_res.success
        assert len(invalidated) == 1
        assert invalidated[0] == step_res.output["messages"]
        assert invalidated[0] is not msgs


class TestFallbackNoMeasurementAndLowDensity:
    def _fallback_loop(self, threshold):
        class _NoMeasurementLoop(_FakeStepLoop):
            def _measured_occupancy_prefix(self, messages):
                return None

        return _NoMeasurementLoop(threshold=threshold, compact_fn=lambda m: (m, []))

    def test_fallback_no_measurement_uses_weighted_safety_factor_not_one_per_char(self, tmp_path, monkeypatch):
        """无新鲜实测：ASCII 约 540k 字（system+user 300k + 工具 240k），阈值 161,500。

        截断 240k 工具后加权估算 ≈75k × 1.5 ≈113k < 161,500 → 必须放行；
        旧回退按全表 1 token/字得 301,393 → 误停。
        """
        import agentnodes.kernel.agent.compact.overflow as ov

        monkeypatch.setattr(ov, "default_spill_dir", lambda sid: tmp_path)
        msgs = _mixed_msgs("A" * 300_000, "a" * 240_000)
        ctx = LoopContext(task="t", messages=msgs, iteration=1)
        result = SimpleNamespace(compression_applied=[], finished_reason="stop", error=None)
        ctx.result = result
        loop = self._fallback_loop(161_500)
        step_res = _step_result(loop, ctx)
        names = [e[0] for e in loop.events]
        assert step_res.success
        assert "compact_truncated" in names
        assert "compact_failed" not in names
        payload = [e[1] for e in loop.events if e[0] == "compact_truncated"][-1]
        assert 70_000 <= payload["tokens_after"] <= 80_000
        assert 105_000 <= payload["tokens_after_upper"] <= 125_000
        assert payload["tokens_after_upper"] < 161_500
        assert "301393" not in str(payload)

    def test_fallback_failure_reports_meaningful_bound_and_estimate(self, tmp_path, monkeypatch):
        import agentnodes.kernel.agent.compact.overflow as ov

        monkeypatch.setattr(ov, "default_spill_dir", lambda sid: tmp_path)
        msgs = _mixed_msgs("A" * 300_000, "a" * 240_000)
        ctx = LoopContext(task="t", messages=msgs, iteration=1)
        result = SimpleNamespace(compression_applied=[], finished_reason="stop", error=None)
        ctx.result = result
        loop = self._fallback_loop(100_000)
        step_res = _step_result(loop, ctx)
        assert not step_res.success
        err = step_res.error or ""
        assert "context_overflow" in err
        assert "保守上界" in err
        assert "估算" in err
        assert "301393" not in err
        m = re.search(r"保守上界 (\d+) >=", err)
        assert m
        upper = int(m.group(1))
        assert 105_000 <= upper <= 125_000
        assert ctx.should_stop is True
        assert result.finished_reason == "error"

    def test_fallback_safety_factor_is_configurable(self, tmp_path):
        msgs = _mixed_msgs("A" * 300_000, "a" * 240_000)
        res_default = truncate_overflow_tool_results(
            msgs, threshold_tokens=161_500, session_id="s", spill_dir=tmp_path,
        )
        res_high = truncate_overflow_tool_results(
            msgs, threshold_tokens=161_500, fallback_safety_factor=3.0,
            session_id="s", spill_dir=tmp_path,
        )
        assert res_default.tokens_after_upper < 161_500
        assert res_high.tokens_after_upper >= 161_500
        assert res_high.tokens_after_upper > res_default.tokens_after_upper

    def test_low_density_whitespace_tool_is_not_released(self, tmp_path, monkeypatch):
        """阈值 919,600 / 实测前缀 (968000,4) / 工具结果 253,500 空格。

        按密度假设的保守上界（run 低密度）仍 >= 阈值 → 停机；不再因
        低估长空白 run 的压缩率而放行超限上下文。
        """
        import agentnodes.kernel.agent.compact.overflow as ov

        monkeypatch.setattr(ov, "default_spill_dir", lambda sid: tmp_path)
        msgs = _tool_pair(" " * 253_500)
        res = truncate_overflow_tool_results(
            msgs, threshold_tokens=919_600, measured_prefix=(968_000, 4),
            session_id="sess-low", spill_dir=tmp_path,
        )
        assert len(res.truncated) == 1
        assert res.tokens_after_upper >= 919_600

        ctx = LoopContext(task="t", messages=msgs, iteration=1)
        result = SimpleNamespace(compression_applied=[], finished_reason="stop", error=None)
        ctx.result = result
        loop = _FakeStepLoop(
            threshold=919_600, compact_fn=lambda m: (m, []), occupancy_override=968_000,
        )
        loop._measured_occupancy_prefix = lambda messages: (968_000, 4)
        step_res = _step_result(loop, ctx)
        assert not step_res.success
        err = step_res.error or ""
        assert "context_overflow" in err
        assert "保守上界" in err
        assert ctx.should_stop is True
        assert ctx.stop_reason == "context_overflow"

    @pytest.mark.parametrize(
        "tool_result",
        [
            " " * 253_500,
            "=" * 253_500,
            ("log line" + " " * 200 + "\n") * 1_200,
            ("idle" + "\t" * 80 + "ok\n") * 2_500,
        ],
    )
    def test_low_density_realistic_content_blocks_under_density_assumption(self, tmp_path, tool_result):
        res = truncate_overflow_tool_results(
            _tool_pair(tool_result), threshold_tokens=919_600,
            measured_prefix=(968_000, 4), session_id="sess-low-var", spill_dir=tmp_path,
        )
        assert len(res.truncated) == 1
        assert res.tokens_after_upper >= 919_600

    def test_run_aware_lower_bound_credits_long_runs_few_tokens(self):
        from agentnodes.kernel.agent.compact.overflow import _lower_bound_text_tokens

        assert _lower_bound_text_tokens(" " * 253_500) == 3_961  # ceil(253500/64)
        assert _lower_bound_text_tokens("=" * 253_500) == 3_961
        assert _lower_bound_text_tokens(_varied_cjk(1_000)) == 500.0

    def test_truncation_scan_runs_off_event_loop_thread(self, tmp_path, monkeypatch):
        import agentnodes.kernel.agent.compact.overflow as ov

        monkeypatch.setattr(ov, "default_spill_dir", lambda sid: tmp_path)
        seen: list[int] = []

        def fake_spill(original, **kwargs):
            seen.append(threading.get_ident())
            return None

        monkeypatch.setattr(ov, "spill_tool_result", fake_spill)
        msgs = _tool_pair(_varied_cjk(60_000))
        ctx = LoopContext(task="t", messages=msgs, iteration=1)
        ctx.result = SimpleNamespace(compression_applied=[])
        loop = _FakeStepLoop(threshold=10_000, compact_fn=lambda m: (m, []))
        main_ident = threading.get_ident()
        step_res = _step_result(loop, ctx)
        assert step_res.success
        assert seen and seen[0] != main_ident


class TestOccupancyAndRecentTurns:
    def _loop(self):
        from agentnodes.foundation.llm import LLMConfig
        from agentnodes.kernel.agent.loop.core import AgentLoop
        from agentnodes.kernel.agent.tools.core import ToolRegistry

        return AgentLoop(
            config=LLMConfig(
                api_key="",
                model_context_tokens=200_000,
                model_max_output_tokens=30_000,
                compact_config=CompactConfig(),
            ),
            registry=ToolRegistry(),
            enable_goal_injection=False,
            enable_memory_injection=False,
            injectors=[],
            on_event=lambda kind, data: None,
        )

    def test_recent_three_turn_peak_drives_threshold(self):
        loop = self._loop()
        loop._recent_turn_tokens = []
        for c in (5000, 3000, 8000, 9000):
            resp = SimpleNamespace(usage={"prompt_tokens": 1000, "completion_tokens": c}, content="")
            loop._record_budget_usage(resp, 0.0)
        assert loop._recent_turn_tokens == [3000, 8000, 9000]
        # peak 9000 -> expected = 13500; 0.95 * (200000 - 13500) = 177175
        assert loop._resolve_compaction_threshold() == 177_175

    def test_tool_calls_only_response_counted_in_recent_additions(self):
        loop = self._loop()
        loop._recent_turn_tokens = []
        resp = SimpleNamespace(
            usage={},
            content="",
            tool_calls=[
                SimpleNamespace(id="c1", name="huge_tool", arguments={"blob": "x" * 3000})
            ],
        )
        loop._record_budget_usage(resp, 0.0)
        assert loop._recent_turn_tokens
        assert loop._recent_turn_tokens[-1] > 500

    def test_measured_prompt_tokens_preferred_for_occupancy(self):
        loop = self._loop()
        base = [{"role": "user", "content": "hi"}]
        loop._measured_prompt_tokens = 50_000
        loop._measured_prompt_msg_count = len(base)
        assert loop._current_context_occupancy(base) == 50_000
        delta = [{"role": "assistant", "content": "x" * 3000}]
        occ = loop._current_context_occupancy(base + delta)
        assert occ == 50_000 + estimate_tokens(delta)
        # stale measurement (messages shrank) -> estimate fallback
        loop._invalidate_measured_occupancy()
        assert loop._current_context_occupancy(base) == estimate_tokens(base)

    def test_measured_prefix_reports_prefix_only_until_invalidated(self):
        loop = self._loop()
        base = [{"role": "user", "content": "hi"}]
        delta = [{"role": "tool", "tool_call_id": "c1", "content": "新" * 1000}]
        loop._measured_prompt_tokens = 50_000
        loop._measured_prompt_msg_count = 1
        assert loop._measured_occupancy_prefix(base) == (50_000, 1)
        assert loop._measured_occupancy_prefix(base + delta) == (50_000, 1)
        loop._invalidate_measured_occupancy(base)
        assert loop._measured_occupancy_prefix(base) is None

    def test_weighted_estimator_distinguishes_cjk_and_ascii_density(self):
        cjk_only = [{"role": "user", "content": "中" * 1000}]
        ascii_only = [{"role": "user", "content": "a" * 1000}]
        assert estimate_tokens_weighted(cjk_only) == 1000
        assert estimate_tokens_weighted(ascii_only) == 250
        assert estimate_tokens_weighted(cjk_only) == 1000
        mixed = [{"role": "user", "content": "中" * 400 + "a" * 400}]
        assert estimate_tokens_weighted(mixed) == 500

    def test_non_streaming_response_notes_measured_prompt_and_count(self):
        loop = self._loop()
        msg_list = [{"role": "user", "content": "hi"}]
        resp = SimpleNamespace(usage={"prompt_tokens": 12_345, "completion_tokens": 100}, content="ok")
        loop._note_llm_response(resp, msg_list)
        assert loop._measured_prompt_tokens == 12_345
        assert loop._measured_prompt_msg_count == 1
        loop._note_llm_response(SimpleNamespace(usage={}, content="ok"), msg_list)
        assert loop._measured_prompt_tokens == 0

    def test_compact_messages_uses_measured_occupancy_override(self):
        msgs = [
            {"role": "user", "content": "q1"},
            {"role": "assistant", "content": "a1"},
            {"role": "user", "content": "q2"},
            {"role": "assistant", "content": "a2"},
        ]
        # tiny true content, but measured occupancy huge => L4 triggers
        mock_llm = SimpleNamespace()
        called = []

        def chat(*a, **k):
            called.append(1)
            return SimpleNamespace(content="## Objective\n- x")

        mock_llm.chat = chat
        cfg = CompactConfig(tail_turns=1, preserve_recent_tokens=1, l4_min_messages=1)
        out, applied, summary, _ = compact_messages(
            msgs, cfg, threshold_tokens=100,
            llm_client=mock_llm, occupancy_tokens=150,
        )
        # mock llm with 2 non-system msgs: tail_turns=1 -> head non-empty
        assert called
        # below threshold via measured occupancy override -> no L4
        called.clear()
        out2, applied2, _, _ = compact_messages(
            msgs, cfg, threshold_tokens=100,
            llm_client=mock_llm, occupancy_tokens=50,
        )
        assert called == []
        assert applied2 == []

    def test_invalidate_with_messages_refreshes_budget_notice_from_fresh_estimate(self, monkeypatch):
        from agentnodes.kernel.agent.context import budget_notice as bn

        loop = self._loop()
        msgs = [
            {"role": "system", "content": "sys"},
            {"role": "user", "content": "hi"},
        ]
        loop._measured_prompt_tokens = 50_000
        loop._measured_prompt_msg_count = len(msgs)
        loop._last_prompt_tokens = 50_000
        assert loop._current_context_occupancy(msgs) == 50_000

        loop._invalidate_measured_occupancy(msgs)
        est = estimate_tokens(msgs)
        assert loop._measured_prompt_tokens == 0
        assert loop._measured_prompt_msg_count == 0
        assert loop._current_context_occupancy(msgs) == est
        assert loop._last_prompt_tokens == est

        monkeypatch.setenv("AGENTNODES_CONTEXT_BUDGET_NOTICE", "1")
        out = loop._messages_for_llm(msgs)
        assert out is not msgs
        text = out[-1]["content"]
        assert bn.BUDGET_MARKER in text
        assert f"used: {est}" in text
        assert "used: 50000" not in text

        # 旧无参调用仍清零瞬态显示值（不再渲染）
        loop._invalidate_measured_occupancy()
        assert loop._last_prompt_tokens == 0
        assert loop._messages_for_llm(msgs) is msgs

class TestToolResultSpillRetentionAndConfig:
    """第一步拍板项：落盘保留期、预览配置、诚实措辞与入口判据统一."""

    def test_config_defaults_and_effective_values(self):
        cfg = CompactConfig()
        assert cfg.overflow_preview_chars == 1_000
        assert cfg.tool_result_retention_days == 7
        assert CompactConfig.effective_overflow_preview_chars(None) == 1_000
        assert CompactConfig.effective_tool_result_retention_days(None) == 7
        custom = CompactConfig(overflow_preview_chars=250, tool_result_retention_days=3)
        assert CompactConfig.effective_overflow_preview_chars(custom) == 250
        assert CompactConfig.effective_tool_result_retention_days(custom) == 3
        bad = CompactConfig(overflow_preview_chars=0, tool_result_retention_days=-1)
        assert CompactConfig.effective_overflow_preview_chars(bad) == 1_000
        # 0 或负数 = 不做过期清理（不是回落到 7）
        assert CompactConfig.effective_tool_result_retention_days(bad) == -1
        zero = CompactConfig(tool_result_retention_days=0)
        assert CompactConfig.effective_tool_result_retention_days(zero) == 0

    def test_preview_chars_comes_from_compact_config(self, tmp_path, monkeypatch):
        import agentnodes.kernel.agent.compact.overflow as ov

        monkeypatch.setattr(ov, "default_spill_dir", lambda sid: tmp_path)
        full = ("lorem ipsum dolor sit amet " * 800)[:20_000]
        msgs = _tool_pair(full)
        loop = _FakeStepLoop(threshold=5_000, compact_fn=lambda m: (m, []))
        loop.cc = CompactConfig(overflow_preview_chars=123)
        ctx = LoopContext(task="t", messages=msgs, iteration=1)
        ctx.result = SimpleNamespace(compression_applied=[])
        step_res = _step_result(loop, ctx)
        assert step_res.success, step_res.error
        content = step_res.output["messages"][3]["content"]
        assert "预览（前 123 字符）:\n" + full[:123] in content
        assert full[:124] not in content

    def test_expired_spill_files_are_pruned_on_spill(self, tmp_path, monkeypatch):
        import agentnodes.kernel.agent.compact.overflow as ov

        root = tmp_path / "tool-results"
        session_dir = root / "sess-step"
        monkeypatch.setattr(ov, "default_spill_dir", lambda sid: session_dir)
        session_dir.mkdir(parents=True)
        old = session_dir / ("old-" + "0" * 16 + ".txt")
        fresh = session_dir / ("new-" + "1" * 16 + ".txt")
        other = session_dir / "notes.txt"
        old.write_text("old", encoding="utf-8")
        fresh.write_text("fresh", encoding="utf-8")
        other.write_text("unrelated", encoding="utf-8")
        old_ts = time.time() - 8 * 86400
        os.utime(old, (old_ts, old_ts))
        os.utime(other, (old_ts, old_ts))

        res = truncate_overflow_tool_results(
            _tool_pair(_varied_cjk(60_000)),
            threshold_tokens=10_000,
            session_id="sess-step",
            retention_days=7,
        )
        assert len(res.truncated) == 1
        assert not old.exists()
        assert fresh.exists()
        assert other.exists(), "非落盘命名文件不得被清理"

    def test_prune_uses_retention_days_and_mtime(self, tmp_path):
        import agentnodes.kernel.agent.compact.overflow as ov

        root = tmp_path / "tool-results"
        sdir = root / "s1"
        sdir.mkdir(parents=True)
        now = 1_000_000_000.0
        expired = sdir / ("a-" + "a" * 16 + ".txt")
        kept = sdir / ("b-" + "b" * 16 + ".txt")
        expired.write_text("x", encoding="utf-8")
        kept.write_text("y", encoding="utf-8")
        os.utime(expired, (now - 8 * 86400, now - 8 * 86400))
        os.utime(kept, (now - 6 * 86400, now - 6 * 86400))
        removed = ov.prune_expired_tool_results(
            root=root, retention_days=7, now=now,
        )
        assert removed == 1
        assert not expired.exists()
        assert kept.exists()
        # 自定义保留期 5 天：6 天前的文件也过期
        removed2 = ov.prune_expired_tool_results(
            root=root, retention_days=5, now=now,
        )
        assert removed2 == 1
        assert not kept.exists()

    def test_delete_session_tool_results_only_removes_target_dir(self, tmp_path, monkeypatch):
        import agentnodes.kernel.agent.compact.overflow as ov

        root = tmp_path / "tool-results"
        monkeypatch.setattr(ov, "tool_results_root", lambda: root)
        d1 = ov.default_spill_dir("s1")
        d2 = ov.default_spill_dir("s2")
        d1.mkdir(parents=True)
        d2.mkdir(parents=True)
        (d1 / ("c1-" + "0" * 16 + ".txt")).write_text("a", encoding="utf-8")
        (d2 / ("c2-" + "0" * 16 + ".txt")).write_text("b", encoding="utf-8")
        assert ov.delete_session_tool_results("s1") is True
        assert not d1.exists()
        assert d2.exists()
        # 幂等
        assert ov.delete_session_tool_results("s1") is False
        assert ov.delete_session_tool_results(None) is False
        assert root.exists()

    def test_run_start_prunes_expired_session_files_without_new_spill(
        self, tmp_path, monkeypatch,
    ):
        """保留期不依赖新落盘：run 开始即清本会话目录里的过期文件。"""
        import agentnodes.kernel.agent.compact.overflow as ov
        from agentnodes.foundation.llm import LLMConfig
        from agentnodes.kernel.agent.loop.core import AgentLoop
        from agentnodes.kernel.agent.tools.core import ToolRegistry

        root = tmp_path / "tool-results"
        monkeypatch.setattr(ov, "tool_results_root", lambda: root)
        session_dir = ov.default_spill_dir("sess-prune")
        session_dir.mkdir(parents=True)
        old = session_dir / ("old-" + "0" * 16 + ".txt")
        fresh = session_dir / ("new-" + "1" * 16 + ".txt")
        unrelated = session_dir / "notes.txt"
        old.write_text("old", encoding="utf-8")
        fresh.write_text("fresh", encoding="utf-8")
        unrelated.write_text("notes", encoding="utf-8")
        old_ts = time.time() - 8 * 86400
        os.utime(old, (old_ts, old_ts))
        os.utime(unrelated, (old_ts, old_ts))

        loop = AgentLoop(
            config=LLMConfig(
                api_key="",
                model_context_tokens=200_000,
                model_max_output_tokens=30_000,
                compact_config=CompactConfig(),
            ),
            registry=ToolRegistry(),
            session_id="sess-prune",
            enable_goal_injection=False,
            enable_memory_injection=False,
            injectors=[],
            on_event=lambda kind, data: None,
        )
        loop._prepare_run("task", None)
        assert not old.exists(), "无新落盘时 run 启动也应清过期落盘文件"
        assert fresh.exists()
        assert unrelated.exists(), "非落盘命名文件不得被清理"

    def test_run_start_uses_configured_retention_days(self, tmp_path, monkeypatch):
        import agentnodes.kernel.agent.compact.overflow as ov
        from agentnodes.foundation.llm import LLMConfig
        from agentnodes.kernel.agent.loop.core import AgentLoop
        from agentnodes.kernel.agent.tools.core import ToolRegistry

        root = tmp_path / "tool-results"
        monkeypatch.setattr(ov, "tool_results_root", lambda: root)
        session_dir = ov.default_spill_dir("sess-ret1")
        session_dir.mkdir(parents=True)
        old = session_dir / ("old-" + "0" * 16 + ".txt")
        fresh = session_dir / ("new-" + "1" * 16 + ".txt")
        old.write_text("old", encoding="utf-8")
        fresh.write_text("fresh", encoding="utf-8")
        old_ts = time.time() - 2 * 86400
        os.utime(old, (old_ts, old_ts))

        loop = AgentLoop(
            config=LLMConfig(
                api_key="",
                model_context_tokens=200_000,
                model_max_output_tokens=30_000,
                compact_config=CompactConfig(tool_result_retention_days=1),
            ),
            registry=ToolRegistry(),
            session_id="sess-ret1",
            enable_goal_injection=False,
            enable_memory_injection=False,
            injectors=[],
            on_event=lambda kind, data: None,
        )
        assert loop.cc.tool_result_retention_days == 1
        loop._prepare_run("task", None)
        assert not old.exists()
        assert fresh.exists()

    def test_service_startup_prunes_all_sessions_without_new_spill(
        self, tmp_path, monkeypatch,
    ):
        """服务/进程启动清一次根目录下所有会话的过期文件（无新落盘）。"""
        import agentnodes.kernel.agent.compact.overflow as ov
        from agentnodes.foundation.llm import LLMConfig
        from agentnodes.interfaces.api import app as api_app

        root = tmp_path / "tool-results"
        monkeypatch.setattr(ov, "tool_results_root", lambda: root)
        monkeypatch.setattr(
            LLMConfig,
            "load",
            classmethod(lambda cls, *a, **k: SimpleNamespace(
                compact_config=CompactConfig(tool_result_retention_days=7),
            )),
        )
        s1 = ov.default_spill_dir("s1")
        s2 = ov.default_spill_dir("s2")
        s1.mkdir(parents=True)
        s2.mkdir(parents=True)
        old1 = s1 / ("old-" + "0" * 16 + ".txt")
        fresh1 = s1 / ("new-" + "1" * 16 + ".txt")
        odd1 = s1 / "notes.txt"
        old2 = s2 / ("old-" + "2" * 16 + ".txt")
        fresh2 = s2 / ("new-" + "3" * 16 + ".txt")
        for p in (old1, fresh1, odd1, old2, fresh2):
            p.write_text("x", encoding="utf-8")
        old_ts = time.time() - 8 * 86400
        for p in (old1, odd1, old2):
            os.utime(p, (old_ts, old_ts))

        api_app._startup_prune_tool_results()

        assert not old1.exists()
        assert not old2.exists()
        assert fresh1.exists() and fresh2.exists()
        assert odd1.exists(), "命名不符的文件不得被清理"

    @pytest.mark.parametrize("retention", [0, -1])
    def test_zero_or_negative_retention_disables_all_cleanup_paths(
        self, tmp_path, monkeypatch, retention,
    ):
        """保留期 0 或负数：落盘顺带清理 / run 开始 / 服务启动三入口一条都不删。"""
        import agentnodes.kernel.agent.compact.overflow as ov
        from agentnodes.foundation.llm import LLMConfig
        from agentnodes.interfaces.api import app as api_app
        from agentnodes.kernel.agent.loop.core import AgentLoop
        from agentnodes.kernel.agent.tools.core import ToolRegistry

        root = tmp_path / "tool-results"
        monkeypatch.setattr(ov, "tool_results_root", lambda: root)

        def _file(session_id: str, name: str, *, age_days: float) -> object:
            d = ov.default_spill_dir(session_id)
            d.mkdir(parents=True, exist_ok=True)
            p = d / name
            p.write_text("x", encoding="utf-8")
            ts = time.time() - age_days * 86400
            os.utime(p, (ts, ts))
            return p

        # 1) 落盘时顺带清理
        spill_old = _file("spill-s", "old-" + "0" * 16 + ".txt", age_days=30)
        spill_fresh = _file("spill-s", "new-" + "1" * 16 + ".txt", age_days=0)
        spill_odd = _file("spill-s", "notes.txt", age_days=30)
        ov.spill_tool_result(
            "new content", session_id="spill-s", tool_call_id="c9",
            retention_days=retention,
        )
        assert spill_old.exists(), "落盘顺带清理不得删过期文件"
        assert spill_fresh.exists()
        assert spill_odd.exists()

        # 2) run 开始清本会话
        run_old = _file("run-s", "old-" + "2" * 16 + ".txt", age_days=30)
        run_fresh = _file("run-s", "new-" + "3" * 16 + ".txt", age_days=0)
        loop = AgentLoop(
            config=LLMConfig(
                api_key="",
                model_context_tokens=200_000,
                model_max_output_tokens=30_000,
                compact_config=CompactConfig(tool_result_retention_days=retention),
            ),
            registry=ToolRegistry(),
            session_id="run-s",
            enable_goal_injection=False,
            enable_memory_injection=False,
            injectors=[],
            on_event=lambda kind, data: None,
        )
        assert loop.cc.tool_result_retention_days == retention
        loop._prepare_run("task", None)
        assert run_old.exists(), "run 开始清理不得删过期文件"
        assert run_fresh.exists()

        # 3) 服务启动清全局
        start_old_1 = _file("start-1", "old-" + "4" * 16 + ".txt", age_days=30)
        start_old_2 = _file("start-2", "old-" + "5" * 16 + ".txt", age_days=30)
        monkeypatch.setattr(
            LLMConfig,
            "load",
            classmethod(lambda cls, *a, **k: SimpleNamespace(
                compact_config=CompactConfig(tool_result_retention_days=retention),
            )),
        )
        api_app._startup_prune_tool_results()
        assert start_old_1.exists(), "服务启动清理不得删过期文件"
        assert start_old_2.exists()

        # 直接调用两个清理入口同样不删
        assert ov.prune_expired_tool_results(retention_days=retention) == 0
        assert ov.prune_expired_session_tool_results("run-s", retention_days=retention) == 0
        assert spill_old.exists() and run_old.exists() and start_old_1.exists()

    def test_truncate_entry_gate_uses_conservative_upper_bound(self):
        """_truncate_if_stuck 入口与放行闸门同口径：保守上界 < 阈值即早停。"""
        msgs = _tool_pair("hello")
        loop = _FakeStepLoop(
            threshold=10_000, compact_fn=lambda m: (m, []), occupancy_override=20_000,
        )
        loop._measured_occupancy_prefix = lambda messages: None  # fallback 模式
        step = DefaultCompactionStep()
        out_msgs, payload, error, current, threshold = step._truncate_if_stuck(
            loop, msgs, [], lambda: 10_000,
        )
        assert out_msgs == msgs
        assert payload is None and error is None
        assert threshold == 10_000
        assert current < 10_000, "早停返回值应是保守上界（低于阈值）而非占用估算"
        assert loop.events == [], "早停不截断、不发事件"


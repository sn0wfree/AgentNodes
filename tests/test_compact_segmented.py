"""Tests for segmented/recursive summary of oversized tool results (2026-12-30 revised).

Order under test: normal L4 summary stuck -> segmented/recursive summary of
oversized tool results -> still over -> truncate oversized tool results ->
still over -> final visible stop.
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from agentnodes.foundation.compact_config import CompactConfig
from agentnodes.foundation.utils.token_utils import estimate_tokens
from agentnodes.kernel.agent.compact.segmented import (
    SEGMENTED_MAX_LLM_CALLS,
    SEGMENTED_MAX_ROUNDS,
    SEGMENTED_SEGMENT_TOKENS,
    summarize_oversized_tool_results,
)
from agentnodes.kernel.agent.strategy.loop_context import LoopContext
from agentnodes.kernel.agent.strategy.steps.compaction import DefaultCompactionStep

_CJK_CYCLE = "上下文压缩截断回归测试中英混合密度保守上界估算值"
_ASCII_CYCLE = (
    "lorem ipsum dolor sit amet consectetur adipiscing elit sed do eiusmod "
    "tempor incididunt ut labore et dolore magna aliqua "
)
SHORT_SUMMARY = "## Objective\n- 简短摘要"


@pytest.fixture(autouse=True)
def _isolate_tool_result_spill(tmp_path, monkeypatch):
    import agentnodes.kernel.agent.compact.overflow as ov

    monkeypatch.setattr(ov, "tool_results_root", lambda: tmp_path / "tool-results")


def _varied_cjk(n: int) -> str:
    return (_CJK_CYCLE * (n // len(_CJK_CYCLE) + 1))[:n]


def _varied_ascii(n: int) -> str:
    return (_ASCII_CYCLE * (n // len(_ASCII_CYCLE) + 1))[:n]


def _tool_pair(tool_content: str, *, call_id: str = "c1"):
    return [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "run tool"},
        {"role": "assistant", "content": "", "tool_calls": [
            {"id": call_id, "type": "function", "function": {"name": "big_tool", "arguments": "{}"}},
        ]},
        {"role": "tool", "tool_call_id": call_id, "content": tool_content},
    ]


class _FakeLLM:
    def __init__(self, content=SHORT_SUMMARY, outputs=None, error_on=None):
        self.content = content
        self.outputs = list(outputs) if outputs is not None else None
        self.error_on = set(error_on or [])
        self.calls = []

    def chat(self, messages, max_tokens=None):
        idx = len(self.calls) + 1
        self.calls.append({"messages": messages, "max_tokens": max_tokens})
        if idx in self.error_on:
            raise RuntimeError(f"llm boom {idx}")
        content = self.outputs.pop(0) if self.outputs else self.content
        return SimpleNamespace(content=content)


class _SegLoop:
    """Fake host for DefaultCompactionStep four-stage tests."""

    def __init__(
        self,
        *,
        threshold,
        occupancy=None,
        occupancy_fn=None,
        compact_fn=None,
        llm=None,
        cc=None,
        model_context_tokens=20_000,
        model_max_output_tokens=4_000,
        measured=True,
    ):
        self.threshold = threshold
        self.occupancy = occupancy
        self.occupancy_fn = occupancy_fn
        self.compact_fn = compact_fn or (lambda m: (m, []))
        self.client = llm
        self.cc = cc or CompactConfig(
            tail_turns=1, compaction_buffer_tokens=2_000, summary_output_tokens=512,
        )
        self.config = SimpleNamespace(
            model_context_tokens=model_context_tokens,
            model_max_output_tokens=model_max_output_tokens,
        )
        self.session_id = "sess-seg"
        self.events = []
        self.compaction_events = []
        self.iter_events = []
        self._compaction_stuck = False
        self._previous_summary = None
        self._overflow_truncated_total = 0
        self._segmented_tool_ids = set()
        self._measured = measured
        self._invalidated = []
        self._measured_occupancy_prefix = self._prefix

    def _prefix(self, messages):
        if not self._measured:
            return None
        if self.occupancy is not None:
            return self.occupancy, len(messages)
        return None

    def _resolve_compaction_threshold(self):
        return self.threshold

    def _current_context_occupancy(self, messages):
        if self.occupancy_fn is not None:
            return self.occupancy_fn(messages)
        if self.occupancy is not None:
            return self.occupancy
        return estimate_tokens(messages)

    def _invalidate_measured_occupancy(self, messages=None):
        self._invalidated.append(messages)

    async def _amaybe_compact(self, messages):
        return self.compact_fn(messages)

    def _emit(self, event_type, data=None):
        self.events.append((event_type, data or {}))

    def _emit_compaction(self, applied, iteration, result, **kw):
        self.compaction_events.append((applied, iteration, result, kw))

    def _emit_iter_start(self, iteration, messages):
        self.iter_events.append((iteration, messages))


def _step_result(loop, ctx):
    step = DefaultCompactionStep()
    step.bind_agent_loop(loop)
    return asyncio.run(step.handle(None, ctx))


def _make_cfg():
    return CompactConfig(
        tail_turns=1, compaction_buffer_tokens=2_000, summary_output_tokens=512,
    )


def _assert_tool_pairs_intact(messages):
    assistant_ids = set()
    tool_ids = set()
    for msg in messages:
        if msg.get("role") == "assistant":
            for tc in msg.get("tool_calls") or []:
                if isinstance(tc, dict) and tc.get("id"):
                    assistant_ids.add(str(tc["id"]))
        if msg.get("role") == "tool":
            tool_ids.add(str(msg.get("tool_call_id")))
    assert tool_ids <= assistant_ids, (tool_ids, assistant_ids)


class _RunLoop:
    """Fake host with realistic per-run measured state (invalidation clears it)."""

    def __init__(
        self, *, threshold, measured_tokens=None, prefix_len=None, llm=None,
        compact_fn=None, cc=None,
    ):
        self.threshold = threshold
        self.session_id = "sess-run"
        self.client = llm
        self.cc = cc or CompactConfig(
            tail_turns=1, compaction_buffer_tokens=2_000, summary_output_tokens=512,
        )
        self.config = SimpleNamespace(
            model_context_tokens=20_000, model_max_output_tokens=4_000,
        )
        self.events = []
        self.compaction_events = []
        self.iter_events = []
        self._compaction_stuck = False
        self._overflow_truncated_total = 0
        self._previous_summary = None
        self._segmented_tool_ids = set()
        self.compact_fn = compact_fn or (lambda m: (m, []))
        self.compactor_calls = 0
        self.measured = (
            (measured_tokens, prefix_len) if measured_tokens is not None else None
        )

    def _measured_occupancy_prefix(self, messages):
        if self.measured is None:
            return None
        tokens, count = self.measured
        if count is None:
            count = len(messages)
        if len(messages) >= count:
            return tokens, count
        return None

    def _current_context_occupancy(self, messages):
        pref = self._measured_occupancy_prefix(messages)
        if pref is None:
            return estimate_tokens(messages)
        tokens, count = pref
        delta = messages[count:]
        return tokens + (estimate_tokens(delta) if delta else 0)

    def _invalidate_measured_occupancy(self, messages=None):
        self.measured = None

    async def _amaybe_compact(self, messages):
        self.compactor_calls += 1
        return self.compact_fn(messages)

    def _resolve_compaction_threshold(self):
        return self.threshold

    def _emit(self, event_type, data=None):
        self.events.append((event_type, data or {}))

    def _emit_compaction(self, applied, iteration, result, **kw):
        self.compaction_events.append((list(applied), iteration, kw))

    def _emit_iter_start(self, iteration, messages):
        self.iter_events.append((iteration, messages))


def _run_iteration(loop, messages, iteration=1):
    ctx = LoopContext(task="t", messages=list(messages), iteration=iteration)
    ctx.result = SimpleNamespace(compression_applied=[], finished_reason="stop", error=None)
    step = DefaultCompactionStep()
    step.bind_agent_loop(loop)
    res = asyncio.run(step.handle(None, ctx))
    return res, ctx


class TestSummarizeToolResults:
    def test_basic_segments_replace_tool_content_only(self):
        big = _varied_ascii(80_000)  # 3 segments at 36k chars/segment
        msgs = _tool_pair(big)
        original = [dict(m) for m in msgs]
        llm = _FakeLLM()
        res = summarize_oversized_tool_results(
            msgs, config=_make_cfg(), llm_client=llm, model_max_output_tokens=4_000,
        )
        assert res.ok, res.error
        assert res.segments == 3
        assert res.calls == 3
        assert res.rounds == 1
        expected_summary = "\n\n".join([SHORT_SUMMARY] * 3)
        assert res.removed_texts == [big]
        out = res.messages[3]
        # 替换内容 = 摘要 + 落盘说明（带落盘路径）
        assert res.added_texts == [out["content"]]
        assert msgs == original  # caller originals untouched
        assert out["role"] == "tool"
        assert out["tool_call_id"] == "c1"
        assert out["content"].startswith(expected_summary)
        assert "落盘文件:" in out["content"]
        assert "read_tool_result 路径:" in out["content"]
        assert str(res.spilled_paths[0]) in out["content"]
        assert "不等同于最早原文" in out["content"]
        assert "完整原文" in out["content"]  # 仅出现在"不是必然的完整原文"的否定句
        assert "不是必然的完整原文" in out["content"]
        assert res.messages[:3] == msgs[:3]
        _assert_tool_pairs_intact(res.messages)
        assert "segmented_tool_summary(targets=1,segments=3,rounds=1,calls=3)" in res.layers[0]
        stages = [e["stage"] for e in res.events]
        assert stages[0] == "start" and stages.count("segment") == 3
        assert "round" in stages

    def test_multiple_oversized_tools_each_summarized(self):
        big_a = _varied_ascii(80_000)
        big_b = _varied_cjk(40_000)
        msgs = [
            {"role": "system", "content": "sys"},
            {"role": "user", "content": "run tools"},
            {"role": "assistant", "content": "", "tool_calls": [
                {"id": "c1", "type": "function", "function": {"name": "t1", "arguments": "{}"}},
                {"id": "c2", "type": "function", "function": {"name": "t2", "arguments": "{}"}},
            ]},
            {"role": "tool", "tool_call_id": "c1", "content": big_a},
            {"role": "tool", "tool_call_id": "c2", "content": big_b},
        ]
        llm = _FakeLLM()
        res = summarize_oversized_tool_results(
            msgs, config=_make_cfg(), llm_client=llm, model_max_output_tokens=4_000,
        )
        assert res.ok, res.error
        assert res.messages[3]["content"].startswith("\n\n".join([SHORT_SUMMARY] * 3))
        assert res.messages[4]["content"].startswith("\n\n".join([SHORT_SUMMARY] * 2))
        assert "落盘文件:" in res.messages[3]["content"]
        assert "落盘文件:" in res.messages[4]["content"]
        assert len(res.spilled_paths) == 2 and all(res.spilled_paths)
        assert res.messages[3]["tool_call_id"] == "c1"
        assert res.messages[4]["tool_call_id"] == "c2"
        assert len(res.removed_texts) == 2
        assert "targets=2" in res.layers[0]
        _assert_tool_pairs_intact(res.messages)

    def test_segment_failure_rolls_back_all_without_partial_summary(self):
        msgs = _tool_pair(_varied_ascii(80_000))
        llm = _FakeLLM(error_on={2})
        res = summarize_oversized_tool_results(
            msgs, config=_make_cfg(), llm_client=llm, model_max_output_tokens=4_000,
        )
        assert not res.ok
        assert "segment 2/3" in (res.error or "")
        assert res.messages == msgs
        assert res.added_texts == [] and res.removed_texts == []
        assert res.calls == 2

    def test_recursive_summary_reduces_long_summary(self):
        msgs = _tool_pair(_varied_ascii(20_000))
        long_summary = "摘要" * 1_500  # 3000 chars CJK ≈1000 tokens > 512 budget
        llm = _FakeLLM(outputs=[long_summary, SHORT_SUMMARY])
        res = summarize_oversized_tool_results(
            msgs, config=_make_cfg(), llm_client=llm, model_max_output_tokens=4_000,
        )
        assert res.ok, res.error
        assert res.rounds == 2
        assert res.calls == 2
        assert res.messages[3]["content"].startswith(SHORT_SUMMARY)
        assert [e["stage"] for e in res.events].count("round") == 2

    def test_recursive_no_progress_stops_bounded(self):
        msgs = _tool_pair(_varied_ascii(20_000))
        long_summary = "摘要" * 10_000
        llm = _FakeLLM(content=long_summary)
        res = summarize_oversized_tool_results(
            msgs, config=_make_cfg(), llm_client=llm, model_max_output_tokens=4_000,
        )
        assert res.ok
        assert res.stop_reason == "no_progress"
        assert res.rounds == 2 <= SEGMENTED_MAX_ROUNDS
        assert res.calls == 2 <= SEGMENTED_MAX_LLM_CALLS
        assert len(llm.calls) == 2

    def test_call_limit_is_bounded_and_rolls_back(self):
        msgs = _tool_pair(_varied_ascii(80_000))
        llm = _FakeLLM()
        res = summarize_oversized_tool_results(
            msgs, config=_make_cfg(), llm_client=llm, model_max_output_tokens=4_000,
            max_llm_calls=1,
        )
        assert not res.ok
        assert res.error == "llm_call_limit"
        assert len(llm.calls) == 1
        assert res.messages == msgs

    def test_no_targets_and_no_llm_client(self):
        small = _tool_pair("x" * 4_000)
        res = summarize_oversized_tool_results(
            small, config=_make_cfg(), llm_client=_FakeLLM(), model_max_output_tokens=4_000,
        )
        assert not res.ok
        assert res.error == "no_oversized_tool_results"
        assert res.stop_reason == "no_targets"
        res2 = summarize_oversized_tool_results(
            _tool_pair(_varied_ascii(80_000)), config=_make_cfg(), llm_client=None,
        )
        assert not res2.ok and res2.error == "no_llm_client"
        assert res2.stop_reason == "no_targets"

    def test_defaults_are_documented_bounds(self):
        assert SEGMENTED_SEGMENT_TOKENS == 12_000
        assert SEGMENTED_MAX_ROUNDS == 3
        assert SEGMENTED_MAX_LLM_CALLS == 24


class TestStepNewOrderStages:
    def test_stage1_normal_compaction_success_skips_fallback(self):
        msgs = _tool_pair(_varied_ascii(80_000))
        shrunk = [msgs[0], {"role": "user", "content": "compacted"}]
        loop = _SegLoop(
            threshold=1_000,
            occupancy_fn=lambda m: estimate_tokens(m),
            compact_fn=lambda m: (shrunk, ["llm_summarize(4->2)"]),
            llm=_FakeLLM(),
        )
        ctx = LoopContext(task="t", messages=msgs, iteration=1)
        ctx.result = SimpleNamespace(compression_applied=[])
        step_res = _step_result(loop, ctx)
        assert step_res.success
        names = [e[0] for e in loop.events]
        assert "compact_segmented" not in names
        assert "compact_truncated" not in names
        assert loop.compaction_events
        assert step_res.output["messages"] == shrunk

    def test_path_a_segmented_drops_under_threshold_no_truncation(self):
        big = _varied_ascii(80_000)
        msgs = _tool_pair(big)
        loop = _SegLoop(threshold=10_000, occupancy=25_000, llm=_FakeLLM())
        ctx = LoopContext(task="t", messages=msgs, iteration=1)
        ctx.result = SimpleNamespace(compression_applied=[])
        step_res = _step_result(loop, ctx)
        assert step_res.success, step_res.error
        names = [e[0] for e in loop.events]
        assert "compact_segmented" in names
        assert "compact_truncated" not in names
        assert "compact_failed" not in names
        seg_events = [e[1] for e in loop.events if e[0] == "compact_segmented"]
        done = seg_events[-1]
        assert done["stage"] == "done"
        assert done["tokens_before"] == 25_000
        assert done["tokens_after_upper"] < 10_000
        assert done["segments"] == 3
        assert done["calls"] == 3
        out_msgs = step_res.output["messages"]
        assert out_msgs[3]["role"] == "tool" and out_msgs[3]["tool_call_id"] == "c1"
        assert out_msgs[3]["content"].startswith("\n\n".join([SHORT_SUMMARY] * 3))
        assert "落盘文件:" in out_msgs[3]["content"]
        assert ctx.messages[3]["content"] == big  # original message copy untouched
        _assert_tool_pairs_intact(out_msgs)
        emitted_layers = [
            layer for applied_layers, *_ in loop.compaction_events for layer in applied_layers
        ]
        assert any("segmented_tool_summary" in layer for layer in emitted_layers)

    def test_path_b_segmented_still_over_then_truncation_drops_under(self):
        big = _varied_ascii(80_000)
        long_summary = "摘" * 1_200  # UB=2400 > placeholder UB → segment gate still over
        msgs = _tool_pair(big)
        loop = _SegLoop(
            threshold=11_000, occupancy=25_000, llm=_FakeLLM(content=long_summary),
        )
        ctx = LoopContext(task="t", messages=msgs, iteration=1)
        ctx.result = SimpleNamespace(compression_applied=[])
        step_res = _step_result(loop, ctx)
        assert step_res.success, step_res.error
        names = [e[0] for e in loop.events]
        assert "compact_segmented" in names
        assert "compact_truncated" in names
        assert "compact_failed" not in names
        assert names.index("compact_segmented") < names.index("compact_truncated")
        seg_failed = [e[1] for e in loop.events if e[0] == "compact_segmented"][-1]
        assert seg_failed["stage"] == "failed"
        assert seg_failed["tokens_after_upper"] >= 11_000
        trunc = [e[1] for e in loop.events if e[0] == "compact_truncated"][-1]
        assert trunc["tokens_after_upper"] < 11_000
        out_msgs = step_res.output["messages"]
        assert out_msgs[3]["role"] == "tool" and out_msgs[3]["tool_call_id"] == "c1"
        assert out_msgs[3]["content"].startswith("[工具结果已截断以适配上下文]")
        assert "落盘文件:" in out_msgs[3]["content"]
        assert "原始全文:" not in out_msgs[3]["content"]
        assert "完整原文" not in out_msgs[3]["content"]
        assert "预览（前" in out_msgs[3]["content"]
        assert ctx.messages[3]["content"] == big
        _assert_tool_pairs_intact(out_msgs)
        emitted_layers = [
            layer for applied_layers, *_ in loop.compaction_events for layer in applied_layers
        ]
        assert not any("segmented_tool_summary" in layer for layer in emitted_layers)

    def test_path_b2_segment_llm_failure_then_truncation_drops_under(self):
        big = _varied_ascii(80_000)
        msgs = _tool_pair(big)
        llm = _FakeLLM(error_on={2})
        loop = _SegLoop(threshold=11_000, occupancy=25_000, llm=llm)
        ctx = LoopContext(task="t", messages=msgs, iteration=1)
        ctx.result = SimpleNamespace(compression_applied=[])
        step_res = _step_result(loop, ctx)
        assert step_res.success, step_res.error
        names = [e[0] for e in loop.events]
        assert "compact_segmented" in names and "compact_truncated" in names
        assert "compact_failed" not in names
        seg_failed = [e[1] for e in loop.events if e[0] == "compact_segmented"][-1]
        assert seg_failed["stage"] == "failed"
        assert "segment 2/3" in (seg_failed["error"] or "")
        assert len(llm.calls) == 2
        out_msgs = step_res.output["messages"]
        assert out_msgs[3]["content"].startswith("[工具结果已截断以适配上下文]")
        assert ctx.messages[3]["content"] == big

    def test_path_c_truncated_still_over_stops_with_final_safety_net(self):
        big = _varied_ascii(80_000)
        msgs = _tool_pair(big)
        loop = _SegLoop(threshold=5_000, occupancy=25_000, llm=_FakeLLM())
        ctx = LoopContext(task="t", messages=msgs, iteration=1)
        result = SimpleNamespace(compression_applied=[], finished_reason="stop", error=None)
        ctx.result = result
        step_res = _step_result(loop, ctx)
        assert not step_res.success
        err = step_res.error or ""
        assert "context_overflow" in err
        assert "保守上界" in err and "估算" in err
        assert "本轮已截断 1 条超大工具结果（累计 1 条）" in err
        assert ctx.should_stop is True and ctx.stop_reason == "context_overflow"
        assert result.finished_reason == "error"
        names = [e[0] for e in loop.events]
        assert "compact_segmented" in names and "compact_truncated" in names
        assert "compact_failed" in names
        seg_failed = [e[1] for e in loop.events if e[0] == "compact_segmented"][-1]
        trunc = [e[1] for e in loop.events if e[0] == "compact_truncated"][-1]
        assert seg_failed["tokens_after_upper"] >= 5_000
        assert trunc["tokens_after_upper"] >= 5_000
        # final error uses the truncation step's post-truncation numbers
        assert f"保守上界 {trunc['tokens_after_upper']} >= 5000 tokens" in err
        assert f"估算 {trunc['tokens_after']} tokens" in err
        assert "context_overflow" in (result.error or "")

    def test_path_c2_long_summary_no_progress_then_truncation_still_over_stops(self):
        big = _varied_ascii(80_000)
        msgs = _tool_pair(big)
        llm = _FakeLLM(content="摘要" * 10_000)
        loop = _SegLoop(threshold=10_000, occupancy=25_000, llm=llm)
        ctx = LoopContext(task="t", messages=msgs, iteration=1)
        ctx.result = SimpleNamespace(compression_applied=[], finished_reason="stop", error=None)
        step_res = _step_result(loop, ctx)
        assert not step_res.success
        assert "context_overflow" in (step_res.error or "")
        seg_failed = [e[1] for e in loop.events if e[0] == "compact_segmented"][-1]
        assert seg_failed["stage"] == "failed"
        assert seg_failed["stop_reason"] == "no_progress"
        assert seg_failed["rounds"] <= SEGMENTED_MAX_ROUNDS
        assert seg_failed["calls"] <= SEGMENTED_MAX_LLM_CALLS
        assert seg_failed["tokens_after_upper"] >= 10_000
        trunc = [e[1] for e in loop.events if e[0] == "compact_truncated"][-1]
        assert trunc["tokens_after_upper"] >= 10_000
        assert f"保守上界 {trunc['tokens_after_upper']} >= 10000 tokens" in (step_res.error or "")
        assert len(llm.calls) == seg_failed["calls"]

    def test_fallback_gate_mode_uses_weighted_safety_recompute(self):
        msgs = _tool_pair(_varied_ascii(80_000))
        loop = _SegLoop(
            threshold=12_000, occupancy=25_000, llm=_FakeLLM(), measured=False,
        )
        ctx = LoopContext(task="t", messages=msgs, iteration=1)
        ctx.result = SimpleNamespace(compression_applied=[])
        step_res = _step_result(loop, ctx)
        assert step_res.success, step_res.error
        done = [e[1] for e in loop.events if e[0] == "compact_segmented"][-1]
        assert done["stage"] == "done"
        assert done["tokens_after_upper"] < 12_000

    def test_event_is_registered_in_chat_passthrough(self):
        from agentnodes.apps.chat.events import STREAM_PASSTHROUGH_KINDS
        from agentnodes.kernel.events.event_v2 import EventType

        assert EventType.COMPACT_SEGMENTED == "compact_segmented"
        assert "compact_segmented" in STREAM_PASSTHROUGH_KINDS


class TestSameRunNoRepeatSegmentation:
    def test_long_summary_not_resegmented_on_later_iterations(self):
        llm = _FakeLLM(content="A" * 4_999)
        msgs = _tool_pair(_varied_ascii(80_000))
        loop = _RunLoop(
            threshold=15_000, measured_tokens=25_000, prefix_len=4, llm=llm,
        )
        res1, _ = _run_iteration(loop, msgs, 1)
        assert res1.success, res1.error
        assert len(llm.calls) == 5
        done1 = [
            d for k, d in loop.events
            if k == "compact_segmented" and d.get("stage") == "done"
        ]
        assert len(done1) == 1
        assert len(loop.compaction_events) == 1
        assert loop._segmented_tool_ids == {"c1"}
        assert loop._compaction_stuck is False
        events_after_iter1 = list(loop.events)
        compaction_after_iter1 = list(loop.compaction_events)
        cur_msgs = list(res1.output["messages"])
        assert cur_msgs[3]["content"].startswith("A" * 4_999)
        assert len(cur_msgs[3]["content"]) > 4_999 > 4_000

        for it in (2, 3):
            res, _ = _run_iteration(loop, cur_msgs, it)
            assert res.success
            assert len(llm.calls) == 5
            assert loop.events == events_after_iter1
            assert loop.compaction_events == compaction_after_iter1
            assert res.output["messages"] == cur_msgs
            assert loop._segmented_tool_ids == {"c1"}

    def test_new_oversized_tool_later_is_segmented_old_summary_skipped(self):
        llm = _FakeLLM(content="A" * 4_999)
        msgs = _tool_pair(_varied_ascii(80_000))
        loop = _RunLoop(
            threshold=15_000, measured_tokens=25_000, prefix_len=4, llm=llm,
        )
        res1, _ = _run_iteration(loop, msgs, 1)
        assert res1.success and len(llm.calls) == 5
        cur_msgs = list(res1.output["messages"])
        old_summary = cur_msgs[3]["content"]
        assert old_summary.startswith("A" * 4_999)

        cur_msgs.append({
            "role": "assistant", "content": "", "tool_calls": [
                {"id": "c2", "type": "function", "function": {"name": "big_tool2", "arguments": "{}"}},
            ],
        })
        cur_msgs.append({
            "role": "tool", "tool_call_id": "c2", "content": _varied_ascii(80_000),
        })
        loop.measured = (25_000, len(cur_msgs))
        llm.content = SHORT_SUMMARY
        before_calls = len(llm.calls)
        before_events = len(loop.events)
        before_compact_events = len(loop.compaction_events)

        res2, _ = _run_iteration(loop, cur_msgs, 2)
        assert res2.success, res2.error
        # stuck cleared after iter1 → normal compaction was re-attempted and got stuck again
        assert loop.compactor_calls >= 2
        assert len(llm.calls) - before_calls == 3  # only new c2's 3 segments
        out = res2.output["messages"]
        assert out[3]["content"] == old_summary  # old summary untouched
        assert out[5]["tool_call_id"] == "c2"
        assert out[5]["content"].startswith("\n\n".join([SHORT_SUMMARY] * 3))
        assert "落盘文件:" in out[5]["content"]
        assert loop._segmented_tool_ids == {"c1", "c2"}
        new_events = [k for k, _ in loop.events[before_events:]]
        assert "compact_segmented" in new_events
        assert "compact_truncated" not in new_events
        assert "compact_failed" not in new_events
        done = [
            d for k, d in loop.events[before_events:]
            if k == "compact_segmented" and d.get("stage") == "done"
        ]
        assert len(done) == 1
        assert done[-1]["targets"] == 1 and done[-1]["segments"] == 3
        assert len(loop.compaction_events) > before_compact_events

    def test_exclude_ids_skips_old_summary_and_processes_new(self):
        llm = _FakeLLM()
        msgs = _tool_pair(_varied_ascii(20_000))
        skipped = summarize_oversized_tool_results(
            msgs, config=_make_cfg(), llm_client=llm, model_max_output_tokens=4_000,
            exclude_tool_call_ids={"c1"},
        )
        assert not skipped.ok
        assert skipped.error == "no_oversized_tool_results"
        assert llm.calls == []
        processed = summarize_oversized_tool_results(
            _tool_pair(_varied_ascii(80_000)), config=_make_cfg(),
            llm_client=llm, model_max_output_tokens=4_000,
            exclude_tool_call_ids={"a-different-id"},
        )
        assert processed.ok
        assert processed.tool_call_ids == ["c1"]

    def test_long_summary_still_over_gate_rolls_back_to_truncation(self):
        llm = _FakeLLM(content="A" * 4_999)
        msgs = _tool_pair(_varied_ascii(80_000))
        loop = _SegLoop(threshold=12_000, occupancy=25_000, llm=llm)
        res, ctx = _run_iteration(loop, msgs, 1)
        assert res.success, res.error
        names = [k for k, _ in loop.events]
        assert "compact_segmented" in names and "compact_truncated" in names
        assert names.index("compact_segmented") < names.index("compact_truncated")
        assert "compact_failed" not in names
        seg_failed = [d for k, d in loop.events if k == "compact_segmented"][-1]
        assert seg_failed["stage"] == "failed"
        assert seg_failed["error"].startswith("still_over_threshold:")
        assert seg_failed["tokens_after_upper"] >= 12_000
        trunc = [d for k, d in loop.events if k == "compact_truncated"][-1]
        assert trunc["tokens_after_upper"] < 12_000
        out = res.output["messages"]
        assert out[3]["content"].startswith("[工具结果已截断以适配上下文]")
        assert "A" * 100 not in out[3]["content"]
        assert ctx.messages[3]["content"] == _varied_ascii(80_000)
        assert loop._segmented_tool_ids == set()

    def test_empty_summary_failure_rolls_back_then_truncates(self):
        llm = _FakeLLM(content="   ")
        msgs = _tool_pair(_varied_ascii(80_000))
        loop = _SegLoop(threshold=11_000, occupancy=25_000, llm=llm)
        res, ctx = _run_iteration(loop, msgs, 1)
        assert res.success, res.error
        names = [k for k, _ in loop.events]
        assert "compact_segmented" in names and "compact_truncated" in names
        assert names.index("compact_segmented") < names.index("compact_truncated")
        assert "compact_failed" not in names
        seg_failed = [d for k, d in loop.events if k == "compact_segmented"][-1]
        assert seg_failed["stage"] == "failed"
        assert "empty summary" in (seg_failed["error"] or "")
        out = res.output["messages"]
        assert out[3]["content"].startswith("[工具结果已截断以适配上下文]")
        assert ctx.messages[3]["content"] == _varied_ascii(80_000)
        assert loop._segmented_tool_ids == set()

    def test_truncated_placeholder_tool_result_is_not_segmented(self):
        from agentnodes.kernel.agent.compact.overflow import OVERFLOW_TRUNCATED_MARKER

        msgs = _tool_pair(OVERFLOW_TRUNCATED_MARKER + "\n" + "x" * 5_000)
        llm = _FakeLLM()
        res = summarize_oversized_tool_results(
            msgs, config=_make_cfg(), llm_client=llm, model_max_output_tokens=4_000,
            exclude_tool_call_ids={"c1"},
        )
        assert not res.ok
        assert res.error == "no_oversized_tool_results"
        assert llm.calls == []
        res2 = summarize_oversized_tool_results(
            msgs, config=_make_cfg(), llm_client=llm, model_max_output_tokens=4_000,
        )
        assert not res2.ok and res2.error == "no_oversized_tool_results"
        assert llm.calls == []


class _CrossIterLoop(_RunLoop):
    """Fake host for cross-iteration checks: forced occupancy + measured prefix."""

    def __init__(self, **kw):
        super().__init__(**kw)
        self.forced_occupancy = None

    def _current_context_occupancy(self, messages):
        if self.forced_occupancy is not None:
            return self.forced_occupancy
        return super()._current_context_occupancy(messages)


class TestCrossIterationTruncationRegression:
    """核对方复现的跨迭代场景：迭代 2 占用低于阈值但保守上界高于阈值。"""

    def test_iter2_truncates_new_tool_without_wasted_segment_calls_or_misstop(self):
        big_ascii = _varied_ascii(60_000)
        msgs = _tool_pair(big_ascii, call_id="c1")
        # 60k ASCII -> 2 segments；第 2 次调用抛错 => 迭代 1 分段失败（run 级失败标记）
        llm = _FakeLLM(error_on={2})
        loop = _CrossIterLoop(
            threshold=30_000, measured_tokens=37_000, prefix_len=4, llm=llm,
        )
        res1, ctx1 = _run_iteration(loop, msgs, 1)
        assert res1.success, res1.error
        assert loop._compaction_stuck is True
        assert loop._segmented_failed is True
        assert len(llm.calls) == 2
        names1 = [k for k, _ in loop.events]
        assert "compact_segmented" in names1 and "compact_truncated" in names1
        cur = list(res1.output["messages"])
        assert cur[3]["content"].startswith("[工具结果已截断以适配上下文]")

        # 迭代 2：新追加一条 20k CJK（约 60KB）超大工具结果。
        # 实测占用 21034 < 阈值 30000；保守上界约 61138 >= 30000。
        cur.append({
            "role": "assistant", "content": "", "tool_calls": [
                {"id": "c2", "type": "function",
                 "function": {"name": "big_tool2", "arguments": "{}"}},
            ],
        })
        cur.append({
            "role": "tool", "tool_call_id": "c2", "content": _varied_cjk(20_000),
        })
        loop.measured = (21_034, 4)
        loop.forced_occupancy = 21_034
        before_calls = len(llm.calls)
        before_seg_events = sum(1 for k, _ in loop.events if k == "compact_segmented")
        before_trunc_events = sum(1 for k, _ in loop.events if k == "compact_truncated")

        res2, ctx2 = _run_iteration(loop, cur, 2)

        assert res2.success, res2.error
        assert ctx2.should_stop is False
        assert ctx2.result.finished_reason != "error"
        out = res2.output["messages"]
        assert out[-1]["tool_call_id"] == "c2"
        assert out[-1]["content"].startswith("[工具结果已截断以适配上下文]")
        assert "截断前文本长度: 20000 字符" in out[-1]["content"]
        # 没有白花的分段 LLM 调用 / segmented 事件（迭代 1 失败后直接截断）
        assert len(llm.calls) == before_calls
        assert sum(1 for k, _ in loop.events if k == "compact_segmented") == before_seg_events
        trunc_events = [d for k, d in loop.events if k == "compact_truncated"]
        assert len(trunc_events) == before_trunc_events + 1
        latest = trunc_events[-1]
        # 旧口径 effective_before < 阈值会导致误停；新口径用保守上界继续截断
        assert latest["tokens_before"] < 30_000
        assert latest["tokens_after_upper"] < 30_000
        assert "compact_failed" not in [k for k, _ in loop.events]
        # stuck 语义：截断成功不清除 stuck；后续迭代不重试常规 L4
        assert loop._compaction_stuck is True
        assert loop.compactor_calls == 1


class TestSegmentedSpillAndEarlyStop:
    def test_segmented_summary_spills_received_text_and_references_path(
        self, tmp_path,
    ):
        big = _varied_ascii(80_000)
        msgs = _tool_pair(big, call_id="c1")
        res = summarize_oversized_tool_results(
            msgs,
            config=_make_cfg(),
            llm_client=_FakeLLM(),
            model_max_output_tokens=4_000,
            session_id="sess-spill",
        )
        assert res.ok, res.error
        assert len(res.spilled_paths) == 1 and res.spilled_paths[0]
        spilled = Path(res.spilled_paths[0])
        assert spilled.is_file()
        assert spilled.read_text(encoding="utf-8") == big
        # 落盘路径写进替换进上下文的内容
        content = res.messages[3]["content"]
        assert str(spilled) in content
        assert spilled.name in content
        assert "read_tool_result 路径:" in content
        # read_tool_result：本会话可读回落盘文本，其他会话读不到
        from agentnodes.kernel.agent.builtin_tools.tool_result_tools import (
            ReadToolResultTool,
        )
        from agentnodes.kernel.agent.tools.core import ToolContext

        tool = ReadToolResultTool()
        own = json.loads(tool.execute(
            ctx=ToolContext(session_id="sess-spill"), path=spilled.name,
        ))
        assert own["status"] == "ok"
        assert own["content"] == big[:4_000]
        assert own["truncated"] is True
        other = json.loads(tool.execute(
            ctx=ToolContext(session_id="other-session"), path=spilled.name,
        ))
        assert other["status"] == "error"

    def test_spill_keeps_what_step_received_not_full_original_marker(self):
        """拿到的若已是上游截断副本，落盘与说明如实描述（不称完整原文）。"""
        big = _varied_ascii(80_000)
        msgs = _tool_pair(big)
        res = summarize_oversized_tool_results(
            msgs,
            config=_make_cfg(),
            llm_client=_FakeLLM(),
            model_max_output_tokens=4_000,
            session_id="sess-honest",
        )
        assert res.ok, res.error
        content = res.messages[3]["content"]
        assert "本次处理文本长度: 80000 字符" in content
        assert "口径：分段前拿到的这份文本" in content
        assert "原始全文" not in content
        assert "原始长度" not in content
        assert "完整原文未修改" not in content
        assert "仍保存在会话数据库原消息中" not in content
        assert "不是必然的完整原文" in content

    def test_early_stop_on_conservative_upper_before_segmentation(self):
        """进入分段前按保守上界早停：占用>=阈值但保守上界<阈值 → 不分段/不截断/无事件。"""
        small_msgs = _tool_pair("small tool output")
        llm = _FakeLLM()
        loop = _SegLoop(
            threshold=10_000,
            occupancy_fn=lambda m: 20_000,  # 触发口径占用 >= 阈值 → 进入 stuck 流程
            llm=llm,
            measured=False,  # fallback 基线：保守上界 = 加权估算 × 1.5
        )
        ctx = LoopContext(task="t", messages=small_msgs, iteration=1)
        ctx.result = SimpleNamespace(compression_applied=[], finished_reason="stop", error=None)
        step_res = _step_result(loop, ctx)
        assert step_res.success, step_res.error
        names = [e[0] for e in loop.events]
        assert "compact_segmented" not in names
        assert "compact_truncated" not in names
        assert "compact_failed" not in names
        assert llm.calls == []
        # 早停时放行（不报错、不改消息）
        assert step_res.output["messages"] == small_msgs

    def test_over_upper_gate_still_enters_segmentation(self):
        loop = _SegLoop(
            threshold=10_000,
            occupancy_fn=lambda m: 20_000,
            llm=_FakeLLM(),
            measured=False,
        )
        msgs = _tool_pair(_varied_ascii(80_000))
        ctx = LoopContext(task="t", messages=msgs, iteration=1)
        ctx.result = SimpleNamespace(compression_applied=[], finished_reason="stop", error=None)
        step_res = _step_result(loop, ctx)
        assert step_res.success, step_res.error  # 保守上界 30k >= 10k → 正常进入分段
        assert "compact_segmented" in [e[0] for e in loop.events]

"""Default CompactionStep（B2-① T2 已迁 handle 协议）.

Drives context compression at the start of each iteration. Wraps the
async compaction entry ``_amaybe_compact``（内部 ``to_thread`` 跑同步核心，
并持有 per-session 压缩锁）.

Threshold policy (2026-12-29):
    l4_threshold = llm_summarize_ratio × (window − expected_output)
    expected_output = clamp(1.5 × peak(last 3 turns actual新增), 4000, max_output)
Checked at EVERY iteration start, without a per-turn "compact at most once" cap.

After compaction, emits ``_emit_compaction`` / ``_emit_iter_start``.
Per-iteration context injection (todos, goal continuation, etc.) is
handled by the ``ContextInjector`` chain in ``AgentLoop._injectors``.

压不动后的处理（2026-12-30 最终顺序）：
    - 压缩后仍超线且本次无进展 → 本轮不再重压（loop._compaction_stuck=True）；
    - 先对超大工具结果做分段/递归摘要：本次拿到的文本落盘到
      <数据目录>/tool-results/<会话>/，只替换喂给模型的副本为带落盘路径的摘要，
      工具调用配对保留；同一 run 已摘要过的工具结果不重复分段；分段摘要
      成功降下来后清除 stuck，让后续占用再升高时常规摘要可重新尝试；同一 run
      分段摘要一旦失败（结果 not ok），后续迭代不再重复花 LLM 调用，直接走截断；
    - 分段后仍超线（或分段失败回滚）→ 对超限工具结果做截断：本次文本落盘，
      LLM 副本替换为「落盘路径 + 预览 + 截断说明」（不称其为完整原文），
      emit compact_truncated；截断成功**不清除** stuck（stuck 只在分段摘要成功
      或新 run 复位），后续迭代仍走本 stuck 流程，不重试常规 L4 摘要；
    - 截断后仍超线 → 最后安全网：停止本轮、报可见错误（compact_failed + 失败
      结果），不静默空转、不丢最旧消息。
"""

from __future__ import annotations

import asyncio
from typing import Any

from agentnodes.foundation.compact_config import CompactConfig
from agentnodes.foundation.utils.token_utils import (
    estimate_tokens,
    estimate_tokens_weighted,
)
from agentnodes.kernel.agent._core_types import StepHandler, StepResult
from agentnodes.kernel.agent.compact.overflow import (
    conservative_gate_after_tool_summaries,
    current_gate_upper,
    truncate_overflow_tool_results,
)
from agentnodes.kernel.agent.strategy.loop_context import LoopContext


class DefaultCompactionStep(StepHandler):
    """Context compression + overflow fallback + per-iteration observability."""

    @property
    def name(self) -> str:
        return "compaction"

    # ── small host helpers ────────────────────────────────────────────

    @staticmethod
    def _occupancy(loop: Any, messages: list[dict[str, Any]]) -> int:
        fn: Any = getattr(loop, "_current_context_occupancy", None)
        if callable(fn):
            try:
                value: Any = fn(messages)
                return int(value)
            except Exception:  # noqa: BLE001  占用解析失败时回退到字符估算不阻断压缩流程
                pass
        return estimate_tokens(messages)

    @staticmethod
    def _invalidate(loop: Any, messages: list[dict[str, Any]] | None = None) -> None:
        fn = getattr(loop, "_invalidate_measured_occupancy", None)
        if callable(fn):
            try:
                fn(messages)
            except TypeError:  # 兼容不带参数旧替身
                fn()

    @staticmethod
    def _mark_stuck(loop: Any) -> None:
        try:
            loop._compaction_stuck = True
        except Exception:  # noqa: BLE001  只读测试替身忽略写入冻结标记不影响当前判定结果
            pass

    @staticmethod
    def _emit_event(loop: Any, event_type: str, payload: dict[str, Any]) -> None:
        emit = getattr(loop, "_emit", None)
        if not callable(emit):
            return
        try:
            emit(event_type, payload)
        except Exception:  # noqa: BLE001  观测事件发射失败不阻断压缩结果或停机流程
            pass

    def _emit_failed(
        self, loop: Any, stage: str, error: str,
        *, tokens: int | None = None, threshold: int | None = None,
    ) -> None:
        payload: dict[str, Any] = {"stage": stage, "error": error}
        if tokens is not None:
            payload["tokens"] = tokens
        if threshold is not None:
            payload["threshold"] = threshold
        self._emit_event(loop, "compact_failed", payload)

    async def _handle_legacy(self, loop: Any, ctx: LoopContext) -> StepResult:
        """轻量替身（旧测试）：保持单次调用 + 事件形状，不走新策略。"""
        messages, applied = await loop._amaybe_compact(ctx.messages)
        if applied:
            tokens_after = estimate_tokens(messages)
            try:
                loop._emit_compaction(
                    applied, ctx.iteration, ctx.result,
                    tokens_after=tokens_after,
                )
            except TypeError:  # 旧测试替身签名不带 tokens_after
                loop._emit_compaction(applied, ctx.iteration, ctx.result)
        loop._emit_iter_start(ctx.iteration, messages)
        ctx.metadata["compaction_applied"] = applied
        return StepResult.ok({"messages": messages, "applied": applied})

    async def _compact_until_stable(
        self, loop: Any, messages: list[dict[str, Any]], resolve_threshold: Any,
    ) -> tuple[list[dict[str, Any]], list[str], bool]:
        """每轮迭代开头检查并压缩；有进展但超线可连续压，无进展则标记卡住。"""
        applied: list[str] = []
        stuck = bool(getattr(loop, "_compaction_stuck", False))
        if stuck:
            return messages, applied, True
        while True:
            threshold = int(resolve_threshold())
            before = self._occupancy(loop, messages)
            before_est = estimate_tokens(messages)
            new_messages, layer_applied = await loop._amaybe_compact(messages)
            if layer_applied:
                applied.extend(layer_applied)
                messages = new_messages
            after_est = estimate_tokens(messages)
            after_occ = self._occupancy(loop, messages)
            if not layer_applied:
                if threshold > 0 and before >= threshold:
                    self._mark_stuck(loop)
                    stuck = True
                break
            if after_est >= before_est:
                if threshold > 0 and after_occ >= threshold:
                    self._mark_stuck(loop)
                    stuck = True
                break
            if threshold <= 0 or after_occ < threshold:
                break
        return messages, applied, stuck

    def _truncate_if_stuck(
        self, loop: Any, messages: list[dict[str, Any]], applied: list[str],
        resolve_threshold: Any,
    ) -> tuple[list[dict[str, Any]], dict[str, Any] | None, str | None, int, int]:
        threshold = int(resolve_threshold())
        # 与触发口径同源：实测优先、估算兜底（不能在 applied 后切回纯估算）。
        current = self._occupancy(loop, messages)
        baseline_kwargs, _mode = self._baseline_kwargs(loop, messages, current)
        # 入口判据与放行闸门统一：都看保守上界（prev_upper < threshold 时
        # 不截断、不发事件、不白做一次分段尝试）。
        prev_upper = current_gate_upper(messages, **baseline_kwargs)
        if threshold <= 0 or prev_upper < threshold:
            return messages, None, None, prev_upper, threshold
        cc = getattr(loop, "cc", None)
        kwargs: dict[str, Any] = {
            "threshold_tokens": threshold,
            "session_id": getattr(loop, "session_id", None),
            "preview_chars": CompactConfig.effective_overflow_preview_chars(cc),
            "retention_days": CompactConfig.effective_tool_result_retention_days(cc),
        }
        kwargs.update(baseline_kwargs)
        # 真实 loop 无新鲜实测时不传估算值；truncate 用“加权估算 × 安全系数”
        # 作为回退基线（按密度假设的保守上界，不冒充实测）
        trunc = truncate_overflow_tool_results(messages, **kwargs)
        messages = trunc.messages
        current = trunc.tokens_after_upper
        est_after = trunc.tokens_after
        this_round = len(trunc.truncated)
        cumulative = int(getattr(loop, "_overflow_truncated_total", 0) or 0) + this_round
        if this_round:
            try:
                loop._overflow_truncated_total = cumulative
            except Exception:  # noqa: BLE001  只读测试替身忽略累计计数写入失败不影响本轮结果
                pass
        payload: dict[str, Any] | None = None
        if trunc.truncated:
            self._invalidate(loop, messages)
            payload = {
                "count": this_round,
                "total_count": cumulative,
                "tool_call_ids": [t.tool_call_id for t in trunc.truncated],
                "tokens_before": trunc.tokens_before,
                "tokens_after": trunc.tokens_after,
                "tokens_after_upper": trunc.tokens_after_upper,
                "threshold": threshold,
            }
        if current < threshold:
            return messages, payload, None, current, threshold
        if this_round > 0:
            trunc_note = f"本轮已截断 {this_round} 条超大工具结果（累计 {cumulative} 条）"
        elif cumulative > 0:
            trunc_note = f"本轮无新增可截断的超大工具结果（累计已截断 {cumulative} 条）"
        else:
            trunc_note = "本轮无可截断的超大工具结果"
        error = (
            f"context_overflow: 上下文压缩后仍超出阈值 "
            f"(保守上界 {current} >= {threshold} tokens，估算 {est_after} tokens)，"
            f"{trunc_note}，仍无法容纳；已停止本轮，未丢弃历史消息"
        )
        return messages, payload, error, current, threshold

    @staticmethod
    def _baseline_kwargs(
        loop: Any, messages: list[dict[str, Any]], current: int,
    ) -> tuple[dict[str, Any], str]:
        prefix = None
        prefix_fn = getattr(loop, "_measured_occupancy_prefix", None)
        has_prefix_api = callable(prefix_fn)
        if has_prefix_api:
            try:
                prefix = prefix_fn(messages)
            except Exception:  # noqa: BLE001  实测前缀解析失败按无实测走保守上界
                prefix = None
        if prefix is not None:
            return {"measured_prefix": prefix}, "measured"
        if not has_prefix_api:
            # 旧测试替身/直接调用契约：_current_context_occupancy 返回值视为整表实测基线
            return {"occupancy_tokens": current}, "measured"
        return {}, "fallback"

    @staticmethod
    def _segment_compress(loop: Any, messages: list[dict[str, Any]]):
        from agentnodes.kernel.agent.compact.segmented import (
            summarize_oversized_tool_results,
        )

        cc = getattr(loop, "cc", None)
        config = cc or CompactConfig()
        model_cfg = getattr(loop, "config", None)
        return summarize_oversized_tool_results(
            messages,
            config=config,
            llm_client=getattr(loop, "client", None),
            model_max_output_tokens=getattr(model_cfg, "model_max_output_tokens", None),
            exclude_tool_call_ids=getattr(loop, "_segmented_tool_ids", None),
            session_id=getattr(loop, "session_id", None),
            retention_days=CompactConfig.effective_tool_result_retention_days(cc),
        )

    @staticmethod
    def _mark_context_failure(ctx: LoopContext, error: str, applied: list[str]) -> None:
        result = ctx.result
        if result is not None:
            try:
                result.finished_reason = "error"
                result.error = error
            except Exception:  # noqa: BLE001  冻结的结果对象写入失败时忽略字段补齐
                pass
        ctx.should_stop = True
        ctx.stop_reason = "context_overflow"
        ctx.metadata["compaction_applied"] = applied

    async def _attempt_segment_summary(
        self, loop: Any, ctx: LoopContext, messages: list[dict[str, Any]],
        prev_upper: int, threshold: int, gate_mode: str,
    ):
        seg_result = await asyncio.to_thread(self._segment_compress, loop, messages)
        seg_attempted = seg_result.ok or (
            seg_result.stop_reason != "no_targets"
            and seg_result.error not in ("no_llm_client", "no_oversized_tool_results")
        )
        if seg_attempted and not seg_result.ok:
            # 同一 run 分段摘要失败一次后不再重复花 LLM 调用，直接走截断。
            try:
                loop._segmented_failed = True
            except Exception:  # noqa: BLE001  只读测试替身忽略状态写入不影响当前结果
                pass
        seg_upper = None
        seg_est = estimate_tokens_weighted(seg_result.messages)
        if seg_result.ok:
            seg_upper = conservative_gate_after_tool_summaries(
                previous_upper=prev_upper,
                removed_texts=seg_result.removed_texts,
                added_texts=seg_result.added_texts,
                new_messages=seg_result.messages,
                gate_mode=gate_mode,
            )
        seg_ok = seg_upper is not None and seg_upper < threshold
        if seg_attempted:
            for ev in seg_result.events:
                self._emit_event(loop, "compact_segmented", {
                    **ev, "iteration": ctx.iteration, "threshold": threshold,
                })
            fail_reason = None if seg_ok else (
                seg_result.error
                or f"still_over_threshold: 保守上界 {seg_upper} >= {threshold}"
            )
            self._emit_event(loop, "compact_segmented", {
                "stage": "done" if seg_ok else "failed",
                "iteration": ctx.iteration,
                "targets": len(seg_result.removed_texts),
                "rounds": seg_result.rounds,
                "segments": seg_result.segments,
                "calls": seg_result.calls,
                "stop_reason": seg_result.stop_reason,
                "tokens_before": prev_upper,
                "tokens_after": seg_est,
                "tokens_after_upper": seg_upper if seg_upper is not None else prev_upper,
                "threshold": threshold,
                "error": fail_reason,
            })
        return seg_result, seg_ok, seg_upper

    def _apply_segment_summary(
        self, loop: Any, messages: list[dict[str, Any]], applied: list[str], seg_result: Any,
    ) -> list[dict[str, Any]]:
        messages = seg_result.messages
        applied.extend(seg_result.layers)
        self._invalidate(loop, messages)
        try:
            loop._compaction_stuck = False
            loop._segmented_failed = False
        except Exception:  # noqa: BLE001  只读测试替身忽略状态复位不影响当前放行
            pass
        try:
            seen = getattr(loop, "_segmented_tool_ids", None)
            if not isinstance(seen, set):
                seen = set()
                loop._segmented_tool_ids = seen
            seen.update(seg_result.tool_call_ids)
        except Exception:  # noqa: BLE001  只读测试替身忽略来源记录不影响当前放行
            pass
        return messages

    async def _run_stuck_pipeline(
        self, loop: Any, ctx: LoopContext, messages: list[dict[str, Any]],
        applied: list[str], resolve_threshold: Any,
    ) -> tuple[list[dict[str, Any]], list[str], str | None, int, int]:
        current = self._occupancy(loop, messages)
        threshold = int(resolve_threshold())
        baseline_kwargs, gate_mode = self._baseline_kwargs(loop, messages, current)
        prev_upper = current_gate_upper(messages, **baseline_kwargs)
        if threshold <= 0 or prev_upper < threshold:
            # 已低于阈值：不再分段/截断，也不重复发任何事件
            return messages, applied, None, prev_upper, threshold
        # ① 先对超大工具结果做分段/递归摘要（失败或仍超线则回滚到分段前状态）。
        # 同一 run 早前分段已失败时跳过 LLM 重试，直接进入截断（避免白花调用）。
        if getattr(loop, "_segmented_failed", False):
            seg_result = None
            seg_ok = False
            seg_upper = None
        else:
            seg_result, seg_ok, seg_upper = await self._attempt_segment_summary(
                loop, ctx, messages, prev_upper, threshold, gate_mode,
            )
        if seg_ok and seg_result is not None and seg_upper is not None:
            messages = self._apply_segment_summary(loop, messages, applied, seg_result)
            return messages, applied, None, seg_upper, threshold
        # ② 分段后仍超线/失败：回滚分段并用截断（落盘/路径/预览/提示）
        messages, trunc_payload, error, current, threshold = await asyncio.to_thread(
            self._truncate_if_stuck, loop, messages, applied, resolve_threshold,
        )
        if trunc_payload is not None:
            self._emit_event(loop, "compact_truncated", trunc_payload)
        return messages, applied, error, current, threshold

    # ── entrypoint ────────────────────────────────────────────────────

    async def handle(self, input: Any, ctx: LoopContext) -> StepResult:
        loop = self._loop
        if loop is None:
            return StepResult.ok({"messages": list(ctx.messages), "applied": []})
        resolve_threshold = getattr(loop, "_resolve_compaction_threshold", None)
        if not callable(resolve_threshold):
            return await self._handle_legacy(loop, ctx)

        messages, applied, stuck = await self._compact_until_stable(
            loop, list(ctx.messages), resolve_threshold,
        )
        if stuck:
            messages, applied, error, current, threshold = await self._run_stuck_pipeline(
                loop, ctx, messages, applied, resolve_threshold,
            )
            if error is not None:
                self._emit_failed(
                    loop, "overflow", error,
                    tokens=current, threshold=threshold,
                )
                self._mark_context_failure(ctx, error, applied)
                return StepResult.fail(error)

        if applied:
            loop._emit_compaction(
                applied, ctx.iteration, ctx.result,
                tokens_after=estimate_tokens(messages),
            )
        loop._emit_iter_start(ctx.iteration, messages)
        ctx.metadata["compaction_applied"] = applied
        return StepResult.ok({"messages": messages, "applied": applied})


__all__ = ["DefaultCompactionStep"]

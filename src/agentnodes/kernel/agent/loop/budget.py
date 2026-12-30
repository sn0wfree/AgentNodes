"""运行前装配、迭代预算与收尾读数（从 AgentLoop 拆出，W-split）。

AgentLoopBudgetMixin：_prepare_run 组装 full_task/messages/result，三维预算记账
（tokens/prompt/completion/cost），上下文预算提示，压缩事件与终态指标读数。
"""
from __future__ import annotations

import json
import time
from typing import Any

from agentnodes.kernel.agent.context import budget_notice as _budget_notice
from agentnodes.kernel.agent.context.core import estimate_tokens
from agentnodes.kernel.agent.loop import endings as _end
from agentnodes.kernel.agent.loop.result import LoopResult


class AgentLoopBudgetMixin:
    """Host surface：由 AgentLoop 提供。"""

    max_iterations: int
    session_id: Any
    context_hub: Any
    context_builder: Any
    registry: Any
    _strategy: Any
    _strategy_explicit: bool
    _force_final_text: bool
    _task_signature: str
    _maybe_auto_create_hypothesis: Any
    _trace_and_emit: Any
    _emit: Any
    _harness_scope_workspace: Any

    def _prepare_run(
        self, task: str, context: str | None,
        history: list[dict[str, Any]] | None = None,
        *, images: list[str] | None = None,
    ) -> tuple[str, LoopResult, list[dict[str, Any]], float]:
        """Assemble full_task, init result/messages, emit loop_start trace."""
        self._maybe_auto_create_hypothesis(task)
        full_task = task
        if context:
            full_task = context + "\n\n" + task
        # P5-4: pre-run 上下文经 ContextHub 收集（原 injector 循环迁入；
        # 整链桥接保持检索 query 的叠加语义，full_task 逐字节等价——
        # docs/archive/2026-10/stage-p54-context-hub-w0-design-20261027.md §2）。
        from agentnodes.kernel.context.protocol import ContextQuery

        bundle = self.context_hub.build(
            ContextQuery(task_text=full_task, session_id=self.session_id),
        )
        if bundle.items:
            full_task = (
                "\n\n".join(item.content for item in bundle.items)
                + "\n\n" + full_task
            )
        result = LoopResult()
        messages = self.context_builder.build_initial_messages(full_task, history=history)
        if images:
            from agentnodes.foundation.llm.vision import image_message_content

            text = messages[-1]["content"]
            messages[-1]["content"] = image_message_content(text, images)
        result.messages = list(messages)
        t0 = time.perf_counter()
        result.started_at = t0
        # A1 budget accounting — reset per run.
        self._budget_tokens = 0
        self._budget_prompt_tokens = 0
        self._budget_completion_tokens = 0
        self._budget_cost_usd = 0.0
        # G8：本回合最近一次真实请求的 prompt_tokens（首迭代 used==0 ⇒ 不渲染）
        self._last_prompt_tokens = 0
        # 压缩新触发公式所需的滚动状态（每 run 重置）。
        self._measured_prompt_tokens = 0
        self._measured_prompt_msg_count = 0
        self._recent_turn_tokens: list[int] = []
        self._compaction_stuck = False
        self._overflow_truncated_total = 0
        # 本 run 已分段摘要过的工具结果 id：后续迭代跳过，避免长摘要重复分段
        self._segmented_tool_ids: set[str] = set()
        # 本 run 分段摘要已失败：后续迭代不再重复花 LLM 调用，直接走截断
        self._segmented_failed = False
        # 保留期不依赖新落盘：每次 run 开始清本会话落盘目录里的过期文件
        if self.session_id:
            from agentnodes.foundation.compact_config import CompactConfig
            from agentnodes.kernel.agent.compact.overflow import (
                prune_expired_session_tool_results,
            )

            retention_days = CompactConfig.effective_tool_result_retention_days(
                getattr(self, "cc", None)
            )
            if retention_days > 0:
                prune_expired_session_tool_results(
                    self.session_id, retention_days=retention_days,
                )
        _budget_notice.clear_budget_snapshot(self.session_id)
        self._trace_and_emit("loop_start", {
            "task": task,
            "max_iterations": self.max_iterations,
            "tokens": estimate_tokens(messages),
        })
        return full_task, result, messages, t0

    def _record_budget_usage(self, response: Any, t0: float) -> None:
        """Accumulate one LLM response's usage into the run budget."""
        if getattr(self, "_minimal", False):
            # bare：预算记账旁路——计数器恒 0（"没发生"断言之一）。
            return
        from agentnodes.kernel.agent.strategy.budget import usage_from_response

        usage = getattr(response, "usage", None) or {}
        total, prompt, completion = usage_from_response(usage)
        self._budget_tokens = getattr(self, "_budget_tokens", 0) + total
        self._budget_prompt_tokens = getattr(self, "_budget_prompt_tokens", 0) + prompt
        self._budget_completion_tokens = getattr(self, "_budget_completion_tokens", 0) + completion
        # 最近 3 轮实际新增（assistant 输出）token：优先 provider 实测
        # completion_tokens/output_tokens，缺失时按响应正文 + tool_calls 估算。
        added = 0
        if isinstance(usage, dict):
            for _key in ("completion_tokens", "output_tokens"):
                try:
                    added = int(usage.get(_key) or 0)
                except (TypeError, ValueError):
                    added = 0
                if added > 0:
                    break
        if added <= 0:
            added = self._estimate_response_added_tokens(response)
        if added > 0:
            recent = list(getattr(self, "_recent_turn_tokens", []) or [])
            recent.append(added)
            self._recent_turn_tokens = recent[-3:]

        cfg = getattr(self._strategy, "config", None)
        price_in = getattr(cfg, "price_per_mtok_input", None) if cfg else None
        price_out = getattr(cfg, "price_per_mtok_output", None) if cfg else None
        cost = getattr(self, "_budget_cost_usd", 0.0)
        if price_in:
            cost += (prompt / 1_000_000.0) * float(price_in)
        if price_out:
            cost += (completion / 1_000_000.0) * float(price_out)
        self._budget_cost_usd = cost

    @staticmethod
    def _estimate_response_added_tokens(response: Any) -> int:
        """Estimate response-added tokens from content AND tool_calls."""
        content = getattr(response, "content", "") or ""
        if not isinstance(content, str):
            content = ""
        tool_entries: list[dict[str, Any]] = []
        for tc in getattr(response, "tool_calls", None) or []:
            if isinstance(tc, dict):
                raw_fn: Any = tc.get("function")
                fn: dict[str, Any] = raw_fn if isinstance(raw_fn, dict) else {}
                name = tc.get("name") or fn.get("name") or ""
                args = tc.get("arguments", fn.get("arguments", ""))
                tc_id = tc.get("id") or tc.get("call_id") or ""
            else:
                name = getattr(tc, "name", "") or ""
                args = getattr(tc, "arguments", "")
                tc_id = getattr(tc, "id", "") or ""
            if not isinstance(args, str):
                try:
                    args = json.dumps(args, ensure_ascii=False)
                except (TypeError, ValueError):
                    args = str(args)
            tool_entries.append({
                "id": str(tc_id),
                "type": "function",
                "function": {"name": str(name), "arguments": args},
            })
        message: dict[str, Any] = {"role": "assistant", "content": content}
        if tool_entries:
            message["tool_calls"] = tool_entries
        if not content and not tool_entries:
            return 0
        return estimate_tokens([message])

    def _context_budget_values(self) -> tuple[int | None, int]:
        """(window, threshold)——threshold 复用压缩器同源函数，不复制公式。"""
        cfg = getattr(self, "config", None)
        window = getattr(cfg, "model_context_tokens", None)
        max_output = getattr(cfg, "model_max_output_tokens", None)
        threshold = _budget_notice.resolve_threshold_tokens(
            getattr(self, "cc", None),
            window,
            max_output,
            threshold_tokens=getattr(self, "threshold_tokens", None),
            recent_turn_tokens=list(getattr(self, "_recent_turn_tokens", []) or []),
        )
        return window, threshold

    def _messages_for_llm(self, messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """每次 LLM 请求的消息副本（瞬态预算提示）；关/无用量时原样返回同一列表。"""
        if not _budget_notice.is_budget_notice_enabled():
            return messages
        used = int(getattr(self, "_last_prompt_tokens", 0) or 0)
        if used <= 0:
            return messages
        window, threshold = self._context_budget_values()
        return _budget_notice.with_budget_notice(
            messages, used=used, window=window, threshold=threshold, enabled=True,
        )

    def _note_llm_response(self, response: Any, messages: Any = None) -> None:
        """记下最近一次真实请求的 prompt_tokens，并刷新 budget 工具可见快照。"""
        usage = getattr(response, "usage", None)
        prompt = 0
        if isinstance(usage, dict):
            try:
                prompt = int(usage.get("prompt_tokens") or usage.get("input_tokens") or 0)
            except (TypeError, ValueError):
                prompt = 0
        if prompt > 0:
            self._last_prompt_tokens = prompt
        # 占用口径（压缩触发用）：上一轮真实 prompt_tokens 优先；拿不到则
        # 由 _current_context_occupancy 回退字符估算。
        self._measured_prompt_tokens = prompt if prompt > 0 else 0
        try:
            self._measured_prompt_msg_count = len(messages) if messages is not None else 0
        except TypeError:
            self._measured_prompt_msg_count = 0
        window, threshold = self._context_budget_values()
        _budget_notice.record_budget_snapshot(
            getattr(self, "session_id", None),
            window=window,
            used=getattr(self, "_last_prompt_tokens", 0) or 0,
            threshold=threshold,
        )

    def _current_context_occupancy(self, messages: list[dict[str, Any]]) -> int:
        """Current LLM-facing context occupancy.

        Measured first: last real prompt_tokens + estimate of messages appended
        after that call. If no measurement is available (or messages were
        compacted/truncated since), fall back to the existing char estimate.
        """
        measured = int(getattr(self, "_measured_prompt_tokens", 0) or 0)
        base_len = int(getattr(self, "_measured_prompt_msg_count", 0) or 0)
        if measured > 0 and base_len > 0 and len(messages) >= base_len:
            delta = messages[base_len:]
            if not delta:
                return measured
            return measured + estimate_tokens(delta)
        return estimate_tokens(messages)

    def _measured_occupancy_prefix(
        self, messages: list[dict[str, Any]],
    ) -> tuple[int, int] | None:
        """Last real prompt_tokens still matches a prefix of messages.

        Returns (measured_tokens, prefix_msg_count) when a provider
        measurement exists and len(messages) >= prefix_msg_count; else None.
        Only the prefix is measured — messages appended after it are estimates
        and must not be treated as measured by the truncation release gate.
        """
        measured = int(getattr(self, "_measured_prompt_tokens", 0) or 0)
        base_len = int(getattr(self, "_measured_prompt_msg_count", 0) or 0)
        if measured > 0 and base_len > 0 and len(messages) >= base_len:
            return measured, base_len
        return None

    def _invalidate_measured_occupancy(self, messages: Any = None) -> None:
        """Messages changed (compaction/truncation): drop stale measurement.

        Trigger occupancy falls back to estimate (measured fields zeroed).
        For the transient budget notice only, replace the old measured display
        value with a fresh estimate of the new messages (never keep stale
        measured numbers; it does not participate in compaction decisions).
        """
        self._measured_prompt_tokens = 0
        self._measured_prompt_msg_count = 0
        if messages is not None:
            self._last_prompt_tokens = estimate_tokens(messages)
        else:
            self._last_prompt_tokens = 0

    def _check_budget(self, t0: float) -> tuple[bool, str | None]:
        """Return (exceeded, reason) against LoopConfig budget limits (A5)."""
        from agentnodes.kernel.agent.runtime.policy import StopPolicy, limits_from_config

        cfg = getattr(self._strategy, "config", None)
        if cfg is None:
            return False, None
        policy = getattr(self, "_stop_policy", None)
        if policy is None or policy.limits != limits_from_config(cfg):
            policy = StopPolicy(limits_from_config(cfg))
            self._stop_policy = policy
        decision = policy.decide(
            tokens=getattr(self, "_budget_tokens", 0),
            cost_usd=getattr(self, "_budget_cost_usd", 0.0),
            started_at=t0,
        )
        return decision.should_stop, decision.reason

    def _emit_compaction(
        self, applied: list[str], iteration: int, result: LoopResult,
        *, tokens_after: int | None = None,
    ) -> None:
        """Extend compression_applied, emit compression trace + compact events."""
        result.compression_applied.extend(applied)
        self._trace_and_emit("compression", {"applied": applied, "iteration": iteration})
        for layer in applied:
            payload = {
                "layer": layer,
                "iteration": iteration,
                "summary": f"Context compression: {layer}",
            }
            if tokens_after is not None:
                payload["tokens_after"] = tokens_after
            self._emit("compact", payload)

    def _emit_iter_start(self, iteration: int, messages: list[dict[str, Any]]) -> None:
        """Emit iter_start trace + event, set _current_iter."""
        self._trace_and_emit("iter_start", {
            "iteration": iteration,
            "tokens": estimate_tokens(messages),
            "max_iterations": self.max_iterations,
        })
        self._current_iter = iteration

    def _effective_max_iterations(self) -> int:
        """Effective iteration cap (explicit strategy config wins)."""
        if self._strategy_explicit:
            return getattr(
                self._strategy.config, "max_iterations", self.max_iterations,
            )
        return self.max_iterations

    def _is_final_iteration(self, iteration: int) -> bool:
        return iteration >= self._effective_max_iterations()

    def _effective_tools(self, iteration: int) -> list[Any] | None:
        """Tool definitions for this iteration.

        With ``force_final_text`` the final iteration passes
        ``tools=None`` so the model must answer in text.

        **批次 V3-a**：按 ``task_signature`` 做 tier-1 tool_set 裁剪
        （``get_definitions_for`` 在 signature 为空时与 ``get_definitions()``
        **完全等价**——``tools.py:881-882``），所以默认路径零变化。
        这是路径 A 相对路径 B 唯一缺的能力，补齐后两条路径的能力集一致。
        """
        if self._force_final_text and self._is_final_iteration(iteration):
            return None
        if self._task_signature:
            return self.registry.get_definitions_for(
                self._task_signature,
                workspace=self._harness_scope_workspace(),
            ) or None
        return self.registry.get_definitions() or None

    def _finalize_metrics(
        self, result: Any, messages: list[dict[str, Any]], t0: float,
    ) -> None:
        """Populate elapsed/tokens metrics, emit loop_final trace."""
        _end.finalize_metrics(self, result, messages, t0)

    def _run_claim_validation(
        self, result: Any, messages: list[dict[str, Any]],
    ) -> None:
        """Validate metric claims in the final answer against tool results."""
        _end.run_claim_validation(self, result, messages)

"""SessionService Attempt 执行与观测 mixin（从 service.py 拆出，W-split）。

Attempt 生命周期（_run_attempt 阶段链、终态事件、等待者信号）、plan 审批闭环、
Attempt 查询与状态推进。_run_attempt_agent 因 _CHAT_ATTEMPT_TIMEOUT reload 契约留在 service.py。
"""
from __future__ import annotations

import asyncio
import logging
import uuid
from pathlib import Path
from typing import Any, Optional

from agentnodes.foundation.compact_config import CompactConfig
from agentnodes.kernel.events.event_v2 import EventType
from agentnodes.kernel.session.models import Attempt, AttemptStatus
from agentnodes.kernel.session.plan import (
    NO_CHANNEL_NOTE,
    PlanState,
    begin_plan_turn,
    emit_plan_drafted,
    record_plan_outcome,
    request_plan_approval,
)

# 日志通道名保持原 service.py 的 logger 名（caplog / 日志过滤契约）
logger = logging.getLogger("agentnodes.kernel.session.service")


class SessionAttemptMixin:
    """Host surface：由 SessionService 提供。"""

    store: Any
    event_bus: Any
    permission_gateway: Any
    _attempt_events: dict[str, Any]
    _attempt_results: dict[str, dict[str, str]]
    _active_loops: dict[str, Any]
    _session_queues: dict[str, Any]
    _convert_messages_to_history: Any
    _run_attempt_agent: Any

    def list_active_attempts(self, session_id: str) -> list[dict[str, str]]:
        """Non-terminal attempts for a session, oldest first (reload recovery).

        Powers ``GET /api/chat/attempts``: after a page reload the
        frontend rebuilds its streaming/queued state from this list
        (see docs/archive/undated/streaming-reload-recovery.md).

        Guards (in-memory state is authoritative; the attempts table is
        only a snapshot and survives restarts):
        - ``running`` is reported only when the attempt's task is in
          ``self._active_loops`` — a stale ``running`` row left behind
          by a server restart is skipped.
        - ``pending`` is reported only while the session still has a
          live consumer queue (``self._session_queues``). The queue is
          dropped once drained (``_process_session_queue``), so stale
          pending rows from before a restart are skipped too.

        C1: also returns the 5 most recent FAILED attempts (with error)
        so the frontend can display failure reasons.

        Returns one dict per live attempt:
        ``{"attempt_id", "message_id", "status", "prompt", "created_at",
          "error"}``
        with status normalized to ``running`` / ``queued`` / ``failed``.
        """
        attempts = self.store.list_attempts_by_status(
            session_id,
            [AttemptStatus.PENDING.value, AttemptStatus.RUNNING.value,
             AttemptStatus.FAILED.value],
        )
        queue_alive = session_id in self._session_queues
        out: list[dict[str, str]] = []
        failed_count = 0
        for attempt in attempts:
            if attempt.status == AttemptStatus.RUNNING:
                if attempt.attempt_id not in self._active_loops:
                    continue
                status = "running"
            elif attempt.status == AttemptStatus.FAILED:
                # C1: include up to 5 recent failures with error info
                failed_count += 1
                if failed_count > 5:
                    continue
                status = "failed"
            else:
                if not queue_alive:
                    continue
                status = "queued"
            out.append({
                "attempt_id": attempt.attempt_id or "",
                "message_id": attempt.message_id or "",
                "status": status,
                "prompt": attempt.prompt[:200] if attempt.prompt else "",
                "created_at": attempt.created_at,
                "error": attempt.error or "",
            })
        return out

    async def wait_for_attempt(
        self,
        session_id: str,
        attempt_id: str,
        timeout: float = 600.0,
    ) -> Optional[dict[str, str]]:
        """Wait for a background attempt to finish; return its outcome.

        Uses asyncio.Event (PERF-1) for zero-latency wakeup on
        completion instead of polling. The event is set by
        ``_signal_attempt_done`` when the attempt reaches a terminal state.

        Returns ``{"status", "summary", "error"}`` on completion, or
        None when the timeout elapses while the attempt is still
        pending/running (e.g. a long queue ahead of it).
        """
        # Fast path: already completed
        result = self._attempt_results.get(attempt_id)
        if result is not None:
            return result

        # Create event for this attempt
        event = asyncio.Event()
        self._attempt_events[attempt_id] = event
        try:
            await asyncio.wait_for(event.wait(), timeout=timeout)
        except asyncio.TimeoutError:
            return None
        finally:
            self._attempt_events.pop(attempt_id, None)
        return self._attempt_results.pop(attempt_id, None)

    async def _run_attempt(
        self,
        *,
        session_id: str,
        attempt: Attempt,
        model: Optional[str],
        max_iterations: int,
        system_prompt: Optional[str],
        allow_shell_tools: bool,
        mode: str = "build",
        thinking: str = "auto",
    ) -> None:
        """Execute an Attempt: load history -> run AgentLoop -> persist result.

        Runs in its own asyncio task (``asyncio.create_task``), so the
        trace context set here is task-scoped and auto-discarded on
        completion -- no manual reset needed.
        """
        from agentnodes.foundation.observability.trace import _session_id, _trace_id
        _trace_id.set(attempt.attempt_id or uuid.uuid4().hex[:12])
        _session_id.set(session_id)
        logger.info("[EXEC] start attempt=%s session=%s", attempt.attempt_id, session_id)
        attempt.mark_running()

        # Build LLM config early — needed for compaction filter setting
        # （2026-11-16 收敛）唯一构造入口 = LLMConfig.load()；不再经 HTTP 路由层，
        # 消除 session → routers 的反向依赖（会话迁移批次 B 的 R1 前置）。
        from agentnodes.foundation.llm.config import LLMConfig

        cfg = LLMConfig.load()
        logger.debug("[DIAG] cfg.model=%s cfg.provider=%s cfg.max_tokens=%s",
                     cfg.model if cfg else "N/A",
                     cfg.provider if cfg else "N/A",
                     cfg.max_tokens if cfg else "N/A")
        if cfg is None:
            # 2026-12-04：与其它终态出口一致——补 agent_done 与等待者信号。
            # 否则 wait=true 的请求会一直等到 _CHAT_ATTEMPT_TIMEOUT。
            self._fail_attempt(session_id, attempt, error="LLM config unavailable")
            return
        self.store.update_attempt(attempt)
        # attempt.started carries message_id so the frontend can switch its
        # streamingMessageId from queued placeholder to actual stream.
        self.event_bus.emit(
            session_id,
            EventType.ATTEMPT_STARTED,
            {
                "attempt_id": attempt.attempt_id,
                "message_id": attempt.message_id,
            },
        )

        accumulated_parts: list[dict[str, Any]] = []

        try:
            history = self._load_attempt_history(session_id, cfg)
            result_dict = await self._run_attempt_agent(
                session_id=session_id,
                attempt=attempt,
                history=history,
                model=model,
                max_iterations=max_iterations,
                system_prompt=system_prompt,
                allow_shell_tools=allow_shell_tools,
                mode=mode,
                thinking=thinking,
                cfg=cfg,
                accumulated_parts=accumulated_parts,
            )
            if result_dict is None:  # 超时：_run_attempt_agent 已发终态事件
                return
            logger.info("[EXEC] agent_result status=%s content_len=%d",
                       result_dict.get("status"), len(result_dict.get("content", "")))
            await self._persist_attempt_result(
                session_id, attempt, result_dict,
                accumulated_parts=accumulated_parts, mode=mode,
            )
        except asyncio.CancelledError:
            self._fail_attempt(session_id, attempt, error="cancelled", status="cancelled")
            raise
        except Exception as exc:  # noqa: BLE001  AgentLoop 失败要落成 attempt failed 状态并发 ATTEMPT_FAILED 事件（错误作为状态值，非吞掉）
            logger.exception("AgentLoop failed for attempt %s", attempt.attempt_id)
            self._fail_attempt(
                session_id, attempt, error=str(exc), include_error_in_done=True,
            )

    def _fail_attempt(
        self,
        session_id: str,
        attempt: Attempt,
        *,
        error: str,
        status: str = "error",
        include_error_in_done: bool = False,
    ) -> None:
        """失败链路的唯一出口：落库 + attempt.failed / agent_done + 等待者信号。

        cfg 缺失、超时、取消、异常四条路径共用。``attempt.failed`` 载荷是
        原四条路径的超集（都带 status 与 error）；``agent_done`` 的 error
        只有异常路径带（``include_error_in_done=True``）。
        """
        attempt.mark_failed(error=error)
        self.store.update_attempt(attempt)
        self.event_bus.emit(
            session_id,
            EventType.ATTEMPT_FAILED,
            {"attempt_id": attempt.attempt_id, "status": status, "error": error},
        )
        done: dict[str, Any] = {"message_id": attempt.message_id, "status": status}
        if include_error_in_done:
            done["error"] = error
        self.event_bus.emit(session_id, "agent_done", done)
        self._signal_attempt_done(attempt.attempt_id, {
            "status": status, "summary": "", "error": error,
        })

    def _load_attempt_history(
        self, session_id: str, cfg: Any,
    ) -> list[dict[str, Any]]:
        """Step 1: 取 DB 消息并按 compaction 过滤口径转成 LLM 历史。"""
        messages = self.store.get_messages(session_id, limit=100)
        logger.info("[EXEC] loaded %d messages from DB", len(messages))

        # Get keep_all_compactions setting (default False if cfg unavailable)
        # 紧急开关（env / admin）在这里生效——真值源见 foundation.compact_config。
        keep_all = CompactConfig.effective_keep_all(cfg.compact_config)
        history = self._convert_messages_to_history(
            messages, keep_all_compactions=keep_all
        )
        logger.info("[EXEC] converted to %d history entries", len(history))

        # Log compaction messages in history
        compaction_count = sum(1 for h in history
                              if h.get("role") == "user"
                              and "<conversation-checkpoint>" in h.get("content", ""))
        logger.info("[EXEC] compaction_messages_in_history=%d", compaction_count)
        return history

    async def _persist_attempt_result(
        self,
        session_id: str,
        attempt: Attempt,
        result_dict: dict[str, Any],
        *,
        accumulated_parts: list[dict[str, Any]],
        mode: str,
    ) -> None:
        """Steps 3–5: 落 attempt 终态 + assistant_message + 计划闭环 + 终态事件。"""
        answer = result_dict.get("content") or ""
        status = result_dict.get("status", "empty")
        finished_reason = result_dict.get("finished_reason", "")
        agent_error = result_dict.get("error")
        is_error = finished_reason == "error" or status == "failed"

        if status == "success":
            attempt.mark_completed(summary=answer)
        elif is_error:
            error_msg = agent_error or result_dict.get("reason", "unknown error")
            attempt.mark_failed(error=error_msg)
        else:
            # "empty" — agent ran but produced no output
            attempt.mark_completed(summary="")
        attempt.run_dir = result_dict.get("run_dir")
        attempt.metrics = result_dict.get("metrics")
        attempt.message_id = result_dict.get("message_id") or attempt.message_id
        self.store.update_attempt(attempt)
        # Persist message with the Attempt's message_id
        # (this is the SAME id SSE events carry, so they can find it).
        assistant_content = answer or "".join(
            p.get("text", "") for p in accumulated_parts if p.get("type") == "text"
        )

        # G13 plan 闭环：plan 回合产出计划 → 登记 pending_review；
        # 无审批通道立刻 fail-closed（no_channel），说明附在计划消息末尾。
        plan_record = None
        if not is_error and mode == "plan" and assistant_content:
            plan_record = begin_plan_turn(
                session_id, attempt.message_id, assistant_content
            )
            if (
                plan_record is not None
                and plan_record.state is PlanState.PENDING_REVIEW
                and self._plan_gateway() is None
            ):
                record_plan_outcome(
                    plan_record.plan_id,
                    "no_channel",
                    reason="no approval gateway",
                )
                assistant_content = assistant_content + NO_CHANNEL_NOTE

        if is_error:
            # Error message: friendly text + detail in metadata
            from agentnodes.kernel.session.service import _friendly_error_text

            friendly = _friendly_error_text(agent_error or result_dict.get("reason", ""))
            detail = agent_error or result_dict.get("reason", "unknown error")
            # B4: persisted via EventBusV2 → projector.flush()
            self.event_bus.emit(
                session_id,
                "assistant_message",
                {
                    "message_id": attempt.message_id,
                    "content": friendly,
                    "message_type": "error",
                    "metadata": {
                        "status": "error",
                        "details": detail,
                    },
                },
            )
        else:
            # B4: success path — emit assistant_message with final content
            # so the projector can finalize the message. The parts
            # (text, tool_call, thinking) were already emitted via
            # event_callback during streaming.
            self.event_bus.emit(
                session_id,
                "assistant_message",
                {
                    "message_id": attempt.message_id,
                    "content": assistant_content,
                    "message_type": "assistant",
                    "metadata": {
                        "run_id": str(Path(attempt.run_dir).name) if attempt.run_dir else None,
                        "status": attempt.status.value,
                        "metrics": attempt.metrics,
                        "claim_validation": (
                            (attempt.metrics or {}).get("claim_validation")
                            if attempt.metrics else None
                        ),
                    },
                },
            )

        # G13：计划已产出 → emit plan.drafted（普通回答 closed 不发）
        if plan_record is not None and plan_record.state is not PlanState.CLOSED:
            emit_plan_drafted(
                lambda sid, kind, payload: self.event_bus.emit(sid, kind, payload),
                plan_record,
            )

        self._emit_attempt_terminal(session_id, attempt, result_dict)

        # G13：计划待审 → 等审批（在 agent_done 之后，不阻塞前端收尾）。
        # 拒绝/超时/无通道都不产生 approved 记录 ⇒ 下一轮不会转 build 执行。
        if (
            plan_record is not None
            and plan_record.state is PlanState.PENDING_REVIEW
        ):
            await self._resolve_plan_review(plan_record)

    def _emit_attempt_terminal(
        self, session_id: str, attempt: Attempt, result_dict: dict[str, Any],
    ) -> None:
        """Steps 4–5: 终态事件（attempt.completed/failed）+ agent_done + 等待者信号。"""
        self.event_bus.emit(
            session_id,
            EventType.ATTEMPT_COMPLETED if attempt.status == AttemptStatus.COMPLETED else EventType.ATTEMPT_FAILED,
            {
                "attempt_id": attempt.attempt_id,
                "status": attempt.status.value,
                "summary": attempt.summary,
                "error": attempt.error,
                "run_dir": attempt.run_dir,
                "message_id": attempt.message_id,
                "asked_user": bool(result_dict.get("asked_user")),
            },
        )

        # 5. Signal agent_done so the frontend clears streaming state
        self.event_bus.emit(
            session_id,
            "agent_done",
            {
                "message_id": attempt.message_id,
                "status": attempt.status.value,
                "asked_user": bool(result_dict.get("asked_user")),
            },
        )
        # PERF-1: signal event-driven wait_for_attempt
        self._signal_attempt_done(attempt.attempt_id, {
            "status": attempt.status.value,
            "summary": attempt.summary or "",
            "error": attempt.error or "",
        })

    def _signal_attempt_done(self, attempt_id: str, result: dict[str, str]) -> None:
        """PERF-1: signal an event-driven wait_for_attempt that the attempt is done."""
        self._attempt_results[attempt_id] = result
        event = self._attempt_events.get(attempt_id)
        if event is not None:
            event.set()

    def _plan_gateway(self) -> Any | None:
        """plan 审批通道（与工具 ASK 共用同一 PermissionGateway；None=fail-closed）。"""
        gateway = getattr(self, "permission_gateway", None)
        if gateway is None or not callable(getattr(gateway, "request", None)):
            return None
        return gateway

    async def _resolve_plan_review(self, plan_record: Any) -> Any:
        """等 plan 审批并把结果写回状态机（不改 attempt 终态）。"""
        gateway = self._plan_gateway()
        if gateway is None:
            if plan_record.state is PlanState.PENDING_REVIEW:
                return record_plan_outcome(
                    plan_record.plan_id, "no_channel", reason="no approval gateway"
                )
            return plan_record
        return await request_plan_approval(gateway, plan_record)

    def update_attempt_status(
        self,
        session_id: str,
        attempt_id: str,
        status: str,
        *,
        summary: str | None = None,
        error: str = "",
    ) -> Attempt | None:
        """按 gateway 事件推进 Attempt 生命周期并持久化（第四轮 C2 公开面）。

        状态机（mark_running/completed/cancelled/failed）归 kernel 单点；
        attempt 缺失返回 None（调用方自行告警），未知 status 抛 ValueError。
        """
        attempt = self.store.get_attempt(session_id, attempt_id)
        if attempt is None:
            return None
        if status == "running":
            attempt.mark_running()
        elif status == "completed":
            attempt.mark_completed(summary)
        elif status == "cancelled":
            attempt.mark_cancelled()
        elif status == "failed":
            attempt.mark_failed(error or "Gateway run failed")
        else:
            raise ValueError(f"unsupported Attempt status: {status}")
        self.store.update_attempt(attempt)
        return attempt

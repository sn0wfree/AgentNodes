"""SessionService 队列与处理态 mixin（从 service.py 拆出，W-split）。

消息入队（send_message）、队列消费者（_process_session_queue）、取消/恢复、
处理态与可用动作。公开门面仍是 service.py 的 SessionService。
"""
from __future__ import annotations

import asyncio
import logging
import uuid
from typing import Any, Optional

from agentnodes.kernel.session.models import Attempt, AttemptId, AttemptStatus, MessageId, SessionId
from agentnodes.kernel.session.plan import apply_approved_plan, consume_approved_plan

# 日志通道名保持原 service.py 的 logger 名（caplog / 日志过滤契约）
logger = logging.getLogger("agentnodes.kernel.session.service")


class SessionQueueMixin:
    """Host surface：由 SessionService 提供。"""

    store: Any
    event_bus: Any
    auto_title_and_emit: Any
    _run_attempt: Any
    _active_loops: dict[str, Any]
    _session_queues: dict[str, Any]
    _processing_sessions: set[str]
    _paused_sessions: dict[str, Any]
    _queue_consumers: dict[str, Any]

    async def send_message(
        self,
        session_id: str,
        content: str,
        *,
        model: str | None = None,
        max_iterations: int = 50,  # == apps.chat.ChatPolicy.for_send_async().max_iterations（kernel 不 import apps，漂移由 tests/test_chat_policy.py 钉住）
        system_prompt: Optional[str] = None,
        allow_shell_tools: bool = False,  # == ChatPolicy.for_send_async().allow_shell_tools（与 builder 默认 True 不同——两路既有行为）
        persona: str | None = None,
        mode: str | None = None,
        thinking: str | None = None,
        policy: Any | None = None,
    ) -> dict[str, Any]:
        """Send a user message and enqueue background AgentLoop execution.

        Messages are processed FIFO per session via ``_process_session_queue``.
        If a session already has an in-flight attempt, new messages are queued
        behind it. A hard limit of 10 queued items is enforced; exceeding it
        returns ``{"error": "queue_full", "limit": 10}``.

        Args:
            session_id: Target session.
            content: User message text.
            model: Optional LLM model override (multi-model routing).
            max_iterations: AgentLoop iterations (default 50 for chat; the
                caller may pass a larger value for agent/goal workflows).
            system_prompt: Optional custom system prompt (TUI goal mode uses
                a different prompt than API chat mode).
            allow_shell_tools: Whether the registry may include shell tools.
            policy: Optional product policy (apps.chat.policy.ChatPolicy,
                duck-typed — kernel never imports apps). When provided,
                its ``max_iterations`` / ``allow_shell_tools`` override the
                signature defaults. ``None`` keeps current legacy behavior.
            persona: Optional role/persona name (e.g. ``researcher``,
                ``strategist``). When provided and valid, its system prompt
                replaces the default chat prompt. Unknown personas fall back
                to the default chat persona.

        Returns:
            ``{"message_id": ..., "attempt_id": ..., "queue_position": N}``
            for the user message and the spawned Attempt. On queue-full,
            returns ``{"error": "queue_full", "limit": 10, "current_size": N}``.
        """
        from agentnodes.kernel.session.service import _QUEUE_LIMIT, _utc_now_iso

        logger.info("[MSG] send_message session=%s content_len=%d", session_id, len(content))

        # ── 0. Product policy override（顺序③后续，裁决 3）─────────────
        # kernel 不 import apps：policy 按鸭子类型读取（apps.chat.ChatPolicy）。
        # None = 维持签名默认（既有 legacy 行为，零变化）。只覆盖本方法
        # 消费的两个字段，入队值与响应形状不变。
        if policy is not None:
            max_iterations = policy.max_iterations
            allow_shell_tools = policy.allow_shell_tools

        # ── 1. Generate user message ID + timestamp ────────────────────
        # B4: user message is persisted via EventBusV2 → projector.flush(),
        # not via direct store.append_message(). The message_received event
        # carries the same data that the old direct write used.
        import time
        _ts = time.time()
        user_msg_id = str(uuid.uuid4())
        logger.info("[MSG] user_msg_id=%s", user_msg_id)

        # ── 2. Auto-title on first user message ───────────────────────
        self.auto_title_and_emit(session_id, content)

        # ── 3. Queue length hard limit ────────────────────────────────
        queue = self._session_queues.get(session_id)
        current_size = queue.qsize() if queue is not None else 0
        if current_size >= _QUEUE_LIMIT:
            return {
                "error": "queue_full",
                "limit": _QUEUE_LIMIT,
                "current_size": current_size,
                "message_id": user_msg_id,
            }

        # ── 4. Create Attempt ─────────────────────────────────────────
        # G13 plan 闭环：若该会话存在已批准计划，本轮自动转 build，并把
        # 计划正文作为 user 前缀带进本轮（一次性消费，迁移到 executing）。
        effective_mode = mode or "build"
        effective_content = content
        approved_plan = consume_approved_plan(session_id)
        if approved_plan is not None:
            effective_content = apply_approved_plan(approved_plan.plan_text, content)
            effective_mode = "build"
        attempt = Attempt(
            session_id=SessionId(session_id),
            prompt=effective_content,
            message_id=MessageId(str(uuid.uuid4())),
            status=AttemptStatus.PENDING,
            created_at=_utc_now_iso(),
            persona=persona,
            mode=effective_mode,
            model_override=model,
            thinking=thinking or "auto",
        )
        self.store.create_attempt(attempt)
        self.event_bus.emit(
            session_id,
            "attempt.created",
            {"attempt_id": attempt.attempt_id, "prompt": effective_content},
        )

        # ── 5. Compute queue position + status ────────────────────────
        queue_position = current_size + 1  # 1-based
        is_first = (
            session_id not in self._processing_sessions
            and queue_position == 1
        )
        status = "processing" if is_first else "queued"

        # ── 6. Emit message_received with queue metadata ──────────────
        self.event_bus.emit(
            session_id,
            "message_received",
            {
                "message_id": user_msg_id,
                "user_message_id": user_msg_id,
                "assistant_message_id": attempt.message_id,
                "role": "user",
                "content": effective_content,
                "attempt_id": attempt.attempt_id,
                "status": status,
                "queue_position": queue_position,
                "queue_length": queue_position,  # grows as items are added; later items will see actual length
                "created_at": _ts,
            },
        )

        # ── 7. Enqueue + start consumer if not running ────────────────
        if queue is None:
            queue = asyncio.Queue()
            self._session_queues[session_id] = queue
        await queue.put(
            {
                "attempt_id": attempt.attempt_id,
                "model": model,
                "max_iterations": max_iterations,
                "system_prompt": system_prompt,
                "allow_shell_tools": allow_shell_tools,
                "mode": effective_mode,
                "thinking": thinking or "auto",
            }
        )
        # Recompute queue_length now that we've enqueued (best-effort snapshot
        # for frontend display; full count will be consistent within tolerance).
        self.event_bus.emit(
            session_id,
            "queue_state",
            {
                "session_id": session_id,
                "queue_length": queue.qsize(),
            },
        )

        if session_id not in self._processing_sessions:
            self._processing_sessions.add(session_id)
            consumer = asyncio.create_task(self._process_session_queue(session_id))
            self._queue_consumers[session_id] = consumer
            consumer.add_done_callback(
                lambda t: self._queue_consumers.pop(session_id, None)
            )

        return {
            "message_id": user_msg_id,
            "user_message_id": user_msg_id,
            "assistant_message_id": attempt.message_id,
            "attempt_id": attempt.attempt_id,
            "queue_position": queue_position,
            "status": status,
        }

    def cancel(self, attempt_id: AttemptId) -> bool:
        """Cancel an in-flight Attempt by its id.

        Looks up the per-attempt task created inside ``_process_session_queue``
        and cancels it. The consumer loop catches ``CancelledError`` and pauses
        the queue until ``resume_queue()`` is called.
        """
        task = self._active_loops.get(attempt_id)
        if task is None:
            return False
        task.cancel()
        return True

    def cancel_session(self, session_id: SessionId) -> bool:
        """Cancel the in-flight attempt for a session (if any).

        Used when the caller knows the session but not the attempt id
        (e.g. the frontend's Cancel button). Returns True if cancelled.

        Also cancels the in-flight attempt task directly to prevent orphan
        tasks when the consumer is cancelled while an attempt is running.
        """
        # First, cancel the in-flight attempt task (if any) to prevent orphans
        for aid, task in list(self._active_loops.items()):
            # Find the attempt task belonging to this session
            # (check via store lookup since _active_loops keys by attempt_id)
            attempt = self.store.get_attempt(session_id, aid)
            if attempt is not None and not task.done():
                task.cancel()
                break

        consumer = self._queue_consumers.get(session_id)
        if consumer is None:
            return False
        consumer.cancel()
        return True

    def resume_queue(self, session_id: str) -> bool:
        """Resume a paused queue after an explicit cancel.

        Returns True if a paused session was found and resumed.
        """
        event = self._paused_sessions.get(session_id)
        if event is None:
            return False
        event.set()
        return True

    def is_session_processing(self, session_id: str) -> bool:
        """Return True while a chat attempt is in flight for the session.

        Used by the goal workflow (``core/goal/workflow.py``) to avoid
        running a goal workflow in the same session an AgentLoop is
        already driving. The previous v1 study scheduler also consulted
        this, but the v2 refactor decoupled chat/study sessions — see
        ``core/study/_archived/chat_mutex_legacy.py``.

        **退役候选（B4，2026-11-18，裁决 2/3）**：GoalWorkflow 已迁
        Gateway session execution lease（594fe63a），生产调用点已清零
        （唯一消费 = tests/test_session_service_units.py 直测标记自身）。
        删除须走裁决 3 独立批次（R-015 四项 + R-016 出口网 + R-004
        只读审计先行）。
        """
        return session_id in self._processing_sessions

    def get_available_actions(self, session_id: str) -> list[dict[str, str]]:
        """Actions the current session state permits (C3: drives the UI).

        Returns a list of ``{name, label, destructive}`` dicts.

        矩阵定义收在 :func:`available_actions`（第三轮复审候选 S3）；本方法
        只剩把内部两个集合映射成快照的一行薄包装。kernel 无 lease 维度，
        lease_holder=None 与既有行为逐字一致。
        """
        from agentnodes.kernel.session.service import available_actions

        return available_actions(
            active=session_id in self._processing_sessions,
            pending=False,
            paused=session_id in self._paused_sessions,
            lease_holder=None,
        )

    def mark_session_processing(
        self, session_id: str, *, processing: bool
    ) -> None:
        """Cooperatively add/remove the session from the processing set.

        Goal workflow uses this to claim the session's processing slot
        and block concurrent chat attempts. The v1 study scheduler did
        the same, but the v2 refactor decoupled chat/study sessions —
        see ``core/study/_archived/chat_mutex_legacy.py``.

        **退役候选（B4，2026-11-18，裁决 2/3）**：GoalWorkflow 已切
        Gateway session execution lease（594fe63a），生产调用点已清零。
        删除须走裁决 3 独立批次（R-015/R-016/R-004 同上）。
        """
        if processing:
            self._processing_sessions.add(session_id)
        else:
            self._processing_sessions.discard(session_id)

    async def _process_session_queue(self, session_id: str) -> None:
        """Consumer coroutine for a session's message queue.

        Drains ``self._session_queues[session_id]`` one item at a time,
        running each as ``_run_attempt``. After an explicit cancel
        (``CancelledError`` raised by ``cancel(attempt_id)``), pauses
        the queue and emits ``queue_paused`` until ``resume_queue``
        sets the resume event.
        """
        queue = self._session_queues[session_id]
        try:
            while True:
                item = await queue.get()

                # If a previous attempt was explicitly cancelled, the queue is
                # paused. Wait for resume before processing the next item.
                pause_event = self._paused_sessions.get(session_id)
                if pause_event is not None:
                    await pause_event.wait()
                    self._paused_sessions.pop(session_id, None)

                # Resolve the attempt row from DB
                attempt = self.store.get_attempt(session_id, item["attempt_id"])
                if attempt is None:
                    logger.warning(
                        "Attempt %s vanished from DB before queue consumer "
                        "could run it",
                        item["attempt_id"],
                    )
                    queue.task_done()
                    # **2026-11-17 批次 B 补测抓到**：原实现这里直接
                    # ``continue``，跳过了循环末尾的退出判定（``if
                    # queue.empty(): break``）→ 消费者在该会话**永久阻塞**
                    # 在 ``queue.get()``，该会话后续消息全部积压（生产可触发：
                    # attempt 行被删 / DB 短暂不可见）。continue 前先评估退出。
                    if queue.empty():
                        break
                    continue

                # Run the attempt as a tracked task so cancel(attempt_id) works
                attempt_task = asyncio.create_task(
                    self._run_attempt(
                        session_id=session_id,
                        attempt=attempt,
                        model=item.get("model"),
                        max_iterations=item.get("max_iterations", 1),
                        system_prompt=item.get("system_prompt"),
                        allow_shell_tools=item.get("allow_shell_tools", False),
                        mode=item.get("mode", "build"),
                        thinking=item.get("thinking", "auto"),
                    )
                )
                self._active_loops[attempt.attempt_id] = attempt_task

                try:
                    await attempt_task
                except asyncio.CancelledError:
                    # User explicit cancel — pause the queue and emit SSE so
                    # the frontend can render the "队列已暂停" banner.
                    self.event_bus.emit(
                        session_id,
                        "queue_paused",
                        {
                            "session_id": session_id,
                            "next_attempt_id": attempt.attempt_id,
                        },
                    )
                    pause_evt = asyncio.Event()
                    self._paused_sessions[session_id] = pause_evt
                    # Wait for resume before continuing the loop
                    await pause_evt.wait()
                    self._paused_sessions.pop(session_id, None)
                    queue.task_done()
                    continue
                except Exception as exc:  # noqa: BLE001  队列消费循环：单条 attempt 失败不能终止循环，其余 attempt 仍待处理
                    logger.exception(
                        "Queue consumer: attempt %s failed: %s",
                        attempt.attempt_id,
                        exc,
                    )
                finally:
                    self._active_loops.pop(attempt.attempt_id, None)

                queue.task_done()

                if queue.empty():
                    break
        finally:
            self._processing_sessions.discard(session_id)
            # Exit-vs-enqueue handoff: a producer that fetched this queue
            # before we decided to exit may have put an item into it (now
            # or after any future await appears between its fetch and
            # put). Popping a non-empty queue would strand that item
            # forever, so instead of trusting the empty() sample taken
            # before the finally, re-check here: restart the consumer
            # when items remain, drop the queue only when truly drained.
            q = self._session_queues.get(session_id)
            if q is not None and not q.empty():
                self._processing_sessions.add(session_id)
                consumer = asyncio.create_task(
                    self._process_session_queue(session_id)
                )
                self._queue_consumers[session_id] = consumer
                consumer.add_done_callback(
                    lambda t: self._queue_consumers.pop(session_id, None)
                )
            elif q is not None and q.empty():
                self._session_queues.pop(session_id, None)

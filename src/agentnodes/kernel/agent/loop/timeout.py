"""单迭代 / attempt 级超时（从 AgentLoop 拆出，W-split）。

AgentLoopTimeoutMixin：_with_iteration_timeout（异步取消可交付）、sync 后验版、
attempt deadline 记账与检查点、两条 timeout 收尾转发。
"""
from __future__ import annotations

import asyncio
import time
from typing import Any, Callable

from agentnodes.kernel.agent.loop import endings as _end
from agentnodes.kernel.agent.loop.errors import AttemptTimeoutError
from agentnodes.kernel.agent.loop.result import LoopResult
from agentnodes.kernel.agent.tools.core import (
    TIMEOUT_CAPABILITY_ABANDONABLE,
    TIMEOUT_CAPABILITY_CANCELLABLE,
    TIMEOUT_CAPABILITY_UNSTOPPABLE,
)


class AgentLoopTimeoutMixin:
    """Host surface：由 AgentLoop 提供。"""

    _iteration_timeout_s: Any
    _attempt_deadline: Any
    _attempt_timeout_s: Any
    _started_at: float
    client: Any

    async def _with_iteration_timeout(
        self, coro: Any, iteration: int, result: LoopResult,
    ) -> Any:
        """Await ``coro`` with the per-iteration wall-clock timeout.

        On timeout the result is finalized with
        ``finished_reason="timeout"`` and ``None`` is returned (the
        caller breaks the loop on a None response).
        """
        timeout = self._iteration_timeout_s
        attempt_timeout = False
        llm_outcome_state: str | None = None
        if self._attempt_deadline is not None:
            remaining = max(0.0, self._attempt_deadline - time.monotonic())
            if timeout is None or remaining <= timeout:
                timeout = remaining
                attempt_timeout = True
        if timeout is None:
            return await coro
        task = asyncio.ensure_future(coro)
        try:
            response = await asyncio.wait_for(task, timeout=timeout)
        except (asyncio.TimeoutError, TimeoutError):
            if not task.cancelled() and self._iteration_timeout_s is None:
                raise
            if not attempt_timeout or not task.cancelled():
                self._handle_iteration_timeout(result, iteration)
                return None
            # 批 4a（§10.5）：attempt 截止触发——取消已交付并等待完成。
            # 实际状态按机制判：原生异步 → stopped；sync-only 桥弃等、
            # 工作线程机制已知继续 → still_running（非强弱排序）。
            llm_outcome_state = (
                "still_running"
                if getattr(self.client, "is_sync_only_bridge", False)
                else "stopped"
            )
        else:
            if (
                self._attempt_deadline is None
                or time.monotonic() < self._attempt_deadline
            ):
                return response
            # 批 4a（§10.5）：响应晚于截止返回 → 实际状态"已返回（拒收）"
            llm_outcome_state = "returned"

        if llm_outcome_state is not None:
            self._record_timeout_outcome(
                "llm", type(getattr(self, "client", None)).__name__,
                TIMEOUT_CAPABILITY_ABANDONABLE
                if getattr(self.client, "is_sync_only_bridge", False)
                else TIMEOUT_CAPABILITY_CANCELLABLE,
                llm_outcome_state,
            )
        self._handle_attempt_timeout(
            result, iteration, time.monotonic() - self._started_at,
        )
        ctx = getattr(self, "_skeleton_ctx", None)
        if ctx is not None and getattr(ctx, "result", None) is result:
            ctx._ending_emitted = True
        return None

    def _with_iteration_timeout_sync(
        self, fn: Callable[[], Any], iteration: int, result: LoopResult,
    ) -> Any:
        """Blocking variant: post-call elapsed check (SwarmWorker parity).

        A blocking ``client.chat`` cannot be cancelled safely from the
        same thread; like SwarmWorker we measure the wall clock after
        the call returns and terminate when it exceeded the budget.
        """
        t0 = time.perf_counter()
        out = fn()
        # 批 4a（§10.5）：同步调用不可取消（unstoppable）——截止后发现
        # 已自然返回 → 实际状态"returned"（结果拒收），不得记"仍在运行"。
        if (
            self._attempt_deadline is not None
            and time.monotonic() >= self._attempt_deadline
        ):
            self._record_timeout_outcome(
                "llm", type(getattr(self, "client", None)).__name__,
                TIMEOUT_CAPABILITY_UNSTOPPABLE, "returned",
            )
        if (
            self._iteration_timeout_s is not None
            and (time.perf_counter() - t0) > self._iteration_timeout_s
        ):
            self._handle_iteration_timeout(result, iteration)
            return None
        return out

    def _handle_iteration_timeout(self, result: Any, iteration: int) -> None:
        """Finalize the result for a per-iteration timeout."""
        _end.handle_iteration_timeout(self, result, iteration)

    def _handle_attempt_timeout(
        self, result: Any, iteration: int, elapsed: float,
    ) -> None:
        """Finalize the result for an attempt-level (整轮) timeout."""
        _end.handle_attempt_timeout(self, result, iteration, elapsed)

    def _begin_attempt_deadline(self) -> None:
        """设定 attempt 级 deadline（**从实际执行开始**计时，不含排队）。

        ``_attempt_timeout_s`` 由装配根注入（``AGENTNODES_CHAT_ATTEMPT_TIMEOUT``，
        默认 600 秒；0 = 禁用）。禁用时 deadline 为 None，检查点跳过。
        """
        self._started_at = time.monotonic()
        self._timeout_tool_outcomes = []  # 批 4a：每次 attempt 重置
        timeout = self._attempt_timeout_s
        if timeout is None or timeout <= 0:
            self._attempt_deadline = None
            return
        self._attempt_deadline = self._started_at + timeout

    def _record_timeout_outcome(
        self, kind: str, name: str, declared: str, state: str,
    ) -> None:
        """批 4a（§10.5）：按调用记录超时时的**实际**结果（声明 ≠ 事实）。

        :param state: 实际观测值——``stopped``（取消已交付且等待完成 /
            隔离进程确认退出）/ ``still_running``（弃等且机制已知继续）/
            ``returned``（截止后发现已自然返回，结果拒收）/
            ``unknown``（无观察通道）。未知必须显式记 unknown，
            **不得由声明推断**；并发调用按调用分别记录。
        """
        outcomes = getattr(self, "_timeout_tool_outcomes", None)
        if outcomes is None:
            return
        outcomes.append({
            "kind": kind, "name": name, "declared": declared, "state": state,
        })

    def _check_attempt_timeout(
        self, iteration: int, result: Any = None, *, finalize: bool = True,
    ) -> None:
        """Check the attempt deadline at execution boundaries.

        On expiry emit the timeout ending and raise :class:`AttemptTimeoutError`.
        This cannot interrupt a blocking tool or undo an external side effect.

        :param result: 已有的 ``LoopResult``（legacy 路径传入）；None = 引擎
            路径尚未产出结果载体，用轻量替身仅供事件字段（tool_calls_made=0）。
        """
        if self._attempt_deadline is None:
            return
        now = time.monotonic()
        if now < self._attempt_deadline:
            return
        elapsed = now - self._started_at
        if finalize:
            ctx = getattr(self, "_skeleton_ctx", None)
            carrier = result
            if carrier is None and ctx is not None:
                carrier = getattr(ctx, "result", None)
            if carrier is None:
                carrier = LoopResult()
            if carrier.finished_reason != "timeout":
                self._handle_attempt_timeout(carrier, iteration, elapsed)
            if ctx is not None and getattr(ctx, "result", None) is carrier:
                ctx._ending_emitted = True
        raise AttemptTimeoutError(
            f"attempt timed out after {self._attempt_timeout_s}s "
            f"(elapsed {elapsed:.1f}s, iteration {iteration})",
        )

"""Shared helpers for api/routers/* — task exception logging, etc."""

from __future__ import annotations

import asyncio
import logging

logger = logging.getLogger(__name__)


def log_task_exception(task: asyncio.Task) -> None:
    """done-callback that surfaces background-task failures to the logger.

    Usage::

        task = asyncio.create_task(some_coroutine())
        task.add_done_callback(log_task_exception)

    Without this, exceptions raised in fire-and-forget tasks (e.g.
    scheduler.submit, workflow_runner.start) are silently swallowed
    by asyncio's default exception handler and never reach the
    application log. A5 audit-fix.

    2026-12-12（D-09）：``task.exception()`` 对**已取消**的 task 会抛
    CancelledError —— 在 done-callback 里冒出去就成了 asyncio 的
    "Exception in callback" 噪声（真实场景：事件循环关闭时仍在跑的后台
    task 被 cancel）。先判 cancelled 直接返回。
    """
    if task.cancelled():
        return
    if exc := task.exception():
        logger.exception(
            "background task %r failed", task.get_coro(), exc_info=exc
        )


__all__ = ["log_task_exception"]

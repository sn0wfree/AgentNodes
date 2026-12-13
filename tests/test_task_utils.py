"""后台任务异常日志助手的边界行为（D-09，2026-12-12）。"""
from __future__ import annotations

import asyncio

import pytest

from agentnodes.interfaces.api.routers._task_utils import log_task_exception


async def test_log_task_exception_ignores_cancelled_task() -> None:
    """被取消的 task 不得让 done-callback 抛出（D-09）。

    回归点：``task.exception()`` 对**已取消**的 task 会抛 CancelledError ——
    在 done-callback 里冒出去就变成 asyncio 的 "Exception in callback" 噪声
    （真实触发场景：事件循环关闭时仍在跑的后台 task 被 cancel）。
    """
    task = asyncio.create_task(asyncio.sleep(30))
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    log_task_exception(task)  # 修复前在这里抛 CancelledError


async def test_log_task_exception_still_reports_real_failures(caplog) -> None:
    """真失败仍要被记录（cancelled 分支不得误吞异常）。"""

    async def boom() -> None:
        raise RuntimeError("boom")

    task = asyncio.create_task(boom())
    with pytest.raises(RuntimeError):
        await task

    with caplog.at_level("ERROR"):
        log_task_exception(task)

    assert "boom" in caplog.text

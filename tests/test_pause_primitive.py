"""挂起/恢复原语门禁（P3-7 补测批 · 2026-12-03）。

依据：``docs/design/test-coverage-audit-and-plan-20261203.md`` §5-P3
（P3-7）与 ``docs/design/agent-loop-intrusion-map-20261203.md`` S3
（阶段 2「阻塞式审批改 pause 原语」的落点）。

**为什么补这里**：``kernel/agent/signals/pause.py`` 是**循环级 HITL 的
唯一原语**——仓库里原有三套人工介入（``approve_loop`` / 权限网关 /
``halt``）都是「一问一答」，只有它能「挂起并注入恢复值」。引擎侧已经
在用（``engine._run_gate`` 的挂起 → 恢复 → 重跑闸位），但**原语自身的
语义**（超时、取消、单次挂起、跨线程 resume）没有独立门禁。

三条不变量（H1 验收红线）：

1. **不隐式重放**：恢复后从挂起点继续，不重放挂起前的副作用；
2. **超时语义显式**：超时走取消分支，调用方拿到 ``CANCELLED`` 哨兵
   ——**不静默挂死**；
3. **单次挂起**：同一 handle 只能挂起一次（重复 pause 抛错/返回 None），
   不做嵌套挂起。

另有两条工程约束值得钉住：

- **跨线程 resume**：``resume()`` 可能从另一个线程调用（HTTP 线程 →
  事件循环线程），因此用 ``threading.Event`` 而非 asyncio 原语；
- **「先到保护」**：决策可能在 ``wait()`` 之前就到达（``resume()`` 先置
  值再 set 事件）——先到不会丢。

诚实边界：不覆盖引擎与原语的接线（那部分已由
``tests/test_loop_engine_gates.py::TestPauseResume`` 覆盖）。
"""

from __future__ import annotations

import threading
import time

import pytest

from agentnodes.kernel.agent.signals.pause import (
    CANCELLED,
    PauseHandle,
    PauseTimeout,
    attach_pause,
)


class TestPauseHandleLifecycle:
    def test_new_handle_is_paused(self):
        h = PauseHandle(reason="需要人工判断")
        assert h.is_paused is True
        assert h.cancel_reason == ""
        assert h.payload == {}
        assert "需要人工判断" in repr(h)

    def test_resume_returns_value(self):
        h = PauseHandle(reason="r")
        assert h.resume({"decision": "approve"}) is True
        assert h.wait(timeout_s=1.0) == {"decision": "approve"}
        assert h.is_paused is False

    def test_resume_twice_is_rejected(self):
        h = PauseHandle(reason="r")
        assert h.resume(1) is True
        assert h.resume(2) is False, "重复恢复必须被拒（否则第二次的值会覆盖）"

    def test_cancel_marks_cancelled(self):
        h = PauseHandle(reason="r")
        assert h.cancel("用户取消") is True
        assert h.is_paused is False
        assert h.cancel_reason == "用户取消"
        assert h.wait(timeout_s=0.1) is CANCELLED

    def test_cancel_twice_is_rejected(self):
        h = PauseHandle(reason="r")
        assert h.cancel() is True
        assert h.cancel() is False

    def test_cancel_after_resume_is_rejected(self):
        h = PauseHandle(reason="r")
        h.resume("v")
        assert h.cancel() is False
        assert h.wait(timeout_s=0.1) == "v"

    def test_cancelled_sentinel_is_falsy_and_singleton(self):
        assert bool(CANCELLED) is False
        from agentnodes.kernel.agent.signals.pause import _Cancelled

        assert _Cancelled() is CANCELLED

    def test_elapsed_is_measured_after_wait(self):
        h = PauseHandle(reason="r")
        assert h.elapsed_s >= 0.0
        h.resume("v")
        h.wait(timeout_s=1.0)
        assert h.elapsed_s >= 0.0


class TestPauseWait:
    def test_timeout_cancels_and_returns_sentinel(self):
        """超时 → 取消分支 → 返回 CANCELLED（**不静默挂死**）。"""
        h = PauseHandle(reason="r", timeout_s=0.05)
        value = h.wait()
        assert value is CANCELLED
        assert h.cancel_reason == "timeout"

    def test_explicit_timeout_argument_wins(self):
        h = PauseHandle(reason="r")
        assert h.wait(timeout_s=0.05) is CANCELLED

    def test_resume_before_wait_is_not_lost(self):
        """「先到保护」：决策先到（resume 先于 wait）也不能丢。"""
        h = PauseHandle(reason="r")
        h.resume("early")
        assert h.wait(timeout_s=1.0) == "early"

    def test_cross_thread_resume(self):
        """resume 可来自另一个线程（HTTP 线程 → 事件循环线程）。"""
        h = PauseHandle(reason="r", timeout_s=2.0)
        threading.Timer(0.05, lambda: h.resume("from-thread")).start()
        assert h.wait() == "from-thread"

    def test_no_timeout_blocks_until_resume(self):
        h = PauseHandle(reason="r")
        threading.Timer(0.05, lambda: h.resume("late")).start()
        t0 = time.perf_counter()
        assert h.wait() == "late"
        assert time.perf_counter() - t0 >= 0.04


class TestAttachPause:
    def test_factory_installs_pause_on_ctx(self):
        class _Ctx:
            pass

        ctx = _Ctx()
        factory = attach_pause(ctx)
        assert callable(factory)
        assert ctx.pause is factory

    def test_pause_creates_handle_and_records_it(self):
        class _Ctx:
            pass

        ctx = _Ctx()
        attach_pause(ctx)
        handle = ctx.pause("需要人工判断", {"k": "v"}, timeout_s=1.0)
        assert isinstance(handle, PauseHandle)
        assert handle.reason == "需要人工判断"
        assert handle.payload == {"k": "v"}
        # 引擎据此发现挂起点
        assert ctx._pause_handle is handle

    def test_second_pause_returns_none_after_resume(self):
        """单次挂起不变量：恢复过一次后不得再挂（否则死循环）。"""
        class _Ctx:
            pass

        ctx = _Ctx()
        attach_pause(ctx)
        first = ctx.pause("第一次", timeout_s=1.0)
        assert first is not None
        ctx.resume_value = "resumed"
        assert ctx.pause("第二次", timeout_s=1.0) is None

    def test_frozen_ctx_degrades_to_none(self):
        """ctx 不可写 → 退化（返回 None 不挂起），**不得抛**。

        工厂内部对 ``ctx._pause_handle = handle`` 做了 try/except 兜底
        ——冻结的 ctx 会抛 AttributeError，被兜底成「不挂起」。
        """
        class _Frozen:
            __slots__ = ("pause",)

            def __init__(self) -> None:
                self.pause = None

        ctx = _Frozen()
        attach_pause(ctx)
        assert ctx.pause("x", timeout_s=1.0) is None


class TestPauseTimeoutError:
    def test_timeout_error_is_a_control_flow_signal_not_an_error(self):
        """2026-12-10：控制流信号改走 BaseException 语义（同 asyncio.CancelledError）。

        宽泛 `except Exception` 不得吞掉超时信号——否则挂起超时会被降级成
        一条普通错误结果。需要捕获它的地方显式写 `except PauseTimeout`。
        """
        assert issubclass(PauseTimeout, BaseException)
        assert not issubclass(PauseTimeout, Exception)


if __name__ == "__main__":  # pragma: no cover
    pytest.main([__file__, "-q"])

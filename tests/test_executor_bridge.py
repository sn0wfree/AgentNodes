"""ExecutorBridge 测试 —— 真实子进程池（spawn），覆盖派发/结果/异常/取消/隔离。

注意：spawn 要求任务函数是**模块级**可 pickle 对象；lambda/闭包会失败——
这本身就是 T2 契约的一部分（JobSpec 载荷必须可 pickle）。
"""
from __future__ import annotations

import time

import pytest

from agentnodes.kernel.runtimes.executor_bridge import (
    ExecutorBridge,
    JobResult,
    JobSpec,
)

# Pin all tests in this file to the same xdist worker.
# 本模块每个测试都自建 spawn 子进程池（size=2）。CPU 满载时（实测 -n 12）
# 主进程 clear() 跨进程 Event 的可见性延迟会超过 dispatch→worker 取任务的时间，
# worker 仍看到 cancel 标志 → 返回 "cancelled before start" →
# test_cancel_with_no_in_flight_keeps_pool_alive 稳定失败（-n 8 不失败）。
# loadgroup 分布器把同组测试固定在同一 worker，代价是本文件不再跨 worker 并行。
pytestmark = pytest.mark.xdist_group("executor_bridge")


# ── 模块级任务（spawn 可 pickle） ────────────────────────


def add(a: int, b: int) -> int:
    return a + b


def boom() -> None:
    raise RuntimeError("worker exploded")


def slow(seconds: float) -> str:
    time.sleep(seconds)
    return "done"


@pytest.fixture(scope="module")
def bridge():
    """**模块级**共享池 + 预热。

    2026-12-03 修「覆盖跑批下的间歇性失败」（P0-1，审计见
    docs/design/test-coverage-audit-and-plan-20261203.md §4-1）：
    失败形态是 ``collect timeout 10.0s``——**不是 cancel 竞态**。
    根因是 **spawn 成本**：原夹具是函数级，每例新建 size=2 的池 → 10 例 = 20 次
    Windows spawn 冷启动（实测无覆盖 26s / 有覆盖 29s）。在 ``-n 12`` 满载 +
    覆盖插桩下，spawn 挤不进 job 的 10s 预算 → 假超时。

    两处修法：
    1. **模块级池**：20 次 spawn → 2 次，本文件 CPU 压力降一个量级；
    2. **预热**：先跑一个平凡 job，强制 spawn 完成 → 后续用例面对的都是
       **热池**，job 的 timeout 只需覆盖队列延迟。

    模块级安全：本文件的用例都不破坏池（唯一硬杀 worker 的
    ``test_cancel_hard_timeout_terminates_workers_then_pool_heals`` 是最后一个用
    池的用例，且桥自愈：``ensure_alive()`` 会重建）。
    """
    b = ExecutorBridge(size=2)
    b.start()
    warm = b.run(JobSpec(job_id="warmup", fn=add, args=(0, 0), timeout=120.0))
    assert warm.ok, f"pool warmup failed: {warm.error}"
    b.drain_events()  # 清掉预热产生的事件（避免污染事件类断言）
    yield b
    b.shutdown(force=True)


# ── 基本派发 ─────────────────────────────────────────────


def test_run_job_returns_value(bridge):
    result = bridge.run(JobSpec(job_id="j1", fn=add, args=(2, 3)))
    assert isinstance(result, JobResult)
    assert result.ok and result.value == 5
    assert result.seconds >= 0


def test_kwargs_passed(bridge):
    result = bridge.run(JobSpec(job_id="j2", fn=dict, kwargs={"x": 1}))
    assert result.ok and result.value == {"x": 1}


def test_job_events_emitted(bridge):
    bridge.run(JobSpec(job_id="j3", fn=add, args=(1, 1)))
    time.sleep(0.2)  # 事件异步写入
    events = bridge.drain_events()
    kinds = [k for k, _ in events]
    assert "job.started" in kinds and "job.completed" in kinds


# ── 故障隔离（T2 的核心价值） ────────────────────────────


def test_job_exception_does_not_break_pool(bridge):
    bad = bridge.run(JobSpec(job_id="bad", fn=boom))
    assert not bad.ok and "worker exploded" in (bad.error or "")

    good = bridge.run(JobSpec(job_id="good", fn=add, args=(10, 20)))
    assert good.ok and good.value == 30  # 池仍可用


def test_worker_crash_does_not_kill_parent(bridge):
    """job 抛错只影响该 job；主进程继续运行（进程边界 = 安全边界）。"""
    bridge.run(JobSpec(job_id="crash", fn=boom))
    assert all(p.is_alive() or p.exitcode is not None for p in bridge._workers)
    assert bridge.run(JobSpec(job_id="after", fn=add, args=(1, 2))).ok


# ── 载荷约束（真实契约） ─────────────────────────────────


def test_unpicklable_payload_is_rejected_not_silent(bridge):
    """闭包不可 pickle → 派发即 TypeError（明确报错，不静默丢任务）。"""
    local = lambda: 1  # noqa: E731 —— 故意违反契约
    with pytest.raises(TypeError, match="不可 pickle"):
        bridge.dispatch(JobSpec(job_id="unpicklable", fn=local))


# ── 取消 ─────────────────────────────────────────────────


def test_cancel_with_no_in_flight_keeps_pool_alive(bridge):
    """无在飞任务时 cancel 只设标志，不得杀池（旧实现的真 bug）。

    2026-12-03（P0-1）：timeout 10→30s。夹具已改为**模块级共享池 + 预热**
    （spawn 成本从 20 次降到 2 次），这里再留一道余量——万一走到
    ``ensure_alive()`` 重建路径（硬杀后），重建仍要 spawn。
    """
    bridge.cancel()
    assert all(p.is_alive() for p in bridge._workers)
    # 后续任务仍可执行（dispatch 会清标志）
    result = bridge.run(JobSpec(job_id="c1", fn=add, args=(1, 1), timeout=30.0))
    assert result.ok and result.value == 2


def test_cancel_hard_timeout_terminates_workers_then_pool_heals(bridge):
    """硬杀 worker 后池自愈：ensure_alive() 重建并 spawn 新 worker，后续任务仍可跑。

    2026-12-04：timeout 10→30s（P0-1 同源漏网的一条）。本用例走的正是**重建路径**：
    ``cancel(hard_timeout=0.3)`` 硬杀 worker 后，``run()`` 必须先 ``ensure_alive()``
    换队列并**再 spawn** 一批 worker——spawn 冷启动成本（Windows spawn，-n 12 满载
    下更慢）要从收任务预算里扣。实测机器有负载时（-n 12 全量墙钟 ~150s，平常约
    119s）10s 不够，收任务阶段报 ``collect timeout 10.0s``——**不是逻辑错，是预算
    不够**。这里与兄弟用例 ``test_cancel_with_no_in_flight_keeps_pool_alive``
    （2026-12-03 P0-1 已放宽到 30s）取同一余量。
    """
    bridge.dispatch(JobSpec(job_id="s1", fn=slow, args=(5.0,), timeout=30.0))
    time.sleep(0.2)
    bridge.cancel(hard_timeout=0.3)  # 超时后硬杀
    time.sleep(0.3)
    # 硬杀后池自愈：ensure_alive 在 run 时重建 worker
    healed = bridge.run(JobSpec(job_id="after-cancel", fn=add, args=(2, 2), timeout=30.0))
    assert healed.ok and healed.value == 4


# ── 生命周期 ─────────────────────────────────────────────


def test_context_manager_lifecycle():
    with ExecutorBridge(size=1) as b:
        assert b.run(JobSpec(job_id="x", fn=add, args=(1, 1))).ok
    assert not b._started


def test_shutdown_is_idempotent(bridge):
    bridge.shutdown()
    bridge.shutdown()  # 再次调用不抛

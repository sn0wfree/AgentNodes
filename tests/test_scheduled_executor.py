"""Tests for ScheduledResearchExecutor — asyncio mode + study dispatch."""

from __future__ import annotations

import asyncio
import sys
import threading
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from agentnodes.apps.scheduled_research.executor import ScheduledResearchExecutor
from agentnodes.apps.scheduled_research.models import JobStatus, ScheduledResearchJob
from agentnodes.apps.scheduled_research.store import ScheduledResearchStore


class ExecutorTestCase(unittest.IsolatedAsyncioTestCase):

    def setUp(self) -> None:
        self.tmpdir = TemporaryDirectory()
        self.db_path = Path(self.tmpdir.name) / "goals.db"
        self.store = ScheduledResearchStore(path=self.db_path)

    def tearDown(self) -> None:
        self.store.close()
        self.tmpdir.cleanup()

    async def test_tick_dispatches_due_job(self) -> None:
        dispatched: list[str] = []

        async def fn(job):
            dispatched.append(job.id)
            return f"study_of_{job.id}"

        executor = ScheduledResearchExecutor(
            self.store, tick_interval=60.0, dispatch_fn=fn,
        )
        job = ScheduledResearchJob(
            id="due_1", workspace=self.tmpdir.name, strategy_name="s1",
            next_run_at=time.time() - 1,  # already due
        )
        self.store.add(job)

        await executor._tick()

        self.assertEqual(dispatched, ["due_1"])
        found = self.store.get("due_1")
        self.assertEqual(found.status, JobStatus.COMPLETED)
        self.assertEqual(found.last_run_id, "study_of_due_1")
        self.assertIsNotNone(found.last_run_at)
        executor.stop()

    async def test_tick_skips_not_due(self) -> None:
        dispatched: list[str] = []

        async def fn(job):
            dispatched.append(job.id)

        executor = ScheduledResearchExecutor(self.store, dispatch_fn=fn)
        job = ScheduledResearchJob(
            id="future_1", workspace=self.tmpdir.name, strategy_name="s1",
            next_run_at=time.time() + 3600,
        )
        self.store.add(job)

        await executor._tick()

        self.assertEqual(dispatched, [])
        found = self.store.get("future_1")
        self.assertEqual(found.status, JobStatus.PENDING)

    async def test_tick_skips_cancelled(self) -> None:
        dispatched: list[str] = []

        async def fn(job):
            dispatched.append(job.id)

        executor = ScheduledResearchExecutor(self.store, dispatch_fn=fn)
        job = ScheduledResearchJob(
            id="cancelled_1", workspace=self.tmpdir.name, strategy_name="s1",
            next_run_at=time.time() - 1, status=JobStatus.CANCELLED,
        )
        self.store.add(job)

        await executor._tick()

        self.assertEqual(dispatched, [])

    async def test_dispatch_failure_records_error(self) -> None:
        async def fn(job):
            raise RuntimeError("boom")

        executor = ScheduledResearchExecutor(self.store, dispatch_fn=fn)
        job = ScheduledResearchJob(
            id="fail_1", workspace=self.tmpdir.name, strategy_name="s1",
            next_run_at=time.time() - 1,
        )
        self.store.add(job)

        await executor._tick()

        found = self.store.get("fail_1")
        self.assertEqual(found.status, JobStatus.FAILED)
        self.assertIn("boom", found.config.get("last_error", ""))

    async def test_recurring_interval_reschedules(self) -> None:
        executor = ScheduledResearchExecutor(
            self.store, dispatch_fn=lambda job: None,
        )
        job = ScheduledResearchJob(
            id="int_1", workspace=self.tmpdir.name, strategy_name="s1",
            interval_ms=60_000, next_run_at=time.time() - 1,
        )
        self.store.add(job)

        await executor._tick()

        found = self.store.get("int_1")
        self.assertEqual(found.status, JobStatus.PENDING)
        self.assertGreater(found.next_run_at, time.time())

    async def test_recurring_cron_reschedules(self) -> None:
        executor = ScheduledResearchExecutor(
            self.store, dispatch_fn=lambda job: None,
        )
        job = ScheduledResearchJob(
            id="cron_1", workspace=self.tmpdir.name, strategy_name="s1",
            cron="0 * * * *", next_run_at=time.time() - 1,
        )
        self.store.add(job)

        await executor._tick()

        found = self.store.get("cron_1")
        self.assertEqual(found.status, JobStatus.PENDING)
        self.assertGreater(found.next_run_at, time.time())

    async def test_recurring_interval_failure_keeps_failed_status(self) -> None:
        """recurring job 失败后必须留下 FAILED，不能被重排成 PENDING。

        回归点（缺陷 B，2026-12-12）：``_schedule_next`` 无条件把 status 重置为
        PENDING，把 ``_dispatch_async`` 刚写入的 FAILED 覆盖掉 —— recurring job
        的失败永远不落库，运维看到的永远是 pending。

        契约依据：``ScheduledResearchJob.is_due`` 明确排除 FAILED
        （tests/test_scheduled_research.py::test_is_due_failed），即「FAILED = 失败
        即停，等人工介入」；batch3 设计 §5.1 也要求「调度记录留 FAILED + 可读原因」。
        """
        async def fn(job):
            raise RuntimeError("boom")

        executor = ScheduledResearchExecutor(self.store, dispatch_fn=fn)
        job = ScheduledResearchJob(
            id="int_fail", workspace=self.tmpdir.name, strategy_name="s1",
            interval_ms=60_000, next_run_at=time.time() - 1,
        )
        self.store.add(job)

        await executor._tick()

        found = self.store.get("int_fail")
        self.assertEqual(found.status, JobStatus.FAILED)
        self.assertIn("boom", found.config.get("last_error", ""))

    async def test_recurring_cron_failure_keeps_failed_status(self) -> None:
        """cron 形式的 recurring job 同样必须留下 FAILED。"""
        async def fn(job):
            raise RuntimeError("boom")

        executor = ScheduledResearchExecutor(self.store, dispatch_fn=fn)
        job = ScheduledResearchJob(
            id="cron_fail", workspace=self.tmpdir.name, strategy_name="s1",
            cron="0 * * * *", next_run_at=time.time() - 1,
        )
        self.store.add(job)

        await executor._tick()

        found = self.store.get("cron_fail")
        self.assertEqual(found.status, JobStatus.FAILED)
        self.assertIn("boom", found.config.get("last_error", ""))

    async def test_one_shot_job_is_not_dispatched_twice(self) -> None:
        """一次性 job（无 cron / interval）跑完后不再被 tick 重复派发（D-05）。

        回归点：``ScheduledResearchJob.is_due`` 允许 ``COMPLETED`` 状态，而
        ``_schedule_next`` 对**非 recurring** 的 job 直接 return、不推进
        ``next_run_at`` —— 一次性 job 成功后 next_run_at 仍停在过去的时间点，
        于是每个 tick 都被判为到期并重新派发（实测 3 次 tick → 3 次派发）。
        """
        dispatched: list[str] = []

        async def fn(job):
            dispatched.append(job.id)
            return "ok"

        executor = ScheduledResearchExecutor(self.store, dispatch_fn=fn)
        job = ScheduledResearchJob(
            id="once_1", workspace=self.tmpdir.name, strategy_name="s1",
            next_run_at=time.time() - 1,
        )
        self.store.add(job)

        await executor._tick()
        await executor._tick()
        await executor._tick()

        self.assertEqual(dispatched, ["once_1"], "一次性 job 被重复派发")
        found = self.store.get("once_1")
        self.assertEqual(found.status, JobStatus.COMPLETED)
        self.assertFalse(found.is_due(), "一次性任务跑完后仍被判为到期")

    async def test_sync_dispatch_fn_supported(self) -> None:
        calls: list[str] = []
        executor = ScheduledResearchExecutor(
            self.store,
            dispatch_fn=lambda job: calls.append(job.id) or "sync_ok",
        )
        job = ScheduledResearchJob(
            id="sync_1", workspace=self.tmpdir.name, strategy_name="s1",
            next_run_at=time.time() - 1,
        )
        self.store.add(job)

        await executor._tick()

        self.assertEqual(calls, ["sync_1"])
        found = self.store.get("sync_1")
        self.assertEqual(found.status, JobStatus.COMPLETED)
        self.assertEqual(found.last_run_id, "sync_ok")

    async def test_run_once_async(self) -> None:
        executor = ScheduledResearchExecutor(
            self.store, dispatch_fn=lambda job: "ran",
        )
        job = ScheduledResearchJob(
            id="run_1", workspace=self.tmpdir.name, strategy_name="s1",
            next_run_at=time.time() + 3600,
        )
        self.store.add(job)

        ok = await executor.run_once_async("run_1")
        self.assertTrue(ok)
        found = self.store.get("run_1")
        self.assertEqual(found.status, JobStatus.COMPLETED)

    async def test_run_once_async_not_found(self) -> None:
        executor = ScheduledResearchExecutor(self.store)
        self.assertFalse(await executor.run_once_async("ghost"))

    async def test_recover_stale_running_on_start(self) -> None:
        """_run_loop recovers stale RUNNING jobs before ticking."""
        job = ScheduledResearchJob(
            id="stale_1", workspace=self.tmpdir.name, strategy_name="s1",
            status=JobStatus.RUNNING, next_run_at=time.time() - 1,
        )
        self.store.add(job)
        dispatched: list[str] = []

        async def fn(job):
            dispatched.append(job.id)

        executor = ScheduledResearchExecutor(
            self.store, tick_interval=0.05, dispatch_fn=fn,
        )
        loop = asyncio.get_running_loop()
        executor.start(loop=loop)
        try:
            # 2 ticks: recovery happens inside _run_loop before first tick
            await asyncio.sleep(0.15)
        finally:
            executor.stop()
            await asyncio.sleep(0)

        self.assertGreaterEqual(len(dispatched), 1)
        found = self.store.get("stale_1")
        self.assertEqual(found.status, JobStatus.COMPLETED)

    async def test_default_dispatch_study_bridge(self) -> None:
        """``target='study'`` 已移除：必须**显式失败**，不得静默 no-op。

        2026-11-05 批次 3：apps/study 归档后，这条默认派发路径没有目标了。
        契约变更（docs/design/batch3-study-removal-design-20261105.md §5.1）：
        抛 RuntimeError + 调度记录留 FAILED + 可读原因 —— 用户能区分
        「没配好」与「跑完了」。静默成功会让运维以为任务真的执行过。
        """
        executor = ScheduledResearchExecutor(self.store)
        job = ScheduledResearchJob(
            id="bridge_1", workspace=self.tmpdir.name, strategy_name="s1",
            prompt="研究动量因子", next_run_at=time.time() - 1,
        )
        self.store.add(job)

        await executor._tick()

        found = self.store.get("bridge_1")
        self.assertEqual(found.status, JobStatus.FAILED)
        self.assertIn("apps/study", found.config.get("last_error", ""))
        self.assertIn("batch 3", found.config.get("last_error", ""))

    async def test_legacy_autoresearch_target(self) -> None:
        """'autoresearch' target falls back to the subprocess path."""
        executor = ScheduledResearchExecutor(self.store)
        job = ScheduledResearchJob(
            id="legacy_1", workspace=self.tmpdir.name, strategy_name="s1",
            target="autoresearch", next_run_at=time.time() - 1,
        )
        self.store.add(job)

        with patch.object(
            executor, "_default_dispatch_subprocess",
            return_value=None,
        ) as mock_sub:
            await executor._tick()

        mock_sub.assert_called_once()
        self.assertEqual(mock_sub.call_args.args[0].id, "legacy_1")
        found = self.store.get("legacy_1")
        self.assertEqual(found.status, JobStatus.COMPLETED)

    async def test_legacy_autoresearch_dispatch_runs_off_event_loop(self) -> None:
        """P1-15：autoresearch 的阻塞 subprocess 派发不得在事件循环线程执行。"""
        executor = ScheduledResearchExecutor(self.store)
        job = ScheduledResearchJob(
            id="legacy_offloop", workspace=self.tmpdir.name, strategy_name="s1",
            target="autoresearch", next_run_at=time.time() - 1,
        )
        self.store.add(job)
        loop_thread = threading.get_ident()
        seen: dict = {}

        def fake_sub(j):
            seen["thread"] = threading.get_ident()
            seen["job"] = j

        with patch.object(executor, "_default_dispatch_subprocess", side_effect=fake_sub):
            await executor._tick()

        self.assertEqual(seen["job"].id, "legacy_offloop")
        self.assertNotEqual(seen["thread"], loop_thread)


class ExecutorThreadModeTest(unittest.TestCase):
    """CLI (thread) mode — start() without a loop."""

    def setUp(self) -> None:
        self.tmpdir = TemporaryDirectory()
        self.db_path = Path(self.tmpdir.name) / "goals.db"
        self.store = ScheduledResearchStore(path=self.db_path)

    def tearDown(self) -> None:
        self.store.close()
        self.tmpdir.cleanup()

    def test_start_stop_thread_mode(self) -> None:
        executor = ScheduledResearchExecutor(
            self.store, tick_interval=0.05,
            dispatch_fn=lambda job: None,
        )
        executor.start()
        try:
            time.sleep(0.15)
        finally:
            executor.stop()
        self.assertFalse(executor._running)

    def test_run_once_blocking(self) -> None:
        executor = ScheduledResearchExecutor(
            self.store, dispatch_fn=lambda job: "ran_once",
        )
        job = ScheduledResearchJob(
            id="run_1", workspace=self.tmpdir.name, strategy_name="s1",
            next_run_at=time.time() + 3600,
        )
        self.store.add(job)

        ok = executor.run_once("run_1")
        self.assertTrue(ok)
        found = self.store.get("run_1")
        self.assertEqual(found.status, JobStatus.COMPLETED)
        self.assertEqual(found.last_run_id, "ran_once")

    def test_thread_mode_runs_a_single_scheduler_loop(self) -> None:
        """线程模式只允许**一个**调度循环（D-04）。

        回归点：``start()`` 线程分支此前既 ``ensure_future(self._run_loop())``
        建了一份 task，又让线程 ``run_until_complete(self._run_loop())`` 再建
        一份协程 —— 同一个 loop 上跑两份调度循环（实测 2 份），DB 轮询与
        任务派发都翻倍，且 stop() 取消的是没在跑的那一份。
        """
        started: list[int] = []

        class _CountingExecutor(ScheduledResearchExecutor):
            async def _run_loop(self):
                started.append(1)
                await super()._run_loop()

        executor = _CountingExecutor(
            self.store, tick_interval=0.05, dispatch_fn=lambda job: None,
        )
        executor.start()
        try:
            time.sleep(0.2)
        finally:
            executor.stop()

        self.assertEqual(
            len(started), 1,
            f"线程模式起了 {len(started)} 个调度循环（应为 1）",
        )

    def test_thread_mode_stop_interrupts_the_running_dispatch(self) -> None:
        """stop() 之后，正在执行的派发必须被取消（D-04 修复后的行为保证）。

        修复前 stop() 取消的是 ``ensure_future`` 那份 task，而线程里
        ``run_until_complete`` 等的是另一份 —— 真正在跑的那份收不到取消信号。

        **这条不是回归判据**：修复前究竟哪份 task 抢到派发取决于调度顺序，
        因此修复前可能偶然通过。真正的回归判据是上一个用例
        （一个 executor 只能有一个调度循环）。本用例只保证修复后的行为。
        """
        entered = threading.Event()
        cancelled = threading.Event()

        async def fn(job):
            entered.set()
            try:
                await asyncio.sleep(30)  # 卡在**可取消**的 await 点
            except asyncio.CancelledError:
                cancelled.set()
                raise

        job = ScheduledResearchJob(
            id="stuck_1", workspace=self.tmpdir.name, strategy_name="s1",
            next_run_at=time.time() - 1,
        )
        self.store.add(job)

        executor = ScheduledResearchExecutor(
            self.store, tick_interval=0.05, dispatch_fn=fn,
        )
        executor.start()
        try:
            self.assertTrue(entered.wait(5.0), "调度循环没有开始派发")
            executor.stop()
            self.assertTrue(
                cancelled.wait(5.0),
                "stop() 的取消没有到达正在执行的派发",
            )
            executor._thread.join(timeout=5.0)
            self.assertFalse(
                executor._thread.is_alive(),
                "stop() 没有停掉正在运行的调度循环",
            )
        finally:
            executor.stop()


if __name__ == "__main__":
    unittest.main()

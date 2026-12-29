"""Scheduled Research executor — asyncio scheduler for study dispatch.

Two run modes:
- **server mode** — ``start(loop=main_loop)`` registers an asyncio task
  on the API server's event loop; jobs dispatch to the in-process study
  system (``core/study/bootstrap`` + ``StudyScheduler``).
- **CLI mode** — ``start()`` with no loop spawns a background thread +
  private event loop (legacy behaviour, used by the CLI).

The default dispatch resolves by ``job.target``:
- ``'study'`` (default): create a study via the shared bootstrap and
  submit it to the scheduler; ``job.last_run_id`` = study_id.
- ``'autoresearch'`` (legacy): subprocess ``agentnodes
  autoresearch`` (defensive fallback; new jobs are all ``'study'``).

A custom ``dispatch_fn`` may be sync or async (return value, when
truthy, is stored as ``job.last_run_id``).
"""

from __future__ import annotations

import asyncio
import inspect
import logging
import subprocess
import threading
import time
from typing import Awaitable, Callable, Optional

from agentnodes.apps.scheduled_research.cron_parser import next_cron_trigger
from agentnodes.apps.scheduled_research.models import JobStatus, ScheduledResearchJob
from agentnodes.apps.scheduled_research.store import ScheduledResearchStore

logger = logging.getLogger(__name__)

DispatchFn = Callable[[ScheduledResearchJob], Optional[Awaitable[Optional[str]]]]


class ScheduledResearchExecutor:
    """Async scheduler that runs research jobs at specified times.

    Usage (server):
        executor = ScheduledResearchExecutor(store, scheduler=study_scheduler)
        executor.start(loop=asyncio.get_running_loop())
        ...
        executor.stop()

    Usage (CLI, background thread):
        executor = ScheduledResearchExecutor(store)
        executor.start()
        ...
        executor.stop()
    """

    def __init__(
        self,
        store: ScheduledResearchStore,
        tick_interval: float = 60.0,
        dispatch_fn: DispatchFn | None = None,
        scheduler: Optional[object] = None,
    ) -> None:
        self._store = store
        self._tick_interval = tick_interval
        self._dispatch_fn = dispatch_fn or self._dispatch_by_target
        # ``scheduler`` 参数保留以兼容既有调用点。2026-11-05 批次 3 后
        # study 目标已移除，默认 dispatch 不再使用它；自定义 dispatch_fn
        # 仍可自行取用。
        self._scheduler = scheduler
        self._running = False
        self._task: asyncio.Task | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None

    def start(self, loop: asyncio.AbstractEventLoop | None = None) -> None:
        """Start the scheduler.

        ``loop`` given → register an asyncio task on that loop (server
        mode). ``loop`` None → spawn a background thread with its own
        event loop (CLI mode).
        """
        if self._running:
            return
        self._running = True
        if loop is not None:
            self._loop = loop
            self._task = loop.create_task(self._run_loop())
            logger.info("Scheduled research executor started on main loop (tick=%ss)",
                        self._tick_interval)
            return
        self._loop = asyncio.new_event_loop()
        self._task = asyncio.ensure_future(self._run_loop(), loop=self._loop)
        self._thread = threading.Thread(
            target=self._run_loop_sync,
            daemon=True,
            name="scheduled-research-executor",
        )
        self._thread.start()
        logger.info("Scheduled research executor started (tick=%ss)", self._tick_interval)

    def stop(self) -> None:
        """Stop the scheduler (best-effort cancel)."""
        if not self._running:
            return
        self._running = False
        if self._task is not None:
            if self._loop is not None and self._thread is not None:
                self._loop.call_soon_threadsafe(self._task.cancel)
            else:
                self._task.cancel()
        logger.info("Scheduled research executor stopped")

    def run_once(self, job_id: str) -> bool:
        """Immediately run a specific job once (blocking).

        Returns True if the job was found and dispatched.
        """
        job = self._store.get(job_id)
        if job is None:
            return False
        result = self._dispatch(job)
        if inspect.isawaitable(result):
            if self._loop is not None:
                asyncio.run_coroutine_threadsafe(result, self._loop).result()
            else:
                asyncio.run(result)  # noqa: RUF006 — caller blocks anyway
        return True

    async def run_once_async(self, job_id: str) -> bool:
        """Immediately run a specific job once (async, awaits dispatch)."""
        job = self._store.get(job_id)
        if job is None:
            return False
        await self._dispatch_async(job)
        return True

    # ── internals ──────────────────────────────────────────────────

    def _run_loop_sync(self) -> None:
        """Run the event loop in a thread (CLI mode).

        2026-12-12（D-04）：**只跑 start() 已建好的那个 task**。此前这里
        又 ``self._run_loop()`` 新建一份协程，与 start() 里的
        ``ensure_future(self._run_loop(), loop=...)`` 叠成两份调度循环 ——
        同一个 loop 上跑两份 tick（DB 轮询与派发翻倍），且 stop() 取消的是
        没在跑的那一份，真正在跑的循环收不到取消信号。
        """
        asyncio.set_event_loop(self._loop)
        assert self._loop is not None
        assert self._task is not None
        try:
            self._loop.run_until_complete(self._task)
        except (asyncio.CancelledError, Exception):  # noqa: BLE001 —— stop() 取消即退出
            # stop() 取消 task → run_until_complete 抛 CancelledError；
            # 线程到此结束即可，不外泄异常噪声。
            pass

    async def _run_loop(self) -> None:
        """Main scheduler loop."""
        # Recover stale running jobs
        recovered = self._store.recover_stale_running()
        if recovered:
            logger.info("Recovered %d stale running jobs", recovered)

        while self._running:
            try:
                await self._tick()
            except asyncio.CancelledError:
                break
            except Exception:  # noqa: BLE001
                logger.exception("Scheduler tick failed")
            await asyncio.sleep(self._tick_interval)

    async def _tick(self) -> None:
        """Check for due jobs and dispatch them."""
        now = time.time()
        jobs = self._store.load()

        for job in jobs:
            if job.is_due(now):
                await self._dispatch_async(job)

    async def _dispatch_async(self, job: ScheduledResearchJob) -> None:
        """Dispatch a single job (awaits async dispatch_fn)."""
        # M2-A / G11：纵深复检——DB 可能被手工改坏，派发前再确认 workspace
        # 仍在允许的工作区根内（与 L1 create 端点同一判据）。
        if job.workspace:
            from agentnodes.foundation.utils.path_scope import resolve_workspace

            try:
                resolve_workspace(job.workspace)
            except ValueError as exc:
                logger.warning("Job %s skipped: %s", job.id, exc)
                self._schedule_next(job)
                self._store.update(job)
                return

        self._mark_running(job)
        try:
            result = self._dispatch_fn(job)
            if inspect.isawaitable(result):
                result = await result
            # Success
            if result:
                job.last_run_id = str(result)
            job.status = JobStatus.COMPLETED
            logger.info("Job %s completed successfully", job.id)
        except Exception as exc:  # noqa: BLE001
            job.status = JobStatus.FAILED
            job.config["last_error"] = str(exc)
            logger.error("Job %s failed: %s", job.id, exc)

        self._schedule_next(job)
        self._store.update(job)

    def _dispatch(self, job: ScheduledResearchJob) -> Optional[Awaitable[Optional[str]]]:
        """Sync variant of ``_dispatch_async`` — may return an awaitable."""
        # M2-A / G11：同步派发同样做 workspace containment 复检。
        if job.workspace:
            from agentnodes.foundation.utils.path_scope import resolve_workspace

            try:
                resolve_workspace(job.workspace)
            except ValueError as exc:
                logger.warning("Job %s skipped: %s", job.id, exc)
                self._schedule_next(job)
                self._store.update(job)
                return None

        self._mark_running(job)
        try:
            result = self._dispatch_fn(job)
            if not inspect.isawaitable(result):
                if result:
                    job.last_run_id = str(result)
                job.status = JobStatus.COMPLETED
                logger.info("Job %s completed successfully", job.id)
                self._schedule_next(job)
                self._store.update(job)
            return result
        except Exception as exc:  # noqa: BLE001
            job.status = JobStatus.FAILED
            job.config["last_error"] = str(exc)
            logger.error("Job %s failed: %s", job.id, exc)
            self._schedule_next(job)
            self._store.update(job)
            return None

    def _mark_running(self, job: ScheduledResearchJob) -> None:
        job.status = JobStatus.RUNNING
        job.last_run_at = time.time()
        self._store.update(job)

    def _schedule_next(self, job: ScheduledResearchJob) -> None:
        """Update next_run_at for recurring jobs (called before store.update)."""
        if job.status == JobStatus.CANCELLED:
            return
        if not job.is_recurring():
            # 2026-12-12（D-05）：一次性任务跑完不再排下一次。此前这里直接
            # return，next_run_at 仍停在过去的时间点，而 ScheduledResearchJob.
            # is_due 允许 COMPLETED 状态 —— 于是每个 tick 都被判为到期并
            # 重新派发一遍（实测 3 次 tick → 3 次派发）。
            # 失败（FAILED）时保留原 next_run_at 供排查。
            if job.status == JobStatus.COMPLETED:
                job.next_run_at = 0.0
            return
        try:
            if job.cron:
                job.next_run_at = next_cron_trigger(job.cron)
            elif job.interval_ms > 0:
                job.next_run_at = time.time() + job.interval_ms / 1000
            # 2026-12-12（缺陷 B）：失败状态必须留得住。原实现无条件重置为
            # PENDING，把 _dispatch_async / _dispatch 里刚写入的 FAILED 覆盖掉 ——
            # recurring job 的失败永远不落库，运维看到的永远是 pending。
            # 契约依据：ScheduledResearchJob.is_due 明确排除 FAILED（失败即停、
            # 等人工介入），batch3 设计 §5.1 亦要求「调度记录留 FAILED + 可读原因」。
            if job.status != JobStatus.FAILED:
                job.status = JobStatus.PENDING  # Reset for next run
        except Exception as exc:  # noqa: BLE001
            logger.error("Failed to compute next_run_at for %s: %s", job.id, exc)
            job.status = JobStatus.FAILED
            job.config["last_error"] = str(exc)

    # ── default dispatch: by target ────────────────────────────────

    async def _dispatch_by_target(
        self, job: ScheduledResearchJob
    ) -> Optional[str]:
        if job.target == "autoresearch":
            # P1-15：subprocess.run(timeout=3600) 是阻塞调用——放到线程里，
            # 不再冻结 server 模式下的 API 事件循环。
            await asyncio.to_thread(self._default_dispatch_subprocess, job)
            return None
        if job.target == "study":
            return await self._default_dispatch_study(job)
        raise RuntimeError(
            f"scheduled job {job.id}: unknown target {job.target!r} "
            f"(known: 'study', 'autoresearch')"
        )

    async def _default_dispatch_study(self, job: ScheduledResearchJob) -> str:
        """``target='study'`` 已随 apps/study 移除（2026-11-05 批次 3）。

        **为什么抛错而不是静默 no-op**：静默会让用户以为定时任务跑成功了。
        调度记录必须留 failed 状态与可读原因，运维才能区分「没配好」
        与「跑完了」。

        调度器骨架（cron 计算 + ``scheduled_jobs`` 表 + asyncio 循环）是
        通用能力，保留；只有这个默认目标失效。要恢复定时研究，需要业务
        侧重新提供 study 实现并注册 dispatch 目标（见
        ``docs/design/agentnodes-split-plan-20261104.md`` 后续项）。
        """
        raise RuntimeError(
            f"scheduled job {job.id}: target='study' is no longer available "
            f"—— apps/study was removed in subtraction batch 3 (2026-11-05). "
            f"Use target='autoresearch' (subprocess) or remove this job."
        )

    def _default_dispatch_subprocess(self, job: ScheduledResearchJob) -> None:
        """Legacy dispatch: run autoresearch as subprocess."""
        cmd = [
            "agentnodes", "autoresearch",
            job.workspace,
            "--strategy", job.strategy_name,
            "--max-rounds", str(job.max_rounds),
        ]
        if job.prompt:
            cmd.extend(["--prompt", job.prompt])

        logger.info("Running: %s", " ".join(cmd))
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=3600,  # 1 hour max
            check=False,
        )

        if result.returncode != 0:
            raise RuntimeError(
                f"autoresearch failed (exit {result.returncode}): {result.stderr[:500]}"
            )

        logger.info("autoresearch completed for job %s", job.id)

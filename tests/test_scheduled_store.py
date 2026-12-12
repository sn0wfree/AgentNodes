"""ScheduledResearchStore 的并发纪律测试（D-06，2026-12-12）。

回归点：``add`` / ``update`` / ``delete`` / ``recover_stale_running`` 四个写方法
都加了 ``@synchronized``，而 ``load`` / ``get`` / ``list_jobs`` 三个读方法没有 ——
同一个 SQLite 连接（`check_same_thread=False`）被 API 线程与调度器线程共享时，
读写可以在同一把锁之外交错。

判据：持锁期间（模拟并发写方）读方法必须**阻塞**，与写方法同纪律。
"""
from __future__ import annotations

import sys
import threading
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from agentnodes.apps.scheduled_research.store import ScheduledResearchStore


class StoreLockDisciplineTest(unittest.TestCase):
    """读方法必须与写方法共用同一把锁。"""

    def setUp(self) -> None:
        self.tmpdir = TemporaryDirectory()
        self.store = ScheduledResearchStore(path=Path(self.tmpdir.name) / "goals.db")

    def tearDown(self) -> None:
        self.store.close()
        self.tmpdir.cleanup()

    def _assert_serialized_with_writes(self, call, label: str) -> None:
        done = threading.Event()

        def reader() -> None:
            call()
            done.set()

        with self.store._lock:  # 模拟并发写方持有锁
            t = threading.Thread(target=reader, daemon=True)
            t.start()
            time.sleep(0.2)
            self.assertFalse(
                done.is_set(),
                f"{label} 没有与写方法共用同一把锁（读在锁外执行）",
            )
        t.join(timeout=5)
        self.assertTrue(done.is_set(), f"{label} 在释放锁后没有继续")

    def test_get_serializes_with_writes(self) -> None:
        self._assert_serialized_with_writes(lambda: self.store.get("nope"), "get()")

    def test_load_serializes_with_writes(self) -> None:
        self._assert_serialized_with_writes(lambda: self.store.load(), "load()")

    def test_list_jobs_serializes_with_writes(self) -> None:
        self._assert_serialized_with_writes(lambda: self.store.list_jobs(), "list_jobs()")


if __name__ == "__main__":
    unittest.main()

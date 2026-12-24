#!/usr/bin/env python
"""基准：EventStore 逐事件提交 vs 批量异步持久化（2026-12-24）。

对应设计 docs/design/event-log-batch-async-persist-20261224.md §3/§4，
行为回归测试见 tests/test_event_store_batch_persist.py。

测两档负载（临时库，每档独立文件，WAL 默认）：
  - text_delta 小事件（流式回答主路径；旧路径实测 ~2.85 ms/事件）
  - tool_result 20 KB 大事件

基线 = 每 emit 后立即 flush（等价旧逐事件事务路径）；
批量 = 默认 persist_batch_size=256 / persist_flush_interval_s=0.02，
        N 条全部 emit 后一次 flush（另打印只算 emit 循环的非阻塞耗时）。

用法::

    python scripts/dev/bench_event_store_persist.py
    python scripts/dev/bench_event_store_persist.py --events 500 --tool-events 60
"""
from __future__ import annotations

import argparse
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from agentnodes.kernel.session.state.event_store import EventStore  # noqa: E402


def _measure(event_count: int, make_event, *, sync: bool, db_path: Path) -> dict[str, float]:
    store = EventStore(
        db_path=db_path,
        persist_batch_size=1 if sync else max(256, event_count),
        persist_flush_interval_s=0.0 if sync else 5.0,
    )
    try:
        emit_time = 0.0
        t0 = time.perf_counter()
        for i in range(event_count):
            event_type, payload = make_event(i)
            e0 = time.perf_counter()
            store.emit("bench-sess", event_type, payload)
            emit_time += time.perf_counter() - e0
            if sync:
                store.flush()
        total = time.perf_counter() - t0
        if not sync:
            store.flush()
            total = time.perf_counter() - t0
        report = store.health_report()["event_store"]
        return {
            "total_ms": total * 1000.0,
            "emit_ms": emit_time * 1000.0,
            "ms_per_event": total * 1000.0 / max(1, event_count),
            "events_per_s": event_count / max(total, 1e-9),
            "batches": float(report["persist_batches"]),
            "events": float(report["persist_events"]),
        }
    finally:
        store.close()


def _run_case(label: str, count: int, make_event, tmp_dir: Path, suffix: str) -> None:
    sync = _measure(count, make_event, sync=True, db_path=tmp_dir / f"sync-{suffix}.db")
    batch = _measure(count, make_event, sync=False, db_path=tmp_dir / f"batch-{suffix}.db")
    speedup = sync["ms_per_event"] / max(batch["ms_per_event"], 1e-9)
    print(f"== {label}（N={count}）")
    print(
        f"  逐事件 flush 基线 : {sync['total_ms']:8.1f} ms | "
        f"{sync['ms_per_event']:.3f} ms/事件 | {sync['events_per_s']:.0f} 事件/秒"
    )
    print(
        f"  批量异步（含提交）: {batch['total_ms']:8.1f} ms | "
        f"{batch['ms_per_event']:.3f} ms/事件 | {batch['events_per_s']:.0f} 事件/秒 | "
        f"batches={int(batch['batches'])}"
    )
    print(
        f"  只算 emit 循环    : {batch['emit_ms']:8.1f} ms | "
        f"{batch['emit_ms'] / max(1, count):.3f} ms/事件（非阻塞入队）"
    )
    print(f"  加速比（ms/事件）  : {speedup:.1f}x" + ("  [仅当 N ≤ batch_size 时为纯一批]" if count <= 256 else ""))
    print()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--events", type=int, default=300, help="text_delta 事件数")
    ap.add_argument("--tool-events", type=int, default=60, help="20KB tool_result 事件数")
    args = ap.parse_args()

    def small(i: int):
        return "text_delta", {"text": "hello world", "text_id": "t1", "i": i}

    def big(i: int):
        return "tool_result", {"tool": "read_file", "tool_call_id": f"c{i}", "content": "y" * 20000}

    with tempfile.TemporaryDirectory(prefix="agentnodes-bench-events-") as tmp:
        tmp_dir = Path(tmp)
        _run_case("text_delta（流式主路径）", args.events, small, tmp_dir, "delta")
        _run_case("tool_result 20KB", args.tool_events, big, tmp_dir, "tool")
    return 0


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())

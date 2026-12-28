"""审批等待不再阻塞事件循环（阶段 2 · P0 欠账 S3）。

**三条验收路径**（对应任务书完成标准）：

1. **等待期间不阻塞**——审批挂起时，同一事件循环里的其它协程照常推进
   （心跳计数器持续增长）；且等待仍按 `approval_timeout` 走满（没有
   「不阻塞」换来的「提前返回」）。
2. **超时收尾**——超时后按 `approval_on_timeout`（continue / reject）
   正确收尾，终态口径与既有实现一致。
3. **发信号侧并发安全**——决策早到 / 晚到 / 与等待器注册竞态，都不丢
   信号（跨线程投递能被事件循环收到）。

设计依据：`docs/design/loop-approval-nonblocking-20261213.md`。
"""
from __future__ import annotations

import asyncio
import random
import threading
import time
from pathlib import Path

import pytest
from llm_client_mock import patch_llm_client

from agentnodes.foundation.llm import LLMConfig, LLMResponse, ToolCall
from agentnodes.kernel.agent.builtin_tools import build_default_registry
from agentnodes.kernel.agent.loop.core import AgentLoop
from agentnodes.kernel.agent.loop.progress import AgentLoopProgressMixin

# ── Helpers ──────────────────────────────────────────────────────────


class MockLLM:
    def __init__(self, responses):
        self.responses = list(responses)

    def chat(self, messages, **kwargs):
        if not self.responses:
            raise RuntimeError("MockLLM exhausted")
        return self.responses.pop(0)


def _tool_resp(idx: int = 1) -> LLMResponse:
    return LLMResponse(
        content="",
        tool_calls=[ToolCall(id=f"c{idx}", name="list_history", arguments={})],
        finish_reason="tool_calls",
    )


def _text_resp(text: str) -> LLMResponse:
    return LLMResponse(content=text, tool_calls=[], finish_reason="stop")


def _build(
    ws: Path,
    responses: list[LLMResponse],
    *,
    timeout: float = 1.0,
    on_timeout: str = "reject",
    window: int = 3,
    max_iterations: int = 10,
) -> AgentLoop:
    loop = AgentLoop(
        stream_mode=False,
        config=LLMConfig(api_key="sk-test"),
        registry=build_default_registry(),
        workspace=ws,
        max_iterations=max_iterations,
        no_progress_window=window,
        approval_timeout=timeout,
        approval_on_timeout=on_timeout,
    )
    patch_llm_client(loop, MockLLM(responses).chat)
    return loop


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    (tmp_path / "strategies" / "foo").mkdir(parents=True, exist_ok=True)
    return tmp_path


# ── 1. 等待期间不阻塞事件循环 ────────────────────────────────────────


def test_approval_wait_keeps_event_loop_responsive(workspace: Path):
    """审批挂起期间，同 loop 的其它协程照常推进。

    旧实现用 `threading.Event.wait` 阻塞事件循环线程——等待期间整个
    进程停摆（同进程其它请求全部饿死）。这里用心跳协程量化：
    等待窗口内心跳必须持续增长。
    """
    loop = _build(
        workspace,
        [_tool_resp(i) for i in range(1, 4)],
        timeout=1.0,
        on_timeout="reject",
    )

    async def _main():
        ticks = 0
        stop = False

        async def _heartbeat():
            nonlocal ticks
            while not stop:
                await asyncio.sleep(0.01)
                ticks += 1

        hb = asyncio.create_task(_heartbeat())
        await asyncio.sleep(0.05)      # 让心跳先跑起来（基线）
        t0 = time.perf_counter()
        r = await loop.arun("等待审批的任务")
        elapsed = time.perf_counter() - t0
        stop = True
        await hb
        return r, ticks, elapsed

    r, ticks, elapsed = asyncio.run(_main())

    # 前提：确实走了审批闸的超时拒绝路径
    assert r.finished_reason == "approval_timeout_rejected", r.finished_reason
    # 超时仍按 approval_timeout 走满（没有「不阻塞」换来的提前返回）
    assert elapsed >= 0.9, f"等待窗口被缩短了：{elapsed:.2f}s"
    # 关键断言：等待窗口内事件循环没被卡住（心跳持续推进）
    # （阻塞实现下心跳恒为 0 —— 事件循环线程卡在 wait 里）
    assert ticks >= 5, (
        f"等待期间事件循环被阻塞（心跳只走了 {ticks} 次）"
    )


def test_approval_wait_allows_other_request_to_complete(workspace: Path):
    """审批挂起期间，同 loop 的「另一个请求」能正常跑完。

    心跳量化的是「事件循环还活着」；这里再钉一条更贴近生产的形态：
    一个独立的请求级协程在审批挂起期间完成并返回结果。
    """
    loop = _build(
        workspace,
        [_tool_resp(i) for i in range(1, 4)],
        timeout=1.0,
        on_timeout="reject",
    )

    async def _main():
        stamps = {}

        async def _other_request():
            # 模拟同进程另一个请求：等审批挂起后再干活
            await asyncio.sleep(0.2)
            stamps["other_done"] = time.perf_counter()
            return "other-request-ok"

        task = asyncio.create_task(_other_request())
        r = await loop.arun("等待审批的任务")
        stamps["arun_end"] = time.perf_counter()
        other = await task
        return r, other, stamps

    r, other, stamps = asyncio.run(_main())

    assert other == "other-request-ok"
    # 关键断言：另一个请求在**审批等待窗口内**就被服务了
    # （阻塞实现下它要等审批超时后才有机会跑 → 时间戳贴近 arun_end）
    assert stamps["other_done"] < stamps["arun_end"] - 0.3, stamps
    assert r.finished_reason == "approval_timeout_rejected", r.finished_reason


# ── 2. 超时收尾（approval_on_timeout 语义不变）──────────────────────


def test_timeout_continue_policy_keeps_looping(workspace: Path):
    """超时 + on_timeout="continue" → 续跑（既有语义不变）。"""
    loop = _build(
        workspace,
        [_tool_resp(i) for i in range(1, 4)] + [_text_resp("finally done")],
        timeout=0.3,
        on_timeout="continue",
    )

    r = asyncio.run(loop.arun("loop then finish"))

    assert r.finished_reason == "stop", r.finished_reason
    assert r.answer == "finally done"
    assert r.iterations == 4


def test_timeout_reject_policy_exits(workspace: Path):
    """超时 + on_timeout="reject" → 走 approval_timeout_rejected 收尾。"""
    loop = _build(
        workspace,
        [_tool_resp(i) for i in range(1, 4)],
        timeout=0.3,
        on_timeout="reject",
    )

    r = asyncio.run(loop.arun("loop"))

    assert r.finished_reason == "approval_timeout_rejected", r.finished_reason


# ── 3. 发信号侧并发安全（不丢信号）───────────────────────────────────


def test_decision_from_other_thread_wakes_the_wait(workspace: Path):
    """跨线程投递决策 → 等待被唤醒（不是超时），终态是 user_rejected。

    `approve_loop` 由 HTTP 请求线程调用，等待方在事件循环线程——
    唤醒必须跨线程生效，否则每次都只能等满 `approval_timeout`。
    """
    loop = _build(
        workspace,
        [_tool_resp(i) for i in range(1, 4)],
        timeout=5.0,
        on_timeout="reject",
    )
    original = loop._on_event

    def _on_event(kind, payload=None, *a, **k):
        if kind == "agent_approval_requested":
            def _deliver():
                time.sleep(0.05)
                loop.approve_loop("reject")

            threading.Thread(target=_deliver, daemon=True).start()
        if original:
            return original(kind, payload)
        return None

    loop._on_event = _on_event

    t0 = time.perf_counter()
    r = asyncio.run(loop.arun("loop"))
    elapsed = time.perf_counter() - t0

    assert r.finished_reason == "user_rejected", r.finished_reason
    # 决策被收到 → 不该等满 5s 超时
    assert elapsed < 3.0, f"决策没唤醒等待（耗时 {elapsed:.1f}s）"


def test_early_decision_is_not_discarded(workspace: Path):
    """决策**早于**闸位到达 → 必须生效（不被丢弃、不等超时）。"""
    loop = _build(
        workspace,
        [_tool_resp(i) for i in range(1, 4)],
        timeout=5.0,
        on_timeout="reject",
    )
    loop.approve_loop("reject")

    t0 = time.perf_counter()
    r = asyncio.run(loop.arun("loop"))
    elapsed = time.perf_counter() - t0

    assert r.finished_reason == "user_rejected", r.finished_reason
    assert elapsed < 3.0, f"提前到达的决策被丢弃了（耗时 {elapsed:.1f}s）"


class _ApprovalProbe(AgentLoopProgressMixin):
    """最小宿主：只提供审批等待所需的状态（不牵动 LLM / 引擎）。"""

    def __init__(self, timeout: float = 5.0) -> None:
        self._approval_lock = threading.Lock()
        self._approval_response: str | None = None
        self._approval_waiter = None
        self._approval_loop = None
        self._approval_timeout = timeout


def test_concurrent_delivery_never_loses_signal():
    """投递决策与「注册等待器」竞态 → 信号不丢（两种时序都接住）。

    竞态窗口就在「注册等待器 → 查已到达决策」之间：
    - 投递先落地 → 等待侧读到决策 → 直接消费；
    - 注册先落地 → 投递侧拿到等待器 → 唤醒等待侧。

    两者都靠同一把 `_approval_lock` 串起来，因此**任何**时序都不会出现
    「决策已置但没人等」的空洞。
    """
    async def _main():
        for _ in range(200):
            probe = _ApprovalProbe(timeout=5.0)

            def _deliver():
                # 随机微小延迟 → 有时落在注册前，有时落在注册后
                time.sleep(random.uniform(0, 0.001))
                probe.approve_loop("approved")

            t = threading.Thread(target=_deliver, daemon=True)
            t.start()
            got = await probe._await_approval()
            t.join(timeout=5)
            assert got is True, "决策被丢弃（等待超时）"
            assert probe._approval_response == "approved"

    asyncio.run(_main())


def test_probe_timeout_reports_no_decision():
    """超时 → 返回 False 且不留下决策（调用方据此走 on_timeout 策略）。"""
    async def _main():
        probe = _ApprovalProbe(timeout=0.2)
        t0 = time.perf_counter()
        got = await probe._await_approval()
        elapsed = time.perf_counter() - t0
        return got, elapsed, probe._approval_response

    got, elapsed, response = asyncio.run(_main())

    assert got is False
    assert elapsed >= 0.15, elapsed
    assert response is None

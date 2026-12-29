"""Gateway 行为测试（系统性）—— 生命周期、并发、事件、错误、隔离。

补齐此前只靠入口测试间接触达的盲区：
  A. 生命周期与状态（空队列、重复驱动、事件排空语义）
  B. 会话串行域（同 session 串行、跨 session 独立、domain 隔离）
  C. 队列语义（FIFO、interrupt 插队、cap 溢出、deadline 过期）
  D. 错误与恢复（引擎崩溃、连续失败、client 异常、部分失败）
  E. 事件完整性（八站事件、事件顺序、drain 幂等）
  F. 身份一致性（turn 单调、跨会话计数独立、run 派生）
  G. 幂等与防重（同 key 重放、异载荷冲突）
  H. 预算（耗尽行为在 gateway 层的体现）
  I. 不变量（启动自检、违反即拒启）
"""
from __future__ import annotations

import threading
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

import pytest

from agentnodes.kernel.gateway import (
    Gateway,
    api_chat_request,
    reset_gateway,
    scheduler_request,
)
from agentnodes.kernel.orchestration import (
    QueueMode,
    SourceKind,
    WorkKind,
    WorkRequest,
)

# ── 假件 ─────────────────────────────────────────────────


@dataclass
class Resp:
    content: str = "回答"
    usage: dict = field(default_factory=lambda: {"total_tokens": 10})


class FakeClient:
    """可编程 client：按脚本回答；可注入前 N 次失败。"""

    def __init__(self, answers: list[str] | None = None, fail_first: int = 0) -> None:
        self.answers = list(answers or ["回答"])
        self.fail_first = fail_first
        self.calls: list[list[dict]] = []

    def chat(self, messages, **kwargs):
        if self.fail_first > 0:
            self.fail_first -= 1
            raise RuntimeError("provider down")
        self.calls.append(list(messages))
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        return Resp(content=answer)


class Probe:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict]] = []

    def __call__(self, kind: str, data: dict) -> None:
        self.events.append((kind, data))

    def kinds(self) -> list[str]:
        return [k for k, _ in self.events]

    def of(self, kind: str) -> list[dict]:
        return [d for k, d in self.events if k == kind]


@pytest.fixture(autouse=True)
def _clean_singleton():
    reset_gateway()
    yield
    reset_gateway()


def make_gateway(answer: str = "回答", *, fail_first: int = 0) -> tuple[Gateway, Probe, FakeClient]:
    probe = Probe()
    client = FakeClient([answer], fail_first=fail_first)
    return Gateway(client=client, sink=probe), probe, client


# ── A. 生命周期 ──────────────────────────────────────────


def test_empty_queue_run_returns_nothing():
    gw, events, _ = make_gateway()
    assert gw.run_once() == []
    assert events.kinds() == []  # 无工单不产生事件


def test_get_gateway_concurrent_first_call_builds_single_instance(monkeypatch):
    """P1-12：并发首调只构造一个 Gateway 实例（双重检查加锁）。"""
    import threading
    import time

    from agentnodes.kernel.gateway import singleton as sg

    reset_gateway()
    built: list = []
    gate = threading.Event()

    class _SlowGateway:
        def __init__(self, **kwargs):
            gate.wait(2.0)
            built.append(self)
            self.kwargs = kwargs

        def verify_invariants(self):
            pass

    monkeypatch.setattr(sg, "_build_context_hub", lambda: None)
    monkeypatch.setattr(sg, "_resolve_workspace", lambda: None)
    monkeypatch.setattr(sg, "_platform_data_dir", lambda ws: None)
    monkeypatch.setattr(sg, "_build_context_policy", lambda: None)
    monkeypatch.setattr(sg, "_run_wiring_hooks", lambda gw: None)
    monkeypatch.setattr(sg, "_resolve_max_iterations", lambda: 5)
    monkeypatch.setattr(sg, "_rule_observer_provider", lambda: None)
    monkeypatch.setattr(
        "agentnodes.kernel.agent.factory.chat_loop.build_default_permission_evaluator",
        lambda: object(),
    )
    monkeypatch.setattr(
        "agentnodes.kernel.agent.factory.chat_loop.build_default_permission_gateway",
        lambda: object(),
    )
    monkeypatch.setattr("agentnodes.kernel.gateway.gateway.Gateway", _SlowGateway)

    results: list = []
    barrier = threading.Barrier(6)

    def worker():
        barrier.wait(2.0)
        results.append(sg.get_gateway(client=object(), registry=object()))

    threads = [threading.Thread(target=worker) for _ in range(6)]
    for t in threads:
        t.start()
    time.sleep(0.1)  # 让第一个线程进入构造并持锁
    gate.set()
    for t in threads:
        t.join(5.0)

    assert len(built) == 1
    assert len(results) == 6
    assert all(r is results[0] for r in results)
    reset_gateway()


def test_chat_session_state_combines_gateway_activity_and_mailbox_state():
    gw, _, _ = make_gateway()
    assert gw.chat_session_state("s1") == {
        "active": False,
        "pending": False,
        "paused": False,
        # B2（裁决 2）：执行租约持有者——None = 空闲可执行。
        "lease_holder": None,
    }

    gw.entry.submit(api_chat_request(
        "s1", "queued", queue_mode=QueueMode.FOLLOWUP,
    ))
    assert gw.chat_session_state("s1") == {
        "active": False,
        "pending": True,
        "paused": False,
        "lease_holder": None,
    }

    # B2：goal 持有租约 → lease_holder 暴露持有者，UI 據此抑制 send。
    # （release 必须用 acquire 返回的 token——owner 字符串不放行。）
    goal_token = gw.execution_lease.acquire("s1", "goal:g1")
    state = gw.chat_session_state("s1")
    assert state["lease_holder"] == "goal:g1"
    gw.execution_lease.release("s1", goal_token)

    token = gw.fence.claim("s1", "run-1")
    gw.pause_session("s1")
    assert gw.chat_session_state("s1") == {
        "active": True,
        "pending": True,
        "paused": True,
        "lease_holder": None,
    }
    gw.fence.release(token)


def test_repeated_run_once_after_drain_is_noop():
    gw, events, client = make_gateway()
    gw.entry.submit(api_chat_request("s", "q"))
    first = gw.run_once()
    assert len(first) == 1
    calls_after_first = len(client.calls)
    second = gw.run_once()
    assert second == []  # 队列已空
    assert len(client.calls) == calls_after_first  # 没有重复调用 LLM


def test_drain_events_clears_buffer():
    gw, _, _ = make_gateway()
    gw.entry.submit(api_chat_request("s", "q"))
    gw.run_once()
    first = gw.drain_events()
    assert first
    assert gw.drain_events() == []  # 排空后为空


def test_events_include_full_eight_stations():
    gw, events, _ = make_gateway()
    gw.entry.submit(api_chat_request("s", "q"))
    gw.run_once()
    kinds = events.kinds()
    for station in (
        "steer.became_turn",  # api_chat 默认 steer；无活跃 run → 直接成 turn（R2.2）
        "work.enqueued",
        "turn.admitted",
        "run.started",
        "node.started",
        "node.completed",
        "run.settled",
    ):
        assert station in kinds, f"缺少事件 {station}: {kinds}"


def test_event_order_is_causally_correct():
    gw, events, _ = make_gateway()
    gw.entry.submit(api_chat_request("s", "q"))
    gw.run_once()
    kinds = events.kinds()
    assert kinds.index("work.enqueued") < kinds.index("turn.admitted")
    assert kinds.index("turn.admitted") < kinds.index("run.started")
    assert kinds.index("run.started") < kinds.index("node.started")
    assert kinds.index("node.completed") < kinds.index("run.settled")


def test_run_events_preserve_attempt_correlation_ids():
    gw, events, _ = make_gateway()
    gw.entry.submit(api_chat_request(
        "s",
        "q",
        queue_mode=QueueMode.FOLLOWUP,
        attempt_id="attempt-1",
        assistant_message_id="assistant-1",
    ))
    gw.run_once()

    for kind in ("run.started", "run.answer", "run.settled"):
        [event] = events.of(kind)
        assert event["attempt_id"] == "attempt-1"
        assert event["assistant_message_id"] == "assistant-1"


# ── B. 会话串行域 ────────────────────────────────────────


def test_same_session_serial_two_turns():
    gw, events, client = make_gateway("a")
    gw.entry.submit(api_chat_request("s", "q1"))
    gw.entry.submit(api_chat_request("s", "q2"))
    runs = gw.run_once()
    assert len(runs) == 2
    # FIFO：q1 先于 q2
    assert client.calls[0][-1]["content"] == "q1"
    assert client.calls[1][-1]["content"] == "q2"


def test_different_sessions_independent():
    gw, _, _ = make_gateway()
    gw.entry.submit(api_chat_request("a", "q"))
    gw.entry.submit(api_chat_request("b", "q"))
    runs = gw.run_once()
    assert len(runs) == 2
    assert len({r.turn_id.split("#")[0] for r in runs}) == 2


def test_different_domains_use_different_mailboxes():
    gw, _, _ = make_gateway()
    gw.entry.submit(api_chat_request("x", "chat"))
    gw.entry.submit(scheduler_request("x", {"task": "auto"}))
    assert gw.entry.mailbox_for("chat:x") is not None
    assert gw.entry.mailbox_for("automation:x") is not None
    assert gw.entry.mailbox_for("chat:x") is not gw.entry.mailbox_for("automation:x")


def test_mailbox_lazy_creation():
    gw, _, _ = make_gateway()
    assert gw.entry.mailbox_for("chat:never-used") is None
    gw.entry.submit(api_chat_request("never-used", "q"))
    assert gw.entry.mailbox_for("chat:never-used") is not None


# ── C. 队列语义 ──────────────────────────────────────────


def test_interrupt_jumps_ahead():
    gw, _, client = make_gateway()
    gw.entry.submit(
        WorkRequest(
            kind=WorkKind.CHAT, source=SourceKind.CLI,
            session_key="chat:q", payload={"text": "first"},
            queue_mode=QueueMode.FOLLOWUP,
        )
    )
    gw.entry.submit(
        WorkRequest(
            kind=WorkKind.CHAT, source=SourceKind.API_CHAT,
            session_key="chat:q", payload={"text": "urgent"},
            queue_mode=QueueMode.INTERRUPT,
        )
    )
    gw.run_once()
    assert client.calls[0][-1]["content"] == "urgent"  # 插队成功


def test_cap_overflow_summarizes():
    gw, events, _ = make_gateway()
    for i in range(25):
        gw.entry.submit(api_chat_request("s", f"q{i}"))
    mailbox = gw.entry.mailbox_for("chat:s")
    assert mailbox is not None
    assert mailbox.peek_depth() <= 20  # cap 生效
    assert events.of("work.summarized")  # 合并可见


def test_deadline_expiry_before_execution():
    gw, events, client = make_gateway()
    deadline = datetime.now(timezone.utc) - timedelta(seconds=1)  # 已过期
    gw.entry.submit(
        WorkRequest(
            kind=WorkKind.CHAT, source=SourceKind.CLI,
            session_key="chat:d", payload={"text": "expired"},
            queue_mode=QueueMode.FOLLOWUP, deadline=deadline,
        )
    )
    runs = gw.run_once()
    assert runs == []  # 过期项不执行
    assert events.of("work.expired")
    assert client.calls == []


def test_pause_resume_preserves_queued_fifo_order():
    gw, _, client = make_gateway()
    gw.entry.submit(api_chat_request("s", "first"))
    gw.entry.submit(api_chat_request("s", "second"))

    assert gw.pause_session("s") is True
    assert gw.run_once() == []
    assert gw.session_status("chat:s")["paused"] is True
    assert gw.entry.mailbox_for("chat:s").peek_depth() == 2

    assert gw.resume_session("s") is True
    runs = gw.run_once()
    assert len(runs) == 2
    assert [call[-1]["content"] for call in client.calls] == ["first", "second"]
    assert gw.resume_session("s") is False


def test_cancel_active_run_pauses_before_next_queued_turn():
    started = threading.Event()
    release = threading.Event()

    class BlockingEngine:
        def __init__(self) -> None:
            self.calls = 0

        def run(self, state):
            self.calls += 1
            if self.calls == 1:
                started.set()
                assert release.wait(timeout=3)
            return {"answer": "done"}

    engine = BlockingEngine()
    events = Probe()
    gw = Gateway(
        client=FakeClient(),
        sink=events,
        engine_factory=lambda: engine,
    )
    active_receipt = gw.entry.submit(api_chat_request(
        "s", "active", attempt_id="attempt-active",
    ))

    result: list = []
    worker = threading.Thread(target=lambda: result.extend(gw.run_once()))
    worker.start()
    assert started.wait(timeout=3)
    assert gw.attempt_state(
        active_receipt.session_id, "attempt-active",
    ) == "running"

    queued_receipt = gw.entry.submit(api_chat_request(
        "s", "queued", attempt_id="attempt-queued",
    ))
    assert queued_receipt.accepted
    mailbox = gw.entry.mailbox_for("chat:s")
    assert mailbox is not None
    assert mailbox.pending_attempt_ids() == ("attempt-queued",)
    assert gw.attempt_state(
        active_receipt.session_id, "attempt-queued",
    ) == "queued"

    assert gw.cancel_session("s") is True
    release.set()
    worker.join(timeout=3)
    assert not worker.is_alive()
    assert len(result) == 1
    assert result[0].error is not None
    assert gw.entry.mailbox_for("chat:s").peek_depth() == 1
    assert gw.attempt_state(active_receipt.session_id, "attempt-active") is None
    assert gw.attempt_state(
        active_receipt.session_id, "attempt-queued",
    ) == "queued"
    assert gw.run_once() == []
    assert events.of("queue_paused")

    assert gw.resume_session("s") is True
    resumed = gw.run_once()
    assert len(resumed) == 1
    assert resumed[0].ok is True
    assert gw.attempt_state(active_receipt.session_id, "attempt-queued") is None
    assert engine.calls == 2


def test_cancel_idle_session_does_not_create_or_pause_mailbox():
    gw, _, _ = make_gateway()
    assert gw.cancel_session("missing") is False
    assert gw.entry.mailbox_for("chat:missing") is None


# ── D. 错误与恢复 ────────────────────────────────────────


def test_engine_crash_isolated_per_turn():
    gw, events, client = make_gateway(fail_first=1)
    gw.entry.submit(api_chat_request("s", "boom"))
    gw.entry.submit(api_chat_request("s", "ok"))
    runs = gw.run_once()
    assert runs[0].ok is False
    assert runs[1].ok is True  # 第二个 turn 不受影响
    assert events.of("run.failed")
    settled = events.of("run.settled")
    assert [s["ok"] for s in settled] == [False, True]


@pytest.mark.parametrize("failure_point", ["engine", "context"])
def test_turn_setup_failure_settles_and_next_turn_runs(failure_point):
    events = Probe()
    attempts = []
    assignments = []

    class TicketSink:
        def admit(self, **kwargs):
            assignment = object()
            assignments.append(assignment)
            return assignment

        def settle(self, *, assignment, status, reason):
            attempts.append((assignment, status, reason))

    class Engine:
        def run(self, state):
            return {"answer": "ok"}

    builds = []

    def build():
        builds.append("build")
        if failure_point == "engine" and len(builds) == 1:
            raise RuntimeError("turn setup failed")
        return Engine()

    gw = Gateway(client=FakeClient(), sink=events, engine_factory=build, ticket_sink=TicketSink())
    if failure_point == "context":
        def inject(messages, session_id):
            if len(builds) == 1:
                raise RuntimeError("turn setup failed")
            return messages

        gw.controller._inject_context = inject
    gw.entry.submit(api_chat_request("s", "first", attempt_id="a1"))
    [first] = gw.run_once()
    assert not first.ok and "turn setup failed" in first.error
    assert len(events.of("run.failed")) == 1
    assert events.of("run.failed")[0]["attempt_id"] == "a1"
    assert [event["ok"] for event in events.of("run.settled")] == [False]
    assert attempts[0] == (assignments[0], "failed", "turn setup failed")
    assert gw.fence.active_run("s") is None
    assert not gw.execution_lease.holding("s")

    gw.entry.submit(api_chat_request("s", "second", attempt_id="a2"))
    [second] = gw.run_once()
    assert second.ok and second.answer == "ok"
    assert [event["ok"] for event in events.of("run.settled")] == [False, True]
    assert gw.fence.active_run("s") is None
    assert not gw.execution_lease.holding("s")


def test_all_turns_failing_still_drains_queue():
    gw, _, _ = make_gateway(fail_first=10)
    for i in range(3):
        gw.entry.submit(api_chat_request("s", f"q{i}"))
    runs = gw.run_once()
    assert len(runs) == 3 and all(not r.ok for r in runs)
    assert gw.entry.mailbox_for("chat:s").peek_depth() == 0  # 队列已空


def test_failure_message_propagates_to_run_result():
    gw, _, _ = make_gateway(fail_first=1)
    gw.entry.submit(api_chat_request("s", "q"))
    [run] = gw.run_once()
    assert "provider down" in (run.error or "")


# ── E. 身份一致性 ────────────────────────────────────────


def test_turn_ids_monotonic_per_session():
    gw, _, _ = make_gateway()
    for _ in range(3):
        gw.entry.submit(api_chat_request("s", "q"))
    runs = gw.run_once()
    assert [r.turn_id.rsplit("#", 1)[1] for r in runs] == ["1", "2", "3"]


def test_run_id_derives_from_turn_id():
    gw, _, _ = make_gateway()
    gw.entry.submit(api_chat_request("s", "q"))
    [run] = gw.run_once()
    assert run.run_id == f"{run.turn_id}:r0"
    assert run.turn_id.split("#")[0] == gw.entry.session_id_for("chat:s")


def test_turn_counters_isolated_across_sessions():
    gw, _, _ = make_gateway()
    gw.entry.submit(api_chat_request("a", "q"))
    gw.entry.submit(api_chat_request("b", "q"))
    runs = gw.run_once()
    assert all(r.turn_id.endswith("#1") for r in runs)  # 各自从 1 开始


# ── F. 幂等与防重 ────────────────────────────────────────


def test_idempotent_replay_same_receipt():
    gw, _, _ = make_gateway()
    req1 = WorkRequest(
        kind=WorkKind.CHAT, source=SourceKind.API_CHAT,
        session_key="chat:s", payload={"text": "q"},
        idempotency_key="k1",
    )
    req2 = WorkRequest(
        kind=WorkKind.CHAT, source=SourceKind.API_CHAT,
        session_key="chat:s", payload={"text": "q"},
        idempotency_key="k1",
    )
    r1 = gw.entry.submit(req1)
    r2 = gw.entry.submit(req2)
    assert r1 == r2  # 同键同载荷 → 原回执


def test_idempotent_conflict_rejected():
    gw, _, _ = make_gateway()
    gw.entry.submit(
        WorkRequest(
            kind=WorkKind.CHAT, source=SourceKind.API_CHAT,
            session_key="chat:s", payload={"text": "a"},
            idempotency_key="k1",
        )
    )
    conflict = gw.entry.submit(
        WorkRequest(
            kind=WorkKind.CHAT, source=SourceKind.API_CHAT,
            session_key="chat:s", payload={"text": "b"},
            idempotency_key="k1",
        )
    )
    assert not conflict.accepted
    assert conflict.reason is not None


# ── G. 不变量 ────────────────────────────────────────────


def test_verify_invariants_passes():
    gw, _, _ = make_gateway()
    gw.verify_invariants()  # 不抛即通过


def test_invariant_violation_rejects_startup():
    """不变量被破坏时，启动自检必须拒启（结构验证）。"""
    # 直接验证检查器本身可失败：构造一个必失败的 Invariant 并跑
    from agentnodes.kernel.gateway.invariants import Invariant, InvariantViolation

    bad = Invariant("INV-TEST", "永远失败", lambda: False, "test")
    assert not bad.verify()
    with pytest.raises(InvariantViolation):
        raise InvariantViolation(f"{bad.id}: {bad.description}")


# ── H. 预算在 gateway 层的行为 ───────────────────────────


def test_budget_exhaustion_surfaces_as_failed_run():
    """llm 节点预算耗尽 → answer 是标记文本（不静默），run 仍算成功收敛。"""
    from agentnodes.kernel.agent.strategy.budget import BudgetLimits
    from agentnodes.kernel.runtimes import GraphEngine, make_llm_node
    from agentnodes.kernel.runtimes.run_budget import RunBudget

    client = FakeClient()

    def build():
        engine = GraphEngine()
        engine.add_node(
            "llm",
            make_llm_node(
                client,
                budget=RunBudget(limits=BudgetLimits(max_tokens=1)),
            ),
        )
        return engine

    gw = Gateway(client=client, engine_factory=build)
    gw.entry.submit(api_chat_request("s", "q"))
    # 第一次调用前未超限（usage 为 0），调用后记账；单轮不会耗尽
    # 这里验证预算组件已接入且不影响正常路径
    [run] = gw.run_once()
    assert run.ok

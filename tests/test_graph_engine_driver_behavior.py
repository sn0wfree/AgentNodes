"""GraphEngine 纯 Python 驱动的行为契约测试（不依赖 langgraph）。

与 tests/test_graph_engine_driver_parity.py 的分工：
- parity 文件负责「纯 Python 驱动 vs langgraph StateGraph(dict)」对照（缺 langgraph 时跳过）；
- 本文件在有无 langgraph 的环境下都独立钉住 GraphEngine.run() / _run_python /
  _wrap / _router_for 的可观察语义：state 更新规则、非 dict 状态、节点调用顺序与
  次数、条件路由、环与 max_hops 边界、中断与恢复、CancelScope、fanout 与状态
  合并、异常传播、构图校验错误、事件顺序与内容，以及固定种子随机图对独立参考
  模型的对照。
"""
from __future__ import annotations

import copy
import random
from dataclasses import dataclass, field
from typing import Any, Callable

import pytest

from agentnodes.kernel.agent.strategy.budget import BudgetLimits
from agentnodes.kernel.runtimes.cancel_scope import CancelScope, RunCancelled
from agentnodes.kernel.runtimes.graph_engine import (
    END,
    INTERRUPT_KEY,
    GraphEngine,
    GraphInterrupt,
)
from agentnodes.kernel.runtimes.run_budget import RunBudget

# ── 通用工具 ──────────────────────────────────────────────────────────


class Probe:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict]] = []

    def __call__(self, kind: str, data: dict) -> None:
        self.events.append((kind, data))

    def kinds(self) -> list[str]:
        return [k for k, _ in self.events]

    def of(self, kind: str) -> list[dict]:
        return [d for k, d in self.events if k == kind]


def _snapshot(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, dict):
        return {k: _snapshot(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_snapshot(v) for v in value]
    return f"<{type(value).__name__}>"


def _exc_id(exc: BaseException) -> tuple[str, str]:
    return (f"{type(exc).__module__}.{type(exc).__name__}", str(exc))


def _error_of(fn: Callable[[], Any]) -> tuple[str, str]:
    try:
        fn()
    except BaseException as exc:  # noqa: BLE001 — 断言辅助：捕获被测函数抛出的任意异常
        return _exc_id(exc)
    raise AssertionError("expected an exception")


def _shape(events: list[tuple[str, dict]]) -> list[tuple[str, dict]]:
    """归一化 seconds（校验 float 且非负），其余事件内容原样保留。"""
    shaped: list[tuple[str, dict]] = []
    for kind, data in events:
        d = dict(data)
        if "seconds" in d:
            assert isinstance(d["seconds"], float), d
            assert d["seconds"] >= 0.0, d
            d["seconds"] = "<seconds>"
        shaped.append((kind, d))
    return shaped


def _node_events(*names: str) -> list[tuple[str, dict]]:
    events: list[tuple[str, dict]] = []
    for name in names:
        events.append(("node.started", {"node": name}))
        events.append(("node.completed", {"node": name, "seconds": "<seconds>"}))
    return events


def _recorder(calls: list[str], name: str, op: Callable[[dict], Any]):
    def fn(state: dict) -> Any:
        calls.append(name)
        return op(state)

    return fn


# ── state 更新语义 ────────────────────────────────────────────────────


def test_state_is_replaced_whole_and_none_keeps_previous_state():
    probe = Probe()
    seen: list[tuple[str, Any]] = []

    def make(name: str, op: Callable[[dict], Any]):
        def fn(state: dict):
            seen.append((name, copy.deepcopy(state)))
            return op(state)

        return fn

    engine = GraphEngine(sink=probe)
    engine.add_node("partial", make("partial", lambda s: {"only": "x", "n": 1}))
    engine.add_node("none", make("none", lambda s: None))
    engine.add_node("clear", make("clear", lambda s: {}))
    engine.add_node("refill", make("refill", lambda s: {"done": True}))

    out = engine.run({"a": 1, "b": 2})

    assert out == {"done": True}
    assert seen == [
        ("partial", {"a": 1, "b": 2}),
        ("none", {"only": "x", "n": 1}),
        ("clear", {"only": "x", "n": 1}),
        ("refill", {}),
    ]
    assert _shape(probe.events) == _node_events("partial", "none", "clear", "refill")


def test_final_node_returning_none_keeps_previous_state():
    probe = Probe()
    engine = GraphEngine(sink=probe)
    engine.add_node("a", lambda s: {"k": 1})
    engine.add_node("b", lambda s: None)

    assert engine.run({}) == {"k": 1}
    assert _shape(probe.events) == _node_events("a", "b")


def test_node_argument_is_shallow_copy_and_only_returned_value_updates_state():
    probe = Probe()
    seen: list[dict] = []

    def mutate_arg_ignore_return(state: dict):
        state["mutated"] = True
        return None

    def mutate_arg_and_return(state: dict):
        state["x"] = 2
        return state

    def mutate_nested(state: dict):
        state["log"].append(99)
        return None

    engine = GraphEngine(sink=probe)
    engine.add_node("a", mutate_arg_ignore_return)
    engine.add_node("b", lambda s: (seen.append(copy.deepcopy(s)), mutate_arg_and_return(s))[1])
    engine.add_node("c", lambda s: (seen.append(copy.deepcopy(s)), mutate_nested(s))[1])
    engine.add_node("d", lambda s: {**s, "final": True})

    out = engine.run({"x": 1, "log": [1]})

    # 入参是浅拷贝：顶层原地改不回流，返回同一 dict 才更新
    assert seen[0] == {"x": 1, "log": [1]}
    assert seen[1] == {"x": 2, "log": [1]}
    # 浅拷贝共享嵌套对象：原地 append 可见（与 langgraph 参考路径一致）
    assert out == {"x": 2, "log": [1, 99], "final": True}
    assert _shape(probe.events) == _node_events("a", "b", "c", "d")


# ── 非 dict 状态透传 ──────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("value", "expected_result", "expected_error"),
    [
        ([("a", 1), ("b", 2)], {"a": 1, "b": 2}, None),
        ([["a", 1]], {"a": 1}, None),
        (
            "xy",
            None,
            ("builtins.ValueError", "dictionary update sequence element #0 has length 1; 2 is required"),
        ),
        (7, None, ("builtins.TypeError", "argument of type 'int' is not iterable")),
    ],
)
def test_final_non_dict_return_is_passed_to_dict_conversion(value, expected_result, expected_error):
    probe = Probe()
    engine = GraphEngine(sink=probe)
    engine.add_node("a", lambda s: value)
    engine.add_edge("a", END)

    if expected_error is None:
        assert engine.run({"orig": 1}) == expected_result
    else:
        assert _error_of(lambda: engine.run({"orig": 1})) == expected_error
    assert _shape(probe.events) == _node_events("a")


def test_mid_non_dict_list_state_errors_in_next_node_wrapper():
    probe = Probe()
    calls: list[str] = []
    engine = GraphEngine(sink=probe)
    engine.add_node("a", _recorder(calls, "a", lambda s: [("k", 1)]))
    engine.add_node("b", _recorder(calls, "b", lambda s: {**s, "b": 1}))
    engine.add_edge("a", "b")

    assert _error_of(lambda: engine.run({})) == (
        "builtins.AttributeError",
        "'list' object has no attribute 'get'",
    )
    assert calls == ["a"]
    assert _shape(probe.events) == _node_events("a")


def test_mid_non_dict_list_state_can_route_to_end():
    probe = Probe()
    engine = GraphEngine(sink=probe)
    engine.add_node("a", lambda s: [("k", 1)])
    engine.add_node("done", lambda s: {**s, "done": True})
    engine.add_conditional_edge("a", lambda s: END if isinstance(s, list) else "done")

    assert engine.run({}) == {"k": 1}
    assert _shape(probe.events) == _node_events("a")


# ── 节点调用顺序 / 次数 / 入口 ────────────────────────────────────────


def test_call_order_counts_and_declared_edge_override():
    probe = Probe()
    calls: list[str] = []
    engine = GraphEngine(sink=probe)
    engine.add_node("a", _recorder(calls, "a", lambda s: {"seen": "a"}))
    engine.add_node("b", _recorder(calls, "b", lambda s: {"b": True}))
    engine.add_node("c", _recorder(calls, "c", lambda s: {"c": True}))
    engine.add_edge("a", "c")
    engine.add_edge("c", END)

    out = engine.run({})

    assert calls == ["a", "c"]
    assert out == {"c": True}
    assert _shape(probe.events) == _node_events("a", "c")


def test_entry_and_start_selection():
    probe = Probe()
    calls: list[str] = []
    engine = GraphEngine(sink=probe)
    for name in ("a", "b", "c"):
        engine.add_node(name, _recorder(calls, name, lambda s, n=name: {**s, f"ran_{n}": True}))
    engine.set_entry("b")

    first = engine.run({})
    assert calls == ["b", "c"]
    assert first == {"ran_b": True, "ran_c": True}

    calls.clear()
    probe.events.clear()
    second = engine.run({"seed": 1}, start="c")
    assert calls == ["c"]
    assert second == {"seed": 1, "ran_c": True}

    calls.clear()
    probe.events.clear()
    third = engine.run({"seed": 1}, start="a")
    assert calls == ["a", "b", "c"]
    assert third == {"seed": 1, "ran_a": True, "ran_b": True, "ran_c": True}


# ── 条件边与路由选择 ──────────────────────────────────────────────────


def test_conditional_routing_mapping_end_and_router_inputs():
    probe = Probe()
    calls: list[str] = []
    router_inputs: list[dict] = []

    engine = GraphEngine(sink=probe)
    engine.add_node("gate", _recorder(calls, "gate", lambda s: {**s, "gate_done": True}))
    engine.add_node("a", _recorder(calls, "a", lambda s: {**s, "a": True}))
    engine.add_node("b", _recorder(calls, "b", lambda s: {**s, "b": True}))

    def router(state: dict) -> str:
        router_inputs.append(copy.deepcopy(state))
        return state["flag"]

    engine.add_conditional_edge("gate", router, {"stop": END, "go": "a"})
    engine.add_edge("b", END)

    out = engine.run({"flag": "stop", "orig": 1})
    assert calls == ["gate"]
    assert out == {"flag": "stop", "orig": 1, "gate_done": True}
    # router 收到的是节点更新后的 state，且每个节点只调用一次
    assert router_inputs == [{"flag": "stop", "orig": 1, "gate_done": True}]
    assert _shape(probe.events) == _node_events("gate")

    calls.clear()
    probe.events.clear()
    router_inputs.clear()
    out2 = engine.run({"flag": "go"})
    assert calls == ["gate", "a", "b"]
    assert out2["a"] is True and out2["b"] is True
    assert router_inputs == [{"flag": "go", "gate_done": True}]


def test_conditional_without_mapping_can_route_directly_to_end():
    probe = Probe()
    calls: list[str] = []
    engine = GraphEngine(sink=probe)
    engine.add_node("gate", _recorder(calls, "gate", lambda s: {**s, "v": 1}))
    engine.add_node("after", _recorder(calls, "after", lambda s: {**s, "after": True}))
    engine.add_conditional_edge("gate", lambda s: END)

    out = engine.run({})

    assert out == {"v": 1}
    assert calls == ["gate"]
    assert _shape(probe.events) == _node_events("gate")


def test_router_returning_none_fails_loud():
    probe = Probe()
    engine = GraphEngine(sink=probe)
    engine.add_node("gate", lambda s: s)
    engine.add_conditional_edge("gate", lambda s: None)

    assert _error_of(lambda: engine.run({})) == (
        "builtins.ValueError",
        "节点 'gate' 的 router 返回未知 key None（不在 mapping 中）",
    )
    assert _shape(probe.events) == _node_events("gate")


# ── 环与 max_hops 边界 ────────────────────────────────────────────────


def _chain3_engine(probe: Probe, max_hops: int) -> GraphEngine:
    engine = GraphEngine(sink=probe, max_hops=max_hops)
    for name in ("n1", "n2", "n3"):
        engine.add_node(name, _recorder([], name, lambda s, n=name: {**s, "trace": s.get("trace", []) + [n]}))
    engine.add_edge("n1", "n2")
    engine.add_edge("n2", "n3")
    engine.add_edge("n3", END)
    return engine


def test_max_hops_chain_exact_limit_completes():
    probe = Probe()
    out = _chain3_engine(probe, 3).run({"k": 0})

    assert out == {"k": 0, "trace": ["n1", "n2", "n3"]}
    assert INTERRUPT_KEY not in out
    assert _shape(probe.events) == _node_events("n1", "n2", "n3")


def test_max_hops_chain_one_over_stops_before_next_node():
    probe = Probe()
    out = _chain3_engine(probe, 2).run({})

    assert out == {
        "trace": ["n1", "n2"],
        INTERRUPT_KEY: {"node": "n3", "reason": "max_hops", "hops": 3},
    }
    assert _shape(probe.events) == [
        *_node_events("n1", "n2"),
        ("graph.interrupted", {"node": "n3", "reason": "max_hops", "hops": 3}),
    ]


def test_max_hops_conditional_loop_target_boundary():
    for max_hops, expected_runs, expected in (
        (4, 4, {"n": 4}),
        (3, 3, {"n": 3, INTERRUPT_KEY: {"node": "step", "reason": "max_hops", "hops": 4}}),
    ):
        probe = Probe()
        calls: list[int] = []

        def step(state: dict) -> dict:
            calls.append(1)
            return {"n": state.get("n", 0) + 1}

        engine = GraphEngine(sink=probe, max_hops=max_hops)
        engine.add_node("step", step)
        engine.add_conditional_edge("step", lambda s: "step" if s["n"] < 4 else END)
        out = engine.run({})

        assert len(calls) == expected_runs
        assert out == expected


# ── 中断与恢复 ────────────────────────────────────────────────────────


def test_interrupt_event_payload_without_and_with_empty_data():
    probe = Probe()
    calls: list[str] = []
    engine = GraphEngine(sink=probe)
    engine.add_node("a", _recorder(calls, "a", lambda s: {**s, "a_done": True}))

    def stopper(state: dict):
        calls.append("b")
        raise GraphInterrupt("halt_no_data")

    engine.add_node("b", stopper)
    engine.add_node("c", _recorder(calls, "c", lambda s: {**s, "c_done": True}))
    engine.add_edge("a", "b")
    engine.add_edge("b", "c")
    engine.add_edge("c", END)

    out = engine.run({"k": 0})
    assert calls == ["a", "b"]
    assert out["a_done"] is True and "c_done" not in out
    assert out[INTERRUPT_KEY] == {"node": "b", "reason": "halt_no_data"}
    assert _shape(probe.events) == [
        ("node.started", {"node": "a"}),
        ("node.completed", {"node": "a", "seconds": "<seconds>"}),
        ("node.started", {"node": "b"}),
        ("graph.interrupted", {"node": "b", "reason": "halt_no_data"}),
    ]

    probe.events.clear()

    def stopper_empty_data(state: dict):
        raise GraphInterrupt("empty_data", {})

    engine2 = GraphEngine(sink=probe)
    engine2.add_node("s", stopper_empty_data)
    engine2.add_edge("s", END)
    out2 = engine2.run({})
    assert out2[INTERRUPT_KEY] == {"node": "s", "reason": "empty_data", "data": {}}


def test_interrupt_then_resume_with_start_skips_upstream():
    probe = Probe()
    calls: list[str] = []

    def gate(state: dict) -> dict:
        calls.append("gate")
        if not state.get("approved"):
            raise GraphInterrupt("paused_for_approval", {"awaiting": "human"})
        return {**state, "gate_done": True}

    engine = GraphEngine(sink=probe)
    engine.add_node("gate", gate)
    engine.add_node("act", _recorder(calls, "act", lambda s: {**s, "acted": True}))
    engine.add_node("tail", _recorder(calls, "tail", lambda s: {**s, "tail": True}))
    engine.add_edge("gate", "act")
    engine.add_edge("act", "tail")
    engine.add_edge("tail", END)

    first = engine.run({"approved": False})
    assert first[INTERRUPT_KEY] == {
        "node": "gate", "reason": "paused_for_approval", "data": {"awaiting": "human"},
    }
    assert calls == ["gate"]

    resumed = dict(first)
    resumed.pop(INTERRUPT_KEY)
    resumed["approved"] = True
    probe.events.clear()
    second = engine.run(resumed, start="act")

    assert calls == ["gate", "act", "tail"]
    assert second == {"approved": True, "acted": True, "tail": True}
    assert _shape(probe.events) == _node_events("act", "tail")


def test_interrupted_state_short_circuits_and_return_is_a_fresh_copy():
    probe = Probe()
    calls: list[str] = []
    engine = GraphEngine(sink=probe)
    engine.add_node("a", _recorder(calls, "a", lambda s: {**s, "ran": True}))
    initial = {"k": 1, INTERRUPT_KEY: {"node": "x", "reason": "prev"}}

    out = engine.run(initial, start="a")

    assert out == initial
    assert out is not initial
    assert calls == [] and probe.events == []
    out["extra"] = True
    assert "extra" not in initial


def test_start_validation_runs_before_interrupt_short_circuit_and_empty_engine():
    probe = Probe()
    engine = GraphEngine(sink=probe)
    engine.add_node("a", lambda s: s)
    interrupted = {INTERRUPT_KEY: {"node": "x", "reason": "prev"}}

    assert _error_of(lambda: engine.run(interrupted, start="ghost")) == (
        "builtins.ValueError",
        "run start: 节点 'ghost' 未注册（先 add_node 再声明边）",
    )
    assert _error_of(lambda: GraphEngine(sink=probe).run(interrupted)) == (
        "builtins.ValueError",
        "GraphEngine 至少需要一个节点",
    )
    assert probe.events == []


def test_run_does_not_mutate_input_state_dict():
    probe = Probe()
    engine = GraphEngine(sink=probe)
    engine.add_node("a", lambda s: {**s, "added": 2})
    initial = {"x": 1}

    out = engine.run(initial)

    assert initial == {"x": 1}
    assert out == {"x": 1, "added": 2}
    assert out is not initial


# ── CancelScope 取消 ──────────────────────────────────────────────────


def test_cancel_scope_pre_cancelled_start_node_blocks_before_start():
    probe = Probe()
    calls: list[str] = []
    engine = GraphEngine(sink=probe)
    for name in ("a", "b"):
        engine.add_node(name, _recorder(calls, name, lambda s, n=name: {**s, n: True}))
    scope = CancelScope()
    scope.cancel(reason="user")

    out = engine.run({"cancel_scope": scope, "k": 1}, start="b")

    assert calls == []
    assert out["k"] == 1
    assert out[INTERRUPT_KEY] == {"node": "b", "reason": "cancelled:user"}
    assert _shape(probe.events) == [("graph.interrupted", {"node": "b", "reason": "cancelled:user"})]


def test_run_cancelled_raised_in_node_becomes_interrupt_with_events():
    probe = Probe()
    calls: list[str] = []

    def n1(state: dict):
        calls.append("n1")
        raise RunCancelled("abort-now")

    engine = GraphEngine(sink=probe)
    engine.add_node("n1", n1)
    engine.add_node("n2", _recorder(calls, "n2", lambda s: {**s, "n2": True}))

    out = engine.run({"k": 1})

    assert calls == ["n1"]
    assert out == {"k": 1, INTERRUPT_KEY: {"node": "n1", "reason": "cancelled:abort-now"}}
    assert _shape(probe.events) == [
        ("node.started", {"node": "n1"}),
        ("graph.interrupted", {"node": "n1", "reason": "cancelled:abort-now"}),
    ]


def test_cancel_reason_empty_string_is_preserved():
    probe = Probe()
    scope = CancelScope()
    scope.cancel(reason="")
    engine = GraphEngine(sink=probe)
    engine.add_node("a", lambda s: s)

    out = engine.run({"cancel_scope": scope})

    assert out[INTERRUPT_KEY] == {"node": "a", "reason": "cancelled:"}
    assert _shape(probe.events) == [("graph.interrupted", {"node": "a", "reason": "cancelled:"})]


# ── fanout 与状态合并 ─────────────────────────────────────────────────


def test_fanout_branch_context_ledger_isolation_and_events():
    probe = Probe()
    seen: list[dict] = []

    def worker(payload, branch_state):
        seen.append({
            "payload": payload,
            "branch": dict(branch_state["branch"]),
            "base": branch_state.get("base"),
            "has_run_budget": "run_budget" in branch_state,
        })
        branch_state["tainted"] = True
        return {"echo": payload}

    engine = GraphEngine(sink=probe)
    engine.add_node("split", lambda s: {**s, "branches": ["p1", "p2"], "split_done": True})
    engine.add_node("join", lambda s: {**s, "joined": True, "results": list(s["fanout_results"])})
    engine.add_fanout("split", worker, "join", max_parallel=1)

    out = engine.run({"run_id": "smoke:r1", "base": "v"})

    assert [s["payload"] for s in seen] == ["p1", "p2"]
    assert [s["branch"] for s in seen] == [
        {"id": "smoke:r1:1", "ordinal": 1, "payload": "p1", "budget": None},
        {"id": "smoke:r1:2", "ordinal": 2, "payload": "p2", "budget": None},
    ]
    assert all(s["base"] == "v" and s["has_run_budget"] is False for s in seen)
    assert "tainted" not in out
    assert out["joined"] is True and out["split_done"] is True
    assert "echo" not in out
    results = out["fanout_results"]
    assert [r["status"] for r in results] == ["ok", "ok"]
    for ordinal, (entry, payload) in enumerate(zip(results, ["p1", "p2"]), start=1):
        assert entry == {
            "ordinal": ordinal,
            "branch_id": f"smoke:r1:{ordinal}",
            "payload": payload,
            "result": {"echo": payload},
            "error": None,
            "seconds": entry["seconds"],
            "status": "ok",
        }
        assert isinstance(entry["seconds"], float) and entry["seconds"] >= 0.0
    assert out["results"][0]["result"] == {"echo": "p1"}

    assert _shape(probe.events) == [
        ("node.started", {"node": "split"}),
        ("graph.fanout", {"node": "split", "branches": 2, "max_parallel": 1}),
        (
            "branch.settled",
            {
                "node": "split", "branch_id": "smoke:r1:1", "ordinal": 1,
                "status": "ok", "seconds": "<seconds>",
            },
        ),
        (
            "branch.settled",
            {
                "node": "split", "branch_id": "smoke:r1:2", "ordinal": 2,
                "status": "ok", "seconds": "<seconds>",
            },
        ),
        ("node.completed", {"node": "split", "seconds": "<seconds>"}),
        ("node.started", {"node": "join"}),
        ("node.completed", {"node": "join", "seconds": "<seconds>"}),
    ]


def test_fanout_branch_id_without_run_id_uses_node_ordinal():
    probe = Probe()
    engine = GraphEngine(sink=probe)
    engine.add_node("split", lambda s: {"branches": [10]})
    engine.add_node(
        "join",
        lambda s: {**s, "ids": [r["branch_id"] for r in s["fanout_results"]]},
    )
    engine.add_fanout("split", lambda payload, branch_state: {"v": payload}, "join")

    out = engine.run({})

    assert out["ids"] == ["split:b1"]
    assert out["fanout_results"][0]["result"] == {"v": 10}


def test_fanout_include_result_business_error_and_event_payloads():
    probe = Probe()

    def worker(payload, branch_state):
        if payload == 2:
            raise ValueError("branch boom")
        return {"value": payload * 10}

    engine = GraphEngine(sink=probe)
    engine.add_node("split", lambda s: {**s, "branches": [1, 2, 3]})
    engine.add_node("join", lambda s: {**s, "joined": True})
    engine.add_fanout("split", worker, "join", max_parallel=1, include_result=True)

    out = engine.run({"run_id": "t:r9"})

    assert out["joined"] is True
    assert [r["status"] for r in out["fanout_results"]] == ["ok", "error", "ok"]
    assert out["fanout_results"][1]["error"] == "branch boom"
    assert out["fanout_results"][1]["result"] is None
    assert INTERRUPT_KEY not in out
    settled = [d for k, d in _shape(probe.events) if k == "branch.settled"]
    assert settled == [
        {
            "node": "split", "branch_id": "t:r9:1", "ordinal": 1, "status": "ok",
            "seconds": "<seconds>", "payload": 1, "result": {"value": 10}, "error": None,
        },
        {
            "node": "split", "branch_id": "t:r9:2", "ordinal": 2, "status": "error",
            "seconds": "<seconds>", "payload": 2, "result": None, "error": "branch boom",
        },
        {
            "node": "split", "branch_id": "t:r9:3", "ordinal": 3, "status": "ok",
            "seconds": "<seconds>", "payload": 3, "result": {"value": 30}, "error": None,
        },
    ]
    assert probe.kinds() == [
        "node.started", "graph.fanout",
        "branch.settled", "branch.settled", "branch.settled",
        "node.completed", "node.started", "node.completed",
    ]


def test_fanout_interrupt_with_include_result_skips_join_and_preserves_partial():
    probe = Probe()
    calls: list[str] = []

    def worker(payload, branch_state):
        calls.append(payload)
        if payload == "b":
            raise GraphInterrupt("halt", {"x": 1})
        return {"value": payload}

    engine = GraphEngine(sink=probe)
    engine.add_node("split", lambda s: {**s, "branches": ["a", "b", "c"]})
    engine.add_node("join", lambda s: {**s, "joined": True})
    engine.add_fanout("split", worker, "join", max_parallel=1, include_result=True)

    out = engine.run({"run_id": "t:r1"})

    assert calls == ["a", "b"]
    assert "joined" not in out
    assert [r["status"] for r in out["fanout_results"]] == ["ok", "interrupted", "cancelled"]
    assert out["fanout_results"][1]["error"] == "halt"
    assert out["fanout_results"][2]["payload"] == "c"
    assert out[INTERRUPT_KEY] == {
        "node": "split", "reason": "halt", "data": {"branch_id": "t:r1:2"},
    }
    assert probe.kinds() == [
        "node.started", "graph.fanout",
        "branch.settled", "branch.settled", "branch.settled",
        "graph.interrupted", "node.completed",
    ]
    settled = [d for k, d in _shape(probe.events) if k == "branch.settled"]
    assert settled[0]["status"] == "ok" and settled[0]["result"] == {"value": "a"}
    assert settled[1]["status"] == "interrupted" and settled[1]["error"] == "halt"
    assert settled[2]["status"] == "cancelled" and settled[2]["error"] is None


def test_fanout_empty_branches_runs_join():
    probe = Probe()
    engine = GraphEngine(sink=probe)
    engine.add_node("split", lambda s: {**s, "branches": []})
    engine.add_node("join", lambda s: {**s, "joined": True, "n": len(s["fanout_results"])})
    engine.add_fanout("split", lambda payload, branch_state: {}, "join")

    out = engine.run({})

    assert out == {"branches": [], "fanout_results": [], "joined": True, "n": 0}
    assert _shape(probe.events) == [
        ("node.started", {"node": "split"}),
        ("graph.fanout", {"node": "split", "branches": 0, "max_parallel": 8}),
        ("node.completed", {"node": "split", "seconds": "<seconds>"}),
        ("node.started", {"node": "join"}),
        ("node.completed", {"node": "join", "seconds": "<seconds>"}),
    ]


def test_fanout_non_list_branches_fails_after_node_started():
    probe = Probe()
    engine = GraphEngine(sink=probe)
    engine.add_node("split", lambda s: {"branches": "not-a-list"})
    engine.add_node("join", lambda s: s)
    engine.add_fanout("split", lambda payload, branch_state: {}, "join")

    assert _error_of(lambda: engine.run({})) == (
        "builtins.ValueError",
        "fanout 拆分节点 'split' 的 fn 必须返回 {'branches': list}",
    )
    assert _shape(probe.events) == [("node.started", {"node": "split"})]


def test_fanout_worker_interrupt_marker_treated_as_interrupted():
    probe = Probe()
    calls: list[int] = []

    def worker(payload, branch_state):
        calls.append(payload)
        return {INTERRUPT_KEY: {"reason": "smuggled"}}

    engine = GraphEngine(sink=probe)
    engine.add_node("split", lambda s: {"branches": [1, 2]})
    engine.add_node("join", lambda s: {**s, "joined": True})
    engine.add_fanout("split", worker, "join", max_parallel=1)

    out = engine.run({})

    assert calls == [1]
    assert "joined" not in out
    assert [r["status"] for r in out["fanout_results"]] == ["interrupted", "cancelled"]
    assert out["fanout_results"][0]["error"] == "{'reason': 'smuggled'}"
    assert out[INTERRUPT_KEY] == {
        "node": "split",
        "reason": "{'reason': 'smuggled'}",
        "data": {"branch_id": "split:b1"},
    }


def test_fanout_budget_reserve_and_absorb_across_branches():
    probe = Probe()
    parent = RunBudget(limits=BudgetLimits(max_tokens=90))
    seen_slices: list[int | None] = []

    def worker(payload, branch_state):
        budget = branch_state["branch"]["budget"]
        assert budget is not None
        allowed, _ = budget.plan_call()
        assert allowed
        seen_slices.append(budget.limits.max_tokens)
        budget.record({"total_tokens": payload})
        return {"used": payload}

    engine = GraphEngine(sink=probe)
    engine.add_node("split", lambda s: {**s, "branches": [3, 5, 7]})
    engine.add_node("join", lambda s: {**s, "joined": True})
    engine.add_fanout("split", worker, "join", max_parallel=1)

    out = engine.run({"run_budget": parent})

    assert [r["status"] for r in out["fanout_results"]] == ["ok", "ok", "ok"]
    assert seen_slices == [30, 30, 30]
    assert parent.usage.tokens == 15  # 3 + 5 + 7 settle 回父预算
    assert out["run_budget"] is parent
    assert out["joined"] is True


# ── 异常传播 ──────────────────────────────────────────────────────────


def test_node_exception_propagates_with_started_not_completed():
    probe = Probe()
    calls: list[str] = []

    def boom(state: dict):
        raise ValueError("b exploded")

    engine = GraphEngine(sink=probe)
    engine.add_node("a", _recorder(calls, "a", lambda s: {**s, "a": True}))
    engine.add_node("b", _recorder(calls, "b", boom))
    engine.add_node("c", _recorder(calls, "c", lambda s: {**s, "c": True}))
    engine.add_edge("a", "b")
    engine.add_edge("b", "c")
    engine.add_edge("c", END)

    assert _error_of(lambda: engine.run({"k": 1})) == ("builtins.ValueError", "b exploded")
    assert calls == ["a", "b"]
    assert _shape(probe.events) == [
        ("node.started", {"node": "a"}),
        ("node.completed", {"node": "a", "seconds": "<seconds>"}),
        ("node.started", {"node": "b"}),
    ]
    assert probe.of("graph.interrupted") == []


def test_router_exception_propagates_after_node_completed():
    probe = Probe()

    def bad_router(state: dict):
        raise ValueError("router blew up")

    engine = GraphEngine(sink=probe)
    engine.add_node("gate", lambda s: {**s, "gate": True})
    engine.add_node("next", lambda s: s)
    engine.add_conditional_edge("gate", bad_router)

    assert _error_of(lambda: engine.run({})) == ("builtins.ValueError", "router blew up")
    assert _shape(probe.events) == _node_events("gate")
    assert probe.of("graph.interrupted") == []


def test_router_graph_interrupt_propagates_uncaught():
    probe = Probe()

    def router(state: dict):
        raise GraphInterrupt("router_pause", {"k": 1})

    engine = GraphEngine(sink=probe)
    engine.add_node("gate", lambda s: s)
    engine.add_conditional_edge("gate", router)

    with pytest.raises(GraphInterrupt) as ei:
        engine.run({})

    assert ei.value.reason == "router_pause"
    assert ei.value.data == {"k": 1}
    assert _shape(probe.events) == _node_events("gate")
    assert probe.of("graph.interrupted") == []


# ── 构图校验与未知节点 ────────────────────────────────────────────────


def test_unknown_node_errors_at_declaration_and_runtime():
    engine = GraphEngine()
    engine.add_node("a", lambda s: s)

    with pytest.raises(ValueError, match="set_entry: 节点 'ghost' 未注册"):
        engine.set_entry("ghost")
    with pytest.raises(ValueError, match="add_edge source: 节点 'ghost' 未注册"):
        engine.add_edge("ghost", "a")
    with pytest.raises(ValueError, match="add_edge target: 节点 'ghost' 未注册"):
        engine.add_edge("a", "ghost")
    with pytest.raises(ValueError, match="add_conditional_edge source: 节点 'ghost' 未注册"):
        engine.add_conditional_edge("ghost", lambda s: END)
    with pytest.raises(ValueError, match=r"add_conditional_edge mapping\['k'\]: 节点 'ghost' 未注册"):
        engine.add_conditional_edge("a", lambda s: "k", {"k": "ghost"})
    with pytest.raises(ValueError, match="add_fanout source: 节点 'ghost' 未注册"):
        engine.add_fanout("ghost", lambda payload, branch_state: {}, "a")
    with pytest.raises(ValueError, match="add_fanout join: 节点 'ghost' 未注册"):
        engine.add_fanout("a", lambda payload, branch_state: {}, "ghost")

    probe = Probe()
    runtime = GraphEngine(sink=probe)
    runtime.add_node("gate", lambda s: s)
    runtime.add_conditional_edge("gate", lambda s: "ghost")
    assert _error_of(lambda: runtime.run({})) == (
        "builtins.ValueError",
        "节点 'gate' 的 router 路由到未注册节点 'ghost'",
    )
    assert _shape(probe.events) == _node_events("gate")

    probe2 = Probe()
    started = GraphEngine(sink=probe2)
    started.add_node("a", lambda s: s)
    assert _error_of(lambda: started.run({}, start="ghost")) == (
        "builtins.ValueError",
        "run start: 节点 'ghost' 未注册（先 add_node 再声明边）",
    )
    assert probe2.events == []


def test_construction_validation_duplicates_reserved_names_and_fanout_rules():
    engine = GraphEngine()
    engine.add_node("a", lambda s: s)
    engine.add_node("join", lambda s: s)

    with pytest.raises(ValueError, match="节点 'a' 已注册"):
        engine.add_node("a", lambda s: s)
    with pytest.raises(ValueError, match="节点名不能是保留的 END"):
        engine.add_node(END, lambda s: s)
    with pytest.raises(ValueError, match="同一节点"):
        engine.add_fanout("a", lambda payload, branch_state: {}, "a")
    with pytest.raises(ValueError, match="mode 必须是"):
        engine.add_fanout("a", lambda payload, branch_state: {}, "join", mode="t3")
    with pytest.raises(ValueError, match="t2.*需要 executor"):
        engine.add_fanout("a", lambda payload, branch_state: {}, "join", mode="t2")
    with pytest.raises(ValueError, match="executor 只用于"):
        engine.add_fanout(
            "a", lambda payload, branch_state: {}, "join", mode="t1", executor=object()
        )
    with pytest.raises(ValueError, match="max_parallel"):
        engine.add_fanout("a", lambda payload, branch_state: {}, "join", max_parallel=0)
    with pytest.raises(TypeError, match="worker 必须可调用"):
        engine.add_fanout("a", "not-callable", "join")

    engine.add_fanout("a", lambda payload, branch_state: {}, "join")
    with pytest.raises(ValueError, match="已声明 fanout"):
        engine.add_fanout("a", lambda payload, branch_state: {}, "join")

    with pytest.raises(ValueError, match="至少需要一个节点"):
        GraphEngine().run({})


def test_engine_reusable_after_max_hops_interrupt_resets_hops():
    probe = Probe()
    engine = GraphEngine(sink=probe, max_hops=2)
    engine.add_node("spin", lambda s: {**s, "n": s.get("n", 0) + 1})
    engine.add_edge("spin", "spin")

    first = engine.run({})
    assert first == {"n": 2, INTERRUPT_KEY: {"node": "spin", "reason": "max_hops", "hops": 3}}
    probe.events.clear()

    second = engine.run({})

    assert second == first
    assert probe.kinds().count("node.started") == 2
    assert _shape(probe.events)[-1] == (
        "graph.interrupted",
        {"node": "spin", "reason": "max_hops", "hops": 3},
    )


# ── 固定种子随机图 vs 独立参考模型（不依赖 langgraph） ────────────────


@dataclass
class Outcome:
    result: Any
    error: tuple[str, str] | None
    calls: list
    events: list


@dataclass
class GraphCase:
    nodes: list[tuple[str, Callable[[dict], Any]]]
    edges: dict[str, str] = field(default_factory=dict)
    conditionals: dict[str, tuple[Callable[[dict], str], dict[str, str] | None]] = field(
        default_factory=dict
    )
    entry: str | None = None
    max_hops: int = 50


def _make_node(nm: str, fn: Callable[[dict], Any], calls: list):
    def node(state: dict) -> Any:
        calls.append((nm, _snapshot(state)))
        return fn(state)

    return node


def _run_case(
    case: GraphCase,
    initial: dict,
    *,
    start: str | None = None,
    production: bool = False,
) -> Outcome:
    probe = Probe()
    calls: list = []
    engine = GraphEngine(sink=probe, max_hops=case.max_hops)
    for name, op in case.nodes:
        engine.add_node(name, _make_node(name, op, calls))
    for src, tgt in case.edges.items():
        engine.add_edge(src, tgt)
    for src, (router, mapping) in case.conditionals.items():
        engine.add_conditional_edge(src, router, mapping)
    if case.entry is not None:
        engine.set_entry(case.entry)
    try:
        run = engine.run if production else engine._run_python
        result = run(copy.deepcopy(initial), start=start)
    except BaseException as exc:  # noqa: BLE001 — 记录任意异常与参考模型比较
        return Outcome(None, _exc_id(exc), calls, list(probe.events))
    return Outcome(result, None, calls, list(probe.events))


# 参照模型：独立于 GraphEngine 的循环，按约定语义直接推演
def _oracle_route(
    case: GraphCase,
    order: list[str],
    fns: dict[str, Callable[[dict], Any]],
    source: str,
    state: Any,
) -> str:
    if INTERRUPT_KEY in state:
        return END
    if source in case.edges:
        return case.edges[source]
    if source in case.conditionals:
        router, mapping = case.conditionals[source]
        key = router(state)
        target = mapping.get(key) if mapping is not None else key
        if target is None:
            raise ValueError(
                f"节点 {source!r} 的 router 返回未知 key {key!r}（不在 mapping 中）"
            )
        if target != END and target not in fns:
            raise ValueError(
                f"节点 {source!r} 的 router 路由到未注册节点 {target!r}"
            )
        return target
    idx = order.index(source)
    return order[idx + 1] if idx + 1 < len(order) else END


def _oracle_exec_node(
    name: str,
    fn: Callable[[dict], Any],
    state: Any,
    events: list,
    calls: list,
) -> tuple[Any, bool]:
    scope = state.get("cancel_scope")
    if scope is not None and getattr(scope, "cancelled", False):
        data = {"node": name, "reason": f"cancelled:{scope.reason}"}
        events.append(("graph.interrupted", data))
        return {**state, INTERRUPT_KEY: data}, True
    events.append(("node.started", {"node": name}))
    calls.append((name, _snapshot(state)))
    try:
        updated = fn(dict(state))
    except GraphInterrupt as gi:
        data = {"node": name, "reason": gi.reason}
        if gi.data is not None:
            data["data"] = gi.data
        events.append(("graph.interrupted", data))
        return {**state, INTERRUPT_KEY: data}, True
    except RunCancelled as rc:
        data = {"node": name, "reason": f"cancelled:{rc.reason}"}
        events.append(("graph.interrupted", data))
        return {**state, INTERRUPT_KEY: data}, True
    if scope is not None and getattr(scope, "cancelled", False):
        data = {"node": name, "reason": f"cancelled:{scope.reason}"}
        events.append(("graph.interrupted", data))
        return {**state, INTERRUPT_KEY: data}, True
    events.append(("node.completed", {"node": name, "seconds": 0.0}))
    return updated, False


def _oracle_run(case: GraphCase, initial: dict, *, start: str | None = None) -> Outcome:
    events: list[tuple[str, dict]] = []
    calls: list = []
    order = [n for n, _ in case.nodes]
    fns = dict(case.nodes)
    try:
        if not order:
            raise ValueError("GraphEngine 至少需要一个节点")
        if start is not None and start not in fns:
            raise ValueError(
                f"run start: 节点 {start!r} 未注册（先 add_node 再声明边）"
            )
        if INTERRUPT_KEY in initial:
            return Outcome(dict(initial), None, calls, events)
        current = start or case.entry or order[0]
        state: Any = dict(initial)
        hops = 0
        while current != END:
            hops += 1
            if hops > case.max_hops:
                data = {"node": current, "reason": "max_hops", "hops": hops}
                events.append(("graph.interrupted", data))
                state = {**state, INTERRUPT_KEY: data}
                current = END
                continue
            updated, interrupted = _oracle_exec_node(
                current, fns[current], state, events, calls
            )
            if interrupted:
                state = updated
                current = END
                continue
            if updated is not None:
                state = updated
            current = _oracle_route(case, order, fns, current, state)
        return Outcome(dict(state), None, calls, events)
    except BaseException as exc:  # noqa: BLE001 — 收集参照模型抛出的任意异常用于对照
        return Outcome(None, _exc_id(exc), calls, events)


_RANDOM_PICK_KEYS = ("go", "stop", "alt")


def _raise(exc: BaseException) -> Any:
    raise exc


def _random_node_op(rng: random.Random, node_name: str) -> Callable[[dict], Any]:
    kind = rng.choice([
        "append", "append", "overwrite", "partial", "empty", "none",
        "extra", "pick", "error", "interrupt", "non_dict", "noop",
    ])
    const = rng.randint(0, 9)
    pick = rng.choice(_RANDOM_PICK_KEYS)
    if kind == "append":
        return lambda s, nm=node_name: {**s, "trace": s.get("trace", []) + [nm]}
    if kind == "overwrite":
        return lambda s, nm=node_name, c=const: {**s, "shared": f"{nm}:{c}"}
    if kind == "partial":
        return lambda s, nm=node_name, p=pick: {"only": nm, "pick": p}
    if kind == "empty":
        return lambda s: {}
    if kind == "none":
        return lambda s: None
    if kind == "extra":
        return lambda s, nm=node_name, c=const: {**s, f"x_{nm}": c}
    if kind == "pick":
        return lambda s, p=pick: {**s, "pick": p}
    if kind == "error":
        return lambda s, nm=node_name: _raise(RuntimeError(f"{nm} exploded"))
    if kind == "interrupt":
        return lambda s, nm=node_name: _raise(GraphInterrupt(f"{nm}_stop", {"at": nm}))
    if kind == "non_dict":
        val = rng.choice(["strval", 7, [("k", 1)], [3, 4]])
        return lambda s, v=val: v
    return lambda s: dict(s)


def _pick_router(state: Any) -> str:
    if isinstance(state, dict):
        return state.get("pick", "go")
    return "go"


def _random_case(seed: int) -> tuple[GraphCase, dict, str | None]:
    rng = random.Random(seed)
    n = rng.randint(2, 7)
    names = [f"n{i}" for i in range(n)]
    nodes = [(name, _random_node_op(rng, name)) for name in names]
    edges: dict[str, str] = {}
    conditionals: dict[str, tuple[Callable[[dict], str], dict[str, str] | None]] = {}
    for name in names:
        roll = rng.random()
        if roll < 0.3:
            continue
        if roll < 0.6:
            edges[name] = rng.choice(names + [END])
        elif rng.random() < 0.5:
            mapping = {k: rng.choice(names + [END]) for k in _RANDOM_PICK_KEYS}
            conditionals[name] = (_pick_router, mapping)
        else:
            direct = rng.choice(names + [END])
            conditionals[name] = (lambda s, d=direct: d, None)
    initial: dict[str, Any] = {
        "k1": rng.randint(0, 5),
        "k2": rng.choice(["a", "b"]),
        "shared": rng.choice(["s0", "s1"]),
        "trace": rng.sample(names, k=rng.randint(0, min(3, n))),
    }
    if rng.random() < 0.8:
        initial["pick"] = rng.choice(_RANDOM_PICK_KEYS)
    entry = rng.choice(names) if rng.random() < 0.3 else None
    start = rng.choice(names) if rng.random() < 0.2 else None
    max_hops = rng.choice([1, 2, 3, 4, 6, 9, 50])
    case = GraphCase(
        nodes=nodes, edges=edges, conditionals=conditionals,
        entry=entry, max_hops=max_hops,
    )
    return case, initial, start


def _norm(value: Any) -> Any:
    if isinstance(value, dict):
        out: dict = {}
        for k, v in value.items():
            if k == "seconds" and isinstance(v, float):
                assert v >= 0.0
                out[k] = "<seconds>"
            else:
                out[k] = _norm(v)
        return out
    if isinstance(value, (list, tuple)):
        return [_norm(v) for v in value]
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return f"<{type(value).__name__}>"


@pytest.mark.parametrize("seed", range(1000, 1300))
def test_random_graphs_match_independent_oracle(seed: int):
    case, initial, start = _random_case(seed)
    oracle = _oracle_run(case, copy.deepcopy(initial), start=start)
    for production in (False, True):
        actual = _run_case(
            case, initial, start=start, production=production
        )
        assert actual.error == oracle.error, f"seed={seed} production={production}"
        assert actual.calls == oracle.calls, f"seed={seed} production={production}"
        assert _shape(actual.events) == _shape(oracle.events), (
            f"seed={seed} production={production}"
        )
        assert _norm(actual.result) == _norm(oracle.result), (
            f"seed={seed} production={production}"
        )

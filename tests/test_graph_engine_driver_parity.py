"""GraphEngine 驱动对照测试：纯 Python 驱动 vs langgraph StateGraph(dict)。

背景：GraphEngine.run() 原先用 langgraph StateGraph(dict) 驱动阶段图。
本文件锁住「纯 Python 驱动」与 langgraph 的可观察行为一致：返回 state、
节点调用顺序与次数、sink 事件序列、异常类型与消息、max_hops、中断与恢复、
fanout、状态更新（同名键覆盖/整份替换/None 不更新）、节点返回非 dict。

- 纯 Python 驱动测试始终运行（不需要 langgraph）。
- 与 langgraph 对照的测试在未安装 langgraph 时自动跳过（可选回归）。
"""
from __future__ import annotations

import copy
import importlib.util
import random
from dataclasses import dataclass, field
from typing import Any, Callable

import pytest

from agentnodes.kernel.runtimes.cancel_scope import CancelScope, RunCancelled
from agentnodes.kernel.runtimes.graph_engine import (
    END,
    INTERRUPT_KEY,
    GraphEngine,
    GraphInterrupt,
)

_HAS_LANGGRAPH = importlib.util.find_spec("langgraph") is not None
requires_langgraph = pytest.mark.skipif(
    not _HAS_LANGGRAPH,
    reason="langgraph 未安装：跳过与 StateGraph(dict) 的可选对照",
)


# ── 两个驱动入口 ──────────────────────────────────────────────────────


def run_pure(engine: GraphEngine, state: dict, *, start: str | None = None) -> dict:
    """纯 Python 驱动（替换后 GraphEngine.run() 即委托给它）。"""
    return engine._run_python(state, start=start)


def run_production(engine: GraphEngine, state: dict, *, start: str | None = None) -> dict:
    """生产入口 GraphEngine.run()（替换后已无 langgraph 依赖）。"""
    return engine.run(state, start=start)


def run_with_langgraph(engine: GraphEngine, state: dict, *, start: str | None = None) -> dict:
    """复刻替换前 GraphEngine.run() 的 langgraph 路径，作对照基准。"""
    from langgraph.graph import END as _LG_END
    from langgraph.graph import StateGraph

    assert _LG_END == END == "__end__"
    if not engine._order:
        raise ValueError("GraphEngine 至少需要一个节点")
    if start is not None:
        engine._require_node(start, "run start")
    if INTERRUPT_KEY in state:
        return dict(state)
    hops = {"n": 0}
    graph = StateGraph(dict)
    for name in engine._order:
        graph.add_node(name, engine._wrap(name, engine._fns[name], hops))
    graph.set_entry_point(start or engine._entry or engine._order[0])
    for name in engine._order:
        graph.add_conditional_edges(name, engine._router_for(name), None)
    app = graph.compile()
    # 原实现：recursion_limit = max_hops + _MAX_HOPS_BACKSTOP(5)
    result = app.invoke(dict(state), config={"recursion_limit": engine._max_hops + 5})
    return dict(result)


# ── 场景定义与执行流水线 ──────────────────────────────────────────────


class Probe:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict]] = []

    def __call__(self, kind: str, data: dict) -> None:
        self.events.append((kind, data))


@dataclass
class Fanout:
    worker: Callable[[Any, dict], Any]
    join: str
    kwargs: dict = field(default_factory=dict)


@dataclass
class Spec:
    nodes: list[tuple[str, Callable[[dict], Any]]]
    edges: dict[str, str] = field(default_factory=dict)
    conditionals: dict[str, tuple[Callable[[dict], str], dict[str, str] | None]] = field(
        default_factory=dict
    )
    fanouts: dict[str, Fanout] = field(default_factory=dict)
    entry: str | None = None
    max_hops: int = 50
    initial_state: dict = field(default_factory=dict)
    state_factory: Callable[[], dict] | None = None
    start: str | None = None


def _snapshot(value: Any) -> Any:
    """节点入参快照：只保留可比较的 JSON 形态，对象用类型名占位。"""
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, dict):
        return {k: _snapshot(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_snapshot(v) for v in value]
    return f"<{type(value).__name__}>"


def build_engine(spec: Spec, probe: Probe, calls: list) -> GraphEngine:
    engine = GraphEngine(sink=probe, max_hops=spec.max_hops)
    for name, op in spec.nodes:
        def make_node(node_name: str, node_op: Callable[[dict], Any]):
            def node(state: dict) -> Any:
                calls.append((node_name, _snapshot(state)))
                return node_op(state)
            return node
        engine.add_node(name, make_node(name, op))
    for src, tgt in spec.edges.items():
        engine.add_edge(src, tgt)
    for src, (router, mapping) in spec.conditionals.items():
        engine.add_conditional_edge(src, router, mapping)
    for src, fo in spec.fanouts.items():
        engine.add_fanout(src, fo.worker, fo.join, **fo.kwargs)
    if spec.entry is not None:
        engine.set_entry(spec.entry)
    return engine


@dataclass
class Outcome:
    result: Any
    error: tuple[str, str] | None
    calls: list
    events: list


def execute(driver: Callable[..., dict], spec: Spec) -> Outcome:
    probe = Probe()
    calls: list = []
    engine = build_engine(spec, probe, calls)
    initial = spec.state_factory() if spec.state_factory is not None else copy.deepcopy(spec.initial_state)
    try:
        result = driver(engine, initial, start=spec.start)
    except BaseException as exc:  # noqa: BLE001 — 对照需要记录节点/路由抛出的任意异常（含 BaseException 信号）
        error = (f"{type(exc).__module__}.{type(exc).__name__}", str(exc))
        return Outcome(result=None, error=error, calls=calls, events=list(probe.events))
    return Outcome(result=result, error=None, calls=calls, events=list(probe.events))


def _norm_state(value: Any) -> Any:
    """归一化易变字段（seconds 只校验类型与非负）与非 JSON 对象。"""
    if isinstance(value, dict):
        out: dict = {}
        for k, v in value.items():
            if k == "seconds" and isinstance(v, (int, float)):
                assert v >= 0.0
                out[k] = "<seconds>"
            else:
                out[k] = _norm_state(v)
        return out
    if isinstance(value, (list, tuple)):
        return [_norm_state(v) for v in value]
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return f"<{type(value).__name__}>"


def _norm_events(events: list[tuple[str, dict]]) -> list[tuple[str, dict]]:
    out: list[tuple[str, dict]] = []
    for kind, data in events:
        d = dict(data)
        if "seconds" in d:
            assert isinstance(d["seconds"], (int, float)) and d["seconds"] >= 0.0
            d["seconds"] = "<seconds>"
        out.append((kind, d))
    return out


def _normalize_settled_order(
    events: list[tuple[str, dict]],
) -> list[tuple[str, dict]]:
    """fanout 的 branch.settled 按完成序（as_completed）发出；对照时按 ordinal 排序。"""
    out: list[tuple[str, dict]] = []
    i = 0
    while i < len(events):
        if events[i][0] != "branch.settled":
            out.append(events[i])
            i += 1
            continue
        j = i
        while j < len(events) and events[j][0] == "branch.settled":
            j += 1
        out.extend(sorted(events[i:j], key=lambda e: e[1].get("ordinal", 0)))
        i = j
    return out


def assert_parity(
    spec: Spec,
    *,
    ordered_events: bool = True,
    driver: Callable[..., dict] = run_pure,
) -> tuple[Outcome, Outcome]:
    pure = execute(driver, spec)
    lg = execute(run_with_langgraph, spec)
    assert pure.error == lg.error, f"异常不一致: pure={pure.error} langgraph={lg.error}"
    assert pure.calls == lg.calls, (
        f"节点调用不一致:\n pure={pure.calls}\n langgraph={lg.calls}"
    )
    ev_p, ev_l = _norm_events(pure.events), _norm_events(lg.events)
    if not ordered_events:
        ev_p = _normalize_settled_order(ev_p)
        ev_l = _normalize_settled_order(ev_l)
    assert ev_p == ev_l, f"事件序列不一致:\n pure={ev_p}\n langgraph={ev_l}"
    assert _norm_state(pure.result) == _norm_state(lg.result), (
        f"返回 state 不一致:\n pure={pure.result!r}\n langgraph={lg.result!r}"
    )
    return pure, lg


def _kinds(outcome: Outcome) -> list[str]:
    return [k for k, _ in outcome.events]


def _calls(outcome: Outcome) -> list[str]:
    return [name for name, _ in outcome.calls]


def _of(outcome: Outcome, kind: str) -> list[dict]:
    return [d for k, d in outcome.events if k == kind]


# ── 场景构造 ──────────────────────────────────────────────────────────


def _single_spec() -> Spec:
    return Spec(
        nodes=[("only", lambda s: {**s, "done": True})],
        edges={"only": END},
        initial_state={"n": 1},
    )


def _chain_spec() -> Spec:
    def tag(label: str):
        return lambda s: {**s, "order": s.get("order", []) + [label], "value": s.get("value", 0) + 1}

    return Spec(
        nodes=[("a", tag("a")), ("b", tag("b")), ("c", tag("c"))],
        initial_state={"value": 0},
    )


def _declared_override_spec() -> Spec:
    return Spec(
        nodes=[
            ("a", lambda s: {**s, "a_ran": True}),
            ("b", lambda s: {**s, "b_ran": True}),
            ("c", lambda s: {**s, "c_ran": True}),
        ],
        edges={"b": END},
    )


def _conditional_spec(flag: str = "a") -> Spec:
    return Spec(
        nodes=[
            ("gate", lambda s: {**s, "flag": s.get("flag", flag)}),
            ("branch_a", lambda s: {**s, "took": "a"}),
            ("branch_b", lambda s: {**s, "took": "b"}),
            ("dead", lambda s: {**s, "bad": True}),
        ],
        conditionals={
            "gate": (lambda s: s["flag"], {"a": "branch_a", "b": "branch_b"}),
        },
        edges={"branch_a": END, "branch_b": END, "dead": END},
        initial_state={"flag": flag},
    )


def _conditional_direct_spec() -> Spec:
    return Spec(
        nodes=[
            ("pick", lambda s: {**s, "choice": "second"}),
            ("first", lambda s: {**s, "got": "first"}),
            ("second", lambda s: {**s, "got": "second"}),
        ],
        conditionals={"pick": (lambda s: s["choice"], None)},
        edges={"first": END, "second": END},
        initial_state={},
    )


def _cycle_spec(limit: int = 3, max_hops: int = 50) -> Spec:
    def gen(s):
        attempts = s.get("attempts", 0) + 1
        return {**s, "attempts": attempts, "hypothesis": f"h{attempts}"}

    return Spec(
        nodes=[("gen", gen), ("judge", lambda s: s)],
        conditionals={
            "gen": (
                lambda s: "ok" if s["attempts"] >= limit else "retry",
                {"ok": "judge", "retry": "gen"},
            ),
        },
        initial_state={},
        max_hops=max_hops,
    )


def _loop_spec(max_hops: int, target_runs: int = 3) -> Spec:
    return Spec(
        nodes=[("a", lambda s: {**s, "k": s.get("k", 0) + 1})],
        conditionals={
            "a": (lambda s: "a" if s["k"] < target_runs else END, None),
        },
        initial_state={"k": 0},
        max_hops=max_hops,
    )


def _self_loop_spec(max_hops: int) -> Spec:
    return Spec(
        nodes=[("spin", lambda s: {**s, "n": s.get("n", 0) + 1})],
        edges={"spin": "spin"},
        initial_state={},
        max_hops=max_hops,
    )


def _exception_spec() -> Spec:
    def boom(s):
        raise RuntimeError("node failed")

    return Spec(
        nodes=[
            ("ok", lambda s: {**s, "value": 1}),
            ("bad", boom),
            ("never", lambda s: {**s, "reached": True}),
        ],
        edges={"ok": "bad", "bad": "never", "never": END},
    )


def _interrupt_spec() -> Spec:
    def gate(s):
        if not s.get("approved"):
            raise GraphInterrupt("paused_for_approval", {"awaiting": "human"})
        return s

    return Spec(
        nodes=[
            ("gate", gate),
            ("act", lambda s: {**s, "acted": True}),
            ("never", lambda s: {**s, "never": True}),
        ],
        edges={"gate": "act", "act": "never", "never": END},
        initial_state={"approved": False},
    )


def _resume_spec() -> Spec:
    def gate(s):
        if not s.get("approved"):
            raise GraphInterrupt("paused_for_approval")
        return s

    return Spec(
        nodes=[("gate", gate), ("act", lambda s: {**s, "acted": True})],
        edges={"gate": "act", "act": END},
        initial_state={"approved": False},
    )


def _cancel_spec(mode: str) -> Spec:
    if mode == "pre":
        def pre_state():
            scope = CancelScope()
            scope.cancel(reason="user")
            return {"cancel_scope": scope}

        return Spec(
            nodes=[
                ("n1", lambda s: {**s, "ran": "n1"}),
                ("n2", lambda s: {**s, "ran": "n2"}),
            ],
            edges={"n1": "n2", "n2": END},
            state_factory=pre_state,
        )
    if mode == "mid":
        def n1(s):
            s["cancel_scope"].cancel(reason="user")
            return {**s, "n1_done": True}
        return Spec(
            nodes=[("n1", n1), ("n2", lambda s: {**s, "n2_ran": True})],
            edges={"n1": "n2", "n2": END},
            state_factory=lambda: {"cancel_scope": CancelScope()},
        )
    def raiser(s):
        raise RunCancelled("tool")

    return Spec(
        nodes=[("n1", raiser), ("n2", lambda s: {**s, "n2_ran": True})],
        edges={"n1": "n2", "n2": END},
        initial_state={},
    )


def double_worker(payload, branch_state):
    return {"value": payload * 2}


def flaky_worker(payload, branch_state):
    if payload == 2:
        raise ValueError("branch boom")
    return {"value": payload}


def interrupt_worker(payload, branch_state):
    if payload == 1:
        raise GraphInterrupt("budget_exhausted")
    return {"value": payload}


def _fanout_spec(max_parallel: int = 1, worker=double_worker) -> Spec:
    def split(s):
        return {**s, "branches": [1, 2, 3], "ran": s.get("ran", []) + ["split"]}

    def join(s):
        return {**s, "joined": True, "n_results": len(s["fanout_results"]), "ran": s.get("ran", []) + ["join"]}

    return Spec(
        nodes=[("split", split), ("join", join)],
        fanouts={"split": Fanout(worker=worker, join="join", kwargs={"max_parallel": max_parallel})},
        initial_state={"run_id": "t:r0"},
    )


def _fanout_loop_spec(max_hops: int = 6) -> Spec:
    def split(s):
        return {**s, "laps": s.get("laps", 0) + 1, "branches": [1]}

    return Spec(
        nodes=[("split", split), ("join", lambda s: s)],
        fanouts={"split": Fanout(worker=double_worker, join="join")},
        edges={"join": "split"},
        initial_state={},
        max_hops=max_hops,
    )


def _state_semantics_spec() -> Spec:
    return Spec(
        nodes=[
            ("overwrite", lambda s: {**s, "k": "new"}),
            ("partial", lambda s: {"only_b": 2}),
            ("empty", lambda s: {}),
            ("none", lambda s: None),
            ("extra", lambda s: {**s, "extra": [1, 2]}),
        ],
        initial_state={"k": "old", "keep": 1},
    )


def _same_key_chain_spec() -> Spec:
    return Spec(
        nodes=[
            ("a", lambda s: {**s, "k": "new"}),
            ("b", lambda s: {**s, "k": s["k"] + "!"}),
        ],
        edges={"a": "b", "b": END},
        initial_state={"k": "old"},
    )


def _non_dict_final_spec(value: Any) -> Spec:
    return Spec(
        nodes=[("a", lambda s: value)],
        edges={"a": END},
        initial_state={"a": 1},
    )


def _non_dict_mid_spec(value: Any) -> Spec:
    return Spec(
        nodes=[("a", lambda s: value), ("b", lambda s: {**s, "b": 1})],
        edges={"a": "b", "b": END},
        initial_state={"a": 1},
    )


def _router_error_spec(kind: str) -> Spec:
    if kind == "unknown_key":
        return Spec(
            nodes=[("gate", lambda s: s), ("next", lambda s: s)],
            conditionals={"gate": (lambda s: "unexpected", {"expected": "next"})},
            edges={"next": END},
        )
    if kind == "unregistered":
        return Spec(
            nodes=[("gate", lambda s: s), ("next", lambda s: s)],
            conditionals={"gate": (lambda s: "ghost", None)},
            edges={"next": END},
        )
    def bad_router(s):
        raise RuntimeError("router boom")

    return Spec(
        nodes=[("gate", lambda s: s), ("next", lambda s: s)],
        conditionals={"gate": (bad_router, None)},
        edges={"next": END},
    )


def _short_circuit_spec() -> Spec:
    return Spec(
        nodes=[("a", lambda s: {**s, "ran": True})],
        edges={"a": END},
        initial_state={INTERRUPT_KEY: {"node": "x", "reason": "prev"}},
    )


# ── 固定种子随机图 ────────────────────────────────────────────────────

_PICK_KEYS = ("go", "stop", "alt")


def _raise(exc: BaseException) -> Any:
    raise exc


def _pick_router(state: Any) -> str:
    if isinstance(state, dict):
        return state.get("pick", "go")
    return "go"


def _random_node_op(rng: random.Random, node_name: str) -> Callable[[dict], Any]:
    kind = rng.choice([
        "append", "append", "overwrite", "partial", "empty", "none",
        "extra", "pick", "error", "interrupt", "non_dict", "noop",
    ])
    const = rng.randint(0, 9)
    pick = rng.choice(_PICK_KEYS)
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


def _random_spec(seed: int) -> Spec:
    rng = random.Random(seed)
    n = rng.randint(1, 6)
    names = [f"n{i}" for i in range(n)]
    nodes = [(name, _random_node_op(rng, name)) for name in names]
    edges: dict[str, str] = {}
    conditionals: dict[str, tuple[Callable[[dict], str], dict[str, str] | None]] = {}
    for name in names:
        roll = rng.random()
        if roll < 0.35:
            continue
        if roll < 0.65:
            edges[name] = rng.choice(names + [END])
        elif rng.random() < 0.5:
            mapping = {k: rng.choice(names + [END]) for k in _PICK_KEYS}
            conditionals[name] = (_pick_router, mapping)
        else:
            direct = rng.choice(names + [END])
            conditionals[name] = (lambda s, d=direct: d, None)

    initial: dict[str, Any] = {
        "k1": rng.randint(0, 5),
        "k2": rng.choice(["a", "b"]),
        "shared": rng.choice(["s0", "s1"]),
        "trace": rng.sample(names, k=rng.randint(0, min(2, n))),
    }
    if rng.random() < 0.8:
        initial["pick"] = rng.choice(_PICK_KEYS)
    entry = rng.choice(names) if rng.random() < 0.3 else None
    start = rng.choice(names) if rng.random() < 0.2 else None
    max_hops = rng.choice([1, 2, 3, 5, 8, 50])
    return Spec(
        nodes=nodes,
        edges=edges,
        conditionals=conditionals,
        entry=entry,
        max_hops=max_hops,
        initial_state=initial,
        start=start,
    )


# ── 纯 Python 驱动测试（始终运行，不依赖 langgraph） ──────────────────


def test_pure_single_node_to_end():
    out = execute(run_pure, _single_spec())
    assert out.error is None
    assert out.result == {"n": 1, "done": True}
    assert _calls(out) == ["only"]
    assert _kinds(out) == ["node.started", "node.completed"]


def test_pure_chain_and_declared_override():
    chain = execute(run_pure, _chain_spec())
    assert chain.error is None and chain.result["order"] == ["a", "b", "c"]
    assert _calls(chain) == ["a", "b", "c"]

    over = execute(run_pure, _declared_override_spec())
    assert over.error is None and over.result == {"a_ran": True, "b_ran": True}
    assert _calls(over) == ["a", "b"]


def test_pure_conditional_edges():
    for flag in ("a", "b"):
        out = execute(run_pure, _conditional_spec(flag))
        assert out.error is None
        assert out.result["took"] == flag
        assert "bad" not in out.result
    direct = execute(run_pure, _conditional_direct_spec())
    assert direct.error is None and direct.result["got"] == "second"
    assert _calls(direct) == ["pick", "second"]


def test_pure_cycle_and_max_hops_boundary():
    cyc = execute(run_pure, _cycle_spec())
    assert cyc.error is None and cyc.result["attempts"] == 3
    assert _calls(cyc).count("gen") == 3 and _calls(cyc).count("judge") == 1

    exact = execute(run_pure, _loop_spec(max_hops=3, target_runs=3))
    assert exact.error is None and exact.result == {"k": 3}
    assert INTERRUPT_KEY not in exact.result

    one_less = execute(run_pure, _loop_spec(max_hops=2, target_runs=3))
    assert one_less.error is None
    assert one_less.result["k"] == 2
    assert one_less.result[INTERRUPT_KEY] == {"node": "a", "reason": "max_hops", "hops": 3}
    assert _calls(one_less) == ["a", "a"]
    assert _of(one_less, "graph.interrupted") == [
        {"node": "a", "reason": "max_hops", "hops": 3}
    ]

    zero = execute(run_pure, _loop_spec(max_hops=0, target_runs=3))
    assert zero.result == {"k": 0, INTERRUPT_KEY: {"node": "a", "reason": "max_hops", "hops": 1}}
    assert _calls(zero) == []
    assert _kinds(zero) == ["graph.interrupted"]

    spin = execute(run_pure, _self_loop_spec(max_hops=5))
    assert spin.result["n"] == 5
    assert spin.result[INTERRUPT_KEY]["reason"] == "max_hops"
    assert _calls(spin).count("spin") == 5


def test_pure_node_exception_propagates():
    out = execute(run_pure, _exception_spec())
    assert out.error == ("builtins.RuntimeError", "node failed")
    assert _calls(out) == ["ok", "bad"]
    assert _of(out, "node.started") == [{"node": "ok"}, {"node": "bad"}]
    completed = _of(out, "node.completed")
    assert [c["node"] for c in completed] == ["ok"]


def test_pure_interrupt_and_resume():
    first = execute(run_pure, _interrupt_spec())
    assert first.error is None
    assert first.result["approved"] is False
    assert "never" not in first.result
    assert first.result[INTERRUPT_KEY] == {
        "node": "gate", "reason": "paused_for_approval", "data": {"awaiting": "human"},
    }
    assert _calls(first) == ["gate"]
    assert [c["node"] for c in _of(first, "node.completed")] == []

    resumed_spec = _resume_spec()
    first2 = execute(run_pure, resumed_spec)
    resumed_spec.start = "act"
    resumed_spec.initial_state = {
        k: v for k, v in first2.result.items() if k != INTERRUPT_KEY
    }
    resumed_spec.initial_state["approved"] = True
    second = execute(run_pure, resumed_spec)
    assert second.error is None
    assert second.result == {"approved": True, "acted": True}
    assert _calls(second) == ["act"]


def test_pure_run_entry_short_circuits_interrupted_state():
    out = execute(run_pure, _short_circuit_spec())
    assert out.error is None
    assert out.result == {INTERRUPT_KEY: {"node": "x", "reason": "prev"}}
    assert _calls(out) == [] and out.events == []


def test_pure_validation_errors():
    empty = execute(run_pure, Spec(nodes=[]))
    assert empty.error == ("builtins.ValueError", "GraphEngine 至少需要一个节点")
    bad_start = execute(run_pure, Spec(nodes=[("a", lambda s: s)], start="ghost"))
    assert bad_start.error[0] == "builtins.ValueError"
    assert "run start: 节点 'ghost' 未注册" in bad_start.error[1]


def test_pure_cancel_boundaries():
    pre = execute(run_pure, _cancel_spec("pre"))
    assert pre.error is None and _calls(pre) == []
    assert pre.result[INTERRUPT_KEY] == {"node": "n1", "reason": "cancelled:user"}
    assert _kinds(pre) == ["graph.interrupted"]

    mid = execute(run_pure, _cancel_spec("mid"))
    assert mid.error is None and _calls(mid) == ["n1"]
    assert "n1_done" not in mid.result
    assert mid.result[INTERRUPT_KEY] == {"node": "n1", "reason": "cancelled:user"}
    assert _kinds(mid) == ["node.started", "graph.interrupted"]

    raised = execute(run_pure, _cancel_spec("raised"))
    assert raised.error is None and _calls(raised) == ["n1"]
    assert raised.result[INTERRUPT_KEY] == {"node": "n1", "reason": "cancelled:tool"}


def test_pure_fanout_ok_error_interrupt():
    ok = execute(run_pure, _fanout_spec(max_parallel=1))
    assert ok.error is None and ok.result["joined"] is True
    assert [r["status"] for r in ok.result["fanout_results"]] == ["ok", "ok", "ok"]
    assert [r["result"]["value"] for r in ok.result["fanout_results"]] == [2, 4, 6]
    assert _kinds(ok) == [
        "node.started", "graph.fanout", "branch.settled", "branch.settled",
        "branch.settled", "node.completed", "node.started", "node.completed",
    ]

    err = execute(run_pure, _fanout_spec(max_parallel=1, worker=flaky_worker))
    assert err.error is None and err.result["joined"] is True
    assert [r["status"] for r in err.result["fanout_results"]] == ["ok", "error", "ok"]
    assert err.result["fanout_results"][1]["error"] == "branch boom"
    assert INTERRUPT_KEY not in err.result

    intr = execute(run_pure, _fanout_spec(max_parallel=1, worker=interrupt_worker))
    assert intr.error is None
    assert [r["status"] for r in intr.result["fanout_results"]] == [
        "interrupted", "cancelled", "cancelled",
    ]
    assert "joined" not in intr.result
    assert intr.result[INTERRUPT_KEY] == {
        "node": "split", "reason": "budget_exhausted", "data": {"branch_id": "t:r0:1"},
    }
    assert _kinds(intr).count("graph.interrupted") == 1

    loop = execute(run_pure, _fanout_loop_spec(max_hops=6))
    assert loop.result["laps"] == 3
    assert loop.result[INTERRUPT_KEY] == {"node": "split", "reason": "max_hops", "hops": 7}


def test_pure_state_update_semantics():
    out = execute(run_pure, _state_semantics_spec())
    assert out.error is None
    assert out.result == {"extra": [1, 2]}
    inputs = {name: snap for name, snap in out.calls}
    assert inputs["overwrite"] == {"k": "old", "keep": 1}
    assert inputs["partial"] == {"k": "new", "keep": 1}
    assert inputs["empty"] == {"only_b": 2}
    assert inputs["none"] == {}
    assert inputs["extra"] == {}

    same = execute(run_pure, _same_key_chain_spec())
    assert same.result == {"k": "new!"}


def test_pure_non_dict_returns():
    assert execute(run_pure, _non_dict_final_spec(None)).result == {"a": 1}
    assert execute(run_pure, _non_dict_final_spec("x")).error == (
        "builtins.ValueError",
        "dictionary update sequence element #0 has length 1; 2 is required",
    )
    assert execute(run_pure, _non_dict_final_spec(42)).error == (
        "builtins.TypeError",
        "argument of type 'int' is not iterable",
    )
    assert execute(run_pure, _non_dict_final_spec([("k", 1)])).result == {"k": 1}
    assert execute(run_pure, _non_dict_final_spec([1, 2])).error == (
        "builtins.TypeError",
        "cannot convert dictionary update sequence element #0 to a sequence",
    )
    mid_none = execute(run_pure, _non_dict_mid_spec(None))
    assert mid_none.error is None and mid_none.result == {"a": 1, "b": 1}
    mid_str = execute(run_pure, _non_dict_mid_spec("x"))
    assert mid_str.error == ("builtins.AttributeError", "'str' object has no attribute 'get'")
    assert _calls(mid_str) == ["a"]
    mid_int = execute(run_pure, _non_dict_mid_spec(42))
    assert mid_int.error == ("builtins.TypeError", "argument of type 'int' is not iterable")


def test_pure_router_errors():
    unknown = execute(run_pure, _router_error_spec("unknown_key"))
    assert unknown.error == (
        "builtins.ValueError",
        "节点 'gate' 的 router 返回未知 key 'unexpected'（不在 mapping 中）",
    )
    assert _of(unknown, "node.completed")[0]["node"] == "gate"
    unreg = execute(run_pure, _router_error_spec("unregistered"))
    assert unreg.error == (
        "builtins.ValueError",
        "节点 'gate' 的 router 路由到未注册节点 'ghost'",
    )
    raised = execute(run_pure, _router_error_spec("raised"))
    assert raised.error == ("builtins.RuntimeError", "router boom")


def test_pure_random_graphs_deterministic():
    for seed in range(60):
        spec = _random_spec(seed)
        first = execute(run_pure, spec)
        second = execute(run_pure, spec)
        assert first.error == second.error
        assert first.calls == second.calls
        assert _norm_events(first.events) == _norm_events(second.events)
        assert _norm_state(first.result) == _norm_state(second.result)


# ── 与 langgraph 的对照测试（未安装 langgraph 时跳过） ────────────────


def test_production_run_entry_without_langgraph():
    """生产入口 run() 直接可用（不依赖 langgraph）。"""
    out = execute(run_production, _single_spec())
    assert out.error is None and out.result == {"n": 1, "done": True}
    chain = execute(run_production, _chain_spec())
    assert chain.error is None and _calls(chain) == ["a", "b", "c"]
    short = execute(run_production, _short_circuit_spec())
    assert short.error is None and _calls(short) == []
    empty = execute(run_production, Spec(nodes=[]))
    assert empty.error == ("builtins.ValueError", "GraphEngine 至少需要一个节点")
    fan = execute(run_production, _fanout_spec(max_parallel=1))
    assert fan.error is None and fan.result["joined"] is True
    cancel = execute(run_production, _cancel_spec("mid"))
    assert cancel.error is None and _calls(cancel) == ["n1"]
    assert cancel.result[INTERRUPT_KEY] == {"node": "n1", "reason": "cancelled:user"}


@requires_langgraph
def test_parity_production_run_matches_langgraph_reference():
    for spec in (
        _single_spec(), _chain_spec(), _declared_override_spec(),
        _conditional_spec("a"), _cycle_spec(), _loop_spec(max_hops=2, target_runs=3),
        _interrupt_spec(), _cancel_spec("mid"), _fanout_spec(max_parallel=1),
        _state_semantics_spec(), _non_dict_final_spec(None),
        _non_dict_final_spec([("k", 1)]), _router_error_spec("unknown_key"),
        _short_circuit_spec(), Spec(nodes=[]),
    ):
        assert_parity(spec, driver=run_production)


@requires_langgraph
def test_parity_single_chain_override():
    assert_parity(_single_spec())
    assert_parity(_chain_spec())
    assert_parity(_declared_override_spec())


@requires_langgraph
def test_parity_conditional_edges():
    assert_parity(_conditional_spec("a"))
    assert_parity(_conditional_spec("b"))
    assert_parity(_conditional_direct_spec())


@requires_langgraph
def test_parity_cycle_and_max_hops_boundary():
    assert_parity(_cycle_spec())
    assert_parity(_loop_spec(max_hops=3, target_runs=3))
    assert_parity(_loop_spec(max_hops=2, target_runs=3))
    assert_parity(_loop_spec(max_hops=0, target_runs=3))
    assert_parity(_self_loop_spec(max_hops=5))


@requires_langgraph
def test_parity_node_exception():
    assert_parity(_exception_spec())


@requires_langgraph
def test_parity_interrupt_and_resume():
    pure, lg = assert_parity(_interrupt_spec())
    assert pure.result[INTERRUPT_KEY]["reason"] == "paused_for_approval"

    # 恢复路径：pop 中断标记 + start= 续跑
    base = _resume_spec()
    first_pure = execute(run_pure, base)
    first_lg = execute(run_with_langgraph, base)
    assert _norm_state(first_pure.result) == _norm_state(first_lg.result)
    resumed = dict(base.initial_state)
    resumed["approved"] = True
    rep = Spec(
        nodes=base.nodes, edges=base.edges, initial_state=resumed, start="act",
    )
    assert_parity(rep)


@requires_langgraph
def test_parity_short_circuit_and_validation():
    assert_parity(_short_circuit_spec())
    assert_parity(Spec(nodes=[]))
    assert_parity(Spec(nodes=[("a", lambda s: s)], start="ghost"))


@requires_langgraph
def test_parity_cancel_boundaries():
    for mode in ("pre", "mid", "raised"):
        assert_parity(_cancel_spec(mode))


@requires_langgraph
def test_parity_fanout_ok_error_interrupt():
    assert_parity(_fanout_spec(max_parallel=1))
    assert_parity(_fanout_spec(max_parallel=1, worker=flaky_worker))
    assert_parity(_fanout_spec(max_parallel=1, worker=interrupt_worker))
    assert_parity(_fanout_loop_spec(max_hops=6))


@requires_langgraph
def test_parity_fanout_parallel_settled_order_not_stable():
    """多线程 fanout：branch.settled 可能乱序，最终 state / 事件集合仍一致。"""
    spec = _fanout_spec(max_parallel=4)
    pure, lg = assert_parity(spec, ordered_events=False)
    assert [r["ordinal"] for r in pure.result["fanout_results"]] == [1, 2, 3]
    assert [r["ordinal"] for r in lg.result["fanout_results"]] == [1, 2, 3]
    assert sorted(e["ordinal"] for e in _of(pure, "branch.settled")) == [1, 2, 3]
    assert sorted(e["ordinal"] for e in _of(lg, "branch.settled")) == [1, 2, 3]


@requires_langgraph
def test_parity_state_update_semantics():
    assert_parity(_state_semantics_spec())
    assert_parity(_same_key_chain_spec())


@requires_langgraph
@pytest.mark.parametrize("value", [None, "x", 42, [("k", 1)], [1, 2]])
def test_parity_non_dict_final_returns(value):
    assert_parity(_non_dict_final_spec(value))


@requires_langgraph
@pytest.mark.parametrize("value", [None, "x", 42, [("k", 1)]])
def test_parity_non_dict_mid_returns(value):
    assert_parity(_non_dict_mid_spec(value))


@requires_langgraph
def test_parity_router_errors():
    for kind in ("unknown_key", "unregistered", "raised"):
        assert_parity(_router_error_spec(kind))


@requires_langgraph
@pytest.mark.parametrize("seed", range(60))
def test_parity_random_graphs(seed):
    assert_parity(_random_spec(seed))

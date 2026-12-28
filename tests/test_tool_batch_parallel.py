"""阶段 5 批②：调度器的并行委派组（``loop/tools.py``）。

钉住四件事：
  * 同一响应内两支 ``isolation=worktree`` 真的并行（barrier + 并发探针，不靠耗时猜）；
  * 结果按 ``tool_calls`` 原序回填（乱序完成也不打乱）；
  * ``isolation=none`` 的委派与其它写工具**仍然串行**（默认路径零变化）；
  * 槽位占用是原子段：并发下第 6 支仍被 MAX_SUBAGENTS 拒绝。
"""

from __future__ import annotations

import json
import threading
import time
from typing import Any

from subagent_model_stub import (
    ScriptedModel,
    install_model,
    make_repo,
    task_payloads,
)

from agentnodes.foundation.llm import LLMConfig, ToolCall
from agentnodes.kernel.agent.builtin_tools import build_default_registry
from agentnodes.kernel.agent.builtin_tools.subagent_tool import (
    MAX_SUBAGENTS,
    _reserve_slot,
)
from agentnodes.kernel.agent.loop.core import AgentLoop, LoopResult
from agentnodes.kernel.agent.loop.spec import LoopSpec, PermissionSpec
from agentnodes.kernel.agent.tools.core import EFFECT_FS, BaseTool, ToolRegistry
from agentnodes.kernel.permission.evaluator import PermissionEvaluator
from agentnodes.kernel.permission.schema import PermissionAction, PermissionRule


def _loop(repo) -> AgentLoop:
    evaluator = PermissionEvaluator()
    evaluator.add_rule(PermissionRule(
        permission="task", pattern="*", action=PermissionAction.ALLOW,
    ))
    return AgentLoop(
        config=LLMConfig(api_key="sk-test"),
        registry=build_default_registry(),
        workspace=repo,
        stream_mode=False,
        max_iterations=8,
        spec=LoopSpec(permission=PermissionSpec(
            permission_evaluator=evaluator,
        )),
    )


def _task(call_id: str, task: str, **extra) -> ToolCall:
    return ToolCall(id=call_id, name="task", arguments={"task": task, **extra})


class _ConcurrencyProbe:
    """记录「同时在执行」的峰值（串行 ⇒ 1）。"""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.current = 0
        self.peak = 0

    def __enter__(self):
        with self.lock:
            self.current += 1
            self.peak = max(self.peak, self.current)
        return self

    def __exit__(self, *exc):
        with self.lock:
            self.current -= 1
        return False


class _ProbeWriteTool(BaseTool):
    """一个普通写工具（非 task）：用来证明写工具仍然串行。"""

    name = "probe_write"
    description = "probe write tool"
    parameters = {
        "type": "object",
        "properties": {"n": {"type": "integer"}},
        "required": ["n"],
    }
    effects = frozenset({EFFECT_FS})

    def __init__(self, probe: _ConcurrencyProbe) -> None:
        self._probe = probe

    def execute(self, **kwargs: Any) -> str:
        with self._probe:
            time.sleep(0.05)
        return json.dumps({"status": "ok", "n": kwargs.get("n")})


async def test_worktree_delegations_run_concurrently(tmp_path, monkeypatch):
    """两支 worktree 委派在同一个响应里并行（barrier 是硬证据）。"""
    repo = make_repo(tmp_path)
    model = ScriptedModel()
    model.child_action = "write"
    model.barrier = threading.Barrier(2)
    model.hold_s = 0.05
    model.task_calls = [
        _task("c1", "分支A：并行", isolation="worktree"),
        _task("c2", "分支B：并行", isolation="worktree"),
    ]
    install_model(monkeypatch, model)

    loop = _loop(repo)
    result = await loop.arun("并行")

    payloads = task_payloads(result)
    assert payloads["c1"]["status"] == "ok", payloads["c1"]
    assert payloads["c2"]["status"] == "ok", payloads["c2"]
    assert result.tool_calls_made == 2
    assert model.max_concurrency >= 2, "两支没有同时进入子 agent（调度器没并行）"


async def test_default_isolation_stays_serial(tmp_path, monkeypatch):
    """默认 isolation=none：同一响应里的两个 task 仍串行（零行为变化）。"""
    repo = make_repo(tmp_path)
    model = ScriptedModel()
    model.hold_s = 0.15
    model.task_calls = [
        _task("c1", "分支A：串行"),
        _task("c2", "分支B：串行"),
    ]
    install_model(monkeypatch, model)

    loop = _loop(repo)
    result = await loop.arun("串行")

    payloads = task_payloads(result)
    assert payloads["c1"]["status"] == "ok"
    assert payloads["c2"]["status"] == "ok"
    assert model.max_concurrency == 1, "默认路径不该并行"


def test_non_delegation_write_tools_stay_serial(tmp_path):
    """非 task 的写工具一律串行（并行组只对 isolation=worktree 的 task 开放）。"""
    repo = make_repo(tmp_path)
    probe = _ConcurrencyProbe()
    registry: ToolRegistry = build_default_registry()
    registry.register(_ProbeWriteTool(probe))
    loop = AgentLoop(
        config=LLMConfig(api_key="sk-test"),
        registry=registry,
        workspace=repo,
        stream_mode=False,
        max_iterations=3,
    )
    calls = [
        ToolCall(id="p1", name="probe_write", arguments={"n": 1}),
        ToolCall(id="p2", name="probe_write", arguments={"n": 2}),
    ]
    out = loop._execute_tool_batch(calls, LoopResult())
    assert [m["tool_call_id"] for m in out] == ["p1", "p2"]
    assert probe.peak == 1, "写工具竟然并行了"


def test_batch_backfills_in_call_order(tmp_path, monkeypatch):
    """三支乱序完成，结果仍按 tool_calls 原序回填。"""
    repo = make_repo(tmp_path)
    loop = _loop(repo)
    calls = [
        _task("c1", "分支A", isolation="worktree"),
        _task("c2", "分支B", isolation="worktree"),
        _task("c3", "分支C", isolation="worktree"),
    ]
    delays = {"c1": 0.15, "c2": 0.05, "c3": 0.0}

    def _slow(tc: ToolCall, _result: Any) -> dict:
        time.sleep(delays[tc.id])
        return {"role": "tool", "tool_call_id": tc.id, "content": tc.id}

    monkeypatch.setattr(loop, "_execute_tool_with_heartbeat", _slow, raising=False)
    out = loop._execute_tool_batch(calls, LoopResult())
    assert [m["tool_call_id"] for m in out] == ["c1", "c2", "c3"]


def test_reserve_slot_is_atomic_under_threads():
    """并发占位：恰好放行 MAX_SUBAGENTS 支，第 6 支被拒（不靠运气）。"""
    ref = [0]
    lock = threading.Lock()
    granted: list[int] = []
    refusals: list[str] = []
    start = threading.Barrier(8)

    def _worker(i: int) -> None:
        start.wait(timeout=5)
        refusal = _reserve_slot(ref, lock)
        if refusal is None:
            granted.append(i)
        else:
            refusals.append(refusal)

    threads = [threading.Thread(target=_worker, args=(i,)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)

    assert len(granted) == MAX_SUBAGENTS
    assert len(refusals) == 8 - MAX_SUBAGENTS
    assert ref[0] == MAX_SUBAGENTS
    assert all("最多委派" in r for r in refusals)

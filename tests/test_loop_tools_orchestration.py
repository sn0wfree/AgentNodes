"""工具编排门禁（P1-4 · 2026-12-04）。

依据：``docs/design/test-round2-execution-plan-20261204.md`` §5 与
[第二轮审计](./test-coverage-audit-and-plan-20261203.md) §11-P1-4。

**为什么补这里**：``kernel/agent/loop/tools.py`` 79.0%（42/228 未覆盖）
——批量/并行/重试的**编排语义**是每个 agent run 都要走的路径，改错 =
静默丢工具结果或重复执行。测试形态：``AgentLoopToolsMixin`` 挂到最小假宿主
上（registry + 记录器，全 duck-typing），工具用假件（不碰隔离 worker /
真 spawn）。

钉住的契约（全部标注源码依据）：

- **计数口径**（:191-195）：只统计**真正到达执行**的调用——missing /
  guard-denied 不计入 ``tool_calls_made``；
- **sync 路径的权限闸**（批次 13 附录 P0，:239-249）：sync 原先直调
  ``tool.invoke`` 完全绕过权限（实测 deny 仍执行）——现必须先过
  ``enforce_permission_sync``；ASK 无提问通道 → fail-closed；
- **重试语义**（:196-291）：显式 ``_retry_policy`` 优先、未显式注入时
  保持既有 2 次；TRANSIENT 异常重试、重试耗尽 → 带 hint 的结构化错误；
  非 transient 异常 → 不重试直接结构化错误；
- **batch 顺序**（:391-505）：readonly 并行 / write 串行，**结果顺序与
  输入一致**（slot 数组 + 单测钉住）；空 batch → []；
- **circuit breaker**：error → record_failure、成功 → record_success；
- **no-progress 检测**（:449-454）：窗口不满 → False；最近 N 个同 hash
  → True。

诚实边界：``IsolatedToolExecutor``（``_isolated_exec.py``，默认关）
只走「返回 None → 直调」分支，隔离执行本体不在此范围（已有
``test_isolation_*`` 家族）；heartbeat 计时器不触发断言（长工具场景）。
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest

from agentnodes.foundation.llm.parser import ToolCall
from agentnodes.kernel.agent.loop.core import LoopResult
from agentnodes.kernel.agent.loop.errors import AttemptTimeoutError
from agentnodes.kernel.agent.loop.tools import AgentLoopToolsMixin
from agentnodes.kernel.agent.tools.core import BaseTool, ToolRegistry

# ── 假件 ─────────────────────────────────────────────────────────────


def _tc(name: str, **arguments: Any) -> ToolCall:
    return ToolCall(id=f"c-{name}", name=name, arguments=dict(arguments))


class _Tool(BaseTool):
    """假工具：返回 JSON 或抛异常，记录调用。"""

    name = "fake"
    description = "fake"
    parameters: dict = {}
    is_readonly = True

    def __init__(self, name: str, payload: Any = None,
                 exc: Exception | None = None, *,
                 transient_first: bool = False):
        super().__init__()
        self.name = name
        self.payload = payload if payload is not None else {"status": "ok"}
        self._exc = exc
        self._transient_first = transient_first
        self.invoke_calls = 0
        self.ainvoke_calls = 0
        self.enforce_calls = 0

    def execute(self, ctx: Any = None, **inputs: Any) -> str:
        self.invoke_calls += 1
        if self._transient_first and self.invoke_calls == 1:
            raise ConnectionError("transient blip")
        if self._exc is not None:
            raise self._exc
        return json.dumps(self.payload, ensure_ascii=False)

    async def ainvoke(self, kwargs: dict, ctx: Any = None) -> str:
        self.ainvoke_calls += 1
        inputs = {k: v for k, v in (kwargs or {}).items() if k != "ctx"}
        return self.execute(ctx, **inputs)

    def enforce_permission_sync(self, arguments: dict, ctx: Any) -> None:
        self.enforce_calls += 1


class _WriteTool(_Tool):
    """非只读工具（有副作用）——P1-13 下不重试。"""

    is_readonly = False


class _DenyTool(_Tool):
    """sync 权限闸拒绝的工具（批次 13 附录 P0 的红线场景）。"""

    def enforce_permission_sync(self, arguments: dict, ctx: Any) -> None:
        self.enforce_calls += 1
        raise RuntimeError("denied by permission")


class _FakeBreaker:
    def __init__(self) -> None:
        self.failures: list[str] = []
        self.successes: list[str] = []

    def record_failure(self, name: str) -> None:
        self.failures.append(name)

    def record_success(self, name: str) -> None:
        self.successes.append(name)


class _Host(AgentLoopToolsMixin):
    """最小假宿主：AgentLoopToolsMixin 需要的全部成员。"""

    def __init__(self, registry: ToolRegistry, *, breaker: Any = None):
        self.registry = registry
        self.workspace = None
        self.session_id = "s-1"
        self.strategy_dir = None
        self.runs_dir = None
        self.results_tsv = None
        self.write_roots = None
        self.read_roots = None
        self.heartbeat_interval = 3600.0
        self.no_progress_window = 3
        self._recent_hashes: list[str] = []
        self._subagent_count = [0]
        self._circuit_breaker = breaker
        self._permission_evaluator = None
        self._permission_gateway = None
        self._current_iter = 1
        self._current_message_id = None
        self._attempt_deadline = None
        self._timeout_outcomes: list[tuple] = []
        self.emitted: list[tuple[str, Any]] = []
        self.traced: list[dict] = []
        self.traced_and_emitted: list[tuple[str, Any]] = []

    def _emit(self, kind: str, data: Any = None) -> None:
        self.emitted.append((kind, data))

    def _trace(self, entry: dict) -> None:
        self.traced.append(entry)

    def _trace_and_emit(self, kind: str, payload: Any = None) -> None:
        self.traced_and_emitted.append((kind, payload))

    def _build_data_store(self) -> None:
        return None

    def _build_sandbox(self) -> None:
        return None

    def _record_timeout_outcome(self, kind, name, declared, state) -> None:
        self._timeout_outcomes.append((kind, name, declared, state))


def _reg(*tools: _Tool) -> ToolRegistry:
    reg = ToolRegistry()
    for t in tools:
        reg.register(t)
    return reg


def _run(coro: Any) -> Any:
    return asyncio.run(coro)


@pytest.fixture()
def fast_retry(monkeypatch):
    """把重试延迟 2.0s 压到 0.01s（模块常量在调用点读取）。"""
    import agentnodes.kernel.agent.loop.tools as tools_mod

    monkeypatch.setattr(tools_mod, "_TOOL_RETRY_DELAY", 0.01)


# ── 1. 单调用 core ──────────────────────────────────────────────────


class TestExecuteToolCallCore:
    def test_missing_tool_not_counted(self):
        host = _Host(_reg())
        result = LoopResult()
        msg = _run(host._execute_tool_call_core(_tc("ghost"), result,
                                                async_mode=False))
        assert msg["role"] == "tool"
        assert "not found" in msg["content"]
        assert result.tool_calls_made == 0, "missing 不得计入调用数"
        kinds = [k for k, _ in host.traced_and_emitted]
        assert "tool_error" in kinds

    def test_guard_denied_not_counted(self):
        reg = _reg(_Tool("locked"))
        # ToolRegistry.check_guards 默认 None——monkeypatch 模拟命中路径
        monkey = pytest.MonkeyPatch()
        monkey.setattr(
            ToolRegistry, "check_guards",
            lambda self, name, args: "write root violated" if name == "locked" else None,
        )
        try:
            host = _Host(reg)
            result = LoopResult()
            msg = _run(host._execute_tool_call_core(_tc("locked"), result,
                                                    async_mode=False))
        finally:
            monkey.undo()
        assert "denied" in msg["content"]
        assert result.tool_calls_made == 0, "guard-denied 不得计入调用数"

    def test_sync_happy_path(self):
        tool = _Tool("probe")
        host = _Host(_reg(tool))
        result = LoopResult()
        msg = _run(host._execute_tool_call_core(_tc("probe", k="v"), result,
                                                async_mode=False))
        assert result.tool_calls_made == 1
        assert msg["tool_call_id"] == "c-probe"
        # content 经 render_history_output 的预算视图（pretty-JSON），解析断言
        assert json.loads(msg["content"])["status"] == "ok"
        events = {k: d for k, d in host.emitted}
        assert events["tool_call"]["tool"] == "probe"
        assert events["tool_result"]["status"] == "done"
        assert events["tool_result"]["ok"] is True

    def test_sync_permission_gate_is_consulted(self):
        """批次 13 附录 P0：sync 路径必须先过 enforce_permission_sync。

        注：``BaseTool.invoke`` 内部也会调一次 enforce（双层防护）——
        计数 ≥1 即为契约，deny 场景见 test_sync_permission_deny。
        """
        tool = _Tool("guarded")
        host = _Host(_reg(tool))
        result = LoopResult()
        _run(host._execute_tool_call_core(_tc("guarded"), result,
                                          async_mode=False))
        assert tool.enforce_calls >= 1, "sync 路径不得绕过权限闸"
        assert tool.invoke_calls == 1

    def test_sync_permission_deny_blocks_invoke(self):
        tool = _DenyTool("danger")
        host = _Host(_reg(tool))
        result = LoopResult()
        msg = _run(host._execute_tool_call_core(_tc("danger"), result,
                                                async_mode=False))
        assert tool.enforce_calls >= 1
        assert tool.invoke_calls == 0, "deny 后不得执行"
        # 信封格式随层而异（core 的 json 信封 / BaseTool.invoke 的
        # "[Tool error]:" 前缀）——只断言「拒绝原因模型可见」。
        assert "denied by permission" in msg["content"]
        assert "ok" != msg["content"][:2]

    def test_async_happy_path_uses_ainvoke(self):
        tool = _Tool("aprobe")
        host = _Host(_reg(tool))
        result = LoopResult()
        msg = _run(host._execute_tool_call_core(_tc("aprobe"), result,
                                                async_mode=True))
        assert tool.ainvoke_calls == 1
        assert result.tool_calls_made == 1
        assert msg["tool_call_id"] == "c-aprobe"

    def test_business_exception_wrapped_as_error(self):
        """业务异常 → 规范 JSON（tool_errors 包装，core.py:503）→ 错误视图。

        链条：``execute`` 抛非 transient 异常 → ``tool_errors`` 包装器转成
        ``{"status": "error", ...}`` JSON（**不抛出**）→ tools.py 拿到的
        ``output`` 是这个 JSON → 事件 ``result`` 字段 = 该 JSON 原文，
        content = render 的错误视图（``[Tool error]: <error>``）。
        """
        tool = _Tool("boom", exc=RuntimeError("kaboom"))
        host = _Host(_reg(tool))
        result = LoopResult()
        msg = _run(host._execute_tool_call_core(_tc("boom"), result,
                                                async_mode=False))
        assert "kaboom" in msg["content"]
        assert result.tool_calls_made == 1
        assert tool.invoke_calls == 1
        events = {k: d for k, d in host.emitted}
        assert events["tool_result"]["status"] == "error"
        payload = json.loads(events["tool_result"]["result"])
        assert payload["status"] == "error"
        assert "kaboom" in payload["error"]

    def _patch_executor_transient(self, monkeypatch, plan: list[str]):
        """在 executor 层注入异常——业务异常到不了 tools.py 的重试循环
        （被执行器包成 outcome），重试语义只能这样驱动。"""
        import agentnodes.kernel.agent.loop._isolated_exec as iso

        calls: list[int] = []
        orig_run = iso.IsolatedToolExecutor.run

        def _run(self, tc, tool, **kw):
            calls.append(1)
            action = plan.pop(0) if plan else "none"
            if action == "raise":
                raise ConnectionError("transient blip")
            return orig_run(self, tc, tool, **kw)

        monkeypatch.setattr(iso.IsolatedToolExecutor, "run", _run)
        return calls

    def test_transient_retry_then_success(self, fast_retry):
        """工具级 transient（穿透 tool_errors 包装器，core.py:521 re-raise）
        → tools.py 重试循环 → 第二次成功。"""
        tool = _Tool("flaky", transient_first=True)
        host = _Host(_reg(tool))
        result = LoopResult()
        msg = _run(host._execute_tool_call_core(_tc("flaky"), result,
                                                async_mode=False))
        assert tool.invoke_calls == 2, "第一次 transient 失败必须重试"
        assert json.loads(msg["content"]) == {"status": "ok"}

    def test_transient_retry_exhausted_reports_error(self, fast_retry):
        """耗尽（默认未显式注入 policy = 2 次）→ 错误视图输出。

        hint 信封在事件的 ``result`` 字段（classified["full"] 原文）——
        content 是 render 的错误视图（``[Tool error]: <error>``）。
        """
        tool = _Tool("always", exc=ConnectionError("always transient"))
        host = _Host(_reg(tool))
        result = LoopResult()
        msg = _run(host._execute_tool_call_core(_tc("always"), result,
                                                async_mode=False))
        assert tool.invoke_calls == 2, "默认 2 次"
        assert "[Tool error]" in msg["content"]
        assert "always transient" in msg["content"]
        events = {k: d for k, d in host.emitted}
        envelope = json.loads(events["tool_result"]["result"])
        assert envelope["status"] == "error"
        assert "hint" in envelope, "耗尽信封必须带 hint"

    def test_explicit_retry_policy_wins(self, fast_retry):
        """显式注入 ``_retry_policy`` 时按它来（批次 13 附录 §3）。"""
        tool = _Tool("always", exc=ConnectionError("boom"))
        host = _Host(_reg(tool))
        host._retry_policy = SimpleNamespaceLike(max_retries=3)
        host._retry_policy_explicit = True
        result = LoopResult()
        msg = _run(host._execute_tool_call_core(_tc("always"), result,
                                                async_mode=False))
        assert tool.invoke_calls == 3, "显式 policy 的 max_retries=3 → 3 次"
        assert "[Tool error]" in msg["content"]

    def test_executor_level_transient_retries_too(self, fast_retry, monkeypatch):
        """executor 层自身的 transient 异常**同样进重试循环**
        （``_executor.run`` 抛出 → tools.py :267 的 TRANSIENT 分支捕获），
        耗尽 → hint 信封。"""
        import agentnodes.kernel.agent.loop._isolated_exec as iso

        calls: list[int] = []

        def _patched_run(self, tc, tool, **kw):
            calls.append(1)
            raise ConnectionError("executor blip")

        monkeypatch.setattr(iso.IsolatedToolExecutor, "run", _patched_run)
        tool = _Tool("t")
        host = _Host(_reg(tool))
        result = LoopResult()
        _run(host._execute_tool_call_core(_tc("t"), result,
                                          async_mode=False))
        assert len(calls) == 2, "executor 层 transient 与工具级同待遇（2 次）"
        assert tool.invoke_calls == 0
        events = {k: d for k, d in host.emitted}
        envelope = json.loads(events["tool_result"]["result"])
        assert envelope["status"] == "error"
        assert "hint" in envelope
        assert "executor blip" in envelope["error"]

    def test_value_error_not_retried(self, fast_retry):
        """P1-13：ValueError 等契约错误不再当瞬时故障重试（一次失败即回灌）。"""
        tool = _Tool("bad_input", exc=ValueError("bad argument"))
        host = _Host(_reg(tool))
        result = LoopResult()
        msg = _run(host._execute_tool_call_core(_tc("bad_input"), result,
                                                async_mode=False))
        assert tool.invoke_calls == 1
        assert "bad argument" in msg["content"]

    def test_write_tool_not_retried_on_transient(self, fast_retry):
        """P1-13：非只读工具（有副作用）即使遇到 ConnectionError 也不重试。"""
        tool = _WriteTool("writer", exc=ConnectionError("socket reset"))
        host = _Host(_reg(tool))
        result = LoopResult()
        msg = _run(host._execute_tool_call_core(_tc("writer"), result,
                                                async_mode=False))
        assert tool.invoke_calls == 1
        assert "socket reset" in msg["content"]

    def test_circuit_breaker_records_outcome(self):
        breaker = _FakeBreaker()
        ok_tool = _Tool("good")
        bad_tool = _Tool("bad", exc=RuntimeError("x"))
        host = _Host(_reg(ok_tool, bad_tool), breaker=breaker)
        result = LoopResult()
        _run(host._execute_tool_call_core(_tc("good"), result, async_mode=False))
        _run(host._execute_tool_call_core(_tc("bad"), result, async_mode=False))
        assert breaker.successes == ["good"]
        assert breaker.failures == ["bad"]

    def test_deadline_passed_records_returned_outcome(self):
        """批 4a：截止后发现工具已自然返回 → 实际状态 recorded "returned"。"""
        import time as _time

        tool = _Tool("slowish")
        host = _Host(_reg(tool))
        host._attempt_deadline = _time.monotonic() - 0.01  # 已过期
        result = LoopResult()
        _run(host._execute_tool_call_core(_tc("slowish"), result,
                                          async_mode=False))
        assert host._timeout_outcomes, "必须记录 outcome"
        kind, name, _declared, state = host._timeout_outcomes[0]
        assert (kind, name, state) == ("tool", "slowish", "returned")

    def test_attempt_timeout_bubbles(self):
        """ATE 是整轮终止信号：不得被重试/错误信封吞掉。"""
        tool = _Tool("x")

        class _HostATE(_Host):
            async def _call_check(self):
                pass

        host = _HostATE(_reg(tool))
        host._check_attempt_timeout = (  # noqa: B010 — 测试注入
            lambda *a, **k: (_ for _ in ()).throw(AttemptTimeoutError("deadline"))
        )
        result = LoopResult()
        with pytest.raises(AttemptTimeoutError):
            _run(host._execute_tool_call_core(_tc("x"), result, async_mode=True))


class SimpleNamespaceLike:
    def __init__(self, max_retries: int) -> None:
        self.max_retries = max_retries


# ── 2. batch 编排 ───────────────────────────────────────────────────


class TestToolBatch:
    def test_empty_batch(self):
        host = _Host(_reg())
        assert host._execute_tool_batch([], LoopResult()) == []
        assert _run(host._aexecute_tool_batch([], LoopResult())) == []

    def test_single_tool_short_circuit(self):
        tool = _Tool("only")
        host = _Host(_reg(tool))
        result = LoopResult()
        out = host._execute_tool_batch([_tc("only")], result)
        assert len(out) == 1 and out[0]["tool_call_id"] == "c-only"

    def test_mixed_batch_preserves_order(self):
        r1 = _Tool("r1", payload={"n": 1})
        w1 = _Tool("w1", payload={"n": 2})
        r2 = _Tool("r2", payload={"n": 3})
        w1.is_readonly = False
        host = _Host(_reg(r1, w1, r2))
        result = LoopResult()
        calls = [_tc("r1"), _tc("w1"), _tc("r2")]
        out = host._execute_tool_batch(calls, result)
        assert [m["tool_call_id"] for m in out] == [c.id for c in calls], (
            "readonly 并行 / write 串行，但结果顺序必须与输入一致"
        )
        assert result.tool_calls_made == 3

    def test_parallel_readonly_failure_fills_slot(self):
        bad = _Tool("rbad", exc=RuntimeError("slot boom"))
        good = _Tool("rgood", payload={"ok": True})
        host = _Host(_reg(bad, good))
        result = LoopResult()
        calls = [_tc("rbad"), _tc("rgood")]
        out = host._execute_tool_batch(calls, result)
        assert [m["tool_call_id"] for m in out] == [c.id for c in calls]
        assert "slot boom" in out[0]["content"]
        assert json.loads(out[1]["content"]) == {"ok": True}

    def test_async_batch_preserves_order(self):
        r1 = _Tool("ar1", payload={"n": 1})
        w1 = _Tool("aw1", payload={"n": 2})
        r2 = _Tool("ar2", payload={"n": 3})
        w1.is_readonly = False
        host = _Host(_reg(r1, w1, r2))
        result = LoopResult()
        calls = [_tc("ar1"), _tc("aw1"), _tc("ar2")]
        out = _run(host._aexecute_tool_batch(calls, result))
        assert [m["tool_call_id"] for m in out] == [c.id for c in calls]

    def test_async_attempt_timeout_bubbles_through_gather(self):
        """gather(return_exceptions=True) 也不得吞 ATE（:486-487）。"""
        tool = _Tool("at")
        host = _Host(_reg(tool))
        host._check_attempt_timeout = (  # noqa: B010 — 测试注入
            lambda *a, **k: (_ for _ in ()).throw(AttemptTimeoutError("deadline"))
        )
        result = LoopResult()
        with pytest.raises(AttemptTimeoutError):
            _run(host._aexecute_tool_batch([_tc("at"), _tc("at")], result))


# ── 3. no-progress 检测 ─────────────────────────────────────────────


class TestDetectNoProgress:
    def test_window_not_full_is_false(self):
        host = _Host(_reg())
        host.no_progress_window = 3
        host._recent_hashes = ["a", "b"]
        assert host._detect_no_progress() is False

    def test_same_hashes_is_true(self):
        host = _Host(_reg())
        host.no_progress_window = 3
        host._recent_hashes = ["x", "x", "x"]
        assert host._detect_no_progress() is True

    def test_mixed_hashes_is_false(self):
        host = _Host(_reg())
        host.no_progress_window = 3
        host._recent_hashes = ["x", "y", "x"]
        assert host._detect_no_progress() is False


# ── 4. _ExecHost ────────────────────────────────────────────────────


class TestExecHost:
    def test_finalize_timeout_swallows_ate(self):
        """终态重注入只产事件副作用，ATE 刻意吞掉（tools.py :54-64）。"""
        from agentnodes.kernel.agent.loop.tools import _ExecHost

        loop = _Host(_reg())
        raised: list[tuple] = []

        def _check(iteration, result, *, finalize=False):
            raised.append((iteration, result, finalize))
            raise AttemptTimeoutError("deadline")

        loop._check_attempt_timeout = _check  # noqa: B010 — 测试注入
        host = _ExecHost(loop)
        host.finalize_timeout()  # 不抛即通过
        assert raised and raised[0][2] is True

    def test_finalize_timeout_without_check_is_noop(self):
        from agentnodes.kernel.agent.loop.tools import _ExecHost

        loop = _Host(_reg())
        del loop.__dict__  # noqa: B010 — 清空实例态（无实例成员时 getattr 缺省）
        host = _ExecHost(loop)
        host.finalize_timeout()  # 不抛即通过


if __name__ == "__main__":  # pragma: no cover
    pytest.main([__file__, "-q"])

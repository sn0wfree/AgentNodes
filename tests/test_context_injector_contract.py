# -*- coding: utf-8 -*-
"""注入器契约门禁（补测第二轮 P1-5 · 阶段 2 S4「注入器收编 ContextHub」的落点）。

**为什么需要**：`context/injector.py` 是注入链的唯一契约面——四个注入点
（pre_run / per_iteration / post_response）、去重、顺序、截断、开关，
全靠它。改错一处 = 目标上下文不再注入（活跃 goal 的会话会直接结束）
或重复注入（上下文每轮膨胀）。

**这批钉的四条方向**（依据 docs/design/test-round2-execution-plan-20261204.md §5-P1-5）：
注入去重 · 多注入器顺序 · 超长上下文截断 · 开关关闭不注入——
外加三处**语义关键**的分支（此前零覆盖）：

1. ``ContextInjector`` 的**默认实现体**（Protocol 的三个默认方法从未被执行过）；
2. ``GoalContinuationInjector`` 的 **Final-JSON 守卫**：完整 JSON = 本轮终答（不续跑），
   而空 dict / 畸形 JSON / 非 str content = 续跑候选（见
   ``docs/archive/undated/rootcause-goal-injection-maxiter.md`` 的事故线）；
3. ``MemoryRetrieverInjector`` 的**记忆加载与假设检索**路径。

全部用假件（不碰真库、不碰 provider）。
"""
from __future__ import annotations

from typing import Any

from agentnodes.kernel.agent.context.injector import (
    ContextInjector,
    GoalContextInjector,
    GoalContinuationInjector,
    MemoryRetrieverInjector,
    TodosInjector,
    build_default_injectors,
)

# ── 假件 ───────────────────────────────────────────────────────────


class _FakeLoop:
    """注入器触碰到的最小宿主面（全 duck-typing）。"""

    def __init__(self, *, session_id: str | None = "s1",
                 enable_goal_injection: bool = True,
                 enable_memory_injection: bool = True) -> None:
        self.session_id = session_id
        self.enable_goal_injection = enable_goal_injection
        self.enable_memory_injection = enable_memory_injection
        self.traces: list[tuple[str, dict]] = []

    def _trace(self, entry: dict) -> None:
        self.traces.append(("trace", entry))


class _BareInjector(ContextInjector):
    """只实现 Protocol 的**必需**面——用来执行三个默认方法体。"""

    @property
    def name(self) -> str:
        return "bare"

    @property
    def order(self) -> int:
        return 0


def _install_goal_capability(monkeypatch, *, needs_continuation: bool = True,
                             ctx: str = "<goal>ctx</goal>") -> dict[str, Any]:
    """把 ``resolve("goal.context")`` 换成记录器（注入器在**调用时**才 import）。"""
    calls: dict[str, Any] = {"prepend": 0, "needs": 0, "formatted": 0}

    class _GoalCtx:
        def get_current_goal_context(self, session_id: str):
            calls["prepend"] += 1
            return (ctx, None)

        def goal_needs_continuation(self, snapshot: dict) -> bool:
            calls["needs"] += 1
            return needs_continuation

        def format_goal_continuation_prompt(self, snapshot: dict, previous_answer: str = "") -> str:
            calls["formatted"] += 1
            return "<continue>继续</continue>"

    class _Registry:
        def get_current_snapshot(self, session_id: str) -> dict:
            return {"goal": {"goal_id": "g-1", "criteria": []}}

    def _fake_resolve(kind: str):
        if kind == "goal.context":
            return _GoalCtx()
        raise KeyError(kind)

    import agentnodes.kernel.agent.capability as cap_mod
    monkeypatch.setattr(cap_mod, "resolve", _fake_resolve)
    import agentnodes.kernel.agent.loop.core as loop_core
    monkeypatch.setattr(loop_core, "_get_goal_store", lambda: _Registry())
    return calls


def _install_hypothesis_registry(monkeypatch, rows: list[dict]) -> None:
    class _Reg:
        def list_hypotheses(self) -> list[dict]:
            return rows

    def _fake_resolve(kind: str):
        if kind == "hypothesis.registry":
            return _Reg
        raise KeyError(kind)

    import agentnodes.kernel.agent.capability as cap_mod
    monkeypatch.setattr(cap_mod, "resolve", _fake_resolve)


# ── 1. Protocol 默认实现体（此前零覆盖）─────────────────────────────


class TestProtocolDefaults:
    """三个默认方法体从未被执行——它们是「实现方不写任何东西」的契约。"""

    def test_default_pre_run_returns_task_unchanged(self):
        inj = _BareInjector()
        loop = _FakeLoop()
        msgs: list[dict[str, Any]] = []
        assert inj.inject_pre_run(loop, "原任务", msgs) == "原任务"
        assert msgs == [], "默认实现不得改消息"

    def test_default_per_iteration_is_noop(self):
        inj = _BareInjector()
        msgs: list[dict[str, Any]] = []
        assert inj.inject_per_iteration(_FakeLoop(), msgs) is None
        assert msgs == []

    def test_default_post_response_is_false(self):
        inj = _BareInjector()
        result = type("R", (), {"messages": []})()
        assert inj.inject_post_response(_FakeLoop(), None, [], result, 1) is False


# ── 2. GoalContinuationInjector：Final-JSON 守卫 ────────────────────


class TestGoalContinuationFinalJsonGuard:
    """完整 JSON = 本轮终答（**不续跑**）；空 dict / 畸形 / 非 str = 续跑候选。

    事故线：把结构化终答误判成「goal 未完成」会让模型每轮都收到续跑提示，
    直接把 run 顶到 max_iterations 并丢弃有效输出。
    """

    def _inject(self, monkeypatch, content: Any, *, needs: bool = True):
        """跑一次 post_response，返回 ``(是否续跑, 能力调用计数)``。"""
        calls = _install_goal_capability(monkeypatch, needs_continuation=needs)
        resp = type("R", (), {"content": content, "tool_calls": []})()
        result = type("R", (), {"messages": []})()
        inj = GoalContinuationInjector()
        loop = _FakeLoop()
        msgs: list[dict[str, Any]] = []
        out = inj.inject_post_response(loop, resp, msgs, result, 1)
        # 结果与消息是同一处写入的（两处都追加 continuation）
        assert len(msgs) == len(result.messages)
        return out, calls

    def test_complete_json_is_final_answer_no_continuation(self, monkeypatch):
        out, calls = self._inject(monkeypatch, '{"answer": 42}')
        assert out is False
        assert calls["formatted"] == 0, "JSON 守卫应在续跑文案之前短路"

    def test_complete_json_nested_is_final_answer(self, monkeypatch):
        out, _ = self._inject(monkeypatch, '{"a": {"b": [1, 2]}}')
        assert out is False

    def test_empty_dict_is_continuation_candidate(self, monkeypatch):
        """**空 dict 不携带任何答案** → 退化响应，仍是续跑候选。"""
        out, _ = self._inject(monkeypatch, "{}")
        assert out is True

    def test_malformed_json_is_continuation_candidate(self, monkeypatch):
        out, _ = self._inject(monkeypatch, '{"broken": ')
        assert out is True

    def test_non_str_content_is_continuation_candidate(self, monkeypatch):
        """非 str content（测试替身 / 异常 provider）走 TypeError 容忍路径。"""
        out, _ = self._inject(monkeypatch, None)
        assert out is True

    def test_plain_text_is_continuation_candidate(self, monkeypatch):
        out, _ = self._inject(monkeypatch, "普通回答")
        assert out is True


# ── 3. GoalContinuationInjector：主路径与快照 ─────────────────────


class TestGoalContinuationMainPath:
    def test_continuation_appends_to_messages_and_result(self, monkeypatch):
        calls = _install_goal_capability(monkeypatch, needs_continuation=True)
        resp = type("R", (), {"content": "上一版答案", "tool_calls": []})()
        result = type("R", (), {"messages": []})()
        loop = _FakeLoop()
        msgs: list[dict[str, Any]] = []

        out = GoalContinuationInjector().inject_post_response(loop, resp, msgs, result, 3)

        assert out is True, "goal 仍需推进 → 应续跑"
        assert calls["needs"] == 1 and calls["formatted"] == 1
        assert msgs and msgs[-1]["role"] == "user"
        assert "<continue>" in msgs[-1]["content"]
        assert result.messages, "结果消息流也要带 continuation（前端可见）"
        assert loop.traces and loop.traces[0][1]["type"] == "goal_continuation"
        assert loop.traces[0][1]["iteration"] == 3

    def test_goal_not_needing_continuation_returns_false(self, monkeypatch):
        _install_goal_capability(monkeypatch, needs_continuation=False)
        resp = type("R", (), {"content": "已完成", "tool_calls": []})()
        result = type("R", (), {"messages": []})()
        msgs: list[dict[str, Any]] = []
        assert GoalContinuationInjector().inject_post_response(
            _FakeLoop(), resp, msgs, result, 1) is False
        assert msgs == []

    def test_disabled_flag_blocks_injection(self, monkeypatch):
        _install_goal_capability(monkeypatch, needs_continuation=True)
        resp = type("R", (), {"content": "x", "tool_calls": []})()
        result = type("R", (), {"messages": []})()
        msgs: list[dict[str, Any]] = []
        loop = _FakeLoop(enable_goal_injection=False)
        assert GoalContinuationInjector().inject_post_response(
            loop, resp, msgs, result, 1) is False
        assert msgs == []

    def test_no_session_blocks_injection(self, monkeypatch):
        _install_goal_capability(monkeypatch, needs_continuation=True)
        resp = type("R", (), {"content": "x", "tool_calls": []})()
        result = type("R", (), {"messages": []})()
        msgs: list[dict[str, Any]] = []
        assert GoalContinuationInjector().inject_post_response(
            _FakeLoop(session_id=None), resp, msgs, result, 1) is False
        assert msgs == []

    def test_snapshot_failure_is_swallowed(self, monkeypatch):
        """快照取不到（能力解析抛错）→ 不得炸，只是不续跑。"""
        import agentnodes.kernel.agent.capability as cap_mod

        def _boom(kind: str):
            raise RuntimeError("capability down")

        monkeypatch.setattr(cap_mod, "resolve", _boom)
        resp = type("R", (), {"content": "x", "tool_calls": []})()
        result = type("R", (), {"messages": []})()
        msgs: list[dict[str, Any]] = []
        assert GoalContinuationInjector().inject_post_response(
            _FakeLoop(), resp, msgs, result, 1) is False
        assert msgs == []


# ── 4. GoalContextInjector：前置注入与开关 ─────────────────────────


class TestGoalContextPreRun:
    def test_prepends_goal_context_to_task(self, monkeypatch):
        calls = _install_goal_capability(monkeypatch, ctx="<goal>G</goal>")
        out = GoalContextInjector().inject_pre_run(_FakeLoop(), "研究任务", [])
        assert out.startswith("<goal>G</goal>")
        assert out.endswith("研究任务")
        assert calls["prepend"] == 1

    def test_disabled_flag_keeps_task(self, monkeypatch):
        _install_goal_capability(monkeypatch)
        assert GoalContextInjector().inject_pre_run(
            _FakeLoop(enable_goal_injection=False), "任务", []) == "任务"

    def test_capability_error_keeps_task(self, monkeypatch):
        import agentnodes.kernel.agent.capability as cap_mod

        def _boom(kind: str):
            raise RuntimeError("down")

        monkeypatch.setattr(cap_mod, "resolve", _boom)
        assert GoalContextInjector().inject_pre_run(_FakeLoop(), "任务", []) == "任务"


# ── 5. MemoryRetrieverInjector：截断 / 检索 / 开关 ─────────────────


class _FakeMemory:
    def __init__(self, rows: list[dict]) -> None:
        self.rows = rows
        self.calls: list[tuple[str, int]] = []

    def find_relevant(self, task: str, max_results: int = 5) -> list[dict]:
        self.calls.append((task, max_results))
        return self.rows[:max_results]


class TestMemoryRetrieverTruncation:
    def test_block_prepended_when_hits(self):
        mem = _FakeMemory([{"title": "t1", "body": "b1", "memory_type": "note"}])
        inj = MemoryRetrieverInjector(memory=mem)
        out = inj.inject_pre_run(_FakeLoop(), "研究任务", [])
        assert "<relevant-memory>" in out
        assert "- [note/t1] b1" in out
        assert out.endswith("研究任务")

    def test_max_chars_truncates_with_marker(self):
        mem = _FakeMemory([{"title": "t", "body": "x" * 500}])
        inj = MemoryRetrieverInjector(memory=mem, max_chars=80)
        out = inj.inject_pre_run(_FakeLoop(), "task", [])
        assert "[relevant-memory truncated]" in out

    def test_body_chars_trims_with_ellipsis(self):
        mem = _FakeMemory([{"title": "t", "body": "y" * 100}])
        inj = MemoryRetrieverInjector(memory=mem, body_chars=10)
        out = inj.inject_pre_run(_FakeLoop(), "task", [])
        assert "…" in out

    def test_max_results_limits_calls(self):
        mem = _FakeMemory([{"title": f"t{i}", "body": "b"} for i in range(5)])
        inj = MemoryRetrieverInjector(memory=mem, max_results=2)
        inj.inject_pre_run(_FakeLoop(), "task", [])
        assert mem.calls and mem.calls[0][1] == 2

    def test_zero_max_results_disables_retrieval(self):
        """``max_results=0`` → 不检索（语义：关闭检索）。"""
        mem = _FakeMemory([{"title": "t", "body": "b"}])
        inj = MemoryRetrieverInjector(memory=mem, max_results=0)
        out = inj.inject_pre_run(_FakeLoop(), "task", [])
        assert "<relevant-memory>" not in out
        assert mem.calls == [], "max_results=0 时不应调用检索"

    def test_disabled_flag_keeps_task(self):
        mem = _FakeMemory([{"title": "t", "body": "b"}])
        inj = MemoryRetrieverInjector(memory=mem)
        assert inj.inject_pre_run(
            _FakeLoop(enable_memory_injection=False), "task", []) == "task"

    def test_blank_task_passthrough(self):
        mem = _FakeMemory([{"title": "t", "body": "b"}])
        inj = MemoryRetrieverInjector(memory=mem)
        assert inj.inject_pre_run(_FakeLoop(), "   ", []) == "   "

    def test_memory_load_fallback(self, monkeypatch):
        """``memory=None`` → 走 ``_load_memory()``（PersistentMemory 导入路径）。"""
        import agentnodes.kernel.memory.persistent as mem_mod

        class _PM:
            def __init__(self) -> None:
                pass

            def find_relevant(self, task: str, max_results: int = 5):
                return [{"title": "loaded", "body": "from-store"}]

        monkeypatch.setattr(mem_mod, "PersistentMemory", _PM)
        inj = MemoryRetrieverInjector(memory=None)
        out = inj.inject_pre_run(_FakeLoop(), "task", [])
        assert "from-store" in out

    def test_memory_load_failure_is_swallowed(self, monkeypatch):
        """PersistentMemory 导入失败 → 不注入、不炸。"""
        import agentnodes.kernel.memory.persistent as mem_mod

        def _boom(*a, **k):
            raise RuntimeError("no memory")

        monkeypatch.setattr(mem_mod, "PersistentMemory", _boom)
        inj = MemoryRetrieverInjector(memory=None)
        assert inj.inject_pre_run(_FakeLoop(), "task", []) == "task"


# ── 6. 假设检索（include_hypotheses）────────────────────────────────


class TestHypothesisRetrieval:
    def test_hypotheses_added_when_enabled(self, monkeypatch):
        _install_hypothesis_registry(monkeypatch, [
            {"title": "研究 momentum 因子", "statement": "动量"},
            {"title": "无关条目", "statement": "无关"},
        ])
        mem = _FakeMemory([])
        inj = MemoryRetrieverInjector(memory=mem, include_hypotheses=True)
        out = inj.inject_pre_run(_FakeLoop(), "momentum 因子研究", [])
        assert "研究 momentum 因子" in out

    def test_hypothesis_registry_failure_is_swallowed(self, monkeypatch):
        import agentnodes.kernel.agent.capability as cap_mod

        def _boom(kind: str):
            raise RuntimeError("down")

        monkeypatch.setattr(cap_mod, "resolve", _boom)
        inj = MemoryRetrieverInjector(memory=_FakeMemory([]), include_hypotheses=True)
        assert inj.inject_pre_run(_FakeLoop(), "task", []) == "task"


# ── 7. 顺序与链（多注入器顺序）────────────────────────────────────


class TestInjectorChainOrder:
    def test_default_chain_sorted_by_order(self):
        chain = list(build_default_injectors())
        orders = [inj.order for inj in chain]
        assert orders == sorted(orders), f"默认链必须按 order 排序：{orders}"

    def test_chain_covers_all_four_injector_kinds(self):
        names = {inj.name for inj in build_default_injectors()}
        assert names == {
            "goal_context", "memory_retriever",
            "todos_snapshot", "goal_continuation",
        }

    def test_todos_injector_dedups_same_block(self, monkeypatch):
        """**注入去重**：同段内容只注一次（内容不变 → 不重复注入）。"""
        import agentnodes.kernel.agent.builtin_tools.todo_tools as todo_mod

        monkeypatch.setattr(
            todo_mod, "TodoStore",
            type("S", (), {"get": staticmethod(lambda sid: [{"id": "1", "title": "写代码"}])}),
        )
        monkeypatch.setattr(
            todo_mod, "_format_todos_snapshot",
            lambda todos: "<todos>固定内容</todos>",
        )
        inj = TodosInjector()
        loop = _FakeLoop()
        msgs: list[dict[str, Any]] = []
        inj.inject_per_iteration(loop, msgs)
        inj.inject_per_iteration(loop, msgs)
        assert len(msgs) == 1, f"同段内容只应注一次：{msgs}"

    def test_todos_injector_reinjects_on_change(self, monkeypatch):
        """内容变了 → 重新注入（去重的另一半）。"""
        import agentnodes.kernel.agent.builtin_tools.todo_tools as todo_mod

        state = {"n": 0}
        monkeypatch.setattr(
            todo_mod, "TodoStore",
            type("S", (), {"get": staticmethod(lambda sid: [{"id": "1"}])}),
        )
        monkeypatch.setattr(
            todo_mod, "_format_todos_snapshot",
            lambda todos: f"<todos>{state['n']}</todos>",
        )
        inj = TodosInjector()
        loop = _FakeLoop()
        msgs: list[dict[str, Any]] = []
        inj.inject_per_iteration(loop, msgs)
        state["n"] = 1
        inj.inject_per_iteration(loop, msgs)
        assert len(msgs) == 2, "内容变化后应重新注入"

    def test_todos_store_failure_is_swallowed(self, monkeypatch):
        """TodoStore 取不到 → 不注入、不炸（注入器不得阻断循环）。"""
        import agentnodes.kernel.agent.builtin_tools.todo_tools as todo_mod

        class _Boom:
            @staticmethod
            def get(sid):
                raise RuntimeError("store down")

        monkeypatch.setattr(todo_mod, "TodoStore", _Boom)
        inj = TodosInjector()
        msgs: list[dict[str, Any]] = []
        inj.inject_per_iteration(_FakeLoop(), msgs)
        assert msgs == []

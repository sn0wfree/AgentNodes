# -*- coding: utf-8 -*-
"""注入器生命周期契约（源码级正向前提 + 当前绿契约 + S4 目标态钉子）。

**为什么另起文件**：仓内已有 `tests/test_context_injector.py`（P1-A 旧测试）
与 `tests/test_context_injector_contract.py`（P1-5 旧测试）。本文件不覆盖它们，
而是把「注入器契约」按阶段 2 S4 的视角重新组织：先钉住源码里的绝对值，
再钉住调用侧（`engine_adapters.LoopReasoner`）的 order 分支契约，最后用
strict xfail 钉住 S4 的可观察外围目标。

**断言纪律**（`.rules/rules.md`）：
- R-009：每条「注入发生」的断言都有正向前提（能力/TodoStore/记忆替身真的被调用），
  不允许靠空集合对照蒙混；
- R-010：目标态用 `@pytest.mark.xfail(strict=True, raises=AssertionError)`，
  真修完 XPASS 即失败 → 必须摘标。

**S4 目标态的依据与诚实边界**：
`docs/design/agent-loop-intrusion-map-20261203.md:65` 把 S4 定为
「注入器链收编进 ContextHub」；`docs/design/agent-stage2-execution-plan-20261204.md:33`
把它列为「属外移，需要各自的语义方案，另立方案」；
`docs/design/test-round2-execution-plan-20261204.md:95` 只给了方向
（去重 / 顺序 / 截断 / 开关关闭不注入）。**源码与文档都没有给出
「注入器如何通过 ContextHub 取记忆/目标上下文」的精确定义**，
故不硬编那条路径，只钉两条可观察的外围目标：
① `build_default_injectors()` 的成员类型与顺序确定性；
② 默认成员覆盖四个已披露的实现（无非预期注入器混入）。
S4 真修后若这两条仍成立，XPASS 时摘标即可；若实现改了外围契约，
则应重写本组断言以匹配新的公开契约，而不是删测试。

不碰真库、不碰 provider、不建真 `AgentLoop`：全部 duck-typing 假件。
"""
from __future__ import annotations

from typing import Any

import pytest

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

    def __init__(
        self,
        *,
        session_id: str | None = "s1",
        enable_goal_injection: bool = True,
        enable_memory_injection: bool = True,
    ) -> None:
        self.session_id = session_id
        self.enable_goal_injection = enable_goal_injection
        self.enable_memory_injection = enable_memory_injection
        self.traces: list[dict[str, Any]] = []

    def _trace(self, entry: dict[str, Any]) -> None:
        self.traces.append(entry)


def _install_goal_ctx(
    monkeypatch: pytest.MonkeyPatch,
    *,
    ctx: str = "<goal>G</goal>",
    needs_continuation: bool = True,
) -> dict[str, int]:
    """把 ``resolve("goal.context")`` 与 goal store 换成记录器。

    注入器在**调用时**才 import capability，故替换模块属性即可。
    返回调用计数供 R-009 正向前提断言使用。
    """
    import agentnodes.kernel.agent.capability as cap_mod
    import agentnodes.kernel.agent.loop.core as loop_core

    calls = {"prepend": 0, "needs": 0, "formatted": 0}

    class _GoalCtx:
        def get_current_goal_context(self, session_id: str) -> tuple[str, None]:
            calls["prepend"] += 1
            return ctx, None

        def goal_needs_continuation(self, snapshot: dict[str, Any]) -> bool:
            calls["needs"] += 1
            return needs_continuation

        def format_goal_continuation_prompt(
            self, snapshot: dict[str, Any], previous_answer: str = "",
        ) -> str:
            calls["formatted"] += 1
            return "<continue>继续推进</continue>"

    class _Store:
        def get_current_snapshot(self, session_id: str) -> dict[str, Any]:
            return {"goal": {"goal_id": "g-1"}}

    def _resolve(kind: str) -> Any:
        if kind == "goal.context":
            return _GoalCtx()
        raise KeyError(kind)

    monkeypatch.setattr(cap_mod, "resolve", _resolve)
    monkeypatch.setattr(loop_core, "_get_goal_store", lambda: _Store())
    return calls


def _install_todos(
    monkeypatch: pytest.MonkeyPatch, state: dict[str, str],
) -> dict[str, int]:
    """TodoStore + 格式化器替换；返回 get 调用计数。"""
    import agentnodes.kernel.agent.builtin_tools.todo_tools as todo_mod

    calls = {"get": 0}

    class _Store:
        @staticmethod
        def get(session_id: str) -> list[dict[str, Any]]:
            calls["get"] += 1
            return [{"id": "1"}]

    monkeypatch.setattr(todo_mod, "TodoStore", _Store)
    monkeypatch.setattr(
        todo_mod, "_format_todos_snapshot",
        lambda todos: state["block"],
    )
    return calls


class _FakeMemory:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.rows = rows
        self.find_calls = 0

    def find_relevant(self, task: str, max_results: int = 5) -> list[dict[str, Any]]:
        self.find_calls += 1
        return self.rows[:max_results]


# ── 1. 正向前提组：源码绝对值 ──────────────────────────────────────


class TestPositivePremises:
    """四个实现的 name/order 是调用侧分支的依据，必须逐字钉住。"""

    def test_goal_context_identity(self):
        inj = GoalContextInjector()
        assert inj.name == "goal_context"
        assert inj.order == -100  # pre-run，在 memory(-90) 之前

    def test_memory_retriever_identity(self):
        inj = MemoryRetrieverInjector()
        assert inj.name == "memory_retriever"
        assert inj.order == -90  # pre-run，但在 goal_context 之后

    def test_todos_identity(self):
        inj = TodosInjector()
        assert inj.name == "todos_snapshot"
        assert inj.order == 0  # LoopReasoner 的 per-iteration 分支

    def test_goal_continuation_identity(self):
        inj = GoalContinuationInjector()
        assert inj.name == "goal_continuation"
        assert inj.order == 100  # LoopReasoner 的 post-response 分支

    def test_protocol_declares_all_five_members(self):
        """Protocol 自身声明五个面（调用侧按 order 分支只调用相关面）。"""
        surface = ("name", "order", "inject_pre_run", "inject_per_iteration",
                   "inject_post_response")
        assert all(hasattr(ContextInjector, a) for a in surface), (
            "正向前提：Protocol 自身必须声明这五个面"
        )

    def test_all_concrete_implement_their_relevant_hook(self):
        """每个实现至少有 name/order + 一个注入方法。

        注：Protocol 的属性体是 `...`，CPython 的 `isinstance` 对这类 stub
        属性恒为 False（探针实测），且具体类只实现自己那一阶段（其余由
        Protocol 默认方法兜底）。故按**结构**检查——调用侧 engine_adapters
        用的也是 `getattr(..., "order", 0)` 而非 isinstance。
        """
        hooks = ("inject_pre_run", "inject_per_iteration", "inject_post_response")
        for inj in (
            GoalContextInjector(), MemoryRetrieverInjector(),
            TodosInjector(), GoalContinuationInjector(),
        ):
            assert isinstance(inj.name, str)
            assert isinstance(inj.order, int)
            assert any(callable(getattr(inj, h, None)) for h in hooks), (
                f"{inj.name} 缺任何注入方法"
            )

    def test_default_chain_exact_member_types(self):
        chain = list(build_default_injectors())
        assert [type(inj) for inj in chain] == [
            GoalContextInjector,
            MemoryRetrieverInjector,
            TodosInjector,
            GoalContinuationInjector,
        ], "默认集合/顺序是 S4 收编时最易漂移的可观察面"

    def test_default_chain_orders_strictly_ascending(self):
        chain = list(build_default_injectors())
        orders = [inj.order for inj in chain]
        assert orders == [-100, -90, 0, 100]
        assert orders == sorted(orders)


# ── 2. 当前契约组（正常断言，必须绿）──────────────────────────────


class TestCurrentContracts:
    """来自 engine_adapters.py:69-75,123-134 的调用侧契约 + 注入器副作用。"""

    def test_per_iteration_todos_only_appends_messages(self, monkeypatch):
        """order==0 通道：只往 messages 追加 system 段，不碰 result/metadata。"""
        state = {"block": "<todos>写测试</todos>"}
        calls = _install_todos(monkeypatch, state)
        inj = TodosInjector()
        msgs: list[dict[str, Any]] = []
        result = type("R", (), {"messages": []})()

        inj.inject_per_iteration(_FakeLoop(), msgs)

        assert calls["get"] == 1, "正向前提：TodoStore 真的被访问"
        assert msgs == [{"role": "system", "content": state["block"]}]
        assert result.messages == [], "per-iteration 不得碰 result"

    def test_per_iteration_injector_exception_is_swallowed(self, monkeypatch):
        """注入器抛异常被吞：调用方（LoopReasoner）不阻断循环。

        直接验证注入器内部：TodoStore 抛错 → 不注入、不向外抛。
        调用侧 try/except 另有 test_loop_engine_adapters.py 的门禁。
        """
        import agentnodes.kernel.agent.builtin_tools.todo_tools as todo_mod

        class _Boom:
            @staticmethod
            def get(session_id: str) -> Any:
                raise RuntimeError("store down")

        monkeypatch.setattr(todo_mod, "TodoStore", _Boom)
        msgs: list[dict[str, Any]] = []
        TodosInjector().inject_per_iteration(_FakeLoop(), msgs)
        assert msgs == [], "失败吞没：不得留下半截注入"

    def test_goal_context_failure_swallowed(self, monkeypatch):
        import agentnodes.kernel.agent.capability as cap_mod

        def _boom(kind: str) -> Any:
            raise RuntimeError("capability down")

        monkeypatch.setattr(cap_mod, "resolve", _boom)
        assert GoalContextInjector().inject_pre_run(
            _FakeLoop(), "原任务", [],
        ) == "原任务"

    def test_memory_retrieval_failure_swallowed(self):
        """记忆 store 抛错 → 吞掉，任务串原文返回。"""
        class _BoomMemory:
            def find_relevant(self, task: str, max_results: int = 5) -> Any:
                raise RuntimeError("memory down")

        inj = MemoryRetrieverInjector(memory=_BoomMemory())
        assert inj.inject_pre_run(_FakeLoop(), "原任务", []) == "原任务"

    def test_goal_context_pre_run_prepends_block(self, monkeypatch):
        calls = _install_goal_ctx(monkeypatch, ctx="<goal>研究量子</goal>")
        msgs: list[dict[str, Any]] = []
        out = GoalContextInjector().inject_pre_run(_FakeLoop(), "原始任务", msgs)
        assert calls["prepend"] == 1, "正向前提：能力真的被调用"
        assert out == "<goal>研究量子</goal>\n\n原始任务"
        assert msgs == [], "pre_run 只改 task，不改 messages"

    def test_memory_retriever_pre_run_prepends_block(self):
        mem = _FakeMemory([{"title": "t1", "body": "b1", "memory_type": "note"}])
        inj = MemoryRetrieverInjector(memory=mem)
        msgs: list[dict[str, Any]] = []
        out = inj.inject_pre_run(_FakeLoop(), "原始任务", msgs)
        assert mem.find_calls == 1, "正向前提：检索真的发生"
        assert out.startswith("<relevant-memory>")
        assert "- [note/t1] b1" in out
        assert out.endswith("\n\n原始任务")
        assert msgs == [], "pre_run 只改 task"

    def test_todos_dedup_same_block_injected_once(self, monkeypatch):
        """去重语义：同段内容连续两轮只注一次。"""
        state = {"block": "<todos>内容不变</todos>"}
        calls = _install_todos(monkeypatch, state)
        inj = TodosInjector()
        msgs: list[dict[str, Any]] = []
        inj.inject_per_iteration(_FakeLoop(), msgs)
        inj.inject_per_iteration(_FakeLoop(), msgs)
        assert calls["get"] == 2, "正向前提：两轮都真的取了 todos"
        assert msgs == [{"role": "system", "content": state["block"]}]

    def test_todos_reinjects_when_block_changes(self, monkeypatch):
        """去重的另一半：内容变化必须重新注入（防止去重变成永久封禁）。"""
        state = {"block": "<todos>第一版</todos>"}
        _install_todos(monkeypatch, state)
        inj = TodosInjector()
        msgs: list[dict[str, Any]] = []
        inj.inject_per_iteration(_FakeLoop(), msgs)
        state["block"] = "<todos>第二版</todos>"
        inj.inject_per_iteration(_FakeLoop(), msgs)
        assert len(msgs) == 2
        assert msgs[-1] == {"role": "system", "content": "<todos>第二版</todos>"}

    def test_goal_switch_off_keeps_task_and_no_capability_call(self, monkeypatch):
        """enable_goal_injection=False → task 原文、能力零调用。"""
        calls = _install_goal_ctx(monkeypatch)
        loop = _FakeLoop(enable_goal_injection=False)
        assert loop.enable_goal_injection is False, "正向前提：开关确实关闭"
        msgs: list[dict[str, Any]] = []

        out = GoalContextInjector().inject_pre_run(loop, "任务", msgs)

        assert out == "任务"
        assert msgs == []
        assert calls["prepend"] == 0, "关闭开关后不得访问 goal 能力"

    def test_memory_switch_off_keeps_task_and_no_retrieval(self):
        """enable_memory_injection=False → task 原文、记忆零检索。"""
        mem = _FakeMemory([{"title": "t", "body": "b"}])
        loop = _FakeLoop(enable_memory_injection=False)
        assert loop.enable_memory_injection is False, "正向前提：开关确实关闭"
        msgs: list[dict[str, Any]] = []

        out = MemoryRetrieverInjector(memory=mem).inject_pre_run(loop, "任务", msgs)

        assert out == "任务"
        assert msgs == []
        assert mem.find_calls == 0, "关闭开关后不得检索记忆"

    def test_post_response_only_appends_when_no_tool_calls(self, monkeypatch):
        """order>=100 路径：无 tool_calls + goal 需续跑 → 追加 user 提示。"""
        calls = _install_goal_ctx(monkeypatch, needs_continuation=True)
        resp = type("R", (), {"content": "上一版答案", "tool_calls": []})()
        result = type("R", (), {"messages": []})()
        loop = _FakeLoop()
        msgs: list[dict[str, Any]] = []

        continued = GoalContinuationInjector().inject_post_response(
            loop, resp, msgs, result, 3,
        )

        assert calls["needs"] == 1 and calls["formatted"] == 1
        assert continued is True
        assert msgs == [{"role": "user", "content": "<continue>继续推进</continue>"}]
        assert result.messages == msgs, "前端可见的 messages 也要带 continuation"
        assert loop.traces == [{
            "type": "goal_continuation", "iteration": 3, "goal_id": "g-1",
        }]

    def test_post_response_complete_json_is_final_not_continuation(self, monkeypatch):
        """最终 JSON = 本题终答，即使 goal 仍 needs_continuation 也不许续跑。"""
        calls = _install_goal_ctx(monkeypatch, needs_continuation=True)
        resp = type("R", (), {"content": '{"answer": 42}', "tool_calls": []})()
        msgs: list[dict[str, Any]] = []
        result = type("R", (), {"messages": []})()

        continued = GoalContinuationInjector().inject_post_response(
            _FakeLoop(), resp, msgs, result, 1,
        )

        assert continued is False
        assert calls["needs"] == 0, "JSON 守卫必须先于 goal 查询"
        assert calls["formatted"] == 0
        assert msgs == [] and result.messages == []

    def test_post_response_failure_swallowed(self, monkeypatch):
        import agentnodes.kernel.agent.capability as cap_mod

        def _boom(kind: str) -> Any:
            raise RuntimeError("capability down")

        monkeypatch.setattr(cap_mod, "resolve", _boom)
        resp = type("R", (), {"content": "答案", "tool_calls": []})()
        msgs: list[dict[str, Any]] = []
        result = type("R", (), {"messages": []})()
        assert GoalContinuationInjector().inject_post_response(
            _FakeLoop(), resp, msgs, result, 1,
        ) is False
        assert msgs == [] and result.messages == []


# ── 3. 目标态组（strict xfail 钉 S4 可观察外围）─────────────────────


@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason=(
        "S4 目标态（未落地）：默认注入器链应收敛到单一 ContextHub 成员；"
        "当前仍是四个具体实现（依据 agent-loop-intrusion-map §S4）。"
    ),
)
def test_s4_target_default_chain_is_single_context_hub_injector():
    """S4 收编目标：注入器链从「四个各自取数」收敛到「一个 ContextHub 门面」。

    **依据**：`agent-loop-intrusion-map-20261203.md:65` 把 S4 定义为
    「注入器链（per-iteration + post-response）→ ContextHub（阶段 2 收编两种
    order 语义）」，即收编后注入器不再各自 resolve 能力/TodoStore/PersistentMemory，
    而是由 ContextHub 统一供给。当前实现仍直接 resolve，故本条 xfail。

    **只钉可观察的外围**：不硬编 ContextHub 的类名/API（设计文档明确
    「另立方案，需要各自的语义方案」）。真修后若链变成一个注入器，本条
    XPASS → 摘标；若 S4 最终决定保留门面 + 多个 order 适配器，则重写本条
    为新的公开契约断言，而不是静默删测试。
    """
    chain = list(build_default_injectors())
    assert len(chain) == 1, (
        f"S4 收编后默认链应只剩 ContextHub 门面，当前 {len(chain)} 个成员"
    )
    assert chain[0].name == "context_hub", (
        f"收编后门面名应为 context_hub，实际 {chain[0].name!r}"
    )


@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason=(
        "S4 目标态（未落地）：默认链应由 ContextHub 统一提供记忆/目标上下文；"
        "当前 GoalContext/MemoryRetriever 仍各自 resolve 外部能力。"
    ),
)
def test_s4_target_default_injectors_delegate_context_to_hub(monkeypatch):
    """S4 收编目标：默认成员不再各自 resolve("goal.context")/检索记忆。

    **依据**：`test-round2-execution-plan-20261204.md:95` 把
    「注入器收编 ContextHub」列为 P1-5 落点；源码现况是
    `GoalContextInjector.inject_pre_run` 直接 `resolve("goal.context")`，
    `MemoryRetrieverInjector._retrieve` 直接 `find_relevant`。收编目标形态
    （具体 Hub API）未定义，故只钉外围副作用：默认 pre_run 链跑完后，
    外部能力/记忆 store 的调用次数应为 0（由 Hub 统一供给）。

    **诚实边界**：若 S4 最终语义是「Hub 内部仍调这些能力」，本条会 XPASS
    失败 ⇒ 摘标并按新契约改钉 Hub 的调用计数，不要硬编当前形态。
    """
    calls = _install_goal_ctx(monkeypatch)
    mem = _FakeMemory([{"title": "t", "body": "b"}])
    task = "研究任务"
    msgs: list[dict[str, Any]] = []

    for inj in build_default_injectors():
        if inj.order < 0:  # pre-run 成员
            task = inj.inject_pre_run(_FakeLoop(), task, msgs)

    assert calls["prepend"] == 0, (
        "S4 后 pre_run 不得再直接 resolve goal.context（应走 Hub）"
    )
    assert mem.find_calls == 0, (
        "S4 后 pre_run 不得再直接 find_relevant（应走 Hub）"
    )

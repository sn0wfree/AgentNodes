"""统一引擎装配与流式入口（从 AgentLoop 拆出，W-split）。

AgentLoopEnginePathMixin：_build_engine / _build_engine_spec 构造 LoopEngine 及全部
adapter；run_stream / _run_via_skeleton 是「drain 到底」与流式两种消费方式。
"""
from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, Any, AsyncIterator, Callable

if TYPE_CHECKING:
    from agentnodes.kernel.agent.loop.result import LoopResult


class AgentLoopEnginePathMixin:
    """Host surface：由 AgentLoop 提供。"""

    session_id: Any
    _strategy: Any
    _effective_max_iterations: Any

    def _ensure_trace_context(self) -> None:
        """确保本次运行有 trace_id / session_id（ContextVar 兜底）。

        **为什么在入口而不是循环体**：原兜底在旧循环体（legacy，已于阶段 2
        批 3 退役）内部——统一引擎（``LoopEngine``）走不到，于是**生产主路径的
        日志与事件没有 request 级标识**（``event_store.py:167`` 注入时拿到
        None）。走 API 的路径由 ``session/service.py:601`` 先设了
        ``attempt_id``，所以此前没被发现；直接用 ``AgentLoop`` 的调用则缺失。

        U5.5 之后 ``run()``/``arun()`` 是唯一入口，兜底放这里两条路径都覆盖。
        与 legacy 的旧行为一致：**只在未设置时补**（不覆盖调用方已设的值——
        API 层设的 attempt_id 优先）。
        """
        from agentnodes.foundation.observability.trace import (
            _session_id,
            _trace_id,
        )

        if not _trace_id.get():
            _trace_id.set(uuid.uuid4().hex[:12])
        if self.session_id and not _session_id.get():
            _session_id.set(self.session_id)

    async def _run_via_skeleton(
        self,
        task: str,
        context: str | None,
        history: list[dict[str, Any]] | None,
        images: list[str] | None = None,
    ) -> LoopResult:
        """B3 阶段 1 影子路径：LoopEngine 消费 deciders 的状态机。

        handlers（LoopReasoner/LoopActor/LoopPrepare/LoopHooks/LoopFinalize）
        绑定 self，复用全部既有能力——引擎本体不知道预算怎么算、工具怎么执行。

        **U5.5**：装配逻辑已提取为 :meth:`_build_engine` /
        :meth:`_build_engine_spec`；本方法只是「drain 到底」的薄包装，
        与公开入口 :meth:`run_stream` 同源（一次运行两种消费方式）。
        """
        stream = (
            self._run_stream_skeleton(task, context, history, images)
            if images else self._run_stream_skeleton(task, context, history)
        )
        async for _event in stream:
            pass
        return self._skeleton_result()

    async def run_stream(
        self,
        task: str,
        *,
        context: str | None = None,
        history: list[dict[str, Any]] | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        """**统一引擎的唯一流式入口**（U5.5）。

        逐事件产出：``text_delta`` / ``thinking_*`` / 生命周期事件 /
        ``pause`` / ``error`` / ``done``（恰一次）。

        **为什么不接受 ``engine`` 参数**（有意非对称）：legacy 引擎没有流式
        入口——它的事件走 ``_emit`` 回调副作用，不进生成器。暴露
        ``engine="legacy"`` 只会拿到 error/done 的残缺流，是 API 陷阱。
        要 legacy 行为请用 ``arun(engine="legacy")``（U6 删除前仍可达）。

        **一次运行只能消费一次**：`AgentLoop` 实例持有 ``_strategy`` /
        ``_skeleton_ctx`` 等可变状态，同一实例重复 run 未定义。
        """
        async for ev in self._run_stream_skeleton(task, context, history):
            yield ev

    async def _run_stream_skeleton(
        self,
        task: str,
        context: str | None,
        history: list[dict[str, Any]] | None,
        images: list[str] | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        """装配引擎并驱动其 ``run_stream``（内部实现，公开入口的委托目标）。"""
        skeleton = self._build_engine()
        spec = (
            self._build_engine_spec(task, context, history, images)
            if images else self._build_engine_spec(task, context, history)
        )
        async for ev in skeleton.run_stream(spec):
            yield ev

    def _skeleton_result(self) -> LoopResult:
        """取最近一次引擎运行的结果（统一引擎路径的结果出口）。"""
        skeleton = getattr(self, "_skeleton", None)
        if skeleton is None:
            raise RuntimeError("no skeleton run yet")
        return skeleton._last_result

    def _build_engine(self) -> Any:
        """构造引擎及其全部 adapter（U5.5 从 ``_run_via_skeleton`` 提取）。

        handlers 绑定 self，复用全部既有能力——引擎本体不知道预算怎么算、
        工具怎么执行。
        """
        from agentnodes.kernel.agent.loop.engine import LoopEngine
        from agentnodes.kernel.agent.loop.engine_adapters import (
            LoopActor,
            LoopFinalize,
            LoopHooks,
            LoopIterationStart,
            LoopPrepare,
            LoopReasoner,
        )
        from agentnodes.kernel.agent.policy.modes import deciders_for

        strategy = self._strategy
        max_iter = self._effective_max_iterations()
        # U4：halt_check 由装配层注入（R-001：kernel 不 import interfaces/cli）。
        # 默认 None = 无外部终止源（运行时零变化）。
        deciders = deciders_for(
            strategy, self, max_iterations=max_iter,
            halt_check=getattr(self, "_halt_check", None),
        )
        # 引擎需要 strategy 槽位被绑定（deciders_for 已做），再补
        # skeleton 自身的 hooks。
        skeleton = LoopEngine(
            reasoner=LoopReasoner(self),
            actor=LoopActor(self),
            deciders=deciders,
            hooks=LoopHooks(self),
            finalize=LoopFinalize(self),
            prepare=LoopPrepare(self),
            # 批次 13 S3-a：wrap_up_nudge 原内联在 legacy 循环体，
            # 翻默认后丢失——收进引擎的 on_iteration_start 钩子。
            on_iteration_start=LoopIterationStart(self),
            # 统一引擎 U3：双通道流式——loop 侧事件桥进 run_stream
            event_source=lambda: self,
        )
        self._skeleton = skeleton  # _skeleton_result() 用它取 result
        return skeleton

    def _build_engine_spec(
        self,
        task: str,
        context: str | None,
        history: list[dict[str, Any]] | None,
        images: list[str] | None = None,
    ) -> Any:
        """构造一次运行的 spec（U5.5 从 ``_run_via_skeleton`` 提取）。"""
        from agentnodes.kernel.agent.loop.engine import LoopEngineSpec

        return LoopEngineSpec(
            task=task,
            context=context,
            history=history,
            images=images,
            max_iterations=self._effective_max_iterations(),
            session_id=self.session_id or "",
        )

    def _make_event_bridge(self) -> tuple[list[dict[str, Any]], Callable[[], None]]:
        """统一引擎 U3：事件桥——把 ``_emit`` 的事件同时压进一个列表。

        引擎 ``run_stream`` 经 ``event_source`` 拿到 ``(pending, detach)``：
        桥接期间 loop 侧所有 ``_emit``（text_delta / thinking_delta /
        llm_usage 等）**原回调照常执行**（chat SSE 不受影响），同时把
        ``(type, payload)`` 压进 pending；引擎在步骤间隙 drain 并 yield。
        detach 恢复原回调。零锁：单事件循环内生产（同步回调）与消费
        （引擎 await 点）交替。
        """
        pending: list[dict[str, Any]] = []
        original = self._on_event

        def _bridge(kind: str, payload: dict | None = None, *a: Any, **kw: Any) -> Any:
            pending.append({"type": kind, "payload": payload or {}})
            if original is not None:
                return original(kind, payload, *a, **kw)
            return None

        self._on_event = _bridge

        def _detach() -> None:
            self._on_event = original

        return pending, _detach

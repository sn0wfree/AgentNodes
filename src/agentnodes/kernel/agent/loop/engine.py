"""LoopEngine — 配置驱动的循环引擎（批次 11 · B3 阶段 1）。

状态机（llmwikify UnifiedAgentLoop 的 AgentNodes 形态）::

    PRECHECK → [REASON → DECIDE① → ACT → DECIDE② → OBSERVE] → FINALIZE

与 ``AgentLoop`` 的关系：**唯一执行引擎**。legacy 循环体已于阶段 2
批 3 退役（``_run_loop_core`` 删除），本模块是唯一实现；``engine="skeleton"`` 或
``AGENTNODES_SKELETON=1`` 显式启用。等价性由
``tests/test_loop_engine_equivalence.py`` 的双引擎对照测试钉住。

## 消费协议（全部沿用既有对象，无新抽象）

- **state**：鸭子类型——``iteration`` / ``messages`` / ``stop_reason``
  属性即可（AgentNodes 用 ``LoopContext``，llmwikify 用 ``UnifiedContext``，
  引擎不关心）。handlers 负责按需变异。
- **deciders**（批次 10）：三个闸位 ``precheck`` / ``after_reason`` /
  ``after_act``，各为 ``list[Decider]``，按序判定，首个非 ``PROCEED``
  按 ``Decision`` 分派（CONTINUE→下一轮 / STOP→finalize / EXIT→return）
- **handlers**：``StepHandler``——REASON/ACT 位（绑定 AgentLoop 即复用
  其 strategy steps，``bind_agent_loop`` 既有协议）
- **hooks**：``before_run / before_iteration / after_iteration /
  after_run / on_error``（duck-typed，全部可缺省）

## 与 legacy 的已知差异（阶段 1 有意收窄）

- **async-only**：``run_stream`` 是 async 迭代器；sync 桥在阶段 2
- **no-progress 交互**：触发 EXIT；``_check_no_progress`` 的用户询问
  收编在阶段 2（handlers 可注入覆盖）
- **steering inbox / injectors**：REASON handler 内部处理（绑定 loop
  即复用），引擎本体不感知
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from dataclasses import dataclass
from enum import Enum
from typing import Any, Callable

from agentnodes.kernel.agent._core_types import StepResult
from agentnodes.kernel.agent.loop.errors import AttemptTimeoutError
from agentnodes.kernel.agent.policy.deciders import Decision

logger = logging.getLogger(__name__)


# ── 缺口 A/B 裁决的模块级 helper（C901：保持 run_stream 薄）──────────


def _consume_breaker_flag(state: Any) -> bool:
    """读并清除 ``ctx.metadata["circuit_breaker_open"]``（缺口 A）。

    由 ``CircuitBreakerDecider``（判定输出，非副作用）置位；engine 的
    pre_act CONTINUE 分支据此注入 breaker 错误结果。
    """
    flag = bool(state.metadata.get("circuit_breaker_open"))
    if flag:
        state.metadata.pop("circuit_breaker_open", None)
    return flag


def _breaker_feedback(state: Any, result: Any, response: Any) -> None:
    """legacy 语义（core.py:1466-1472）：熔断开 → 把「本轮 tool_calls 被
    熔断跳过」以错误结果回灌给模型（模型必须知道，否则会在同一处反复
    尝试）。双线累积：state.messages（下一轮 REASON 从它构造 ctx——模型
    可见）+ result.messages（对外观察面，与 actor 的 append 惯例一致）。
    """
    from agentnodes.kernel.agent.runtime.tool_exec import guard_denied_payload

    for tc in getattr(response, "tool_calls", None) or []:
        _, msg = guard_denied_payload(
            tc, "circuit breaker open; tool call skipped",
        )
        state.messages.append(msg)
        result.messages.append(msg)


def _classify_attempt_timeout(state: Any, result: Any, exc: Any) -> None:
    """缺口 B：attempt 级超时的分类归位（整轮终止信号，非 "error"）。

    - ``finished_reason`` 已由抛出点写好（_check_attempt_timeout /
      LoopIterationStart 先经 ``handle_attempt_timeout`` 写 "timeout"，
      再抛 ATE）——**不得覆盖**；防御性补齐（skeleton 工具 seam 的
      check 是 finalize=False 不写，引擎兜底从异常本身补）。
    - ``error`` 文本 = ATE 消息（含 "attempt timed out after …"，既有
      断言契约——skeleton carrier 可能是孤儿 LoopResult，legacy 由
      handle_attempt_timeout 写，skeleton 从异常补齐，语义等价）。
    """
    state.stop_reason = "timeout"
    result.stop_reason = "timeout"
    if getattr(result, "finished_reason", "") != "timeout":
        result.finished_reason = "timeout"
    if not getattr(result, "error", None):
        result.error = str(exc)


def _apply_budget_finished(result: Any, reason: str | None) -> None:
    """预算类 stop 的 finished_reason 口径与 legacy 一致
    （loop.py:1059 → "budget"）；不做这层映射会落成 "max_iter"（for-else
    兜底），调用方分不清是跑满还是超支。decider_* 前缀 = 裁判本体崩溃
    （B2-①b），不是预算超支。"""
    if "budget" in (reason or "") and not (reason or "").startswith("decider_"):
        result.finished_reason = "budget"


def _handle_after_act_decision(
    state: Any, result: Any, decision: Any, reason: str | None,
) -> bool:
    """DECIDE② after_act 的 EXIT/STOP 收尾（原 run_stream 内联块，C901）。

    返回 True = 应 break 结束循环（EXIT/STOP）；PROCEED/CONTINUE → False。
    EXIT 不覆盖 finished_reason（批次 12 S1）：approval gate 已写好精确
    语义（user_rejected / approval_timeout_rejected）；无 gate 时才落
    通用的 "exit"。审批闸已发过三件套——置 ``_ending_emitted`` 让
    LoopFinalize 跳过三件套但仍跑 finalization + trace close（U1）。
    """
    if decision is Decision.EXIT:
        if getattr(result, "finished_reason", "stop") == "stop":
            result.finished_reason = "exit"
        result.stop_reason = reason
        try:
            state._ending_emitted = True
        except Exception:  # noqa: BLE001 — 冻结对象则让 Finalize 自己发
            pass
        # 改 break 而非 return（U1）：旧实现提前 return 绕过
        # LoopFinalize —— trace 不关、trace_path=None、无 done。
        return True
    if decision is Decision.STOP:
        state.stop_reason = reason or "after_act"
        result.stop_reason = state.stop_reason
        return True
    return False


def _finalize_text_stop(
    state: Any, result: Any, reason: str | None, response: Any,
) -> None:
    """after_reason STOP 的文本终答收尾（原 run_stream 内联块，C901）。"""
    state.stop_reason = reason or "final"
    result.stop_reason = state.stop_reason
    _apply_budget_finished(result, reason)
    # 历史：legacy 在文本终答前也发 after_iteration（旧 _run_loop_core:1097）；
    # 批次 13 S3-a 实测引擎缺这一次（legacy 3 次 vs skeleton 2 次）——已补齐。
    # （after_iteration 由调用方 fire——保持原顺序。）
    if hasattr(result, "answer"):
        result.answer = getattr(response, "content", "") or ""
    result.final_content = getattr(response, "content", "") or ""


def _record_hashes_to_deciders(
    deciders: Any, state: Any, tool_hashes: list,
) -> None:
    """NoProgressDecider 的窗口需要本轮 tool hashes 入窗后才能判
    （批次 11 修）：逐个防护（B2-①b）——喂窗失败只降级 no-progress
    保护（窗口缺 hash，可观测），不阻断循环。"""
    for decider in deciders:
        record_fn = getattr(decider, "record", None)
        if record_fn is None:
            continue
        for h in tool_hashes:
            try:
                record_fn(state, h)
            except Exception as exc:  # noqa: BLE001  decider 记录 hash 失败只 warning：记录是旁路，不影响本轮决策结果
                logger.warning(
                    "decider %s record failed: %s",
                    getattr(decider, "name", type(decider).__name__),
                    exc,
                )


# ── 循环控制指令（C901：run_stream 拆段用）──────────────────────────


class _Directive(str, Enum):
    """一轮迭代的收尾意图——承载原 ``for`` 循环的 break / continue 语义。

    - ``PROCEED``：本段无收尾指令（REASON 段 = 进 ACT 段）
    - ``CONTINUE``：本轮到此为止，**下一轮**继续（不吃掉 for...else 兜底）
    - ``BREAK``：**结束循环**（吃掉 for...else 兜底 ⇒ 不落 "max_iter"）
    """

    PROCEED = "proceed"
    CONTINUE = "continue"
    BREAK = "break"


@dataclass
class _IterationCtx:
    """一轮迭代的可变上下文（跨 helper 传递 REASON 产物与收尾指令）。

    - ``iteration``：轮次序号
    - ``response``：REASON 段的模型响应（交棒给 ACT 段）
    - ``directive``：收尾意图（见 :class:``_Directive``）
    """

    iteration: int
    response: Any = None
    directive: _Directive = _Directive.PROCEED


# ── Run spec ─────────────────────────────────────────────────────────


@dataclass
class LoopEngineSpec:
    """一次引擎运行的输入（B3 阶段 2 由 LoopSpec 取代/收拢）。"""

    task: str
    context: str | None = None
    history: list[dict[str, Any]] | None = None
    max_iterations: int = 8
    session_id: str = ""
    images: list[str] | None = None


# ── 引擎 ─────────────────────────────────────────────────────────────


class LoopEngine:
    """配置驱动的循环引擎——**只做控制流，不做策略**。

    REASON/ACT 是注入的 handler；停止判定是注入的 deciders；
    生命周期事件是注入的 hooks。引擎不知道预算怎么算、工具怎么执行、
    goal 怎么注入——那些全在 handler/decider/hook 里。
    """

    def __init__(
        self,
        *,
        reasoner: Any,
        actor: Any,
        deciders: dict[str, list[Any]],
        hooks: Any | None = None,
        finalize: Callable[[Any, Any], Any] | None = None,
        prepare: Callable[[LoopEngineSpec], tuple[Any, Any]] | None = None,
        on_iteration_start: Callable[[Any, int], None] | None = None,
        event_source: Callable[[Any], tuple[Any, Any]] | None = None,
    ) -> None:
        """
        :param reasoner: ``StepHandler``——REASON 位（compaction + LLM 调用）；
            ``handle(spec, state)``，产出 = response（None = 终止信号）
        :param actor: ``StepHandler``——ACT 位（工具执行）；
            ``handle(response, state)``
        :param deciders: ``{闸位: [Decider]}``，闸位 = precheck /
            after_reason / after_act；按序判定，首个非 PROCEED 生效
        :param hooks: ``before_run/before_iteration/after_iteration/
            after_run/on_error``（duck-typed，全部可缺省）
        :param finalize: 终局处理 ``(state, result)``——metrics/git/trace
        :param prepare: 运行准备，收 spec，返回 ``(state, result)``。
            **必须注入**——装配漏了 prepare 会**立刻失败**（见
            :meth:`_prepare_state`）；旧的「引擎自建空 state + 空 result」
            兜底分支已退役（阶段 2 · S9c）。
        :param on_iteration_start: 每轮开头动作（wrap-up nudge 等）
        :param event_source: 可选 ``() -> loop``——统一引擎 U3 的
            **双通道流式**：run_stream 开始时经它取 loop，把 loop 侧
            ``_emit`` 的事件（text_delta / thinking_delta 等）压进本
            生成器的 pending 队列，步骤间隙 drain 并 yield。None = 不
            转发（旧行为）。适配见 ``AgentLoop._make_event_bridge``。
        """
        self._reasoner = reasoner
        self._actor = actor
        self._deciders = deciders
        self._hooks = hooks
        self._finalize = finalize
        self._prepare = prepare
        self._on_iteration_start = on_iteration_start
        self._event_source = event_source
        self._last_result: Any = None

    # ── 双通道流式（U3）：loop 侧事件 → run_stream ─────────────────

    def _attach_event_source(self, state: Any) -> None:
        """调 event_source(loop) 拿 pending 队列，挂到 state 上。

        ``event_source(loop) -> (pending: list[dict], detach: callable)``
        ——适配器把 loop 的 ``_on_event`` 临时包一层（原回调照常执行），
        事件同时压进 pending；run_stream 在步骤间隙 drain 并 yield。
        纯内存、无锁：单事件循环内生产（步骤内同步回调）与消费
        （步骤间 await 点）交替，无并发写。
        """
        if self._event_source is None:
            return
        try:
            loop = self._event_source()  # 零参：适配器闭包持有 loop
            pending, detach = loop._make_event_bridge()
            state._event_pending = pending
            state._event_detach = detach
        except Exception:  # noqa: BLE001 — 事件桥 attach 失败只 debug：事件转发是增强，失败不阻断主循环
            logger.debug("event_source attach failed", exc_info=True)

    def _detach_event_source(self, state: Any) -> None:
        detach = getattr(state, "_event_detach", None)
        if detach is not None:
            try:
                detach()
            except Exception:  # noqa: BLE001  事件桥 detach 失败只 debug：清理失败不影响已完成的运行结果
                logger.debug("event_source detach failed", exc_info=True)
            state._event_detach = None

    def _drain_pending(self, state: Any) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        pending = getattr(state, "_event_pending", None)
        if pending:
            out.extend(list(pending))
            pending.clear()
        # pause 事件（引擎侧产生，U3 事件桥的同形扩展）
        pauses = getattr(self, "_pause_events", None)
        if pauses:
            out.extend(list(pauses))
            pauses.clear()
        return out

    # ── 闸位判定 ─────────────────────────────────────────────────────

    async def _run_gate(
        self,
        gate: str,
        state: Any,
        payload: Any = None,
    ) -> tuple[Decision, str | None]:
        """按序跑一个闸位的 deciders，首个非 PROCEED 生效。

        **挂起处理（H1）**：decider 调 ``ctx.pause(...)`` 只是**创建挂起点**
        （不阻塞，见 pause.py 的 attach_pause）——本方法在闸位跑完后检查
        ``state._pause_handle``，有则 yield pause 事件 → await 恢复 →
        把恢复值写进 ``ctx.resume_value`` → **重跑该闸位**（decider 读到
        resume_value 决定后续）。恢复值因此进循环，且**不重放**闸位之前的
        副作用（不变量 1：挂起点在闸位判定处，继续而非回退）。
        """
        decision, reason = await self._run_gate_once(gate, state, payload)
        handle = getattr(state, "_pause_handle", None)
        if handle is None:
            return decision, reason

        # 1. 消费挂起点（单次挂起：重跑时工厂会因 resume_value 非空而返回 None）
        try:
            state._pause_handle = None
        except Exception:  # noqa: BLE001  清空 pause handle 失败静默：暂停状态复位失败不应让闸位抛错
            pass

        # 2. 通知外部（事件总线 + run_stream 事件）
        ev = {
            "type": "pause",
            "reason": getattr(handle, "reason", ""),
            "payload": getattr(handle, "payload", {}) or {},
        }
        self._emit_pause(ev)
        # 挂起点在 await 期间保持可见（外部观察者据此 resume）——
        # 与 ``_pause_handle``（一次性消费）区分。
        try:
            state._pause_active = handle
        except Exception:  # noqa: BLE001  置 pause handle 失败静默：暂停上下文是可选状态，失败不阻断闸位
            pass

        # 3. await 恢复（async 等待，不阻塞事件循环）
        value = await self._await_resume(handle)
        try:
            state._pause_active = None
        except Exception:  # noqa: BLE001  清 pause 激活标记失败静默：状态复位失败不影响闸位判定
            pass
        try:
            state.resume_value = value
        except Exception:  # noqa: BLE001  写 resume_value 失败静默：恢复值是旁路载荷，缺失时按默认恢复
            pass

        # 4. 重跑该闸位——decider 读到 ctx.resume_value 决定后续
        return await self._run_gate_once(gate, state, payload)

    async def _run_gate_once(
        self,
        gate: str,
        state: Any,
        payload: Any = None,
    ) -> tuple[Decision, str | None]:
        """跑一遍闸位的 deciders，首个非 PROCEED 生效。

        **逐个隔离（B2-①b）**：decider 本体抛异常不再穿透引擎级兜底
        （旧行为：整轮 error 出口、归因只剩 "error"），按
        ``crash_policy`` 合成保守裁决——守护型 STOP / 放行型 PROCEED
        （放行由 TextFinal 终答 / max_iter 兜底，有界）。崩溃经
        ``_emit_decider_error`` 落 trace + 事件总线。
        """
        for decider in self._deciders.get(gate, ()):
            try:
                r = decider.handle(payload, state)
                if not isinstance(r, StepResult):
                    r = await r
            except Exception as exc:  # noqa: BLE001 — 单个 decider 抛异常只 warning 并继续下一个：逐 decider 隔离，坏决策器不能停掉闸位
                dname = getattr(decider, "name", type(decider).__name__)
                logger.warning("decider %s crashed at gate %s: %s", dname, gate, exc)
                self._emit_decider_error(gate, decider, exc)
                policy = getattr(decider, "crash_policy", Decision.STOP)
                r = StepResult.ok((policy, f"decider_{dname}"))
            decision, reason = r.output
            if decision is not Decision.PROCEED:
                logger.debug("gate %s: %s (%s)", gate, decision, reason)
                return decision, reason
        return Decision.PROCEED, None

    def _emit_decider_error(self, gate: str, decider: Any, exc: Exception) -> None:
        """decider 崩溃可观测：trace + 事件总线（与 _emit_pause 同款取 loop）。"""
        loop = None
        if self._event_source is not None:
            try:
                loop = self._event_source()
            except Exception:  # noqa: BLE001  取事件源失败则 loop=None：本轮不发 decider 错误事件，不向上抛
                loop = None
        if loop is None:
            return
        try:
            loop._trace_and_emit("decider_error", {
                "decider": getattr(decider, "name", type(decider).__name__),
                "gate": gate,
                "error": str(exc),
            })
        except Exception:  # noqa: BLE001 — decider_error 事件发射失败只 debug：可观测性失败不阻断闸位
            logger.debug("decider_error emit failed", exc_info=True)

    async def _await_resume(self, handle: Any) -> Any:
        """await 挂起恢复（不阻塞事件循环）。

        ``PauseHandle.wait`` 是同步阻塞（threading.Event）——放线程里跑，
        主事件循环继续处理其它请求（这正是「循环级 HITL」的意义：
        挂起期间 agent 仍能响应别的请求）。
        """
        import asyncio as _aio

        timeout = getattr(handle, "timeout_s", None)
        try:
            return await _aio.to_thread(handle.wait, timeout)
        except Exception:  # noqa: BLE001 — 暂停恢复等待失败记 debug 返回 None：等待失败按取消处理，不抛进引擎
            logger.debug("pause resume failed", exc_info=True)
            return None

    def _emit_pause(self, ev: dict[str, Any]) -> None:
        """把 pause 事件发到 loop 事件总线（外部可观察挂起态）。

        同时压进 pending 队列——``run_stream`` 的 drain 点会 yield 它
        （U3 的事件桥形状：引擎侧事件 → 生成器输出）。
        """
        loop = None
        if self._event_source is not None:
            try:
                loop = self._event_source()
            except Exception:  # noqa: BLE001  取事件源失败则 loop=None：暂停事件不强发，闸位继续
                loop = None
        if loop is not None:
            try:
                loop._emit("agent_paused", dict(ev))
            except Exception:  # noqa: BLE001  agent_paused 事件发射失败只 debug：暂停已生效，事件是旁路通知
                logger.debug("pause event emit failed", exc_info=True)
        # 引擎侧 pending（由 _drain_pending 消费 → run_stream yield）
        pending = getattr(self, "_pause_events", None)
        if pending is None:
            pending = []
            self._pause_events = pending
        pending.append(dict(ev))

    # ── hooks 转发 ───────────────────────────────────────────────────

    async def _fire(self, name: str, *args: Any) -> None:
        fn = getattr(self._hooks, name, None) if self._hooks else None
        if fn is not None:
            await fn(*args)

    # ── 状态机 ───────────────────────────────────────────────────────

    # 迭代分段（C901：run_stream 拆段）：一轮 = REASON 段 + ACT 段

    async def _iter_reason_phase(
        self,
        state: Any,
        result: Any,
        spec: LoopEngineSpec,
        ctx: _IterationCtx,
    ) -> AsyncIterator[dict[str, Any]]:
        """REASON 段：轮次开头 → PRECHECK → REASON → DECIDE① → pre_act 闸。

        只产出事件 dict（由 ``run_stream`` 原样转交消费方）；收尾意图写
        ``ctx.directive``：PROCEED = 进 ACT 段 / CONTINUE = 下一轮 /
        BREAK = 结束循环。

        **break / continue 语义**：原实现里两处 ``continue``（after_reason
        CONTINUE、pre_act CONTINUE）与循环末尾落空都表示「下一轮」；所有
        ``break``（各闸 STOP、步骤失败、EXIT）都表示「结束循环」⇒
        ``for...else`` 的 max_iter 兜底被吃掉。改写后由 ``ctx.directive``
        逐条对应，**归属不变**。
        """
        iteration = ctx.iteration
        state.iteration = iteration
        result.iterations = iteration
        if self._on_iteration_start is not None:
            self._on_iteration_start(state, iteration)
        await self._fire("before_iteration", state, iteration)

        # ── PRECHECK（上限/预算/熔断等进入 ACT 前的闸）──
        decision, reason = await self._run_gate("precheck", state)
        for ev in self._drain_pending(state):
            yield ev
        if decision is Decision.STOP:
            state.stop_reason = reason or "precheck"
            result.stop_reason = state.stop_reason
            # legacy 口径映射（C901：抽模块级）
            _apply_budget_finished(result, reason)
            ctx.directive = _Directive.BREAK
            return
        # precheck 无 EXIT：8 个默认 decider 中只有 NoProgressDecider
        #（after_act）返回 EXIT（deciders.py AST 实测 2026-11-11）。
        # 旧分支（L176-181）不可达，统一批 U1 删除——若未来某 decider
        # 需要 precheck EXIT，必须同步恢复本分支并走 FINALIZE 漏斗。

        # ── REASON（compaction + inbox + LLM 调用）──
        r = await self._maybe_handle(self._reasoner, spec, state)
        for ev in self._drain_pending(state):
            yield ev
        if not r.success:
            result.error = r.error
            prior_reason = getattr(state, "stop_reason", None)
            if prior_reason == "context_overflow":
                # Compaction safety net: preserve attribution through result/done.
                result.stop_reason = "context_overflow"
            else:
                state.stop_reason = "error"
            await self._fire("on_error", state, r.error)
            yield {"type": "error", "message": r.error}
            ctx.directive = _Directive.BREAK
            return
        response = r.output
        ctx.response = response

        # ── DECIDE① after_reason ──
        decision, reason = await self._run_gate(
            "after_reason", state, payload=response
        )
        if decision is Decision.STOP:
            _finalize_text_stop(state, result, reason, response)
            await self._fire("after_iteration", state, iteration)
            ctx.directive = _Directive.BREAK
            return
        if decision is Decision.CONTINUE:
            await self._fire("after_iteration", state, iteration)
            ctx.directive = _Directive.CONTINUE
            return

        # ── pre_act 闸（熔断——工具执行**前**）────────────────
        # 缺口 A 裁决（2026-12-03，改实现）：CircuitBreakerDecider
        # 从 precheck 迁到本闸位（precheck 只处理 STOP，CONTINUE
        # 被忽略 → 熔断打开仍执行工具；legacy core.py:1466-1472
        # 的语义在 skeleton 上丢失）。注入逻辑在模块级
        # ``_breaker_feedback``（C901：保持 run_stream 薄）。
        decision, reason = await self._run_gate(
            "pre_act", state, payload=response
        )
        if decision is Decision.CONTINUE:
            if _consume_breaker_flag(state):
                _breaker_feedback(state, result, response)
            await self._fire("after_iteration", state, iteration)
            ctx.directive = _Directive.CONTINUE
            return
        if decision is Decision.STOP:
            state.stop_reason = reason or "pre_act"
            result.stop_reason = state.stop_reason
            ctx.directive = _Directive.BREAK
            return
        # 其余（PROCEED / EXIT）→ 落 ACT 段（与原实现一致：pre_act
        # 只有 CONTINUE / STOP 两个分派，EXIT 不在闸位契约内）。

    async def _iter_act_phase(
        self,
        state: Any,
        result: Any,
        ctx: _IterationCtx,
    ) -> AsyncIterator[dict[str, Any]]:
        """ACT 段：ACT（工具执行）→ DECIDE② after_act → OBSERVE。

        只产出事件 dict；收尾意图写 ``ctx.directive``：CONTINUE = 下一轮
        / BREAK = 结束循环（**不吃** for...else 的 max_iter 兜底）。
        """
        iteration = ctx.iteration
        response = ctx.response

        # ── ACT（工具执行）──
        r = await self._maybe_handle(self._actor, response, state)
        if not r.success:
            result.error = r.error
            state.stop_reason = "error"
            await self._fire("on_error", state, r.error)
            yield {"type": "error", "message": r.error}
            ctx.directive = _Directive.BREAK
            return

        # ── DECIDE② after_act（抽出：C901）─────────────────
        tool_hashes = (r.output or {}).get("tool_hashes") or []
        _record_hashes_to_deciders(
            self._deciders.get("after_act", ()), state, tool_hashes,
        )
        decision, reason = await self._run_gate(
            "after_act", state, payload=r.output
        )
        for ev in self._drain_pending(state):
            yield ev
        stop = _handle_after_act_decision(state, result, decision, reason)
        if stop:
            ctx.directive = _Directive.BREAK
            return

        # ── OBSERVE（下一轮）──
        await self._fire("after_iteration", state, iteration)
        # 统一引擎 U4 / D2：第四闸 after_observe——**空位预留**，
        # 默认零 decider（_run_gate 遇空列表直接 PROCEED，运行时
        # 零变化）。恢复 llmwikify 原版检查点，判定搬迁留给后续
        # 独立语义批（搬迁会改变判定时点 = 行为变更）。
        decision, reason = await self._run_gate("after_observe", state)
        if decision is not Decision.PROCEED:
            state.stop_reason = reason or "after_observe"
            result.stop_reason = state.stop_reason
            if decision is Decision.EXIT:
                if getattr(result, "finished_reason", "stop") == "stop":
                    result.finished_reason = "exit"
            ctx.directive = _Directive.BREAK
            return
        # 落空 = 本轮走完 → 下一轮（与原实现的 for 末尾落空一致）。
        ctx.directive = _Directive.CONTINUE

    async def _iter_iteration(
        self,
        state: Any,
        result: Any,
        spec: LoopEngineSpec,
        ctx: _IterationCtx,
    ) -> AsyncIterator[dict[str, Any]]:
        """一轮迭代 = REASON 段 → ACT 段（只产出事件 dict）。

        REASON 段若已给出收尾指令（CONTINUE / BREAK），ACT 段不执行——
        与原实现里 ``continue`` / ``break`` 直接跳过剩余步骤一致。
        """
        async for ev in self._iter_reason_phase(state, result, spec, ctx):
            yield ev
        if ctx.directive is not _Directive.PROCEED:
            return
        async for ev in self._iter_act_phase(state, result, ctx):
            yield ev

    async def run_stream(
        self, spec: LoopEngineSpec
    ) -> AsyncIterator[dict[str, Any]]:
        state, result = self._prepare_state(spec)
        self._attach_event_source(state)
        await self._fire("before_run", state)

        cancelled: asyncio.CancelledError | None = None
        fatal: BaseException | None = None
        try:
            try:
                for iteration in range(1, max(1, spec.max_iterations) + 1):
                    ctx = _IterationCtx(iteration=iteration)
                    async for ev in self._iter_iteration(state, result, spec, ctx):
                        yield ev
                    if ctx.directive is _Directive.BREAK:
                        break

                else:
                    # for 耗尽 = 上限（PRECHECK 每轮先判，这里兜底）
                    # legacy 口径：finished_reason="max_iter"（LoopResult 的枚举值）
                    state.stop_reason = state.stop_reason or "max_iterations"
                    result.stop_reason = result.stop_reason or state.stop_reason
                    result.finished_reason = "max_iter"

            except AttemptTimeoutError as exc:
                # 缺口 B 裁决（2026-12-03，改实现）：attempt 级超时是**整轮
                # 终止信号**，不是"error"。分类归位在模块级
                # ``_classify_attempt_timeout``（C901：保持 run_stream 薄）。
                _classify_attempt_timeout(state, result, exc)

            except asyncio.CancelledError as exc:
                # P1-06：取消（BaseException）此前跳过 FINALIZE / after_run / done。
                # 记下取消，走统一收尾后再原样重抛（不吞取消）。
                cancelled = exc
                state.stop_reason = state.stop_reason or "cancelled"
                result.stop_reason = result.stop_reason or state.stop_reason
                if not getattr(result, "error", None):
                    result.error = "cancelled"
                logger.info("skeleton run cancelled")

            except Exception as exc:  # noqa: BLE001 — 引擎级兜底：任意异常落成 result.error 与 stop_reason=error 并发 error 事件，不向调用方抛
                result.error = str(exc)
                state.stop_reason = "error"
                logger.exception("skeleton run failed")
                await self._fire("on_error", state, exc)
                yield {"type": "error", "message": str(exc)}
        except BaseException as exc:  # noqa: BLE001 — 必须接住 GeneratorExit/KeyboardInterrupt 才能保证收尾；收尾后原样重抛
            # GeneratorExit（消费方提前 aclose）/ KeyboardInterrupt 等：
            # 只做收尾，不再 yield（在 finally 里 yield 会触发 RuntimeError）。
            fatal = exc
            state.stop_reason = state.stop_reason or "cancelled"
            result.stop_reason = result.stop_reason or state.stop_reason

        # ── FINALIZE（幂等；取消/异常/GeneratorExit 都必经）──
        try:
            events = await self._finalize_run(state, result)
        finally:
            self._detach_event_source(state)
        if fatal is None:
            for ev in events:
                yield ev
        if cancelled is not None:
            raise cancelled
        if fatal is not None:
            raise fatal

    async def _finalize_run(self, state: Any, result: Any) -> list[dict[str, Any]]:
        """收尾（幂等）：drain → finalize → drain → 记结果 → after_run → done 事件。

        P1-06：从 run_stream 抽出，正常/取消/异常/GeneratorExit 路径共用同一收尾；
        返回待产出事件（不在 finally 里 yield，避免 aclose 时 RuntimeError）。
        """
        events: list[dict[str, Any]] = []
        events.extend(self._drain_pending(state))
        if self._finalize is not None:
            rv = self._finalize(state, result)
            if hasattr(rv, "__await__"):
                await rv
        events.extend(self._drain_pending(state))
        self._last_result = result

        self._detach_event_source(state)
        await self._fire("after_run", state, result)
        events.append({
            "type": "done",
            "content": getattr(result, "answer", "") or getattr(result, "final_content", "") or "",
            "stop_reason": state.stop_reason or "completed",
            "error": result.error,
            "iterations": state.iteration,
        })
        return events

    # ── 内部 ─────────────────────────────────────────────────────────

    @staticmethod
    async def _maybe_handle(handler: Any, inp: Any, state: Any) -> StepResult:
        r = handler.handle(inp, state)
        if isinstance(r, StepResult):
            return r
        return await r

    def _prepare_state(
        self, spec: LoopEngineSpec
    ) -> tuple[Any, Any]:
        """运行准备：返回 ``(state, result)``。

        **prepare 必须注入**（阶段 2 · S9c）：旧的兜底分支（没注入就由引擎
        自建空 state + 空 result）**全仓无任何调用者**——生产唯一构造点
        ``core.py:1248`` 恒注入 ``prepare=LoopPrepare(self)``，全部测试
        构造点同样注入。

        该兜底是「装配漏注入时静默返回空结果」，恰好**掩盖真正的装配 bug**；
        现在改为**快速失败**。

        **为什么仍留作可选关键字参数**：部分测试只测闸位
        （``_run_gate_once``），从不驱动引擎循环——它们不需要 prepare。
        """
        if self._prepare is None:
            raise RuntimeError(
                "LoopEngine 需要 prepare：装配漏注入准备处理器"
                "（引擎不再自建空 state/result 兜底）"
            )
        return self._prepare(spec)


__all__ = ["LoopEngine", "LoopEngineSpec"]

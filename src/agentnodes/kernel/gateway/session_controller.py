"""SessionController（阶段 1a 最小版）—— 准入 + 签发身份 + 驱动引擎。

P-4 身份：turn_id = {session_id}#{n}（per-session 单调）；
run_id = {turn_id}:r0（turn:run=1:N，1a 每 turn 一次运行）。

生命周期事件：turn.admitted → run.started → [节点事件] → run.settled。
失败路径：异常捕获后 run.settled{ok:False} + run.failed 事件——引擎崩溃
不打断控制器，队列里下一个 turn 照常。

驱动方式：run_pending() 清空 EntryPoint 所有 mailbox（E1 由测试/脚本驱动；
A2 换成后台消费者常驻）。
"""
from __future__ import annotations

import logging
from contextvars import ContextVar
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Callable

from agentnodes.kernel.gateway.session_lease import SessionExecutionLease
from agentnodes.kernel.orchestration import EntryPoint, WorkRequest

if TYPE_CHECKING:
    # **懒加载**（启动瓶颈）：runtimes 包在 import 期会拉起 graph_engine →
    # langgraph（~0.85s，占 `import interfaces.api.app` 的 70%）。
    # 只做注解用 ⇒ 放 TYPE_CHECKING；运行时在真正要用到的函数内导入。
    from agentnodes.kernel.runtimes.graph_engine import GraphEngine

logger = logging.getLogger(__name__)

EventSink = Callable[[str, dict], None]
_event_correlation: ContextVar[str | None] = ContextVar(
    "gateway_event_correlation", default=None,
)


def _fence_domain(session_key: str) -> str:
    """R3：fence 域 = 物理 session id（剥掉 chat:/automation: 等 kind 前缀）。

    chat:{X} 与 automation:{X} 必须落到同一个串行域——session=串行域，
    turn 不分类型同一条队。study 侧（scheduler）直接持物理 id，与此对齐。

    第四轮 C6：实现收 ``orchestration.session_keys.physical_session_id``
    单点（同约定曾以三种拼法散在 controller / entry_point / gateway）。
    """
    from agentnodes.kernel.orchestration.session_keys import physical_session_id

    return physical_session_id(session_key)


def _attach_images(messages: list[dict], images: object) -> list[dict]:
    """M3-D：把本轮图片挂到当前用户消息上（OpenAI 兼容多模态 content 数组）。

    图片不转成字符串、不进上下文前缀——只替换末条 user 消息的 content。
    """
    if not images:
        return messages
    if not isinstance(images, list) or not all(
        isinstance(image, str) for image in images
    ):
        raise ValueError("images must be a list of data URLs")
    from agentnodes.foundation.llm.vision import image_message_content

    messages[-1] = {
        **messages[-1],
        "content": image_message_content(messages[-1]["content"], images),
    }
    return messages


def _assert_image_capability(
    messages: list[dict], has_images: bool, config: Any,
) -> None:
    """M3-D：执行时二次防线——模型必须**确认**支持视觉（fail-closed）。

    当前轮带图，或历史里含图（多模态 content），都要过这一关；不支持
    → 明确失败（run.failed 可观察），不把图片当纯文本送出。
    """
    from agentnodes.foundation.utils.token_utils import content_text_and_image_count

    if not has_images and not any(
        content_text_and_image_count(message.get("content"))[1]
        for message in messages
    ):
        return
    from agentnodes.foundation.llm.model_catalog import get_default_catalog
    from agentnodes.foundation.llm.vision import model_supports_images

    if not model_supports_images(config, get_default_catalog()):
        raise ValueError("selected model does not have confirmed image support")


def _restrict_plan_tools(request: Any, allowed: list[str] | None) -> list[str] | None:
    """M2-A / G9：plan 模式请求级禁 shell（保持 _execute 复杂度不超标）。

    gateway 注册表是进程级单例（无 per-request 视图），evaluator 的 ASK
    兜底不足以构成纵深防御。layer 纪律：kernel 不得 import apps 的 policy，
    复用 kernel 本地只读集合（loop_events._PLAN_READONLY_TOOLS）。
    """
    if str(request.payload.get("mode") or "") != "plan":
        return allowed
    from agentnodes.kernel.session.loop_events import _PLAN_READONLY_TOOLS

    if allowed is None:
        return list(_PLAN_READONLY_TOOLS)
    return [name for name in allowed if name in _PLAN_READONLY_TOOLS]


@dataclass(frozen=True)
class RunResult:
    turn_id: str
    run_id: str
    ok: bool
    answer: str = ""
    error: str | None = None


class SessionController:
    def __init__(
        self,
        entry_point: EntryPoint,
        *,
        client: Any,
        system: str | None = None,
        sink: EventSink | None = None,
        engine_factory: Callable[[], GraphEngine] | None = None,
        registry: Any | None = None,
        stream: bool = False,
        # **W4**：None → 1（原默认）。singleton 装配生产 Gateway 时显式传
        # ``LLMConfig.max_iterations``（build=50）；per-turn 覆盖见 _execute。
        max_iterations: int | None = None,
        role: str = "chat",
        workspace: Any | None = None,
        extra_context: dict[str, Any] | None = None,
        context_hub: Any | None = None,
        context_policy: Any | None = None,
        permission_evaluator: Any | None = None,
        permission_gateway: Any | None = None,
        rule_observer_for_session: Callable[[str], Any] | None = None,
        compact_config: Any | None = None,
        fence: Any | None = None,
        cancel_registry: Any | None = None,
        ticket_sink: Any | None = None,
        capacity: Any | None = None,
        task_signature: str = "",
        # 顺序④-B2（裁决 2）：会话执行互斥 lease。None = 自建独立实例
        # （直构测试路径）；生产由 Gateway 注入同一实例——GoalWorkflow
        # （B3）经同一实例与 chat 互斥。语义见
        # docs/design/goal-gateway-session-lease-design-20261118.md。
        lease: Any | None = None,
    ) -> None:
        self._ep = entry_point
        self._client = client
        self._system = system  # 显式 system：跳过装配核（等价于 override）
        self._sink = sink or (lambda kind, data: None)
        self._engine_factory = engine_factory  # None = 默认图（react 或 llm）
        self._registry = registry
        self._stream = stream
        self._max_iterations = 1 if max_iterations is None else int(max_iterations)
        # B1-a/b：与 AgentLoop 路径共享的装配输入（同一渲染核、同一上下文源）
        self._role = role
        self._workspace = workspace
        self._extra_context = extra_context
        self._context_hub = context_hub
        # B5 W2：仲裁策略（None = 不保护的默认策略；只在有预算时生效）。
        self._context_policy = context_policy
        # B1-d：权限闸门（evaluator 规则 + gateway ASK 审批）。不注入 =
        # 无权限检查（测试/脚本路径）。生产 chat 必须注入，否则工具裸跑。
        self._permission_evaluator = permission_evaluator
        self._permission_gateway = permission_gateway
        self._rule_observer_for_session = rule_observer_for_session
        # B1-c：mid-loop 压缩配置（None = 不压缩）。压缩器在构造引擎时
        # 按当前 session 生成，复用 core/agent/compaction_runtime 的同一
        # 实现（与 AgentLoop 路径语义一致）。
        self._compact_config = compact_config
        # R1：写栅栏（INV-4/INV-5）。None = 不设防（直构测试路径，与
        # permission_gateway 同型先例）；生产由 Gateway 注入唯一实例。
        self._fence = fence
        # B1：活跃 run 的 CancelScope 注册表（session_id -> CancelScope）。
        # None = 不注册（不可取消，测试/脚本路径）。生产由 Gateway 注入。
        self._cancel_registry = cancel_registry
        # 阶段一（施工方案 §2.6）：Ticket/Assignment 持久化钩子。None = 不启用
        # （测试/脚本路径，与 fence / permission_gateway 同型先例）。
        # **注入而非 import**：kernel 不得 import apps（H1/ADR-000）。业务侧
        # （apps/study）实现并注册一个 ``ticket_sink``，控制器只在准入路径
        # **追加** upsert，不改原有 turn 流程。
        self._ticket_sink = ticket_sink
        # 阶段二（施工方案 §3.4）：容量组闸。None = 不限流（测试/脚本路径，
        # 与 fence / permission_gateway 同型先例）。**注入而非 import**：
        # kernel 不得 import apps；装配根（L1）解析后注入同一个实例。
        self._capacity = capacity
        # 阶段三：装配期 RSI 解析用的任务签名。空 = 未启用（默认路径，
        # 所有 harness 解析点零行为变化）。生产由装配根按 role/toolset
        # 计算后注入；测试路径留空。
        self._task_signature = task_signature
        # B2：会话执行互斥（goal 持有 → chat 工单留 mailbox 本轮不领）。
        self._lease = lease if lease is not None else SessionExecutionLease()
        self._current_session_id: str = ""  # per-turn, set by _execute
        self._current_session_key: str = ""
        # **W4**：per-turn 迭代上限覆盖（payload["max_iterations"]，/send 的
        # plan 模式传 1）。None = 用构造值 self._max_iterations。
        self._turn_max_iterations: int | None = None
        self._turn_model: str | None = None
        self._turn_system_prompt: str | None = None
        self._turn_role: str | None = None
        self._turn_allowed_tools: list[str] | None = None
        # 阶段 3 批 1：请求级命名工具集（None = 不按角色收窄）
        self._turn_toolset: str | None = None
        self._turn_config: Any | None = None
        self._turn_counters: dict[str, int] = {}  # session_id -> 已发 turn 数

    # ── 驱动 ─────────────────────────────────────────────

    def run_pending(self, kinds: Any = None) -> list[RunResult]:
        """清空 mailbox：逐 turn 准入 → 执行 → settle。

        kinds：可选的 WorkKind 集合（只领自己负责的工单）。默认 None = 全部，
        保留既有测试/脚本行为。不匹配的工单留在队列（例如 chat 消费者
        不碰 AUTOMATION 工单）。

        **容量准入（阶段二 §3.4）**：拿到工单后先问容量闸。闸满不是拒绝
        ——工单**原样留在 mailbox**，本轮不领（``capacity.full`` 事件），
        下一轮 poll 再来。这与 v8.4「全系统唯一拒绝点 = mailbox cap」
        一致：容量闸只回答"现在能不能起"，等待发生在 mailbox。
        未接线（``_capacity is None``）时零开销，行为与改动前逐字一致。
        """
        results: list[RunResult] = []
        for session_key, mailbox in list(self._ep.iter_mailboxes()):
            # R3.2：同 session 跨 kind 串行——活跃 run（study round 或其他
            # 来源的 turn）在跑时跳过该 session，工单留队，消费者下轮
            # poll 再来。不超越、不加锁（fence 语义保持「claim 即超越」，
            # 正常路径经此检查不再出现同域竞争性 claim）。
            if self._fence is not None and self._fence.active_run(
                _fence_domain(session_key)
            ):
                continue
            while True:
                request = mailbox.poll_due(kinds)
                if request is None:
                    break
                # B2（裁决 2）：会话执行互斥——GoalWorkflow（B3）持有
                # lease 时，chat 工单**留在 mailbox**（requeue + break，
                # 同容量闸语义），本轮不领；不拒绝、不丢单。
                lease_token = self._acquire_execution_lease(request)
                if lease_token is None:
                    mailbox.requeue_front(request)
                    break
                try:
                    cap_token, skipped = self._acquire_capacity(request)
                    if skipped:
                        # 池满：把工单放回队首，留给下轮。不 break——同 session
                        # 的后续工单同样起不来，让循环继续会在同一轮内反复
                        # 摘/放，所以 break 更省。
                        mailbox.requeue_front(request)
                        break
                    try:
                        results.append(self._execute(request))
                    finally:
                        self._release_capacity(cap_token)
                finally:
                    self._release_execution_lease(lease_token, request)
        return results

    def _acquire_execution_lease(self, request: Any) -> str | None:
        """B2（裁决 2）：chat 工单执行前获取会话执行租约。

        GoalWorkflow（B3）在整个 ``start`` 生命周期持有 lease——持有期间
        chat 工单**留 mailbox 本轮不领**（返回 None），绝不并发改同一
        session 的状态。返回 ownership token；``None`` = 被 goal 或他人
        持有，本轮跳过。

        域 = ``_fence_domain(session_key)``（物理 session id），与 fence
        同域；owner = ``chat:<session_key>``（观测用）。
        """
        domain = _fence_domain(request.session_key)
        token = self._lease.acquire(domain, f"chat:{request.session_key}")
        if token is None:
            self._sink("lease.held", {
                "session_key": request.session_key,
                "holder": self._lease.holder(domain),
            })
        return token

    def _release_execution_lease(self, token: str, request: Any) -> None:
        """归还执行租约（幂等；不匹配时无操作并记录）。"""
        released = self._lease.release(
            _fence_domain(request.session_key), token,
        )
        if not released:
            logger.warning(
                "execution lease release skipped: token mismatch for %s",
                request.session_key,
            )

    def _acquire_capacity(self, request: Any) -> tuple[Any, bool]:
        """问容量闸要一个池位。返回 ``(token, skipped)``。

        ``skipped=True`` 表示池满（工单必须回队，本轮不执行）。
        容量闸未接线时恒返回 ``(None, False)``——零开销直通。
        """
        gate = getattr(self, "_capacity", None)
        if gate is None:
            return None, False
        try:
            from agentnodes.kernel.gateway.capacity import pool_for_kind

            pool = pool_for_kind(getattr(request, "kind", "chat"))
            token = gate.acquire(pool)
        except Exception as exc:  # noqa: BLE001 —— 闸故障不得挡住 turn
            self._sink("capacity.error", {"error": str(exc)})
            return None, False
        if token is None:
            self._sink("capacity.full", {
                "pool": pool,
                "kind": str(getattr(getattr(request, "kind", ""), "value", request.kind)),
                "session_key": getattr(request, "session_key", ""),
            })
            return None, True
        return token, False

    def _release_capacity(self, token: Any) -> None:
        """归还池位（幂等；token 为 None 时无操作）。"""
        gate = getattr(self, "_capacity", None)
        if gate is None or token is None:
            return
        try:
            gate.release(token)
        except Exception:  # noqa: BLE001  释放容量失败只 debug：容量是针对本次 turn 的记账，失败不阻断收尾
            logger.debug("capacity release failed", exc_info=True)


    # ── 单个 turn ────────────────────────────────────────

    def _execute(self, request: WorkRequest) -> RunResult:
        """执行一个 turn：准入 → 认领 → 装配 → 跑引擎 → 终态收尾。

        拆分后本函数只保留**编排**；各段职责见同名的 ``_*`` helper。
        ``self._turn_*`` 是会话级隐式状态——写入集中在
        ``_apply_turn_overrides``（仍严格早于 ``_build_engine()``），
        读取时机与拆分前逐字一致。
        """
        session_id = self._ep.session_id_for(request.session_key) or ""
        self._turn_counters[session_id] = self._turn_counters.get(session_id, 0) + 1
        turn_id = f"{session_id}#{self._turn_counters[session_id]}"
        run_id = f"{turn_id}:r0"
        run_meta = self._admit_turn(request, session_id, turn_id, run_id)
        fence_domain, token, assignment = self._claim_run(
            request, session_id, turn_id, run_id,
        )
        mailbox = None
        scope = None
        try:
            mailbox = self._ep.mailbox_for(request.session_key)
            self._apply_turn_overrides(request, session_id)
            correlation_token = _event_correlation.set(run_meta.get("event_correlation_id"))
            try:
                engine = self._build_engine()
            finally:
                _event_correlation.reset(correlation_token)
            messages, images = self._prepare_messages(request, session_id)
            state = self._build_turn_state(
                request, messages, images, session_id, turn_id, run_id,
                run_meta, mailbox, fence_domain,
            )
            # B1：取消信号——节点边界检查；注册到 registry 供 interrupt/cancel 触发。
            from agentnodes.kernel.runtimes.cancel_scope import CancelScope

            scope = CancelScope()
            state["cancel_scope"] = scope
            if self._cancel_registry is not None:
                self._cancel_registry[fence_domain] = scope
            final = engine.run(state)
            answer = str(final.get("answer", ""))
        except Exception as exc:  # noqa: BLE001 —— turn 失败不拖垮控制器
            return self._fail_turn(
                mailbox, token, assignment, run_id, run_meta, turn_id, exc,
            )
        finally:
            self._release_cancel_scope(scope, fence_domain)

        # B1：被取消 → 不产生 run.answer（无产物），照常释放栅栏，
        # settled 标 cancelled=True（陈旧答案不落库对中断同样成立）。
        if scope.cancelled or "interrupt" in final:
            return self._cancelled_result(
                mailbox, token, assignment, run_id, run_meta, turn_id, scope,
            )

        # R1 fence ②：settled 事件本身就是「产物成立」的声明，必须先过
        # 栅栏（INV-4）。被超越 → 陈旧产物不得落库，也不 release（栅栏
        # 归超越者持有）。
        fenced = self._validate_fence(token, assignment, run_id, run_meta, turn_id)
        if fenced is not None:
            return fenced

        # R2.1a：答案进事件流（「一切事实经事件流」）。fenced 的 run 在
        # 上方提前 return，陈旧答案不会出现在事件流里。消费方：
        # chat 层的进程单例落库观察器据此把 assistant_message 恰一次
        # 写入会话（批1-S2 · A1+B2：三个 HTTP 落库点已停用）；
        # 消费者模型下请求线程看不到 RunResult，事件流是答案的唯一通道。
        # 注意：run_meta["session_id"] 是 EntryPoint 回执 id（UUID），不是
        # 业务 id——落库观察器用的是 business_session_id（剥 kind 前缀）。
        return self._complete_turn(
            request, mailbox, assignment, run_id, run_meta, turn_id, answer,
        )

    def _admit_turn(
        self, request: WorkRequest, session_id: str, turn_id: str, run_id: str,
    ) -> dict[str, Any]:
        """准入：组装 ``run_meta`` + 发 ``turn.admitted`` / ``run.started``。

        顺序与拆分前逐字一致：run_meta 组装 → turn.admitted → run.started。
        """
        run_meta: dict[str, Any] = {"session_id": session_id}
        for key in ("attempt_id", "assistant_message_id", "event_correlation_id"):
            value = request.payload.get(key)
            if isinstance(value, str) and value:
                run_meta[key] = value
        run_meta.setdefault("event_correlation_id", f"run:{run_id}")

        # B2：session_key 进事件——fold 恢复 EntryPoint._sessions 映射的
        # 唯一来源（增量字段，向后兼容）。
        self._sink("turn.admitted", {
            "turn_id": turn_id,
            "session_id": session_id,
            "session_key": request.session_key,
        })
        self._sink("run.started", {
            "run_id": run_id,
            "kind": request.kind.value,
            **run_meta,
        })
        return run_meta

    def _claim_run(
        self, request: WorkRequest, session_id: str, turn_id: str, run_id: str,
    ) -> tuple[str, Any, Any]:
        """认领栅栏 + Ticket 准入。返回 ``(fence_domain, token, assignment)``。

        顺序与拆分前逐字一致：fence_domain → claim → ticket admit（持久化
        失败降级为一条事件，不阻断 turn）。
        """
        # R1 fence ①：认领即超越（INV-5）。域=物理 session id（R3：chat 与
        # automation 同域互斥）。None = 不设防（直构测试路径）。
        fence_domain = _fence_domain(request.session_key)
        token = (
            self._fence.claim(fence_domain, run_id)
            if self._fence is not None
            else None
        )

        # 阶段一：Ticket upsert（幂等）+ Assignment create（pending）。
        # **只追加，不改控制流**：任何失败都降级为一条事件，不阻断 turn
        # （R1 fence 已 claim，turn 必须正常走到 settled/release）。
        assignment = None
        if self._ticket_sink is not None:
            try:
                assignment = self._ticket_sink.admit(
                    session_key=request.session_key,
                    session_id=session_id,
                    run_id=run_id,
                    turn_id=turn_id,
                    objective=_payload_text(request),
                    fence_token=getattr(token, "token", "") or "",
                )
            except Exception as exc:  # noqa: BLE001 —— 持久化失败不拖垮 turn
                logger.warning("ticket_sink.admit failed for %s: %s", run_id, exc)
                self._sink("ticket.admit_failed", {
                    "run_id": run_id, "error": str(exc),
                })
        return fence_domain, token, assignment

    def _apply_turn_overrides(self, request: WorkRequest, session_id: str) -> None:
        """写入本轮的 ``self._turn_*`` 覆盖状态（会话级隐式契约）。

        这些字段是**会话级可变状态**，由 ``_build_engine`` 读取。写入的
        **时机与顺序**不得变：必须在 ``_build_engine()`` 之前写完——其中
        ``self._turn_config = None`` 尤其关键（``_build_engine`` 装配成功
        时会覆写它）。本方法只做搬运，不改读写次序。
        """
        # _build_engine keeps its zero-arg contract (tests replace it with
        # a lambda); the current session reaches it via this attribute.
        self._current_session_id = session_id
        self._current_session_key = request.session_key
        # **W4**：per-turn 迭代上限（/send 的 plan 模式走 payload 显式 1）。
        # None = 用构造值（singleton 已按 LLMConfig.max_iterations 装配）。
        # 与 _current_session_id 同一先例：_build_engine 每轮重建，读它。
        _raw_iter = request.payload.get("max_iterations")
        self._turn_max_iterations = (
            int(_raw_iter) if isinstance(_raw_iter, (int, float)) else None
        )
        self._turn_model = _payload_string(request, "model")
        self._turn_system_prompt = _payload_string(request, "system_prompt")
        self._turn_role = _payload_string(request, "role")
        self._turn_config = None
        _allowed_tools = request.payload.get("allowed_tools")
        self._turn_allowed_tools = (
            [name for name in _allowed_tools if isinstance(name, str)]
            if isinstance(_allowed_tools, list)
            else None
        )
        # M2-A / G9：plan 模式请求级禁 shell（helper 见模块底部）
        self._turn_allowed_tools = _restrict_plan_tools(
            request, self._turn_allowed_tools
        )
        # 阶段 3 批 1：请求级**命名工具集**（coder/explorer/…）。
        # 与 allowed_tools 互斥且白名单优先（loop 侧同一优先级）。
        self._turn_toolset = _payload_toolset(request)

    def _prepare_messages(
        self, request: WorkRequest, session_id: str,
    ) -> tuple[list[dict], Any]:
        """组装本轮消息（历史 → 当前输入 → 上下文注入 → 图片挂载）。

        返回 ``(messages, images)``——``images`` 供调用方做能力断言；它的
        读取时机与拆分前一致（在上下文注入**之后**才取）。
        """
        # P5-1：payload 可携带已格式化历史（旧路径 _convert_messages_to_history 的
        # 输出同构）。顺序：历史在前、当前输入在后——调用方须在 emit 本轮事件
        # **之前**读取历史，否则当前轮会重复注入。
        history = request.payload.get("history")
        messages: list[dict] = []
        if isinstance(history, list):
            messages.extend(
                m for m in history
                if isinstance(m, dict) and m.get("role") and "content" in m
            )
        messages.append({"role": "user", "content": _payload_text(request)})
        # B1-b：pre-run 上下文（goal/memory）经 ContextHub 注入——与
        # AgentLoop 路径同一契约（块在前、当前输入在后）。
        messages = self._inject_context(messages, session_id)
        images = request.payload.get("images")
        messages = _attach_images(messages, images)
        return messages, images

    def _build_turn_state(
        self,
        request: WorkRequest,
        messages: list[dict],
        images: Any,
        session_id: str,
        turn_id: str,
        run_id: str,
        run_meta: dict[str, Any],
        mailbox: Any,
        fence_domain: str,
    ) -> dict[str, Any]:
        """组装交给引擎的 ``state``（**键序**与拆分前逐字一致）。

        顺序：state 骨架 → 图片能力断言 → payload 增量字段 → steer 通道
        → fence 域。``cancel_scope`` 由调用方在其后写入——保持
        ``CancelScope()`` 的创建时机不变。
        """
        state: dict[str, Any] = {
            "messages": messages,
            "session_id": session_id,
            "turn_id": turn_id,
            "run_id": run_id,
            "event_correlation_id": run_meta["event_correlation_id"],
        }
        _assert_image_capability(
            messages, bool(images),
            self._turn_config or getattr(self._client, "config", None),
        )
        for key in (
            "attempt_id", "assistant_message_id", "mode", "thinking",
        ):
            value = request.payload.get(key)
            if value is not None:
                state[key] = value
        # R2.2：steer 注入通道——执行引擎在安全点 drain（只追加）。
        if mailbox is not None:
            state["steer_inbox"] = mailbox.steer_inbox(
                event_correlation_id=run_meta["event_correlation_id"], run_id=run_id,
                assistant_message_id=run_meta.get("assistant_message_id", ""),
            )
        # R3：fence 域随 state 可见（测试引擎按域超越；引擎本身不修改它）。
        state["fence_domain"] = fence_domain
        return state

    def _fail_turn(
        self,
        mailbox: Any,
        token: Any,
        assignment: Any,
        run_id: str,
        run_meta: dict[str, Any],
        turn_id: str,
        exc: Exception,
    ) -> RunResult:
        """错误传播路径：run.failed + run.settled{ok:False} + 释放栅栏。

        事件顺序与清理顺序与拆分前逐字一致（先归队 steer，再 release）。
        """
        if mailbox is not None:
            mailbox.promote_steer()  # turn 已死：滞留 steer 转正常队
        if token is not None:
            # 本 run 已死：释放以免挡住同 session 的下一个 turn。
            self._fence.release(token)
        self._sink("run.failed", {
            "run_id": run_id, "error": str(exc), **run_meta,
        })
        self._sink("run.settled", {
            "run_id": run_id, "ok": False, **run_meta,
        })
        self._settle_assignment(assignment, run_id, "failed", reason=str(exc))
        return RunResult(turn_id, run_id, ok=False, error=str(exc))

    def _release_cancel_scope(self, scope: Any, fence_domain: str) -> None:
        """清理本轮注册的取消信号（只清自己，被后继 run 覆盖时不误删）。"""
        if scope is not None and self._cancel_registry is not None:
            # 只清自己（被后继 run 覆盖时不误删）
            if self._cancel_registry.get(fence_domain) is scope:
                self._cancel_registry.pop(fence_domain, None)

    def _cancelled_result(
        self,
        mailbox: Any,
        token: Any,
        assignment: Any,
        run_id: str,
        run_meta: dict[str, Any],
        turn_id: str,
        scope: Any,
    ) -> RunResult:
        """被取消 → 不产生 run.answer（无产物），照常释放栅栏。

        settled 标 cancelled=True（陈旧答案不落库对中断同样成立）。
        """
        if token is not None:
            self._fence.release(token)
        if mailbox is not None:
            mailbox.promote_steer()
        self._sink("run.cancelled", {
            "run_id": run_id,
            "reason": scope.reason or "interrupt",
            **run_meta,
        })
        self._sink("run.settled", {
            "run_id": run_id, "ok": False, "cancelled": True, **run_meta,
        })
        self._settle_assignment(
            assignment, run_id, "waiting",
            reason=f"cancelled: {scope.reason or 'interrupt'}",
        )
        return RunResult(
            turn_id, run_id, ok=False,
            error=f"cancelled: {scope.reason or 'interrupt'}",
        )

    def _validate_fence(
        self,
        token: Any,
        assignment: Any,
        run_id: str,
        run_meta: dict[str, Any],
        turn_id: str,
    ) -> RunResult | None:
        """settled 之前的栅栏校验（INV-4）。

        被超越 → 返回 RunResult（陈旧产物不得落库，也**不** release——栅栏
        归超越者持有）；校验通过 → 释放栅栏并返回 None（调用方继续正常
        收尾）。
        """
        if token is None:
            return None
        verdict = self._fence.validate(token)
        if not verdict.ok:
            self._sink("run.fenced", {
                "run_id": run_id,
                "reason": verdict.reason,
                **run_meta,
            })
            self._sink("run.settled", {
                "run_id": run_id, "ok": False, "fenced": True, **run_meta,
            })
            self._settle_assignment(
                assignment, run_id, "dropped",
                reason=f"fenced: {verdict.reason}",
            )
            return RunResult(
                turn_id, run_id, ok=False, error=f"fenced: {verdict.reason}",
            )
        # R1 fence ③：正常收尾释放（仅 active 可释放，不误伤后继者）。
        self._fence.release(token)
        return None

    def _complete_turn(
        self,
        request: WorkRequest,
        mailbox: Any,
        assignment: Any,
        run_id: str,
        run_meta: dict[str, Any],
        turn_id: str,
        answer: str,
    ) -> RunResult:
        """正常完成路径：run.answer → steer 归队 → run.settled{ok:True}。"""
        # R2.1a：答案进事件流（「一切事实经事件流」）。fenced 的 run 在
        # 上方提前 return，陈旧答案不会出现在事件流里。消费方：
        # chat 层的进程单例落库观察器据此把 assistant_message 恰一次
        # 写入会话（批1-S2 · A1+B2：三个 HTTP 落库点已停用）；
        # 消费者模型下请求线程看不到 RunResult，事件流是答案的唯一通道。
        # 注意：run_meta["session_id"] 是 EntryPoint 回执 id（UUID），不是
        # 业务 id——落库观察器用的是 business_session_id（剥 kind 前缀）。
        self._sink("run.answer", {
            "run_id": run_id, "content": answer,
            "business_session_id": _fence_domain(request.session_key),
            **run_meta,
        })

        # R2.2：turn 收尾——未被安全点消费的 steer 转正常队（不丢消息）。
        if mailbox is not None:
            mailbox.promote_steer()

        self._sink(
            "run.settled",
            {
                "run_id": run_id,
                "ok": True,
                "answer_chars": len(answer),
                **run_meta,
            },
        )
        self._settle_assignment(assignment, run_id, "ready")
        return RunResult(turn_id, run_id, ok=True, answer=answer)

    def _settle_assignment(self, assignment: Any, run_id: str, status: str,
                           *, reason: str | None = None) -> None:
        """阶段一：把 Assignment 推到终态并 emit ``assignment.report``。

        收敛所有退出点（fenced / cancelled / failed / ok）的收尾逻辑。
        失败绝不抛出——turn 的返回路径不能被持久化副作用打断。
        """
        if assignment is None or self._ticket_sink is None:
            return
        try:
            self._ticket_sink.settle(
                assignment=assignment, status=status, reason=reason,
            )
        except Exception as exc:  # noqa: BLE001  ticket_sink.settle 失败只 warning：结算失败不改变本次 turn 的结果
            logger.warning("ticket_sink.settle failed for %s: %s", run_id, exc)

    def _resolve_attempt_timeout_s(self) -> float | None:
        """读 attempt 级超时预算（秒）。

        沿用旧队列路径的同一 env（``AGENTNODES_CHAT_ATTEMPT_TIMEOUT``）：
        默认 600 秒；**0 = 禁用**（返回 None → loop 跳过 deadline 检查）。
        旧实现只读取一次模块级常量，这里每次装配读一次——env 变更即时
        生效（旧实现需重启进程）。
        """
        from agentnodes.foundation.config.settings import EnvConfig

        raw = EnvConfig.current().get_int("AGENTNODES_CHAT_ATTEMPT_TIMEOUT")
        try:
            value = int(raw)
        except (TypeError, ValueError):
            value = 600
        if value <= 0:
            return None
        return float(value)

    def _build_engine(self) -> GraphEngine:
        """正式构造路径（不再 monkey-patch）。engine_factory 优先。

        Zero-argument by contract (tests inject ``lambda: engine``); the
        per-turn session id arrives via ``_current_session_id``.

        **批次 V3-b**：有 registry 时默认图换成 ``AgentLoop``（路径 A）
        ——``make_agent_loop_node`` 适配器把它包成同步 NodeFn，节点名沿用
        ``"react"``（消费方与测试按名路由）。此前是 ``make_react_node``
        （路径 B，手写同步循环）——能力差集 9 项 vs 1 项，且 V2 实测的
        两个框架 bug 都在 B 侧契约里。V3-c 删除 react.py。

        B1-a：系统提示经 ``assemble_loop_parts`` 统一渲染——与
        ``build_chat_agent_loop`` 同一实现，保证 chat 两条路径的 prompt
        逐字节一致。

        B1-d（演进）：权限 evaluator/gateway 经 ``setattr`` 挂到 loop 上
        （``chat_loop`` 同型），由 ``ToolContext``（``loop._build_tool_kwargs``）
        携带进每次工具调用——ctx 形状比 react 的 ``ctx_factory`` 更全
        （workspace/emit_event/data_store/sandbox 一并就位）。

        pre-run 上下文注入契约不变：仍由 ``_inject_context`` 经注入的
        hub 做（P5-4），所以 loop 自带的 injector 链全关（``injectors=[]``
        + 两个 enable 开关 False），避免双注入。
        """
        if self._engine_factory is not None:
            return self._engine_factory()

        correlation_id = _event_correlation.get()
        sink = self._sink
        if correlation_id:
            def sink(kind: str, data: dict) -> None:
                self._sink(kind, {**data, "event_correlation_id": correlation_id})

        system = self._resolve_system_prompt()
        from agentnodes.kernel.runtimes.graph_engine import GraphEngine

        engine = GraphEngine(sink=sink)
        if self._registry is not None:
            import dataclasses

            from agentnodes.foundation.llm import LLMConfig
            from agentnodes.kernel.agent.loop.core import AgentLoop
            from agentnodes.kernel.runtimes.nodes.agent_loop_node import (
                make_agent_loop_node,
                make_loop_event_sink,
                wrap_async_capable_client,
            )

            # client 可能没有 ``.config``（测试脚本替身）——退化最小配置；
            # 真正的请求走注入的 client（下方整体替换 ``loop.client``）。
            config = getattr(self._client, "config", None) or LLMConfig(api_key="")
            turn_client = self._client
            if self._turn_model:
                # R5：per-turn 模型覆盖必须走 ModelHub 解析（2026-11-26 修复）。
                # 前端传 "provider/model" 复合串；旧实现裸 replace(config.model)
                # 把复合串整个塞给 LLM API 的 model 字段（非法名），且绕过
                # provider 校验。现拆分后交 ModelHub——未知 provider 拒绝，
                # 不静默降级。
                if not dataclasses.is_dataclass(config):
                    raise RuntimeError(
                        "Gateway client does not support per-request model overrides"
                    )
                from agentnodes.foundation.llm import model_hub

                provider, sep, model = self._turn_model.partition("/")
                if not sep:
                    # 纯模型名（无 provider 前缀）：provider 沿用现有配置
                    provider = None
                    model = self._turn_model
                binding = model_hub.resolve(
                    provider=provider or None, model=model or None,
                )
                config = binding.config
                from agentnodes.foundation.llm.openai_client import OpenAICompatClient

                turn_client = OpenAICompatClient(
                    config,
                    transport=getattr(self._client, "_transport", None),
                )
            self._turn_config = config

            # 压缩配置：**不再在这里施加基因域覆盖**（3a）——覆盖统一由
            # AgentLoop 装配期的唯一产出点施加
            # （kernel/agent/loop/core.py::_effective_compact_config），
            # 否则 chat 路径与 gateway 路径会拿到两套生效值。
            # None 时 AgentLoop 回落到 ``config.compact_config``，
            # 由同一处施加覆盖。
            compact_config = self._compact_config

            # **W3**：流式自适应——调用方要流式但 client 不支持（测试假件
            # 只有 ``chat``）时降级为非流式，而非在 LLM 调用时炸出
            # AttributeError。生产 client（OpenAICompatClient）四件套齐全。
            _can_stream = hasattr(turn_client, "astream") or hasattr(
                turn_client, "stream"
            )

            loop = AgentLoop(
                config=config,
                registry=self._registry,
                workspace=self._workspace,
                session_id=self._current_session_id or None,
                system_prompt=system,
                allowed_tools=self._turn_allowed_tools,
                # 阶段 3 批 1：请求级命名工具集（白名单优先于它）。
                toolset=self._turn_toolset,
                stream_mode=self._stream and _can_stream,
                # **W4**：per-turn 覆盖优先（plan 模式 = 1），否则构造值
                # （singleton 按 LLMConfig.max_iterations 装配，默认 50）。
                max_iterations=self._turn_max_iterations or self._max_iterations,
                compact_config=compact_config,
                # 阶段三：非空时工具定义按 tier-1 tool_set 裁剪（V3-a）。
                task_signature=getattr(self, "_task_signature", "") or "",
                # pre-run 注入仍由 controller._inject_context 做——loop 的
                # injector 链全关，避免双注入（goal/todos/continuation）。
                enable_goal_injection=False,
                enable_memory_injection=False,
                injectors=[],
                # react 契约对等：web chat 没有 loop 级审批提问通道
                # （``agent_approval_requested`` 不进 SSE bridge 的直通表），
                # 无进展时短暂等待后按 continue 继续（react 无此闸，行为
                # 终态一致——都是循环到 max_iter）。
                approval_timeout=30.0,
                approval_on_timeout="continue",
                # ``llm_request`` 大字段剥离（转发 sink 约定）——react 从不
                # 发它，不剥会把 system_prompt/tools_schema 逐调用落库。
                on_event=make_loop_event_sink(sink),
            )
            self._attach_rule_observer(loop)
            # R-014 H1：让 loop 能读到本轮注入的 context items（7 段归属用）
            loop._context_source = self
            # attempt 级超时（顺序⑤ 缺口①，2026-11-18 裁决 3）：与旧队列
            # 路径同一 env（``AGENTNODES_CHAT_ATTEMPT_TIMEOUT``，默认 600，
            # 0 = 禁用）。**从实际执行开始计时**（loop.run/arun 入口），
            # 不含排队。到点 → 抛 AttemptTimeoutError → 走本控制器的既有
            # 失败路径（run.failed + run.settled{ok:False} + settle +
            # fence release）。同步阻塞调用无法强制中断，限制见超时设计。
            loop._attempt_timeout_s = self._resolve_attempt_timeout_s()
            # client 注入：AgentLoop 构造器自建 client；换成调用方的同一个
            # （生产 = ModelHub 解析实例；测试 = 脚本化假 client）。骨架
            # 引擎要 ``achat``/``astream``——原生四件套直通，否则包兼容壳。
            loop.client = wrap_async_capable_client(turn_client)
            # 权限闸挂载（chat_loop 同型的防御式 setattr）。
            for _attr, _val in (
                ("_permission_evaluator", self._permission_evaluator),
                ("_permission_gateway", self._permission_gateway),
            ):
                if _val is None:
                    continue
                try:
                    setattr(loop, _attr, _val)
                except AttributeError:
                    logger.debug(
                        "loop %r rejects %s; permission gate not wired",
                        type(loop).__name__, _attr,
                    )
            engine.add_node("react", make_agent_loop_node(loop))
        else:
            from agentnodes.kernel.runtimes.nodes.llm import make_llm_node

            engine.add_node(
                "llm",
                make_llm_node(
                    self._client, system=system,
                    stream=self._stream, sink=sink,
                ),
            )
        return engine

    def _attach_rule_observer(self, loop: Any) -> None:
        if self._rule_observer_for_session is None:
            return
        try:
            if not self._current_session_key:
                raise ValueError("session identity is missing")
            observer = self._rule_observer_for_session(_fence_domain(self._current_session_key))
            if observer is None:
                raise ValueError("observer provider returned None")
            loop._rule_observer = observer
        except Exception as exc:  # noqa: BLE001 — observation must not block the turn
            # 不阻断本轮（观测是旁路），但**必须可定位**：带上真实原因，
            # 否则症状是「开关开着却一条 rule_check 都没有」（静默失效）。
            logger.error(
                "rule observer unavailable (%s): %s",
                type(exc).__name__,
                exc,
                exc_info=True,
            )

    def _model_limits(self) -> tuple[int | None, int | None]:
        """(context_window, max_output) from the client's LLMConfig (B5 R-3).

        The client exposes no such attributes -- the values live on
        ``client.config`` (LLMConfig, config.py:164). Reading them off the
        client silently yielded None, which sent ``make_compactor`` to its
        8_000 fallback: chat was compressing at 8k tokens instead of 80% of
        the model window, while AgentLoop (which reads LLMConfig) was not.
        """
        cfg = self._turn_config or getattr(self._client, "config", None)
        return (
            getattr(cfg, "model_context_tokens", None),
            getattr(cfg, "model_max_output_tokens", None),
        )

    # **批次 V3-b**：``_build_compactor`` 已删——压缩器由 AgentLoop 内部
    # 构造（``loop_compaction._build_compactor``，同一 ``make_compactor``
    # 实现）；装配期 harness 覆盖也移交给 AgentLoop 装配期的唯一产出点
    # （``loop/core.py::_effective_compact_config``，3a）。

    def _resolve_system_prompt(self) -> str | None:
        """Render the system prompt via the shared assembly core.

        ``self._system`` is an explicit override (wins, matching
        ``assemble_loop_parts(system_prompt_override=...)``).

        Without an explicit system AND without a registry there is nothing
        to assemble from — return None so the llm-node path stays
        prompt-free (existing contract: ``test_session_controller``
        asserts no system message is invented). The assembly core is
        engaged only for the react path (registry present), where the
        AgentLoop chat path would also have rendered a role prompt.
        """
        # 显式 prompt 的两个早退分支也要带治理块（装配核到不了这里）。
        from agentnodes.kernel.agent.prompt.governance import (
            apply_governance_block,
        )

        if self._turn_system_prompt is not None:
            return apply_governance_block(
                self._turn_system_prompt, workspace=self._workspace
            )
        if self._system is not None:
            return apply_governance_block(
                self._system, workspace=self._workspace
            )
        if self._registry is None:
            return None
        try:
            from agentnodes.kernel.agent.loop.assembly import (
                assemble_loop_parts,
            )

            # 阶段三：把 task_signature 传下去，装配核才能：
            # - 用 ``get_for_signature`` 拿到 tier-1 prompt 覆盖 + skill 块
            # - 用 ``get_definitions_for`` 裁剪 tool_set
            # 空 signature 时两者都与改动前逐字节一致。
            assembly = assemble_loop_parts(
                role=self._turn_role or self._role,
                registry=self._registry,
                extra_context=self._extra_context,
                workspace=self._workspace,
                task_signature=getattr(self, "_task_signature", "") or "",
            )
            return assembly.system_prompt
        except Exception as exc:  # noqa: BLE001 — 渲染失败不阻断 chat
            self._sink("system_prompt.render_failed", {"error": str(exc)})
            return None

    def _context_budget_tokens(self) -> int | None:
        """Token budget for context arbitration (B5 W2 / R-2).

        Same source as the compaction threshold (``_model_limits``) so the
        two cannot fight: arbitration trims *what goes in*, compaction
        summarises *what is already there*. Unknown window -> None ->
        no arbitration (safe degradation, per the design's §4.2).
        """
        ctx_tokens, _ = self._model_limits()
        if not ctx_tokens:
            return None
        return max(1, int(ctx_tokens * 0.8))

    def _inject_context(self, messages: list[dict], session_id: str) -> list[dict]:
        """B1-b: prepend hub-collected context items (goal/memory) to the turn.

        Uses the same ContextHub contract as the AgentLoop path (P5-4):
        items are rendered as a single leading user block, matching the
        legacy ``full_task = blocks + "\\n\\n" + task`` shape. No hub
        registered → passthrough (test/sync paths).

        B5 W2 (R-2): passes the token budget and policy so arbitration can
        run. Both default to "nothing" when the model window is unknown, so
        this is byte-identical to W0 behaviour on that path.
        """
        if self._context_hub is None or not messages:
            return messages
        try:
            from agentnodes.kernel.context.protocol import ContextQuery

            last = messages[-1]
            if last.get("role") != "user":
                return messages
            query = ContextQuery(
                task_text=str(last.get("content") or ""),
                session_id=session_id,
            )
            budget = self._context_budget_tokens()
            if budget is None:
                # No model window -> no arbitration -> call build() exactly
                # as W0 did. Keeps duck-typed hubs (tests/scripts) working.
                bundle = self._context_hub.build(query)
            else:
                try:
                    bundle = self._context_hub.build(
                        query,
                        budget_tokens=budget,
                        policy=self._context_policy,
                    )
                except TypeError:
                    # Hub predates the W2 keyword args.
                    bundle = self._context_hub.build(query)
            if bundle.accounting.get("over_budget"):
                self._sink("context.over_budget", {
                    "total_tokens": bundle.accounting.get("total_tokens"),
                    "dropped": len(bundle.dropped),
                })
            if not bundle.items:
                return messages
            # R-014 H1：保存本轮注入的 items（kind/content），供
            # `context.breakdown` 事件按 7 段归属估算（纯元数据，不改文本）。
            self._last_context_items = list(bundle.items)
            prefix = "\n\n".join(item.content for item in bundle.items)
            return messages[:-1] + [
                {**last, "content": prefix + "\n\n" + str(last.get("content") or "")},
            ]
        except Exception as exc:  # noqa: BLE001 — 上下文失败不阻断 chat
            self._sink("context.inject_failed", {"error": str(exc)})
            return messages


def _payload_string(request: WorkRequest, key: str) -> str | None:
    value = request.payload.get(key)
    return value if isinstance(value, str) else None


def _payload_toolset(request: WorkRequest) -> str | None:
    """请求级**命名工具集**（阶段 3 批 1）。

    与 ``allowed_tools`` 互斥且**白名单优先**（loop 侧同一优先级）。
    空串 / 非字符串 ⇒ None（不按角色收窄）。
    """
    value = request.payload.get("toolset")
    if isinstance(value, str) and value.strip():
        return value.strip().lower()
    return None


def _payload_text(request: WorkRequest) -> str:
    """1a 约定：payload["text"] 即用户输入（chat 类）。"""
    text = request.payload.get("text")
    return text if isinstance(text, str) else ""

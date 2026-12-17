"""G13 · plan 闭环：状态机 + 审批键 + 渲染。

设计口径（阶段 6 设计方案 §3.7 / §5.6）：

- plan 模式下的回合产出计划（<plan>…</plan>、含「计划」/「Plan」的标题行，
  或「计划：」起头的段落）⇒ 进入 pending_review，经现有 PermissionGateway
  以键 plan:<plan_id> 弹审批（复用 POST /api/chat/permission/respond 与
  通用审批对话框）；
- 批准 ⇒ 计划记录进入 approved；下一轮用户消息被消费为 Attempt.mode == "build"
  且正文带「按以下已批准计划执行：」前缀；
- 拒绝 ⇒ rejected（仍 plan，不执行）；
- 超时 ⇒ expired（不执行）；
- 无审批通道（gateway 为 None）⇒ no_channel（fail-closed，不执行）；
- 普通回答（未产出计划）⇒ closed（不弹审批，行为同今天）。

状态机共 5 个终态：executing / rejected / expired / closed / no_channel。
非终态 drafting → pending_review → approved 只能沿 TRANSITIONS 表迁移，
非法迁移抛 ValueError（穷举用例钉住）。

不新表、不新端点：待审状态由 permission_requests 的一行
（tool_call_id = "plan:<id>"、tool_name = "plan"）承载；
计划正文留在 assistant 消息里（message_id 引用）。
"""
from __future__ import annotations

import asyncio
import inspect
import logging
import re
import threading
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Optional

from agentnodes.foundation.config.settings import EnvConfig

logger = logging.getLogger(__name__)

#: plan 审批准入键前缀（与 changeset:<set_id> 同款语义隔离）。
PLAN_KEY_PREFIX = "plan:"

#: 下一轮 user 前缀（批准后进入 build 执行时拼在用户消息前）。
APPROVED_PLAN_INSTRUCTION = "按以下已批准计划执行："

#: 无审批通道时附在计划消息末尾的说明（fail-closed，不执行）。
NO_CHANNEL_NOTE = "\n\n（plan 未获批准（无审批通道），未进入执行）"

_PLAN_TAG_RE = re.compile(r"<plan>(.*?)</plan>", re.IGNORECASE | re.DOTALL)
_PLAN_HEADING_RE = re.compile(
    r"(?im)^#{1,4}\s*[^\n]*(?:\bplan\b|计划)[^\n]*$"
)
_PLAN_LINE_RE = re.compile(r"(?im)^\s*(?:实施)?计划\s*[:：]")


class PlanState(str, Enum):
    """plan 闭环状态（5 个终态见 TERMINAL_STATES）。"""

    DRAFTING = "drafting"
    PENDING_REVIEW = "pending_review"
    APPROVED = "approved"
    EXECUTING = "executing"
    REJECTED = "rejected"
    EXPIRED = "expired"
    CLOSED = "closed"
    NO_CHANNEL = "no_channel"


#: 状态迁移表（(当前状态, 事件) → 下一状态）。表驱动 = 穷举测试单一事实源。
TRANSITIONS: dict[tuple[PlanState, str], PlanState] = {
    (PlanState.DRAFTING, "draft"): PlanState.PENDING_REVIEW,
    (PlanState.DRAFTING, "ordinary"): PlanState.CLOSED,
    (PlanState.PENDING_REVIEW, "approve"): PlanState.APPROVED,
    (PlanState.PENDING_REVIEW, "reject"): PlanState.REJECTED,
    (PlanState.PENDING_REVIEW, "timeout"): PlanState.EXPIRED,
    (PlanState.PENDING_REVIEW, "no_channel"): PlanState.NO_CHANNEL,
    (PlanState.APPROVED, "consume"): PlanState.EXECUTING,
}

#: 5 个终态：进入后不再有任何迁移。
TERMINAL_STATES: frozenset[PlanState] = frozenset({
    PlanState.EXECUTING,
    PlanState.REJECTED,
    PlanState.EXPIRED,
    PlanState.CLOSED,
    PlanState.NO_CHANNEL,
})

#: 状态机事件全集（供穷举用例遍历）。
PLAN_EVENTS: tuple[str, ...] = (
    "draft", "ordinary", "approve", "reject", "timeout", "no_channel", "consume",
)


@dataclass
class PlanRecord:
    """一条 plan 的生命周期记录（内存态；待审行另有 permission_requests）。"""

    plan_id: str
    session_id: str
    message_id: str
    plan_text: str
    summary: str
    state: PlanState = PlanState.DRAFTING
    reason: str = ""
    consumed: bool = False
    history: list[tuple[str, str]] = field(default_factory=list)

    @property
    def request_id(self) -> str:
        return plan_request_id(self.plan_id)

    def to_event_payload(self) -> dict[str, Any]:
        return {
            "plan_id": self.plan_id,
            "session_id": self.session_id,
            "message_id": self.message_id,
            "summary": self.summary,
            "state": self.state.value,
        }


# ── 审批键（照 changeset:<set_id> 范式） ───────────────────────────────


def plan_request_id(plan_id: str) -> str:
    """plan 审批在网关里的键：plan:<plan_id>。"""
    return f"{PLAN_KEY_PREFIX}{plan_id}"


def plan_id_from_request_id(request_id: str) -> Optional[str]:
    """plan:<id> → plan_id；不是 plan 键则 None。"""
    if not isinstance(request_id, str) or not request_id.startswith(PLAN_KEY_PREFIX):
        return None
    plan_id = request_id[len(PLAN_KEY_PREFIX):]
    return plan_id or None


def is_plan_request_id(request_id: str) -> bool:
    return plan_id_from_request_id(request_id) is not None


# ── 配置（唯一消费者：default_approval_timeout） ────────────────────────


def default_approval_timeout() -> float:
    """plan 审批超时（秒）：AGENTNODES_PLAN_APPROVAL_TIMEOUT，默认 1800。"""
    raw = EnvConfig.current().get_float("AGENTNODES_PLAN_APPROVAL_TIMEOUT", 1800.0)
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return 1800.0
    return value if value > 0 else 1800.0


# ── 计划检测 / 渲染 ────────────────────────────────────────────────────


def extract_plan(content: str) -> Optional[str]:
    """识别 assistant 回答是否「产出了计划」；是则返回计划正文。

    判定规则（稳定、可单测）：
    1. 显式 <plan>...</plan> 标签 ⇒ 取标签内正文（strip）；
    2. 存在含「计划」/「Plan」的 Markdown 标题行（# ~ ####）⇒ 整条回答即计划；
    3. 存在「计划：」/「Plan:」起头行 ⇒ 整条回答即计划。
    普通回答（无以上形态）返回 None ⇒ 状态 closed，不弹审批。
    """
    if not isinstance(content, str):
        return None
    text = content.strip()
    if not text:
        return None
    match = _PLAN_TAG_RE.search(text)
    if match:
        body = match.group(1).strip()
        if body:
            return body
    if _PLAN_HEADING_RE.search(text) or _PLAN_LINE_RE.search(text):
        return text
    return None


def summarize_plan(text: str, limit: int = 120) -> str:
    """取计划首行（去 Markdown 标题符号）作审批摘要，超长截断。"""
    for raw_line in (text or "").splitlines():
        line = raw_line.strip().lstrip("#").strip()
        if line:
            if len(line) > limit:
                return line[: limit - 1].rstrip() + "…"
            return line
    return ""


def render_approved_plan_prefix(plan_text: str) -> str:
    """批准后下一轮 user 消息的前缀（含计划正文）。"""
    return f"{APPROVED_PLAN_INSTRUCTION}\n\n{plan_text}\n\n---\n\n"


def apply_approved_plan(plan_text: str, user_content: str) -> str:
    """把已批准计划拼到下一轮用户消息前。"""
    return render_approved_plan_prefix(plan_text) + (user_content or "")


# ── 状态迁移 ───────────────────────────────────────────────────────────


def transition_plan(record: PlanRecord, event: str, *, reason: str = "") -> PlanRecord:
    """按 TRANSITIONS 迁移；非法迁移抛 ValueError（fail-closed）。

    终态不可再迁移；reason 仅在非空时覆盖记录原因。
    """
    target = TRANSITIONS.get((record.state, event))
    if target is None:
        raise ValueError(
            f"invalid plan transition: state={record.state.value!r} event={event!r}"
        )
    record.history.append((event, target.value))
    record.state = target
    if reason:
        record.reason = str(reason)
    return record


# ── 进程内计划簿（不新表；跨 SessionService / 路由观察器共享） ───────────


class PlanStore:
    """按 session 记录 plan 生命周期（线程安全，够用即可）。"""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._plans: dict[str, PlanRecord] = {}
        self._by_session: dict[str, list[str]] = {}

    def begin_turn(
        self,
        session_id: str,
        message_id: str,
        answer: str,
    ) -> Optional[PlanRecord]:
        """记录一个 plan 模式回合的产出（计划或普通回答）。

        返回 None 仅当 answer 为空（无可判定内容）。
        同一 message_id 重复观察（sink 重放）幂等返回原记录。
        """
        text = answer or ""
        if not text.strip():
            return None
        with self._lock:
            for existing in self._plans.values():
                if (
                    existing.session_id == session_id
                    and existing.message_id == message_id
                ):
                    return existing
            plan_text = extract_plan(text)
            record = PlanRecord(
                plan_id=uuid.uuid4().hex[:12],
                session_id=session_id,
                message_id=message_id,
                plan_text=plan_text or "",
                summary=summarize_plan(plan_text or text),
                state=PlanState.DRAFTING,
            )
            transition_plan(record, "draft" if plan_text else "ordinary")
            self._plans[record.plan_id] = record
            self._by_session.setdefault(session_id, []).append(record.plan_id)
            return record

    def get(self, plan_id: str) -> Optional[PlanRecord]:
        with self._lock:
            return self._plans.get(plan_id)

    def records(self, session_id: str) -> list[PlanRecord]:
        with self._lock:
            ids = list(self._by_session.get(session_id, []))
            return [self._plans[i] for i in ids if i in self._plans]

    def transition(self, plan_id: str, event: str, *, reason: str = "") -> PlanRecord:
        with self._lock:
            record = self._plans.get(plan_id)
            if record is None:
                raise KeyError(f"unknown plan_id: {plan_id!r}")
            return transition_plan(record, event, reason=reason)

    def consume_approved(self, session_id: str) -> Optional[PlanRecord]:
        """取出该会话最近一条已批准计划（一次性）并迁移到 executing。"""
        with self._lock:
            for plan_id in reversed(self._by_session.get(session_id, [])):
                record = self._plans.get(plan_id)
                if record is None:
                    continue
                if record.state is PlanState.APPROVED and not record.consumed:
                    transition_plan(record, "consume")
                    record.consumed = True
                    return record
        return None

    def reset(self) -> None:
        with self._lock:
            self._plans.clear()
            self._by_session.clear()


_DEFAULT_STORE = PlanStore()


def get_plan_store() -> PlanStore:
    return _DEFAULT_STORE


def reset_plan_store() -> None:
    """测试用：清空进程内计划簿。"""
    _DEFAULT_STORE.reset()


def begin_plan_turn(session_id: str, message_id: str, answer: str) -> Optional[PlanRecord]:
    return _DEFAULT_STORE.begin_turn(session_id, message_id, answer)


def consume_approved_plan(session_id: str) -> Optional[PlanRecord]:
    return _DEFAULT_STORE.consume_approved(session_id)


def record_plan_outcome(plan_id: str, event: str, *, reason: str = "") -> PlanRecord:
    return _DEFAULT_STORE.transition(plan_id, event, reason=reason)


# ── 审批等待（复用 PermissionGateway，async 上下文） ─────────────────────


def _gateway_accepts_timeout(gateway: Any) -> bool:
    try:
        params = inspect.signature(gateway.request).parameters
    except (TypeError, ValueError):
        return False
    return "timeout" in params or any(
        p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values()
    )


async def request_plan_approval(
    gateway: Any,
    record: PlanRecord,
    *,
    timeout: Optional[float] = None,
) -> PlanRecord:
    """为 pending_review 计划阻塞等审批，并把结果写入状态机。

    - gateway 不可用 ⇒ no_channel（fail-closed，不调用任何执行入口）；
    - allow ⇒ approved；deny ⇒ rejected；
    - 网关超时（响应 reason 含 timeout / wait_for 超时）⇒ expired；
    - 通道异常 ⇒ rejected（失败关闭，不执行）。
    """
    if record.state is not PlanState.PENDING_REVIEW:
        return record
    if gateway is None or not callable(getattr(gateway, "request", None)):
        return transition_plan(record, "no_channel", reason="no approval gateway")

    from agentnodes.kernel.permission.schema import (
        PermissionAction,
        PermissionDecision,
    )

    effective_timeout = default_approval_timeout() if timeout is None else float(timeout)
    args = {
        "plan_id": record.plan_id,
        "message_id": record.message_id,
        "summary": record.summary,
        "__session_id__": record.session_id,
        "__tool_name__": "plan",
    }
    decision = PermissionDecision(
        action=PermissionAction.ASK,
        target=record.summary or record.plan_id,
    )
    kwargs: dict[str, Any] = {
        "tool_call_id": plan_request_id(record.plan_id),
        "tool_name": "plan",
        "args": args,
        "decision": decision,
    }
    if _gateway_accepts_timeout(gateway):
        kwargs["timeout"] = effective_timeout
    try:
        response = await gateway.request(**kwargs)
    except asyncio.TimeoutError:
        return transition_plan(record, "timeout", reason="plan approval timed out")
    except Exception as exc:  # noqa: BLE001 — 审批通道故障必须 fail-closed，不执行
        logger.warning("plan approval channel failed for %s: %s", record.plan_id, exc)
        return transition_plan(record, "reject", reason=f"review channel error: {exc}")

    action = getattr(response, "action", None)
    action_value = str(getattr(action, "value", action) or "").strip().lower()
    reason = str(getattr(response, "reason", "") or "")
    if action_value == "allow":
        return transition_plan(record, "approve", reason=reason)
    if "timeout" in reason.lower():
        return transition_plan(record, "timeout", reason=reason)
    return transition_plan(record, "reject", reason=reason)


def emit_plan_drafted(
    emit: Optional[Callable[[str, str, dict[str, Any]], None]],
    record: PlanRecord,
) -> None:
    """emit plan.drafted（只扩字段；失败不阻断主流程）。"""
    if emit is None:
        return
    try:
        emit(record.session_id, "plan.drafted", record.to_event_payload())
    except Exception as exc:  # noqa: BLE001 —— plan.drafted 观测事件发射失败只 warning：不阻断回合主流程
        logger.warning("plan.drafted emit failed: %s", exc)


def observe_plan_answer(
    *,
    session_id: str,
    message_id: str,
    answer: str,
    gateway: Any,
    emit: Optional[Callable[[str, str, dict[str, Any]], None]] = None,
    timeout: Optional[float] = None,
) -> Optional[PlanRecord]:
    """同步观察入口（Gateway sink / 路由用）：登记计划并在后台等审批。

    - 普通回答（closed）⇒ 不 emit、不请求审批，返回 closed 记录；
    - 无审批通道 ⇒ 立刻 no_channel（fail-closed），emit plan.drafted；
    - 有通道 ⇒ emit plan.drafted（pending_review），后台 daemon 线程
      以独立事件循环 await 网关响应；响应到达后状态机自动落到
      approved / rejected / expired。下一轮发送时由 consume_approved_plan 消费。
    """
    record = begin_plan_turn(session_id, message_id, answer)
    if record is None or record.state is PlanState.CLOSED:
        return record
    if gateway is None or not callable(getattr(gateway, "request", None)):
        if record.state is PlanState.PENDING_REVIEW:
            transition_plan(record, "no_channel", reason="no approval gateway")
        emit_plan_drafted(emit, record)
        return record
    emit_plan_drafted(emit, record)

    def _wait() -> None:
        try:
            asyncio.run(
                request_plan_approval(gateway, record, timeout=timeout)
            )
        except Exception as exc:  # noqa: BLE001 — 后台审批线程不得抛出无人接
            logger.warning("plan approval background task failed: %s", exc)

    threading.Thread(
        target=_wait, name=f"plan-review-{record.plan_id}", daemon=True
    ).start()
    return record


__all__ = [
    "APPROVED_PLAN_INSTRUCTION",
    "NO_CHANNEL_NOTE",
    "PLAN_EVENTS",
    "PLAN_KEY_PREFIX",
    "PlanRecord",
    "PlanState",
    "PlanStore",
    "TERMINAL_STATES",
    "TRANSITIONS",
    "apply_approved_plan",
    "begin_plan_turn",
    "consume_approved_plan",
    "default_approval_timeout",
    "emit_plan_drafted",
    "extract_plan",
    "get_plan_store",
    "is_plan_request_id",
    "observe_plan_answer",
    "plan_id_from_request_id",
    "plan_request_id",
    "record_plan_outcome",
    "render_approved_plan_prefix",
    "request_plan_approval",
    "reset_plan_store",
    "summarize_plan",
    "transition_plan",
]

"""Permission gateway — async handshake between tool execution and the
frontend SSE response.

Lifecycle:
    tool.ainvoke(...)
      evaluator -> ASK
        -> gateway.request(tool_call_id, ...)  # creates Future
           -> SSE emit 'permission_request'
           -> await asyncio.Future (set by respond())
        <- gateway.respond(tool_call_id, action, permanent)
      evaluate permanent -> save_rule()
      continue (allow) / raise (deny) / raise (reject)

The gateway is per-process. Two pending requests for the same
``tool_call_id`` is treated as a programmer error (the second
``respond`` raises).
"""

from __future__ import annotations

import asyncio
import logging
import time
from pathlib import Path
from typing import Any, Callable, Protocol, runtime_checkable

from agentnodes.kernel.permission.evaluator import PermissionEvaluator
from agentnodes.kernel.permission.rules_io import DEFAULT_RULES_PATH, load_rules, save_rule
from agentnodes.kernel.permission.schema import (
    MODE_PRESETS,
    PermissionAction,
    PermissionDecision,
    PermissionMode,
    PermissionResponse,
    PermissionRule,
)

logger = logging.getLogger(__name__)


# ── Default handshake parameters ──
DEFAULT_TIMEOUT_S: float = 300.0  # 5 min — matches opencode defaults


def _ruleset_for_mode(
    mode: str | PermissionMode, rules_path: Path
) -> list[PermissionRule]:
    """模式预设 + 用户 YAML 叠加（批次 6）。

    预设在前、用户规则在后 —— last-match-wins 让用户能覆盖预设的
    allow/ask/deny；hard_deny 独立本表之外（evaluator 构造），
    任何来源都改不了（P1 修复的落点）。
    """
    preset = MODE_PRESETS[PermissionMode.from_value(mode).value]
    return [*preset, *load_rules(rules_path)]


# ── Event hook signature: gateway -> SSE / TUI ──
# (tool_call_id, decision, args) -> None
RequestHook = Callable[[str, PermissionDecision, dict[str, Any]], None]

# ── Result hook signature: gateway -> SSE / TUI（M2-B / A3-G5，2026-12-01）──
# (tool_call_id, action, reason, owner_session_id) -> None
# 三个终态触发：用户 respond / 超时自动 DENY / cancel_pending 清理。
# 用途：PERMISSION_RESULT 事件此前**已注册但零 emit**（event_v2.py:116），
# 前端收不到审批结果，无法可靠撤掉审批对话框。
ResultHook = Callable[[str, str, str, str], None]

# ── Persistence port（M2-C / D3=a，2026-12-01）─────────────────────
# 审批请求全历史落库的端口。实现由 composition 注入（SQLite 自管短连接）；
# 缺省 None = 不持久化（CLI/测试零影响）。全部 best-effort：实现内部
# 吞异常记 warning——持久化失败绝不能打断审批流程本身。
@runtime_checkable
class PermissionPersister(Protocol):
    def on_created(self, entry: dict[str, Any]) -> None:
        """ASK 挂起时 INSERT pending 行（entry 含脱敏 args）。"""
        ...

    def on_resolved(
        self,
        tool_call_id: str,
        *,
        action: str,
        reason: str,
        permanent: bool,
        source: str,
    ) -> None:
        """终态 UPDATE：source ∈ {user, timeout, cancelled}。"""
        ...

    def recover_pending(self) -> int:
        """启动 sweep：遗留 pending → interrupted。返回行数。"""
        ...


class PermissionGateway:
    """Tracks pending permission requests keyed by ``tool_call_id``.

    The gateway owns the ``PermissionEvaluator`` so adding a new rule
    via ``respond(permanent=True)`` immediately affects subsequent
    calls in the same session.
    """

    def __init__(
        self,
        rules_path: Path = DEFAULT_RULES_PATH,
        evaluator: PermissionEvaluator | None = None,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        on_request: RequestHook | None = None,
        *,
        mode: str | PermissionMode = PermissionMode.default(),
        interactive: bool = True,
        on_result: ResultHook | None = None,
        persister: PermissionPersister | None = None,
    ) -> None:
        if evaluator is None:
            # 批次 6：模式预设 + 用户 YAML 叠加（load_rules 在 _load_ruleset）
            # hard_deny 独立于 ruleset，构造在 evaluator 内部。
            evaluator = PermissionEvaluator(
                ruleset=_ruleset_for_mode(mode, rules_path),
                interactive=interactive,
                on_decision=lambda d: logger.info(
                    "permission: %s %s -> %s%s",
                    d.get("tool"), d.get("target"), d.get("action"),
                    " [HARD]" if d.get("hard") else "",
                ),
            )
        self._evaluator = evaluator
        self._rules_path = rules_path
        self._timeout_s = timeout_s
        self._on_request = on_request
        self._on_result = on_result
        self._persister = persister
        self._mode = PermissionMode.from_value(mode)
        # tool_call_id -> (Future[PermissionResponse], owner session_id)
        self._pending: dict[str, tuple[asyncio.Future[PermissionResponse], str]] = {}
        # In-memory request details for CURRENTLY pending handshakes. The
        # SQLite persister is best-effort; recovery queries use this snapshot
        # so a waiting request is visible even if persistence failed. Removed
        # when the request leaves _pending (respond/timeout/cancel).
        self._pending_meta: dict[str, dict[str, Any]] = {}
        # Audit log: every ASK response is recorded for debugging.
        self._history: list[dict[str, Any]] = []

    # ── Read-only accessors ─────────────────────────────────────

    @property
    def evaluator(self) -> PermissionEvaluator:
        return self._evaluator

    @property
    def pending(self) -> dict[str, tuple[asyncio.Future[PermissionResponse], str]]:
        """快照：tool_call_id → (future, owner session_id)（M2-B 起为元组）。"""
        return dict(self._pending)

    @property
    def history(self) -> list[dict[str, Any]]:
        return list(self._history)

    @property
    def persister(self) -> PermissionPersister | None:
        """M2-C：持久化端口（composition 注入；None = 不持久化）。"""
        return self._persister

    # ── Lifecycle ──────────────────────────────────────────────

    def reload_rules(self, rules: list[PermissionRule]) -> None:
        """Replace the active ruleset (e.g. after the user edits the
        YAML file from settings)."""
        self._evaluator.reload(rules)

    async def request(
        self,
        *,
        tool_call_id: str,
        tool_name: str,
        args: dict[str, Any],
        decision: PermissionDecision,
        timeout: float | None = None,
    ) -> PermissionResponse:
        """Block until the user responds. Returns the response.

        On timeout, returns DENY with permanent=False — the agent loop
        surfaces this as a tool error and the user can retry manually.
        timeout: per-request override (None = gateway default); G13 plan uses
        AGENTNODES_PLAN_APPROVAL_TIMEOUT through this parameter.
        """
        effective_timeout = self._timeout_s if timeout is None else float(timeout)
        if tool_call_id in self._pending:
            # Programmer error — the same tool_call_id should never
            # produce two pending requests.
            raise RuntimeError(
                f"duplicate permission request for tool_call_id={tool_call_id}",
            )

        loop = asyncio.get_event_loop()
        future: asyncio.Future[PermissionResponse] = loop.create_future()
        # P5-5①: record the owning session so the respond endpoint can
        # enforce ownership (the args payload carries __session_id__,
        # stashed by the tool executor for exactly this SSE-hook reason).
        session_id = str(args.get("__session_id__", "") or "")
        self._pending[tool_call_id] = (future, session_id)
        from datetime import datetime, timezone
        self._pending_meta[tool_call_id] = {
            "session_id": session_id,
            "tool_name": tool_name,
            "target": decision.target,
            "pattern": decision.pattern,
            "args": _safe_args(args),
            "created_at": datetime.now(timezone.utc).isoformat(),
        }

        # M2-C：pending 行落库（best-effort——持久化失败不打断审批）。
        if self._persister is not None:
            try:
                self._persister.on_created({
                    "tool_call_id": tool_call_id,
                    "session_id": session_id,
                    "tool_name": tool_name,
                    "target": decision.target,
                    "pattern": decision.pattern,
                    "args": _safe_args(args),
                })
            except Exception as exc:  # noqa: BLE001  审批持久化 on_created 失败只 warning：请求已建立，持久化是旁路
                logger.warning("permission persister on_created failed: %s", exc)

        # Fire the SSE / UI hook so the user knows there's a prompt.
        if self._on_request is not None:
            try:
                self._on_request(tool_call_id, decision, args)
            except Exception as exc:  # noqa: BLE001  on_request 钩子失败只 warning：钩子是通知，不影响审批请求生成
                logger.warning("permission on_request hook failed: %s", exc)

        started = time.monotonic()
        source = "user"
        try:
            response = await asyncio.wait_for(
                future, timeout=effective_timeout,
            )
        except asyncio.TimeoutError:
            source = "timeout"
            response = PermissionResponse(
                action=PermissionAction.DENY,
                permanent=False,
                reason=f"timeout after {effective_timeout:.0f}s",
            )
        finally:
            self._pending.pop(tool_call_id, None)
            self._pending_meta.pop(tool_call_id, None)
            self._history.append(
                {
                    "tool_call_id": tool_call_id,
                    "tool_name": tool_name,
                    "args": _safe_args(args),
                    "decision_pattern": decision.pattern,
                    "response_action": (
                        response.action.value
                        if "response" in locals() else "timeout"
                    ),
                    "permanent": (
                        response.permanent
                        if "response" in locals() else False
                    ),
                    "elapsed_s": round(time.monotonic() - started, 3),
                },
            )

        # M2-B：cancel_pending 收敛的 future 带 reason="cancelled"——source 归类。
        if source == "user" and response.reason == "cancelled":
            source = "cancelled"

        if response.permanent:
            self._persist(response, tool_name, decision, args)

        # M2-C：终态落库（唯一出口——与 PERMISSION_RESULT emit 同点，防重复）。
        if self._persister is not None:
            try:
                self._persister.on_resolved(
                    tool_call_id,
                    action=response.action.value,
                    reason=response.reason,
                    permanent=response.permanent,
                    source=source,
                )
            except Exception as exc:  # noqa: BLE001  on_resolved 持久化失败只 warning：审批结果已定，持久化是旁路
                logger.warning("permission persister on_resolved failed: %s", exc)

        # M2-B：审批终态通知（PERMISSION_RESULT 事件此前零 emit）。
        self._fire_result(tool_call_id, response.action.value, response.reason, session_id)

        return response

    def _fire_result(
        self,
        tool_call_id: str,
        action: str,
        reason: str,
        session_id: str,
    ) -> None:
        """触发 on_result hook（失败不影响审批流程本身）。"""
        if self._on_result is None:
            return
        try:
            self._on_result(tool_call_id, action, reason or "", session_id or "")
        except Exception as exc:  # noqa: BLE001 — on_result 钩子失败只 warning：钩子失败不影响审批判定
            logger.warning("permission on_result hook failed: %s", exc)

    def cancel_pending(self, session_id: str, reason: str = "cancelled") -> int:
        """取消该会话所有待批请求（M2-B / A3-G5，2026-12-01）。

        run 被取消时，挂在审批握手上的 future 原本会一直等到 300s 超时
        （用户已不在那个对话框里）；这里把匹配 owner 的 future 直接置为
        DENY(reason)，``await_request`` 立即返回 → 工具走既有
        ``PermissionDeniedError`` 失败路径 → run 在节点边界干净收尾。

        **跨线程安全**（真机验证发现）：审批 future 活在**工具执行所在的
        事件循环**（gateway consumer daemon 线程），而 ``/cancel`` 端点跑
        在 uvicorn 主循环——直接 ``future.set_result()`` 跨 loop 不唤醒等待者
        （await 挂到超时）。这里按 loop 归属分派：同 loop 直接 set，跨 loop
        走 ``call_soon_threadsafe``。

        幂等：无匹配返回 0；重复调用不重复触发钩子（条目已 pop）。
        返回清理条数。
        """
        if not session_id:
            return 0
        cleared = 0
        for tool_call_id, entry in list(self._pending.items()):
            owner = entry[1] if isinstance(entry, tuple) else ""
            if owner != session_id:
                continue
            future = entry[0] if isinstance(entry, tuple) else entry
            self._pending.pop(tool_call_id, None)
            self._pending_meta.pop(tool_call_id, None)
            if not future.done():
                self._resolve_future_threadsafe(future, PermissionResponse(
                    action=PermissionAction.DENY,
                    permanent=False,
                    reason=reason,
                ))
                cleared += 1
            # **不在此 emit**：终态通知的唯一出口是 ``await_request`` 收尾
            # （它拿到权威的 response）。这里再 emit 一次会让前端收到
            # 重复的 permission_result（真机实测每次 cancel 两条）。
        if cleared:
            logger.info(
                "permission: cancelled %d pending request(s) for session %s",
                cleared, session_id,
            )
        return cleared

    @staticmethod
    def _resolve_future_threadsafe(
        future: "asyncio.Future[PermissionResponse]",
        response: PermissionResponse,
    ) -> None:
        """在 future 所属事件循环上设置结果（跨 loop 用 call_soon_threadsafe）。"""
        try:
            loop = future.get_loop()
        except Exception:  # noqa: BLE001 — 拿不到 loop 就退化为直接 set
            loop = None
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if loop is None or loop is running:
            future.set_result(response)
            return
        try:
            loop.call_soon_threadsafe(future.set_result, response)
        except RuntimeError:
            # loop 已关闭（工具线程已退出）——直接 set 不会有人等，但不留悬挂
            if not future.done():
                future.set_result(response)

    def respond(
        self,
        tool_call_id: str,
        response: PermissionResponse,
    ) -> bool:
        """Front-end reply. Returns True if a pending request was
        resolved; False when the id is unknown (already timed out
        or answered).

        **跨线程安全**（M2-B 真机验证发现）：future 活在工具执行所在的
        事件循环（consumer daemon 线程），respond 来自 uvicorn 主循环——
        直接 set_result 不唤醒等待者。统一走
        :meth:`_resolve_future_threadsafe`。
        """
        entry = self._pending.get(tool_call_id)
        if entry is None:
            return False
        future = entry[0] if isinstance(entry, tuple) else entry
        if future.done():
            return False
        self._resolve_future_threadsafe(future, response)
        return True

    def pending_requests(self, session_id: str | None = None) -> list[dict[str, Any]]:
        """Read-only snapshot of requests that are STILL awaiting a decision.

        Used by replay/reload recovery when the SQLite persister (best-effort)
        missed a pending row. Entries with a completed future or already
        removed from _pending are never returned; resolved historical requests
        cannot be resurrected here.
        """
        out: list[dict[str, Any]] = []
        for tool_call_id, entry in list(self._pending.items()):
            future = entry[0] if isinstance(entry, tuple) else entry
            owner = entry[1] if isinstance(entry, tuple) else ""
            if future.done():
                continue
            if session_id is not None and owner != session_id:
                continue
            meta = self._pending_meta.get(tool_call_id)
            if not meta:
                continue
            out.append({
                "tool_call_id": tool_call_id,
                "session_id": owner or meta.get("session_id", ""),
                "tool_name": meta.get("tool_name", ""),
                "target": meta.get("target", ""),
                "pattern": meta.get("pattern", ""),
                "args": dict(meta.get("args") or {}),
                "status": "pending",
                "action": None,
                "reason": None,
                "permanent": None,
                "source": None,
                "created_at": meta.get("created_at"),
                "resolved_at": None,
            })
        out.sort(key=lambda item: str(item.get("created_at") or ""), reverse=True)
        return out

    def owner_session_of(self, tool_call_id: str) -> str | None:
        """P5-5①: the session that raised this pending request, or None."""
        entry = self._pending.get(tool_call_id)
        if entry is None:
            return None
        if isinstance(entry, tuple):
            return entry[1] or None
        return None

    # ── Internals ──────────────────────────────────────────────

    def _persist(
        self,
        response: PermissionResponse,
        tool_name: str,
        decision: PermissionDecision,
        args: dict[str, Any],
    ) -> None:
        # P1-20：永久规则带属主（会话属主 user_id）——共享 evaluator 只对该用户生效；
        # 无会话上下文 / 查不到属主时为 ""（全局规则，兼容 CLI/单用户路径）。
        owner = ""
        session_id = str(args.get("__session_id__", "") or "")
        if session_id:
            try:
                from agentnodes.kernel.session.db import get_session_owner

                owner = get_session_owner(session_id)
            except Exception:  # noqa: BLE001 — 属主查询失败按全局/匿名作用域落盘，不阻断持久化
                owner = ""
        rule = PermissionRule(
            permission=tool_name,
            pattern=decision.pattern,
            action=response.action,
            owner=owner,
        )
        try:
            save_rule(rule, self._rules_path)
            # Make the new rule effective immediately for sibling
            # tool calls in the same session（evaluator 按 owner 过滤，不串用户）。
            self._evaluator.add_rule(rule)
            logger.info(
                "permission: persisted permanent %s for %s pattern=%s owner=%s",
                response.action.value, tool_name, decision.pattern, owner or "<global>",
            )
        except Exception as exc:  # noqa: BLE001  永久规则持久化失败只 warning：本次规则未落地，不因存储故障打断审批
            logger.warning("permission rule persist failed: %s", exc)


def _safe_args(args: dict[str, Any]) -> dict[str, Any]:
    """Truncate big fields before logging the request."""
    out: dict[str, Any] = {}
    for k, v in args.items():
        s = repr(v)
        out[k] = s[:120] + "…" if len(s) > 120 else v
    return out

"""SubAgentTool — delegate focused subtasks to a lightweight sub-agent.

Constraints (enforced):
    1. Sub-agents cannot call SubAgentTool (no nested delegation).
    2. Parent agent may spawn at most MAX_SUBAGENTS per turn.
       Excess calls return an actionable error.
    3. ``isolation="worktree"`` runs the child in its own git worktree (a
       "lease") instead of the parent workspace; the main workspace is then
       untouched by the child.
    4. Child agents inherit the parent permission evaluator and gateway;
       delegation fails closed if the evaluator is absent.

The sub-agent runs via the unified AgentExecutor (AgentLoop) and returns
the answer as a tool result to the parent agent.

阶段 5 批②（2026-12-14）在这里落地的四件事：

* **D-b 修复**：子 agent 的工具面 =「父集 − task」。此前 ``plugin.tools``
  传的是空元组 ⇒ ``allowed_tools=[]`` ⇒ ``_resolve_tool_registry`` 返回空
  registry ⇒ 真实子 agent **一个工具都没有**（既有测试全部 patch 掉了
  ``AgentExecutor.execute``，所以这个洞从未暴露）。
* **内联 system prompt**：子 agent 的 id 是随机 ``sub-<hex>``，
  ``.prompts/`` 下没有同名模板；不给内联 prompt 时 ``_exec_llm`` 的 prompt
  闸会让真实委派**当场失败**（批② 开工前的实测结论）。
* **isolation / label**：两个可选参数，默认 ``none`` ⇒ 行为与改动前逐字
  一致。同一轮里多支 ``isolation="worktree"`` 的委派由 ``loop/tools.py``
  并行调度（上限 ``AGENTNODES_WORKTREE_MAX_PARALLEL``，默认 4）。
* **事件只扩字段**：``subagent_started`` / ``subagent_completed`` /
  ``subagent_failed`` 增 ``isolation`` / ``label`` / ``lease_id`` /
  ``worktree`` / ``changed_files`` —— **不新增事件类型**（前端零改动）。

阶段 5 批③（2026-12-14）在这里落地的两件事：

* **归并**：子 agent 成功且有改动 ⇒ ``kernel/agent/worktree/merge.py`` 走阶段 4 的
  变更集审阅闸（路线 A：工具内 ``_run_coro_in_sync`` 阻塞等闸），批准后按三段落盘
  落主工作区。失败 / 冲突 / 被拒 ⇒ lease 保留现场（TTL 24h），成功 ⇒ 即删。
* **回执如实**：tool_result 增 ``merged`` / ``conflicts`` / ``merge_status`` /
  ``change_set_id`` / ``lease_retained``；模型据此判断「改动是否已落主工作区」。
"""

from __future__ import annotations

import json
import logging
import uuid
from pathlib import Path
from typing import Any

from agentnodes.foundation.llm.config import LLMConfig
from agentnodes.kernel.agent.tools.core import EFFECT_FS, BaseTool, ToolRegistry

logger = logging.getLogger(__name__)

MAX_SUBAGENTS = 5

#: 默认：在父工作区委派（与改动前完全一致，也是整套设计的回退开关）。
ISOLATION_NONE = "none"
#: 每支一个独立 git worktree（``<ws>/.agentnodes/worktrees/<lease_id>``）。
ISOLATION_WORKTREE = "worktree"
ISOLATION_MODES = (ISOLATION_NONE, ISOLATION_WORKTREE)

#: 子 agent 的系统提示词（内联下发，见模块 docstring 第二条）。
#: 措辞刻意与父 agent 不同：子 agent 没有 goal/memory 注入、没有审批通道，
#: 所以要求它「只用手上的工具、只写相对路径、汇报改了哪些文件」。
SUBAGENT_SYSTEM_PROMPT = (
    "你是一个专注的子 agent。根据给定的任务独立完成工作，"
    "使用可用工具读取数据、运行分析、生成报告。\n"
    "回复简洁，直接给出结果。\n\n"
    "边界：\n"
    "- 无法再次委派（你的工具集里没有 task）。\n"
    "- 文件路径一律相对于当前工作区，不要拼绝对路径。\n"
    "- 改完文件要在最终回复里列出改了哪些路径。"
)


def _reserve_slot(count_ref: Any, lock: Any) -> str | None:
    """占一个委派槽位；超限返回 actionable error，占成功返回 None。

    并行调度（阶段 5 批②）下「读 → 判上限 → 写」必须是原子段：两支同时读到
    4 会各自放行，第 6 支就挤过 MAX_SUBAGENTS。锁由 ``AgentLoop`` 随
    ``_subagent_count_ref`` 一起注入；没有锁时退回单线程语义（测试里的裸调用）。
    """

    def _try() -> str | None:
        current = count_ref[0]
        if current >= MAX_SUBAGENTS:
            return (
                f"单次最多委派 {MAX_SUBAGENTS} 个子任务（已达上限）。"
                "更多任务请使用工作流执行（/study 命令），"
                "或减少委派数量。"
            )
        count_ref[0] = current + 1
        return None

    if lock is None:
        return _try()
    with lock:
        return _try()


def _isolation_of(kwargs: dict[str, Any]) -> str:
    """规整 ``isolation`` 参数（缺省 / 空 ⇒ none；大小写不敏感）。"""
    return str(kwargs.get("isolation") or ISOLATION_NONE).strip().lower()


def _forward_event(
    emit_event: Any,
    agent_id: str,
    message_id: str | None,
    event_type: str,
    data: dict[str, Any],
) -> None:
    """Forward a child agent event as a subagent_* SSE event.

    ``subagent_started`` / ``subagent_completed`` / ``subagent_failed`` are
    passed through as-is; child events (tool_call / tool_result / text_delta)
    are namespaced with the ``subagent_`` prefix.
    """
    if emit_event is None:
        return
    mapped = event_type
    if event_type in ("tool_call", "tool_result", "text_delta"):
        mapped = f"subagent_{event_type}"
    emit_event(mapped, {
        "agent_id": agent_id,
        "message_id": message_id,
        **data,
    })


class SubAgentTool(BaseTool):
    """委派子任务给专注的子 agent，获取结果后继续。

    # ── 工具说明书 ──────────────────────────────
    # 版本: 1.0.0
    # 变更: v1.0.0 新增 (SubAgentTool 委派机制)
    #
    # ## 用途
    # 将独立子任务委派给子 agent。子 agent 运行一个轻量的 ReAct 循环
    # (AgentExecutor → AgentLoop), 拥有独立工具白名单（不含 delegate_to_agent），
    # 可读写文件、跑回测、调用因子分析等工具。结果作为工具返回值交回父 agent。
    #
    # ## 参数
    # - task: 子任务详细描述 (必填) — 包含目标、约束、期望输出格式
    # - tools: 可选工具白名单 (数组) — 限制子 agent 可用工具
    # - max_iterations: 子 agent 最大推理轮次 (默认 10, 上限 20)
    #
    # ## 示例
    # {"task": "分析 momentum_20_60 因子的 IC 衰减, 输出摘要报告"}
    #
    # ## 边界
    # - 子 agent 不能再次调用 delegate_to_agent (禁止嵌套委派)
    # - 父 agent 单次执行最多委派 MAX_SUBAGENTS 个 (默认 5)
    # - 超过上限拒绝执行, 提示使用工作流路径 (/study)
    #
    # ## 错误处理范式
    # - 缺 task → error + 提示必填参数
    # - 超委派上限 → error + 提示切换工作流执行
    # - 子 agent 失败 → error + 透传子 agent 错误信息
    #
    # ## 相关工具
    # 子 agent 内部可用: read, write, shell, websearch 等
    # ─────────────────────────────────────────────
    """

    name = "task"
    category = "agent"
    # Sub-agents may write files / run backtests → treated as a write tool
    # (serial execution; avoids count-ref races in parallel dispatch).
    effects = frozenset({EFFECT_FS})
    description = (
        "委派一个独立的子任务给专注的子 agent。子 agent 拥有独立的推理循环，"
        "可读写文件、运行回测、调用因子分析等工具。适合需要独立思考或多步操作"
        "的子任务。结果会作为文本返回。"
    )
    parameters = {
        "type": "object",
        "properties": {
            "task": {
                "type": "string",
                "description": (
                    "子任务的详细描述。应包含足够的上下文让子 agent 独立完成工作，"
                    "例如目标、约束条件、期望的输出格式等。"
                ),
            },
            "tools": {
                "type": "array",
                "items": {"type": "string"},
                "description": (
                    "可选的工具白名单。如果指定，子 agent 只能使用这些工具。"
                    "不指定则使用全部可用工具（不含 delegate_to_agent）。"
                ),
            },
            "toolset": {
                "type": "string",
                "description": (
                    "命名工具集（A6）：minimal/chat/coder/explorer/"
                    "strategist/critic 等。与 tools 二选一，tools 优先。"
                ),
            },
            "max_iterations": {
                "type": "integer",
                "description": "子 agent 最大推理轮次（默认 10，最大 20）。",
                "default": 10,
            },
            "budget_max_tokens": {
                "type": "integer",
                "description": "子任务 token 预算（继承/限制父运行，默认不限）。",
            },
            "budget_max_seconds": {
                "type": "number",
                "description": "子任务时间预算（秒）。",
            },
            "isolation": {
                "type": "string",
                "enum": list(ISOLATION_MODES),
                "default": ISOLATION_NONE,
                "description": (
                    "隔离方式。none（默认）= 在父工作区委派，与改动前一致；"
                    "worktree = 每支一个独立的 git worktree，子 agent 的写入"
                    "不会落到主工作区（改动留在 lease 里等归并审阅）。"
                    "同一轮里多支 worktree 委派会并行执行。"
                ),
            },
            "label": {
                "type": "string",
                "description": "可选短标签，随 subagent_* 事件带出，便于区分并行分支。",
            },
        },
        "required": ["task"],
    }

    def _build_child_registry(
        self,
        parent_registry: ToolRegistry | None,
        tools_whitelist: list[str] | None,
    ) -> ToolRegistry:
        """子 agent 的工具面：【父集 − task】再按白名单收窄。

        **D-b**：这条路的返回值就是子 agent 的真实工具面 —— 改动前 execute 只把
        ``tools_whitelist`` 塞进 ``plugin.tools``，没给白名单时是空元组，
        ``_resolve_tool_registry`` 据此返回**空 registry**，子 agent 一个工具
        都没有。现在 execute 用本函数的结果同时填 ``plugin.tools`` 与
        ``node.tools_override``，两者与 registry 名字一致。

        无父 registry 注入时退回完整默认集（仍然排除 task）：这是独立调用
        （脚本 / 测试）的兜底，不是生产路径。
        """
        from agentnodes.kernel.agent.tools.core import ToolRegistry as TR

        source = parent_registry
        if source is None:
            from agentnodes.kernel.agent.builtin_tools import build_default_registry

            source = build_default_registry()

        filtered = TR()
        for t_name, t_obj in source._tools.items():
            if t_name != "task":
                filtered.register(t_obj)
        if tools_whitelist is not None:
            wl_registry = TR()
            for t_name in tools_whitelist:
                t = filtered.get(t_name)
                if t is not None:
                    wl_registry.register(t)
            filtered = wl_registry
        return filtered

    def execute(self, **kwargs: Any) -> str:
        """Execute delegation — runs AgentExecutor in this thread."""
        # Extract params
        task = kwargs.get("task", "")
        if not task:
            return json.dumps(
                {"status": "error", "error": "missing required parameter 'task'"},
                ensure_ascii=False,
            )

        isolation = _isolation_of(kwargs)
        if isolation not in ISOLATION_MODES:
            return json.dumps(
                {
                    "status": "error",
                    "error": (
                        f"未知的 isolation={isolation!r}；"
                        f"可选值：{list(ISOLATION_MODES)}"
                    ),
                },
                ensure_ascii=False,
            )
        parent_ctx = kwargs.get("ctx")
        permission_evaluator = getattr(
            parent_ctx, "permission_evaluator", None,
        )
        if permission_evaluator is None:
            return json.dumps({
                "status": "error",
                "error": (
                    "Sub-agent execution requires the parent permission evaluator"
                ),
            }, ensure_ascii=False)
        permission_gateway = getattr(parent_ctx, "permission_gateway", None)
        label = str(kwargs.get("label") or "")[:80]

        tools_whitelist: list[str] | None = kwargs.get("tools")
        toolset_name: str | None = kwargs.get("toolset")
        if tools_whitelist is None and toolset_name:
            from agentnodes.kernel.agent.tools.toolsets import resolve_toolset

            tools_whitelist = resolve_toolset(toolset_name)
        max_iterations = min(kwargs.get("max_iterations", 10), 20)
        budget_max_tokens = kwargs.get("budget_max_tokens")
        budget_max_seconds = kwargs.get("budget_max_seconds")

        # Emit event helpers
        emit_event = kwargs.get("emit_event")
        message_id = kwargs.get("message_id")
        workspace = kwargs.get("workspace")
        session_id = kwargs.get("session_id")
        subagent_count_ref = kwargs.get("_subagent_count_ref")

        # ── Count limit（并行调度下必须原子占位）──────────────────
        if subagent_count_ref is not None:
            refusal = _reserve_slot(
                subagent_count_ref, kwargs.get("_subagent_count_lock"),
            )
            if refusal is not None:
                return json.dumps(
                    {"status": "error", "error": refusal},
                    ensure_ascii=False,
                )

        agent_id = f"sub-{uuid.uuid4().hex[:8]}"
        parent_workspace = Path(workspace) if workspace else Path.cwd()

        # ── lease（只有 isolation=worktree 才建）──────────────────
        coordinator = None
        lease = None
        if isolation == ISOLATION_WORKTREE:
            try:
                from agentnodes.kernel.agent.worktree import WorktreeCoordinator

                coordinator = WorktreeCoordinator(parent_workspace)
                lease = coordinator.acquire(
                    session_id=session_id,
                    agent_id=agent_id,
                    tool_call_id=(
                        kwargs.get("tool_call_id")
                        or getattr(kwargs.get("ctx"), "tool_call_id", None)
                    ),
                    label=label,
                )
            except Exception as exc:  # noqa: BLE001  见下方 fail-closed 说明
                logger.warning("subagent lease acquire failed: %s", exc)
                reason = getattr(exc, "reason", type(exc).__name__)
                _forward_event(emit_event, agent_id, message_id, "subagent_failed", {
                    "agent_id": agent_id,
                    "message_id": message_id,
                    "isolation": isolation,
                    "label": label,
                    "error": str(exc),
                })
                # 设计 §3.9：只允许**一种**降级 —— 显式失败 + 给替代路径。
                # 绝不静默回落到父工作区：那等于把隔离撤掉还假装成功。
                return json.dumps({
                    "status": "error",
                    "reason": reason,
                    "error": f"无法建立隔离工作树：{exc}",
                    "hint": "改用 isolation=none 在父工作区委派",
                    "isolation": isolation,
                }, ensure_ascii=False)
            child_workspace = Path(lease.path)
        else:
            child_workspace = parent_workspace

        event_base: dict[str, Any] = {
            "agent_id": agent_id,
            "message_id": message_id,
            "isolation": isolation,
            "label": label,
        }
        if lease is not None:
            event_base["lease_id"] = lease.lease_id
            event_base["worktree"] = lease.path

        # ── Emit subagent_started ──────────────────────────────────
        _forward_event(emit_event, agent_id, message_id, "subagent_started", {
            **event_base,
            "name": task[:80],
        })

        payload: dict[str, Any]
        result: Any = None
        failure: BaseException | None = None
        changed_files: list[str] = []
        merge: Any = None
        # ── Build child agent via unified AgentExecutor ──────────
        try:
            from agentnodes.kernel.agent.loop.spec import LoopSpec, PermissionSpec
            from agentnodes.kernel.agent.plugins.dag_config import AgentNodeConfig
            from agentnodes.kernel.agent.plugins.executor import AgentExecutor
            from agentnodes.kernel.agent.plugins.plugin import AgentPlugin

            # 子 agent 的工具面（排除 task + 可选白名单）—— 名字与 registry 同源
            parent_registry: ToolRegistry | None = kwargs.get("_parent_registry")
            filtered = self._build_child_registry(parent_registry, tools_whitelist)
            child_tool_names = list(filtered._tools)

            child_plugin = AgentPlugin(
                id=agent_id, name="SubAgent", category="execution",
                description="sub-agent delegation",
                # 内联 prompt：子 agent 没有 .prompts 模板（见模块 docstring）
                system_prompt=SUBAGENT_SYSTEM_PROMPT,
                # D-b：传**展开后**的真实名字；传空元组会让执行层收窄成空集
                tools=tuple(child_tool_names),
            )
            node = AgentNodeConfig(
                id=agent_id, tools_override=child_tool_names,
                toolset=toolset_name,
                max_iterations=max_iterations,
                budget_max_tokens=(
                    int(budget_max_tokens) if budget_max_tokens else None
                ),
                budget_max_seconds=(
                    float(budget_max_seconds) if budget_max_seconds else None
                ),
            )

            # 角色说明已进 system_prompt，用户消息只留任务本身。
            full_task = "## 当前任务\n" + task

            # registry 必须显式给 filtered：空 ToolRegistry 的 __len__ 为 0（假值），
            # 任何 "x or fallback" 写法都会把它换掉 —— 那正是 D-b 的老路。
            executor = AgentExecutor(
                registry=filtered,
                llm_config=LLMConfig.load(),
            )

            def _forward(et: str, data: dict[str, Any]) -> None:
                _forward_event(emit_event, agent_id, message_id, et, data)

            result = executor.execute(
                child_plugin, full_task, child_workspace,
                context={
                    "session_id": session_id,
                    "spec": LoopSpec(permission=PermissionSpec(
                        permission_evaluator=permission_evaluator,
                        permission_gateway=permission_gateway,
                    )),
                },
                node=node,
                on_event=_forward,
            )

            payload = {
                "status": "ok" if result.success else "error",
                "answer": result.output,
                "summary": result.summary,
                "iterations": result.metrics.get("iterations", 0),
                "tool_calls_made": result.metrics.get("tool_calls_made", 0),
            }
            if not result.success and result.error:
                # 改动前失败只给 status=error + 空 answer，错误被吞掉（D-b 因此隐形）
                payload["error"] = result.error
        except Exception as exc:  # noqa: BLE001  子 agent 执行失败转 subagent_failed 事件 + 结构化 JSON 返回，不打断父 agent
            logger.exception("SubAgentTool failed")
            failure = exc
            payload = {"status": "error", "error": f"{type(exc).__name__}: {exc}"}
        finally:
            # 保险①：成功且无改动 ⇒ 即删；成功有改动 ⇒ 归并（含审阅闸）；失败 ⇒ 保留现场
            changed_files, merge = self._finish_lease(
                ctx=kwargs.get("ctx"), coordinator=coordinator, lease=lease,
                failure=failure, result=result,
            )

        self._attach_lease_receipt(
            payload=payload, isolation=isolation, lease=lease,
            changed_files=changed_files, merge=merge,
        )

        if failure is not None:
            _forward_event(emit_event, agent_id, message_id, "subagent_failed", {
                **event_base,
                "error": payload.get("error", ""),
            })
        else:
            _forward_event(emit_event, agent_id, message_id, "subagent_completed", {
                **event_base,
                "changed_files": changed_files,
                "status": payload.get("status"),
                "merged": payload.get("merged", []),
                "conflicts": payload.get("conflicts", []),
                "merge_status": payload.get("merge_status"),
            })

        return json.dumps(payload, ensure_ascii=False)

    # ── lease 回执（批②/批③ 的字段面）─────────────────────────────
    @staticmethod
    def _attach_lease_receipt(
        *,
        payload: dict[str, Any],
        isolation: str,
        lease: Any,
        changed_files: list[str],
        merge: Any,
    ) -> None:
        """把 lease 回执写进 tool_result（非隔离委派是空操作）。

        归并回执（批③）：改动到底落没落主工作区必须如实告诉模型 —— ``merged`` 是
        真正落盘的路径（全部落盘才算成功）；``lease_retained`` 为真表示现场还在
        lease 里（TTL 24h）等人工看；零落盘时给稳定 ``reason``。
        """
        if lease is None:
            return
        payload["isolation"] = isolation
        payload["lease_id"] = lease.lease_id
        payload["worktree"] = lease.path
        payload["changed_files"] = changed_files
        payload["merged"] = list(merge.merged) if merge is not None else []
        if merge is None:
            return
        payload["merge_status"] = merge.status
        payload["conflicts"] = [dict(item) for item in merge.conflicts]
        payload["needs_manual"] = list(merge.needs_manual)
        payload["rejected"] = list(merge.rejected)
        payload["change_set_id"] = merge.change_set_id
        payload["lease_retained"] = merge.lease_retained
        if merge.error:
            payload["merge_error"] = merge.error
        if merge.conflicts:
            # 冲突：即使其余文件落了盘也要报 stable reason + 三方哈希
            payload["reason"] = "merge_conflict"
        elif not merge.merged:
            # 零落盘且无冲突（被拒 / 失败）：别让模型以为改动已进主工作区
            payload["reason"] = "merge_failed"


    # ── lease 收尾（保险①）+ 归并（批③）────────────────────────────
    @staticmethod
    def _finish_lease(
        *,
        ctx: Any,
        coordinator: Any,
        lease: Any,
        failure: BaseException | None,
        result: Any,
    ) -> tuple[list[str], Any]:
        """算改动清单 → 归并（成功且有改动）→ 收尾。返回 ``(changed, merge)``。

        四条路径（用户 2026-12-14 口径：lease 成功即删、失败或冲突保留 24 小时）：

        - 子 agent 失败 ⇒ ``release(FAILED)``（保留现场，等 TTL sweep）；
        - 成功但零改动 ⇒ ``release()``（即删，与批② 一致）；
        - 成功有改动 ⇒ ``merge_lease``：审阅闸批准后落主工作区并按结论收尾
          （merged / noop ⇒ 即删；conflict / partial / rejected / failed ⇒ 保留）；
        - 收尾本身失败**不抛** —— 保险②（sweep）会兜底，绝不能因为收不掉目录
          把一支成功的委派变成失败。

        归并的清单直接用 ``git_changed_paths`` + ``visible_changes``（批② 的读取口径），
        传给 ``merge_lease`` 以免它再跑一次 ``git status``。
        """
        if coordinator is None or lease is None:
            return [], None

        from agentnodes.foundation.utils.git import git_changed_paths
        from agentnodes.kernel.agent.worktree import LEASE_FAILED
        from agentnodes.kernel.agent.worktree.merge import merge_lease, visible_changes

        try:
            changed = visible_changes(git_changed_paths(Path(lease.path)))
        except Exception:  # noqa: BLE001  清单只用于汇报，不能盖掉委派结果
            logger.warning("列 lease 改动失败: %s", lease.lease_id, exc_info=True)
            changed = []

        failed = failure is not None or (result is not None and not result.success)
        if failed:
            reason = str(failure) if failure is not None else (
                getattr(result, "error", None) or "subagent_failed"
            )
            try:
                coordinator.release(lease.lease_id, status=LEASE_FAILED, error=reason)
            except Exception:  # noqa: BLE001  收不动就交给保险②，不改变委派结论
                logger.warning("lease %s 收尾失败（交给 TTL sweep）", lease.lease_id,
                               exc_info=True)
            return changed, None

        if not changed:
            try:
                coordinator.release(lease.lease_id)
            except Exception:  # noqa: BLE001  同上：交给保险②，不改变委派结论
                logger.warning("lease %s 收尾失败（交给 TTL sweep）", lease.lease_id,
                               exc_info=True)
            return [], None

        try:
            return changed, merge_lease(ctx, coordinator, lease, changed=changed)
        except Exception:  # noqa: BLE001  归并崩溃也必须留下可解释结论 + 可回收状态
            logger.warning("lease %s 归并崩溃（保留现场）", lease.lease_id,
                           exc_info=True)
            try:
                coordinator.release(
                    lease.lease_id, status=LEASE_FAILED, error="merge crashed",
                )
            except Exception:  # noqa: BLE001  lease 释放也失败只吞掉：再收不动只能交给保险②兜底回收
                pass
            return changed, None

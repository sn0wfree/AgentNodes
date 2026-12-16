"""AgentLoop: ReAct-style agent execution loop.

Minimal version (PR6-c2):
    - Builds initial messages via ContextBuilder
    - Calls LLM (OpenAICompatClient.chat)
    - Executes tool_calls in order
    - Returns LoopResult when LLM stops or max_iterations reached
    - Detects "no_progress" (last 3 tool_calls hashes identical)

Extended version (PR6-c3):
    - 3-layer context compression (microcompact + context_collapse)
    - HeartbeatTimer for long tool calls
    - TraceWriter integration (JSONL trace events)
    - git commit after run

NOT in this PR (PR7):
    - Tool dispatch optimizations
    - Cancellation tokens
    - Checkpointing

Exception handling policy:
    Agent loop and builtin tools use `except Exception` (BLE001) because
    any uncaught error in a tool or trace/memory helper would abort the
    loop. Failures are logged + traced + converted to error responses
    for the LLM. This is intentional and required for agent resilience.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, AsyncIterator, Callable

from agentnodes.foundation.config.settings import EnvConfig
from agentnodes.foundation.llm import LLMConfig, LLMResponse, OpenAICompatClient, ToolCall
from agentnodes.foundation.llm.errors import LLMConfigError, LLMError
from agentnodes.foundation.utils.git import git_commit
from agentnodes.foundation.utils.ids import SessionId
from agentnodes.kernel.agent._core_types import StepResult, maybe_await
from agentnodes.kernel.agent.compact.core import CompactConfig
from agentnodes.kernel.agent.context import budget_notice as _budget_notice
from agentnodes.kernel.agent.context.core import ContextBuilder, estimate_tokens
from agentnodes.kernel.agent.guards.circuit_breaker import RetryPolicy, ToolLoopCircuitBreaker
from agentnodes.kernel.agent.loop.errors import AttemptTimeoutError
from agentnodes.kernel.agent.loop.spec import UNSET_HARNESS_WORKSPACE, Unset
from agentnodes.kernel.agent.runtime.sync_bridge import _get_hook_loop as _get_hook_loop  # noqa: F401
from agentnodes.kernel.agent.runtime.sync_bridge import _run_coro_in_sync
from agentnodes.kernel.agent.telemetry import agent_telemetry as _tel
from agentnodes.kernel.agent.telemetry.trace import TraceWriter
from agentnodes.kernel.agent.tools.core import (
    TIMEOUT_CAPABILITY_ABANDONABLE,
    TIMEOUT_CAPABILITY_CANCELLABLE,
    TIMEOUT_CAPABILITY_UNSTOPPABLE,
    ToolRegistry,
)
from agentnodes.kernel.hooks.composite import CompositeHook
from agentnodes.kernel.hooks.context import AgentHookContext
from agentnodes.kernel.memory.persistent import PersistentMemory

logger = logging.getLogger(__name__)


# ── Shared persistent hook loop / sync↔async bridge ───────────────
# W11 (2026-11-04): ``_get_hook_loop`` / ``_run_coro_in_sync`` used to be
# defined here as well as in ``runtime/sync_bridge.py`` — two copies, each
# with its own ``_HOOK_LOOP`` global and lock. ``loop_telemetry.py`` imported
# the sync_bridge copy while this module used its own, so a process could end
# up with two daemon hook event loops. ``sync_bridge`` is now the single
# authority; the names are imported above so existing importers keep working.


# ── Tool-level auto-retry (transient errors only) ───────────────────
# Shared by sync (_execute_tool_call) and async (_aexecute_tool_call).
# Transient error types live in tools.py (single source, used by
# BaseTool.invoke to re-raise them to this retry loop).
_TOOL_MAX_RETRIES = 2
_TOOL_RETRY_DELAY = 2.0

# SSE tool_result 的 result 字段大小上限（字符）。完整 result 供前端解析
# （run_backtest metrics → 右侧面板）；超大输出（如 read_file 大文件）截断
# 防撑爆 SSE/DB。preview 字段始终为 200 字符截断（兼容旧消费方）。
_TOOL_RESULT_MAX = 50_000

# Tool result 入 LLM history 前的统一截断上限（字符）。
# 超长输出在中间截断，保留头尾并标记 [truncated]。
# 环境变量 AGENTNODES_TOOL_RESULT_MAX_CHARS 可覆盖（0 = 不截断）。
# 2026-12-12（缺陷 C）：get_int —— 非法值回落声明默认值（30000）；原先的
# int(get_str(...)) 会在 import 期抛 ValueError，让整个进程起不来。
_TOOL_RESULT_HISTORY_MAX = EnvConfig.current().get_int(
    "AGENTNODES_TOOL_RESULT_MAX_CHARS", 30000
)


# ── Cached GoalStore (goal-snapshot injection) ─────────────────────
# Constructing a GoalStore per loop iteration leaked one SQLite
# connection each (the store had no close() before F1-2); a single
# long-lived store per db path avoids the churn while keeping test
# isolation when AGENTNODES_GOAL_DB_PATH is overridden.
_goal_store_cache: dict[Path, Any] = {}


def _get_goal_store() -> Any:
    """Return the cached GoalStore for the default goal DB path."""
    from agentnodes.kernel.agent.capability import resolve

    GoalStore = resolve("goal.store")
    store = GoalStore()
    key = store.db_path
    cached = _goal_store_cache.get(key)
    if cached is None:
        _goal_store_cache[key] = store
        return store
    store.close()
    return cached


# ── Compaction persistence registration ─────────────────────────────
#
# Moved to ``compact.py`` in W10-1 (2026-11-04): the only reader was
# ``loop_compaction.py``, while this module imports that mixin at top
# level — a genuine eager cycle. ``compact.py`` is imported by both
# sides, so the registration (and its global) now lives there, and the
# names are re-exported here so existing
# ``from ...loop import register_compaction_persister`` callers
# (``interfaces/api/app.py``, tests) keep working.
from agentnodes.kernel.agent.compact.core import (  # noqa: E402,F401  (E402: 保留导入顺序; F401: 兼容 re-export, 消费者走 ``loop.core`` 路径 — app.py/tests)
    compaction_persister_registered,
    get_compaction_persister,
    register_compaction_persister,
)

# ── L7: LoopStrategy context helper ────────────────────────────────────


def _make_strategy_ctx(
    loop: Any,
    messages: list[dict[str, Any]],
    response: Any,
    result: Any,
    iteration: int,
    hook_ctx: Any = None,
) -> Any:
    """Build a transient ``LoopContext`` for consulting Stop /
    Continuation / Progress / Resilience steps without disturbing the
    legacy hard-coded control flow. v0.2 keeps the strategy steps
    read-only — the legacy path still drives everything; a custom
    step can only flip ``ctx.should_stop`` (the loop body honours it).

    ``hook_ctx`` is carried through so a step that wants AgentHookContext
    access (e.g. to read usage) gets the same instance the hook system
    uses — zero extra synchronisation.

    **messages 副本与写回契约（第四轮 C4，回归：MiniMax 400）**：

    - ``messages=list(messages)`` 是**浅拷贝**——步骤（LLMCall /
      ToolExecution）往副本里 append；调用方**必须 rebind**
      （``messages = <step>_ctx.messages`` 或 ``ctx.messages = ...``），
      否则 assistant/tool 轮次丢在副本里，发给 provider 的序列缺
      assistant 轮 → MiniMax 400（``engine_adapters`` :90-97 有原始记录）。
    - 漏 rebind 的路径由 ``tests/test_loop_message_ordering.py`` 的
      provider 校验 mock 回归钉住。
    - 副本同时是 **crash 隔离**：步骤中途抛异常时副本丢弃，部分
      append 不被工作列表采纳（刻意语义，勿"优化"掉拷贝）。

    ``tokens_used`` / ``cost_usd`` 是**建 ctx 时刻的快照**（从
    ``loop._budget_*`` 私有字段读）——刻意陈旧：记账发生在 LLM 步骤
    之后，本轮 ctx 建于其前。
    """
    from agentnodes.kernel.agent.strategy.loop_context import LoopContext

    return LoopContext(
        task="",
        messages=list(messages),
        iteration=iteration,
        response=response,
        response_was_tool_call=bool(getattr(response, "tool_calls", None)),
        response_content=getattr(response, "content", "") or "",
        result=result,
        hook_ctx=hook_ctx,
        tokens_used=getattr(loop, "_budget_tokens", 0) or 0,
        cost_usd=getattr(loop, "_budget_cost_usd", 0.0) or 0.0,
        t0=getattr(result, "started_at", 0.0) or 0.0,
    )


def _message_sequence_error(messages: list[dict[str, Any]]) -> str | None:
    """发往 provider 前的消息序列自检（阶段 2 · 批 4 · 方案 A）。

    **为什么在生产侧查**：``_make_strategy_ctx`` 做 messages 浅拷贝 +
    调用方 rebind 的契约（见其 docstring），**漏 rebind** 会让
    assistant(tool_calls) 轮丢在副本里 → 发给 provider 的序列缺 assistant 轮
    → MiniMax 等严格 provider 直接 400（"tool result's tool id not found"）。
    多数 provider 不校验，所以这类 bug 历史上只能在生产暴露。

    **判定规则与 provider 严格校验一致**：
    ① tool 消息的**最近一条非 tool 前驱**必须是 assistant；
    ② 该 assistant 的 tool_calls 里必须含匹配的 tool_call_id。

    **注意 ① 的「跳过连续 tool 消息」**：并行工具调用是一条 assistant 带 N 个
    tool_calls、后跟 N 条 tool 结果——第 2 条 tool 的前驱是 tool 消息（不是
    assistant），但这是**合法**序列（OpenAI 允许），不能误伤。

    **不改任何既有语义**：坏序列本来就会被 provider 拒（必然 400），
    本检查只是把「远端 400」提前成「本地可读错误」（fail-loud）。
    返回 ``None`` = 序列可发。
    """
    for i, m in enumerate(messages):
        if not isinstance(m, dict) or m.get("role") != "tool":
            continue
        # 向前跳过**连续的 tool 消息**（并行工具调用的形态），
        # 找最近的一条 assistant——它才是这批 tool 结果的归属轮。
        j = i - 1
        while (
            j >= 0
            and isinstance(messages[j], dict)
            and messages[j].get("role") == "tool"
        ):
            j -= 1
        prev = messages[j] if j >= 0 else None
        if not isinstance(prev, dict) or prev.get("role") != "assistant":
            return (
                f"第 {i} 条是 tool 消息，但其前一条非 tool 消息不是 assistant"
                f"（role={(prev or {}).get('role')!r}）——"
                "provider 会以 400 拒绝"
                "（tool result 必须紧跟带 tool_calls 的 assistant 轮）"
            )
        ids: set[Any] = set()
        for tc in (prev.get("tool_calls") or []):
            ids.add(tc.get("id") if isinstance(tc, dict) else getattr(tc, "id", None))
        tcid = m.get("tool_call_id")
        if tcid not in ids:
            return (
                f"第 {i} 条 tool 消息的 tool_call_id={tcid!r} "
                f"不在前一条 assistant 的 tool_calls"
                f"（{sorted(str(x) for x in ids)}）里——provider 会以 400 拒绝"
            )
    return None


#: legacy 引擎退役后的统一报错文案（阶段 2 批 3）。
#:
#: **为什么是「显式报错」而不是「静默映射到统一引擎」**：回退链指向的旧循环体
#: 已删除，``AGENTNODES_ENGINE=legacy`` 没有任何可回退的目标——静默映射会让运维
#: 以为自己在 legacy 路径上（而那条路径已经没有独立语义），静默失效则让
#: 配置错误长期潜伏。二者都不可取 ⇒ 报错并给出迁移提示。
_LEGACY_RETIRED_MSG = (
    "legacy 引擎已于阶段 2 批 3 退役（唯一实现是统一引擎 LoopEngine）。"
    "请移除 AGENTNODES_ENGINE=legacy / AGENTNODES_SKELETON=0，"
    "或改用 engine='skeleton'（等价于默认）。"
)


def _resolve_tool_registry(
    registry: ToolRegistry,
    *,
    allowed_tools: list[str] | None,
    toolset: str | None,
    readonly: bool,
) -> ToolRegistry:
    """按优先级收窄工具面：**白名单 > 命名工具集 > 只读 > 全量**。

    - ``allowed_tools``（显式白名单）优先于 ``toolset``（角色名）——
      与子 agent 侧既有约定一致（「与 tools 二选一，tools 优先」）。
    - ``toolset`` 展开走 ``toolsets.resolve_toolset``：**未知名字 fail-safe
      到 minimal**（``toolsets.py:15`` 的既有约定）。
    - 收窄**只做减法** ⇒ 不会绕过权限闸（不会凭空启用未注册的工具）。

    **阶段 3 批 1**：``toolset`` 一档是新增的（此前主 agent 只认白名单）。
    不传 ⇒ 与改动前完全一致（零行为变化）。
    """
    if allowed_tools is not None:
        names = list(allowed_tools)
    elif toolset:
        from agentnodes.kernel.agent.tools.toolsets import resolve_toolset

        names = list(resolve_toolset(toolset) or [])
        logger.info("toolset %r resolved to %d tools", toolset, len(names))
    elif readonly:
        names = [
            name for name, tool in registry._tools.items()
            if getattr(tool, "is_readonly", True)
        ]
    else:
        return registry

    filtered = ToolRegistry()
    for name in names:
        tool = registry.get(name)
        if tool is not None:
            filtered.register(tool)
    return filtered


def _merge_spec(explicit: Any, folded: Any) -> Any:
    """合并显式传入的 LoopSpec 与旧 kwargs 折叠结果（批次 12 S2）。

    **显式 spec 优先**：旧 kwargs 只在「非默认值」时覆盖——这样
    ``AgentLoop(config, registry, spec=my_spec)`` 不会被旧参数的
    默认值（10 iterations / stream_mode=True 等）意外冲掉。
    """
    from dataclasses import fields as _fields

    from agentnodes.kernel.agent.loop.spec import LoopSpec as _LoopSpec

    merged = _LoopSpec()
    defaults = _LoopSpec.fold_legacy_kwargs({})

    for group_name in ("budget", "runtime", "capability", "context",
                       "permission", "scope"):
        exp_group = getattr(explicit, group_name)
        fold_group = getattr(folded, group_name)
        default_group = getattr(defaults, group_name)
        cls = type(exp_group)
        values: dict[str, Any] = {}
        for f in _fields(exp_group):
            exp_val = getattr(exp_group, f.name)
            fold_val = getattr(fold_group, f.name)
            def_val = getattr(default_group, f.name)
            # 旧 kwargs 非默认 → 覆盖；否则用显式 spec 的值
            values[f.name] = fold_val if fold_val != def_val else exp_val
        object.__setattr__(merged, group_name, cls(**values))

    merged.on_event = folded.on_event if folded.on_event is not None else explicit.on_event
    # M3 阶段 1 B1：minimal 旁路位与 on_event 同型（横切关注点不在 6 组内；
    # 旧 kwargs 无此键 → folded 恒 False，显式 spec 的值直接生效）。
    merged.minimal = bool(explicit.minimal or folded.minimal)
    return merged


def _inject_agent_loop(strategy: Any, agent_loop: Any) -> None:
    """L7 — bind ``agent_loop`` to every step on ``strategy`` that opts in.

    Steps that need the loop (e.g. DefaultPreRunStep, DefaultLLMCallStep)
    define a ``bind_agent_loop`` method; custom or no-op steps simply
    ignore the call. Walks the 9 known step slots.
    """
    slots = (
        "pre_run", "llm_call", "compaction", "stop", "continuation",
        "progress", "resilience", "tool_execution", "finalization",
    )
    for slot in slots:
        step = getattr(strategy, slot, None)
        if step is None:
            continue
        bind = getattr(step, "bind_agent_loop", None)
        if callable(bind):
            bind(agent_loop)


# ── Result dataclass ────────────────────────────────────────────────


@dataclass
class LoopResult:
    """Result of an AgentLoop run."""

    answer: str = ""
    iterations: int = 0
    tool_calls_made: int = 0
    finished_reason: str = "stop"     # stop | max_iter | no_progress | error | timeout | budget
    stop_reason: str | None = None
    started_at: float = 0.0
    error: str | None = None
    messages: list[dict[str, Any]] = field(default_factory=list)
    metrics: dict[str, Any] = field(default_factory=dict)
    compression_applied: list[str] = field(default_factory=list)
    trace_path: str | None = None
    #: 当前状态的上下文指纹（统一引擎 U6）：每轮更新，反映「模型最近一次
    #: 调用看到的上下文」。格式 ``trace_id_system_hash_tools_hash_c_digest``。
    #: 详见 docs/design/ctx-hash-id-design-20261112.md。
    ctx_hash_id: str = ""

    @property
    def success(self) -> bool:
        return self.finished_reason in ("stop", "max_iter") and bool(self.answer)


# ── Helpers ──────────────────────────────────────────────────────────


# SwarmWorker parity (unified engine): wrap-up nudge fires once at 80%
# of max_iterations to push the model toward a final text answer.
WRAP_UP_RATIO = 0.8
WRAP_UP_NUDGE_TEXT = (
    "Wrap-up: 2 sentences max. If you must write a file, "
    "do so now via write_file (if available). End your reply "
    "with a clear final summary."
)


def _tool_call_hash(tc: ToolCall) -> str:
    """Stable hash for tool_call to detect no_progress."""
    payload = json.dumps({"name": tc.name, "arguments": tc.arguments},
                          sort_keys=True, ensure_ascii=False)
    return hashlib.md5(payload.encode("utf-8")).hexdigest()[:12]


# ── AgentLoop ────────────────────────────────────────────────────────


from agentnodes.kernel.agent.compact.loop_compaction import LoopCompactionMixin
from agentnodes.kernel.agent.loop import endings as _end
from agentnodes.kernel.agent.loop.progress import LoopProgressMixin
from agentnodes.kernel.agent.loop.stream import LoopStreamMixin
from agentnodes.kernel.agent.loop.tools import LoopToolsMixin


class AgentLoop(
    LoopStreamMixin,
    LoopProgressMixin,
    LoopToolsMixin,
    LoopCompactionMixin,
):
    """ReAct agent loop.

    Usage:
        loop = AgentLoop(config=cfg, registry=registry, workspace=ws)
        result = loop.run("improve momentum_20_60")
        print(result.answer)
    """

    def __init__(
        self,
        config: LLMConfig,
        registry: ToolRegistry,
        memory: PersistentMemory | None = None,
        workspace: Path | None = None,
        max_iterations: int = 10,
        no_progress_window: int = 3,
        threshold_tokens: int | None = None,
        heartbeat_interval: float = 15.0,
        trace_dir: Path | None = None,
        auto_git_commit: bool = False,
        system_prompt: str | None = None,
        allowed_tools: list[str] | None = None,
        #: **阶段 3 批 1**：命名工具集（``coder`` / ``explorer`` / …）。
        #: 与 ``allowed_tools`` 互斥且**白名单优先**；``None`` = 不收窄。
        toolset: str | None = None,
        readonly: bool = False,
        session_id: SessionId | None = None,
        strategy_name: str | None = None,
        # ── v2 path parameterization (study scenario) ────────────────
        strategy_dir: Path | None = None,
        runs_dir: Path | None = None,
        results_tsv: Path | None = None,
        write_roots: tuple[str, ...] | None = None,
        read_roots: tuple[str, ...] | None = None,
        enable_goal_injection: bool = True,
        enable_memory_injection: bool = True,
        # ── 批次 V3-a：tier-1 tool_set 裁剪签名 ──────────────────
        # 空 = 不裁剪（``get_definitions_for("")`` 与 ``get_definitions()``
        # 完全等价），所以默认路径零变化。非空时按签名裁掉不在该
        # harness 里的工具——原路径 B（make_react_node，V3-c 已删）曾有此能力。
        task_signature: str = "",
        # **批次 13 附录 §4**：默认改为 False——``hypothesis.auto_creator``
        # capability 随 hypothesis 子系统归档在 testcase/golden/，未注册；
        # 旧默认 True 让这个开关**永不生效**（resolve 抛异常被吞）。
        # 恢复注册后再翻回 True。
        enable_hypothesis_auto_create: bool = False,
        hooks: CompositeHook | None = None,
        session_manager: Any | None = None,
        on_event: Any | None = None,
        stream_mode: bool = True,
        compact_config: CompactConfig | None = None,
        event_bus: Any | None = None,
        circuit_breaker: ToolLoopCircuitBreaker | None = None,
        retry_policy: RetryPolicy | None = None,
        enable_claim_validation: bool = False,
        strict_claim_validation: bool = False,
        # ── P1-5: LoopStrategy integration ──────────────────────
        # v0.1: accept the strategy spec; build / resolve into a
        # ``LoopStrategy`` and store on self. 统一引擎（``LoopEngine``
        # + ``engine_adapters``）由 strategy 驱动（L7 已落地）。
        # Accepts: ``LoopStrategy`` / str / dict / None.
        strategy: Any | None = None,
        # ── DSH-inspired: pluggable context injectors ──────────
        injectors: list[Any] | None = None,
        # ── Approval gate (no-progress interruption) ──────────────
        # When the LLM calls the same tool N times in a row, ask the
        # user to approve continuation instead of silently bailing out.
        # ``approval_timeout`` is how long to wait (default 30 min);
        # ``approval_on_timeout`` decides what to do if the user is
        # offline (default "continue" — less disruptive than failing).
        approval_timeout: float = 1800.0,
        approval_on_timeout: str = "continue",  # "continue" | "reject"
        role: str | None = None,  # agent name (used in approval event)
        # ── SwarmWorker parity (unified engine) ─────────────────────
        # Per-iteration wall-clock timeout for the LLM call. Async mode
        # cancels via asyncio.wait_for; sync mode post-checks elapsed
        # (matching SwarmWorker semantics). None = disabled (default).
        iteration_timeout_s: float | None = None,
        # One-shot wrap-up nudge system message at 0.8×max_iterations.
        wrap_up_nudge: bool = False,
        # Final iteration passes tools=None so the model must answer
        # in text instead of issuing more tool calls.
        force_final_text: bool = False,
        # ── 批次 12 S2: LoopSpec 聚合入口 ──────────────────────────
        # **不删任何旧参数**（阶段 3 才删）——200+ 调用点零改动的实现是
        # 本参数缺省时走旧签名，之后 ``spec`` 的显式字段覆盖旧参数。
        spec: Any | None = None,
        # ── 装配归属（候选基因域读哪个 workspace 的槽）──────────────
        # **与 workspace（任务目录）分离**：任务文件读写永远落 workspace，
        # 而 Tier 1 候选覆盖（prompt / tool_set / 压缩）读 harness_workspace。
        # 三态：未指定（哨兵）⇒ 回落任务目录（既有行为不变）；
        # ``None`` = 显式「默认槽」；``Path`` = 该 workspace 的槽。
        # 评测等「候选挂在别的 workspace」场景才需要显式分开——否则装配期
        # 会用任务目录的基因域覆盖候选值（见 compact-config-truth-source §6.0）。
        harness_workspace: Path | None | Unset = UNSET_HARNESS_WORKSPACE,
    ):
        # 批次 12 S2：把旧式参数折叠进 LoopSpec（单一事实源
        # ``loop_spec._LEGACY_MAP``）。显式传 spec 时以其为准，
        # 旧参数作为**覆盖层**（便于渐进迁移：先传 spec，再逐项删旧参）。
        legacy = {
            # Scope（**workspace 曾漏传 → 工具拿不到 ctx.workspace，
            # 全部报 "missing workspace context"；批次 12 S2 自测抓出**）
            "workspace": workspace,
            # Capability（memory 同理曾漏传）
            "memory": memory,
            "max_iterations": max_iterations,
            "no_progress_window": no_progress_window,
            "threshold_tokens": threshold_tokens,
            "heartbeat_interval": heartbeat_interval,
            "trace_dir": trace_dir,
            "auto_git_commit": auto_git_commit,
            "system_prompt": system_prompt,
            "allowed_tools": allowed_tools,
            "toolset": toolset,
            "readonly": readonly,
            "session_id": session_id,
            "strategy_name": strategy_name,
            "strategy_dir": strategy_dir,
            "runs_dir": runs_dir,
            "results_tsv": results_tsv,
            "write_roots": write_roots,
            "read_roots": read_roots,
            "enable_goal_injection": enable_goal_injection,
            "enable_memory_injection": enable_memory_injection,
            "task_signature": task_signature,
            "enable_hypothesis_auto_create": enable_hypothesis_auto_create,
            "hooks": hooks,
            "session_manager": session_manager,
            "on_event": on_event,
            "stream_mode": stream_mode,
            "compact_config": compact_config,
            "event_bus": event_bus,
            "circuit_breaker": circuit_breaker,
            "retry_policy": retry_policy,
            "enable_claim_validation": enable_claim_validation,
            "strict_claim_validation": strict_claim_validation,
            "strategy": strategy,
            "injectors": injectors,
            "approval_timeout": approval_timeout,
            "approval_on_timeout": approval_on_timeout,
            "role": role,
            "iteration_timeout_s": iteration_timeout_s,
            "wrap_up_nudge": wrap_up_nudge,
            "force_final_text": force_final_text,
            # Scope（装配归属：候选基因域读哪个 workspace 的槽）
            "harness_workspace": harness_workspace,
        }

        folded = self._fold_spec(legacy, spec)
        self._init_core_state(folded, config)
        self._init_strategy_and_context(folded, config)
        self._init_tools_and_controls(folded, config, registry)
        self._init_runtime_tail(folded)

    def _fold_spec(self, legacy: dict[str, Any], spec: Any | None) -> Any:
        """Fold legacy kwargs into LoopSpec, then layer an explicit spec on top."""
        from agentnodes.kernel.agent.loop.spec import LoopSpec as _LoopSpec

        folded = _LoopSpec.fold_legacy_kwargs(legacy)
        if spec is not None:
            # 显式 spec 优先；旧参数作为覆盖层（非默认值才覆盖）
            folded = _merge_spec(spec, folded)
        self._spec = folded
        return folded

    def _init_core_state(self, folded: Any, config: LLMConfig) -> None:
        """Copy spec fields onto self (post-fold mirror of the old kwargs)."""
        # ── 以下赋值全部改从 spec 读（旧参数已在上面折叠）──────────
        self.config = config
        self.memory = folded.capability.memory
        self.workspace = folded.scope.workspace
        # 装配归属（Tier 1 候选覆盖读哪个 workspace 的槽）——**可与任务目录不同**。
        # 原始值保留（哨兵 / None / Path 三态），由 _harness_scope_workspace 归一。
        self._harness_workspace = folded.scope.harness_workspace
        self.max_iterations = folded.budget.max_iterations
        self.no_progress_window = folded.budget.no_progress_window
        self.threshold_tokens = folded.budget.threshold_tokens
        self.heartbeat_interval = folded.runtime.heartbeat_interval
        self.auto_git_commit = folded.runtime.auto_git_commit
        self.session_id = folded.scope.session_id
        self.strategy_name = folded.context.strategy_name
        self.strategy_dir = folded.scope.strategy_dir
        self.runs_dir = folded.scope.runs_dir
        self.results_tsv = folded.scope.results_tsv
        self.write_roots = folded.scope.write_roots
        self.read_roots = folded.scope.read_roots
        self.enable_goal_injection = folded.context.enable_goal_injection
        self.enable_memory_injection = folded.context.enable_memory_injection
        self._task_signature = folded.context.task_signature
        self.enable_hypothesis_auto_create = (
            folded.context.enable_hypothesis_auto_create
        )
        self._hooks = folded.capability.hooks
        self._session_manager = folded.capability.session_manager
        self._on_event = folded.on_event
        self._stream_mode = folded.runtime.stream_mode
        self._event_bus = folded.capability.event_bus
        self._circuit_breaker = folded.capability.circuit_breaker
        self._retry_policy = folded.capability.retry_policy or RetryPolicy()
        # 批次 13 附录 §3：旧实现只赋值不读——现在 loop_tools 会消费它，
        # 但**仅当调用方显式传入**（默认 RetryPolicy() 的 3 次不应悄悄
        # 覆盖既有的 2 次重试行为）。
        self._retry_policy_explicit = folded.capability.retry_policy is not None

    def _harness_scope_workspace(self) -> Any:
        """装配归属 workspace —— Tier 1 候选覆盖读哪个 workspace 的槽。

        **与任务目录（``self.workspace``）分离**：任务文件读写永远落任务目录，
        而基因域覆盖（prompt / tool_set / 压缩）读「装配归属」那个 workspace。

        三态归一：

        - **未指定**（哨兵）⇒ 回落任务目录（普通 loop 的既有行为，逐字不变）；
        - ``None`` ⇒ 显式「默认槽」（``genome_runtime`` 的默认槽语义）；
        - ``Path`` ⇒ 该 workspace 的槽。

        **为什么要分开**：评测把任务文件放隔离目录、候选 overlay 挂真实
        workspace；构造期若拿任务目录去解析基因域，候选值会被任务目录的值
        覆盖（见 ``compact-config-truth-source-20261208.md`` §6.0）。
        """
        ws = self._harness_workspace
        if ws is UNSET_HARNESS_WORKSPACE:
            return self.workspace
        return ws

    @staticmethod
    def _effective_compact_config(
        base: Any,
        *,
        task_signature: str,
        workspace: Any | None,
    ) -> Any:
        """取**装配点**产出的生效 CompactConfig（H1 · 讨论纪要裁决 15 · 口径 A）。

        **生效 CompactConfig 的产出口径**：现在是
        ``harness_resolver.assemble()``（基因域覆盖在它里面一次性施加）；
        本方法只**消费**那份结果，不再自己解析基因域 ⇒ chat 路径与 gateway
        路径必然取到同一份（此前 chat 直取 ``config.compact_config``、
        gateway 才 ``apply_compaction_overrides`` ⇒ 两套生效值）。

        降级不变：未启用 RSI / 版本链缺失 / 解析异常 ⇒ 原样返回基线
        （空配置降级，不抛错、不阻断启动——G-1 第 4 条）。

        :param base: 基线 CompactConfig（显式给的 → LLMConfig → 默认值）
        """
        if not task_signature:
            return base
        try:
            from agentnodes.kernel.agent.factory.harness_resolver import assemble

            assembled = assemble(
                compact_config=base,
                task_signature=task_signature,
                workspace=workspace,
            )
            return assembled.compact_config
        except Exception:  # noqa: BLE001 —— harness 压缩覆盖装配失败只 debug：沿用默认压缩配置，装配期不得因 RSI 崩溃
            logger.debug("harness compaction override skipped", exc_info=True)
            return base

    def _init_strategy_and_context(self, folded: Any, config: LLMConfig) -> None:
        """Resolve strategy, injectors, ContextHub and timeout bookkeeping."""
        # P1-5: build / resolve the LoopStrategy from the spec.
        # v0.1 stores it on self；统一引擎已 consult 它
        # （``engine_adapters`` 的 5 个 handler 都读 strategy 槽位）。
        from agentnodes.kernel.agent.strategy.profile_resolver import resolve_loop_strategy
        self._strategy = resolve_loop_strategy(folded.context.strategy)
        # L7 v0.2: when the caller passed an explicit strategy, its
        # config drives the loop (max_iterations etc.); otherwise we
        # fall back to the constructor kwargs. This keeps existing
        # ``AgentLoop(max_iterations=2)`` tests working while letting
        # an explicit profile/strategy override the cap.
        self._strategy_explicit = folded.context.strategy is not None
        if self._strategy_explicit:
            cfg = self._strategy.config
            self.no_progress_window = getattr(cfg, "no_progress_window", self.no_progress_window)
            self._wrap_up_ratio = getattr(cfg, "wrap_up_ratio", WRAP_UP_RATIO)
        # L7: inject self into every Default*Step so steps that opt
        # in (currently DefaultPreRunStep + DefaultLLMCallStep) can
        # call AgentLoop methods. Custom steps ignore the binding.
        _inject_agent_loop(self._strategy, self)
        self._enable_claim_validation = folded.context.enable_claim_validation
        self._strict_claim_validation = folded.context.strict_claim_validation
        # **3a**：生效 CompactConfig 的**唯一产出点**（装配期一次）。
        # 基线优先级不变：调用方显式给的 capability → LLMConfig.compact_config
        # → 默认值；基因域覆盖（tier1_active["compaction"]）由
        # _effective_compact_config **一次性**施加——此前 chat 路径直取
        # config.compact_config、gateway 路径才查覆盖 ⇒ 两套生效值。
        base_cc = (
            folded.capability.compact_config
            or config.compact_config or CompactConfig()
        )
        self.cc = self._effective_compact_config(
            base_cc,
            task_signature=folded.context.task_signature or "",
            workspace=self._harness_scope_workspace(),
        )
        self._previous_summary: str | None = None
        # M3 阶段 1 B1：最小形态旁路位（bare）——见 LoopSpec.minimal。
        self._minimal = folded.minimal
        # DSH-inspired: pluggable context injectors (sorted by order).
        if self._minimal:
            # bare：无注入器、无 ContextHub provider——hub 仍存在
            # （_prepare_run:727 无条件 build），空 hub → 空 bundle → 零前缀。
            self._injectors = []
        else:
            _injectors = folded.capability.injectors
            if _injectors is not None:
                self._injectors = sorted(_injectors, key=lambda i: getattr(i, "order", 0))
            else:
                from agentnodes.kernel.agent.context.injector import build_default_injectors
                self._injectors = build_default_injectors()
        # P5-4: pre-run 上下文（goal/memory）经 ContextHub 收集——唯一组装点。
        # per-iteration / post-response injector 仍走 self._injectors 原通路
        # （设计：docs/archive/2026-10/stage-p54-context-hub-w0-design-20261027.md §1）。
        from agentnodes.kernel.agent.context.providers import build_prerun_context_provider
        from agentnodes.kernel.context import ContextHub

        self.context_hub = ContextHub()
        if not self._minimal:
            self.context_hub.register(build_prerun_context_provider(self, self._injectors))
        # 注意：provider 在构造时对 order<0 成员做了一次性快照——
        # self._injectors 构造后视为冻结（运行期增删 pre-run injector
        # 不会反映到桥接；当前无消费者这么做）。
        # DSH-inspired: steering inbox for mid-loop message injection.
        self._inbox: asyncio.Queue = asyncio.Queue()

        # ── attempt 级超时（顺序⑤ 缺口①，2026-11-18 裁决 3）────────
        #: 整轮 attempt 的墙钟预算（秒）。None / 0 = 禁用。
        #: 由 SessionController 装配（读 ``AGENTNODES_CHAT_ATTEMPT_TIMEOUT``，
        #: 默认 600；0 = 禁用）——**属性注入**而非构造参数（与
        #: ``_permission_evaluator`` 同型先例，避免扩散到 LoopSpec 折叠表）。
        #: 计时**从实际执行开始**（run/arun 入口），不含排队。
        self._attempt_timeout_s: float | None = None
        self._attempt_deadline: float | None = None
        self._started_at: float = 0.0
        # 批 4a（路线步骤 4 · 裁决 §10）：attempt 超时时逐调用的**实际**
        # 结果记录（声明 ≠ 事实；state ∈ stopped/still_running/returned/
        # unknown，未知显式为 unknown）——由各记录点写入，endings 在
        # attempt_timeout 终态事件中透出。
        self._timeout_tool_outcomes: list[dict[str, str]] = []

    def _init_tools_and_controls(self, folded: Any, config: LLMConfig,
                                 registry: ToolRegistry) -> None:
        """Resolve the registry, build client/history/approval/permission state."""
        # Tool filtering: allowed_tools > toolset > readonly > all
        # （批次 12 S2：读 spec 而非旧局部变量；阶段 3 批 1 增 toolset 一档）
        self.registry = _resolve_tool_registry(
            registry,
            allowed_tools=folded.context.allowed_tools,
            toolset=folded.context.toolset,
            readonly=folded.runtime.readonly,
        )

        self.context_builder = ContextBuilder(
            config=config, registry=self.registry,
            memory=folded.capability.memory, workspace=folded.scope.workspace,
            system_prompt=folded.context.system_prompt,
        )
        self.client = OpenAICompatClient(config)
        # Track tool_calls per iteration for no_progress detection
        self._recent_hashes: list[str] = []
        # ── Approval gate state (no-progress interruption) ───────
        self._approval_timeout = folded.budget.approval_timeout
        self._approval_on_timeout = folded.budget.approval_on_timeout
        self._role = folded.context.role
        self._iteration_timeout_s = folded.budget.iteration_timeout_s
        self._wrap_up_nudge = folded.budget.wrap_up_nudge
        self._force_final_text = folded.budget.force_final_text
        self._approval_response: str | None = None
        self._approval_thread: threading.Thread | None = None
        # 审批等待态（**异步等待**，不阻塞事件循环）：
        # - _approval_lock：注册等待器 / 投递决策的互斥锁（防丢信号）
        # - _approval_waiter / _approval_loop：当前等待的 asyncio 事件
        #   及其所属事件循环——外部 approve_loop 跨线程唤醒用
        #   （call_soon_threadsafe）
        self._approval_lock = threading.Lock()
        self._approval_waiter: asyncio.Event | None = None
        self._approval_loop: asyncio.AbstractEventLoop | None = None
        # ── 权限闸（批次 V2）────────────────────────────────────
        #
        # **实测背景**（2026-11-09 V2）：真实模型执行 `sudo echo ...` 时
        # hard_deny 没拦住——因为直接构造 `AgentLoop` 时 evaluator 是 None，
        # 工具裸执行。`chat_loop.build_chat_agent_loop` 会 setattr 挂上，
        # 但 evals / scheduled / 脚本 / 测试都绕过了它。
        #
        # **为什么默认仍是 None 而不是自动接线**：`AgentLoop` 是**低级构造器**，
        # 大量既有调用方（含 27 个测试）依赖「无 evaluator = 无权限检查」的
        # 旧行为；在构造器里静默加安全策略会让它们全部 fail-closed 拒绝
        # （实测：27 个测试红）。安全策略应由**工厂层**决定。
        #
        # 因此：
        #   - `spec.permission.*` 显式给了 -> 用它（新入口，供工厂/调用方）
        #   - 否则保持 None -> 由 `chat_loop` / 未来其它工厂 setattr 挂载
        # 生产安全由 `chat_loop` 的默认接线 + `AGENTNODES_PERMISSION_MODE` 保证；
        # 直接构造 AgentLoop 的场景（评测/脚本）需要调用方显式传 permission spec。
        _perm = folded.permission
        self._permission_evaluator = _perm.permission_evaluator
        self._permission_gateway = _perm.permission_gateway

    def _init_runtime_tail(self, folded: Any) -> None:
        """Counters, trace writer and the minimal-mode event short-circuit."""
        # Subagent delegation counter (reset per arun())
        self._subagent_count: list[int] = [0]  # mutable ref for SubAgentTool
        # 阶段 5 批②：并行委派组（同一响应内多支 isolation=worktree）的安全件。
        # - count_lock：占槽位是「读 → 判上限 → 写」的原子段，否则并行下第 6 支
        #   能挤过 MAX_SUBAGENTS；
        # - emit_lock：事件 / trace 出口今天假定单线程调用，而并行组的每一支都在
        #   自己的工作线程里发 subagent_* 事件。可重入，允许回调里再 emit。
        self._subagent_count_lock = threading.Lock()
        self._emit_lock = threading.RLock()
        # Trace writer (optional)
        self._trace_writer: TraceWriter | None = None
        if self._minimal:
            # bare：即使调用方传了 trace_dir 也不建 writer——"无 trace"是
            # bare 的"没发生"断言之一（LoopResult.trace_path is None）。
            pass
        elif folded.runtime.trace_dir is not None:
            self._trace_writer = TraceWriter(folded.runtime.trace_dir)
        # bare：事件外发强制短路（on_event/event_bus 置 None——emit/trace
        # 出口本就是「无订阅者即静默」形状，置 None 即零外发零开销）。
        if self._minimal:
            self._on_event = None
            self._event_bus = None

    # ── 收尾与遥测原语（阶段 2 · 批 2：从两个薄转发壳搬入本体）────────
    #
    # **为什么搬**：``loop/lifecycle.py`` 与 ``loop/telemetry.py`` 曾经是
    # ``AgentLoop`` 的两个 mixin 基类，但方法体早已搬到模块级实现
    # （``endings.py`` / ``telemetry/agent_telemetry.py``），壳里只剩 1 行转发。
    # 两个壳文件已删除——它们只为了保留 MRO 形状与旧导入路径。
    #
    # **为什么不改调用点**：这些方法全仓 89 处引用，绝大多数是 ``self._xxx(...)``
    # 形态；改成 ``endings.handle_max_iter(self, ...)`` 要改全部调用点，
    # churn（89 处 + 11 个测试文件）远超收益。**先消除 mixin 这一层，
    # 调用点形态保持不变**——这是本批的收益上限。
    #
    # **方法名不能改**：``_emit`` / ``_trace_and_emit`` 是全仓 32 处引用的咽喉
    # （``loop._emit(...)``），改名即破坏调用方。

    def _handle_iteration_timeout(self, result: Any, iteration: int) -> None:
        """Finalize the result for a per-iteration timeout."""
        _end.handle_iteration_timeout(self, result, iteration)

    def _handle_attempt_timeout(
        self, result: Any, iteration: int, elapsed: float,
    ) -> None:
        """Finalize the result for an attempt-level (整轮) timeout."""
        _end.handle_attempt_timeout(self, result, iteration, elapsed)

    def _finalize_metrics(
        self, result: Any, messages: list[dict[str, Any]], t0: float,
    ) -> None:
        """Populate elapsed/tokens metrics, emit loop_final trace."""
        _end.finalize_metrics(self, result, messages, t0)

    def _run_claim_validation(
        self, result: Any, messages: list[dict[str, Any]],
    ) -> None:
        """Validate metric claims in the final answer against tool results."""
        _end.run_claim_validation(self, result, messages)

    def _fire_hooks(self, method_name: str, *args: Any, **kwargs: Any) -> None:
        """Sync adapter for async CompositeHook methods."""
        _tel.fire_hooks(self, method_name, *args, **kwargs)

    async def _afire_hooks(
        self, method_name: str, *args: Any, **kwargs: Any,
    ) -> None:
        """Async version of _fire_hooks - awaits coroutine hooks directly."""
        await _tel.afire_hooks(self, method_name, *args, **kwargs)

    def _emit(self, event_type: str, data: dict | None = None) -> None:
        """Emit an event to the on_event callback (if set).

        阶段 5 批②：并行委派组的各支在**自己的工作线程**里发 subagent_* 事件，
        而 sink 一直假定单线程（fanout 曾专门用队列把分支事件回流父线程）。
        这里用可重入锁串行化出口；没有锁对象（轻量替身构造的 host）时零开销。
        """
        lock = getattr(self, "_emit_lock", None)
        if lock is None:
            _tel.emit(self, event_type, data)
            return
        with lock:
            _tel.emit(self, event_type, data)

    def _trace_and_emit(self, event_type: str, data: dict | None = None) -> None:
        """Write a trace entry AND emit it onto the event bus."""
        _tel.trace_and_emit(self, event_type, data)

    def emit_tool_progress(
        self,
        *,
        tool: str,
        call_id: str,
        stage: str,
        current: int | None = None,
        total: int | None = None,
        message: str = "",
    ) -> None:
        """Emit a tool_progress event from inside a tool execution."""
        _tel.emit_tool_progress(
            self, tool=tool, call_id=call_id, stage=stage,
            current=current, total=total, message=message,
        )

    # ── Hook sync adapter ─────────────────────────

    def _build_hook_context(
        self, iteration: int, messages: list[dict[str, Any]],
    ) -> AgentHookContext:
        """Build AgentHookContext for the current iteration."""
        return AgentHookContext(iteration=iteration, messages=messages)

    # ── P0-2 D: capability seam builders ────────────────────────

    def _build_data_store(self):
        """Return the default DataStore for this AgentLoop instance, or None.

        Resolution order:
        1. ``self._data_store_override`` (tests / callers that inject one).
        2. The L4 injection slot filled by a process entry point via
           ``register_default_data_store``.
        3. ``None`` — ``ToolContext.data_store`` is Optional, so tools that
           need it fail with their own clear message instead of the whole
           loop refusing to run. A one-time warning makes the gap visible.

        W10-3 (2026-11-04): this used to read the L2 registry directly
        (``from ...foundation.storage import get_store``), which broke when
        the registry moved to ``apps.data_store_registry`` during W7 — the
        import raised ImportError on every tool batch and was logged as
        "step tool_execution failed" while the loop carried on. Importing L2
        from here would fix the crash but add an upward dependency the layer
        gate rejects (L3>L2 went 46 → 47), so the slot lives in L4 and is
        filled by the entry point.
        """
        override = getattr(self, "_data_store_override", None)
        if override is not None:
            return override
        from agentnodes.foundation.storage import get_default_data_store

        store = get_default_data_store()
        if store is None and not getattr(self, "_warned_no_data_store", False):
            self._warned_no_data_store = True
            logger.warning(
                "no default DataStore registered; ToolContext.data_store will "
                "be None. Call register_default_data_store(get_store()) in the "
                "process entry point, or set _data_store_override."
            )
        return store

    def _build_sandbox(self):
        """Return the default ExecutionSandbox for this AgentLoop instance.

        v0.1 always returns a fresh ``StaticSandbox`` rooted at
        ``self.workspace``. Overridable via
        ``self._sandbox_override``.
        """
        override = getattr(self, "_sandbox_override", None)
        if override is not None:
            return override
        from agentnodes.kernel.agent.sandbox import StaticSandbox
        workspace = self.workspace or getattr(self, "_fallback_workspace", None)
        if workspace is None:
            # StaticSandbox needs a workspace; in tests where workspace
            # isn't set we still return a sandbox bound to cwd. Tools
            # that call resolve_write/read without a real workspace
            # already raise PathValidationError, so this is safe.
            from pathlib import Path
            workspace = Path.cwd()
        return StaticSandbox(workspace)

    # ── P1-5: LoopStrategy accessor ──────────────────────────────

    def get_strategy(self):
        """Return the ``LoopStrategy`` resolved from the ``strategy=``
        constructor arg (or the default ReAct strategy when none was
        supplied). v0.1 stores the strategy on ``self._strategy``；统一引擎
        已 consult 它（L7 已落地）。"""
        return self._strategy

    # ── L7 v0.2: step execution with uniform error isolation ──────

    async def _call_step(self, step: Any, ctx: Any) -> StepResult:
        """Execute a strategy Step（T11 后只剩新形状契约）.

        契约：``handle(input, ctx) → StepResult``，经 :func:`maybe_await`
        统一处理 awaitable / 裸返回。T11（2026-11-17）删除了旧形状
        ``execute(ctx, *, async_mode)`` 分支与旧形状适配器——
        无 handle 的 step 视为契约违反，走错误隔离通道。

        错误隔离：异常 → ``StepResult.fail(f"{step.name}: {exc}")``。
        **不再写 ``ctx.should_stop``**——旧 catch 的这个副作用改由读 stop
        通道的 4 个调用点显式回填（compaction/finalization 的 4 个调用点本就
        不读，吞没语义显式化）。见 step-protocol-migration-20261112.md §4。
        """
        try:
            handle = getattr(step, "handle", None)
            if handle is None:
                raise TypeError(
                    f"{type(step).__name__} 没有 handle()（T11 后旧形状 "
                    "execute 契约已删除；step 必须实现 handle(input, ctx)）"
                )
            return await maybe_await(handle(None, ctx))
        except AttemptTimeoutError:
            # 缺口 B 裁决（2026-12-03，改实现）：attempt 级超时是**整轮
            # 终止信号**（legacy core.py:1509 同款放行——`except
            # AttemptTimeoutError: break`），不得吞成 StepResult.fail——
            # 否则引擎兜底把 stop_reason 降级为 "error"，丢失 timeout
            # 语义（超时与真错误不可区分）。engine 兜底已特判
            # AttemptTimeoutError → finished_reason="timeout"。
            raise
        except Exception as exc:  # noqa: BLE001 — isolated per-step
            sname = getattr(step, "name", type(step).__name__)
            logger.warning("step %s failed: %s", sname, exc)
            return StepResult.fail(f"{sname}: {exc}")

    # ── Shared logic (sync-safe: pure logic + trace + emit, no I/O) ──

    def _prepare_run(
        self, task: str, context: str | None,
        history: list[dict[str, Any]] | None = None,
        *, images: list[str] | None = None,
    ) -> tuple[str, LoopResult, list[dict[str, Any]], float]:
        """Assemble full_task, init result/messages, emit loop_start trace."""
        self._maybe_auto_create_hypothesis(task)
        full_task = task
        if context:
            full_task = context + "\n\n" + task
        # P5-4: pre-run 上下文经 ContextHub 收集（原 injector 循环迁入；
        # 整链桥接保持检索 query 的叠加语义，full_task 逐字节等价——
        # docs/archive/2026-10/stage-p54-context-hub-w0-design-20261027.md §2）。
        from agentnodes.kernel.context.protocol import ContextQuery

        bundle = self.context_hub.build(
            ContextQuery(task_text=full_task, session_id=self.session_id),
        )
        if bundle.items:
            full_task = (
                "\n\n".join(item.content for item in bundle.items)
                + "\n\n" + full_task
            )
        result = LoopResult()
        messages = self.context_builder.build_initial_messages(full_task, history=history)
        if images:
            from agentnodes.foundation.llm.vision import image_message_content

            text = messages[-1]["content"]
            messages[-1]["content"] = image_message_content(text, images)
        result.messages = list(messages)
        t0 = time.perf_counter()
        result.started_at = t0
        # A1 budget accounting — reset per run.
        self._budget_tokens = 0
        self._budget_prompt_tokens = 0
        self._budget_completion_tokens = 0
        self._budget_cost_usd = 0.0
        # G8：本回合最近一次真实请求的 prompt_tokens（首迭代 used==0 ⇒ 不渲染）
        self._last_prompt_tokens = 0
        _budget_notice.clear_budget_snapshot(self.session_id)
        self._trace_and_emit("loop_start", {
            "task": task,
            "max_iterations": self.max_iterations,
            "tokens": estimate_tokens(messages),
        })
        return full_task, result, messages, t0

    # ── A1: three-dimensional run budget ────────────────────────────

    def _record_budget_usage(self, response: Any, t0: float) -> None:
        """Accumulate one LLM response's usage into the run budget."""
        if getattr(self, "_minimal", False):
            # bare：预算记账旁路——计数器恒 0（"没发生"断言之一）。
            return
        from agentnodes.kernel.agent.strategy.budget import usage_from_response

        usage = getattr(response, "usage", None) or {}
        total, prompt, completion = usage_from_response(usage)
        self._budget_tokens = getattr(self, "_budget_tokens", 0) + total
        self._budget_prompt_tokens = getattr(self, "_budget_prompt_tokens", 0) + prompt
        self._budget_completion_tokens = getattr(self, "_budget_completion_tokens", 0) + completion

        cfg = getattr(self._strategy, "config", None)
        price_in = getattr(cfg, "price_per_mtok_input", None) if cfg else None
        price_out = getattr(cfg, "price_per_mtok_output", None) if cfg else None
        cost = getattr(self, "_budget_cost_usd", 0.0)
        if price_in:
            cost += (prompt / 1_000_000.0) * float(price_in)
        if price_out:
            cost += (completion / 1_000_000.0) * float(price_out)
        self._budget_cost_usd = cost

    def _context_budget_values(self) -> tuple[int | None, int]:
        """(window, threshold)——threshold 复用压缩器同源函数，不复制公式。"""
        cfg = getattr(self, "config", None)
        window = getattr(cfg, "model_context_tokens", None)
        max_output = getattr(cfg, "model_max_output_tokens", None)
        threshold = _budget_notice.resolve_threshold_tokens(
            getattr(self, "cc", None),
            window,
            max_output,
            threshold_tokens=getattr(self, "threshold_tokens", None),
        )
        return window, threshold

    def _messages_for_llm(self, messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """每次 LLM 请求的消息副本（瞬态预算提示）；关/无用量时原样返回同一列表。"""
        if not _budget_notice.is_budget_notice_enabled():
            return messages
        used = int(getattr(self, "_last_prompt_tokens", 0) or 0)
        if used <= 0:
            return messages
        window, threshold = self._context_budget_values()
        return _budget_notice.with_budget_notice(
            messages, used=used, window=window, threshold=threshold, enabled=True,
        )

    def _note_llm_response(self, response: Any) -> None:
        """记下最近一次真实请求的 prompt_tokens，并刷新 budget 工具可见快照。"""
        usage = getattr(response, "usage", None)
        prompt = 0
        if isinstance(usage, dict):
            try:
                prompt = int(usage.get("prompt_tokens") or 0)
            except (TypeError, ValueError):
                prompt = 0
        if prompt > 0:
            self._last_prompt_tokens = prompt
        window, threshold = self._context_budget_values()
        _budget_notice.record_budget_snapshot(
            getattr(self, "session_id", None),
            window=window,
            used=getattr(self, "_last_prompt_tokens", 0) or 0,
            threshold=threshold,
        )

    def _check_budget(self, t0: float) -> tuple[bool, str | None]:
        """Return (exceeded, reason) against LoopConfig budget limits (A5)."""
        from agentnodes.kernel.agent.runtime.policy import StopPolicy, limits_from_config

        cfg = getattr(self._strategy, "config", None)
        if cfg is None:
            return False, None
        policy = getattr(self, "_stop_policy", None)
        if policy is None or policy.limits != limits_from_config(cfg):
            policy = StopPolicy(limits_from_config(cfg))
            self._stop_policy = policy
        decision = policy.decide(
            tokens=getattr(self, "_budget_tokens", 0),
            cost_usd=getattr(self, "_budget_cost_usd", 0.0),
            started_at=t0,
        )
        return decision.should_stop, decision.reason

    def _emit_compaction(
        self, applied: list[str], iteration: int, result: LoopResult,
    ) -> None:
        """Extend compression_applied, emit compression trace + compact events."""
        result.compression_applied.extend(applied)
        self._trace_and_emit("compression", {"applied": applied, "iteration": iteration})
        for layer in applied:
            self._emit("compact", {
                "layer": layer,
                "iteration": iteration,
                "summary": f"Context compression: {layer}",
            })

    def _emit_iter_start(self, iteration: int, messages: list[dict[str, Any]]) -> None:
        """Emit iter_start trace + event, set _current_iter."""
        self._trace_and_emit("iter_start", {
            "iteration": iteration,
            "tokens": estimate_tokens(messages),
            "max_iterations": self.max_iterations,
        })
        self._current_iter = iteration

    def _effective_max_iterations(self) -> int:
        """Effective iteration cap (explicit strategy config wins)."""
        if self._strategy_explicit:
            return getattr(
                self._strategy.config, "max_iterations", self.max_iterations,
            )
        return self.max_iterations

    def _is_final_iteration(self, iteration: int) -> bool:
        return iteration >= self._effective_max_iterations()

    def _effective_tools(self, iteration: int) -> list[Any] | None:
        """Tool definitions for this iteration.

        With ``force_final_text`` the final iteration passes
        ``tools=None`` so the model must answer in text.

        **批次 V3-a**：按 ``task_signature`` 做 tier-1 tool_set 裁剪
        （``get_definitions_for`` 在 signature 为空时与 ``get_definitions()``
        **完全等价**——``tools.py:881-882``），所以默认路径零变化。
        这是路径 A 相对路径 B 唯一缺的能力，补齐后两条路径的能力集一致。
        """
        if self._force_final_text and self._is_final_iteration(iteration):
            return None
        if self._task_signature:
            return self.registry.get_definitions_for(
                self._task_signature,
                workspace=self._harness_scope_workspace(),
            ) or None
        return self.registry.get_definitions() or None

    async def _with_iteration_timeout(
        self, coro: Any, iteration: int, result: LoopResult,
    ) -> Any:
        """Await ``coro`` with the per-iteration wall-clock timeout.

        On timeout the result is finalized with
        ``finished_reason="timeout"`` and ``None`` is returned (the
        caller breaks the loop on a None response).
        """
        timeout = self._iteration_timeout_s
        attempt_timeout = False
        llm_outcome_state: str | None = None
        if self._attempt_deadline is not None:
            remaining = max(0.0, self._attempt_deadline - time.monotonic())
            if timeout is None or remaining <= timeout:
                timeout = remaining
                attempt_timeout = True
        if timeout is None:
            return await coro
        task = asyncio.ensure_future(coro)
        try:
            response = await asyncio.wait_for(task, timeout=timeout)
        except (asyncio.TimeoutError, TimeoutError):
            if not task.cancelled() and self._iteration_timeout_s is None:
                raise
            if not attempt_timeout or not task.cancelled():
                self._handle_iteration_timeout(result, iteration)
                return None
            # 批 4a（§10.5）：attempt 截止触发——取消已交付并等待完成。
            # 实际状态按机制判：原生异步 → stopped；sync-only 桥弃等、
            # 工作线程机制已知继续 → still_running（非强弱排序）。
            llm_outcome_state = (
                "still_running"
                if getattr(self.client, "is_sync_only_bridge", False)
                else "stopped"
            )
        else:
            if (
                self._attempt_deadline is None
                or time.monotonic() < self._attempt_deadline
            ):
                return response
            # 批 4a（§10.5）：响应晚于截止返回 → 实际状态"已返回（拒收）"
            llm_outcome_state = "returned"

        if llm_outcome_state is not None:
            self._record_timeout_outcome(
                "llm", type(getattr(self, "client", None)).__name__,
                TIMEOUT_CAPABILITY_ABANDONABLE
                if getattr(self.client, "is_sync_only_bridge", False)
                else TIMEOUT_CAPABILITY_CANCELLABLE,
                llm_outcome_state,
            )
        self._handle_attempt_timeout(
            result, iteration, time.monotonic() - self._started_at,
        )
        ctx = getattr(self, "_skeleton_ctx", None)
        if ctx is not None and getattr(ctx, "result", None) is result:
            ctx._ending_emitted = True
        return None

    def _with_iteration_timeout_sync(
        self, fn: Callable[[], Any], iteration: int, result: LoopResult,
    ) -> Any:
        """Blocking variant: post-call elapsed check (SwarmWorker parity).

        A blocking ``client.chat`` cannot be cancelled safely from the
        same thread; like SwarmWorker we measure the wall clock after
        the call returns and terminate when it exceeded the budget.
        """
        t0 = time.perf_counter()
        out = fn()
        # 批 4a（§10.5）：同步调用不可取消（unstoppable）——截止后发现
        # 已自然返回 → 实际状态"returned"（结果拒收），不得记"仍在运行"。
        if (
            self._attempt_deadline is not None
            and time.monotonic() >= self._attempt_deadline
        ):
            self._record_timeout_outcome(
                "llm", type(getattr(self, "client", None)).__name__,
                TIMEOUT_CAPABILITY_UNSTOPPABLE, "returned",
            )
        if (
            self._iteration_timeout_s is not None
            and (time.perf_counter() - t0) > self._iteration_timeout_s
        ):
            self._handle_iteration_timeout(result, iteration)
            return None
        return out

    def run(
        self,
        task: str,
        *,
        context: str | None = None,
        history: list[dict[str, Any]] | None = None,
    ) -> LoopResult:
        """Run the loop until done (sync path).

        Args:
            task: User task description.
            context: Optional context to prepend to task (e.g., current_state).
            history: Optional prior conversation turns in OpenAI
                ``{"role": ..., "content": ...}`` format. Inserted between
                the system prompt and the current user message so the LLM
                has full conversation context.

        Returns:
            LoopResult with answer, iterations, tool_calls_made, finished_reason.
        """
        logger.info("[AGENT] run start task_len=%d history_len=%d",
                   len(task), len(history) if history else 0)

        # attempt 级超时计时起点（**实际执行开始**，不含排队）。
        self._begin_attempt_deadline()

        # Log compaction messages in history
        if history:
            compaction_count = sum(1 for h in history
                                  if h.get("role") == "user"
                                  and "<conversation-checkpoint>" in h.get("content", ""))
            logger.info("[AGENT] compaction_in_history=%d", compaction_count)

        return _run_coro_in_sync(
            self.arun(task, context=context, history=history)
        )

    # ── attempt 级超时（顺序⑤ 缺口①）──────────────────────────

    def _begin_attempt_deadline(self) -> None:
        """设定 attempt 级 deadline（**从实际执行开始**计时，不含排队）。

        ``_attempt_timeout_s`` 由装配根注入（``AGENTNODES_CHAT_ATTEMPT_TIMEOUT``，
        默认 600 秒；0 = 禁用）。禁用时 deadline 为 None，检查点跳过。
        """
        self._started_at = time.monotonic()
        self._timeout_tool_outcomes = []  # 批 4a：每次 attempt 重置
        timeout = self._attempt_timeout_s
        if timeout is None or timeout <= 0:
            self._attempt_deadline = None
            return
        self._attempt_deadline = self._started_at + timeout

    def _record_timeout_outcome(
        self, kind: str, name: str, declared: str, state: str,
    ) -> None:
        """批 4a（§10.5）：按调用记录超时时的**实际**结果（声明 ≠ 事实）。

        :param state: 实际观测值——``stopped``（取消已交付且等待完成 /
            隔离进程确认退出）/ ``still_running``（弃等且机制已知继续）/
            ``returned``（截止后发现已自然返回，结果拒收）/
            ``unknown``（无观察通道）。未知必须显式记 unknown，
            **不得由声明推断**；并发调用按调用分别记录。
        """
        outcomes = getattr(self, "_timeout_tool_outcomes", None)
        if outcomes is None:
            return
        outcomes.append({
            "kind": kind, "name": name, "declared": declared, "state": state,
        })

    def _check_attempt_timeout(
        self, iteration: int, result: Any = None, *, finalize: bool = True,
    ) -> None:
        """Check the attempt deadline at execution boundaries.

        On expiry emit the timeout ending and raise :class:`AttemptTimeoutError`.
        This cannot interrupt a blocking tool or undo an external side effect.

        :param result: 已有的 ``LoopResult``（legacy 路径传入）；None = 引擎
            路径尚未产出结果载体，用轻量替身仅供事件字段（tool_calls_made=0）。
        """
        if self._attempt_deadline is None:
            return
        now = time.monotonic()
        if now < self._attempt_deadline:
            return
        elapsed = now - self._started_at
        if finalize:
            ctx = getattr(self, "_skeleton_ctx", None)
            carrier = result
            if carrier is None and ctx is not None:
                carrier = getattr(ctx, "result", None)
            if carrier is None:
                carrier = LoopResult()
            if carrier.finished_reason != "timeout":
                self._handle_attempt_timeout(carrier, iteration, elapsed)
            if ctx is not None and getattr(ctx, "result", None) is carrier:
                ctx._ending_emitted = True
        raise AttemptTimeoutError(
            f"attempt timed out after {self._attempt_timeout_s}s "
            f"(elapsed {elapsed:.1f}s, iteration {iteration})",
        )

    # ── Async public API ──────────────────────────

    async def arun(
        self,
        task: str,
        *,
        context: str | None = None,
        history: list[dict[str, Any]] | None = None,
        engine: str | None = None,
        images: list[str] | None = None,
    ) -> LoopResult:
        """Async version of run() - all I/O points use await.

        Uses ``client.astream()`` / ``client.achat()`` for LLM calls and
        ``asyncio.gather()`` for parallel readonly tools. Tool implementations
        may still block the event loop.

        Args:
            task: The user's task description.
            context: Optional goal-context prefix prepended to the task.
            history: Optional prior conversation turns in OpenAI
                ``{"role": ..., "content": ...}`` format. Inserted between
                the system prompt and the current user message so the LLM
                has full conversation context.
            engine: ``"skeleton"``（**唯一实现**）。``"legacy"`` 已被
                **显式拒绝**（阶段 2 批 3 退役了 legacy 循环体）——见下方
                「退役后的回退链」说明。
                引擎：``LoopEngine`` 消费 deciders 的状态机。

        **退役后的回退链**（阶段 2 批 3）：两个环境变量**仍在读取**
        （``AGENTNODES_ENGINE`` / ``AGENTNODES_SKELETON``），但 legacy 值
        不再有可回退的目标 ⇒ 改为**显式报错**（fail-loud + 迁移提示），
        既不静默失效也不静默映射：

        - ``AGENTNODES_ENGINE=skeleton`` / ``engine="skeleton"`` → 统一引擎（等价默认）
        - ``AGENTNODES_ENGINE=legacy`` / ``AGENTNODES_SKELETON=0`` → **报错**
          （旧名不再有任何效果，请移除）

        Returns:
            LoopResult with answer, iterations, tool_calls_made, finished_reason.
        """
        self._ensure_trace_context()
        # attempt 级超时计时起点（**实际执行开始**，不含排队）。
        self._begin_attempt_deadline()
        if engine is None:

            # 回退链（保留读取点，legacy 值显式拒绝）：
            #   AGENTNODES_ENGINE=legacy  → 旧循环体已退役 → 报错（迁移提示）
            #   AGENTNODES_ENGINE=skeleton → 统一引擎（显式，等价默认）
            #   AGENTNODES_SKELETON=0     → legacy 的兼容别名 → 同上，报错
            env_engine = EnvConfig.current().get_str("AGENTNODES_ENGINE").strip().lower()
            if env_engine == "legacy" or EnvConfig.current().get_str("AGENTNODES_SKELETON") == "0":
                raise ValueError(_LEGACY_RETIRED_MSG)
            engine = "skeleton"
        elif engine != "skeleton":
            raise ValueError(_LEGACY_RETIRED_MSG)
        if images:
            return await self._run_via_skeleton(task, context, history, images)
        return await self._run_via_skeleton(task, context, history)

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

    # ── DSH-inspired: steering inbox ──────────────────────────────

    def inject(self, message: dict[str, Any]) -> None:
        """Queue a message for injection at the next pre-step boundary.

        The message is drained at the start of each iteration (after
        compaction, before LLM call).  This enables mid-loop steering
        — e.g. injecting user corrections or external context while the
        agent is still running.

        Non-blocking: always succeeds.  Messages are FIFO.
        """
        self._inbox.put_nowait(message)

    async def ainject(self, message: dict[str, Any]) -> None:
        """Async variant of inject()."""
        await self._inbox.put(message)

    def _drain_inbox(self, messages: list[dict[str, Any]]) -> None:
        """Drain all queued inbox messages into the conversation."""
        # **批次 V3-b**：外部注入源合流。``_inbox`` 是进程内 API 的
        # asyncio.Queue（``inject``/``ainject``）；GraphEngine 编排路径的
        # steer 走 mailbox 的 ``SteerInbox``——经构造方挂到本钩子，在同一
        # 安全点（compaction 后、LLM 前）进入会话。合批形状与原 react 节点
        # 逐字一致（单条 user 消息、``"\\n\\n".join``）；失败不崩轮。
        hook = getattr(self, "_inbox_drain_hook", None)
        if hook is not None:
            try:
                texts = hook() or []
            except Exception:  # noqa: BLE001 — 注入失败不崩轮（react 同款）
                texts = []
            if texts:
                messages.append(
                    {"role": "user", "content": "\n\n".join(str(t) for t in texts)}
                )
        while not self._inbox.empty():
            try:
                msg = self._inbox.get_nowait()
                messages.append(msg)
            except asyncio.QueueEmpty:
                break

    async def _get_response(
        self,
        messages: list[dict[str, Any]],
        iteration: int,
        async_mode: bool,
        hook_ctx: Any,
        result: LoopResult,
    ) -> "LLMResponse | None":
        """Chat/stream call with the non-streaming fallback.

        Returns the response, or ``None`` when the stream-fallback error
        path already fired ``on_error`` (caller breaks the loop).
        Raises ``LLMError`` when the error was NOT stream-fallback-eligible
        (caller handles + fires ``on_error``).
        """
        # ── 发 provider 前的序列自检（阶段 2 · 批 4 · 方案 A）─────────
        # 漏 rebind 的历史事故（provider 400）在这里提前成**本地可读错误**，
        # 形状与 provider 错误路径完全一致（result.error + error 事件 +
        # on_error + 返回 None）——**不改既有语义**（坏序列本来必被拒）。
        seq_error = _message_sequence_error(messages)
        if seq_error is not None:
            exc = LLMConfigError(seq_error)
            self._handle_llm_error(exc, iteration, result)
            await self._afire_hooks("on_error", hook_ctx, exc)
            return None
        # G8：每次请求的消息副本（末尾瞬态预算提示）——消息本体与落库不受污染。
        # 关 / 无用量时 call_messages is messages（零拷贝）。
        call_messages = self._messages_for_llm(messages)
        try:
            if self._stream_mode:
                # §9 复核修复：此前硬编码 tools=None → 流式路径的
                # context.breakdown 工具段（tool_prompt / system_tool_schemas /
                # mcp_tool_schemas）恒为 0，与"模型能调用工具"自相矛盾。
                # _effective_tools 是纯读取，提前调用无副作用。
                tools = self._effective_tools(iteration)
                # Trace LLM request envelope before streaming
                self._trace_llm_request(messages, iteration, tools=tools)
                if async_mode:
                    resp = await self._with_iteration_timeout(
                        self._astream_chat(messages, iteration), iteration, result,
                    )
                    self._note_llm_response(resp)
                    return resp
                resp = self._with_iteration_timeout_sync(
                    lambda: self._stream_chat(messages, iteration), iteration, result,
                )
                self._note_llm_response(resp)
                return resp
            tools = self._effective_tools(iteration)
            # Trace LLM request envelope before non-streaming call
            self._trace_llm_request(messages, iteration, tools=tools)
            if async_mode:
                resp = await self._with_iteration_timeout(
                    self.client.achat(call_messages, tools=tools), iteration, result,
                )
                self._note_llm_response(resp)
                return resp
            resp = self._with_iteration_timeout_sync(
                lambda: self.client.chat(call_messages, tools=tools), iteration, result,
            )
            self._note_llm_response(resp)
            return resp
        except LLMError as exc:
            if not (self._stream_mode and not self._is_stream_required_error(exc)):
                raise
            # Streaming failed for non-streaming-required reasons
            # (e.g. provider doesn't support SSE, parsing error on a
            # partial chunk). Fall back to non-streaming chat().
            try:
                tools = self._effective_tools(iteration)
                # Trace fallback LLM request
                self._trace_llm_request(messages, iteration, tools=tools)
                if async_mode:
                    resp = await self._with_iteration_timeout(
                        self.client.achat(call_messages, tools=tools), iteration, result,
                    )
                    self._note_llm_response(resp)
                    return resp
                resp = self._with_iteration_timeout_sync(
                    lambda: self.client.chat(call_messages, tools=tools), iteration, result,
                )
                self._note_llm_response(resp)
                return resp
            except LLMError as exc2:
                self._handle_llm_error(exc2, iteration, result)
                await self._afire_hooks("on_error", hook_ctx, exc2)
                return None

    @staticmethod
    def _response_to_assistant_msg(response: LLMResponse) -> dict[str, Any]:
        """Convert LLMResponse to an assistant message dict."""
        msg: dict[str, Any] = {
            "role": "assistant",
            "content": response.content,
        }
        if response.has_tool_calls():
            msg["tool_calls"] = [
                {
                    "id": tc.id,
                    "type": "function",
                    "function": {
                        "name": tc.name,
                        "arguments": json.dumps(tc.arguments, ensure_ascii=False),
                    },
                }
                for tc in response.tool_calls
            ]
        return msg


    def _trace(self, entry: dict[str, Any]) -> None:
        """Write a trace entry if trace writer is active.

        批次 13 S3-b1：实现搬到 ``telemetry.agent_telemetry.trace``（全仓 32 处按
        方法名引用，故名字保留在此）。

        阶段 5 批②：与 ``_emit`` 共用同一把锁 —— trace 写的是**同一个文件对象**
        （``TraceWriter`` 只 open 一次后反复 write+flush），并行组的支线同时写
        会让 JSONL 行互相穿插。
        """
        lock = getattr(self, "_emit_lock", None)
        if lock is None:
            _tel.trace(self, entry)
            return
        with lock:
            _tel.trace(self, entry)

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

    def _trace_llm_request(
        self,
        messages: list[dict[str, Any]],
        iteration: int,
        tools: list[dict[str, Any]] | None = None,
    ) -> None:
        """Log full LLM request envelope (DSH request/header pattern).

        批次 13 S3-b1：实现（95 行）搬到 ``telemetry.agent_telemetry.trace_llm_request``。
        两个 sink 的语义与阈值保持不变。
        """
        _tel.trace_llm_request(self, messages, iteration, tools)

    # ── P3-d: Goal + Hypothesis integration ────────

    def _maybe_auto_create_hypothesis(self, task: str) -> None:
        """Auto-create an exploring hypothesis per (strategy, market) on first run.

        Per the P3-b user decision, this fires only when:
          - enable_hypothesis_auto_create is True
          - session_id is set
          - strategy_name is set
          - registry has no matching (strategy, market) hypothesis yet

        Failures are swallowed (logged at most) to avoid breaking the loop.

        **批次 13 附录 §4**：``hypothesis.auto_creator`` 这个 capability
        目前**未注册**（随 hypothesis 子系统一起归档在
        ``testcase/golden/apps/hypothesis/``，见 ``apps/capabilities.py:64``），
        因此本函数每一次都会在 ``resolve()`` 处抛
        ``CapabilityNotFound`` 并被下面的 ``except`` 吞掉——功能实际不存在。
        默认值已改为 ``False`` 以免开关谎报；hypothesis 恢复注册后
        再把它翻回 ``True``。
        """
        if not self.enable_hypothesis_auto_create:
            return
        if not self.session_id or not self.strategy_name:
            return
        try:
            from agentnodes.kernel.agent.capability import resolve

            HypothesisAutoCreator = resolve("hypothesis.auto_creator")
            creator = HypothesisAutoCreator()
            hyp = creator.maybe_auto_create(
                session_id=self.session_id,
                strategy_name=self.strategy_name,
                initial_thesis=task,
                # FIXME: hardcoded market. The unified market detection
                # (core/utils/market_detection.py) was standardized in
                # Phase 4-3; this call site should resolve the market
                # from the detected asset universe instead of assuming
                # A-shares.
                market="a_share",
            )
            if hyp is not None:
                self._trace({
                    "type": "hypothesis_auto_created",
                    "hypothesis_id": hyp.hypothesis_id,
                    "title": hyp.title,
                })
        except Exception as exc:                     # noqa: BLE001  假设自动创建机制失败只 debug：假设机制绝不打断 agent 主循环
            # Never let hypothesis machinery break the agent loop
            self._trace({
                "type": "hypothesis_auto_create_failed",
                "error": str(exc),
            })

    def _get_goal_snapshot(self) -> dict[str, Any] | None:
        """Return the raw goal snapshot for continuation checks.

        Returns None when no active goal exists or on failure.
        """
        if not self.enable_goal_injection:
            return None
        if not self.session_id:
            return None
        try:
            return _get_goal_store().get_current_snapshot(self.session_id)
        except Exception:  # noqa: BLE001  目标快照读取失败返回 None：按无目标处理，不抛进循环
            return None

    # ── Git commit after run ──────────────────────

    def _git_commit(self, task: str, result: LoopResult) -> None:
        """Auto-commit workspace changes after run."""
        if not self.auto_git_commit or self.workspace is None:
            return
        try:
            msg = f"agent: {result.finished_reason} | {task[:80]}"
            ok = git_commit(self.workspace, msg)
            if ok:
                self._trace({"type": "git_commit", "message": msg})
        except Exception as exc:                    # noqa: BLE001  自动 git commit 失败只 warning 并记 trace：提交是收尾增强，失败不改变本轮结果
            logger.warning("git commit failed: %s", exc)
            self._trace({"type": "git_commit_error", "error": str(exc)})


__all__ = ["AgentLoop", "LoopResult"]

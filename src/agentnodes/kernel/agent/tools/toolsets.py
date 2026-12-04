"""Named toolsets for Agent runs (A2).

Single source of truth for role / task → tool whitelist.

**只收通用能力**（2026-11-06 批次 4 · 三步走第一步）：本表是 kernel 内置的
"标准库"——类比 Python 的 ``builtins``，只放平台无关、任何 agent 都可能用到的
工具。业务域工具（量化/回测/因子）不在此表，它们由 L2 插件自带工具清单，
在装配期经 ``CapabilityRegistry`` 注入（见 ``apps/agent_plugins/``）。

历史上的 10 个业务角色（researcher / data_quality / factor_analyst /
strategist / portfolio_construction / risk_controller / attribution_analyst /
anti_overfit_analyst / backtest_diagnostics / evaluator）已迁到
``apps/agent_plugins/quant.py``，本表不再持有它们。

Fail-safe: unknown toolset name resolves to the minimal read-only set.
``None`` / ``\\"full\\"`` means "do not filter".
"""

from __future__ import annotations

from typing import Iterable

from agentnodes.kernel.agent.tools.core import ToolRegistry

# Name → tool names. Keep lists small: every entry costs prompt tokens.
#
# **只收通用工具**。此处出现的每个名字都必须能在 ``build_default_registry()``
# 里找到（`scripts/arch/check_tool_refs.py` 强制）。
TOOLSETS: dict[str, list[str]] = {
    # Absolute minimum: look around + ask for docs.
    "minimal": [
        "read",
        "list",
        "tool_help",
    ],
    # Generic chat assistant: read, write, browse, run commands.
    "chat": [
        "read",
        "list",
        "write",
        "websearch",
        "webfetch",
        "shell",
        "run_bg_command",
        "tool_help",
    ],
    # Read-only exploration (code/data archaeology).
    "explorer": [
        "read",
        "list",
        "list_history",
        "git_diff",
        "websearch",
        "webfetch",
        "tool_help",
    ],
    # Code editing / implementation work.
    "coder": [
        "read",
        "list",
        "grep",
        "edit",
        "write",
        "git_diff",
        "list_history",
        "shell",
        "run_bg_command",
        "todowrite",
        "tool_help",
    ],
    # Planning: think about what to do next, no side effects.
    "planner": [
        "read",
        "list",
        "list_history",
        "todowrite",
        "tool_help",
    ],
    # Reviewing someone else's work.
    "critic": [
        "read",
        "list",
        "list_history",
        "git_diff",
        "tool_help",
    ],
    # Delegating to sub-agents.
    "orchestrator": [
        "read",
        "list",
        "task",
        "todowrite",
        "skill",
        "list_skills",
        "tool_help",
    ],
    # Default full-capability agent (everything the registry offers).
    "general": [
        "read",
        "list",
        "grep",
        "edit",
        "write",
        "git_diff",
        "list_history",
        "websearch",
        "webfetch",
        "shell",
        "run_bg_command",
        "task",
        "skill",
        "list_skills",
        "todowrite",
        "show_chart",
        "show_report",
        "read_document",
        "tool_help",
    ],
}

# Unfiltered pass-through.
FULL = "full"
MINIMAL = "minimal"

#: **插件 id → 工具集** 的映射（阶段 3 批 1′ 裁决「甲」）。
#:
#: 业务插件（``apps/agent_plugins/quant.py``）的 id 与本表的键**不是同一套命名空间**
#: ——量化工具包随减法批次删除后，插件 id 在 ``TOOLSETS`` 里没有对应项
#: ⇒ 任何按插件 id 解析的调用方都会 **fail-safe 到 minimal**（3 个工具），
#: 且**静默**：调用方拿到的是一个「能跑但没工具」的集合。
#:
#: 这张表把「插件 id 想要的工具面」显式写下来，让 eval 侧可以**按意图**解析，
#: 而不是靠 fail-safe 蒙对。
#:
#: **⚠️ 刻意不进 ``resolve_toolset`` 的默认路径**：
#: ``factory/role_factory.py::_get_tool_whitelist`` 直接调 ``resolve_toolset``；
#: 若这里被默认采纳，``researcher`` / ``evaluator`` / ``study_*`` 4 个角色的
#: 工具面会**连带改变**——而「这 4 个角色要不要补齐工具集」是**未裁决**项
#: （见 ``docs/design/agent-stage3-tool-surface-plan-20261204.md`` §9.4-3）。
#: ⇒ 映射只在 **eval 侧专用解析函数**里生效，其余调用面行为**零变化**。
#:
#: 取值口径：每个值都必须是 ``TOOLSETS`` 的键。
#: **元组**而非单值：同一插件 id 下个别任务的 ``expected_tools`` / ``forbidden_tools``
#: 可能互斥（例：``strategist`` 组里「要 write」与「禁 write」并存）⇒ 允许备选集。
#: **第一个元素是默认/推荐值**。
PLUGIN_TOOLSET_ALIASES: dict[str, tuple[str, ...]] = {
    # 研究类：只读 + 历史 + 检索（量化因子/IC/回撤诊断都属「读数据看结论」）。
    "factor_analyst": ("explorer",),
    "data_quality": ("explorer",),
    "attribution_analyst": ("explorer",),
    "backtest_diagnostics": ("explorer",),
    # 评审类：读 + 历史 + diff（风控/评估/反过拟合都属「审已有产出」）。
    "risk_controller": ("critic",),
    "evaluator": ("critic",),
    "anti_overfit_analyst": ("critic",),
    # 策略类：默认 ``coder``（要 write + git_diff）；
    # ``critic`` 是**备选**——``git-diff-only`` 那条禁 write ⇒ 不能用含 write 的集。
    # 注：**每个含 write 的集都同时含 ``run_bg_command``** ⇒ 「要 write 且禁
    # run_bg_command」在当前 TOOLSETS 表上无解，该暴露已登记在
    # ``tests/baselines/eval_golden_anchor.json`` 的 ``forbidden_exposure`` 里。
    "strategist": ("coder", "critic"),
    # 采集类：需要历史 + 读。
    "study_collector": ("explorer",),
}


def resolve_plugin_toolset(name: str | None) -> str | None:
    """**eval 侧专用**：把插件 id 解析成 ``TOOLSETS`` 的键。

    与 :func:`resolve_toolset` 的区别（**刻意不同**）：

    - 本函数**只**认「``TOOLSETS`` 的键」或「:data:`PLUGIN_TOOLSET_ALIASES` 里的插件 id」；
      其余名字返回 ``None``（**不** fail-safe 到 minimal——调用方要能区分
      「解析到了」与「没解析到」，否则失配会重新变成静默的）。
    - 插件 id 取其**默认集**（元组第一个）；要选备选集时由调用方按任务约束自选。
    - 本函数**不**被 ``resolve_toolset`` 调用 ⇒ ``role_factory`` 等默认调用面
      的行为**零变化**（§9.4-3 未裁决）。

    >>> resolve_plugin_toolset("factor_analyst")
    'explorer'
    >>> resolve_plugin_toolset("minimal")
    'minimal'
    >>> resolve_plugin_toolset("no_such_thing") is None
    True
    """
    if not name:
        return None
    key = name.strip().lower()
    if key in TOOLSETS:
        return key
    alias = PLUGIN_TOOLSET_ALIASES.get(key)
    return alias[0] if alias else None


def resolve_toolset(
    name_or_tools: str | Iterable[str] | None,
) -> list[str] | None:
    """Resolve a toolset spec to a concrete allow-list.

    - ``None`` / ``\"full\"`` → None (no filtering)
    - ``\"<known-name>\"``   → that list
    - unknown name          → minimal (fail-safe)
    - iterable of names     → that list (explicit override)
    """
    if name_or_tools is None:
        return None
    if isinstance(name_or_tools, str):
        key = name_or_tools.strip().lower()
        if key in ("", FULL, "all", "none"):
            return None
        if key in TOOLSETS:
            return list(TOOLSETS[key])
        return list(TOOLSETS[MINIMAL])
    return [str(x) for x in name_or_tools]


def apply_toolset(
    registry: ToolRegistry,
    toolset: str | Iterable[str] | None,
    *,
    deny: Iterable[str] | None = None,
) -> ToolRegistry:
    """Return a registry filtered to the toolset (then minus ``deny``)."""
    allow = resolve_toolset(toolset)
    deny_list = [str(x) for x in (deny or [])]
    if allow is None and not deny_list:
        return registry
    return registry.restricted(allow=allow, deny=deny_list or None)


def toolset_names() -> list[str]:
    """All defined toolset names (sorted)."""
    return sorted(TOOLSETS)


__all__ = [
    "FULL",
    "MINIMAL",
    "PLUGIN_TOOLSET_ALIASES",
    "TOOLSETS",
    "apply_toolset",
    "resolve_plugin_toolset",
    "resolve_toolset",
    "toolset_names",
]

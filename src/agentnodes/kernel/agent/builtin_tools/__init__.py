"""内置 Agent 工具（按域拆分模块，本文件为注册中枢）。

域模块:
    file_tools            文件: read_file / list_files / write_file
    workspace_tools       工作区: git_diff / list_history / list_skills / load_skill
    options_tools         期权定价: options_pricing
    help_tools            工具文档: tool_help

**业务工具已归位 L2（2026-11-05 批次 6）**：原本住在本目录的六个业务工具
模块（调用的全是业务能力 factor.compute / db.* / backtest.*，属「L3 里的 L2」）
已 git mv 到 L2，由 ``apps/capabilities.py`` 注册成
``tool.*`` kind，本中枢通过 :func:`_register_business_tools` 从 registry 拉取。
唯一幸存的 ``goal_tools`` 现住 ``apps/goal_tools.py``（2026-11-17 批次 α
自 ``apps/builtin_tools/`` 平铺）。

**2026-11-06 批次 1 收尾**：其中 5 个模块（factor_tools / data_tools /
backtest_tools / backtest_analysis_tools / data_clean_tools）已删除——它们
依赖的能力全随批次 4/5 直删，W1 能力自检证明永远注册不上。只剩
``goal_tools``（R1 恢复 apps/goal 后可用）。考古锚见
``apps/capabilities.py`` 的模块注释。

降级语义（W1 起）：kind 缺失由 ``CapabilityRegistry`` 在**注册期**整组拒绝
（不再注册壳），并 emit ``capability.skipped``（WARNING 级）。本中枢在这里
补一层 debug 日志，属于双保险而非唯一防线。
"""
from __future__ import annotations

import logging
from pathlib import Path

from agentnodes.kernel.agent.builtin_tools.file_tools import (
    EditFileTool,
    ListFilesTool,
    ReadFileTool,
    WriteFileTool,
)
from agentnodes.kernel.agent.builtin_tools.help_tools import ToolHelpTool
from agentnodes.kernel.agent.builtin_tools.options_tools import OptionsPricingTool
from agentnodes.kernel.agent.builtin_tools.workspace_tools import (
    GitDiffTool,
    ListHistoryTool,
    ListSkillsTool,
    LoadSkillTool,
)
from agentnodes.kernel.agent.tools.core import ToolRegistry

logger = logging.getLogger(__name__)


#: 业务工具 kind → 在 ToolRegistry 里的注册方式。
#:
#: 每个 kind 的工厂返回 ``list[BaseTool]``（一个模块可以产多个工具）。
#: 实现住在 ``apps/goal_tools.py``（L2），由 apps 侧注册。
#:
#: **2026-11-06 批次 1 收尾**：只剩 ``tool.goal``。其余五组（factor / data /
#: backtest / backtest_analysis / data_clean）的实现模块已删除——依赖的
#: 能力全随批次 4/5 直删，W1 自检证明永远注册不上。
BUSINESS_TOOL_KINDS = (
    "tool.goal",
)


def _register_business_tools(registry: ToolRegistry) -> None:
    """从 CapabilityRegistry 拉业务工具（L2 提供的实现）。

    每个 kind 的工厂返回 ``list[BaseTool]``；kind 缺失或工厂抛错时
    跳过该组并记 debug 日志——**框架不因业务能力缺失而启动失败**，
    这是 L3→L2 端口化已经建立的模式（与 ``resolve("db.get_connection")``
    的调用点一致）。

    **不在此处 import apps**（2026-11-05）：那会是一条真实的 L3→L2 上行
    违规（门禁按 import 语句计，实测 +1）。补注册交由
    ``capability.resolve()`` 内部的 ``_ensure_registered()`` 完成——它只读
    ``sys.modules`` 里**已被别处 import 过**的 apps，不产生新 import。
    调用方（CLI/MCP/测试）应在需要业务工具前先 ``import agentnodes.apps``。
    """
    from agentnodes.kernel.agent.capability import (
        CapabilityNotFound,
        resolve,
    )

    for kind in BUSINESS_TOOL_KINDS:
        try:
            tools = resolve(kind)
        except CapabilityNotFound:
            logger.debug("business tool kind not registered: %s", kind)
            continue
        except Exception as exc:  # noqa: BLE001  按 kind 解析业务工具集失败只 debug 并 continue：单个 kind 未注册不阻断其余 kind 注册
            logger.debug("business tool kind resolve failed: %s (%s)", kind, exc)
            continue
        # ``resolve()`` 已执行 factory，返回值就是工厂产物（这里是 list[BaseTool]）。
        if tools is None:
            logger.debug("business tool kind returned None: %s", kind)
            continue
        if not isinstance(tools, (list, tuple)):
            tools = [tools]
        for tool in tools:
            try:
                registry.register(tool)
            except Exception as exc:  # noqa: BLE001  单个业务工具注册失败只 warning：一个坏工具不能中断整批默认工具注册
                logger.warning("register business tool failed (%s): %s", kind, exc)


def _mcp_configured(workspace: Path | None = None) -> bool:
    """有没有配置外部 MCP server（决定要不要接外部工具）。

    **只做「文件在不在」的判定**（两次 stat）——真正的解析在
    `MCPConfig.resolve()` 里。未配置 ⇒ `build_default_registry()`
    与改动前**逐字节一致**（不 spawn 任何进程）。
    """
    try:
        from agentnodes.foundation.config.mcp import MCPConfig

        cfg = MCPConfig.current()
        if cfg.user_config_path().exists():
            return True
        if workspace is not None and cfg.workspace_config_path(workspace).exists():
            return True
    except Exception:  # noqa: BLE001 —— MCP 配置探测异常只 debug：配置层失败不该阻断工具注册表构建
        logger.debug("MCP config probe failed", exc_info=True)
    return False


def build_default_registry(
    workspace: Path | None = None,
    *,
    include_mcp: bool | None = None,
) -> ToolRegistry:
    """Build a ToolRegistry with all tools.

    Tools are stateless; AgentLoop injects `workspace` per call.
    No workspace is bound at construction time.

    When ``workspace`` is given, composite tools from
    ``<workspace>/tools/combo/*.yml`` are loaded and registered
    (paradigm v2 分层注册: 显式核心 + 能力组 + 组合库加载器).

    **外部 MCP 工具（运行期动态注册）**：``<server>_<tool>`` 命名空间的工具
    由 ``kernel/agent/tools/mcp_bridge.py`` 在**建表时**接进来——内置工具表
    与内置工具数量**不变**（未配置外部 MCP server 时零行为变化）。
    ``include_mcp=None`` = 「配了才接」（auto）；显式 True/False 可强制开关
    （隔离 worker 用 False——它不该在 worker 里再拉起 server）。
    """
    r = ToolRegistry()
    r.register(ReadFileTool())
    r.register(ListFilesTool())
    r.register(WriteFileTool())
    # M3-A / D6=a：精确编辑（old/new 唯一匹配替换）
    r.register(EditFileTool())
    # M3-A：工作区内容搜索（正则，只读）
    from agentnodes.kernel.agent.builtin_tools.grep_tools import GrepTool
    r.register(GrepTool())
    # M3-C：有限回退（工具侧写入的写前备份 → 冲突判定回退）
    from agentnodes.kernel.agent.builtin_tools.restore_tools import (
        RestoreFileTool,
    )
    r.register(RestoreFileTool())
    r.register(GitDiffTool())
    r.register(ListHistoryTool())
    r.register(ListSkillsTool())
    r.register(LoadSkillTool())
    r.register(OptionsPricingTool())
    # 业务工具（L2 实现，经 CapabilityRegistry 注入）— 批次 6
    _register_business_tools(r)
    # Phase 2: Web I/O tools (conditional on dependencies)
    try:
        from agentnodes.kernel.agent.builtin_tools.web_tools import register_web_tools
        register_web_tools(r)
    except Exception:  # noqa: BLE001  可选 web 工具包注册失败不阻断默认注册表构建；try 覆盖 import 与 register 两步，异常集合不可枚举，故不收窄到 ImportError
        pass
    # Display tools (agent-driven right panel: show_chart / show_report)
    try:
        from agentnodes.kernel.agent.builtin_tools.display_tools import register_display_tools
        register_display_tools(r)
    except Exception:  # noqa: BLE001  可选 display 工具包注册失败不阻断默认注册表构建；try 覆盖 import 与 register 两步，异常集合不可枚举，故不收窄
        pass
    # Shell tools (opt-in, gated by allow_shell_tools)
    try:
        from agentnodes.kernel.agent.builtin_tools.shell_tools import register_shell_tools
        register_shell_tools(r)
    except Exception:  # noqa: BLE001  可选 shell 工具包（opt-in 门控）注册失败不阻断默认注册表构建；try 覆盖 import 与 register 两步，异常集合不可枚举，故不收窄
        pass
    # Background-command tools (opt-in, same gate; long-task nohup mode)
    try:
        from agentnodes.kernel.agent.builtin_tools.bg_tools import register_bg_tools
        register_bg_tools(r)
    except Exception:  # noqa: BLE001  可选 bg 工具包（opt-in 门控）注册失败不阻断默认注册表构建；try 覆盖 import 与 register 两步，异常集合不可枚举，故不收窄
        pass
    # 外部 MCP 工具（运行期动态注册；未配置时零成本零行为变化）
    if include_mcp is None:
        include_mcp = _mcp_configured(workspace)
    if include_mcp:
        try:
            from agentnodes.kernel.agent.tools.mcp_bridge import register_mcp_tools

            register_mcp_tools(r, workspace=workspace)
        except Exception as exc:  # noqa: BLE001 —— 外部能力失败不该阻断 agent 启动
            logger.warning("registering external MCP tools failed: %s", exc)

    # Tool documentation (self-referential; registered last)
    r.register(ToolHelpTool(r))
    # Sub-agent delegation
    from agentnodes.kernel.agent.builtin_tools.subagent_tool import SubAgentTool
    r.register(SubAgentTool())
    # Todo / task tracking
    from agentnodes.kernel.agent.builtin_tools.todo_tools import TodoWriteTool
    r.register(TodoWriteTool())
    # 上下文预算自查（阶段 6 批④ · G8 破例新增第 22 个工具，只读）
    from agentnodes.kernel.agent.builtin_tools.context_tools import BudgetTool
    r.register(BudgetTool())
    # 超大工具结果落盘读回（第 23 个内置工具，只读；仅本会话落盘目录）
    from agentnodes.kernel.agent.builtin_tools.tool_result_tools import (
        ReadToolResultTool,
    )
    r.register(ReadToolResultTool())

    # Paradigm v2 分层注册: 组合库加载器 (workspace tools/combo/*.yml)
    if workspace is not None:
        from agentnodes.kernel.agent.plugins.combo import load_combo_tools
        load_combo_tools(workspace, r)

    # DSH-inspired: plugin discovery via entry_points
    _discover_tool_plugins(r)

    return r


def _discover_tool_plugins(registry: ToolRegistry) -> None:
    """Discover and register tool plugins via importlib.metadata entry_points.

    Plugins register under the ``agentnodes.tools`` group::

        # pyproject.toml
        [project.entry-points."agentnodes.tools"]
        my_tools = "my_package.tools:register_tools"

    The entry point must be a callable that takes a ToolRegistry and
    registers tools on it.  Failures are logged and swallowed.
    """
    try:
        from importlib.metadata import entry_points
    except ImportError:
        return  # Python < 3.10 fallback

    eps = entry_points()
    # Python 3.12+ returns a SelectableGroups; 3.10-3.11 returns dict
    if hasattr(eps, "select"):
        tool_eps = eps.select(group="agentnodes.tools")
    elif isinstance(eps, dict):
        tool_eps = eps.get("agentnodes.tools", [])
    else:
        tool_eps = []

    for ep in tool_eps:
        try:
            register_fn = ep.load()
            register_fn(registry)
        except Exception as exc:  # noqa: BLE001  工具插件 load 或 register 失败只 warning：坏插件不阻断默认注册表构建
            logger.warning("Failed to load tool plugin '%s': %s", ep.name, exc)


__all__ = [
    # 框架工具（本层）
    "ListFilesTool",
    "ReadFileTool",
    "WriteFileTool",
    "ToolHelpTool",
    "OptionsPricingTool",
    "GitDiffTool",
    "ListHistoryTool",
    "ListSkillsTool",
    "LoadSkillTool",
    # 注册中枢
    "BUSINESS_TOOL_KINDS",
    "build_default_registry",
]

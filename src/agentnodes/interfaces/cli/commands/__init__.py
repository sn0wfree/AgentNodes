"""Public re-exports for ``cli.commands``.

Mirrors ``vibe-trading/cli/commands/__init__.py``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from agentnodes.interfaces.cli.commands.help import render_help_table
    from agentnodes.interfaces.cli.commands.show import cmd_pine, cmd_show, cmd_skill
    from agentnodes.interfaces.cli.commands.slash_chat import (
        cmd_clear,
        cmd_debug,
        cmd_journal,
        cmd_model,
        cmd_quit,
        cmd_shadow,
    )
    from agentnodes.interfaces.cli.commands.slash_memory import cmd_forget
    from agentnodes.interfaces.cli.commands.slash_memory import cmd_list as memory_cmd_list
    from agentnodes.interfaces.cli.commands.slash_memory import cmd_search as memory_cmd_search
    from agentnodes.interfaces.cli.commands.slash_memory import cmd_show as memory_cmd_show
    from agentnodes.interfaces.cli.commands.slash_router import (
        SLASH_COMMANDS,
        Command,
        find_exact,
        match_commands,
    )
    from agentnodes.interfaces.cli.commands.slash_session import (
        cmd_export,
        cmd_history,
        cmd_search,
    )

# 冷启动（2026-12-24）：懒 re-export。help / show / slash_* 顶层 import rich，
# 而 cli 子命令路径只需要 core_commands / registry 等。旧 import 形态
# （from agentnodes.interfaces.cli.commands import cmd_show）经 __getattr__ 照常可用。
_LAZY_EXPORTS: dict[str, tuple[str, str]] = {
    "render_help_table": ("agentnodes.interfaces.cli.commands.help", "render_help_table"),
    "cmd_pine": ("agentnodes.interfaces.cli.commands.show", "cmd_pine"),
    "cmd_show": ("agentnodes.interfaces.cli.commands.show", "cmd_show"),
    "cmd_skill": ("agentnodes.interfaces.cli.commands.show", "cmd_skill"),
    "cmd_clear": ("agentnodes.interfaces.cli.commands.slash_chat", "cmd_clear"),
    "cmd_debug": ("agentnodes.interfaces.cli.commands.slash_chat", "cmd_debug"),
    "cmd_journal": ("agentnodes.interfaces.cli.commands.slash_chat", "cmd_journal"),
    "cmd_model": ("agentnodes.interfaces.cli.commands.slash_chat", "cmd_model"),
    "cmd_quit": ("agentnodes.interfaces.cli.commands.slash_chat", "cmd_quit"),
    "cmd_shadow": ("agentnodes.interfaces.cli.commands.slash_chat", "cmd_shadow"),
    "cmd_forget": ("agentnodes.interfaces.cli.commands.slash_memory", "cmd_forget"),
    "memory_cmd_list": ("agentnodes.interfaces.cli.commands.slash_memory", "cmd_list"),
    "memory_cmd_search": ("agentnodes.interfaces.cli.commands.slash_memory", "cmd_search"),
    "memory_cmd_show": ("agentnodes.interfaces.cli.commands.slash_memory", "cmd_show"),
    "SLASH_COMMANDS": ("agentnodes.interfaces.cli.commands.slash_router", "SLASH_COMMANDS"),
    "Command": ("agentnodes.interfaces.cli.commands.slash_router", "Command"),
    "find_exact": ("agentnodes.interfaces.cli.commands.slash_router", "find_exact"),
    "match_commands": ("agentnodes.interfaces.cli.commands.slash_router", "match_commands"),
    "cmd_export": ("agentnodes.interfaces.cli.commands.slash_session", "cmd_export"),
    "cmd_history": ("agentnodes.interfaces.cli.commands.slash_session", "cmd_history"),
    "cmd_search": ("agentnodes.interfaces.cli.commands.slash_session", "cmd_search"),
}


def __getattr__(name: str) -> Any:
    target = _LAZY_EXPORTS.get(name)
    if target is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    import importlib

    module = importlib.import_module(target[0])
    value = getattr(module, target[1])
    globals()[name] = value
    return value


__all__ = [
    "SLASH_COMMANDS",
    "Command",
    "find_exact",
    "match_commands",
    "render_help_table",
    "cmd_export",
    "cmd_history",
    "cmd_search",
    "cmd_forget",
    "memory_cmd_list",
    "memory_cmd_search",
    "memory_cmd_show",
    "cmd_clear",
    "cmd_debug",
    "cmd_journal",
    "cmd_model",
    "cmd_quit",
    "cmd_shadow",
    "cmd_pine",
    "cmd_show",
    "cmd_skill",
]

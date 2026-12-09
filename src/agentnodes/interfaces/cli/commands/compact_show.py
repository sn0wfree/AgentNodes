"""``compact show`` — print effective compaction config.

Shows every field of ``CompactConfig`` so the user can see exactly
what's in effect. Highlights opencode-aligned defaults and the
derived threshold (from model context) when ``threshold_tokens`` is None.

Usage:
    agentnodes compact show
"""
from __future__ import annotations

import dataclasses
from typing import Any

from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from agentnodes.interfaces.cli.theme import get_console
from agentnodes.kernel.agent.compact.core import (
    CompactConfig,
    _resolve_threshold_tokens,
)


def cmd_compact_show(args: Any = None) -> int:
    """Print effective compaction configuration.

    Reads LLMConfig to get model_context_tokens + model_max_output_tokens,
    then resolves the trigger threshold (opencode formula) and prints
    every field of CompactConfig in a Rich table.
    """
    console: Console = get_console()
    cfg = _build_effective_config()
    return _print_config(console, cfg)


def _raw_compact_section() -> tuple[str, dict[str, Any]]:
    """Return (宽松文件名, llm.json/config.yaml 里的 ``compact`` 段)。

    **为什么要读原始段**：要回答「这一项是默认值还是用户配的」，只看生效的
    ``CompactConfig`` 不够 —— 用户可能恰好写了个等于默认值的值。原始段的存在性
    才是「用户配过」的证据。

    用与装载层同一个 reader（``load_quantnodes_llm_config``）和同一条路径链
    （``CONFIG_PATHS``），避免第二份解析语义导致 show 与真实装载不一致。
    读不到就返回空段：调用方只降级标注，不报错（G-1：失败降级）。
    """
    try:
        from agentnodes.foundation.llm.quantnodes_bridge import (
            CONFIG_PATHS,
            load_quantnodes_llm_config,
        )

        for path in CONFIG_PATHS:
            if not path.exists():
                continue
            data = load_quantnodes_llm_config(path, resolve_api_key=False)
            section = data.get("compact")
            return path.name, section if isinstance(section, dict) else {}
    except Exception:  # noqa: BLE001 —— 展示命令不得因读配置失败而崩
        pass
    return "(none)", {}


def _build_effective_config() -> CompactConfig:
    """Load the user's CompactConfig from llm.json (or defaults)."""
    try:
        from agentnodes.foundation.llm.config import LLMConfig

        config = LLMConfig.load()
        return config.compact_config or CompactConfig()
    except Exception:
        # If llm.json is missing or invalid, fall back to defaults
        return CompactConfig()


def _get_model_context() -> tuple[int | None, int | None]:
    """Return (model_context_tokens, model_max_output_tokens) from LLMConfig."""
    try:
        from agentnodes.foundation.llm.config import LLMConfig

        config = LLMConfig.load()
        return config.model_context_tokens, config.model_max_output_tokens
    except Exception:
        return None, None


def _print_config(console: Console, cfg: CompactConfig) -> int:
    """Render the CompactConfig in a Rich table."""
    model_context, model_max_output = _get_model_context()
    threshold = _resolve_threshold_tokens(cfg, model_context, model_max_output)

    table = Table(
        title="Compact Configuration (effective values)",
        show_header=True,
        header_style="bold cyan",
    )
    table.add_column("Parameter", style="cyan", no_wrap=True)
    table.add_column("Value", style="green")
    table.add_column("Note", style="dim")

    # Master switch
    table.add_row(
        "enabled",
        str(cfg.enabled),
        "master switch",
    )

    # Trigger
    table.add_row(
        "threshold_tokens",
        str(cfg.threshold_tokens) + (" (None = derived)" if cfg.threshold_tokens is None else ""),
        "absolute trigger; None = auto-derive",
    )
    if cfg.threshold_tokens is None:
        # Show the derived value
        table.add_row(
            "  → derived_threshold",
            f"{threshold:,}",
            "opencode: context - max(output, buffer)",
        )
    table.add_row(
        "compaction_buffer_tokens",
        f"{cfg.compaction_buffer_tokens:,}",
        "opencode DEFAULT_BUFFER",
    )

    # Layer ratios
    table.add_row("", "", "")  # separator
    table.add_row(
        "microcompact_ratio",
        f"{cfg.microcompact_ratio}",
        "L1: truncate tool outputs",
    )
    table.add_row(
        "llm_summarize_ratio",
        f"{cfg.llm_summarize_ratio}",
        "L4: LLM-driven summary",
    )
    table.add_row(
        "hard_truncate_ratio",
        f"{cfg.hard_truncate_ratio}",
        "L3: drop oldest messages",
    )
    table.add_row(
        "overflow_ratio",
        f"{cfg.overflow_ratio}",
        "overflow detection",
    )

    # L1 settings
    table.add_row("", "", "")
    table.add_row(
        "microcompact_tool_result_chars",
        f"{cfg.microcompact_tool_result_chars:,}",
        "opencode TOOL_OUTPUT_MAX_CHARS (chars, not tokens) [DEPRECATED]",
    )
    table.add_row(
        "serialize_tool_max_chars",
        f"{cfg.serialize_tool_max_chars:,}",
        "L4 tool-result truncation (chars) — effective",
    )
    table.add_row(
        "tool_truncate_chars",
        f"{len(cfg.tool_truncate_chars)} tools",
        "per-tool char limits",
    )
    table.add_row(
        "collapse_keep_recent",
        str(cfg.collapse_keep_recent),
        "protect last N tool outputs",
    )

    # L4 settings
    table.add_row("", "", "")
    if cfg.preserve_recent_tokens is None:
        preserve_str = "dynamic (25% of context)"
    else:
        preserve_str = f"{cfg.preserve_recent_tokens:,}"
    table.add_row(
        "preserve_recent_tokens",
        preserve_str,
        "recent budget (opencode DEFAULT_KEEP_TOKENS-like)",
    )
    table.add_row(
        "tail_turns",
        str(cfg.tail_turns),
        "keep last N turns verbatim",
    )
    table.add_row(
        "summary_output_tokens",
        f"{cfg.summary_output_tokens:,}",
        "cap; actual = min(model_output, this)",
    )
    table.add_row(
        "enable_incremental_summary",
        str(cfg.enable_incremental_summary),
        "use previous summary as base",
    )
    table.add_row(
        "goal_evidence_truncate_chars",
        f"{cfg.goal_evidence_truncate_chars:,}",
        "goal evidence truncation (chars) — effective",
    )

    console.print(table)

    # 生效值来源（M1 · 讨论纪要裁决 13）
    _print_sources(console, cfg)

    # Context section
    if model_context or model_max_output:
        console.print()
        console.print(
            Panel(
                f"context_tokens: {model_context or '(not set)'}\n"
                f"max_output_tokens: {model_max_output or '(not set)'}",
                title="Model context",
                border_style="dim",
            )
        )

    return 0


def _print_sources(console: Console, cfg: CompactConfig) -> None:
    """逐项标注生效值来源（讨论纪要裁决 13）。

    三类来源分别回答不同问题：

    - ``code default`` —— 用户没配，取的是 dataclass 默认值；
    - ``<file> (explicit)`` —— 用户在该文件的 ``compact`` 段写了这一项；
    - ``deprecated — not read at runtime`` —— 字段存在但运行期不读（7 个已废弃
      字段）。用户改它「看起来生效了」其实毫无作用，这正是要显式标出来的原因。

    行为轴 4 项额外标 ``behavior-axis``：M2/M3 落地后它们的真值源会迁到基因域
    版本链，现在仍是配置文件直供。
    """
    from agentnodes.foundation.compact_config import (
        PROPOSABLE_COMPACTION_FIELDS,
        RUNTIME_IGNORED_FIELDS,
    )

    file_name, raw_compact = _raw_compact_section()
    table = Table(
        title=f"Effective value sources (config file: {file_name})",
        caption="behavior-axis = 行为轴 4 项；M2/M3 落地后其真值源迁往基因域版本链",
        show_header=True,
        header_style="bold cyan",
    )
    table.add_column("Parameter", style="cyan", no_wrap=True)
    table.add_column("Source", style="dim", no_wrap=True)

    for field in dataclasses.fields(CompactConfig):
        name = field.name
        if name in RUNTIME_IGNORED_FIELDS:
            source = "deprecated — not read at runtime"
        elif name in raw_compact:
            source = f"{file_name} (explicit)"
        else:
            source = "code default"
        if name in PROPOSABLE_COMPACTION_FIELDS:
            source += "  · behavior-axis"
        table.add_row(name, source)

    console.print()
    console.print(table)


__all__ = ["cmd_compact_show"]

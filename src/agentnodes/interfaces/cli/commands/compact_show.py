"""``compact show`` — print effective compaction config.

Shows every field of ``CompactConfig`` so the user can see exactly
what's in effect. Highlights opencode-aligned defaults and the
derived threshold (from model context) when ``threshold_tokens`` is None.

Usage:
    agentnodes compact show
"""
from __future__ import annotations

import dataclasses
import os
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

    **必须与装载层同一个解析入口**（M3 对齐）：装载层读的是
    ``LLMConfig.resolve_bridge_path(env)`` 解析出的**那一个**文件 ——
    ``AGENTNODES_LLM_CONFIG`` 单文件覆盖优先，否则按 ``CONFIG_PATHS`` 取第一个
    存在的。若这里自己遍历 ``CONFIG_PATHS``，设了单文件覆盖的用户会「show 读 A、
    装载读 B」，来源标注就成了假保证（M2 的迁移命令已按同口径对齐）。
    读不到就返回空段：调用方只降级标注，不报错（G-1：失败降级）。
    """
    try:
        from agentnodes.foundation.llm.config import LLMConfig
        from agentnodes.foundation.llm.quantnodes_bridge import (
            load_quantnodes_llm_config,
        )

        path = LLMConfig.resolve_bridge_path(os.environ)
        if not path.exists():
            return "(none)", {}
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
    except Exception:  # noqa: BLE001  理由见处理体内注释（llm.json 缺失或损坏时回退默认 CompactConfig）
        # If llm.json is missing or invalid, fall back to defaults
        return CompactConfig()


def _get_model_context() -> tuple[int | None, int | None]:
    """Return (model_context_tokens, model_max_output_tokens) from LLMConfig."""
    try:
        from agentnodes.foundation.llm.config import LLMConfig

        config = LLMConfig.load()
        return config.model_context_tokens, config.model_max_output_tokens
    except Exception:  # noqa: BLE001  读不到配置时返回 (None, None)，交调用方 _print_config 处理，不阻断 compact 配置查看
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
            "ratio × (window − expected_output)",
        )
    table.add_row(
        "compaction_buffer_tokens",
        f"{cfg.compaction_buffer_tokens:,}",
        "preserve-recent budget (not trigger)",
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
        "L4 trigger ratio (default 0.95)",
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

    # 行为轴 4 项：上表是**基线值**，运行期生效值由基因域版本链在装配期决定
    # （M3 后 llm.json 不再直供它们）⇒ 这里不假装知道基因域的值。
    console.print(
        "[dim]行为轴 4 项（preserve_recent_tokens / tail_turns / quality_decay / "
        "summary_template）的真值源是基因域版本链，装配期按 task_signature 解析；"
        "上表显示的是基线值。[/dim]"
    )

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

    行为轴 4 项（M3 已落地）来源一律标 ``gene domain``：真值源在基因域版本链，
    装配期按 task_signature 解析；配置文件里的同名字段**已退役**、其值被忽略 ——
    文件里确实写过时追加 ``ignored in file``（配置写了等于没写，必须显式可见）。
    """
    from agentnodes.foundation.compact_config import (
        PROPOSABLE_COMPACTION_FIELDS,
        RUNTIME_IGNORED_FIELDS,
    )

    file_name, raw_compact = _raw_compact_section()
    table = Table(
        title=f"Effective value sources (config file: {file_name})",
        caption="behavior-axis = 行为轴 4 项：真值源已迁往基因域版本链（M3 已落地）；"
        "llm.json 里的同名字段已退役、其值被忽略",
        show_header=True,
        header_style="bold cyan",
    )
    table.add_column("Parameter", style="cyan", no_wrap=True)
    table.add_column("Source", style="dim", no_wrap=True)

    for field in dataclasses.fields(CompactConfig):
        name = field.name
        if name in PROPOSABLE_COMPACTION_FIELDS:
            # M3：行为轴 4 项已退役 —— 真值源是基因域版本链（装配期按
            # task_signature 解析），配置文件里的同名字段读到即告警、不参与判定。
            source = "gene domain"
            if name in raw_compact:
                source += "  · ignored in file"
        elif name in RUNTIME_IGNORED_FIELDS:
            source = "deprecated — not read at runtime"
        elif name in raw_compact:
            source = f"{file_name} (explicit)"
        else:
            source = "code default"
        table.add_row(name, source)

    console.print()
    console.print(table)


__all__ = ["cmd_compact_show"]

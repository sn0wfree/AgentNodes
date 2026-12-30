"""Compaction tunables — 字段形状 + 「保留全部压缩历史」紧急开关的真值源。

2026-11-04（W5-8）：从 ``core/agent/compact.py`` 原位抽出。llm（foundation 层）
的 ``config.py`` 需要 ``CompactConfig`` 读取 ``llm.json``，若留在 L3 会构成
L4→L3 上行违规。``core.agent.compact.CompactConfig`` 经 re-export 保持 API 不变。

2026-12-07：紧急开关（``AGENTNODES_COMPACT_KEEP_ALL`` env + admin API
``POST /api/admin/compaction/keep-all/{enabled}``）此前**只写不读**——
``kernel/agent/compact/core.py`` 里的同名全局量零读点，真正的判定读的是
``cfg.compact_config.keep_all_compactions_in_history`` ⇒ 两个入口都不生效。

本模块现在持有该开关的**真值源**（L4）：消费点在 kernel(L3) 与 apps(L2)，
状态若留在 L3，apps 侧就得反向依赖 kernel（层门禁禁止上行 import）。
机制：

* ``keep_all_compactions_in_history`` 仍是**唯一判据**（配置侧只此一个旋钮）；
* 两个紧急开关只能把判定**抬到 True**（强制保留全部压缩历史），不会把
  配置里显式打开的值压回去；
* admin 的 ``enabled=false`` 只撤销**运行期**那一层；env 紧急开关仍在时
  判定仍为 True（紧急开关只能靠改环境变量撤销）。
"""


from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, ClassVar

from agentnodes.foundation.config.settings import EnvConfig

logger = logging.getLogger(__name__)


#: **gene 侧可提案**的 compaction 字段（行为 / 内容倾向轴）。
#:
#: 判据：**改它 = 改「agent 记得什么、怎么取舍」**，属行为倾向，可由 RSI 提案。
#: 反之，资源 / 预算 / 测量口径 / 安全护栏轴（何时压、压多少、token 怎么估、
#: L4 安全下限、总开关、紧急开关）**归 Agent 运行侧**，不由 RSI 提案改——
#: 它们与 Tier 0 的 ``budget`` 同族，预算类不该由提案面控制。
#:
#: ``summary_template`` 是最典型的方法论文本（与 ``.skills`` 同性质）。
PROPOSABLE_COMPACTION_FIELDS: frozenset[str] = frozenset({
    "tail_turns",             # 保留最近 N 轮原文
    "preserve_recent_tokens",  # 保留多少上下文 token
    "quality_decay",          # 保留时按质量衰减
    "summary_template",       # 摘要方法论模板（正文）
})


@dataclass(frozen=True)
class CompactConfig:
    """All tunable compaction parameters.

    Configurable via the ``"compact"`` section of ``~/.agentnodes/llm.json``
    (default profile; follows ``AGENTNODES_PROFILE``).

    All defaults follow the opencode approach (packages/core/src/session/
    compaction.ts). The current implementation is L4-only (matches opencode).
    """

    #: 三层配置归属（批 0）：域级层 platform；行为轴 4 项
    #: （PROPOSABLE_COMPACTION_FIELDS）例外映射为 gene（直接引用常量，不另抄名单）。
    LAYER: ClassVar[str] = "platform"
    LAYER_EXCEPTIONS: ClassVar[dict[str, str]] = {
        name: "gene" for name in PROPOSABLE_COMPACTION_FIELDS
    }

    enabled: bool = True

    # ── Trigger ──────────────────────────────────────────────────
    # None = derive from model context:
    #   l4_threshold = llm_summarize_ratio × (window − expected_output)
    #   expected_output = clamp(1.5 × peak(last 3 turns actual新增), 4000, model_max_output)
    # Explicit int = absolute L4 threshold override.
    threshold_tokens: int | None = None
    # Kept for preserving recent verbatim context in L4 selection (NOT trigger).
    compaction_buffer_tokens: int = 20_000
    # Fallback trigger when model context is unknown
    fallback_threshold_tokens: int = 8_000

    # ── Layer ratios (relative to threshold_tokens) ──────────────
    # DEPRECATED since Phase A: L1/L3 ratios are no longer used.
    # Kept for backward compat with existing llm.json files.
    # Ignored at runtime; only llm_summarize_ratio is used.
    microcompact_ratio: float = 0.9        # DEPRECATED: was L1 ratio (0.9)
    llm_summarize_ratio: float = 0.95      # L4: 95% of (window − expected_output)
    hard_truncate_ratio: float = 0.99      # DEPRECATED: was L3 ratio (0.99)
    overflow_ratio: float = 0.99          # DEPRECATED: was overflow detection (0.99)

    # ── L1: Smart Microcompact (DEPRECATED) ─────────────────────
    # DEPRECATED since Phase A: L1 layer removed.
    # Fields kept for backward compat with existing llm.json files.
    # Ignored at runtime.
    microcompact_tool_result_chars: int = 2_000  # DEPRECATED
    tool_truncate_chars: dict[str, int] = field(default_factory=dict)  # DEPRECATED
    collapse_keep_recent: int = 4         # DEPRECATED: was L3 keep_recent
    serialize_tool_max_chars: int = 2_000  # NEW: used by _serialize_message for L4 input
    # ── Overflow fallback (超大工具结果截断 / 落盘) ─────────────────
    # 截断占位符保留的开头预览字符数（默认 1000；消费点 _truncate_if_stuck）。
    overflow_preview_chars: int = 1_000
    # 工具结果落盘文件保留天数（默认 7 天；0 或负数 = 不做过期清理；
    # 会话删除即删落盘目录是另一条行为，不受此配置影响）。
    tool_result_retention_days: int = 7

    # ── L4: LLM Summarize ─────────────────────────────────────────
    # Opencode formula: actual max_tokens = min(model_max_output, this)
    # i.e. this is a CAP, not the absolute value.
    preserve_recent_tokens: int | None = None  # None = dynamic (25% of context)
    tail_turns: int = 2                        # keep last N turns verbatim
    quality_decay: bool = False                # score turns by recency × content quality
    summary_output_tokens: int = 4_096          # CAP, see opencode line 183
    enable_incremental_summary: bool = True
    summary_template: str | None = None        # None = DEFAULT_SUMMARY_TEMPLATE
    # Minimum number of messages required from L4 (safety check).
    # If L4 produces fewer, the compaction is aborted to avoid
    # provider errors like MiniMax 2013 "chat content is empty".
    l4_min_messages: int = 2
    # Token estimation: avg chars per token. Used by _estimate_tokens.
    chars_per_token: float = 3.0

    # ── History projection ────────────────────────
    # When True, send ALL compaction messages in history (legacy behavior).
    # When False (default), only the MOST RECENT compaction is included
    # in LLM context. Older compactions are hidden from LLM but kept in DB
    # so the UI can still render them as audit history.
    # See docs/design/compaction-history-filter.md for the opencode-aligned rationale.
    keep_all_compactions_in_history: bool = False

    # ── Goal event messages ────────────────────────────────────────
    # goal_* SSE events are persisted as message_type='goal' messages
    # and DO enter the LLM context (agent tracks goal evolution). The
    # evidence text in the LLM-facing `content` is truncated to this
    # many characters to bound context cost; the full text always
    # lives in the message metadata (UI / audit).
    goal_evidence_truncate_chars: int = 100

    # ── RSI tier-1 placement hook (施工方案 §4.7) ──────────────────
    # 装配期由 **kernel 侧**（harness_resolver.apply_compaction_overrides）
    # 计算覆盖项后用 dataclasses.replace() 写入，本模块不 import kernel。
    #
    # 为什么不做成实例方法：foundation 是 L4，kernel 是 L3；L4→L3 是上行
    # import，会打破层门禁（H2）。配置类的正确姿态是「提供字段，不拉依赖」。
    harness_task_signature: str = ""

    # ── 功能：生效值解析 + 运行期紧急开关（2026-12-08 class 化）────────
    #
    # **类承载该域的全部参数与功能**：以前这 5 个是模块级函数
    # （``set_keep_all_override`` / ``get_keep_all_override`` /
    # ``effective_keep_all_compactions`` / ``effective_goal_evidence_truncate_chars`` /
    # ``effective_serialize_tool_max_chars``），现已收进类内，旧函数**彻底删除**。
    #
    # **为什么用类方法而不是实例方法**：三个消费点拿到的 CompactConfig 可能
    # **是 None**（llm.json 没有 ``compact`` 段）⇒ 生效值解析必须能处理
    # 「压根没有配置对象」这种情形。实例方法在 None 上调不起来。
    #: admin API 写入的运行期强制开关（进程内立即生效）。
    #: **ClassVar** ⇒ 不进 dataclass 字段集（``fields()`` / 构造签名都不受影响）。
    _admin_keep_all: ClassVar[bool] = False

    @classmethod
    def set_keep_all_override(cls, enabled: bool) -> None:
        """设置运行期紧急开关（admin API 入口；进程内立即生效，无需重启）。

        Args:
            enabled: True=强制保留全部压缩历史；False=撤销运行期强制。
        """
        cls._admin_keep_all = bool(enabled)
        # 观测点随真值源一起搬过来（原在 kernel 侧镜像旁）：开关动作必须留痕。
        logger.warning(
            "compaction kill switch: keep_all_compactions_in_history=%s",
            enabled,
        )

    @classmethod
    def get_keep_all_override(cls) -> bool:
        """紧急开关当前是否生效：env 部署级开关 ∨ admin 运行期开关。"""
        return (
            EnvConfig.current().get_bool("AGENTNODES_COMPACT_KEEP_ALL")
            or cls._admin_keep_all
        )

    @classmethod
    def effective_keep_all(cls, config: "CompactConfig | None") -> bool:
        """keep_all_compactions_in_history 的**生效值**（三个消费点共用）。

        Args:
            config: 配置里的 CompactConfig（None ⇒ 视为未配置）。

        Returns:
            字段为真、或紧急开关生效 ⇒ True（保留全部压缩历史）。
        """
        if config is not None and config.keep_all_compactions_in_history:
            return True
        return cls.get_keep_all_override()

    @classmethod
    def effective_goal_evidence_truncate_chars(
        cls, config: "CompactConfig | None"
    ) -> int:
        """goal 事件证据文本的**生效截断长度**（消费点共用）。

        真值源：``llm.json`` 的 ``compact.goal_evidence_truncate_chars``（经
        ``LLMConfig.compact_config`` 传入）。未配置 ⇒ ``CompactConfig`` 的
        dataclass 默认值（100），与 2026-12-08 接线前的行为逐字一致。

        与 ``effective_keep_all`` 同款形态：接收**可为 None** 的
        CompactConfig（llm.json 没有 ``compact`` 段时就是 None），把「有没有
        ``compact`` 段」收在一处，调用方不必各自判空。

        Args:
            config: ``LLMConfig.compact_config``（None ⇒ 没有 ``compact`` 段）。

        Returns:
            生效的截断长度（字符数）。
        """
        default = CompactConfig().goal_evidence_truncate_chars
        if config is None:
            return default
        return _coerce_int(
            getattr(config, "goal_evidence_truncate_chars", default),
            default,
            field="goal_evidence_truncate_chars",
        )

    @classmethod
    def effective_overflow_preview_chars(
        cls, config: "CompactConfig | None"
    ) -> int:
        """截断占位符**预览长度**的生效值（消费点共用）。

        真值源：``llm.json`` 的 ``compact.overflow_preview_chars``。
        未配置或非正整数 ⇒ 回落 dataclass 默认值 1000（代码兜底）。
        """
        default = CompactConfig().overflow_preview_chars
        if config is None:
            return default
        value = _coerce_int(
            getattr(config, "overflow_preview_chars", default),
            default,
            field="overflow_preview_chars",
        )
        return value if value > 0 else default

    @classmethod
    def effective_tool_result_retention_days(
        cls, config: "CompactConfig | None"
    ) -> int:
        """工具结果落盘文件**保留天数**的生效值（消费点共用）。

        真值源：``llm.json`` 的 ``compact.tool_result_retention_days``。
        未配置（None）或不可解析 ⇒ 回落 dataclass 默认值 7（代码兜底）；
        显式设成 0 或负数 ⇒ 原样返回（语义 = 不做过期清理）。
        """
        default = CompactConfig().tool_result_retention_days
        if config is None:
            return default
        return _coerce_int(
            getattr(config, "tool_result_retention_days", default),
            default,
            field="tool_result_retention_days",
        )

    @classmethod
    def effective_serialize_tool_max_chars(
        cls, config: "CompactConfig | None"
    ) -> int:
        """L4 序列化时**工具结果截断长度**的生效值（消费点共用）。

        真值源：``llm.json`` 的 ``compact.serialize_tool_max_chars``（经
        ``LLMConfig.compact_config`` → kernel 的生效 CompactConfig 传入）。
        未配置 ⇒ dataclass 默认值 2000（与 kernel 的 ``TOOL_OUTPUT_MAX_CHARS``
        同值，接线前后行为逐字一致）。

        Args:
            config: 生效的 CompactConfig（None ⇒ 未配置）。

        Returns:
            生效的截断长度（字符数）。
        """
        default = CompactConfig().serialize_tool_max_chars
        if config is None:
            return default
        return _coerce_int(
            getattr(config, "serialize_tool_max_chars", default),
            default,
            field="serialize_tool_max_chars",
        )


#: **运行期被忽略**的 CompactConfig 字段（保留只为向后兼容）。
#:
#: 这些字段在 ``kernel/agent/compact/core.py`` 里**不被读取**——写它们等于白改。
#: 提案侧（``kernel/evolution/genome_proposals.py``）据此显式拒绝，避免
#: 「提案激活但运行期不变」且没有任何信号。
#:
#: ``overflow_ratio`` **不在此列**：它虽标了 DEPRECATED，但仍被
#: ``kernel/agent/compact/runtime.py`` 读取（overflow 兜底比例）。
RUNTIME_IGNORED_FIELDS: frozenset[str] = frozenset({
    # ── 已 DEPRECATED，运行期不读（kernel/agent/compact/core.py 明写
    #    "kept for backward compat; ignored at runtime"）──
    "microcompact_ratio",
    "hard_truncate_ratio",
    "microcompact_tool_result_chars",
    "tool_truncate_chars",
    "collapse_keep_recent",
    # ── 无任何运行期消费点（2026-12-07 AST 实测：全 src 仅定义处/注释/CLI 展示）──
    # enable_incremental_summary：仅 compact_show CLI 展示，运行时无分支消费。
    # harness_task_signature：零读点（装配期的注记位，实际由 kernel 侧另算）。
    #
    # 2026-12-08：**`serialize_tool_max_chars` 与 `goal_evidence_truncate_chars`
    # 已接线**（前者 → kernel L4 序列化截断；后者 → goal 事件证据截断），
    # 不再是「无运行期消费点」，故从本集合移除。
    "enable_incremental_summary",
    "harness_task_signature",
})

# ── 压缩历史保留：紧急开关（keep_all_compactions_in_history 的运行期覆盖）──
#
# **真值源放在 foundation（L4）而不是 kernel/agent/compact（L3）**：三个消费点
# 分属 kernel/session（L3）与 apps/chat（L2）；状态若留在 L3，apps 侧就得直接
# import L3 的模块级全局量 —— 那既是新的跨层耦合，也是 L2→L3 的上行 import。
# L4 是两侧都能向下依赖的唯一位置。
#
# 语义（keep_all_compactions_in_history 仍是**唯一判据**）：
#   * 字段值是基线判定；
#   * 紧急开关只做加法（强制保留全部压缩历史），不做减法 —— 所以
#     admin 关掉后，生效值精确回到 admin 打开之前的判定；
#   * env（部署级，实时读）与 admin（运行期，进程内立即生效）是两个独立的
#     强制源，任一为真即强制保留全部。
#
# **2026-12-08 class 化**：以上功能已收进 ``CompactConfig`` 类内
# （``CompactConfig.set_keep_all_override`` / ``.get_keep_all_override`` /
# ``.effective_keep_all``），模块级旧函数已**彻底删除**（写入口唯一）。


def _coerce_int(value: Any, default: int, *, field: str) -> int:
    """把 llm.json 里写的数值归一为 int；不可解析 ⇒ 回落默认并告警。

    **为什么要这一步**：llm.json 是手写文件，数值可能被写成字符串
    （"500"）或写成非数（"abc"）。字段此前无人消费，写错也看不出；
    接线后写错会直接变成运行期异常或悄悄取错值，所以**装载即归一 +
    告警**，而不是让消费点各自兜底。

    Args:
        value: llm.json 里的原始值。
        default: 无法解析时的回落值（CompactConfig 的 dataclass 默认）。
        field: 字段名（仅用于告警信息）。

    Returns:
        归一后的 int。
    """
    if isinstance(value, bool):  # bool 是 int 的子类，但当数值用没有意义
        logger.warning(
            "llm.json compact.%s=%r 不是整数，回落到默认值 %s",
            field, value, default,
        )
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        logger.warning(
            "llm.json compact.%s=%r 不是整数，回落到默认值 %s",
            field, value, default,
        )
        return default


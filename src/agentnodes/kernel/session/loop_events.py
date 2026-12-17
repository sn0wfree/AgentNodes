"""W-split: loop event forwarding helpers (from SessionService)."""

from __future__ import annotations

import logging
import threading
from pathlib import Path
from typing import TYPE_CHECKING, Any, Optional

if TYPE_CHECKING:
    from agentnodes.kernel.session.models import Attempt
    from agentnodes.kernel.session.service import SessionService

from agentnodes.foundation.config.settings import EnvConfig
from agentnodes.foundation.llm.config import LLMConfig
from agentnodes.kernel.session.part_accumulate import _accumulate_part

logger = logging.getLogger(__name__)

def _build_attempt_metrics(usage_state: dict[str, int], loop_result: Any) -> dict:
    """Build the attempt metrics payload from usage counters and loop result."""
    metrics = {
        "input_tokens": usage_state["input"],
        "output_tokens": usage_state["output"],
        "total_tokens": usage_state["input"] + usage_state["output"],
    }
    if loop_result.metrics.get("claim_validation"):
        metrics["claim_validation"] = loop_result.metrics["claim_validation"]
    return metrics


# _emit_goal_event 已随 apps/goal 移除（2026-11-04 做减法批次 2）：
# goal 工具不复存在，goal_updated SSE 事件不再产生。
class _LoopEventForwarder:
    """AgentLoop on_event adapter for the B4 event-sourced path.

    Two jobs per event:
    1. Accumulate the part protocol (text/tool/thinking) into
       ``accumulated_parts`` for the assistant message body.
    2. Forward the event onto EventBusV2 (event_log + SSE); tool/usage
       data ride along in ``event.data`` so the projector can merge them
       into the message parts.

    Also accumulates llm_usage tokens into attempt-local metrics so the
    frontend can show context usage progress.
    """

    def __init__(
        self,
        service: "SessionService",
        *,
        attempt: Attempt,
        accumulated_parts: list[dict[str, Any]],
        event_bus: Any,
        cfg: Optional[LLMConfig],
    ) -> None:
        self.service = service
        self.attempt = attempt
        self.accumulated_parts = accumulated_parts
        self.event_bus = event_bus
        self.cfg = cfg
        self._usage_lock = threading.Lock()
        self._usage_state: dict[str, int] = {"input": 0, "output": 0, "context_used": 0}

    @property
    def usage_state(self) -> dict[str, int]:
        return self._usage_state

    def __call__(self, event_type: str, data: dict[str, Any]) -> None:
        # Offload large fields (system_prompt, tools_schema, llm response
        # content) to sidecar blobs so the event_log stays lean; the small
        # metadata + sidecar refs go into event_log. This lets a later
        # projection reconstruct the full envelope from the event log
        # alone (DSH request/response-envelope pattern).
        if isinstance(data, dict):
            if event_type == "llm_request":
                data = self._offload_large_fields(data)
            elif event_type == "llm_response":
                data = self._offload_large_fields(data, fields=("content",))

        # Accumulate parts for persistence
        _accumulate_part(self.accumulated_parts, event_type, data)

        # B4: tool result persistence is handled by EventBusV2 →
        # projector.flush(). The tool_result event lands in event_log,
        # the projector merges it into the assistant message's tool_call
        # part, and flush writes the updated message to messages table.
        # No direct DB write needed here.

        # Track token usage so the frontend can show a context usage bar.
        # llm_usage is emitted by AgentLoop after each LLM call (see
        # core/agent/loop.py).
        if event_type == "llm_usage" and isinstance(data, dict):
            with self._usage_lock:
                # OpenAI-compatible providers use input_tokens /
                # output_tokens; some send prompt_tokens /
                # completion_tokens. Accept both.
                inc_in = int(data.get("input_tokens") or data.get("prompt_tokens") or 0)
                inc_out = int(data.get("output_tokens") or data.get("completion_tokens") or 0)
                self._usage_state["input"] += inc_in
                self._usage_state["output"] += inc_out
                # context_used = the size of the prompt actually sent to the
                # model on the most recent LLM call. Overwrite (not
                # accumulate) — a fresh call re-sends the whole context.
                prompt_used = int(data.get("prompt_tokens") or data.get("input_tokens") or 0)
                if prompt_used > 0:
                    self._usage_state["context_used"] = prompt_used
            total = self._usage_state["input"] + self._usage_state["output"]
            # Emit a session_total_tokens event so the frontend has an
            # authoritative figure (not the per-call delta).
            self.event_bus.emit(
                self.attempt.session_id,
                "session_total_tokens",
                {
                    "input_tokens": self._usage_state["input"],
                    "output_tokens": self._usage_state["output"],
                    "total_tokens": total,
                    "context_used": self._usage_state["context_used"],
                    "message_id": self.attempt.message_id,
                    "attempt_id": self.attempt.attempt_id,
                },
            )

        # Add attempt/message context
        data = dict(data)
        data.setdefault("attempt_id", self.attempt.attempt_id)
        data.setdefault("message_id", self.attempt.message_id)


        self.event_bus.emit(self.attempt.session_id, event_type, data)

    def _offload_large_fields(
        self, data: dict[str, Any], fields: tuple[str, ...] = ("system_prompt", "tools_schema"),
    ) -> dict[str, Any]:
        """Offload large llm fields to sidecar blobs.

        Returns a copy of ``data`` with any of ``fields`` that exceed the
        inline threshold replaced by ``{field}_path`` / ``{field}_preview`` /
        ``{field}_size`` references. The blob dir is derived from the event
        DB path so the projection can resolve refs without a separate trace
        file.
        """
        import hashlib as _hashlib

        out = dict(data)
        # 2026-12-12（缺陷 C）：get_int —— 非法值回落声明默认值（4096），
        # 而非 int(get_str(...)) 直接抛 ValueError 让事件外置整体失败。
        threshold = EnvConfig.current().get_int(
            "AGENTNODES_LLM_REQUEST_OFFLOAD_THRESHOLD", 4096
        )

        # Locate the sidecar dir next to the event DB: <dir>/trace-blobs/.
        blob_root = None
        try:
            db_path = getattr(self.event_bus, "_db_path", None)
            if db_path is not None:
                blob_root = Path(db_path).parent / "trace-blobs"
        except Exception:  # noqa: BLE001  取 event_bus 的 _db_path 失败则 blob_root=None，本次不外移大字段
            blob_root = None

        for field in fields:
            value = out.get(field)
            if not isinstance(value, str) or len(value) <= threshold:
                continue
            if blob_root is None:
                # No blob root → keep inline (better full data than loss).
                continue
            blob_root.mkdir(parents=True, exist_ok=True)
            digest = _hashlib.sha256(
                f"{self.attempt.session_id}\0{field}\0{value}".encode("utf-8")
            ).hexdigest()
            path = blob_root / f"{digest[:24]}.txt"
            try:
                path.write_text(value, encoding="utf-8")
            except OSError:
                continue
            out[field + "_path"] = f"trace-blobs/{path.name}"
            out[field + "_preview"] = value[:512]
            out[field + "_size"] = len(value)
            out.pop(field, None)
            # P0-1 C3: track this offload in blob_refs so the TTL-based
            # cleanup has a single source of truth. Done outside the
            # file write above so a write failure doesn't leave a
            # dangling ref_count=1.
            try:
                from agentnodes.foundation.storage.blob_schema import (
                    ensure_blob_refs_schema,
                    record_blob_offload,
                )
                blob_conn = getattr(
                    self.event_bus, "_backend", None
                )
                if blob_conn is not None and hasattr(
                    blob_conn, "_ensure_conn"
                ):
                    conn_refs = blob_conn._ensure_conn()  # type: ignore[attr-defined]
                    ensure_blob_refs_schema(conn_refs)
                    record_blob_offload(conn_refs, out[field + "_path"])
                    conn_refs.commit()
            except Exception:  # noqa: BLE001  blob_refs 台账记录失败只 debug：数据已外移，清理台账下次补记
                logger.debug(
                    "blob_refs record failed for %s; cleanup will not "
                    "track this offload until the next one",
                    out[field + "_path"],
                )
        return out


def _bootstrap_workspace(workspace: Path) -> None:
    """Ensure workspace has the required directory structure.

    Only creates directories — no root-level template files to avoid
    confusing the LLM about where actual strategies live.
    """
    # Create strategies directory
    strategies_dir = workspace / "strategies"
    strategies_dir.mkdir(parents=True, exist_ok=True)

    # data.duckdb 初始化 —— 2026-11-05 批次 5 移除
    # apps/db.py 随数据域删除；框架不再创建工作区的 DuckDB 文件。
    # 需要该文件的业务侧应在自己的启动钩子里建。


# Read-only tools allowed in plan mode (agent may observe but not modify).
#
# **2026-11-16 批次 B3 名词门禁清理**：原清单 24 名里有 14 个**死名**——
# 与运行时注册表（``build_default_registry()``，18 工具）逐一核对：
#   · strategy 研究时代的 display 工具 9 个（factor_analysis /
#     factor_cross_sectional_analysis / factor_quintile_returns / factor_ic_decay /
#     factor_turnover / strategy_compare / drawdown_analysis /
#     benchmark_comparison / pattern_recognition）—— 实现随批次 1 直删；
#   · 通用残名 5 个（search_code / search_file / get_file_info / web_fetch /
#     think）—— 从未在注册中枢出现。
# allowlist 里的死名对可见工具集零效果（过滤的是注册表交集），
# 删除是行为中性的；同款清理见下方 goal 工具的历史注释。
# 门禁：kernel 不得含业务名词（check_kernel_nouns）。
_PLAN_READONLY_TOOLS = frozenset({
    "read", "list", "grep",
    "websearch", "webfetch", "read_document",
    "list_history", "git_diff", "list_skills", "skill",
    "tool_help",
    # 阶段 6 批④ 新增只读预算自查工具；本批基线（756fb351）尚无该工具，
    # 白名单与注册表求交，未注册时天然无效（容忍不存在）。
    "budget",
})

def _plan_mode_allowed_tools(mode: str) -> Optional[list[str]]:
    """Restrict to read-only tools in plan mode; otherwise no restriction.

    未知 mode（如 "planX"）不再静默当 build：记 warning 并按 build 处理
    （schema 层 Literal 已拦 422，这里是绕过 schema 的调用方的第二道告警）。
    """
    normalized = (mode or "").strip().lower()
    if normalized == "plan":
        return list(_PLAN_READONLY_TOOLS)
    if normalized and normalized not in ("plan", "build"):
        logger.warning(
            "unknown chat mode %r; treating as build (unrestricted tools)", mode
        )
    return None


def _thinking_instructions(thinking: str) -> str:
    """Build system-prompt instructions for the thinking mode.

    "auto" = no injection, let the provider decide.
    """
    if thinking == "off":
        return (
            "\n\nIMPORTANT: Do NOT use thinking/reasoning blocks. "
            "Respond directly with your analysis."
        )
    if thinking == "on":
        return (
            "\n\nIMPORTANT: Use extended thinking for complex analysis. "
            "Show your reasoning process in <think> blocks."
        )
    return ""


def _resolve_loop_prompt(system_prompt: Optional[str], persona: Optional[str]):
    """Resolve the final system prompt and loop role.

    Unknown persona → fall back to the caller-provided prompt (empty string
    is treated as "no override").
    """
    final_prompt = system_prompt
    loop_role = "chat"
    if system_prompt is None and persona:
        from agentnodes.kernel.agent.prompt.builder import PromptBuilderFactory

        if persona in PromptBuilderFactory.list_roles():
            persona_prompt = PromptBuilderFactory.get(persona).build_system_prompt(persona, {})
            if persona_prompt:
                final_prompt = persona_prompt
                loop_role = persona
    return final_prompt, loop_role



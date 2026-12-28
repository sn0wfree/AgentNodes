"""SessionService: session persistence and legacy Attempt execution compatibility.

Borrowed from vibe_trading ``src/session/service.py``. Adapted to:
- Reuse strategy-research's SQLite SessionStore instead of filesystem
- Preserve auto_title_session (strategy-research advantage)
- Preserve double-ID fix (assistant message gets attempt.message_id,
  user message gets auto UUID — prevents SSE event from clobbering
  the user message after loadMessages re-keys the store by DB id)
- Accept model parameter for multi-model routing
"""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timezone
from typing import Any, Optional

from agentnodes.foundation.compact_config import CompactConfig
from agentnodes.foundation.config.settings import EnvConfig
from agentnodes.kernel.agent.compact.core import compact_messages
from agentnodes.kernel.session.models import Attempt
from agentnodes.kernel.session.service_attempt import SessionAttemptMixin
from agentnodes.kernel.session.service_fork import SessionForkMixin
from agentnodes.kernel.session.service_history import SessionHistoryMixin
from agentnodes.kernel.session.service_queue import SessionQueueMixin
from agentnodes.kernel.session.service_runner import SessionRunnerMixin
from agentnodes.kernel.session.state.event_store import EventStore
from agentnodes.kernel.session.store import SessionStore

logger = logging.getLogger(__name__)

# Character budget for history (~3000 tokens) — borrowed verbatim from vibe_trading.
MAX_HISTORY_CHARS = 12000

# Hard limit for queued messages per session. Exceeding returns 429 to caller.
_QUEUE_LIMIT = 10

# C1: wallclock timeout for a single attempt. A running AgentLoop that
# exceeds this duration is killed (CancelledError → mark_failed). This
# prevents a single hung tool call / LLM stream from permanently
# blocking the session's queue. Set to 0 to disable.
# 2026-12-12（缺陷 C）：get_int —— 非法值回落声明默认值（600）；原先的
# int(get_str(...)) 会在 import 期抛 ValueError，让整个进程起不来。
_CHAT_ATTEMPT_TIMEOUT = EnvConfig.current().get_int("AGENTNODES_CHAT_ATTEMPT_TIMEOUT", 600)


from agentnodes.kernel.session.loop_events import (  # noqa: E402,F401
    _bootstrap_workspace,
    _build_attempt_metrics,
    _LoopEventForwarder,
    _plan_mode_allowed_tools,
    _resolve_loop_prompt,
    _thinking_instructions,
)


def available_actions(
    *,
    active: bool,
    pending: bool,
    paused: bool,
    lease_holder: str | None = None,
) -> list[dict[str, str]]:
    """会话可用动作矩阵的单一定义点（第三轮复审候选 S3）。

    输入是小状态快照（与 ``Gateway.chat_session_state`` 的 active/pending/
    paused/lease_holder 四键对齐）；输出 ``{name, label, destructive}`` 列表。
    ``lease_holder`` 以 ``goal:`` 开头时抑制 send——GoalWorkflow 持执行租约
    时聊天不得并发（B2 裁决 2）。

    此前 kernel 方法与 router handler 各写一份矩阵且已漂移（kernel 读的是
    chat 路径永不写入的空转集合、无 lease 维度）；两份都改为调本函数，
    矩阵只有一个定义点。纯函数、无副作用，可直接表驱动测试。
    """
    actions: list[dict[str, str]] = []
    is_processing = active or pending
    if is_processing:
        actions.append({"name": "cancel", "label": "取消", "destructive": "false"})
    if paused:
        actions.append({"name": "resume", "label": "恢复", "destructive": "false"})
    if (
        not is_processing
        and not paused
        and not (lease_holder or "").startswith("goal:")
    ):
        actions.append({"name": "send", "label": "发送", "destructive": "false"})
    return actions

class SessionService(
    SessionForkMixin,
    SessionQueueMixin,
    SessionAttemptMixin,
    SessionRunnerMixin,
    SessionHistoryMixin,
):
    """Session persistence service with a retained legacy execution API.

    Attributes:
        store: SQLite-backed SessionStore.
        event_bus: EventStore for event_log + SSE + projector flush.

    Production API/TUI chat execution is routed through Gateway.
    """

    def __init__(
        self,
        store: SessionStore,
        event_bus: EventStore,
        permission_gateway: Any | None = None,
    ) -> None:
        self.store = store
        self.event_bus = event_bus
        # **W5**：审批通道（ASK 判定需要它把请求递给用户）。
        # None = 无通道（ASK fail-closed 拒绝）；web 路由注入带 SSE 推送
        # 钩子的进程级实例（``composition.get_permission_gateway``），
        # 与 ``/api/chat/permission/respond`` 端点共用同一个。
        self.permission_gateway = permission_gateway
        self._active_loops: dict[str, "asyncio.Task"] = {}
        # Per-session FIFO message queue (see docs/design/chat-message-queue-design.md)
        self._session_queues: dict[str, asyncio.Queue] = {}
        self._processing_sessions: set[str] = set()
        self._paused_sessions: dict[str, asyncio.Event] = {}
        self._queue_consumers: dict[str, "asyncio.Task"] = {}
        # PERF-1: event-driven attempt completion (replaces 250ms polling)
        self._attempt_events: dict[str, asyncio.Event] = {}
        self._attempt_results: dict[str, dict[str, str]] = {}

    def create_session(
        self, session_id: str, title: str = "", user_id: str = "anonymous"
    ) -> dict[str, Any]:
        """Create a new session row if it doesn't exist.

        ``user_id`` records the owning user (default "anonymous" keeps
        TUI/CLI callers working). Returns the session metadata dict.
        """
        import time

        from agentnodes.kernel.session.db import _get_db  # B3：原 ..routers.web_session（L3→L1 违规）→ 同包 db

        now = time.time()
        with _get_db() as conn:
            existing = conn.execute(
                "SELECT id FROM sessions WHERE id = ?", (session_id,)
            ).fetchone()
            if not existing:
                conn.execute(
                    "INSERT INTO sessions (id, user_id, title, created_at, updated_at, "
                    "starred, tags_json, message_count, archived) "
                    "VALUES (?, ?, ?, ?, ?, 0, '[]', 0, 0)",
                    (session_id, user_id, title or "新会话", now, now),
                )
                conn.commit()

        self.event_bus.emit(
            session_id,
            "session.created",
            {"session_id": session_id, "title": title},
        )
        return {"id": session_id, "title": title or "新会话"}

    def auto_title_and_emit(self, session_id: str, content: str) -> None:
        """首条消息自动命名会话并 emit ``session_meta_updated``（单点）。

        生产 Web 链路 ``POST /chat/send_async`` 与 legacy ``send_message`` 共用
        本方法，避免两处实现漂移。``auto_title_session`` 的哨兵是
        ``title == "新会话"`` —— 用户自定义标题或已自动命名过的会话不会重复改。
        失败只 warning，不阻断发送（与既有 legacy 行为一致）。
        """
        try:
            # 2026-11-16 批次 B3：原 `from ..routers.web_session import
            # _get_db, auto_title_session`（L3→L1 上行违规）。B2 后 `_get_db`
            # 住同包 `db.py`；`auto_title_session` 随簇下沉为本模块函数。
            from agentnodes.kernel.session.db import _get_db

            new_title = auto_title_session(session_id, content)
            if new_title:
                conn = _get_db()
                row = conn.execute(
                    "SELECT message_count, starred, tags_json, archived "
                    "FROM sessions WHERE id = ?",
                    (session_id,),
                ).fetchone()
                meta_update = {
                    "session_id": session_id,
                    "title": new_title,
                    "message_count": row["message_count"] if row else 0,
                    "starred": bool(row["starred"]) if row else False,
                    "tags": json.loads(row["tags_json"]) if row and row["tags_json"] else [],
                    "archived": bool(row["archived"]) if row else False,
                }
                self.event_bus.emit(session_id, "session_meta_updated", meta_update)
        except Exception as exc:  # noqa: BLE001  自动标题是可选增强：失败不得影响消息已落库的主流程
            logger.warning("auto_title_session failed: %s", exc)

    async def _run_attempt_agent(
        self,
        *,
        session_id: str,
        attempt: Attempt,
        history: list[dict[str, Any]],
        model: Optional[str],
        max_iterations: int,
        system_prompt: Optional[str],
        allow_shell_tools: bool,
        mode: str,
        thinking: str,
        cfg: Any,
        accumulated_parts: list[dict[str, Any]],
    ) -> dict[str, Any] | None:
        """Step 2: 跑 AgentLoop，套单 attempt 墙钟超时（C1）。

        超时返回 ``None``——终态事件与等待者信号已由 ``_fail_attempt`` 发出，
        调用方直接返回即可。超时禁用（``_CHAT_ATTEMPT_TIMEOUT <= 0``）时直接跑。
        """
        kwargs: dict[str, Any] = dict(
            attempt=attempt,
            history=history,
            model=model,
            max_iterations=max_iterations,
            system_prompt=system_prompt,
            allow_shell_tools=allow_shell_tools,
            persona=getattr(attempt, "persona", None),
            mode=mode,
            thinking=thinking,
            cfg=cfg,
            accumulated_parts=accumulated_parts,
        )
        logger.info("[EXEC] running agent_loop model=%s max_iter=%d", model, max_iterations)
        # C1: wallclock timeout — a hung AgentLoop (stuck tool/LLM
        # stream) must not block the session queue forever.
        if _CHAT_ATTEMPT_TIMEOUT <= 0:
            return await self._run_with_agent(**kwargs)
        try:
            return await asyncio.wait_for(
                self._run_with_agent(**kwargs), timeout=_CHAT_ATTEMPT_TIMEOUT,
            )
        except asyncio.TimeoutError:
            logger.warning(
                "[EXEC] attempt %s timed out after %ds",
                attempt.attempt_id, _CHAT_ATTEMPT_TIMEOUT,
            )
            self._fail_attempt(
                session_id, attempt,
                error=f"attempt timed out after {_CHAT_ATTEMPT_TIMEOUT}s",
            )
            # C1.3: hanging events for observability
            try:
                from agentnodes.foundation.observability.hanging_events import record_event
                record_event(
                    "chat_attempt_stall",
                    session_id=session_id,
                    detail=f"attempt={attempt.attempt_id} timeout={_CHAT_ATTEMPT_TIMEOUT}s",
                )
            except Exception:  # noqa: BLE001 — 挂起事件上报失败静默：观测是 best-effort，不阻断 attempt
                pass
            return None

    async def compact_history(
        self,
        session_id: str,
        config: CompactConfig | None = None,
    ) -> dict[str, Any]:
        """Compress session history in-place using compact_messages.

        Writes compressed results back to the database.
        Returns dict with keys: layers, before_tokens, after_tokens, summary.

        Acquires per-session compact lock to prevent concurrent compaction
        (auto from agent loop + manual /compact) on the same session.
        """
        from agentnodes.foundation.llm.config import LLMConfig
        from agentnodes.kernel.agent.compact.core import _compact_locks

        async with await _compact_locks.get(session_id):
            messages = self.store.get_messages(session_id, limit=10000)
            # keep_all_compactions from the caller-supplied CompactConfig
            # 紧急开关（env / admin）在这里生效——真值源见 foundation.compact_config。
            keep_all = CompactConfig.effective_keep_all(config)
            history = self._convert_messages_to_history(
                messages, keep_all_compactions=keep_all
            )

            if not history:
                return {"layers": [], "before_tokens": 0, "after_tokens": 0, "summary": ""}

            cfg = LLMConfig.load()
            llm_client = None
            model_context_tokens = None
            if cfg:
                model_context_tokens = cfg.model_context_tokens
                try:
                    from agentnodes.foundation.llm import OpenAICompatClient
                    llm_client = OpenAICompatClient(cfg)
                except Exception:  # noqa: BLE001  无可用 LLM 时跳过压缩：本函数本就是可选压缩路径，不得因此整体抛错
                    pass

            compressed, layers, _l4_summary, _l4_recent = compact_messages(
                history,
                config=config,
                threshold_tokens=0,  # force all layers for manual /compact
                model_context_tokens=model_context_tokens,
                llm_client=llm_client,
            )

            before_tokens = sum(len(m.get("content", "")) for m in history)
            after_tokens = sum(len(m.get("content", "")) for m in compressed)

            # Build summary: prefer LLM-generated [context summary], fallback to extraction
            summary = self._extract_summary(compressed)
            if not summary and layers:
                summary = self._build_fallback_summary(compressed, history)

            # Persist compressed history via event-sourcing (B4/B5)
            # Emit compact.ended event with the compressed message set.
            # The projector keeps ALL original messages (chat record) and
            # adds a compaction marker carrying compacted_until_seq.
            # EventBusV2.flush_to_messages=True ensures messages table is updated.
            if layers:
                try:
                    # C4.2: emit compact.count with message counts for observability
                    msg_count_before = len(messages)
                    msg_count_after = len(compressed) if compressed else msg_count_before
                    self.event_bus.emit(
                        session_id,
                        "compact.count",
                        {
                            "messages_before": msg_count_before,
                            "messages_after": msg_count_after,
                            "tokens_before": before_tokens,
                            "tokens_after": after_tokens,
                            "layers": layers,
                        },
                    )

                    # opencode-aligned: emit compact.ended with the
                    # compressed set. The projector KEEPS all original
                    # messages in the projection (chat record preserved)
                    # and records compacted_until_seq on the marker so the
                    # LLM context builder can hide the covered messages.
                    # The boundary is computed from the compressed recent
                    # messages' seqs (attached during history conversion).
                    compacted_until_seq = None
                    recent_seqs = [
                        m.get("seq") for m in (compressed or [])
                        if m.get("role") != "system" and isinstance(m.get("seq"), int)
                    ]
                    if recent_seqs:
                        compacted_until_seq = min(recent_seqs) - 1
                    self.event_bus.emit(
                        session_id,
                        "compact.ended",
                        {
                            "summary": summary or f"Compressed {before_tokens} → {after_tokens} tokens",
                            "before_tokens": before_tokens,
                            "after_tokens": after_tokens,
                            "layers": layers,
                            "messages": compressed,
                            "compacted_until_seq": compacted_until_seq,
                        },
                    )
                except Exception:  # noqa: BLE001  compact.count 观测事件 emit 失败不阻断压缩结果（压缩已完成）
                    logger.exception("failed to emit compact event")

            return {
                "layers": layers,
                "before_tokens": before_tokens,
                "after_tokens": after_tokens,
                "summary": summary,
                "compressed": compressed,
            }


# ── W-split re-exports (history conversion + part accumulation) ──
from agentnodes.kernel.session.history_convert import (  # noqa: E402,F401
    _build_tool_indexes,
    _convert_one_history_message,
    _decide_kept_compactions,
    _defer_or_drop_tool_message,
    _extract_tool_calls,
    _find_compaction_indices,
    _hidden_until_seq,
    _HistoryConvertContext,
    _trim_history_groups,
)
from agentnodes.kernel.session.part_accumulate import (  # noqa: E402,F401
    _accumulate_part,
    _accumulate_text_delta,
    _accumulate_text_ended,
    _accumulate_text_started,
    _accumulate_thinking_delta,
    _accumulate_tool_result,
    _build_tool_call_part,
)


def _utc_now_iso() -> str:
    """当前 UTC 时间的 ISO 字符串（naive，秒级精度）。

    2026-12-02（既有问题 E4）：`datetime.utcnow()` 在 Python 3.12 起弃用、
    未来会移除。改用 `datetime.now(timezone.utc).replace(tzinfo=None)`：
    仍是 **naive UTC** ISO 字符串（与旧实现逐字节相同），只是不再走弃用路径。
    """
    return datetime.now(timezone.utc).replace(tzinfo=None).isoformat()


def auto_title_session(session_id: str, content: str, max_len: int = 30) -> Optional[str]:
    """Set session title from first user message if title is still default.

    Returns the new title if changed, None otherwise.

    **位置（2026-11-16 批次 B3）**：原住 ``interfaces/api/routers/web_session.py``
    （L1），但 router 自身从不调用它——唯一生产调用方是本模块的
    ``send_message``（K1 反向依赖的根源）。它是**会话域逻辑**（首个用户消息
    自动起标题），随簇下沉到 L3；router 留一行 re-export 保持测试 import 不变。
    连接获取走同包 ``db._get_db``（连接生命周期逐字保留，K4）。
    """
    import time

    from agentnodes.kernel.session.db import _get_db

    if not content or not content.strip():
        return None
    title = content.strip().replace("\n", " ")
    if len(title) > max_len:
        title = title[:max_len].rstrip() + "…"
    try:
        conn = _get_db()
        row = conn.execute(
            "SELECT title, message_count FROM sessions WHERE id = ?", (session_id,)
        ).fetchone()
        if not row:
            return None
        if row["title"] != "新会话":
            return None
        conn.execute(
            "UPDATE sessions SET title = ?, updated_at = ? WHERE id = ?",
            (title, time.time(), session_id),
        )
        conn.commit()
        return title
    except Exception as exc:  # noqa: BLE001  标题生成失败返回 None（调用方按未命名处理），不抛进消息落库链路
        logger.error("auto_title_session failed: %s", exc)
        return None


def _friendly_error_text(error_detail: str) -> str:
    """Map raw error detail to a user-friendly short message."""
    detail = (error_detail or "").lower()
    # MiniMax-specific: empty chat content (2013) usually means the
    # conversation history was over-compressed and the next LLM call
    # has no user content. Suggest creating a new session.
    if "2013" in detail or "chat content is empty" in detail:
        return "⚠️ 会话内容已压缩为空，请发送新消息或新建会话"
    # 400 + invalid params (e.g. malformed tool call or empty content)
    if "invalid params" in detail and "400" in detail:
        return "⚠️ 请求参数无效，请稍后重试或新建会话"
    if "rate" in detail or "429" in detail or "too many" in detail:
        return "⚠️ 模型请求频率过高，请稍后再试"
    if "timeout" in detail or "timed out" in detail:
        return "⚠️ 模型请求超时，请稍后再试"
    if "auth" in detail or "401" in detail or "403" in detail:
        return "⚠️ 模型鉴权失败，请检查 API Key 配置"
    if "quota" in detail or "balance" in detail:
        return "⚠️ 模型配额不足，请检查账户余额"
    if "server" in detail or "500" in detail or "502" in detail or "503" in detail:
        return "⚠️ 模型服务暂时不可用，请稍后再试"
    return "⚠️ 模型请求失败，请稍后再试"


__all__ = ["SessionService", "MAX_HISTORY_CHARS", "available_actions"]

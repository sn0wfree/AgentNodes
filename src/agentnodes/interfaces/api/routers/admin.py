"""Admin API — emergency toggles, metrics, audit log.

Endpoints (require admin token via X-Admin-Token header):
- POST /api/admin/compaction/keep-all/{true|false}?confirm=yes
  Runtime kill switch for keep_all_compactions_in_history filter.
- GET /api/admin/compaction/metrics
  Read compaction metrics (hidden count, kept count, L4 aborts).
- GET /api/admin/audit-log
  Read recent admin actions.

Admin token: set AGENTNODES_ADMIN_TOKEN env var. If unset, admin endpoints
return 503 (disabled). This is a safety mechanism to prevent
accidental admin actions.

Audit log: in-memory ring buffer of last 100 admin actions.
"""

from __future__ import annotations

import asyncio
import hmac
import logging
import time
from collections import deque
from typing import Any

from fastapi import APIRouter, Header, HTTPException, Query

from agentnodes.foundation.compact_config import CompactConfig
from agentnodes.foundation.config.settings import EnvConfig

logger = logging.getLogger(__name__)

router = APIRouter()


def _llm_json_display() -> str:
    """当前 profile 下 llm.json 的用户可见路径（默认档 ``~/.agentnodes/llm.json``）。

    **为什么运行时求值**：本模块的 note 会回给前端展示；硬编码 ``~/.quantnodes/``
    时用户按提示去那个目录排查会白跑一趟（实测默认档是 ``~/.agentnodes``）。
    """
    try:
        from agentnodes.foundation.config.paths import PathsConfig

        return PathsConfig.current().display_llm_json_path()
    except Exception:  # noqa: BLE001 —— 文案降级，不得影响开关本身
        return "the active profile's llm.json"

# ── Admin token validation ────────────────────────────────────────────


def _get_admin_token() -> str:
    """Get the admin token from env. Returns empty string if disabled."""
    return EnvConfig.current().get_str("AGENTNODES_ADMIN_TOKEN").strip()


def _verify_admin(x_admin_token: str | None = Header(None)) -> None:
    """Verify admin token. Raises 401/503 if invalid/disabled."""
    expected = _get_admin_token()
    if not expected:
        raise HTTPException(
            status_code=503,
            detail="Admin endpoints disabled. Set AGENTNODES_ADMIN_TOKEN env var.",
        )
    if not x_admin_token or not hmac.compare_digest(x_admin_token, expected):
        raise HTTPException(
            status_code=401,
            detail="Invalid or missing X-Admin-Token header.",
        )


# ── Audit log (in-memory ring buffer) ────────────────────────────────


_audit_log: deque[dict[str, Any]] = deque(maxlen=100)


def _record_audit(action: str, details: dict[str, Any]) -> None:
    """Record an admin action to the audit log."""
    entry = {
        "timestamp": time.time(),
        "action": action,
        "details": details,
    }
    _audit_log.append(entry)
    logger.info("[ADMIN] %s %s", action, details)


# ── Endpoints ─────────────────────────────────────────────────────────


@router.post("/compaction/keep-all/{enabled}")
async def toggle_keep_all_compactions(
    enabled: bool,
    confirm: str = Query("", description="Must be 'yes' to confirm"),
    x_admin_token: str | None = Header(None),
) -> dict[str, Any]:
    """Toggle keep_all_compactions_in_history filter at runtime.

    Args:
        enabled: true = force all compactions in LLM history (legacy);
                 false = filter to most recent only (new behavior).
        confirm: must be 'yes' to prevent accidental toggles.

    Returns:
        两个 keep_all 字段语义不同、互不矛盾：

        * keep_all_compactions —— **本次请求值**：admin 运行期层被写成什么；
        * effective_keep_all —— **实际生效值**：生产三个消费点真正用的值
          （llm.json 基线 ∨ env ∨ admin 运行期层）。

        两者可以不同（env 仍在强制时，前者 false 而后者 true）—— 这是
        「本次请求」与「实际生效」的差别，不是矛盾。
    """
    _verify_admin(x_admin_token)
    if confirm.lower() != "yes":
        raise HTTPException(
            status_code=400,
            detail="Confirmation required: pass ?confirm=yes",
        )

    from agentnodes.interfaces.api.routers.chat import _build_llm_config

    # 同一份配置只读一次：切换前后各算一次生产生效值（切换只改开关层）。
    cfg = _build_llm_config()
    compact_cfg = getattr(cfg, "compact_config", None)

    previous = CompactConfig.effective_keep_all(compact_cfg)
    CompactConfig.set_keep_all_override(enabled)
    effective = CompactConfig.effective_keep_all(compact_cfg)
    _record_audit(
        "compaction.keep_all.toggle",
        {
            "enabled": enabled,
            "previous": previous,
            "effective": effective,
        },
    )

    return {
        "status": "ok",
        "keep_all_compactions": enabled,
        "effective_keep_all": effective,
        "note": f"Runtime toggle. Persist by setting in {_llm_json_display()} or AGENTNODES_COMPACT_KEEP_ALL env var.",
    }


@router.get("/compaction/metrics")
async def get_compaction_metrics(
    x_admin_token: str | None = Header(None),
) -> dict[str, Any]:
    """Get in-memory compaction metrics for monitoring."""
    _verify_admin(x_admin_token)
    from agentnodes.kernel.agent.compact.core import get_compaction_metrics

    metrics = get_compaction_metrics()
    return {
        "status": "ok",
        "metrics": metrics,
    }


@router.post("/compaction/metrics/reset")
async def reset_compaction_metrics(
    confirm: str = Query("", description="Must be 'yes' to confirm"),
    x_admin_token: str | None = Header(None),
) -> dict[str, Any]:
    """Reset compaction metrics to zero (for testing)."""
    _verify_admin(x_admin_token)
    if confirm.lower() != "yes":
        raise HTTPException(
            status_code=400,
            detail="Confirmation required: pass ?confirm=yes",
        )

    from agentnodes.kernel.agent.compact.core import reset_compaction_metrics

    reset_compaction_metrics()
    _record_audit("compaction.metrics.reset", {})
    return {"status": "ok"}


@router.get("/audit-log")
async def get_audit_log(
    limit: int = Query(50, ge=1, le=100),
    x_admin_token: str | None = Header(None),
) -> dict[str, Any]:
    """Get recent admin actions (max 100, FIFO)."""
    _verify_admin(x_admin_token)
    entries = list(_audit_log)[-limit:]
    return {
        "status": "ok",
        "count": len(entries),
        "entries": entries,
    }


@router.get("/metrics")
async def get_session_metrics(
    recent: int = Query(20, ge=1, le=200,
                        description="Number of recent WriteMetric rows to include"),
    x_admin_token: str | None = Header(None),
) -> dict[str, Any]:
    """Write-path health (B4 D3: legacy metrics logger retired).

    Previously surfaced ``core.session.db.MetricsLogger`` -- an in-memory ring
    tied to the legacy session stack that B4 retires. ``EventStore`` is now
    the single write path, so its self-report is the honest replacement:
    backend kind, degraded flag, cache hit/miss, evictions. The response
    shape changed with it; no frontend calls this endpoint (only a generated
    type existed).

    Kept as a route rather than deleted so operators with a bookmark get a
    real answer instead of a 404.
    """
    _verify_admin(x_admin_token)
    from agentnodes.kernel.session.state.event_store import EventStore
    from agentnodes.kernel.session.state.memory_manager import resolve_session_db_path

    def _collect_health() -> dict[str, Any]:
        """构造 + 自报 + close 整段放工作线程。

        ``EventStore`` 构造会打开 SQLite 后端、``close()`` 释放它（其 docstring：
        "Release the SQLite backend handle"）。都是阻塞 I/O；async 端点里直调会
        卡住事件循环（仓库惯例同 routers/search.py:47 的 ``asyncio.to_thread``）。
        ``try/finally`` 一并搬进来 —— close 必须与构造在同一线程成对发生。
        """
        store = EventStore(
            resolve_session_db_path(), flush_to_messages=False,
        )
        try:
            return store.health_report()
        finally:
            store.close()

    health = await asyncio.to_thread(_collect_health)
    return {"status": "ok", "health": health, "recent": []}


@router.get("/hangs/report")
async def get_hangs_report(
    hours: float = Query(24, ge=0.1, le=24 * 30,
                         description="Look-back window in hours"),
    limit: int = Query(50, ge=1, le=200),
    x_admin_token: str | None = Header(None),
) -> dict[str, Any]:
    """Aggregate hanging-protection events for the ops runbook.

    Events are recorded by each protection layer (LLM wall-clock
    timeout, backtest log stall, agent no_progress, circuit breaker
    open, watchdog interrupt) into the goals DB ``hanging_events``
    table. This endpoint reports how often each fired in the window —
    the C.2 daily-drive signal for threshold tuning.
    """
    _verify_admin(x_admin_token)
    from agentnodes.foundation.observability.hanging_events import HangingEventsStore

    def _collect_report() -> dict[str, Any]:
        """构造 + 聚合查询 + close 整段放工作线程（``with`` 语义整体搬迁）。

        ``HangingEventsStore.__init__`` 直接 ``sqlite3.connect(...)`` 打开 SQLite，
        ``__exit__`` 再 ``close()`` 释放**同一个**句柄 —— 三段必须在同一线程内
        成对发生，因此不能拆成多次 ``to_thread``。都是阻塞 I/O；async 端点里直调
        会卡住事件循环（仓库惯例同 routers/search.py:47 的 ``asyncio.to_thread``）。
        """
        with HangingEventsStore() as store:
            return store.report(hours=hours, limit=limit)

    rep = await asyncio.to_thread(_collect_report)
    return {
        "status": "ok",
        "window_hours": hours,
        "report": rep,
    }


@router.get("/health")
async def admin_health() -> dict[str, Any]:
    """Admin health check (no auth required — just shows if admin is enabled)."""
    return {
        "admin_enabled": bool(_get_admin_token()),
    }

"""LoopResult — AgentLoop 一次运行的结果载体（从 loop/core.py 拆出，供各 mixin 共用）。"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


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

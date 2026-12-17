"""Session data models for the core Session, Message, and Attempt entities."""

from __future__ import annotations

import uuid
from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any, Dict, List, NewType, Optional

from agentnodes.foundation.storage.sqlite import now_iso

# ── Typed IDs ────────────────────────────────────────────────────────
# NewType creates distinct types at compile time with zero runtime cost.
# Prevents accidentally passing an attempt_id where session_id is expected.
SessionId = NewType("SessionId", str)
MessageId = NewType("MessageId", str)
AttemptId = NewType("AttemptId", str)


def _utc_now_iso() -> str:
    """兼容委托 → :func:`agentnodes.foundation.storage.sqlite.now_iso`。

    **名字与归属必须留在本模块**（不是删掉、也不是别名）：
    ``tests/test_session_kernel_migration.py`` 钉死
    ``_utc_now_iso.__module__`` 以 ``agentnodes.kernel.session`` 开头，且 L1 垫片
    ``interfaces/api/session/models.py`` 必须与本模块**同一对象**。
    实现本身已收敛到公共件 ``now_iso``（全仓只此一份）。
    """
    return now_iso()


class SessionStatus(str, Enum):
    """Session lifecycle states."""

    ACTIVE = "active"
    COMPLETED = "completed"
    ARCHIVED = "archived"


class AttemptStatus(str, Enum):
    """Statuses for a single execution attempt."""

    PENDING = "pending"
    RUNNING = "running"
    WAITING_USER = "waiting_user"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass
class Session:
    """A multi-turn conversation session.

    Attributes:
        session_id: Unique identifier.
        title: User-visible session title.
        status: Session status.
        created_at: Creation time in ISO format.
        updated_at: Last update time in ISO format.
        last_attempt_id: ID of the most recent Attempt.
        config: Session-level configuration such as model overrides or strategy parameters.
    """

    session_id: SessionId = field(default_factory=lambda: SessionId(uuid.uuid4().hex[:12]))
    title: str = ""
    status: SessionStatus = SessionStatus.ACTIVE
    created_at: str = field(default_factory=now_iso)
    updated_at: str = field(default_factory=now_iso)
    last_attempt_id: Optional[AttemptId] = None
    config: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        """Serialize the session to a dictionary.

        Returns:
            A JSON-serializable dictionary.
        """
        data = asdict(self)
        data["status"] = self.status.value
        return data

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> Session:
        """Deserialize a session from a dictionary.

        Args:
            data: Dictionary produced from parsed JSON.

        Returns:
            A Session instance.
        """
        data = dict(data)
        if "status" in data:
            data["status"] = SessionStatus(data["status"])
        return cls(**data)


@dataclass
class Message:
    """A session message such as user input or system output.

    Attributes:
        message_id: Unique identifier.
        session_id: Owning session ID.
        role: Message role: user / assistant / system.
        content: Message text content.
        created_at: Creation time in ISO format.
        linked_attempt_id: Related Attempt ID, if any.
        metadata: Additional metadata.
        message_type: Message type for classification (user/assistant/tool/compaction/error).
        seq: Per-session monotonic sequence number (Level 1, opencode-aligned).
            0 if not yet assigned (legacy data). Used as the authoritative
            ordering key for LLM history projection.
    """

    message_id: MessageId = field(default_factory=lambda: MessageId(uuid.uuid4().hex[:12]))
    session_id: SessionId = field(default_factory=lambda: SessionId(""))
    role: str = "user"
    content: str = ""
    tool_call_id: Optional[str] = None
    created_at: str = field(default_factory=now_iso)
    linked_attempt_id: Optional[AttemptId] = None
    metadata: Dict[str, Any] = field(default_factory=dict)
    message_type: str = "user"  # user / assistant / tool / compaction / error
    seq: int = 0  # 0 means unassigned (legacy); see SeqGenerator

    def to_dict(self) -> Dict[str, Any]:
        """Serialize the message to a dictionary.

        Returns:
            A JSON-serializable dictionary.
        """
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> Message:
        """Deserialize a message from a dictionary.

        Args:
            data: Dictionary produced from parsed JSON.

        Returns:
            A Message instance.
        """
        return cls(**data)


@dataclass
class Attempt:
    """A strategy execution attempt corresponding to one pipeline run.

    Attributes:
        attempt_id: Unique identifier.
        session_id: Owning session ID.
        parent_attempt_id: Parent Attempt ID for follow-up modification scenarios.
        status: Execution status.
        prompt: User input that triggered this execution.
        run_dir: Run directory path.
        summary: Execution summary.
        react_trace: ReAct agent trace records.
        created_at: Creation time in ISO format.
        completed_at: Completion time in ISO format, if available.
        error: Error message when the attempt fails.
        metrics: Snapshot of backtest metrics.
    """

    attempt_id: AttemptId = field(default_factory=lambda: AttemptId(uuid.uuid4().hex[:12]))
    session_id: SessionId = field(default_factory=lambda: SessionId(""))
    parent_attempt_id: Optional[AttemptId] = None
    status: AttemptStatus = AttemptStatus.PENDING
    prompt: str = ""
    run_dir: Optional[str] = None
    summary: Optional[str] = None
    react_trace: List[Dict[str, Any]] = field(default_factory=list)
    created_at: str = field(default_factory=now_iso)
    completed_at: Optional[str] = None
    message_id: Optional[MessageId] = None  # assistant message ID for SSE event correlation
    error: Optional[str] = None
    metrics: Optional[Dict[str, Any]] = None
    persona: Optional[str] = None  # optional role/persona (researcher/strategist/...)
    mode: str = "build"  # "plan" | "build"
    model_override: Optional[str] = None  # session-level model override
    thinking: str = "auto"  # "off" | "on" | "auto"

    def to_dict(self) -> Dict[str, Any]:
        """Serialize the attempt to a dictionary.

        Returns:
            A JSON-serializable dictionary.
        """
        data = asdict(self)
        data["status"] = self.status.value
        return data

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> Attempt:
        """Deserialize an attempt from a dictionary.

        Args:
            data: Dictionary produced from parsed JSON.

        Returns:
            An Attempt instance.
        """
        data = dict(data)
        if "status" in data:
            data["status"] = AttemptStatus(data["status"])
        return cls(**data)

    def mark_running(self) -> None:
        """Mark the attempt as running."""
        self.status = AttemptStatus.RUNNING
        self.completed_at = None

    def mark_completed(self, summary: Optional[str] = None) -> None:
        """Mark the attempt as completed.

        Args:
            summary: Execution summary.
        """
        self.status = AttemptStatus.COMPLETED
        self.completed_at = now_iso()
        if summary:
            self.summary = summary

    def mark_failed(self, error: str) -> None:
        """Mark the attempt as failed.

        Args:
            error: Error message.
        """
        self.status = AttemptStatus.FAILED
        self.completed_at = now_iso()
        self.error = error

    def mark_cancelled(self) -> None:
        """Mark the attempt as cancelled."""
        self.status = AttemptStatus.CANCELLED
        self.completed_at = now_iso()

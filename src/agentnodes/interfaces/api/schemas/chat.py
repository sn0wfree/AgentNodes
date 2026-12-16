"""Pydantic v2 response/request schemas for the chat HTTP API.

Single source of truth for wire shapes. Frontend types are generated
from ``/openapi.json`` via openapi-typescript.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal, Optional

from pydantic import BaseModel, BeforeValidator


def _normalize_chat_mode(value: Any) -> Any:
    """保留既有 strip/lower 归一（" PLAN " → "plan"），其余交给 Literal 校验。"""
    if isinstance(value, str):
        return value.strip().lower()
    return value


#: G13：mode 收紧为 Literal["plan", "build"]（非法值如 "planX" → 422）。
ChatMode = Annotated[Literal["plan", "build"], BeforeValidator(_normalize_chat_mode)]

# ── request models ───────────────────────────────────────────────────


class ChatMessageRequest(BaseModel):
    session_id: str
    content: str
    images: Optional[list[str]] = None
    agent_id: Optional[str] = None
    mode: Optional[ChatMode] = None
    model: Optional[str] = None
    thinking: Optional[str] = None


class CancelRequest(BaseModel):
    session_id: str
    attempt_id: Optional[str] = None


class ForkSessionRequest(BaseModel):
    """分叉请求（2026-11-28 回合导航 B1）。

    二选一：``at_message_id`` + ``boundary``（Web 前端）或 ``at_seq``
    （CLI 直通）。auto_send 不在 API 面——重试/编辑分叉由前端在新会话
    上编排（openSession → 正常 /chat/send_async），保持 fork 纯净。
    """

    at_message_id: Optional[str] = None
    boundary: str = "before"  # "before" | "after"
    at_seq: Optional[int] = None


# ── response models ─────────────────────────────────────────────────


class SendMessageResponse(BaseModel):
    message_id: str
    user_message_id: str
    assistant_message_id: str
    event_id: str
    status: str = "queued"
    attempt_id: Optional[str] = None


class ChatCancelResponse(BaseModel):
    status: str
    session_id: str
    attempt_id: Optional[str] = None
    #: M2-B：随本次取消一并清理的待批审批请求数（可观察性）。
    cancelled_pending: int = 0


class ChatQueueResumeResponse(BaseModel):
    ok: bool
    session_id: str


class ForkSessionResponse(BaseModel):
    new_session_id: str
    title: str
    at_seq: int
    copied_events: int
    forked_from: str
    message_count: int


class ChatAttemptsResponse(BaseModel):
    attempts: list[ChatAttemptItem]


class ChatAttemptItem(BaseModel):
    attempt_id: str
    message_id: str
    status: str
    prompt: str
    created_at: str
    error: str = ""


class ChatPersonasResponse(BaseModel):
    personas: list[ChatPersonaItem]


class ChatPersonaItem(BaseModel):
    id: str
    name: str
    description: str
    system_prompt: Optional[str] = None

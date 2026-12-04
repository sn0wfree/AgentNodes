# -*- coding: utf-8 -*-
"""Test adapter for the *live* chat event bridge.

2026-12-04: the router's deprecated ``_install_chat_event_bridge`` /
``_install_answer_persister`` are production-dead. Tests that used them as
patch anchors now go through ``apps.chat.send_turn``'s real seams via this
adapter, so removing the deprecated copies does not reduce coverage.
"""
from __future__ import annotations

from typing import Any, Callable

from agentnodes.apps.chat.send_turn import (
    SendTurnDeps,
    _event_bridge,
    _install_answer_persister,
)


def _NOOP(*args: Any, **kwargs: Any) -> Any:
    return None


def make_deps(
    *,
    emit: Callable[..., Any] | None = None,
    publish_sse: Callable[..., Any] | None = None,
    update_attempt_status: Callable[..., Any] | None = None,
) -> SendTurnDeps:
    """Minimal deps for bridge-only tests (unused ports are no-ops)."""
    return SendTurnDeps(
        gateway=None,
        load_history=lambda session_id, keep_all: [],
        update_attempt_status=update_attempt_status or _NOOP,
        emit=emit or _NOOP,
        publish_sse=publish_sse or _NOOP,
        build_llm_config=lambda: None,
        wait_timeout=lambda: 1.0,
    )


def install_bridge(
    gw: Any,
    session_id: str,
    assistant_mid_holder: dict[str, str],
    *,
    persist: bool = False,
    seed_user: dict | None = None,
    event_correlation_id: str | None = None,
    terminal_observer: Callable[[str, dict], None] | None = None,
    emit: Callable[..., Any] | None = None,
    publish_sse: Callable[..., Any] | None = None,
    update_attempt_status: Callable[..., Any] | None = None,
) -> Callable[[], None]:
    """Install the live ``send_turn._event_bridge`` with a test deps bag."""
    return _event_bridge(
        gw,
        deps=make_deps(
            emit=emit,
            publish_sse=publish_sse,
            update_attempt_status=update_attempt_status,
        ),
        session_id=session_id,
        assistant_mid_holder=assistant_mid_holder,
        event_correlation_id=event_correlation_id,
        terminal_observer=terminal_observer,
        seed_user=seed_user,
        persist=persist,
    )


def install_answer_persister(gw: Any, emit: Callable[..., Any]) -> None:
    """Install the live singleton persister with an observable emit port."""
    _install_answer_persister(gw, make_deps(emit=emit))

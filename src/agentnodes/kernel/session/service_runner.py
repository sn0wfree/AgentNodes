"""SessionService AgentLoop 装配与运行 mixin（从 service.py 拆出，W-split）。

_run_with_agent（AgentLoop 装配）、_run_with_guard（continuation guard）、
_run_test_script（AGENTNODES_TEST_CHAT 脚本化 SSE 短路）。
"""
from __future__ import annotations

import asyncio
import logging
import uuid
from pathlib import Path
from typing import TYPE_CHECKING, Any, Optional

from agentnodes.foundation.config.settings import EnvConfig
from agentnodes.kernel.session.loop_events import (
    _bootstrap_workspace,
    _build_attempt_metrics,
    _LoopEventForwarder,
    _plan_mode_allowed_tools,
    _resolve_loop_prompt,
    _thinking_instructions,
)
from agentnodes.kernel.session.models import Attempt

if TYPE_CHECKING:
    from agentnodes.foundation.llm import LLMConfig

# 日志通道名保持原 service.py 的 logger 名（caplog / 日志过滤契约）
logger = logging.getLogger("agentnodes.kernel.session.service")


class SessionRunnerMixin:
    """Host surface：由 SessionService 提供。"""

    event_bus: Any

    async def _run_with_agent(
        self,
        *,
        attempt: Attempt,
        history: list[dict[str, Any]],
        model: Optional[str],
        max_iterations: int,
        system_prompt: Optional[str],
        allow_shell_tools: bool,
        accumulated_parts: list[dict[str, Any]],
        cfg: LLMConfig,
        persona: Optional[str] = None,
        mode: str = "build",
        thinking: str = "auto",
    ) -> dict[str, Any]:
        """Build AgentLoop and run it. Returns ``{content, status, ...}``.

        Args:
            cfg: Pre-built LLM config from caller (_run_attempt). Required
                to avoid the cfg-undefined NameError regression that
                happened when Phase 1 compaction filter changes were made.
        """
        # Test mode: when AGENTNODES_TEST_CHAT=1, emit a scripted
        # SSE stream and return immediately — no LLM needed. Restores the
        # pre-refactor behavior (chat.py:_run_agent_loop_background) that
        # send_async used to short-circuit to in test mode; the unified
        # SessionService path lost that hook when send_async was migrated.
        if EnvConfig.current().get_str("AGENTNODES_TEST_CHAT") == "1":
            return await self._run_test_script(
                attempt=attempt,
                accumulated_parts=accumulated_parts,
            )

        from agentnodes.kernel.agent.factory.chat_loop import build_chat_agent_loop

        # cfg is passed in by caller; just apply model override
        if cfg and model:
            cfg.model = model

        # Event callback: forward AgentLoop events → EventBus. Each event
        # carries message_id so SSE clients can correlate; llm_usage tokens
        # accumulate into attempt-local metrics (see _LoopEventForwarder).
        forwarder = _LoopEventForwarder(
            self,
            attempt=attempt,
            accumulated_parts=accumulated_parts,
            event_bus=self.event_bus,
            cfg=cfg,
        )

        # Build AgentLoop (Phase 6: via shared factory)
        workspace_path = Path(
            EnvConfig.current().get_str("AGENTNODES_WORKSPACE") or str(Path.cwd())
        )

        # Bootstrap workspace if incomplete
        _bootstrap_workspace(workspace_path)

        # ── Plan mode: restrict to read-only tools ────────────────────
        allowed_tools = _plan_mode_allowed_tools(mode)

        # ── Thinking parameter injection ──────────────────────────────
        thinking_instructions = _thinking_instructions(thinking)

        # Persona override: when a valid persona is requested, render its
        # system prompt and use it in place of the default chat prompt.
        final_prompt, loop_role = _resolve_loop_prompt(system_prompt, persona)

        # Append thinking instructions to system prompt
        if thinking_instructions and final_prompt is not None:
            final_prompt = final_prompt + thinking_instructions

        agent = build_chat_agent_loop(
            config=cfg,
            session_id=attempt.session_id,
            role=loop_role,
            workspace=workspace_path,  # P3: real workspace path for {workspace}
            on_event=forwarder,
            event_bus=self.event_bus,
            max_iterations=max_iterations,
            system_prompt_override=final_prompt,  # caller-provided wins
            allow_shell_tools=allow_shell_tools,
            allowed_tools=allowed_tools,  # Plan mode: read-only tools
            enable_goal_injection=True,  # long-horizon: continue until goal criteria met
            # **W5**：审批通道 —— ASK 判定需要它（否则 fail-closed 拒绝，
            # 用户在 UI 上点的审批无处可递）。
            #
            # 用 getattr 防御：部分测试用 ``object.__new__(SessionService)``
            # 绕过 ``__init__``（不跑属性初始化），直接读属性会 AttributeError。
            permission_gateway=getattr(self, "permission_gateway", None),
        )

        # Run synchronously inside the asyncio loop (AgentLoop.arun is async).
        # DAG-orchestrator continuation guard: when the LLM ends a turn with
        # a question instead of driving the DAG loop (AgentLoop breaks on any
        # turn without tool calls), inject a "keep going" turn and rerun —
        # bounded by AGENTNODES_ORCH_MAX_CONTINUES (default 10) so a
        # pathological loop always terminates normally.
        try:
            loop_result, asked_user, retries = await self._run_with_guard(agent, attempt, history)
        except RuntimeError as exc:
            return {"status": "failed", "reason": str(exc), "content": ""}

        return {
            "status": "success" if loop_result.answer else "empty",
            "content": loop_result.answer or "",
            "run_dir": None,
            "iterations": loop_result.iterations,
            "tool_calls_made": loop_result.tool_calls_made,
            "finished_reason": loop_result.finished_reason,
            "asked_user": asked_user,
            "continuations": retries,
            "error": loop_result.error,
            "metrics": _build_attempt_metrics(forwarder.usage_state, loop_result),
        }

    async def _run_with_guard(self, agent: Any, attempt: Attempt, history: list[dict[str, Any]]):
        """Run ``agent.arun`` with the DAG-orchestrator continuation guard.

        When the LLM ends a turn with a question instead of driving the DAG
        loop (AgentLoop breaks on any turn without tool calls), inject a
        "keep going" turn and rerun — bounded by
        ``AGENTNODES_ORCH_MAX_CONTINUES`` (default 10) so a pathological loop
        always terminates normally.

        Returns ``(loop_result, asked_user, retries)`` on success; raises
        ``RuntimeError`` on AgentLoop failure (caller converts to a failed
        result dict).
        """
        # **2026-11-13 下沉**：从 kernel.agent.guards.text_guard import——原路径
        # kernel.workflow.orchestrate_guard 会触发 workflow/__init__ →
        # types → swarm → runtimes → graph_engine 硬 import langgraph
        # （可选 extra），导致 chat 主路径隐式依赖它。
        from agentnodes.kernel.agent.guards.text_guard import (
            continue_instruction,
            looks_like_question,
            max_continues,
        )

        is_dag_session = attempt.session_id.startswith("dag:")
        retries = 0
        guard_cap = max_continues() if is_dag_session else 0
        while True:
            try:
                loop_result = await agent.arun(attempt.prompt, history=history)
            except Exception as exc:  # noqa: BLE001  守卫层把 AgentLoop 异常统一转成 RuntimeError 交上层判定（已有 from，链完整）
                logger.exception("AgentLoop.arun failed")
                raise RuntimeError(str(exc)) from exc

            final_answer = loop_result.answer or ""
            asked_user = (
                is_dag_session
                and loop_result.tool_calls_made == 0
                and looks_like_question(final_answer)
            )
            if not asked_user or retries >= guard_cap:
                logger.debug(
                    "[DIAG] AgentLoop result: answer=%.200r finished_reason=%s error=%s iterations=%d tool_calls=%d",
                    loop_result.answer[:200] if loop_result.answer else "",
                    loop_result.finished_reason,
                    loop_result.error,
                    loop_result.iterations,
                    loop_result.tool_calls_made,
                )
                return loop_result, asked_user, retries
            logger.info(
                "[DAG-GUARD] orchestrator answered with a question (retry %d/%d), continuing",
                retries + 1,
                guard_cap,
            )
            # Feed the LLM its own answer plus the continuation instruction
            # as history so the next attempt sees the full conversation.
            history = list(history) + [
                {"role": "assistant", "content": final_answer},
                {"role": "user", "content": continue_instruction()},
            ]
            retries += 1

    async def _run_test_script(
        self,
        *,
        attempt: Attempt,
        accumulated_parts: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """Emit a scripted SSE stream for E2E tests (no LLM needed).

        Mirrors the real AgentLoop event sequence (iter_start → text_delta
        → iter_end) so SSE tests are deterministic and offline. The caller
        (_run_attempt) persists the assistant message and emits
        attempt.completed / agent_done afterwards, matching production.
        """
        session_id = attempt.session_id
        message_id = attempt.message_id
        attempt_id = attempt.attempt_id
        text_id = f"txt_{uuid.uuid4().hex[:12]}"

        reply_parts = [
            f"这是对「{attempt.prompt[:40]}」的脚本化回复。",
            " 主要演示 SSE 流式事件分发链路。",
            "\n\n**测试要点**：",
            "\n- 事件 message_id 关联",
            "\n- streamingText 累积",
            "\n- agent_done 清空 streamingMessageId",
        ]
        full_text = "".join(reply_parts)

        def emit(event_type: str, data: dict[str, Any]) -> None:
            """Publish an SSE event for this session (bus adapter)."""
            data = dict(data)
            data.setdefault("message_id", message_id)
            data.setdefault("attempt_id", attempt_id)
            self.event_bus.emit(session_id, event_type, data)

        emit("iter_start", {"iteration": 1, "max_iterations": 9999999999})
        emit("text.started", {"text_id": text_id})

        emit("thinking_start", {})
        think_chunks = ["分析用户问题", " → 检索相关策略", " → 准备回复"]
        for chunk in think_chunks:
            await asyncio.sleep(0.03)
            emit("thinking_delta", {"delta": chunk})
        emit("thinking_done", {})

        for part in reply_parts:
            await asyncio.sleep(0.03)
            emit("text_delta", {"text_id": text_id, "text": part})
        emit("thinking_end", {})
        emit("text.ended", {"text_id": text_id, "text": full_text})
        emit("iter_end", {"iteration": 1, "finish_reason": "stop", "tool_calls_made": 0})

        accumulated_parts.append({"type": "text", "text": full_text})

        return {
            "status": "success",
            "content": full_text,
            "run_dir": None,
            "iterations": 1,
            "tool_calls_made": 0,
            "finished_reason": "stop",
            "error": None,
            "metrics": {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0},
        }

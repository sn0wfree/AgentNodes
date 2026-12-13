"""ResearchApp — top-level Textual application.

Composes:
* Header (title)
* CommandSidebar (left) — clickable slash command list
* TranscriptView (centre) — banner Renderable is the first row
* ActivityRail (right) — event ticker
* ChatInput (bottom) — submit posts ``SynthesizeInput``
* HintFooter (very bottom)

Session orchestration (Commit 2):
* :class:`ChatSession` wraps :func:`cli.interactive.main.process_turn`
  for input dispatch (halt/resume/mandate/slash/quit sentinel).
* Key bindings (Ctrl+C halt, Ctrl+D quit, F1 help, Ctrl+L clear)
  delegate to the session.

Public API:
* :func:`run_tui` (in ``cli/tui/__init__``) — entrypoint for tests
  and the dispatcher.
"""
from __future__ import annotations

import os
from typing import Any, Optional

from textual.app import App
from textual.containers import Horizontal

from agentnodes import __version__
from agentnodes.interfaces.cli.interactive.main import InteractiveContext
from agentnodes.interfaces.cli.tui.keybindings import TUI_BINDINGS
from agentnodes.interfaces.cli.tui.messages import (
    SynthesizeInput,
    WriteTranscript,
)
from agentnodes.interfaces.cli.tui.session import ChatSession
from agentnodes.interfaces.cli.tui.widgets import (
    Banner,
    ChatInput,
    CommandSidebar,
    GoalPanel,
    HintFooter,
    ModeBar,
    ResumeOrNewModal,
    StatusHeader,
    ThinkingSpinner,
    ToolsRail,
    TranscriptView,
)
from agentnodes.interfaces.cli.tui.workers import WorkflowWorker

# CSS_PATH is resolved relative to the file defining the App — Textual
# looks for a sibling ``.tcss`` at import time.
_HERE = os.path.dirname(os.path.abspath(__file__))


class ResearchApp(App):
    """Top-level Textual app for QuantNodes-Research."""

    CSS_PATH = os.path.join(_HERE, "styles.tcss")
    TITLE = "QuantNodes Strategy-Research"

    BINDINGS = list(TUI_BINDINGS)

    def __init__(
        self,
        *,
        model: str = "unknown",
        version: str = __version__,
        session_db_path: Optional[str] = None,
        skip_resume: bool = False,
        llm_client: Optional[Any] = None,
    ) -> None:
        super().__init__()
        self._model = model
        self._version = version
        self._session_db_path = session_db_path
        self._memory_manager = None
        self._projection_sink = None
        # Per-session state shared with the legacy REPL (process_turn dispatcher).
        self.ctx = InteractiveContext()
        self.banner: Optional[Banner] = None
        self.session: Optional[ChatSession] = None
        # When True, skip the resume-or-new modal. Used by tests and
        # by the ``--repl`` legacy escape hatch when resuming a specific
        # session by id (handled in a later commit).
        self._skip_resume = skip_resume
        # Optional OpenAI-compat client for streaming plain-text turns.
        self._llm_client = llm_client
        # Tool-call totals (used by StatusHeader). Updated in
        # ``_bump_tool_count`` when ``tool_call`` / ``tool_result`` events
        # arrive via ``route_agent_event``.
        self._tool_total: int = 0
        self._tool_ok: int = 0
        # Active workflow worker (Phase 4 v0.5.2, restored by R2/批次 3).
        # Created by ``start_workflow()`` when the user runs
        # ``/goal start --workflow`` or the API attaches a runner.
        self._workflow_worker: Optional[WorkflowWorker] = None

        # PR2 (tui-text-routing): tracks the active text segment so we
        # can avoid double-writing when an ``assistant_message`` falls
        # back event arrives after ``text.ended`` already finalized.
        # ``_active_text_id`` is set by text.started, cleared by
        # text.ended (or when a new segment starts).
        self._active_text_id: Optional[str] = None
        self._finalized_text_ids: set[str] = set()

    def compose(self):
        yield StatusHeader(id="status-header")
        yield ModeBar(id="mode-bar")
        yield GoalPanel(id="goal-panel")
        with Horizontal(id="main-row"):
            yield CommandSidebar(id="sidebar", classes="hidden")
            yield TranscriptView(id="transcript")
            yield ToolsRail(id="rail")
        yield ThinkingSpinner(id="thinking-spinner")
        yield ChatInput(id="input")
        yield HintFooter()

    # ------------------------------------------------------------------ on_mount

    async def on_mount(self) -> None:
        # 0) Resolve model + session id eagerly so the banner + header
        #    show the real provider (e.g. "minimax-M3") instead of the
        #    "unknown" default, and "sid:cli-xxxxxxxx" instead of the
        #    bare "cli" placeholder. The pure logic lives in
        #    ``_resolve_session_identity`` so it is unit-testable in
        #    isolation (see tests/test_session_id_init.py).
        model, sid = self._resolve_session_identity()

        from pathlib import Path

        from agentnodes.kernel.session.projector import Projector
        from agentnodes.kernel.session.state.memory_manager import (
            UnifiedMemoryManager,
            resolve_session_db_path,
        )

        db_path = (
            Path(self._session_db_path)
            if self._session_db_path is not None
            else resolve_session_db_path()
        )
        self._projection_sink = Projector(db_path)
        self._memory_manager = UnifiedMemoryManager(
            db_path=db_path,
            projection_sink=self._projection_sink,
        )

        # 1) Banner Renderable sits as the first row inside the transcript.
        from agentnodes.interfaces.cli.ui.banner import render_banner
        transcript = self.query_one(TranscriptView)
        self.banner = Banner(model=model, version=self._version, mode="tui")
        banner_text = render_banner(
            model=model, version=self._version, mode="tui"
        )
        transcript.write(banner_text)

        # 1a) Push the resolved model + session id into the header so it
        #     is correct from the very first frame (not only after the
        #     first user input which would lazily trigger
        #     ``_update_header_stats``).
        try:
            self.update_header(
                model=model,
                session_id=sid,
                connection_status="idle",
            )
        except Exception:  # noqa: BLE001  on_mount 首帧更新头部：挂载期组件可能尚未就绪，不能让首帧初始化失败中断启动
            pass

        # 2) Construct the session and bind it to the dispatch surface.
        self.session = ChatSession(
            self.ctx, app=self, llm_client=self._llm_client,
        )

        # 3) Decide whether to push the resume modal.
        if self._skip_resume:
            return

        latest_title = self._probe_latest_session_title()
        # Only ask if a prior session exists. Otherwise auto-new.
        if latest_title is None:
            return

        # Push the modal; the callback wires the user's choice into the session.
        modal = ResumeOrNewModal(latest_session=latest_title)
        self.push_screen(modal, self._on_resume_choice)

    def on_unmount(self) -> None:
        if self._memory_manager is not None:
            self._memory_manager.close()
            self._memory_manager = None
        if self._projection_sink is not None:
            self._projection_sink.close()
            self._projection_sink = None

    # ------------------------------------------------------------------ identity

    def _resolve_session_identity(self) -> tuple[str, str]:
        """Resolve ``(model, session_id)`` at startup.

        Pure side-effects: only mutates ``self._model`` and
        ``self.ctx.session_id``. Returns the resolved values so the
        caller (``on_mount``) can apply them to Banner / StatusHeader
        widgets in one place.

        Resolution rules:

        1. **model** — read from ``LLMConfig.load().model``. If the
           config has no model or the load fails, keep whatever was
           passed to ``__init__`` (typically ``"unknown"``).
        2. **session_id** — only generate a fresh ``cli-xxxxxxxx``
           when the current value is the bare ``"cli"`` default. We
           never overwrite a pre-existing id (set by a test fixture,
           the resume-from-disk path, or a future ``--sid=...`` CLI
           flag). If UUID generation fails, fall back to the literal
           ``"cli-fallback"`` so the header still has *something*
           to display.

        Returns:
            ``(model, session_id)`` — what was actually used after
            resolution (so the caller can reuse the values without
            re-reading ``self._model`` / ``self.ctx.session_id``).
        """
        # 1) Resolve model
        model = self._model
        try:
            from agentnodes.foundation.llm.config import LLMConfig
            cfg = LLMConfig.load()
            if cfg.model:
                model = cfg.model
                self._model = model
        except Exception:  # noqa: BLE001  配置读不到时保留 __init__ 传入的 model（docstring 规则 1），不阻断启动
            pass

        # 2) Generate fresh session id if still the bare "cli"
        sid = self.ctx.session_id
        if sid == "cli":
            try:
                import uuid
                sid = f"cli-{uuid.uuid4().hex[:8]}"
            except Exception:  # noqa: BLE001  UUID 生成失败退回字面量 cli-fallback（docstring 已定契约：头部总要显示点什么）
                sid = "cli-fallback"
            self.ctx.session_id = sid

        return model, sid

    # ------------------------------------------------------------------ resume

    def _probe_latest_session_title(self) -> Optional[str]:
        """Return the most-recent persisted session's title, or None.

        B4 Step 3: reads the unified DB. The legacy ``SessionDB`` was queried
        here before, and its dataclass had no ``title`` field, so this always
        returned "(untitled)".
        """
        try:
            from agentnodes.kernel.session.reader import list_sessions
            sessions = list_sessions(limit=1)
        except Exception:  # noqa: BLE001  历史会话探测失败返回 None（= 无历史、不弹恢复弹窗），不得把探测失败抛进 on_mount
            return None
        if not sessions:
            return None
        return sessions[0].get("title") or "(untitled)"

    def _on_resume_choice(self, choice: tuple[bool, Optional[str]]) -> None:
        """Callback: take the (resume, pending_input) tuple."""
        if choice is None:
            return
        is_resume, pending_input = choice
        if self.session is None:
            return
        if is_resume:
            self._resume_most_recent_session()
        else:
            self._write_transcript("[muted]Started fresh session.[/muted]")
        if pending_input and self.session is not None:
            # 批1 #4（三前端一核心）：首条 prompt 走与键入同一条链
            # （post → on_synthesize_input → dispatch）。此前
            # session.enqueue 存进 _pending_input 后全仓零消费，
            # 弹窗里输入的首条消息被静默丢弃。
            self.post_message(SynthesizeInput(pending_input))

    def _resume_most_recent_session(self) -> None:
        """Restore history + session_id from the most-recent persisted session.

        B4 Step 3: this never actually worked. It read ``session.session_id``
        and ``session.title`` off the legacy dataclass, neither of which
        existed -- ``session_id`` was always None and the method returned
        early. The unified row has a real ``id``, so resume now functions.
        """
        try:
            from agentnodes.kernel.session.reader import (
                get_messages,
                list_sessions,
            )
            sessions = list_sessions(limit=1)
        except Exception:  # noqa: BLE001  历史会话列表读取失败则提示并放弃恢复：恢复是可选能力，不该抛给 TUI
            self._write_transcript("[muted]Could not load prior session.[/muted]")
            return
        if not sessions:
            return
        sid = sessions[0].get("id")
        title = sessions[0].get("title") or "(untitled)"
        if not sid:
            return
        self.ctx.session_id = sid
        try:
            messages = get_messages(sid, limit=20)
            history = [
                {"role": m["role"], "content": m["content"]}
                for m in messages
                if m["role"] in {"user", "assistant"}
                and (m["content"] or "").strip()
                # Skip compaction events (opencode-aligned, hidden from UI)
                and (m.get("message_type") or m["role"]) != "compaction"
            ][-6:]
        except Exception:  # noqa: BLE001  消息读取失败则空历史继续恢复（session_id 已定），避免恢复路径整体失败
            history = []
        self.ctx.history = history
        self._write_transcript(
            f"[muted]Resumed session: {title} ({len(history)} prior turns)[/muted]"
        )

    # ------------------------------------------------------------------ inbound

    def write_transcript(self, content: Any) -> None:
        """Forward a Renderable into the mounted TranscriptView."""
        try:
            transcript = self.query_one(TranscriptView)
        except Exception:  # noqa: BLE001  TranscriptView 未挂载时静默丢弃：write_transcript 的调用方（事件路由/恢复提示）没有兜底路径
            return
        transcript.post_message(WriteTranscript(content=content))

    def _write_transcript(self, content: Any) -> None:
        """Internal alias used by ``on_mount`` resume helpers.

        Delegates to the public :meth:`write_transcript` so internal
        callers (``_on_resume_choice``, ``_resume_most_recent_session``)
        can post session-info lines without hitting ``AttributeError``.
        """
        self.write_transcript(content)

    def write_rail(self, event_type: str, data: dict) -> None:
        """Forward an agent event into the mounted ToolsRail."""
        try:
            rail = self.query_one(ToolsRail)
        except Exception:  # noqa: BLE001  ToolsRail 未挂载时静默丢弃：事件已到达但无处渲染，不得反向打断事件路由
            return
        rail.handle_event(event_type, data)

    def update_header(self, **kwargs: Any) -> None:
        """Update the StatusHeader with new values."""
        try:
            header = self.query_one(StatusHeader)
        except Exception:  # noqa: BLE001  StatusHeader 未挂载时静默丢弃：头部是纯展示，缺失不影响会话
            return
        header.update_status(**kwargs)

    def update_tools_rail_goal(self, **kwargs: Any) -> None:
        """Update the ToolsRail goal section."""
        try:
            rail = self.query_one(ToolsRail)
        except Exception:  # noqa: BLE001  ToolsRail 未挂载时静默丢弃：goal 区是纯展示，缺失不影响会话
            return
        rail.update_goal(**kwargs)

    def route_agent_event(self, event_type: str, data: dict) -> None:
        """Route AgentLoop events to the appropriate widget.

        PR2 (tui-text-routing): subscribes to the opencode-style 3-step
        text protocol (text.started -> text_delta -> text.ended). The
        legacy text_delta-only path is kept as a fallback for old
        backends (no text.started ever arrives).
        """
        if event_type == "text.started":
            # Begin a new streaming segment. Each LLM iteration (or
            # one-shot final answer) gets its own streamer so multi-
            # iteration flows don't merge text into one big block.
            text_id = data.get("text_id") if isinstance(data, dict) else None
            self.begin_streaming_session(text_id=text_id)
        elif event_type == "text_delta":
            # Strip  THINK / <reasoning> / <thinking> / <|reasoning|>
            # etc. before forwarding to the streamer so the user never
            # sees the model's internal monologue during typing.
            from agentnodes.interfaces.cli.tui.text_filters import strip_thinking_tags
            self.update_streaming_delta(strip_thinking_tags(data.get("text", "")))
        elif event_type == "text.ended":
            # Finalize the current streaming segment (keep visible as a
            # folder). On the next text.started a fresh segment begins.
            self.end_streaming_session()
        elif event_type == "thinking_done":
            # Transition marker: thinking → text. Streaming already started.
            pass
        elif event_type == "assistant_message":
            self._route_assistant_message(data)
        elif event_type in ("tool_call", "tool_result", "tool_progress", "tool_heartbeat"):
            # Stage C: tool calls are rendered inline in the transcript,
            # not the side rail. See TranscriptView.append_tool_call /
            # update_tool_result.
            self._route_tool_event(event_type, data)
        elif event_type == "compact":
            self.write_rail("compact", data)
        elif event_type == "llm_usage":
            self.update_header(token_used=data.get("output_tokens", 0))
        elif event_type == "iter_start":
            self._route_iter_start(data)
        elif event_type == "iter_end":
            self.stop_thinking()
            try:
                tv = self.query_one(TranscriptView)
                tv.append_done()
            except Exception:  # noqa: BLE001  iter_end 收尾标记写入失败不影响后续事件路由（transcript 组件可能已卸载）
                pass
        elif event_type == "thinking_start":
            self.start_thinking()
        elif event_type == "thinking_end":
            self.stop_thinking()
        elif event_type == "error":
            self._route_error_event(data)

    def _route_assistant_message(self, data: dict) -> None:
        """Render a final assistant message (one-shot fallback path)."""
        from agentnodes.interfaces.cli.tui.content_formatter import reformat_body_content
        from agentnodes.interfaces.cli.tui.text_filters import extract_thinking_tags

        raw_content = data.get("content", "") or ""
        think_content, body_content = extract_thinking_tags(raw_content)
        try:
            tv = self.query_one(TranscriptView)
            # Dedup: if we've already finalized a segment for this
            # turn, the assistant_message is a duplicate from a
            # non-streaming fallback path. Skip the write.
            if self._finalized_text_ids and not tv._streamer:
                return
            if think_content:
                tv.append_thinking(think_content)
            if tv._streamer is not None:
                tv._truncate_to(tv._stream_baseline)
                tv._streamer = None
                tv._stream_baseline = None
            tv.write_assistant_message(reformat_body_content(body_content))
            self._finalized_text_ids.clear()
            self._active_text_id = None
        except Exception:  # noqa: BLE001  assistant_message 是非流式兜底路径，写入失败不阻断事件路由（流式路径已覆盖主流程）
            pass

    def _route_iter_start(self, data: dict) -> None:
        """Handle the iter_start event (thinking + header + rail)."""
        self.start_thinking()
        self.update_header(
            iter_count=data.get("iteration", 0),
            iter_max=data.get("max_iterations", 0),
        )
        try:
            rail = self.query_one(ToolsRail)
            rail.set_iter(data.get("iteration", 0), data.get("max_iterations", 0))
        except Exception:  # noqa: BLE001  ToolsRail 未挂载时 iter 计数无法显示，不阻断本轮迭代
            pass

    def _route_error_event(self, data: dict) -> None:
        """Render an error event into the transcript."""
        try:
            tv = self.query_one(TranscriptView)
            from agentnodes.interfaces.cli.tui.messages import WriteTranscript
            message = data.get("message", "unknown")
            if "quota" in message.lower():
                friendly = "[yellow]\u26a0 MiniMax \u914d\u989d\u5df2\u7528\u5b8c\uff085\u5c0f\u65f6\u9650\u989d\uff09\u3002\u8bf7\u7a0d\u540e\u91cd\u8bd5\u6216\u5207\u6362 provider\u3002[/yellow]"
            else:
                friendly = f"[red]Agent error:[/red] {message}"
            tv.post_message(WriteTranscript(content=friendly))
        except Exception:  # noqa: BLE001  错误事件渲染失败不能吞掉后续事件（错误提示本身是 best-effort）
            pass

    def _route_tool_event(self, event_type: str, data: dict) -> None:
        """Inline tool events into TranscriptView (stage C)."""
        try:
            tv = self.query_one(TranscriptView)
        except Exception:  # noqa: BLE001  TranscriptView 未挂载时丢弃工具事件：工具仍在执行，不阻断 agent
            return
        if event_type == "tool_call":
            call_id = data.get("call_id", "")
            tool = data.get("tool", "?")
            args = data.get("args", {}) or {}
            tv.append_tool_call(call_id, tool, args)
            self._record_tool_start()
        elif event_type == "tool_result":
            call_id = data.get("call_id", "")
            ok = bool(data.get("ok", True))
            elapsed_ms = int(data.get("elapsed_ms", 0))
            tv.update_tool_result(call_id, ok, elapsed_ms)
            self._record_tool_result(ok=ok)

    def _record_tool_start(self) -> None:
        """Increment the tool-call counter and refresh the header."""
        try:
            self._tool_total += 1
            self.update_header(
                tool_count=self._tool_total,
                tool_ok=self._tool_ok,
            )
        except Exception:  # noqa: BLE001  头部计数刷新失败不影响工具调用本身（计数是纯展示）
            pass

    def _record_tool_result(self, *, ok: bool) -> None:
        """Increment the tool-success counter (only on success)."""
        try:
            if ok:
                self._tool_ok += 1
            self.update_header(
                tool_count=self._tool_total,
                tool_ok=self._tool_ok,
            )
        except Exception:  # noqa: BLE001  头部成功计数刷新失败不影响工具结果处理（计数是纯展示）
            pass

    def start_thinking(self) -> None:
        try:
            spinner = self.query_one(ThinkingSpinner)
            spinner.start()
        except Exception:  # noqa: BLE001  ThinkingSpinner 未挂载或启动失败不影响 thinking 状态机
            pass

    def stop_thinking(self) -> None:
        try:
            spinner = self.query_one(ThinkingSpinner)
            spinner.stop()
        except Exception:  # noqa: BLE001  ThinkingSpinner 未挂载或停止失败不影响 thinking 状态机
            pass

    def start_streaming(self) -> None:
        try:
            spinner = self.query_one(ThinkingSpinner)
            spinner.stop()
        except Exception:  # noqa: BLE001  开始流式前停 spinner 失败不影响随后的流式段
            pass
        try:
            tv = self.query_one(TranscriptView)
            tv.begin_streaming()
        except Exception:  # noqa: BLE001  TranscriptView 未挂载时无法开始流式段，事件路由继续（后端仍在产出 delta）
            pass

    def update_streaming(self, full_text: str) -> None:
        try:
            tv = self.query_one(TranscriptView)
            tv.update_streaming(full_text)
        except Exception:  # noqa: BLE001  全量文本更新失败不影响流式段继续累积
            pass

    def update_streaming_delta(self, delta: str) -> None:
        """Accumulate a text_delta into the active streaming session."""
        try:
            tv = self.query_one(TranscriptView)
            if tv._streamer is None:
                # No active streaming session — start one for this delta
                tv.begin_streaming()
            streamer = tv._streamer
            if streamer is None:
                return
            streamer.append_delta(delta)
            tv._truncate_to(tv._stream_baseline)
            rendered = streamer.render()
            if rendered:
                tv.write(rendered)
        except Exception:  # noqa: BLE001  delta 累积失败不得让事件路由中断（丢一条 delta 可接受，整条流中断不可接受）
            pass

    def end_streaming(self, suffix: str = "") -> str:
        try:
            tv = self.query_one(TranscriptView)
            return tv.end_streaming(suffix=suffix)
        except Exception:  # noqa: BLE001  无 TranscriptView 时返回空串：调用方只把返回值用于后缀拼接
            return ""

    # ------------------------------------------------------------------ PR2 (tui-text-routing)

    def begin_streaming_session(self, text_id: str | None = None) -> None:
        """Start a new streaming segment (PR2: text.started).

        Args:
            text_id: Identifier for this segment. Used by dedup logic
                to skip ``assistant_message`` events that arrive after
                we already finalized via ``text.ended``.

        Idempotent: if a streamer is already active, finalize it first
        so the new segment starts fresh. This handles back-to-back
        text.started events (e.g. when the LLM resumes streaming
        after a tool call).
        """
        try:
            tv = self.query_one(TranscriptView)
            if tv._streamer is not None:
                # Auto-finalize any previous segment that hasn't ended
                # (e.g. duplicate text.started, or backend skipped
                # text.ended). Otherwise deltas would bleed over.
                tv.end_streaming()
            tv.begin_streaming()
            self._active_text_id = text_id
        except Exception:  # noqa: BLE001  开始流式段失败不阻断后续 text.started / text_delta 事件
            pass

    def end_streaming_session(self) -> None:
        """Finalize the current streaming segment (PR2: text.ended).

        Safe to call when no segment is active (no-op). The final
        content is kept as a folder (Ctrl+E to expand) so users can
        revisit past turns.
        """
        try:
            tv = self.query_one(TranscriptView)
            if tv._streamer is None:
                return
            tv.end_streaming()
            # Track the active id as finalized so a subsequent
            # assistant_message fallback knows to skip.
            if self._active_text_id is not None:
                self._finalized_text_ids.add(self._active_text_id)
            self._active_text_id = None
        except Exception:  # noqa: BLE001  结束流式段失败不阻断后续事件（该段可能已卸载）
            pass

    async def on_synthesize_input(self, message: SynthesizeInput) -> None:
        """Route ``ChatInput.Submitted`` / sidebar clicks to the session."""
        if self.session is None:
            return
        await self.session.on_synthesize_input(message)

    # ------------------------------------------------------------------ keybindings

    def action_halt(self) -> None:
        """Ctrl+C — copy selected text, or trip the kill switch.

        Smart behaviour: if the user has text selected in the
        TranscriptView, Ctrl+C copies it to the clipboard (via OSC 52)
        and clears the selection.  Only when *nothing* is selected does
        it trigger the kill switch — matching standard terminal / editor
        muscle memory.
        """
        try:
            selected = self.screen.get_selected_text()
        except Exception:  # noqa: BLE001  取选中文本失败按无选中处理，从而落到 kill switch 分支（Ctrl+C 的主语义）
            selected = None
        if selected:
            self.copy_to_clipboard(selected)
            self.screen.clear_selection()
            n = len(selected)
            self.write_transcript(f"[dim]已复制 {n} 字符[/dim]")
            return
        if self.session is None:
            return
        self.session.trip_halt(reason="ctrl+c")

    def action_quit_app(self) -> None:
        """Ctrl+D — leave the TUI cleanly."""
        self.exit()

    def action_resume(self) -> None:
        """``/resume``-style recovery — clear the kill switch."""
        if self.session is None:
            return
        self.session.clear_halt()

    def action_show_help(self) -> None:
        """F1 — render the help table into the transcript."""
        try:
            import io

            from rich.console import Console as RichConsole

            from agentnodes.interfaces.cli.commands.help import render_help_table
            buf = io.StringIO()
            render_help_table(console=RichConsole(file=buf, force_terminal=False))
            if buf.getvalue():
                self.write_transcript(buf.getvalue())
        except Exception:  # noqa: BLE001  帮助表渲染失败退回占位提示（TUI v1 未接好 help 渲染），不得让 F1 抛错
            self.write_transcript("[muted]/help not yet rendered in TUI v1.[/muted]")

    async def action_clear_transcript(self) -> None:
        """Ctrl+L — wipe the chat log."""
        try:
            tv = self.query_one(TranscriptView)
            tv.clear_log()
        except Exception:  # noqa: BLE001  清空日志失败不影响随后清空内存历史（Ctrl+L 的主语义在后面那段）
            pass
        # Also wipe memory for the session so re-runs start clean.
        if self.session is not None:
            self.ctx.history = []
            if self._memory_manager is not None:
                await self._memory_manager.clear(
                    getattr(self.ctx, "session_id", ""),
                )

    def action_toggle_sidebar(self) -> None:
        """Ctrl+1 — toggle the Commands sidebar visibility."""
        try:
            sidebar = self.query_one("#sidebar")
            if "hidden" in sidebar.classes:
                sidebar.remove_class("hidden")
            else:
                sidebar.add_class("hidden")
        except Exception:  # noqa: BLE001  侧栏未挂载时切换失败不抛（Ctrl+1 是纯视图操作）
            pass

    def action_toggle_tools_rail(self) -> None:
        """Ctrl+2 - toggle the ToolsRail visibility."""
        try:
            rail = self.query_one("#rail")
            if "hidden" in rail.classes:
                rail.remove_class("hidden")
            else:
                rail.add_class("hidden")
        except Exception:  # noqa: BLE001  工具栏未挂载时切换失败不抛（Ctrl+2 是纯视图操作）
            pass

    def action_toggle_fold(self) -> None:
        """Ctrl+E - expand/collapse the most recent folded record."""
        try:
            tv = self.query_one(TranscriptView)
            tv.toggle_fold()
        except Exception:  # noqa: BLE001  折叠切换失败不抛（Ctrl+E 是纯视图操作）
            pass

    def action_toggle_mode(self) -> None:
        """Ctrl+M — toggle chat/goal interactive mode."""
        if self.session is None:
            return
        ctx = self.session.ctx
        new_mode = "goal" if ctx.interactive_mode == "chat" else "chat"
        ctx.interactive_mode = new_mode
        # Update the mode bar
        try:
            bar = self.query_one("#mode-bar", ModeBar)
            bar.update_mode(new_mode)
        except Exception:  # noqa: BLE001  模式条未挂载时模式仍已切换（ctx 已改），仅视觉未更新
            pass
        # Show brief notification in transcript
        label = "策略研究（JSON 输出）" if new_mode == "goal" else "普通聊天（自然语言）"
        self.write_transcript(f"[dim]已切换到 {label} 模式[/dim]")

    def action_toggle_goal_continuation(self) -> None:
        """Ctrl+G — pause/resume goal auto-continuation.

        Phase 4 v0.5.2 (restored by R2): if a workflow worker is active,
        Ctrl+G pauses it first (immediate=True). Falls back to the legacy
        continuation toggle when no workflow is running.
        """
        # 1) Pause active workflow (highest priority)
        worker = self._workflow_worker
        if worker is not None and worker.is_running:
            worker.cancel(immediate=True)
            return

        # 2) Legacy continuation toggle
        if self.session is None:
            return
        self.session.toggle_goal_continuation()

    # ── Phase 4 v0.5.2 — workflow integration (restored by R2) ──

    def start_workflow(self, runner: Any) -> WorkflowWorker:
        """Attach a GoalWorkflowRunner to a fresh WorkflowWorker.

        Subscribes the GoalPanel widget as an event observer so the panel
        updates in real time as the workflow executes. Replaces any
        previously attached worker.

        Args:
            runner: A GoalWorkflowRunner with a populated config and
                event_bus.

        Returns:
            The newly created WorkflowWorker.
        """
        # Unsubscribe from the previous worker's runner to avoid leaks.
        prev_worker = self._workflow_worker
        if prev_worker is not None:
            prev_worker._unsubscribe_panel_observer()

        worker = WorkflowWorker(runner, self)
        self._workflow_worker = worker
        # Subscribe the panel observer immediately so events emitted
        # during the very first layer are captured.
        worker._subscribe_panel_observer()
        return worker

    def update_goal_panel(self) -> None:
        """Refresh GoalPanel from the current goal snapshot.

        保持 R1 之后的现有实现（面板清空）；goal → GoalPanel 的每轮同步
        仍由 ``ChatSession._sync_interactive_mode`` 负责，不在 R2 范围内。
        方法保留是因为 Ctrl+G（``session.toggle_goal_continuation``）与
        ``_sync_interactive_mode`` 都调用它 —— 删掉会破坏调用点。
        """
        try:
            panel = self.query_one("#goal-panel", GoalPanel)
        except Exception:  # noqa: BLE001  GoalPanel 未挂载时跳过刷新：本方法是 Ctrl+G 与 _sync_interactive_mode 的调用点，不能抛
            return
        panel.clear_goal()


__all__ = ["ResearchApp"]

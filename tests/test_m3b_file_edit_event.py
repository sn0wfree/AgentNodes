"""M3-B file_edit 事件接线回归（2026-12-01）。

方案：docs/design/m3b-file-edit-plan-20261201.md。
锁定契约：
- write 覆盖写 → emit file_edit（old/new 内容正确、file_path、唯一 id）；
- write 首写（无旧内容）→ 不 emit；
- edit 成功 → emit file_edit（old=编辑前全文，new=编辑后全文）；
- 载荷与前端 FileEditPart 同形（键集合）；
- 64KB 护栏：超出截断 + truncated 标记；
- ctx.emit_event 缺失时工具仍成功（best-effort）；
- 投影 handler 能消费 file_edit 事件（投喂 → message 出现 file_edit part）。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import pytest

from agentnodes.kernel.agent.builtin_tools.file_tools import (
    EditFileTool,
    WriteFileTool,
)
from agentnodes.kernel.agent.tools.core import ToolContext
from agentnodes.kernel.events.event_v2 import EventType


@pytest.fixture
def env(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    events: list[tuple[str, dict]] = []

    def _emit(name: str, data: dict) -> None:
        events.append((name, data))

    ctx = ToolContext(workspace=ws, emit_event=_emit, message_id="asst-1")
    return {"ws": ws, "ctx": ctx, "events": events}


def _file_edit_events(events) -> list[dict]:
    return [d for name, d in events if name == "file_edit"]


class TestWriteEmitsFileEdit:
    def test_overwrite_emits(self, env):
        f = env["ws"] / "a.txt"
        f.write_text("old content\n", encoding="utf-8")
        out = WriteFileTool().execute(env["ctx"], path="a.txt", content="new content\n")
        assert json.loads(out)["status"] == "ok"

        emitted = _file_edit_events(env["events"])
        assert len(emitted) == 1
        payload = emitted[0]
        assert payload["old_content"] == "old content\n"
        assert payload["new_content"] == "new content\n"
        assert payload["file_path"] == str(f)
        assert payload["type"] == "file_edit"
        assert payload["id"]

    def test_first_write_does_not_emit(self, env):
        out = WriteFileTool().execute(env["ctx"], path="new.txt", content="x")
        assert json.loads(out)["status"] == "ok"
        assert _file_edit_events(env["events"]) == []

    def test_identical_content_no_emit(self, env):
        f = env["ws"] / "a.txt"
        f.write_text("same\n", encoding="utf-8")
        WriteFileTool().execute(env["ctx"], path="a.txt", content="same\n")
        assert _file_edit_events(env["events"]) == []


class TestEditEmitsFileEdit:
    def test_edit_emits_before_after(self, env):
        f = env["ws"] / "a.py"
        f.write_text("X = 1\nY = 2\n", encoding="utf-8")
        out = EditFileTool().execute(
            env["ctx"], path="a.py", old_string="Y = 2", new_string="Y = 42"
        )
        assert json.loads(out)["status"] == "ok"

        emitted = _file_edit_events(env["events"])
        assert len(emitted) == 1
        assert emitted[0]["old_content"] == "X = 1\nY = 2\n"
        assert emitted[0]["new_content"] == "X = 1\nY = 42\n"

    def test_failed_edit_does_not_emit(self, env):
        (env["ws"] / "a.txt").write_text("hello\n", encoding="utf-8")
        out = EditFileTool().execute(
            env["ctx"], path="a.txt", old_string="nope", new_string="x"
        )
        assert json.loads(out)["status"] == "error"
        assert _file_edit_events(env["events"]) == []


class TestPayloadContract:
    def test_payload_keys_match_frontend_type(self, env):
        """载荷键与前端 FileEditPart（chat.ts:47-52）同形。"""
        f = env["ws"] / "a.txt"
        f.write_text("a\n", encoding="utf-8")
        WriteFileTool().execute(env["ctx"], path="a.txt", content="b\n")
        payload = _file_edit_events(env["events"])[0]
        for key in ("type", "file_path", "old_content", "new_content"):
            assert key in payload, f"缺前端需要的键 {key}"
        assert payload["type"] == "file_edit"

    def test_event_type_constant(self):
        assert EventType.FILE_EDIT == "file_edit"

    def test_projection_handler_consumes_event(self, env):
        """投影 handler 能消费 file_edit → assistant message 出现 file_edit part。"""
        from agentnodes.kernel.events.event_v2 import EventV2
        from agentnodes.kernel.session.projection_handlers import apply_event
        from agentnodes.kernel.session.projection_models import ProjectedSession

        f = env["ws"] / "a.txt"
        f.write_text("a\n", encoding="utf-8")
        WriteFileTool().execute(env["ctx"], path="a.txt", content="b\n")
        payload = _file_edit_events(env["events"])[0]

        state = ProjectedSession(session_id="s1")
        apply_event(
            EventV2(
                id="e1", aggregate_id="s1", seq=1,
                type="file_edit", data=payload,
            ),
            state,
        )
        parts = [p for m in state.messages.values() for p in m.parts.values()]
        assert parts, "投影未产生 part"
        assert parts[0].type == "file_edit"
        assert parts[0].data["file_path"] == payload["file_path"]


class TestGuards:
    def test_large_content_truncated(self, env):
        big = "x" * 70_000
        f = env["ws"] / "big.txt"
        f.write_text("old\n", encoding="utf-8")
        WriteFileTool().execute(env["ctx"], path="big.txt", content=big)
        payload = _file_edit_events(env["events"])[0]
        assert len(payload["new_content"]) <= 64_000
        assert payload.get("truncated") is True

    def test_no_emit_channel_still_succeeds(self, tmp_path):
        ws = tmp_path / "ws"
        ws.mkdir()
        ctx = ToolContext(workspace=ws)  # 无 emit_event
        f = ws / "a.txt"
        f.write_text("old\n", encoding="utf-8")
        out = WriteFileTool().execute(ctx, path="a.txt", content="new\n")
        assert json.loads(out)["status"] == "ok"

    def test_emit_failure_does_not_break_tool(self, env):
        def _boom(name: str, data: dict) -> None:
            raise RuntimeError("sse down")

        ctx = ToolContext(workspace=env["ws"], emit_event=_boom)
        f = env["ws"] / "a.txt"
        f.write_text("old\n", encoding="utf-8")
        out = WriteFileTool().execute(ctx, path="a.txt", content="new\n")
        assert json.loads(out)["status"] == "ok"

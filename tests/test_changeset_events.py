"""变更集事件与投影（G7 / Q7）：``change_set`` → message_part，重放幂等。"""
from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from agentnodes.kernel.agent.builtin_tools.file_tools import (
    MAX_CHANGE_SET_DIFF_CHARS,
    change_set_event_payload,
)
from agentnodes.kernel.agent.changeset.model import (
    FILE_APPLIED,
    FILE_PENDING,
    FILE_REJECTED,
    SET_APPLIED,
    SET_PARTIAL,
    SET_PENDING_REVIEW,
    ChangeSet,
    FileChange,
)
from agentnodes.kernel.events.event_v2 import (
    EventType,
    EventV2,
    is_known_event_type,
)
from agentnodes.kernel.session.projection_handlers import apply_event
from agentnodes.kernel.session.projection_models import ProjectedSession


@dataclass
class _Ctx:
    message_id: str = "m1"


def _change_set(**overrides) -> ChangeSet:
    change = FileChange(
        path="a.txt",
        op="update",
        before_hash="h0",
        after_hash="h1",
        before_content="a0\n",
        after_content="a1\n",
        diff_text="--- a.txt\n+++ a.txt\n-a0\n+a1\n",
    )
    change = overrides.pop("change", change)
    values = dict(
        set_id="set-1",
        workspace_id="ws-1",
        source="patch",
        status=SET_PENDING_REVIEW,
        created_at=1.0,
        changes=(change,),
        session_id="s1",
        tool_call_id="call-1",
    )
    values.update(overrides)
    return ChangeSet(**values)


def _event(seq: int, kind: str, data: dict) -> EventV2:
    return EventV2.create(
        aggregate_id="s1", seq=seq, type=kind, data=data,
    )


class TestEventVocabulary:
    def test_types_are_registered(self):
        assert EventType.CHANGE_SET == "change_set"
        assert EventType.CHANGE_SET_DECIDED == "change_set_decided"
        assert is_known_event_type("change_set")
        assert is_known_event_type("change_set_decided")


class TestProjection:
    def test_pending_change_set_becomes_part(self):
        change_set = _change_set()
        data = change_set_event_payload(_Ctx(), change_set)
        state = ProjectedSession(session_id="s1")

        apply_event(_event(1, EventType.CHANGE_SET, data), state)

        message = state.messages["m1"]
        part = message.parts["set-1"]
        assert part.type == "change_set"
        assert part.data["set_id"] == "set-1"
        assert part.data["status"] == SET_PENDING_REVIEW
        assert part.data["files"][0]["path"] == "a.txt"
        assert part.data["files"][0]["status"] == FILE_PENDING
        assert "-a0" in part.data["files"][0]["diff_text"]

    def test_decided_updates_the_same_part(self):
        change_set = _change_set()
        pending = change_set_event_payload(_Ctx(), change_set)
        decided = change_set_event_payload(
            _Ctx(), change_set, status=SET_PARTIAL,
            files=[{
                "path": "a.txt", "op": "update", "status": FILE_REJECTED,
                "diff_text": "d", "error": "not approved",
            }, {
                "path": "b.txt", "op": "add", "status": FILE_APPLIED,
                "diff_text": "d", "error": None,
            }],
        )
        state = ProjectedSession(session_id="s1")

        apply_event(_event(1, EventType.CHANGE_SET, pending), state)
        apply_event(_event(2, EventType.CHANGE_SET_DECIDED, decided), state)

        message = state.messages["m1"]
        assert list(message.parts) == ["set-1"], "终态必须就地更新，不追加 part"
        part = message.parts["set-1"]
        assert part.data["status"] == SET_PARTIAL
        statuses = {item["path"]: item["status"] for item in part.data["files"]}
        assert statuses == {"a.txt": FILE_REJECTED, "b.txt": FILE_APPLIED}

    def test_replay_is_idempotent(self):
        change_set = _change_set(status=SET_APPLIED)
        data = change_set_event_payload(_Ctx(), change_set)
        state = ProjectedSession(session_id="s1")

        for _ in range(3):
            apply_event(_event(1, EventType.CHANGE_SET_DECIDED, data), state)

        message = state.messages["m1"]
        assert list(message.parts) == ["set-1"]

    def test_diff_is_clipped_in_payload(self):
        big = "x" * (MAX_CHANGE_SET_DIFF_CHARS + 10)
        change = FileChange(
            path="a.txt", op="update", diff_text=big, status=FILE_APPLIED,
        )
        change_set = _change_set(change=change, status=SET_APPLIED)
        data = change_set_event_payload(_Ctx(), change_set)
        diff = data["files"][0]["diff_text"]
        assert len(diff) <= MAX_CHANGE_SET_DIFF_CHARS + 32
        assert diff.endswith("(truncated)")

"""D8-1：评测 runner 走生产装配核，消费 Tier 1 prompt/skill。"""
from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from agentnodes.evals import run_evals_llm as runner
from agentnodes.evals.scorecard import GoldenTask
from agentnodes.kernel.agent.loop.assembly import assemble_loop_parts
from agentnodes.kernel.orchestration.genome_runtime import (
    reset_active_genome,
    set_active_genome,
)


def test_run_one_uses_assembled_prompt_and_signature(monkeypatch, tmp_path: Path):
    import agentnodes.foundation.llm.config as llm_config_mod
    import agentnodes.kernel.agent.builtin_tools as builtin
    import agentnodes.kernel.agent.factory.harness_resolver as harness_mod
    import agentnodes.kernel.agent.loop.assembly as assembly_mod
    import agentnodes.kernel.agent.loop.core as loop_mod

    captured: dict = {}

    class _FakeLoop:
        def __init__(self, **kwargs):
            captured.update(kwargs)
            self._strategy = SimpleNamespace(config=None)
            self._budget_tokens = 0

        def run(self, prompt):
            captured["prompt"] = prompt
            return SimpleNamespace(
                messages=[], answer="ok", success=True, metrics={},
                iterations=0, tool_calls_made=0,
            )

    monkeypatch.setattr(llm_config_mod, "LLMConfig", SimpleNamespace(load=lambda: object()))
    monkeypatch.setattr(builtin, "build_default_registry", lambda workspace: object())
    monkeypatch.setattr(
        assembly_mod, "assemble_loop_parts",
        lambda **kw: SimpleNamespace(registry=kw["registry"], system_prompt="ASSEMBLED"),
    )
    monkeypatch.setattr(loop_mod, "AgentLoop", _FakeLoop)
    monkeypatch.setattr(harness_mod, "apply_compaction_overrides", lambda cfg, sig: cfg)

    task = GoldenTask(id="t1", prompt="do it")
    record = runner._run_one(task, workspace=tmp_path)

    assert record.success is True
    assert captured["system_prompt"] == "ASSEMBLED"
    assert captured["task_signature"] == "eval"
    assert captured["prompt"] == "do it"


class _Candidate:
    def tier1_active(self):
        return {"prompt": {"researcher": {"text": "CANDIDATE-PROMPT"}}}


def test_assemble_loop_parts_sees_candidate_prompt(monkeypatch):
    # 先用候选 overlay 注册，模拟 ValidationGate 的 replay 窗口。
    set_active_genome(_Candidate())
    try:
        assembly = assemble_loop_parts(
            role="researcher", registry=None, task_signature="sig",
        )
    finally:
        reset_active_genome()

    assert "CANDIDATE-PROMPT" in (assembly.system_prompt or "")


def test_eval_tool_definitions_use_harness_workspace(monkeypatch, tmp_path: Path):
    import agentnodes.foundation.llm.config as llm_config_mod
    import agentnodes.kernel.agent.builtin_tools as builtin
    import agentnodes.kernel.agent.loop.core as loop_mod
    from agentnodes.kernel.agent.tools.core import BaseTool, ToolRegistry

    class Tool(BaseTool):
        def __init__(self, name):
            self.name = name
            self.description = name

        def execute(self, **kwargs):
            return "ok"

    registry = ToolRegistry()
    registry.register(Tool("read"))
    registry.register(Tool("write"))
    seen = {}

    def fake_run(self, prompt):
        seen["names"] = [
            item["function"]["name"] for item in self._effective_tools(1) or []
        ]
        seen["workspace"] = self.workspace
        return SimpleNamespace(
            messages=[], answer="ok", success=True, metrics={},
            iterations=0, tool_calls_made=0,
        )

    class Candidate:
        def tier1_active(self):
            return {"tool_set": {"tools": ["read"]}}

    harness = tmp_path / "harness"
    task_dir = tmp_path / "task"
    monkeypatch.setattr(llm_config_mod.LLMConfig, "load", lambda: llm_config_mod.LLMConfig())
    monkeypatch.setattr(builtin, "build_default_registry", lambda workspace=None: registry)
    monkeypatch.setattr(loop_mod.AgentLoop, "run", fake_run)
    try:
        first = runner._run_one(
            GoldenTask(id="t", prompt="test"), workspace=task_dir, harness_workspace=harness,
        )
        assert first.success
        assert seen["names"] == ["read", "write"]
        set_active_genome(Candidate(), workspace=harness)
        second = runner._run_one(
            GoldenTask(id="t", prompt="test"), workspace=task_dir, harness_workspace=harness,
        )
        assert second.success
        assert seen["names"] == ["read"]
        assert seen["workspace"] == task_dir
    finally:
        reset_active_genome()


def test_normal_loop_uses_its_workspace_for_tool_definitions(tmp_path: Path):
    from agentnodes.foundation.llm.config import LLMConfig
    from agentnodes.kernel.agent.loop.core import AgentLoop
    from agentnodes.kernel.agent.tools.core import BaseTool, ToolRegistry

    class Tool(BaseTool):
        name = "read"
        description = "read"

        def execute(self, **kwargs):
            return "ok"

    class Candidate:
        def tier1_active(self):
            return {"tool_set": {"tools": []}}

    registry = ToolRegistry()
    registry.register(Tool())
    set_active_genome(Candidate(), workspace=tmp_path)
    try:
        loop = AgentLoop(
            config=LLMConfig(), registry=registry, workspace=tmp_path, task_signature="test",
        )
        assert loop._effective_tools(1) is None
    finally:
        reset_active_genome()


def test_eval_compaction_uses_harness_workspace(monkeypatch, tmp_path: Path):
    import agentnodes.foundation.llm.config as llm_config_mod
    import agentnodes.kernel.agent.builtin_tools as builtin
    import agentnodes.kernel.agent.loop.core as loop_mod
    from agentnodes.kernel.agent.tools.core import ToolRegistry

    class Candidate:
        def __init__(self, tail_turns):
            self.tail_turns = tail_turns

        def tier1_active(self):
            return {"compaction": {"tail_turns": self.tail_turns}}

    seen = {}

    def fake_run(self, prompt):
        seen["tail_turns"] = self.cc.tail_turns
        seen["workspace"] = self.workspace
        return SimpleNamespace(
            messages=[], answer="ok", success=True, metrics={},
            iterations=0, tool_calls_made=0,
        )

    harness, task_dir = tmp_path / "harness", tmp_path / "task"
    monkeypatch.setattr(llm_config_mod.LLMConfig, "load", lambda: llm_config_mod.LLMConfig())
    monkeypatch.setattr(builtin, "build_default_registry", lambda workspace=None: ToolRegistry())
    monkeypatch.setattr(loop_mod.AgentLoop, "run", fake_run)
    set_active_genome(Candidate(3), workspace=harness)
    set_active_genome(Candidate(9), workspace=task_dir)
    try:
        result = runner._run_one(
            GoldenTask(id="t", prompt="test"), workspace=task_dir, harness_workspace=harness,
        )
        assert result.success
        # 任务文件仍落任务目录（隔离不变）
        assert seen["workspace"] == task_dir
        # 行为轴取**候选归属**（harness）的基因域值，不是任务目录的值
        assert seen["tail_turns"] == 3
    finally:
        reset_active_genome()


def test_loop_compaction_still_uses_own_workspace_by_default(tmp_path: Path):
    """普通 loop：未指定装配归属 ⇒ 压缩覆盖仍读**自身 workspace**（既有行为）。

    装配归属是**新增**的显式口径；没传时必须逐字保持旧行为
    （否则所有 chat / gateway / plugin 路径的压缩覆盖都会改）。
    """
    from agentnodes.foundation.llm.config import LLMConfig
    from agentnodes.kernel.agent.loop.core import AgentLoop
    from agentnodes.kernel.agent.tools.core import ToolRegistry

    class Candidate:
        def __init__(self, tail_turns):
            self.tail_turns = tail_turns

        def tier1_active(self):
            return {"compaction": {"tail_turns": self.tail_turns}}

    own, other = tmp_path / "own", tmp_path / "other"
    set_active_genome(Candidate(7), workspace=own)
    set_active_genome(Candidate(9), workspace=other)
    try:
        loop = AgentLoop(
            config=LLMConfig(), registry=ToolRegistry(),
            workspace=own, task_signature="test",
        )
        assert loop.cc.tail_turns == 7
        assert loop._harness_scope_workspace() == own
    finally:
        reset_active_genome()


def test_loop_harness_workspace_overrides_own_workspace(tmp_path: Path):
    """显式装配归属 ⇒ 压缩覆盖读**归属**槽，任务目录仍归任务目录。

    这条是本缺陷的正向锚点：构造期就把归属传进去，
    loop 不会在构造期拿任务目录再解析一次（把候选值覆盖掉）。
    """
    from agentnodes.foundation.llm.config import LLMConfig
    from agentnodes.kernel.agent.loop.core import AgentLoop
    from agentnodes.kernel.agent.tools.core import ToolRegistry

    class Candidate:
        def __init__(self, tail_turns):
            self.tail_turns = tail_turns

        def tier1_active(self):
            return {"compaction": {"tail_turns": self.tail_turns}}

    harness, task_dir = tmp_path / "harness", tmp_path / "task"
    set_active_genome(Candidate(3), workspace=harness)
    set_active_genome(Candidate(9), workspace=task_dir)
    try:
        loop = AgentLoop(
            config=LLMConfig(), registry=ToolRegistry(),
            workspace=task_dir, harness_workspace=harness,
            task_signature="test",
        )
        assert loop.cc.tail_turns == 3
        assert loop._harness_scope_workspace() == harness
        # 任务目录不变（文件读写仍落任务目录）
        assert loop.workspace == task_dir
    finally:
        reset_active_genome()


def test_eval_can_export_sanitized_rule_events(monkeypatch, tmp_path: Path, caplog):
    import agentnodes.foundation.llm.config as llm_config_mod
    import agentnodes.kernel.agent.builtin_tools as builtin
    import agentnodes.kernel.agent.loop.core as loop_mod
    from agentnodes.foundation.llm.parser import ToolCall
    from agentnodes.kernel.agent.tools.core import BaseTool, ToolRegistry

    class Shell(BaseTool):
        name = "shell"
        description = "shell"

        def execute(self, **kwargs):
            return '{"status":"ok"}'

        def enforce_permission_sync(self, arguments, ctx):
            pass

    registry = ToolRegistry()
    registry.register(Shell())
    observer_present = []

    def fake_run(self, prompt):
        observer_present.append(hasattr(self, "_rule_observer"))
        call = ToolCall(
            id="c1", name="shell",
            arguments={"command": "git commit -m 'fix: hello' # secret-value"},
        )
        coroutine = self._execute_tool_call_core(call, loop_mod.LoopResult(), async_mode=False)
        with pytest.raises(StopIteration):
            coroutine.send(None)
        return SimpleNamespace(
            messages=[], answer="ok", success=True, metrics={},
            iterations=1, tool_calls_made=1,
        )

    monkeypatch.setattr(llm_config_mod.LLMConfig, "load", lambda: llm_config_mod.LLMConfig())
    monkeypatch.setattr(builtin, "build_default_registry", lambda workspace=None: registry)
    monkeypatch.setattr(loop_mod.AgentLoop, "run", fake_run)
    events = []
    result = runner._run_one(
        GoldenTask(id="t", prompt="test"), workspace=tmp_path,
        rule_event_sink=lambda kind, data: events.append({"type": kind, **data}),
    )
    assert result.success
    assert [event["type"] for event in events] == ["tool_call", "rule_check"]
    assert events[0]["call_id"] == events[1]["evidence"]["call_id"] == "c1"
    assert "secret-value" not in repr(events)
    assert observer_present == [True]

    def broken_sink(kind, data):
        raise OSError("sink unavailable")

    result = runner._run_one(
        GoldenTask(id="t", prompt="test"), workspace=tmp_path, rule_event_sink=broken_sink,
    )
    assert result.success
    assert "eval rule event sink failed" in caplog.text
    result = runner._run_one(GoldenTask(id="t", prompt="test"), workspace=tmp_path)
    assert result.success
    assert observer_present == [True, True, False]

    import agentnodes.kernel.evolution.rule_observer as observer_mod

    def broken_registry():
        raise OSError("manifest unavailable")

    monkeypatch.setattr(observer_mod, "load_registry", broken_registry)
    result = runner._run_one(
        GoldenTask(id="t", prompt="test"), workspace=tmp_path,
        rule_event_sink=lambda kind, data: None,
    )
    assert result.success
    assert observer_present[-1] is False
    assert "eval rule observer unavailable" in caplog.text

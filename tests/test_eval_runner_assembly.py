"""D8-1：评测 runner 走生产装配核，消费 Tier 1 prompt/skill。"""
from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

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

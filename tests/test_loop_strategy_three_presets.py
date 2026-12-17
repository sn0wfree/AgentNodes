"""P1-2/3/4 — three strategies tests.

Covers:
- ExplorerStrategy: high max_iterations (50), relaxed progress (5).
- ValidatorStrategy: low max_iterations (5), strict progress (2),
  ClaimValidationFinalizationStep attached.
- MinimalStrategy: max_iterations=1, NoOpToolExecutionStep attached.
- CustomStep helpers: ClaimValidationFinalizationStep marks
  ctx.metadata["claim_validation_ran"]; NoOpToolExecutionStep
  records ctx.metadata["tool_execution_skipped"] when response has
  tool calls.
- create_strategy(name) returns the matching factory result.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from llm_client_mock import patch_llm_client

from agentnodes.foundation.llm import LLMConfig, LLMResponse
from agentnodes.kernel.agent.builtin_tools import build_default_registry
from agentnodes.kernel.agent.loop.core import AgentLoop
from agentnodes.kernel.agent.strategy import (
    ClaimValidationFinalizationStep,
    ExplorerStrategy,
    ExplorerStrategyFactory,
    LoopConfig,
    LoopContext,
    MinimalStrategy,
    MinimalStrategyFactory,
    NoOpToolExecutionStep,
    StrategyFactory,
    ValidatorStrategy,
    ValidatorStrategyFactory,
    create_strategy,
)
from agentnodes.kernel.agent.strategy.factory import ReActStrategyFactory
from agentnodes.kernel.agent.strategy.steps import DefaultFinalizationStep
from agentnodes.kernel.hooks.composite import AgentHook, CompositeHook


class TestExplorerStrategy:
    def test_high_max_iterations(self):
        s = create_strategy("explorer")
        assert s.config.max_iterations == 50

    def test_relaxed_progress_window(self):
        s = create_strategy("explorer")
        assert s.config.no_progress_window == 5

    def test_inherits_default_steps(self):
        s = create_strategy("explorer")
        react = create_strategy("react")
        # Same step types except the finalization (which the validator
        # also overrides). For explorer: every step matches the ReAct
        # base because explorer only changes LoopConfig.
        assert type(s.pre_run) is type(react.pre_run)
        assert type(s.llm_call) is type(react.llm_call)
        assert type(s.stop) is type(react.stop)
        assert type(s.tool_execution) is type(react.tool_execution)

    def test_explorer_factory_with_custom_config(self):
        cfg = LoopConfig(max_iterations=100, no_progress_window=10)
        s = ExplorerStrategyFactory.create(config=cfg)
        assert s.config.max_iterations == 100
        assert s.config.no_progress_window == 10

    def test_explorer_direct_construction(self):
        e = ExplorerStrategy()
        assert e.name == "explorer"
        assert e.config.max_iterations == 50


class TestValidatorStrategy:
    def test_low_max_iterations(self):
        s = create_strategy("validator")
        assert s.config.max_iterations == 5

    def test_strict_progress_window(self):
        s = create_strategy("validator")
        assert s.config.no_progress_window == 2

    def test_uses_claim_validation_finalization(self):
        s = create_strategy("validator")
        assert isinstance(s.finalization, ClaimValidationFinalizationStep)

    def test_inherits_other_default_steps(self):
        s = create_strategy("validator")
        react = create_strategy("react")
        assert type(s.pre_run) is type(react.pre_run)
        assert type(s.stop) is type(react.stop)
        assert type(s.tool_execution) is type(react.tool_execution)

    def test_validator_factory_with_custom_config(self):
        cfg = LoopConfig(max_iterations=2, no_progress_window=1)
        s = ValidatorStrategyFactory.create(config=cfg)
        assert s.config.max_iterations == 2

    def test_validator_direct_construction(self):
        v = ValidatorStrategy()
        assert v.name == "validator"
        assert isinstance(v.finalization, ClaimValidationFinalizationStep)


class TestMinimalStrategy:
    def test_single_iteration(self):
        s = create_strategy("minimal")
        assert s.config.max_iterations == 1

    def test_uses_noop_tool_execution(self):
        s = create_strategy("minimal")
        assert isinstance(s.tool_execution, NoOpToolExecutionStep)

    def test_inherits_other_default_steps(self):
        s = create_strategy("minimal")
        react = create_strategy("react")
        assert type(s.pre_run) is type(react.pre_run)
        assert type(s.stop) is type(react.stop)
        assert type(s.finalization) is type(react.finalization)

    def test_minimal_factory_with_custom_config(self):
        cfg = LoopConfig(max_iterations=3)  # ignored for minimal unless requested
        s = MinimalStrategyFactory.create(config=cfg)
        assert s.name == "minimal"
        assert isinstance(s.tool_execution, NoOpToolExecutionStep)

    def test_minimal_direct_construction(self):
        m = MinimalStrategy()
        assert m.name == "minimal"
        assert m.config.max_iterations == 1
        assert isinstance(m.tool_execution, NoOpToolExecutionStep)


class TestCustomSteps:
    def test_claim_validation_step_marks_metadata(self):
        step = ClaimValidationFinalizationStep()
        ctx = LoopContext(task="t")
        assert "claim_validation_ran" not in ctx.metadata
        r = step.handle(None, ctx)
        assert r.success is True
        assert r.output is None
        assert ctx.metadata.get("claim_validation_ran") is True

    def test_noop_tool_execution_passes_context(self):
        step = NoOpToolExecutionStep()
        ctx = LoopContext(task="t")
        r = step.handle(None, ctx)
        assert r.success is True
        # output 与 DefaultToolExecutionStep 同形（引擎 after_act 闸读
        # r.output["tool_hashes"]）
        assert r.output == {"tool_hashes": [], "tool_result_msgs": []}
        assert "tool_execution_skipped" not in ctx.metadata

    def test_noop_tool_execution_records_skip_with_tool_calls(self):
        step = NoOpToolExecutionStep()
        # Fake response with a ``tool_calls`` attribute; we don't need
        # the real LLM response shape, just the attribute presence.
        class FakeResp:
            tool_calls = [{"name": "x"}]

        ctx = LoopContext(task="t", response=FakeResp())
        r = step.handle(ctx.response, ctx)
        assert r.success is True
        assert ctx.metadata.get("tool_execution_skipped") is True


class TestFactoryRegistration:
    def test_all_four_default_strategies_registered(self):
        available = set(StrategyFactory.available())
        assert {"react", "explorer", "validator", "minimal"}.issubset(available)

    def test_create_by_name(self):
        for name in ("react", "explorer", "validator", "minimal"):
            s = create_strategy(name)
            assert s.name == name

    def test_unknown_raises(self):
        with pytest.raises(KeyError) as ei:
            create_strategy("nope")
        assert "nope" in str(ei.value)


class TestReActUnchanged:
    """Ensure P1-2/3/4 don't perturb the ReAct strategy."""

    def test_react_unchanged(self):
        s = create_strategy("react")
        # Same as factory.create() with no overrides.
        react_direct = ReActStrategyFactory.create()
        assert s.config == react_direct.config
        assert s.name == react_direct.name

class TestValidatorFinalizationBehaviors:
    """回归（2026-12-09）：validator 不得丢默认 finalization 的三项真实行为。

    历史缺陷：``ClaimValidationFinalizationStep`` 曾**替换**（而非扩展）默认
    finalization 槽位、且只写标志位 ⇒ metrics 汇总 / claim 校验 /
    ``after_run`` hook 三项真实行为全丢——策略名叫 validator 却不校验。

    本类锁定五项：
    1. ``result.metrics`` 含 ``elapsed_s`` / ``tokens``（_finalize_metrics 生效）；
    2. ``loop_final`` trace 被发出；
    3. 开 ``enable_claim_validation`` 时 ``result.metrics["claim_validation"]``
       存在，关闭时无该键且不报错；
    4. ``after_run`` hook 恰好触发一次；
    5. ``ctx.metadata["claim_validation_ran"]`` 仍为 True。
    """

    class _CountingHook(AgentHook):
        name = "counting"

        def __init__(self) -> None:
            self.after_run_calls = 0

        def after_run(self, ctx, result) -> None:
            self.after_run_calls += 1

    @staticmethod
    def _one_shot_llm(content: str):
        class _OneShotLLM:
            def __init__(self) -> None:
                self._content = content

            def chat(self, messages, **kwargs):
                return LLMResponse(
                    content=self._content, tool_calls=[], finish_reason="stop",
                )

        return _OneShotLLM()

    @staticmethod
    def _run(strategy, workspace, *, enable_claim_validation: bool):
        """跑一轮 validator 策略，返回 (result, events, hook, captured)。

        ``captured`` 存 finalization step 见到的 ``ctx.metadata``——标志位
        只写在那个 ctx 上，故须在 step 入口处抓。
        """
        events: list[str] = []
        hook = TestValidatorFinalizationBehaviors._CountingHook()
        captured: dict[str, dict] = {}

        finalization = strategy.finalization
        original_handle = finalization.handle

        def _spy(input_, ctx):
            out = original_handle(input_, ctx)
            captured["metadata"] = dict(ctx.metadata)
            return out

        finalization.handle = _spy

        loop = AgentLoop(
            stream_mode=False,
            config=LLMConfig(api_key="sk-test"),
            registry=build_default_registry(),
            workspace=workspace,
            strategy=strategy,
            enable_claim_validation=enable_claim_validation,
            hooks=CompositeHook([hook]),
            on_event=lambda kind, data: events.append(kind),
        )
        llm = TestValidatorFinalizationBehaviors._one_shot_llm("done")
        patch_llm_client(loop, llm.chat)
        result = loop.run("hello")
        return result, events, hook, captured

    def test_validator_step_extends_default_finalization(self):
        """结构断言：validator 的 finalization 槽位**扩展**默认实现。"""
        s = create_strategy("validator")
        assert isinstance(s.finalization, DefaultFinalizationStep)
        assert isinstance(s.finalization, ClaimValidationFinalizationStep)

    def test_validator_keeps_default_finalization_behaviors(self, tmp_path):
        strategy = create_strategy("validator")
        result, events, hook, captured = self._run(
            strategy, tmp_path, enable_claim_validation=True,
        )
        # 1. _finalize_metrics 生效：result.metrics 有 elapsed / tokens
        assert "elapsed_s" in result.metrics
        assert "tokens" in result.metrics
        # 2. loop_final trace 被发出
        assert "loop_final" in events
        # 3. claim 校验真的执行了（不是只写标志位）
        assert "claim_validation" in result.metrics
        # 4. after_run hook 恰好触发一次
        assert hook.after_run_calls == 1
        # 5. 标志位仍在
        assert captured.get("metadata", {}).get("claim_validation_ran") is True

    def test_validator_without_claim_validation_still_finalizes(self, tmp_path):
        """关闭 claim 校验：其余三项行为照跑，且不报错。"""
        strategy = create_strategy("validator")
        result, events, hook, captured = self._run(
            strategy, tmp_path, enable_claim_validation=False,
        )
        assert "claim_validation" not in result.metrics
        assert "elapsed_s" in result.metrics
        assert "tokens" in result.metrics
        assert "loop_final" in events
        assert hook.after_run_calls == 1
        assert captured.get("metadata", {}).get("claim_validation_ran") is True


"""ValidatorStrategy (P1-3) — claim-heavy validation mode.

Built for tasks that should converge quickly to a verdict: small
``max_iterations`` (5), tight ``no_progress_window`` (2), and an explicit
``claim_validation_ran`` flag in ``ctx.metadata`` so downstream consumers
know the strategy asked the model to verify its claims.

Composition:
- ReAct base, but ``LoopConfig`` is tightened.
- ``finalization`` is replaced with ``ClaimValidationFinalizationStep``,
  which **extends** the default finalization step: the real behaviours
  (metrics / claim validation / ``after_run`` hook) still run, and the step
  only adds the ``claim_validation_ran`` marker on top.
"""

from __future__ import annotations

from typing import Optional

from agentnodes.kernel.agent.strategy.custom_steps import ClaimValidationFinalizationStep
from agentnodes.kernel.agent.strategy.factory import CustomStrategy, ReActStrategyFactory
from agentnodes.kernel.agent.strategy.loop_strategy import LoopConfig, LoopStrategy

__all__ = ["ValidatorStrategy", "ValidatorStrategyFactory"]


class ValidatorStrategy(CustomStrategy):
    """Low-iteration / claim-validation / strict-progress validator."""

    def __init__(self, config: Optional[LoopConfig] = None):
        base = ReActStrategyFactory.create(
            config or LoopConfig(
                max_iterations=5,
                no_progress_window=2,
            ),
        )
        super().__init__(
            name="validator",
            description="Low-iteration (5) validator; strict progress window (2); claim_validation on exit.",
            base_strategy=base,
            config=base.config,
            finalization=ClaimValidationFinalizationStep(),
        )


class ValidatorStrategyFactory:
    @staticmethod
    def create(config: Optional[LoopConfig] = None) -> LoopStrategy:
        return ValidatorStrategy(config=config)

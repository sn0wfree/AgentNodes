"""ValidationGate 成本闸（D3）——从 validation_gate.py 按检查器拆出。

比较基线/候选 ReplayOutcome 的成本维度：归一化 cost 与绝对 tokens 分开过闸，
成本退化 > 阈值硬拒；能力升但成本涨 > 交易阈值 escalate。规则与阈值未动。
"""
from __future__ import annotations

import logging
from typing import Any

from agentnodes.kernel.evolution.validation_types import (
    ReplayOutcome,
    ValidationResult,
    _sample_pair,
    _two_sided_verdict,
)

logger = logging.getLogger(__name__)


class CostGateMixin:
    """Host surface：由 ValidationGate 提供。"""

    min_cost_samples: int
    cost_degradation_threshold: float
    cost_trade_escalation_threshold: float
    emit: Any

    def _cost_result(
        self,
        *,
        baseline: ReplayOutcome,
        candidate: ReplayOutcome,
        reason: str,
        cost_degradation: float | None = None,
        tokens_degradation: float | None = None,
        metric_degradation: float | None = None,
        escalated: bool = False,
        cost_checked: bool = True,
    ) -> tuple[ValidationResult, float | None, float | None]:
        """构造成本闸结果，**同时带上能力读数**。

        两闸必须各自可读：成本闸拦下提案时，``degradation``（能力退化）
        仍要如实给出（通常是 0 或负值）——否则事后审计只看得到"被拒"，
        分不清是"能力变差"还是"能力没变但变贵了"。

        返回 ``(判定, cost 退化, tokens 退化)``，与 ``_check_cost`` 的契约
        一致（后者把本函数的返回值原样透出）。
        """
        return ValidationResult(
            ok=False,
            reason=reason,
            baseline_metric=baseline.metric,
            candidate_metric=candidate.metric,
            degradation=metric_degradation,
            escalated=escalated,
            baseline_cost=baseline.cost,
            candidate_cost=candidate.cost,
            cost_degradation=cost_degradation,
            baseline_tokens=baseline.tokens,
            candidate_tokens=candidate.tokens,
            tokens_degradation=tokens_degradation,
            cost_checked=cost_checked,
        ), cost_degradation, tokens_degradation

    def _check_cost(
        self,
        baseline: ReplayOutcome,
        candidate: ReplayOutcome,
        metric_degradation: float,
    ) -> tuple[ValidationResult | None, float | None, float | None]:
        """成本闸。返回 ``(判定, cost 退化, tokens 退化)``。

        判定为 ``None`` = 放行（后两个值回填到通过结果，便于审计读交易方向）。

        **分开算、分开过闸**：
        - 带 budget 的任务 → 归一化 ``cost`` 的均值（∈[0,1]）
        - 无预算的任务 → 绝对 ``tokens`` 的均值（独立维度）

        两侧样本都为空 → 跳过闸并 emit ``genome.cost_gate``；有样本但有效
        数不足 ``min_cost_samples`` → 降级 escalate（人工确认），不静默放行。
        """
        cost_pair = _sample_pair(baseline.cost, baseline.cost_samples,
                                 candidate.cost, candidate.cost_samples)
        tokens_pair = _sample_pair(baseline.tokens, baseline.tokens_samples,
                                   candidate.tokens, candidate.tokens_samples)

        # 两个维度都没有可用样本 → 不装 0 分，跳过并留痕
        if cost_pair is None and tokens_pair is None:
            self._emit_cost_gate({
                "verdict": "skipped",
                "reason": "no cost samples on either side",
                "baseline_cost": baseline.cost,
                "candidate_cost": candidate.cost,
                "baseline_tokens": baseline.tokens,
                "candidate_tokens": candidate.tokens,
            })
            logger.info("cost gate skipped: no cost samples on either side")
            return None, None, None

        # 有效样本数不足 → escalate（阈值跑在 2 条 run 的均值上等于掷硬币）
        for name, pair in (("cost", cost_pair), ("tokens", tokens_pair)):
            if pair is None:
                continue
            _, base_n, _, cand_n = pair
            if min(base_n, cand_n) < self.min_cost_samples:
                reason = (
                    f"insufficient {name} samples "
                    f"(baseline={base_n}, candidate={cand_n}, "
                    f"required>={self.min_cost_samples}) — escalated"
                )
                self._emit_cost_gate({
                    "verdict": "insufficient_samples",
                    "dimension": name,
                    "baseline_samples": base_n,
                    "candidate_samples": cand_n,
                    "required_samples": self.min_cost_samples,
                })
                return self._cost_result(
                    baseline=baseline,
                    candidate=candidate,
                    reason=reason,
                    tokens_degradation=None,
                    metric_degradation=metric_degradation,
                    escalated=True,
                    cost_checked=False,
                )

        # 归一化 cost 维度：cost 越小越贵（1=省，0=超预算）。退化 = 降幅。
        # ⚠ 归一化在 0 处饱和：基线已超预算（cost=0）时，候选再怎么涨也是
        # 0，这一维度读不出变化。这是 b2 归一化的已知边界（D3 选型时已接受
        # 「超预算 = 0，与既有 budget_ok 无缝衔接」）。此处**不**用绝对
        # tokens 去补——那正是禁止的混合均值。饱和时 emit 标记，让人看见
        # 这一轮成本维度是瞎的，而不是假装它通过了。
        cost_degradation: float | None = None
        cost_saturated = False
        if cost_pair is not None:
            base_cost, _, cand_cost, _ = cost_pair
            if base_cost > 0:
                cost_degradation = (base_cost - cand_cost) / base_cost
            elif cand_cost <= base_cost:
                cost_saturated = True

        tokens_degradation: float | None = None
        if tokens_pair is not None:
            base_tokens, _, cand_tokens, _ = tokens_pair
            if base_tokens > 0:
                tokens_degradation = (cand_tokens - base_tokens) / base_tokens

        # 硬拒：任一维度退化超阈值（能力涨多少都不抵消）。
        # 单侧使用：只取 "reject"（成本变便宜很多属正常，不升级）。
        for name, deg in (("cost", cost_degradation), ("tokens", tokens_degradation)):
            if deg is not None and _two_sided_verdict(
                deg, self.cost_degradation_threshold,
            ) == "reject":
                reason = (
                    f"{name} degraded {deg:.1%} "
                    f"(threshold {self.cost_degradation_threshold:.0%}) — hard reject"
                )
                self._emit_cost_gate({
                    "verdict": "rejected",
                    "dimension": name,
                    "degradation": round(deg, 6),
                    "threshold": self.cost_degradation_threshold,
                    "metric_degradation": round(metric_degradation, 6),
                })
                return self._cost_result(
                    baseline=baseline,
                    candidate=candidate,
                    reason=reason,
                    cost_degradation=cost_degradation,
                    tokens_degradation=tokens_degradation,
                    metric_degradation=metric_degradation,
                )

        # 能力升但成本明显变贵 → escalate 人工审（复用「暴涨 escalate」先例）
        improved = metric_degradation < 0
        for name, deg in (("cost", cost_degradation), ("tokens", tokens_degradation)):
            if deg is not None and improved and _two_sided_verdict(
                deg, self.cost_trade_escalation_threshold,
            ) == "reject":
                reason = (
                    f"metric improved {(-metric_degradation):.1%} but {name} "
                    f"cost rose {deg:.1%} (trade escalation threshold "
                    f"{self.cost_trade_escalation_threshold:.0%}) — escalated"
                )
                self._emit_cost_gate({
                    "verdict": "escalated",
                    "dimension": name,
                    "degradation": round(deg, 6),
                    "threshold": self.cost_trade_escalation_threshold,
                    "metric_degradation": round(metric_degradation, 6),
                })
                return self._cost_result(
                    baseline=baseline,
                    candidate=candidate,
                    reason=reason,
                    cost_degradation=cost_degradation,
                    tokens_degradation=tokens_degradation,
                    metric_degradation=metric_degradation,
                    escalated=True,
                )

        self._emit_cost_gate({
            "verdict": "passed",
            "cost_degradation": None if cost_degradation is None else round(cost_degradation, 6),
            "tokens_degradation": (
                None if tokens_degradation is None else round(tokens_degradation, 6)
            ),
            "cost_samples": (cost_pair[1] if cost_pair else 0),
            "tokens_samples": (tokens_pair[1] if tokens_pair else 0),
            # b2 归一化在 0 饱和：基线已超预算 → 本维度对进一步变贵失明
            "cost_saturated": cost_saturated,
        })
        return None, cost_degradation, tokens_degradation

    def _emit_cost_gate(self, data: dict[str, Any]) -> None:
        """成本闸事件。发不出去不得影响判定（与 skip monitor 同原则）。"""
        try:
            self.emit("genome.cost_gate", data)
        except Exception:  # noqa: BLE001  genome.cost_gate 事件发射失败只 warning：成本闸结论已算出，事件是旁路
            logger.warning("cost gate emit failed", exc_info=True)

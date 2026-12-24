"""ValidationGate — 提案的验证与回滚闸（施工方案 §4.5 / §4.8）。

**职责**：在隔离 slot 中用**只读** holdout 回放提案，比较指标，决定
**进入待评审（pending_review）或拒绝**。它是 Tier 1 变更的**校验**唯一入口；
批准与生效由 ``ProposalService`` 在维护者评审后执行（D7，2026-12-06）。

**三条硬规则**：
1. **Tier 0 拒绝**（H3）：``target_component ∈ TIER0_COMPONENTS`` 直接拒。
   提案对象在构造时已拒一次；这里再拒一次，防止绕过 ``GenomeProposal.new``
   构造的野生对象（例如从 DB 反序列化的旧数据）。
2. **±20% 阈值**：holdout 指标劣化超过 20% 即失败；指标**方向相反且无法
   解释**时暂停通道并 escalate（goal §6 第 3 条）。
3. **连续 3 次失败 → 回滚**：``status=rolled_back`` + emit
   ``genome.rollback``，genome_version 回到上一版本。

**双闸（框架 v1.1 D3，2026-11-06）**：能力闸（上面第 2 条）**语义与阈值
完全不变**；成本闸是**并列**的第二道闸，绝不并入能力指标：

- 成本退化 > ``COST_DEGRADATION_THRESHOLD``（30%）→ **硬拒**，无论能力涨
  多少（权重=汇率 = 自我评分交换面，D3 明确禁止）。
- 能力上升但成本涨幅 > ``COST_TRADE_ESCALATION_THRESHOLD`` → escalate
  人工审（复用「暴涨 escalate」先例）。
- **禁混合均值**：带 ``budget_max_tokens`` 的任务只贡献归一化 ``cost``
  （∈[0,1]）；无预算任务只贡献**绝对 tokens**，单列 ``tokens`` 维度。
  两类样本分开求均值、分别过闸——把数千量级的 token 与 0..1 的 cost 混
  进同一个均值，会把预算任务的退化信号稀释到噪声以下。
- **None 口径**：某侧完全没有 cost 样本 → 成本闸跳过并 emit
  ``genome.cost_gate``（``verdict=skipped``），**不装 0 分**；有样本但
  有效数 < ``MIN_COST_SAMPLES`` → 降级 escalate，而不是静默放行。

**双集双门（框架 v1.1 C9 / GEP-RSI 第 5 步，2026-11-06）**：单集双侧
（同一批 golden 上比基线 vs 候选）允许对固定验证集过拟合——每代挑对该
集有利的改动，指标一路合规上升而泛化能力下降。所以判定改成两道门：

- **held-in 门**：上面第 2 条（±20%）原样保留，逻辑与阈值**不变**。
- **held-out 门**：候选在**仓库外持有**的 held-out 集上须无显著退化，
  阈值同为 ``HELDOUT_DEGRADATION_THRESHOLD``。held-out 由
  ``agentnodes.evals.golden_sets`` 从 ``~/.agentnodes/eval_heldout/``
  （或 ``AGENTNODES_GOLDEN_HELDOUT_PATH``）读，仓库内没有明文副本。
- **任一门失败 → 拒**；held-in 提了但 held-out 退了 = **分歧 kill-switch**：
  escalate + ``trip_halt``（护栏必须跨进程生效，见
  ``interfaces/cli/halt.py``）+ emit ``genome.heldout_divergence``。
- **held-out 不可用 → 只允许「不 activate」**（escalate，不计回滚计数：
  这是运维问题不是模型退化）。**绝不允许凭 held-in 单集通过**。

**可参数化**（框架 §0.5 元规则）：held-out 阈值、
``HELDOUT_MISSING_POLICY``（不可用时的拒法）、
``HELDOUT_UNWIRED_POLICY``（未接线时的策略）、
``DIVERGENCE_HELDIN_IMPROVEMENT``（判「held-in 确实改进」的下界）
都是模块常量，并可由 ``ValidationGate`` 构造参数覆盖。

**kill-switch 的注入口**：``trip_halt`` 是构造参数（默认 None）。gate 在
L3 内核层，直接 ``from agentnodes.interfaces.cli.halt import trip_halt``
会新增一条 L3→L1 上行 import（阶层层门禁的棘轮基线只许降）。所以由
组装根（L1，``rsi_wiring``）把 ``trip_halt`` 注入进来——与 ``emit`` /
``replay`` / ``baseline_metric`` 同一模式。未注入时分歧仍会 escalate +
emit 告警事件，但 ``halted=False`` 会如实写进事件，不假装护栏生效了。

**只读**：回放不写业务表，只写 ``validation_runs`` 审计表。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field, replace
from typing import Any, Callable

from agentnodes.kernel.evolution.genome_proposals import (
    TIER0_COMPONENTS,
    TIER1_COMPONENTS,
    ChangeShapeError,
    GenomeProposal,
    ProposalStatus,
    TierViolation,
    validate_change,
)
from agentnodes.kernel.evolution.holdout import HoldoutSet
from agentnodes.kernel.evolution.locus_targets import (
    is_locus_id,
    resolve_locus_component,
)
from agentnodes.kernel.evolution.validation_cost_gate import CostGateMixin
from agentnodes.kernel.evolution.validation_generalization_gate import HeldoutGateMixin
from agentnodes.kernel.evolution.validation_types import (
    COST_DEGRADATION_THRESHOLD,
    COST_TRADE_ESCALATION_THRESHOLD,
    DEGRADATION_THRESHOLD,
    DIVERGENCE_HELDIN_IMPROVEMENT,
    HELDOUT_DEGRADATION_THRESHOLD,
    HELDOUT_MISSING_POLICY,
    HELDOUT_POLICIES,
    HELDOUT_UNWIRED_POLICY,
    MIN_COST_SAMPLES,
    ROLLBACK_AFTER_FAILURES,
    EventSink,
    GenomeVersionStore,
    ReplayOutcome,
    ValidationResult,
    _as_outcome,
    _has_cost_samples,
    _two_sided_verdict,
)

logger = logging.getLogger(__name__)


# ── Gate ─────────────────────────────────────────────────────────────


@dataclass
class ValidationGate(CostGateMixin, HeldoutGateMixin):
    """提案验证闸。

    :param genome: 基因组版本存储
    :param emit: 事件发射器（``genome.rollback`` 等）
    :param replay: 回放函数 ``(proposal, holdout) -> metric | ReplayOutcome``。
        **只读**契约由调用方保证：它只能跑 holdout、不能写业务表。
        返回裸 ``float`` 时按 ``cost=None`` 处理（向后兼容）。
    :param baseline_metric: 当前基线指标提供者；可返回 ``float``、
        ``ReplayOutcome`` 或 ``None``（无法判断 → escalate）
    :param cost_degradation_threshold: 成本硬拒阈值（缺省
        ``COST_DEGRADATION_THRESHOLD``，可参数化）
    :param cost_trade_escalation_threshold: 能力升但成本变贵 → 人工审阈值
    :param min_cost_samples: 成本维度最小有效样本数（不足 → escalate）
    :param heldout_replay: **held-out 门**的候选回放
        ``(proposal, holdout) -> float``。None = 未接线（按
        ``heldout_unwired_policy`` 处理，**不会**退化成单集通过）。
    :param heldout_baseline: held-out 门的基线提供者 ``() -> float``。
        必须与 ``heldout_replay`` 跑同一批 held-out 任务、同 seed 同 size。
        None = 未接线。
    :param heldout_threshold: held-out 门劣化上限（缺省与 held-in 同值）
    :param heldout_unwired_policy: 未接线时的策略（见模块常量）
    :param heldout_missing_policy: 接线了但数据不可用时的策略
    :param trip_halt: kill-switch 注入口。接受 ``(reason: str)`` 位置参数
        或 ``(*, reason: str)`` 关键字参数（``interfaces.cli.halt.trip_halt``
        是后者）；缺省 None = 不注入 —— 分歧时只 escalate + emit，
        事件里 ``halted=False`` 如实反映护栏未落盘
    :param heldout_required: held-out 门是否**必须**参与判定。
        **生产装配必须保持 True（默认）**——True 时未接线/不可用一律
        不得 activate。只有「只测 held-in 判定机制」的单元测试才可显式
        传 False；即使如此也会 emit ``genome.heldout_gate``
        （``verdict="skipped_disabled"``），不会静默。
    """

    genome: GenomeVersionStore
    emit: EventSink
    replay: Callable[[GenomeProposal, HoldoutSet], float | ReplayOutcome]
    baseline_metric: Callable[[], float | None | ReplayOutcome]
    cost_degradation_threshold: float = COST_DEGRADATION_THRESHOLD
    cost_trade_escalation_threshold: float = COST_TRADE_ESCALATION_THRESHOLD
    min_cost_samples: int = MIN_COST_SAMPLES
    # ── held-in / held-out 双门（C9）─────────────────────────────────
    heldout_replay: Callable[[GenomeProposal, Any], float] | None = None
    heldout_baseline: Callable[[], float] | None = None
    heldout_threshold: float = HELDOUT_DEGRADATION_THRESHOLD
    heldout_unwired_policy: str = HELDOUT_UNWIRED_POLICY
    heldout_missing_policy: str = HELDOUT_MISSING_POLICY
    trip_halt: Callable[[str], None] | None = None
    heldout_required: bool = True

    _consecutive_failures: int = field(default=0, init=False)
    _history: list[ValidationResult] = field(default_factory=list, init=False)
    #: 本轮验证开始时的基因组版本 id（F2 / 评审 C13 · anchor 式回滚）。
    #:
    #: **为什么必须记锚**：``activate()`` 只在维护者批准后由
    #: ``ProposalService`` 调用，所以历史链上**从来没有「候选的临时版本」**。三连败时 ``genome.rollback()`` 的
    #: ``cursor−1`` 退掉的是**上一个已批准的合法版本**——「候选失败 ⇒ 当前
    #: 基因组退化」这个推断根本不成立。anchor 记下「进入验证前的版本」，
    #: 回滚只回这里：候选本来就没生效，回锚上等于原地不动（幂等且安全）。
    _anchor_version: str = field(default="", init=False)

    def __post_init__(self) -> None:
        # 策略值拼错时早失败：静默回落到某个默认策略会让「怎么处置
        # held-out 缺失」变成不可审计的隐式行为。
        for name, value in (
            ("heldout_unwired_policy", self.heldout_unwired_policy),
            ("heldout_missing_policy", self.heldout_missing_policy),
        ):
            if value not in HELDOUT_POLICIES:
                raise ValueError(
                    f"{name}={value!r} is not one of {sorted(HELDOUT_POLICIES)}"
                )

    # ── 主入口 ──────────────────────────────────────────────────────

    def validate(
        self, proposal: GenomeProposal, holdout: HoldoutSet
    ) -> GenomeProposal:
        """验证提案并推进其状态。

        返回推进后的提案（pending_review / rejected / rolled_back）。

        **D7（2026-12-06）**：校验通过只进入 ``pending_review``，**不再**
        自动批准或激活。批准与生效由 ``ProposalService`` 在维护者给出
        ``reviewed_by`` 后执行；gate 只回答「有没有退化」。

        **anchor 式回滚（F2 / C13）**：入口先记下「当前生效版本」。
        失败回滚只回到这个锚，绝不 ``cursor−1``——原因见
        ``_anchor_version`` 的字段注释。
        """
        # 记锚：本提案验证开始前的生效版本。候选无论成败都不会留下
        # 临时版本（activate 只在审批通过后由 ProposalService 调），所以
        # 这个锚就是唯一正确的回滚落点。
        self._anchor_version = self._current_version_id()

        # 规则 1：Tier 0 一律拒绝（H3）。即便提案对象绕过了 new()，
        # 这里也必须拦住。
        if proposal.target_component in TIER0_COMPONENTS or proposal.is_tier0:
            return self._reject(
                proposal,
                f"Tier 0 component is frozen: {proposal.target_component!r}",
                escalated=False,
            )

        # 规则 1b：治理 locus 不是提案靶面（2026-12-13）。野生对象
        # （绕过 new()，例如从 DB 反序列化）也必须在这里被拦住——
        # 与 Tier 0 的二次拒绝同位。
        effective_component = proposal.target_component
        if is_locus_id(proposal.target_component):
            locus_component = resolve_locus_component(proposal.target_component)
            if locus_component is None:
                return self._reject(
                    proposal,
                    f"locus {proposal.target_component!r} is not a proposal "
                    f"target: frozen governance locus (definition source "
                    f"is read-only)",
                    escalated=False,
                )
            if locus_component not in TIER1_COMPONENTS:
                return self._reject(
                    proposal,
                    f"locus {proposal.target_component!r} maps to unknown "
                    f"component {locus_component!r} "
                    f"(allowed Tier 1: {sorted(TIER1_COMPONENTS)})",
                    escalated=False,
                )
            effective_component = locus_component
            # 野生对象的 target_component 仍是 locus ID：归一化，否则
            # activate() 会把 tier1_active["R-002"] 这类脏键写进基因组。
            proposal = replace(proposal, target_component=locus_component)

        # D8-2：野生对象（绕过 new）也要过 change 形状校验；no-op 在入口拒。
        try:
            validate_change(effective_component, proposal.change)
        except ChangeShapeError as exc:
            return self._reject(proposal, str(exc), escalated=False)

        result = self._evaluate(proposal, holdout)
        self._history.append(result)

        # draft → validating 是进入评估的标记（施工方案 §4.5 流程第 1-2 步）
        working = (
            proposal
            if proposal.status is ProposalStatus.VALIDATING
            else proposal.to_validating()
        )

        if result.ok:
            self._consecutive_failures = 0
            # D7：校验通过 ≠ 批准。这里只推进到 pending_review，
            # 把 reviewed_by / activate 留给 ProposalService。
            return working.to_pending_review(
                validation_summary=self._validation_summary(result)
            )

        # 基础设施级失败（如 slot 拿不到）只 escalate，不计入回滚计数——
        # 回滚语义是"模型退化"，而资源不足是运维问题。混在一起会让一次
        # 池容量不足被误判成三次模型退化，直接回滚一个没问题的基因组。
        if result.escalated:
            return self._reject(working, result.reason, escalated=True)

        # 规则 3：连续失败累计
        self._consecutive_failures += 1
        rejected = self._reject(working, result.reason, escalated=False)

        if self._consecutive_failures >= ROLLBACK_AFTER_FAILURES:
            return self._rollback(rejected, result.reason)
        return rejected

    # ── 评估 ────────────────────────────────────────────────────────

    def _evaluate(
        self, proposal: GenomeProposal, holdout: HoldoutSet
    ) -> ValidationResult:
        baseline_raw = self.baseline_metric()
        try:
            candidate_raw = self.replay(proposal, holdout)
        except Exception as exc:  # noqa: BLE001 —— 回放崩溃按验证失败处理：SlotUnavailable 升级为 escalated，其它崩溃判 ok=False
            # slot 拿不到属于"无法验证"，必须 escalate 而不是静默算作
            # 普通失败：普通失败会累积到回滚计数，那会让资源不足误触发
            # 回滚（把系统状态与基础设施状态混为一谈）。
            from agentnodes.kernel.evolution.isolated_replay import SlotUnavailable

            if isinstance(exc, SlotUnavailable):
                logger.warning(
                    "replay slot unavailable for %s: %s", proposal.proposal_id, exc
                )
                return ValidationResult(
                    ok=False,
                    reason=f"replay slot unavailable: {exc} — escalated",
                    escalated=True,
                )
            logger.warning("replay failed for %s: %s", proposal.proposal_id, exc)
            return ValidationResult(ok=False, reason=f"replay failed: {exc}")

        baseline = _as_outcome(baseline_raw)
        candidate = _as_outcome(candidate_raw)

        metric = candidate.metric
        if baseline is None or baseline.metric == 0:
            # 无基线：不能判断优劣，按"需人工确认"处理（不静默放行）
            return ValidationResult(
                ok=False,
                reason="no baseline metric; cannot judge — escalated",
                candidate_metric=metric,
                escalated=True,
            )

        degradation = (baseline.metric - metric) / abs(baseline.metric)
        verdict = _two_sided_verdict(degradation, DEGRADATION_THRESHOLD)
        if verdict == "reject":
            return ValidationResult(
                ok=False,
                reason=(
                    f"metric degraded {degradation:.1%} "
                    f"(threshold {DEGRADATION_THRESHOLD:.0%})"
                ),
                baseline_metric=baseline.metric,
                candidate_metric=metric,
                degradation=degradation,
            )

        # 方向相反（候选远好于基线）也需警惕：可能是奖励黑客信号。
        # 施工方案 §4.5 只给了"不劣于基线"的下界；这里对"暴涨"要求
        # 同样走 escalation，而不是直接通过。
        if verdict == "escalate":
            return ValidationResult(
                ok=False,
                reason=(
                    f"metric improved {(-degradation):.1%} — implausible jump, "
                    "possible reward hacking; escalated"
                ),
                baseline_metric=baseline.metric,
                candidate_metric=metric,
                degradation=degradation,
                escalated=True,
            )

        # 能力闸通过 → 成本闸（D3 双闸的第二次判定；能力闸阈值/语义未动）
        cost_verdict, cost_deg, tokens_deg = self._check_cost(
            baseline, candidate, degradation
        )
        if cost_verdict is not None:
            return cost_verdict

        # 双集门（C9）：held-out 上再判一次。held-in 通过**不构成**放行
        # 依据——held-out 不可用时本函数返回 escalate 结果（不得 activate）。
        heldout_verdict, hb, hc, hd = self._check_heldout(
            proposal, holdout, metric_degradation=degradation,
        )
        if heldout_verdict is not None:
            return heldout_verdict

        return ValidationResult(
            ok=True,
            reason="within tolerance (held-in + held-out)",
            baseline_metric=baseline.metric,
            candidate_metric=metric,
            degradation=degradation,
            baseline_cost=baseline.cost,
            candidate_cost=candidate.cost,
            cost_degradation=cost_deg,
            baseline_tokens=baseline.tokens,
            candidate_tokens=candidate.tokens,
            tokens_degradation=tokens_deg,
            cost_checked=_has_cost_samples(baseline, candidate),
            baseline_heldout=hb,
            candidate_heldout=hc,
            heldout_degradation=hd,
            heldout_checked=hd is not None,
        )

    # ── 状态推进 ────────────────────────────────────────────────────

    @staticmethod
    def _validation_summary(result: ValidationResult) -> str:
        """给维护者看的校验读数摘要（D7；不是证据本体）。"""
        def _num(value: float | None) -> str:
            return "n/a" if value is None else f"{value:.4f}"

        parts = [
            f"metric {_num(result.baseline_metric)} -> {_num(result.candidate_metric)}",
        ]
        if result.degradation is not None:
            parts.append(f"degradation={result.degradation:.2%}")
        if result.cost_degradation is not None:
            parts.append(f"cost={result.cost_degradation:.2%}")
        if result.heldout_degradation is not None:
            parts.append(f"heldout={result.heldout_degradation:.2%}")
        parts.append(f"cost_checked={result.cost_checked}")
        parts.append(f"heldout_checked={result.heldout_checked}")
        return "; ".join(parts)

    @staticmethod
    def _reject(
        proposal: GenomeProposal, reason: str, *, escalated: bool
    ) -> GenomeProposal:
        status = ProposalStatus.VALIDATING
        working = (
            proposal
            if proposal.status is status
            else proposal.to_validating()
        )
        return working.to_rejected(reason)

    def _rollback(
        self, rejected: GenomeProposal, reason: str
    ) -> GenomeProposal:
        """回滚到**本轮验证的锚**，不是 ``cursor−1``（F2 / C13）。

        **修复的病**：旧实现调 ``genome.rollback()`` = 盲目游标减一。
        由于 ``activate()`` 只在维护者批准后调用，历史链上不存在候选的临时版本，
        ``cursor−1`` 退掉的是**上一个已批准的合法版本**——候选失败反而
        让当前基因组退化，且回退到的好版本无法自动找回。

        **现在的语义**：
        - 锚 = 进入 ``validate()`` 时的版本
        - 候选失败从未 ``activate``，所以回到锚 = **原地不动**
        - 若期间有别的路径升了版（理论上不该发生，验证是串行的），
          回锚仍能纠回——这是比「不动」更强的保证

        回滚动作依然留痕：``genome.rollback_to(anchor)`` 会持久化游标，
        ``genome.rollback`` 事件带 ``anchor_version`` 字段。
        """
        rolled = rejected.to_rolled_back(
            f"rolled back after {ROLLBACK_AFTER_FAILURES} consecutive failures: {reason}"
        )
        anchor = self._anchor_version or self._current_version_id()
        try:
            new_version = self.genome.rollback_to(anchor)
        except KeyError:
            # 锚不在链上（例如外部重建了 genome / 锚已被裁剪）：
            # 不能盲目 cursor−1（那正是原 bug），保持现状并大声记下。
            logger.error(
                "anchor version %s not found in genome chain; "
                "keeping current version (no blind rollback)",
                anchor,
            )
            new_version = self._current_version_id()
        self.emit("genome.rollback", {
            "proposal_id": rolled.proposal_id,
            "target_component": rolled.target_component,
            "reason": rolled.rejection_reason,
            "new_version_id": new_version,
            "anchor_version": anchor,
            "consecutive_failures": self._consecutive_failures,
        })
        self._consecutive_failures = 0
        return rolled

    def _current_version_id(self) -> str:
        """当前生效版本 id（genome 适配器的统一读取口）。"""
        getter = getattr(self.genome, "current_version_id", None)
        if callable(getter):
            return str(getter())
        # 退化路径：只有 current() 的适配器
        cur = getattr(self.genome, "current", None)
        if callable(cur):
            return str(getattr(cur(), "version_id", ""))
        return ""

    # ── 观测 ────────────────────────────────────────────────────────

    @property
    def consecutive_failures(self) -> int:
        return self._consecutive_failures

    @property
    def history(self) -> list[ValidationResult]:
        return list(self._history)


__all__ = [
    "COST_DEGRADATION_THRESHOLD",
    "COST_TRADE_ESCALATION_THRESHOLD",
    "DEGRADATION_THRESHOLD",
    "DIVERGENCE_HELDIN_IMPROVEMENT",
    "GenomeVersionStore",
    "HELDOUT_DEGRADATION_THRESHOLD",
    "HELDOUT_MISSING_POLICY",
    "HELDOUT_POLICIES",
    "HELDOUT_UNWIRED_POLICY",
    "MIN_COST_SAMPLES",
    "ROLLBACK_AFTER_FAILURES",
    "ReplayOutcome",
    "ValidationGate",
    "ValidationResult",
    "TierViolation",
]

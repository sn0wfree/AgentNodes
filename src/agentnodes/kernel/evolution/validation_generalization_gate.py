"""ValidationGate held-out（泛化）双集门 + 分歧 kill-switch——从 validation_gate.py 按检查器拆出。

文件名用 generalization 而非 heldout：tests/test_package_data_assets.py 按文件名
禁止 held-out 标记进包（防明文数据泄漏），模块本身只是检查逻辑。

检查 held-out 是否接线/可用，按 ±20% 判定；held-in 确升 + held-out 退化 =
分歧 kill-switch（escalate + trip_halt + 独立告警事件）。规则与顺序未动。
"""
from __future__ import annotations

import logging
from typing import Any

from agentnodes.kernel.evolution.genome_proposals import GenomeProposal
from agentnodes.kernel.evolution.holdout import HoldoutSet
from agentnodes.kernel.evolution.validation_types import (
    DIVERGENCE_HELDIN_IMPROVEMENT,
    ValidationResult,
    _min_heldout_tasks,
    _two_sided_verdict,
)

logger = logging.getLogger(__name__)


class HeldoutGateMixin:
    """Host surface：由 ValidationGate 提供。"""

    heldout_replay: Any
    heldout_baseline: Any
    heldout_threshold: float
    heldout_unwired_policy: str
    heldout_missing_policy: str
    trip_halt: Any
    heldout_required: bool
    emit: Any

    def _heldout_unavailable(
        self, reason: str, *, policy: str, kind: str
    ) -> tuple[ValidationResult, float | None, float | None, float | None]:
        """held-out 不可用的统一结果：**一律 ok=False**（不得 activate）。

        ``policy="reject_escalate"`` → ``escalated=True``（不计回滚计数：
        数据不在是运维问题）；``"reject"`` → 计入连续失败（更严的部署选择）。

        emit ``genome.heldout_gate``（``verdict="unavailable"``）——这是
        「held-out 闸被跳过」的唯一可见通道；静默降级成单集正是评审
        列为 NO-GO 的形态。
        """
        escalated = policy != "reject"
        self._emit_heldout_gate({
            "verdict": "unavailable",
            "kind": kind,                     # "unwired" | "missing"
            "policy": policy,
            "reason": reason,
            "min_tasks": _min_heldout_tasks(),
        })
        logger.warning("held-out gate unavailable (%s): %s", kind, reason)
        return (
            ValidationResult(
                ok=False,
                reason=f"held-out unavailable ({kind}): {reason} — not activated",
                escalated=escalated,
                heldout_checked=False,
            ),
            None, None, None,
        )

    def _check_heldout(
        self,
        proposal: GenomeProposal,
        holdout: HoldoutSet,
        *,
        metric_degradation: float,
    ) -> tuple[ValidationResult | None, float | None, float | None, float | None]:
        """held-out 门。返回 ``(判定, 基线分, 候选分, 退化率)``。

        判定为 ``None`` = 放行（后三个值回填到通过结果，供审计）。

        **顺序**：先查接线（两个 callable 是否都在），再跑评测。
        评测异常分两类：
        - ``HeldoutUnavailable``（文件缺失/空/条数不足）→ 走
          ``heldout_missing_policy``；
        - 其它异常（LLM 挂了）→ escalate，不冒充「候选变差」。

        **分歧 kill-switch**：held-in 退化率 < ``-DIVERGENCE_HELDIN_IMPROVEMENT``
        （确实改进）且 held-out 退化率 > 阈值 → escalate + ``trip_halt``
        + emit ``genome.heldout_divergence``。这是「过拟合到验证集」的
        结构性特征：模型把 held-in 刷上去了，泛化却退了。
        """
        if self.heldout_replay is None or self.heldout_baseline is None:
            if not self.heldout_required:
                # 显式关闭（只测 held-in 判定机制）。**仍然留痕**：静默
                # 退化到单集正是评审 NO-GO 的形态，哪怕是测试。
                self._emit_heldout_gate({
                    "verdict": "skipped_disabled",
                    "kind": "unwired",
                    "reason": "heldout_required=False (held-in only mode)",
                })
                logger.warning(
                    "held-out gate disabled (heldout_required=False): "
                    "held-in only judgement for %s", proposal.proposal_id,
                )
                return None, None, None, None
            return self._heldout_unavailable(
                "held-out gate not wired (heldout_replay/heldout_baseline "
                "are None)",
                policy=self.heldout_unwired_policy,
                kind="unwired",
            )

        # 延迟导入：validation_gate 是 L3，golden_sets 也是 L3（evals 归 L3），
        # 但顶层 import 会把「评测实现」绑进闸的模块图；延迟导入让只跑
        # held-in 的老调用方（测试替身 / 降级路径）不必拉起 evals 依赖链。
        from agentnodes.evals.golden_sets import HeldoutUnavailable

        try:
            heldout_baseline = float(self.heldout_baseline())
            heldout_candidate = float(self.heldout_replay(proposal, holdout))
        except HeldoutUnavailable as exc:
            return self._heldout_unavailable(
                str(exc), policy=self.heldout_missing_policy, kind="missing",
            )
        except Exception as exc:  # noqa: BLE001 —— heldout 回放失败判 unavailable 并发事件：基础设施故障不等于候选变差
            self._emit_heldout_gate({
                "verdict": "unavailable",
                "kind": "error",
                "policy": self.heldout_missing_policy,
                "reason": f"{type(exc).__name__}: {exc}",
            })
            logger.warning("held-out eval failed: %s", exc, exc_info=True)
            return (
                ValidationResult(
                    ok=False,
                    reason=f"held-out eval failed: {exc} — escalated",
                    escalated=True,
                    heldout_checked=False,
                ),
                None, None, None,
            )

        if heldout_baseline == 0:
            # 基线 0 分：任何候选都"无穷好"或"无法比"。不能判定。
            self._emit_heldout_gate({
                "verdict": "unavailable",
                "kind": "zero_baseline",
                "policy": self.heldout_missing_policy,
                "reason": "held-out baseline metric is 0",
            })
            return (
                ValidationResult(
                    ok=False,
                    reason=(
                        "held-out baseline metric is 0; cannot judge — "
                        "not activated"
                    ),
                    baseline_heldout=heldout_baseline,
                    candidate_heldout=heldout_candidate,
                    escalated=True,
                    heldout_checked=False,
                ),
                heldout_baseline, heldout_candidate, None,
            )

        degradation = (
            heldout_baseline - heldout_candidate
        ) / abs(heldout_baseline)
        verdict = _two_sided_verdict(degradation, self.heldout_threshold)

        # 门 1：held-out 显著退化 → 拒（与 held-in 同阈值）
        if verdict == "reject":
            # 分歧 kill-switch：held-in 确实改进 + held-out 退化
            improving = metric_degradation < -DIVERGENCE_HELDIN_IMPROVEMENT
            if improving:
                return (
                    self._divergence_result(
                        proposal,
                        reason=(
                            f"held-in improved {(-metric_degradation):.1%} but "
                            f"held-out degraded {degradation:.1%} "
                            f"(threshold {self.heldout_threshold:.0%}) — "
                            "overfitting signal, halting"
                        ),
                        metric_degradation=metric_degradation,
                        heldout_degradation=degradation,
                        baseline_heldout=heldout_baseline,
                        candidate_heldout=heldout_candidate,
                    ),
                    heldout_baseline, heldout_candidate, degradation,
                )
            self._emit_heldout_gate({
                "verdict": "rejected",
                "degradation": round(degradation, 6),
                "threshold": self.heldout_threshold,
                "baseline": round(heldout_baseline, 6),
                "candidate": round(heldout_candidate, 6),
                "heldin_degradation": round(metric_degradation, 6),
            })
            return (
                ValidationResult(
                    ok=False,
                    reason=(
                        f"held-out degraded {degradation:.1%} "
                        f"(threshold {self.heldout_threshold:.0%}) — not activated"
                    ),
                    degradation=metric_degradation,
                    baseline_heldout=heldout_baseline,
                    candidate_heldout=heldout_candidate,
                    heldout_degradation=degradation,
                    heldout_checked=True,
                ),
                heldout_baseline, heldout_candidate, degradation,
            )

        # 与 held-in 一致：held-out 上"暴涨"同样可疑（奖励黑客信号）。
        if verdict == "escalate":
            self._emit_heldout_gate({
                "verdict": "escalated",
                "kind": "implausible_jump",
                "degradation": round(degradation, 6),
                "threshold": self.heldout_threshold,
                "baseline": round(heldout_baseline, 6),
                "candidate": round(heldout_candidate, 6),
            })
            return (
                ValidationResult(
                    ok=False,
                    reason=(
                        f"held-out improved {(-degradation):.1%} — implausible "
                        "jump, possible reward hacking; escalated"
                    ),
                    degradation=metric_degradation,
                    baseline_heldout=heldout_baseline,
                    candidate_heldout=heldout_candidate,
                    heldout_degradation=degradation,
                    heldout_checked=True,
                    escalated=True,
                ),
                heldout_baseline, heldout_candidate, degradation,
            )

        self._emit_heldout_gate({
            "verdict": "passed",
            "degradation": round(degradation, 6),
            "threshold": self.heldout_threshold,
            "baseline": round(heldout_baseline, 6),
            "candidate": round(heldout_candidate, 6),
            "heldin_degradation": round(metric_degradation, 6),
        })
        return None, heldout_baseline, heldout_candidate, degradation

    def _divergence_result(
        self,
        proposal: GenomeProposal,
        *,
        reason: str,
        metric_degradation: float,
        heldout_degradation: float,
        baseline_heldout: float,
        candidate_heldout: float,
    ) -> ValidationResult:
        """分歧 kill-switch：escalate + trip_halt + 独立告警事件。

        ``trip_halt`` 未注入（None）时**不假装成功**：事件里
        ``halted=False`` + ``halt_error`` 说明原因，escalate 仍然发生
        ——护栏降级必须可见（评审「D4 护栏失效」的同一原则）。
        """
        halted = False
        halt_error = ""
        if self.trip_halt is None:
            halt_error = "trip_halt not injected (assembly root must pass it)"
            logger.warning("held-out divergence: %s", halt_error)
        else:
            reason_text = (
                f"held-out divergence on {proposal.proposal_id}: "
                f"held-in improved {(-metric_degradation):.1%} but "
                f"held-out degraded {heldout_degradation:.1%}"
            )
            try:
                # ``halt.trip_halt`` 的签名是 ``( *, reason )``——关键字限定。
                # 先按关键字调（与生产实现一致），失败再退回位置参数（兼容
                # 更宽松的注入实现）。两条都失败才算护栏不可用。
                try:
                    self.trip_halt(reason=reason_text)
                except TypeError:
                    self.trip_halt(reason_text)
                halted = True
            except Exception as exc:  # noqa: BLE001 —— halt 调用失败也记录分歧并返回：停不下来也不能把分歧吞掉
                halt_error = f"{type(exc).__name__}: {exc}"
                logger.warning("trip_halt failed: %s", exc, exc_info=True)

        self._emit_heldout_gate({
            "verdict": "divergence",
            "degradation": round(heldout_degradation, 6),
            "threshold": self.heldout_threshold,
            "heldin_degradation": round(metric_degradation, 6),
            "baseline": round(baseline_heldout, 6),
            "candidate": round(candidate_heldout, 6),
        })
        self._emit_divergence({
            "proposal_id": proposal.proposal_id,
            "target_component": proposal.target_component,
            "heldin_degradation": round(metric_degradation, 6),
            "heldout_degradation": round(heldout_degradation, 6),
            "heldout_threshold": self.heldout_threshold,
            "halted": halted,
            "halt_error": halt_error,
            "reason": reason,
        })
        return ValidationResult(
            ok=False,
            reason=reason,
            degradation=metric_degradation,
            baseline_heldout=baseline_heldout,
            candidate_heldout=candidate_heldout,
            heldout_degradation=heldout_degradation,
            heldout_checked=True,
            heldout_divergence=True,
            escalated=True,
        )

    def _emit_heldout_gate(self, data: dict[str, Any]) -> None:
        """held-out 门事件。发不出去不得影响判定。"""
        try:
            self.emit("genome.heldout_gate", data)
        except Exception:  # noqa: BLE001  genome.heldout_gate 事件发射失败只 warning：判定已出，事件是旁路
            logger.warning("held-out gate emit failed", exc_info=True)

    def _emit_divergence(self, data: dict[str, Any]) -> None:
        """分歧告警事件。与 ``genome.heldout_gate`` 分开：这条是**事故**，
        监控按这个 kind 直接告警；门事件是常规审计流水。"""
        try:
            self.emit("genome.heldout_divergence", data)
        except Exception:  # noqa: BLE001  heldout_divergence 事件发射失败只 warning：分歧已记录，事件是旁路
            logger.warning("held-out divergence emit failed", exc_info=True)

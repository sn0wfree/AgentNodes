"""ValidationGate 的共享类型、常量与判定原语（从 validation_gate.py 拆出）。

只放无状态的东西：阈值常量、ReplayOutcome / ValidationResult、
GenomeVersionStore / EventSink 协议、以及 cost / held-out 两闸共用的
纯函数（_two_sided_verdict 等）。gate 本体与两个检查器 mixin 都只依赖本模块，
避免 validation_gate ↔ mixin 的循环导入。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol

#: 指标劣化容忍阈值（施工方案 §4.5 第 3 步）。
DEGRADATION_THRESHOLD = 0.20

#: 成本退化硬拒阈值（D3，v1.1）。平均成本劣化超过它直接拒——能力涨多少
#: 都不能抵消。**可参数化**（§0.5 元规则）：模块常量只是缺省值，
#: ``ValidationGate.cost_degradation_threshold`` 构造参数可覆盖，装配根
#: （L1）可按环境调，内核侧不用改。
COST_DEGRADATION_THRESHOLD = 0.30

#: 「能力升但成本明显变贵」的人工审阈值。落在 30% 硬拒线以内、但超过这
#: 条线时，提案不再自动通过：这是治理层要看的交易（D3「能力升但成本暴涨
#: 超上限 → escalate」）。同样可参数化。
COST_TRADE_ESCALATION_THRESHOLD = 0.15

#: 成本维度参与判定所需的最小有效样本数。budget_max 实测只覆盖 7/70
#: 任务、seed=0 抽样仅 2 条——在 2 条 run 的均值上跑 30% 阈值等于掷硬币。
#: 不足此数 → 成本闸降级 escalate（人工确认），不静默放行、也不装 0 分。
MIN_COST_SAMPLES = 3

#: 连续失败多少次触发回滚（施工方案 §4.8）。
ROLLBACK_AFTER_FAILURES = 3

# ── held-in / held-out 双门常量（C9；可参数化，见模块 docstring）──────

#: held-out 门允许的劣化上限。与 held-in 同为 ±20%：两侧口径必须一致，
#: 否则「同一退化在两道门上结论不同」会成为新的解释漏洞。
HELDOUT_DEGRADATION_THRESHOLD = DEGRADATION_THRESHOLD

#: held-in **确实改进**的判据（退化率低于 -此值 = 提升超过此值）。
#: 分歧 kill-switch 只在「held-in 真的变好了」时才触发：held-in 也没变好
#: 而 held-out 退化，那是普通失败，按连续失败计数处理即可，不该停机。
DIVERGENCE_HELDIN_IMPROVEMENT = 0.0

#: held-out 不可用（文件缺失 / 空 / 条数不足）时的策略。
#: 只有两种合法值：
#:
#: - ``"reject_escalate"``（默认）：拒 + escalate，不计回滚计数。
#:   语义是「无法验证 → 不得激活」，把决策交给人。
#: - ``"reject"``：拒，按普通失败计入连续失败计数（更严）。
#:
#: **没有 "allow" / "skip"**：held-out 缺失时放行等于退回单集双侧，正是
#: 评审列为 NO-GO 的那个缺口。要放开这条必须改代码并重新评审。
HELDOUT_MISSING_POLICY = "reject_escalate"

#: gate **未接线 held-out**（没注入 ``heldout_replay`` / ``heldout_baseline``）
#: 时的策略。语义与 ``HELDOUT_MISSING_POLICY`` 相同，但前者是"文件不在"，
#: 这里是"装配没接"——分开表达，运维才知道该修路径还是修接线。
HELDOUT_UNWIRED_POLICY = "reject_escalate"

#: 允许的 held-out 策略取值（构造参数校验用）。
HELDOUT_POLICIES: frozenset[str] = frozenset({"reject_escalate", "reject"})


# ── 结果类型 ─────────────────────────────────────────────────────────


@dataclass(frozen=True)
class ReplayOutcome:
    """回放的多维结果：能力指标 + 并列的成本维度（D3）。

    :param metric: 能力指标（0..1），进能力闸
    :param cost: 归一化 token 成本均值（∈[0,1]，1=很省、0=超预算）；
        只由**带 budget_max_tokens** 的任务贡献
    :param cost_samples: 贡献 ``cost`` 的有效任务数
    :param tokens: 无预算任务的**绝对 tokens 均值**——独立维度，绝不与
        ``cost`` 混入同一均值
    :param tokens_samples: 贡献 ``tokens`` 的有效任务数

    **向后兼容**：``ValidationGate`` 的 replay 仍接受裸 ``float``，按
    ``cost=None`` / ``tokens=None`` 处理；现存测试桩零改动。
    """

    metric: float
    cost: float | None = None
    cost_samples: int = 0
    tokens: float | None = None
    tokens_samples: int = 0


@dataclass(frozen=True)
class ValidationResult:
    ok: bool
    reason: str
    baseline_metric: float | None = None
    candidate_metric: float | None = None
    degradation: float | None = None
    escalated: bool = False
    # ── 成本闸观测（D3）────────────────────────────────────────────
    baseline_cost: float | None = None
    candidate_cost: float | None = None
    cost_degradation: float | None = None
    baseline_tokens: float | None = None
    candidate_tokens: float | None = None
    tokens_degradation: float | None = None
    #: 成本闸是否真正参与判定（False = 无样本/仅跳过）
    cost_checked: bool = False
    # ── held-out 双门观测（C9）─────────────────────────────────────
    #: held-out 侧的基线/候选读数。``None`` = 该侧没有可用样本。
    baseline_heldout: float | None = None
    candidate_heldout: float | None = None
    heldout_degradation: float | None = None
    #: held-out 门是否真正参与判定（False = 未接线 / 不可用）
    heldout_checked: bool = False
    #: 分歧 kill-switch 是否触发（held-in 升 + held-out 退）
    heldout_divergence: bool = False


def _as_outcome(value: Any) -> ReplayOutcome | None:
    """把 replay/baseline 的返回值统一成 ``ReplayOutcome``。

    ``float`` → ``ReplayOutcome(metric=value)``（``cost=None``）——这是
    向后兼容层：现存 ~12 个测试桩直接返回裸 float，零改动。
    """
    if value is None:
        return None
    if isinstance(value, ReplayOutcome):
        return value
    return ReplayOutcome(metric=float(value))


def _sample_pair(
    base_value: float | None,
    base_n: int,
    cand_value: float | None,
    cand_n: int,
) -> tuple[float, int, float, int] | None:
    """两侧都有可用样本才返回 ``(base, base_n, cand, cand_n)``，否则 None。

    任一侧为 ``None`` = 该侧没有可测样本（例如全是无预算任务）。此时
    该维度**不参与对比**——而不是当作 0 参与（装 0 会伪造出 100% 退化）。

    有值但没写样本数（``n<=0``）按 **1** 计：让它在最小样本数检查处
    escalate，而不是被当成"无样本"静默跳过——成本维度存在却被忽略，
    正是这道闸要防的失败形态。
    """
    if base_value is None or cand_value is None:
        return None
    base_n = int(base_n) if base_n > 0 else 1
    cand_n = int(cand_n) if cand_n > 0 else 1
    return float(base_value), base_n, float(cand_value), cand_n


def _has_cost_samples(baseline: ReplayOutcome, candidate: ReplayOutcome) -> bool:
    """是否至少有一个成本维度真正参与过对比（用于 ``cost_checked`` 观测位）。"""
    return _sample_pair(
        baseline.cost, baseline.cost_samples,
        candidate.cost, candidate.cost_samples,
    ) is not None or _sample_pair(
        baseline.tokens, baseline.tokens_samples,
        candidate.tokens, candidate.tokens_samples,
    ) is not None


def _two_sided_verdict(degradation: float, threshold: float) -> str:
    """两侧判定单点（第四轮 C8）：``> +threshold`` → reject、
    ``< -threshold`` → escalate、其余 → pass。

    只拥有**判定**（严格不等式口径三站同源）；reason 字符串、事件
    payload、ValidationResult 字段、divergence/trip_halt 等策略全部留在
    各站点。单侧使用（如成本闸只关心 "exceeded"）取 ``== "reject"``。
    """
    if degradation > threshold:
        return "reject"
    if degradation < -threshold:
        return "escalate"
    return "pass"


class GenomeVersionStore(Protocol):
    """genome_version 的读写接口（由 kernel.orchestration.genome_version
    里的 GenomeVersionStore 实现，或测试替身）。

    方法集 = 本 gate 实际调用集（第四轮 C7 conformance 测试钉住）：
    声明里**没有**盲退 ``rollback()``——那是实现侧自有方法（cursor−1），
    gate 的回滚语义只允许 ``rollback_to(锚)``（F2 / C13，见 ``_rollback``）。
    """

    def current_version_id(self) -> str: ...

    def activate(self, proposal_id: str, tier1_active: dict[str, Any]) -> str:
        """激活提案，返回新 version_id。"""
        ...

    def rollback_to(self, version_id: str) -> str:
        """回滚到链上已知版本（本 gate 传**锚**），返回回退后的 version_id。"""
        ...


class EventSink(Protocol):
    def __call__(self, event_type: str, data: dict[str, Any]) -> None: ...


def _min_heldout_tasks() -> int:
    """held-out 最小有效任务数（以 ``golden_sets`` 为准，缺依赖时取 5）。

    写成函数而不是模块常量：``MIN_HELDOUT_TASKS`` 的口径归双集模块
    （它才是"多少条算可用"的唯一事实源）；本处只在事件里回显，避免
    两处各写一个 5 而慢慢漂移。
    """
    try:
        from agentnodes.evals.golden_sets import MIN_HELDOUT_TASKS

        return int(MIN_HELDOUT_TASKS)
    except Exception:  # noqa: BLE001 —— evals 不可用时事件里给个占位值
        return 0

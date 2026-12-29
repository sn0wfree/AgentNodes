"""RSI 闭环的装配（组装根，L1）。

把阶段三的五个零件接成一条**能跑的**链路：

    holdout(只读) → EvolutionAgent(只读证据) → GenomeProposal
                  → ValidationGate(±20% 闸 / 连续 3 次失败回滚)
                  → GenomeVersionStore(Tier 1 生效)

**这个模块存在的理由**：五个零件各自有完整测试，但没有任何地方把它们
串起来——`EvolutionAgent(` / `ValidationGate(` / `IsolatedSlotReplay(`
在生产代码里出现次数为 0。零件齐全 ≠ 链路通了；本模块是那条链路。

**为什么在 L1 而不是 apps 内部**：它要同时拿 kernel 的容量闸、基因组
版本链与 apps 的 Agent/Gate/回放实现。放 apps 里会逼 kernel 侧反向依赖；
放 kernel 里会破 H1。L1 组装根是唯一合法位置。

**只读保证**：整条链路没有任何写业务表的调用。holdout 是 frozen 且无写
方法（H5），EvolutionAgent 的五个工具全部只读或只构造提案对象（H3），
回放只读 holdout。
"""

from __future__ import annotations

import logging
from typing import Any, Callable

from agentnodes.apps.evolution.baseline_policy import BaselinePolicy

logger = logging.getLogger(__name__)


class RsiLoop:
    """RSI Tier 1 闭环的一次装配结果。

    调用 ``run_once()`` 完成一轮：读证据 → 出提案 → 验证 → 需要时回滚。
    不是常驻线程——驱动由宿主决定（CLI 命令 / 定时任务 / 测试）。
    """

    def __init__(
        self,
        *,
        agent: Any,
        gate: Any,
        holdout_source: Any,
        genome: Any,
        replay: Any = None,
        seed: int = 0,
        limit: int = 20,
        emit: Callable[[str, dict], None] | None = None,
        proposal_service: Any | None = None,
        workspace: Any | None = None,
    ) -> None:
        self._agent = agent
        self._gate = gate
        self._holdout_source = holdout_source
        self._genome = genome
        self._replay = replay
        self._seed = seed
        self._limit = limit
        self._emit = emit or (lambda kind, data: None)
        self._proposal_service = proposal_service
        # workspace 归属：候选 overlay 盖在**同一个 workspace 的槽**上，
        # 否则装配期读到的是别的 workspace 的配置（跨 workspace 串用）。
        self._workspace = workspace

    # ── 一轮 ────────────────────────────────────────────────────────

    def _effect_rejection(
        self, proposal: Any, *, role: str, task_signature: str
    ) -> Any | None:
        """D8-3：候选装配指纹与基线相同 → 返回 rejected 提案。

        只对 prompt/skill/tool_set/compaction 生效（2026-12-07 裁决：
        graph_shape 已移出可提案面，不再有"暂不检查"的分量）。
        检查在 LLM 之前，失败/无变化都不进入 gate replay。
        """
        from agentnodes.kernel.evolution.expression import (
            snapshot,
            supports_effect_check,
        )
        from agentnodes.kernel.orchestration.genome_runtime import (
            get_active_genome,
            set_active_genome,
        )

        component = str(getattr(proposal, "target_component", ""))
        if not supports_effect_check(component):
            return None

        # 候选 overlay 必须盖在**同一个 workspace 的槽**上，否则装配期读到的
        # 仍是别的 workspace 的配置（跨 workspace 串用）。
        workspace = self._workspace
        baseline = snapshot(role, task_signature, workspace=workspace)
        previous = get_active_genome(workspace)
        set_active_genome(
            _CandidateGenome(self._genome, proposal), workspace=workspace
        )
        try:
            candidate = snapshot(role, task_signature, workspace=workspace)
        finally:
            set_active_genome(previous, workspace=workspace)

        if candidate.changed_from(baseline, component):
            return None
        return proposal.to_validating().to_rejected(
            f"proposal has no observable effect on {component}"
        )

    def run_once(
        self,
        task_signature: str,
        *,
        objective: str = "",
        role: str = "",
        tool_set: frozenset[str] = frozenset(),
    ) -> dict[str, Any]:
        """跑一轮 RSI：抽 holdout → 出提案 → 验证。

        返回本轮摘要（供 CLI 打印 / 测试断言）。**永不抛出**：RSI 是
        增强通道，任何一环失败都不该让宿主进程崩掉——失败写进返回值和
        ``rsi.cycle_skipped`` 事件。

        :param task_signature: 用于抽 holdout 的签名
        :param objective/role/tool_set: 传给 ``EvolutionAgent.propose()``；
            它们会**重新计算**签名（``compute_task_signature``），因此调用方
            需要保证算出来与 ``task_signature`` 一致，否则抽的样本与提案的
            对象不是同一任务。
        """
        try:
            from agentnodes.kernel.evolution.holdout import sample

            holdout = sample(
                task_signature,
                self._seed,
                source=self._holdout_source,
                genome=self._genome,
                limit=self._limit,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("holdout sampling failed: %s", exc)
            self._emit("rsi.cycle_skipped", {
                "reason": "holdout_failed", "error": str(exc),
                "task_signature": task_signature,
            })
            return {"ok": False, "reason": "holdout_failed", "error": str(exc)}

        self._emit("rsi.holdout_sampled", {
            "task_signature": task_signature,
            "size": len(holdout),
            "seed": self._seed,
        })

        # 空 holdout：没有可验证的证据，不出提案（出了也验证不了）。
        if not len(holdout):
            self._emit("rsi.cycle_skipped", {
                "reason": "empty_holdout", "task_signature": task_signature,
            })
            return {"ok": False, "reason": "empty_holdout", "holdout_size": 0}

        try:
            proposal = self._agent.propose(
                objective=objective,
                role=role,
                tool_set=tool_set,
                seed=self._seed,
                limit=self._limit,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("proposal failed: %s", exc)
            self._emit("rsi.cycle_skipped", {
                "reason": "proposal_failed", "error": str(exc),
            })
            return {"ok": False, "reason": "proposal_failed", "error": str(exc)}

        if proposal is None:
            self._emit("rsi.no_proposal", {"task_signature": task_signature})
            return {"ok": False, "reason": "no_proposal", "holdout_size": len(holdout)}

        self._emit("rsi.proposal_created", {
            "proposal_id": proposal.proposal_id,
            "target_component": proposal.target_component,
        })

        # D8-3：先做“候选是否改变装配”的廉价检查，再决定是否花 LLM 调用。
        no_effect = None
        try:
            no_effect = self._effect_rejection(
                proposal, role=role, task_signature=task_signature
            )
        except Exception as exc:  # noqa: BLE001 —— 检查失败按“无法验证”拒
            logger.warning("proposal effect check failed: %s", exc)
            self._emit("rsi.effect_check_failed", {
                "proposal_id": proposal.proposal_id,
                "error": str(exc),
            })
            no_effect = proposal.to_validating().to_rejected(
                f"effect check failed: {exc}"
            )
        if no_effect is not None:
            self._emit("rsi.proposal_no_effect", {
                "proposal_id": no_effect.proposal_id,
                "target_component": no_effect.target_component,
                "reason": no_effect.rejection_reason,
            })
            if self._proposal_service is not None:
                try:
                    self._proposal_service.record_validation(no_effect)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("proposal store validation failed: %s", exc)
            return {
                "ok": False,
                "requires_review": False,
                "reason": no_effect.rejection_reason or "proposal_no_effect",
                "proposal_id": no_effect.proposal_id,
                "target_component": no_effect.target_component,
                "holdout_size": len(holdout),
                "genome_version": _version_of(self._genome),
            }

        if self._proposal_service is not None:
            try:
                self._proposal_service.record_created(proposal)
            except Exception as exc:  # noqa: BLE001 —— 持久化失败必须可见，但不崩
                logger.warning("proposal store create failed: %s", exc)
                self._emit("rsi.proposal_store_failed", {
                    "proposal_id": proposal.proposal_id,
                    "phase": "created",
                    "error": str(exc),
                })

        verdict = self._gate.validate(proposal, holdout)
        status = getattr(getattr(verdict, "status", None), "value", None)
        self._emit("rsi.validated", {
            "proposal_id": getattr(verdict, "proposal_id", ""),
            "status": status,
            "task_signature": task_signature,
        })
        if self._proposal_service is not None:
            try:
                self._proposal_service.record_validation(verdict)
            except Exception as exc:  # noqa: BLE001
                logger.warning("proposal store validation failed: %s", exc)
                self._emit("rsi.proposal_store_failed", {
                    "proposal_id": getattr(verdict, "proposal_id", ""),
                    "phase": "validated",
                    "status": status,
                    "error": str(exc),
                })
        # D7：校验通过 = 进入维护者评审，不等于已经生效。
        # ``ok`` 表示「本轮校验完成且提案可评审」；真正生效需由维护者
        # 经 ProposalService 批准后 activate。
        pending_review = status == "pending_review"
        return {
            "ok": pending_review,
            "requires_review": pending_review,
            "reason": status or "unknown",
            "proposal_id": getattr(verdict, "proposal_id", ""),
            "target_component": getattr(verdict, "target_component", ""),
            "holdout_size": len(holdout),
            "genome_version": _version_of(self._genome),
        }


def _version_of(genome: Any) -> str:
    try:
        getter = getattr(genome, "current_version_id", None)
        if callable(getter):
            return str(getter())
        return str(getattr(genome.current(), "version_id", ""))
    except Exception:  # noqa: BLE001
        return ""


def build_rsi_loop(
    gw: Any, *, emit: Callable[[str, dict], None], seed: int = 0
) -> Any | None:
    """按 Gateway 上已接线的子系统组装 RSI 闭环。

    缺任何一环（容量闸 / 基因组 / TicketSink 事件流）都返回 None 并
    发 ``rsi.wiring_skipped``——静默返回 None 会让"RSI 没跑"变成
    无法诊断的幽灵问题。

    :param gw: 已由 ``wire_gateway`` 接线的 Gateway
    :param emit: 事件发射器（由宿主经 loop_builder 显式注入，带 session_id 分区）
    :param seed: holdout 抽样种子（附录 C：必须显式给，不许默认随机）

    **C9 seed 进程外注入**：若设置了 ``AN_GOLDEN_SEED``，它**覆盖**本参数。
    理由：抽样种子是评测指纹的一部分，让同进程的调用方决定种子等于把
    「按固定抽样过拟合」的入口留在被检方手里。未设时沿用 ``seed``，并
    emit ``rsi.golden_seed``（``source=default``）让默认值可见。
    """
    genome = getattr(gw, "genome", None)
    capacity = getattr(gw, "capacity", None)

    seed = _resolve_seed(seed, emit=emit)

    missing = [
        name for name, val in (("genome", genome), ("capacity", capacity))
        if val is None
    ]
    if missing:
        emit("rsi.wiring_skipped", {"missing": missing})
        return None

    try:
        from agentnodes.kernel.evolution.default_policy import default_policy
        from agentnodes.kernel.evolution.evolution_agent import EvolutionAgent
        from agentnodes.kernel.evolution.holdout import (
            EventStoreReportSource,
        )
        from agentnodes.kernel.evolution.isolated_replay import (
            IsolatedSlotReplay,
        )
        from agentnodes.kernel.evolution.validation_gate import ValidationGate

        # 事件源：Gateway 的事件存储（只读 replay）。
        store = getattr(gw, "store", None)
        if store is None:
            emit("rsi.wiring_skipped", {"missing": ["event_store"]})
            return None
        source = EventStoreReportSource(store)

        # ── 真实验证信号（用户裁决：固定抽样 10 条 golden eval） ──
        #
        # 早先实现用 ``holdout_replay`` 的确定性代理分（状态权重 + 提案
        # 哈希偏移）——那个偏移让"好坏"取决于哈希值而非实际效果，能测
        # 链路但**不能证明提案真的更好**。换成真实 golden eval：
        #
        #   用当前基因组装配 agent → 跑 10 条 golden task → scorecard 打分
        #
        # 每轮约 10 次 LLM 调用。抽到的 10 条由 seed 固定 → 两次验证可比。
        replay_fn, golden_tasks = _build_replay(gw, seed=seed, emit=emit)
        replay = IsolatedSlotReplay(gate=capacity, replay_fn=replay_fn)

        agent = EvolutionAgent.with_capabilities(
            journal=source, scoreboard=source, validation=source, holdout=source,
            policy=default_policy,
        )

        # ── C9 双集双门：held-out 门 + 分歧 kill-switch ──────────────
        #
        # held-out 集住**仓库外**（``ensure_data_dir()/eval_heldout/``），
        # 由 ``evals.golden_sets`` 负责路径与加载；gate 只收两个 callable。
        # ``trip_halt`` 必须从这里注入：gate 在 L3，直接 import
        # ``interfaces.cli.halt`` 会新增一条 L3→L1 上行（层门禁只许降）。
        #
        # held-out 缺失时 gate **不会**放行——它会 escalate 并 emit
        # ``genome.heldout_gate``；``rsi.heldout_status`` 提前把缺失告知
        # 运维，免得每轮 RSI 都在"看似跑通、实际全拒"的状态里空转。
        gate = ValidationGate(
            genome=genome,
            emit=emit,
            replay=replay,
            baseline_metric=_baseline_metric(gw, golden_tasks, seed),
            **_heldout_kwargs(
                seed=seed, emit=emit, apply_proposal=_make_applier(gw),
            ),
        )

        # D7：提案必须跨进程可查/可批。store 与 genome 同目录；
        # workspace 不可知（测试替身/纯内存）时不落盘，显式告知。
        proposal_service = None
        workspace = getattr(gw, "_workspace", None)
        if workspace is not None:
            try:
                from agentnodes.kernel.evolution.proposal_service import (
                    ProposalService,
                )
                from agentnodes.kernel.evolution.proposal_store import (
                    ProposalStore,
                    default_proposal_store_path,
                )

                proposal_service = ProposalService(
                    genome,
                    ProposalStore(default_proposal_store_path(workspace)),
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning("proposal store wiring failed: %s", exc)
                emit("rsi.proposal_store_skipped", {"error": str(exc)})
        else:
            emit(
                "rsi.proposal_store_skipped",
                {"reason": "gateway workspace unavailable"},
            )

        return RsiLoop(
            agent=agent,
            gate=gate,
            holdout_source=source,
            genome=genome,
            replay=replay,
            seed=seed,
            emit=emit,
            proposal_service=proposal_service,
            workspace=workspace,
        )
    except Exception as exc:  # noqa: BLE001 —— 装配失败不得影响 chat
        logger.warning("rsi loop assembly failed: %s", exc)
        emit("rsi.wiring_skipped", {"error": str(exc)})
        return None


def _resolve_seed(
    seed: int, *, emit: Callable[[str, dict], None]
) -> int:
    """C9：``AN_GOLDEN_SEED`` 优先于调用方传值；未设则用传入值并 emit 提示。

    ``heldout_gate_kwargs`` 与 held-in 抽样必须用**同一个** seed——两侧
    抽到不同任务时，基线/候选的对比仍成立，但"同一轮验证"的可审计性
    就断了（审计时无法用一条 seed 复现整轮）。所以本函数是唯一解析点，
    结果同时喂给两条通道。
    """
    try:
        from agentnodes.evals.golden_sets import resolve_golden_seed

        resolved, source = resolve_golden_seed(emit=emit, default=int(seed))
        if source.startswith("default") and int(seed) != resolved:
            # 不该发生（default 就是 seed），留作断言式的防御
            logger.warning(
                "seed resolution drifted: requested=%s resolved=%s", seed, resolved,
            )
        return resolved
    except Exception as exc:  # noqa: BLE001 —— evals 不可用时用传入值
        logger.warning("seed injection unavailable, using seed=%s: %s", seed, exc)
        return int(seed)


def _heldout_kwargs(
    *,
    seed: int,
    emit: Callable[[str, dict], None],
    apply_proposal: Callable[[Any], Any] | None = None,
) -> dict[str, Any]:
    """C9：构造 ``ValidationGate`` 的 held-out 关键字参数（失败即空 dict）。

    失败（``evals.golden_sets`` 不可用）时返回 ``{}``——此时 gate 走
    ``heldout_unwired_policy``（拒 + escalate），**不会**退回单集通过。
    这是刻意的：装配半边失败不等于验证可以降级。

    ``trip_halt`` 在这里导入并注入：kill-switch 必须落盘（halt.py 已改
    持久化），而 gate 在 L3 不能自己 import L1。

    P1-16：``apply_proposal`` 必须与 held-in 一侧同源传入——不传时候选
    跑的是未改动的配置，候选分恒等于基线分，held-out 闸恒过。
    """
    try:
        from agentnodes.evals.golden_sets import heldout_gate_kwargs
        from agentnodes.interfaces.cli.halt import trip_halt

        return heldout_gate_kwargs(
            seed=seed, emit=emit, apply_proposal=apply_proposal,
            trip_halt=trip_halt,
        )
    except Exception as exc:  # noqa: BLE001 —— 装配失败按未接线处理
        logger.warning("held-out gate wiring failed (gate will reject): %s", exc)
        emit("rsi.heldout_wiring_skipped", {"error": str(exc)})
        return {}


def _build_replay(
    gw: Any, *, seed: int, emit: Callable[[str, dict], None]
) -> tuple[Any, list[Any]]:
    """构造 replay 与它用的 golden task 集。

    优先真实 golden eval；``evals`` 不可用或 golden 文件缺失时退回代理分
    并 emit ``rsi.replay_degraded``——**静默退回不可接受**：那会让"验证
    无效"看起来像"验证通过"。
    """
    try:
        from pathlib import Path

        from agentnodes.evals.scorecard import load_golden_tasks
        from agentnodes.kernel.evolution.golden_eval import (
            DEFAULT_SAMPLE_SIZE,
            make_golden_replay,
        )

        # ``evals`` 是 ``agentnodes`` 的子包（``src/agentnodes/evals``），不
        # 是仓库根下的独立包。本文件在 ``src/agentnodes/interfaces/``：
        #   parents[0] = interfaces
        #   parents[1] = agentnodes    ← evals 的父目录
        #   parents[2] = src
        #   parents[3] = 仓库根
        # 早先写成 ``parents[4]``（= 仓库的上一级，如 D:\Github），路径必然
        # 不存在 → 每轮都静默降级到代理分（评审簇二：golden 路径错一级恒降级）。
        #
        # C9 双集：held-in 门只该跑 **held-in** 子集。``golden_tasks.jsonl``
        # 在拆分后被改成 held-in 的兼容副本（见 split_golden_sets.py），
        # 所以这里的路径不变；显式优先 ``golden_tasks_heldin.jsonl``，让
        # 「读的是哪一份」在代码里可读。
        evals_dir = Path(__file__).resolve().parents[1] / "evals"
        golden_path = evals_dir / "golden_tasks_heldin.jsonl"
        if not golden_path.exists():
            golden_path = evals_dir / "golden_tasks.jsonl"
        if not golden_path.exists():
            # 安装形态 / 非源码运行时兜底：先看 cwd 下的 evals，再按已 import
            # 的 ``agentnodes.evals`` 包的 __file__ 定位（包内资源目录一律
            # 用「目标模块 __file__.parent」定位，不要数 parent 层数拼包内段
            # ——那会被 scripts/arch/check_path_literals.py 当层名门禁报错）。
            import agentnodes.evals as _evals_pkg

            for candidate in (
                Path.cwd() / "evals" / "golden_tasks_heldin.jsonl",
                Path.cwd() / "evals" / "golden_tasks.jsonl",
                Path(_evals_pkg.__file__).resolve().parent
                / "golden_tasks_heldin.jsonl",
                Path(_evals_pkg.__file__).resolve().parent / "golden_tasks.jsonl",
            ):
                if candidate.exists():
                    golden_path = candidate
                    break

        tasks = load_golden_tasks(golden_path)
        if not tasks:
            raise RuntimeError(f"no golden tasks at {golden_path}")

        emit("rsi.replay_selected", {
            "kind": "golden_eval",
            "tasks_available": len(tasks),
            "sample_size": DEFAULT_SAMPLE_SIZE,
            "seed": seed,
        })
        return (
            make_golden_replay(
                tasks, seed=seed, size=DEFAULT_SAMPLE_SIZE,
                harness_workspace=getattr(gw, "_workspace", None),
                apply_proposal=_make_applier(gw),
            ),
            tasks,
        )
    except Exception as exc:  # noqa: BLE001 —— 降级但必须可见
        logger.warning("golden eval unavailable, falling back to proxy: %s", exc)
        emit("rsi.replay_degraded", {
            "reason": str(exc),
            "fallback": "holdout_proxy",
            "note": "代理分不能证明提案更好，只用于保持链路可跑",
        })
        from agentnodes.kernel.evolution.holdout_replay import make_replay

        return make_replay(), []


class _CandidateGenome:
    """评测期间的候选基因组视图（只读 overlay，不写生产版本链）。

    ``skill_memory.resolve()`` 只需要 ``tier1_active()``；这里在 base 的
    当前配置上叠加一条 proposal change，评测结束即丢弃。
    """

    def __init__(self, base: Any, proposal: Any) -> None:
        self._base = base
        self._proposal = proposal

    def tier1_active(self) -> dict[str, Any]:
        getter = getattr(self._base, "tier1_active", None)
        data = dict(getter() or {}) if callable(getter) else {}
        component = str(getattr(self._proposal, "target_component", ""))
        if component:
            data[component] = getattr(self._proposal, "change", {})
        return data


def _make_applier(gw: Any) -> Callable[[Any], Any]:
    """把提案临时挂成**候选 genome**，返回复原函数。

    **这是"验证"与"自证"的分界线**：不应用提案，候选评测跑的是当前配置，
    分数必然与基线相同，验证闸会算出 0% 退化并判为通过——激活一个从未
    被真正验证过的提案。

    **D7-3（2026-12-06）**：不再调用 ``genome.activate("replay:...")``。
    临时 activate 会持久化一行 ``replay:`` 版本，污染生产链，并与
    回滚后重启的 active 指针交互出噪声。现在只在进程内注册一个
    ``_CandidateGenome`` overlay，评测结束恢复原 active genome；
    ``GenomeStore.chain.jsonl`` 逐字节不变。
    """
    genome = getattr(gw, "genome", None)
    # overlay 盖在**同一个 workspace 的槽**上（与 store 的归属一致）。
    workspace = getattr(gw, "_workspace", None)

    def _apply(proposal: Any) -> Any:
        if genome is None:
            return None
        try:
            from agentnodes.kernel.orchestration.genome_runtime import (
                get_active_genome,
                set_active_genome,
            )

            previous = get_active_genome(workspace)
            set_active_genome(
                _CandidateGenome(genome, proposal), workspace=workspace
            )

            def _undo() -> None:
                set_active_genome(previous, workspace=workspace)

            return _undo
        except Exception as exc:  # noqa: BLE001 —— 应用失败按"无法验证"处理
            logger.warning("proposal apply failed: %s", exc)
            return None

    return _apply


def _baseline_metric(
    gw: Any, tasks: list[Any], seed: int
) -> Callable[[], float | None]:
    """基线指标入口（WP-8 批 3b.1 迁移注）：实现抽到可测类
    ``apps.evolution.baseline_policy.BaselinePolicy``——滚动中位数窗口 /
    genome_version 分区失效 / ``ReplayOutcome`` 汇总，零行为变化。

    测试锚点不变：test_golden_eval 对 ``kernel.evolution.golden_eval``
    的模块属性 patch 经本入口 → BaselinePolicy 的函数内懒 import 生效。
    """
    return BaselinePolicy(gw, tasks, seed)


def _baseline_from_source(source: Any, genome: Any) -> Callable[[], float | None]:
    """基线指标：当前 genome 生效之前那段 holdout 的平均分。

    没有历史（首次运行、事件流为空）时返回 None —— ``ValidationGate``
    对 None 的处理是 escalate（"无法判断优劣，需人工确认"），不是静默
    放行。这正是我们要的：没有基线就不要假装能判断退化。
    """

    def _baseline() -> float | None:
        try:
            reports = list(source.iter_assignment_reports())
        except Exception:  # noqa: BLE001
            return None
        if not reports:
            return None
        ready = sum(1 for r in reports if r.get("status") == "ready")
        return ready / len(reports)

    return _baseline


__all__ = ["RsiLoop", "build_rsi_loop"]

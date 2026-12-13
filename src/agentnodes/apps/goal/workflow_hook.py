"""GoalWorkflowHook — goal-specific hook for SwarmRuntime (P3.2).

Implements ``SwarmHook`` to wire DAG execution to GoalStore:

  - ``on_agent_complete``: auto-collect evidence, save to RunStore
  - ``on_layer_complete``: check criteria coverage
  - ``should_stop``: return True when goal is complete

This hook is the bridge between the generic SwarmRuntime and the
Goal-specific state management.  GoalWorkflowRunner (P3.9) will
delegate to SwarmRuntime + this hook instead of reimplementing DAG
execution.
"""
from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)


class GoalWorkflowHook:
    """SwarmRuntime hook for goal-specific behavior.

    When plugged into ``SwarmRuntime.execute(hooks=[hook])``, this
    hook automatically:
      1. Collects evidence from agent outputs
      2. Saves to RunStore (if provided)
      3. Checks criteria coverage after each layer
      4. Signals ``should_stop`` when all criteria are covered

    Args:
        session_id: Current session id.
        goal_id: Active goal id.
        evidence_map: Mapping ``agent_id → criterion_idx``.
        store: GoalStore instance.
        run_store: Optional RunStore instance for persistent logging.
        run_id: Current run id (for RunStore lookups).
        completion_strategy: CompletionStrategy to call on completion.
        completion_mode: "auto" | "lite" | "manual".
        workflow_name: Human-readable workflow name for audit notes.
        event_bus: Optional WorkflowEventBus for state-change notifications.
    """

    def __init__(
        self,
        session_id: str,
        goal_id: str,
        evidence_map: dict[str, int],
        store: Any,
        *,
        runner: Any = None,
        run_store: Any = None,
        run_id: str = "",
        completion_strategy: Any = None,
        completion_mode: str = "auto",
        workflow_name: str = "",
        event_bus: Any = None,
        metric_targets: list[dict] | None = None,
    ) -> None:
        self._session_id = session_id
        self._goal_id = goal_id
        self._evidence_map = evidence_map
        self._store = store
        self._runner = runner  # P1.2: reference for should_stop() cancelled check
        self._run_store = run_store
        self._run_id = run_id
        self._completion_strategy = completion_strategy
        self._completion_mode = completion_mode
        self._workflow_name = workflow_name
        self._event_bus = event_bus
        self._completed = False
        self._evidence_count = 0
        # agents that already contributed evidence — keeps the count
        # idempotent when swarm retry re-runs an agent
        self._evidence_agents: set[str] = set()
        self._layer_results: dict[str, Any] = {}  # P1.3: saved/restored on checkpoint
        # Phase 1.3: metric targets for quantitative goal completion
        self._metric_targets = metric_targets

    @property
    def name(self) -> str:
        return "GoalWorkflowHook"

    @property
    def completed(self) -> bool:
        """True if the hook triggered auto-completion."""
        return self._completed

    @property
    def evidence_count(self) -> int:
        """Number of evidence records collected."""
        return self._evidence_count

    # ── Runner 侧公开面（第三轮复审候选 G3）────────────────────
    # runner 此前直读 hook._layer_results / 用 __new__ 恢复 15 私有字段。
    # 以下接口让跨对象状态传递有显式 interface；字段本身保留（测试锚不动）。

    def state_snapshot(self) -> dict[str, Any]:
        """给 runner.checkpoint 的可观测状态（不暴露私有字段布局）。"""
        return {
            "layer_results": dict(self._layer_results),
            "evidence_count": self._evidence_count,
            "completed": self._completed,
        }

    def seed_layer_results(self, results: dict[str, Any]) -> None:
        """恢复已保存的层产出（resume_and_continue 用，替私有写）。"""
        self._layer_results = results

    @classmethod
    def from_snapshot(
        cls,
        session_id: str,
        goal_id: str,
        evidence_map: dict[str, int],
        store: Any,
        *,
        runner: Any,
        layer_results: dict[str, Any],
        workflow_name: str,
        event_bus: Any,
        completion_strategy: Any = None,
        completion_mode: str = "",
        metric_targets: list[dict] | None = None,
    ) -> "GoalWorkflowHook":
        """从 checkpoint 恢复 hook（第三轮复审候选 G3）。

        经构造器走完整 init（16 字段齐全，含此前 __new__ 恢复漏掉的
        ``_evidence_agents`` / ``_metric_targets``），再灌入已保存的层产出。
        取代 runner 里的 ``__new__`` + 15 次私有赋值。
        """
        hook = cls(
            session_id=session_id,
            goal_id=goal_id,
            evidence_map=evidence_map,
            store=store,
            runner=runner,
            completion_strategy=completion_strategy,
            completion_mode=completion_mode,
            workflow_name=workflow_name,
            event_bus=event_bus,
            metric_targets=metric_targets,
        )
        hook._layer_results = layer_results
        return hook

    # ── Runner 公开面适配（第三轮复审候选 G3）──────────────────
    # 优先走 runner 的窄公开方法/属性；fake runner（测试用 SimpleNamespace
    # 只带 _state）无这些方法时回落到旧私有布局——行为逐字等价，测试零改动。

    # 公开面按**类型**判定：interface 是类级契约，MagicMock/SimpleNamespace
    # 等测试替身会在实例上自动生成任意属性，按实例 hasattr 会误判。

    def _set_runner_layer(self, layer: int) -> None:
        if self._runner is None:
            return
        if hasattr(type(self._runner), "current_layer"):
            self._runner.current_layer = layer
            return
        state = getattr(self._runner, "_state", None)
        if state is not None:
            state.current_layer = layer

    def _set_runner_agent_status(self, agent_id: str, status: str) -> None:
        if self._runner is None:
            return
        if hasattr(type(self._runner), "set_agent_status"):
            self._runner.set_agent_status(agent_id, status)
            return
        state = getattr(self._runner, "_state", None)
        if state is not None:
            setter = getattr(state, "set_agent_status", None)
            if callable(setter):
                setter(agent_id, status)

    def _runner_cancelled(self) -> bool:
        if self._runner is None:
            return False
        if hasattr(type(self._runner), "is_cancelled"):
            return bool(self._runner.is_cancelled())
        state = getattr(self._runner, "_state", None)
        return bool(state and getattr(state, "cancelled", False))

    def _runner_goal_id(self) -> str:
        if self._runner is None:
            return ""
        if hasattr(type(self._runner), "goal_id"):
            return str(getattr(self._runner, "goal_id", "") or "")
        return str(getattr(self._runner, "_goal_id", "") or "")

    # ── SwarmHook callbacks ────────────────────────────────────

    def on_layer_start(
        self,
        layer_idx: int,
        agents: list[str],
        context: dict[str, Any],
    ) -> None:
        logger.info("GoalWorkflowHook: layer %d starting, agents=%s", layer_idx, agents)
        self._set_runner_layer(layer_idx + 1)
        for aid in agents:
            self._set_runner_agent_status(aid, "running")

        # Phase 1.4: consume and inject directives
        if self._runner is not None:
            consume_fn = getattr(self._runner, "consume_directives", None)
            if consume_fn is not None:
                directive_text = consume_fn()
                if directive_text:
                    context["user_directives"] = directive_text
                    logger.info(
                        "GoalWorkflowHook: injected directives into layer %d context",
                        layer_idx,
                    )

        if self._event_bus:
            self._event_bus.emit("layer_start", layer=layer_idx, agents=agents)

    def on_agent_complete(
        self,
        agent_id: str,
        result: Any,
        context: dict[str, Any],
    ) -> None:
        # Extract output text from AgentResult or dict
        output_text = self._extract_output(result)
        if not output_text:
            return

        result_status = getattr(result, "status", None)
        self._set_runner_agent_status(
            agent_id,
            "skipped" if result_status == "skipped" else "success",
        )

        # Auto-collect evidence
        criterion_idx = self._evidence_map.get(agent_id, -1)
        if criterion_idx >= 0:
            collected = self._collect_evidence(agent_id, output_text, criterion_idx)
            if collected:
                # 幂等：同一 agent 重跑（swarm branches[].action=retry）会
                # 再次触发本回调，但那是同一次逻辑产出的替换，不是新证据。
                # 只把首次完成的 agent 计入计数，否则 evidence_count 会翻倍，
                # 可能让 goal 的证据门槛提前达标。
                if agent_id not in self._evidence_agents:
                    self._evidence_agents.add(agent_id)
                    self._evidence_count += 1
                    logger.info(
                        "GoalWorkflowHook: collected evidence from %s (total=%d)",
                        agent_id, self._evidence_count,
                    )
                else:
                    logger.info(
                        "GoalWorkflowHook: %s re-ran; evidence replaced (total=%d)",
                        agent_id, self._evidence_count,
                    )

        # Save to RunStore
        if self._run_store and self._run_id:
            try:
                self._run_store.save_agent_output(
                    self._run_id, agent_id,
                    {"answer": output_text, "agent_id": agent_id},
                )
            except Exception as exc:  # noqa: BLE001  hook 写 RunStore 失败只 warning，不阻断 agent 完成后的主流程
                logger.warning("RunStore save failed for %s: %s", agent_id, exc)

        if self._event_bus:
            self._event_bus.emit("agent_complete", agent_id=agent_id)

    def on_layer_complete(
        self,
        layer_idx: int,
        agents: list[str],
        results: dict[str, Any],
    ) -> None:
        if self._event_bus:
            self._event_bus.emit("layer_complete", layer=layer_idx, agents=agents)

        # P1.3: capture real layer_results so checkpoints save agent outputs.
        for aid, res in results.items():
            try:
                self._layer_results[aid] = {"output": self._parse_output(res)}
            except Exception:  # noqa: BLE001
                logger.warning("Failed to capture layer result for %s", aid)

        # 深度统一 B2（docs/deep-unification-graph-engine-design-20261031.md
        # 决定 E）：层间自动存档——每层完成即落 checkpoint，崩溃恢复不再
        # 依赖手动 /goal checkpoint save。
        self._auto_checkpoint()

        # Phase 1.3: Check metric targets if configured
        if self._metric_targets and not self._completed:
            metrics = self._extract_metrics(results)
            if metrics and self._meets_metric_targets(metrics, self._metric_targets):
                logger.info(
                    "GoalWorkflowHook: metric targets met after layer %d, "
                    "triggering auto-complete (metrics=%s)", layer_idx, metrics,
                )
                self._auto_complete()
                return

        # Check if all criteria are covered
        if self._check_all_criteria_covered():
            logger.info(
                "GoalWorkflowHook: all criteria covered after layer %d, "
                "triggering auto-complete", layer_idx,
            )
            self._auto_complete()

    @staticmethod
    def _parse_output(result: Any) -> Any:
        """Parse an AgentResult/dict output into a JSON-able object."""
        import json
        raw = None
        if hasattr(result, "output"):
            raw = result.output
        elif isinstance(result, dict):
            raw = result.get("output", result.get("answer", ""))
        if isinstance(raw, str):
            try:
                return json.loads(raw)
            except (json.JSONDecodeError, TypeError):
                return raw
        return raw

    def should_stop(self) -> bool:
        """Return True if the goal has been completed or the runner is cancelled.

        Phase 4 P1.2: Checks ``runner._state.cancelled`` so that
        ``pause(immediate=True)`` actually interrupts DAG execution
        via SwarmRuntime's ``should_stop`` hook.
        """
        # Check runner's cancelled flag (P1.2) — 经公开面 + legacy fallback
        if self._runner_cancelled():
            return True
        return self._completed

    def _auto_checkpoint(self) -> None:
        """层间自动存档：``runner.checkpoint()``（state + layer_results）。

        静默降级：存档失败（磁盘/序列化）只告警——它是恢复优化，不是
        执行依赖。无 goal_id（runner 尚未 start）时跳过。
        """
        runner = self._runner
        goal_id = self._runner_goal_id()
        if runner is None or not goal_id:
            return
        try:
            runner.checkpoint()
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "Auto-checkpoint failed for goal %s: %s",
                goal_id, exc,
            )

    # ── Internal helpers ───────────────────────────────────────

    def _extract_output(self, result: Any) -> str:
        """Extract text output from an AgentResult or dict."""
        if result is None:
            return ""
        # AgentResult object
        if hasattr(result, "output"):
            return str(result.output or "")
        # Dict form
        if isinstance(result, dict):
            return str(result.get("answer", result.get("output", "")))
        return str(result)

    def _collect_evidence(
        self,
        agent_id: str,
        output_text: str,
        criterion_idx: int,
    ) -> bool:
        """Append agent output as goal evidence. Returns True on success."""
        from agentnodes.apps.goal.models import EvidenceInput

        if len(output_text.strip()) < 10:
            return False

        snapshot = self._store.get_current_snapshot(self._session_id)
        if snapshot is None:
            return False

        criteria = snapshot.get("criteria", [])
        if criterion_idx < 0 or criterion_idx >= len(criteria):
            return False

        criterion_id = criteria[criterion_idx].get("criterion_id")
        if not criterion_id:
            return False

        try:
            self._store.append_evidence(
                session_id=self._session_id,
                goal_id=self._goal_id,
                expected_goal_id=self._goal_id,
                evidence=EvidenceInput(
                    criterion_id=criterion_id,
                    text=output_text[:2000],
                    source_provider="workflow",
                    source_type=agent_id,
                ),
            )
            return True
        except Exception as exc:  # noqa: BLE001  单个 criterion 的证据收集失败返回 False（该条视为未满足），不影响其它 criterion
            logger.warning("Evidence collection failed for %s: %s", agent_id, exc)
            return False

    def _check_all_criteria_covered(self) -> bool:
        """全部 required criterion 已覆盖（委托 audit 单源，修 status 漏判）。

        原实现自建 evidence_by_criterion 只看 evidence——status 已覆盖但无
        evidence 的 criterion 被误判未覆盖。现统一到
        :func:`apps.goal.audit.all_criteria_covered`（status + evidence 口径）。
        """
        from agentnodes.apps.goal.audit import all_criteria_covered

        snapshot = self._store.get_current_snapshot(self._session_id)
        if snapshot is None:
            return False
        return all_criteria_covered(snapshot)

    def _auto_complete(self) -> None:
        """Trigger goal completion via the configured strategy."""
        if self._completed:
            return

        snapshot = self._store.get_current_snapshot(self._session_id)
        if snapshot is None:
            return

        from agentnodes.apps.goal.completion_strategy import (
            CompletionContext,
            complete_goal,
        )

        mode = "lite" if self._completion_mode == "lite" else "auto"
        recap = (
            f"Workflow {self._workflow_name} auto-completed"
            + (" (lite)" if mode == "lite" else "")
        )
        context = CompletionContext(
            store=self._store,
            session_id=self._session_id,
            goal_id=self._goal_id,
            snapshot=snapshot,
            mode=mode,
            workflow_name=self._workflow_name,
            recap=recap,
            strategy=self._completion_strategy,  # 注入策略（测试/宿主）仍生效
        )

        try:
            complete_goal(context)
            self._completed = True
            logger.info("Goal %s auto-completed via %s", self._goal_id, mode)
            if self._event_bus:
                self._event_bus.emit("workflow_completed", goal_id=self._goal_id)

        except Exception as exc:  # noqa: BLE001  自动完成失败要可见（error 日志 + workflow_failed 事件）但 hook 内不抛，避免打断收尾
            logger.error("Auto-completion failed: %s", exc)
            if self._event_bus:
                self._event_bus.emit("workflow_failed", error=str(exc))

    # ── Metric target helpers (Phase 1.3) ──────────────────────

    @staticmethod
    def _extract_metrics(results: dict[str, Any]) -> dict[str, float]:
        """Extract numeric metrics from agent outputs.

        Looks for common metric keys (calmar, sharpe, max_dd, etc.)
        in the agent result dicts/objects.
        """
        import json
        metrics: dict[str, float] = {}
        metric_keys = {"calmar", "sharpe", "max_dd", "ann_return", "ann_vol",
                       "sortino", "win_rate", "trades", "turnover"}
        for aid, res in results.items():
            raw = None
            if hasattr(res, "output"):
                raw = res.output
            elif isinstance(res, dict):
                raw = res.get("output", res.get("answer", ""))
            if isinstance(raw, str):
                try:
                    raw = json.loads(raw)
                except (json.JSONDecodeError, TypeError):
                    continue
            if isinstance(raw, dict):
                for key in metric_keys:
                    if key in raw and key not in metrics:
                        try:
                            metrics[key] = float(raw[key])
                        except (ValueError, TypeError):
                            pass
        return metrics

    @staticmethod
    def _meets_metric_targets(
        metrics: dict[str, float], targets: list[dict],
    ) -> bool:
        """Check if metrics satisfy all targets.

        Each target is {"name": str, "op": str, "value": float}.
        """
        ops = {
            ">=": lambda a, b: a >= b,
            "<=": lambda a, b: a <= b,
            ">": lambda a, b: a > b,
            "<": lambda a, b: a < b,
            "==": lambda a, b: a == b,
        }
        for t in targets:
            name = t.get("name", "")
            op_str = t.get("op", ">=")
            value = t.get("value", 0)
            metric_val = metrics.get(name)
            if metric_val is None:
                return False
            op_fn = ops.get(op_str)
            if op_fn is None:
                logger.warning("Unknown operator %s in metric target", op_str)
                return False
            if not op_fn(metric_val, value):
                return False
        return True


__all__ = ["GoalWorkflowHook"]

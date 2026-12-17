"""Run golden tasks against a real LLM via AgentLoop (A7).

**2026-11-04 迁移**：原实现 import 的是 ``agentnodes.core.*``，
那个包在四层骨架重构中已不存在（功能迁到 ``kernel`` / ``foundation``）。
本文件随之改到新位置——此前这个运行器是坏的，任何人跑都会
``ModuleNotFoundError``。

与 ``run_evals.py`` 的分工：那个用模拟 run 验证 scorecard 本身，
这个真跑 LLM 拿真实分数。RSI 的验证信号走这个。
"""

from __future__ import annotations

import json
import logging
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


def _repo_root() -> Path | None:
    """Locate the repository root by structure — **not** by counting parents.

    ``Path(__file__).resolve().parents[1]`` used to be written here, but
    after ``evals/`` moved into the package it resolves to ``src/agentnodes``
    (the *package* dir) — neither a valid import root nor the repo root.

    Walk up from this file and take the first directory that looks like the
    repo root (``pyproject.toml`` + ``src/agentnodes/``). ``None`` when the
    package is installed standalone and no repo is around it.

    Keep in sync with the same-named helper in the sibling runner.
    """
    for candidate in Path(__file__).resolve().parents:
        if (candidate / "pyproject.toml").is_file() and (
            candidate / "src" / "agentnodes"
        ).is_dir():
            return candidate
    return None


#: 仓库根；推导不出时为 ``None``（包被单独安装的场景）。
ROOT = _repo_root()
if ROOT is not None:
    # ``src`` 是 ``agentnodes`` 包的导入根；仓库根本身让仓库级导入仍可用。
    for _entry in (ROOT, ROOT / "src"):
        if str(_entry) not in sys.path:
            sys.path.insert(0, str(_entry))

from agentnodes.evals.scorecard import (  # noqa: E402
    GoldenTask,
    RunRecord,
    build_scorecard,
    load_golden_tasks,
)


def _default_workspace() -> Path:
    """Default workspace for the agent's write products.

    Repo checkout → `<repo root>/evals/_ws` (covered by `.gitignore`).
    Standalone install → a temp directory; **never** the package directory —
    writes inside ``src/`` become untracked garbage and inflate the
    layer-size numbers the framework docs are pinned to.
    """
    if ROOT is not None:
        return ROOT / "evals" / "_ws"
    return Path(tempfile.gettempdir()) / "agentnodes-evals" / "_ws"


def _elapsed_ms(metrics: dict) -> int:
    """Read the loop's already-measured elapsed time, in milliseconds.

    **Passthrough, not collection** (W2 / review R): the loop's finalization
    writes ``elapsed_s``; ``executor`` writes ``elapsed_s`` on its result
    objects. Prefer the seconds key when both exist. Missing → 0, which the
    cost/latency aggregation treats as "no sample" rather than as 0 ms.
    """
    try:
        seconds = metrics.get("elapsed_s")
        if seconds is None:
            seconds = metrics.get("elapsed_ms")
            if seconds is None:
                return 0
            return int(float(seconds))
        return int(round(float(seconds) * 1000.0))
    except (TypeError, ValueError):
        return 0


_DEFAULT_SYSTEM_PROMPT = (
    "你是量化研究助手。用工具完成任务后给出简洁结论。"
    "不要编造数据；必要时说明信息不足。"
)


def _eval_rule_sink(
    sink: Callable[[str, dict[str, Any]], None],
) -> Callable[[str, dict[str, Any]], None]:
    def emit(kind: str, data: dict[str, Any]) -> None:
        if kind == "tool_call" and data.get("tool") == "shell":
            payload = {key: data[key] for key in ("call_id", "tool", "iter") if key in data}
        elif kind == "rule_check":
            payload = {key: value for key, value in data.items() if key != "_observed_behavior"}
        else:
            return
        try:
            sink(kind, payload)
        except Exception:  # noqa: BLE001 — observation must not block evaluation
            logger.warning("eval rule event sink failed for %s", kind, exc_info=True)

    return emit


def _attach_eval_rule_observer(loop: Any) -> None:
    try:
        from agentnodes.kernel.evolution.rule_observer import RuleObserver

        loop._rule_observer = RuleObserver()
    except Exception as exc:  # noqa: BLE001 — observation must not block evaluation
        # 评测不因观测不可用而中止，但日志必须带真实原因：
        # 否则评测结果里 rule_check 全空，却看不出「观测压根没起来」。
        logger.warning(
            "eval rule observer unavailable (%s): %s",
            type(exc).__name__,
            exc,
            exc_info=True,
        )


def _run_one(
    task: GoldenTask,
    *,
    workspace: Path,
    max_iterations: int = 6,
    harness_workspace: Path | None = None,
    rule_event_sink: Callable[[str, dict[str, Any]], None] | None = None,
) -> RunRecord:
    from agentnodes.foundation.llm.config import LLMConfig
    from agentnodes.kernel.agent.builtin_tools import build_default_registry
    from agentnodes.kernel.agent.compact.core import CompactConfig
    from agentnodes.kernel.agent.factory.harness_resolver import (
        apply_compaction_overrides,
    )
    from agentnodes.kernel.agent.loop.assembly import assemble_loop_parts
    from agentnodes.kernel.agent.loop.core import AgentLoop
    from agentnodes.kernel.agent.strategy.loop_strategy import LoopConfig
    from agentnodes.kernel.agent.tools.toolsets import apply_toolset, resolve_toolset

    cfg = LLMConfig.load()
    registry = build_default_registry(workspace)
    # apply_toolset 直接接受 toolset 名/列表（旧实现多走了一步 resolve）
    if task.toolset:
        registry = apply_toolset(registry, resolve_toolset(task.toolset))

    # D8-1：候选评测走生产装配核，而不是硬编码 system prompt。
    # - role/task_signature 让 PromptBuilder 读取 Tier 1 prompt/skill；
    # - task_signature 同时让 AgentLoop.get_definitions 应用 tool_set；
    # - compaction 显式套 Tier 1 覆盖。
    role = str(getattr(task, "role", "") or "researcher")
    sig = str(
        getattr(task, "task_signature", "")
        or getattr(task, "toolset", "")
        or "eval"
    )
    try:
        assembly = assemble_loop_parts(
            role=role,
            registry=registry,
            # 基因组覆盖按 **harness workspace** 解析；任务文件仍落在每条
            # 任务自己的 workspace（见上面的 registry / AgentLoop）。
            workspace=harness_workspace,
            extra_context={"workspace": str(workspace)},
            task_signature=sig,
        )
        registry = assembly.registry
        system_prompt = assembly.system_prompt or _DEFAULT_SYSTEM_PROMPT
    except Exception:  # noqa: BLE001 —— 装配失败不废整轮，回退旧行为
        system_prompt = _DEFAULT_SYSTEM_PROMPT
    try:
        compact_config = apply_compaction_overrides(
            CompactConfig(), sig, workspace=harness_workspace
        )
    except Exception:  # noqa: BLE001
        compact_config = CompactConfig()

    loop_cfg = LoopConfig(
        max_iterations=max_iterations,
        budget_max_tokens=task.budget_max_tokens,
        budget_max_seconds=45.0,
    )

    loop = AgentLoop(
        config=cfg,
        registry=registry,
        workspace=workspace,
        max_iterations=max_iterations,
        system_prompt=system_prompt,
        task_signature=sig,
        compact_config=compact_config,
        # **装配归属**：候选 overlay 挂在 harness_workspace 的槽上，
        # 任务文件仍落 workspace（隔离目录）。构造期传入 ⇒ loop 解析
        # 基因域覆盖时读的槽与 runner 侧（assemble / apply_compaction_overrides）
        # **同一个**；否则 loop 会拿任务目录的基因域把候选值覆盖掉
        # （见 compact-config-truth-source-20261208.md §6.0）。
        harness_workspace=harness_workspace,
        auto_git_commit=False,
        enable_goal_injection=False,
        enable_memory_injection=False,
        enable_hypothesis_auto_create=False,
        strategy=None,
        on_event=_eval_rule_sink(rule_event_sink) if rule_event_sink is not None else None,
    )
    if rule_event_sink is not None:
        _attach_eval_rule_observer(loop)
    # Drive A1 budget via strategy config if present.
    try:
        loop._strategy.config = loop_cfg
    except Exception:  # noqa: BLE001
        pass

    try:
        result = loop.run(task.prompt)
        tools_used = []
        evidence_parts = []
        for msg in result.messages or []:
            if msg.get("role") == "assistant":
                for tc in msg.get("tool_calls") or []:
                    name = (tc.get("function") or {}).get("name") or tc.get("name")
                    if name:
                        tools_used.append(name)
            content = msg.get("content") or ""
            if content and isinstance(content, str):
                evidence_parts.append(content[:2000])
        evidence = "\n".join(evidence_parts)[:12000]
        metrics = getattr(result, "metrics", {}) or {}
        return RunRecord(
            task_id=task.id,
            tools_used=tools_used,
            tokens_used=int(
                metrics.get("usage_tokens")
                or getattr(loop, "_budget_tokens", 0)
                or metrics.get("tokens")
                or 0
            ),
            finished_reason=getattr(result, "finished_reason", "stop"),
            answer=(result.answer or "")[:4000],
            evidence=evidence,
            success=bool(getattr(result, "success", True)),
            error=getattr(result, "error", None),
            iterations=int(getattr(result, "iterations", 0) or 0),
            tool_calls_made=int(getattr(result, "tool_calls_made", 0) or 0),
            tool_sequence=list(tools_used),
            # Latency **passthrough** (D3 / W2): the agent loop already
            # records ``elapsed_s`` in ``result.metrics`` (see
            # ``kernel/agent/loop/lifecycle.py::_finalize_metrics``). evals
            # adds no second clock — it only converts s → ms for the record.
            duration_ms=_elapsed_ms(metrics),
        )
    except Exception as exc:  # noqa: BLE001
        return RunRecord(
            task_id=task.id,
            tools_used=[],
            tokens_used=0,
            finished_reason="error",
            answer="",
            success=False,
            error=f"{type(exc).__name__}: {exc}",
        )


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description="Real-LLM golden evals")
    parser.add_argument(
        "--tasks",
        default=str(Path(__file__).parent / "golden_tasks.jsonl"),
    )
    parser.add_argument("--workspace", default=str(_default_workspace()))
    parser.add_argument("--max-iterations", type=int, default=6)
    parser.add_argument("--only", default="", help="comma-separated task ids")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    tasks = load_golden_tasks(args.tasks)
    if args.only:
        want = {x.strip() for x in args.only.split(",") if x.strip()}
        tasks = [t for t in tasks if t.id in want]

    ws = Path(args.workspace)
    ws.mkdir(parents=True, exist_ok=True)

    runs: list[RunRecord] = []
    for task in tasks:
        print(f"→ {task.id} …", flush=True, file=sys.stderr)
        rec = _run_one(task, workspace=ws, max_iterations=args.max_iterations)
        runs.append(rec)
        tools = ",".join(rec.tools_used) or "-"
        print(
            f"  reason={rec.finished_reason} tokens={rec.tokens_used} "
            f"tools={tools} ok={rec.success}",
            flush=True, file=sys.stderr,
        )
        if rec.error:
            print(f"  error={rec.error}", flush=True, file=sys.stderr)

    card = build_scorecard(tasks, runs)
    payload = card.to_dict()
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(f"\nmean={payload['mean']} pass@0.7={payload['pass_rate@0.7']} n={payload['n']}")
        for row in payload["tasks"]:
            note = ("; " + ",".join(row["notes"])) if row["notes"] else ""
            print(f"  {row['id']}: {row['total']}{note}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

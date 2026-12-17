"""goal 域四个模块的未覆盖防御路径契约测试（P2-2 · 2026-12-12）。

补齐 ``tests/test_goal_store_workflow_contracts.py``（P2-1 主干契约）之后
B 研究域剩余的防御分支。本文件只钉防御路径的当前契约，不重跑既有
幸福路径。按模块分组，源码行号为分支锚点：

workflow_config.py
  - ``_validate_config`` 各 ``raise ValueError``（:323-356）：空 name /
    空 agents / 空 DAG / DAG 引用未知 agent / 负 evidence_criterion /
    环形 DAG（:346-347 委托 kernel.dag）；
  - ``evidence_criterion`` 越界只 warning 不拒绝（:357-361）；
  - 用户工作流目录查找（:293-297 ``_USER_WORKFLOWS_DIR``）与
    FileNotFoundError 列出全部搜索目录（:163-167）；
  - ``list_goal_workflows`` 单个坏 YAML 只 warning 跳过，其余照常列出
    （:244-267）；
  - ``save_goal_workflow`` 原子写失败用 .bak 恢复旧内容再原样重抛
    （:465-471）；branches 序列化/归一化往返（:210-216,:438-447）。

workflow_hook.py
  - hook 内 RunStore 失败只 warning，不阻断 agent 完成后的主流程
    （:260-267）；
  - 单条证据收集失败返回 False（该条视为未满足），不影响其它
    criterion（:396-411）；
  - 自动完成失败可见（error 日志 + workflow_failed 事件）但 hook 内
    不抛（:457-467）；
  - ``_extract_metrics`` 单条损坏输出 / 不可转数值跳过（:488-499）；
  - 未知 metric 操作符返回 False + warning（:524-527）。

checkpoint_store.py
  - 不完整 checkpoint（缺 state/layer_results/meta 任一）→ warning +
    None（:133-140）；
  - ``list_checkpoints`` 单个 meta.json 损坏跳过该条，其余照常
    （:183-188）；
  - base_dir 覆盖优先级：显式 arg > 规范名 env > 历史名 env（:54-63）。

store.py
  - ``_validate_completion_audit`` 多条 ``raise ValueError``（:1225-1235）；
  - ``_require_claim`` unknown claim_id（:1208-1210）；
  - ``_artifact_hash_matches`` 读取失败（OSError）→ False（:1177-1184）；
  - 三处 reload 失败 ``raise RuntimeError``（:852-854/:929-931/:1025-1027，
    通过 stub 掉重载函数模拟，事务回滚一并断言）；
  - ``_on_goal_complete`` hypothesis 联动 best-effort（:1052-1079，
    apps.hypothesis 运行期不存在，经 sys.modules 注入 fake registry 触发）。

隔离：store 用例用 tmp_path 显式 db_path；checkpoint/config 用例全部
monkeypatch 到 tmp_path，绝不写全局 home，不联网。按 R-009，每条防御
断言前先给出正向前提（证明机制真的在跑）；当前实现全部满足契约，无
strict xfail（R-010）。
"""
from __future__ import annotations

import hashlib
import json
import logging
import sys
import types
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from agentnodes.apps.goal import workflow_config
from agentnodes.apps.goal.checkpoint_store import CheckpointStore
from agentnodes.apps.goal.event_bus import CollectingObserver, WorkflowEventBus
from agentnodes.apps.goal.models import AuditRow, EvidenceInput, GoalStatus
from agentnodes.apps.goal.store import GoalStore
from agentnodes.apps.goal.workflow import BranchConfig, GoalAgentConfig, GoalWorkflowConfig
from agentnodes.apps.goal.workflow_hook import GoalWorkflowHook
from agentnodes.foundation.utils import io_utils

_CRITERIA = ["criterion one", "criterion two"]

_VALID_WF_YAML = """\
name: tail-valid-wf
description: valid minimal workflow
agents:
  - id: a
    prompt_file: .prompts/a.md
dag:
  a: []
"""


@pytest.fixture
def store(tmp_path: Path) -> GoalStore:
    """Fresh GoalStore on an explicit tmp_path DB (never global home)."""
    return GoalStore(db_path=tmp_path / "goals.db")


def _goal(store: GoalStore, session: str = "session-1") -> Any:
    return store.replace_goal(
        session_id=session,
        objective="research objective",
        criteria=_CRITERIA,
    )


def _evidence(
    store: GoalStore,
    goal_id: str,
    text: str = "evidence text",
    **kwargs: Any,
) -> Any:
    return store.append_evidence(
        session_id="session-1",
        goal_id=goal_id,
        expected_goal_id=goal_id,
        evidence=EvidenceInput(text=text, **kwargs),
    )


def _cover_all(store: GoalStore, goal_id: str) -> None:
    """给 goal 的每个 required criterion 各挂一条证据（lite 完成前提）。"""
    for criterion in store.list_criteria(goal_id):
        _evidence(store, goal_id, criterion_id=criterion.criterion_id)


def _config(name: str = "tail-wf", **overrides: Any) -> GoalWorkflowConfig:
    kwargs: dict[str, Any] = {
        "name": name,
        "description": "tail defensive-path config",
        "agents": [GoalAgentConfig(id="a", prompt_file=".prompts/a.md")],
        "dag": {"a": []},
    }
    kwargs.update(overrides)
    return GoalWorkflowConfig(**kwargs)


def _hook(store: Any, goal_id: str, **kwargs: Any) -> tuple[GoalWorkflowHook, CollectingObserver]:
    """Hook + 事件观察器（session 与 _goal 的默认 session 对齐）。"""
    bus = WorkflowEventBus()
    obs = CollectingObserver()
    bus.subscribe(obs)
    hook = GoalWorkflowHook(
        session_id="session-1",
        goal_id=goal_id,
        evidence_map={"researcher": 0},
        store=store,
        workflow_name="tail-wf",
        event_bus=bus,
        **kwargs,
    )
    return hook, obs


def _install_hypothesis_module(monkeypatch: pytest.MonkeyPatch, registry_cls: type) -> None:
    """把 fake ``agentnodes.apps.hypothesis`` 注入 sys.modules。

    ``store._on_goal_complete`` 对该域是 dangling-import（运行期不存在，
    ImportError → 直接跳过联动）。注入后 import 命中缓存，best-effort
    分支（store.py:1052-1079）才可达。monkeypatch 结束自动还原。
    """
    fake_mod = types.ModuleType("agentnodes.apps.hypothesis")
    fake_mod.HypothesisRegistry = registry_cls  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "agentnodes.apps.hypothesis", fake_mod)


def _save_checkpoint(base: Path, session: str, goal: str, workflow: str = "tail-wf") -> Path:
    return CheckpointStore(base_dir=base).save(
        session, goal, {"status": "running"}, {"a": {"output": "x"}}, workflow_name=workflow
    )


# ── workflow_config：校验 / 查找 / 列举 / 原子写 ─────────────────────────


class TestWorkflowConfigDefensivePaths:
    @pytest.mark.parametrize(
        ("yaml_text", "match"),
        [
            ('name: ""\nagents:\n  - id: a\ndag:\n  a: []\n', "must have a name"),
            ("name: noagents\nagents: []\ndag:\n  a: []\n", "at least one agent"),
            ("name: nodag\nagents:\n  - id: a\ndag: {}\n", "must define a DAG"),
            ("name: ghost\nagents:\n  - id: a\ndag:\n  a: [ghost]\n", "DAG references unknown agents"),
            (
                "name: negcrit\nagents:\n  - id: a\n    evidence_criterion: -1\ndag:\n  a: []\n",
                "invalid evidence_criterion",
            ),
        ],
        ids=["empty-name", "no-agents", "no-dag", "unknown-dag-ref", "negative-criterion"],
    )
    def test_validate_config_rejects_invalid_definitions(
        self, tmp_path: Path, yaml_text: str, match: str
    ):
        """契约：``_validate_config`` 的结构性非法定义一律 ValueError（workflow_config.py:323-356）。

        正向前提：合法最小定义（_VALID_WF_YAML）能通过同一入口加载成功，
        证明拒绝来自内容而非加载机制本身。
        """
        good = tmp_path / "good.yaml"
        good.write_text(_VALID_WF_YAML, encoding="utf-8")
        loaded = workflow_config.load_goal_workflow(str(good))
        assert loaded.name == "tail-valid-wf" and loaded.agents[0].id == "a"

        bad = tmp_path / "bad.yaml"
        bad.write_text(yaml_text, encoding="utf-8")
        with pytest.raises(ValueError, match=match):
            workflow_config.load_goal_workflow(str(bad))

    def test_validate_config_rejects_cyclic_dag(self, tmp_path: Path):
        """契约：环形 DAG 经 :346-347 委托 ``kernel.dag.validate_dag`` 抛 ValueError。"""
        wf = tmp_path / "cycle.yaml"
        wf.write_text(
            "name: loop\nagents:\n  - id: a\n  - id: b\ndag:\n  a: [b]\n  b: [a]\n",
            encoding="utf-8",
        )
        with pytest.raises(ValueError, match="contains a cycle"):
            workflow_config.load_goal_workflow(str(wf))

    def test_evidence_criterion_beyond_criteria_count_warns_only(self, tmp_path: Path, caplog):
        """契约：evidence_criterion 越界（>= criteria 数）只 warning，不拒绝加载（:357-361）。

        正向前提：config 正常返回且越界值原样保留——拒绝会直接抛错，warning 路径不会。
        """
        wf = tmp_path / "warn.yaml"
        wf.write_text(
            "name: warn-wf\ngoal:\n  default_criteria:\n    - c1\n    - c2\n"
            "agents:\n  - id: a\n    evidence_criterion: 5\ndag:\n  a: []\n",
            encoding="utf-8",
        )
        with caplog.at_level(logging.WARNING, logger="agentnodes.apps.goal.workflow_config"):
            config = workflow_config.load_goal_workflow(str(wf))
        assert config.agents[0].evidence_criterion == 5
        assert any("exceeds criteria count" in rec.getMessage() for rec in caplog.records)

    def test_load_resolves_workflow_from_user_workflows_dir(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        """契约：name 在预设目录未命中时回落 ``_USER_WORKFLOWS_DIR`` 查找（:293-297）。"""
        user_dir = tmp_path / "user-wfs"
        user_dir.mkdir()
        monkeypatch.setattr(workflow_config, "_USER_WORKFLOWS_DIR", user_dir)
        (user_dir / "tail_user_wf.yaml").write_text(_VALID_WF_YAML, encoding="utf-8")
        config = workflow_config.load_goal_workflow("tail_user_wf")
        assert config.name == "tail-valid-wf"
        assert len(config.agents) == 1

    def test_load_unknown_workflow_error_lists_search_dirs(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        """契约：全目录未命中 → FileNotFoundError 且消息列出全部搜索目录（:163-167）。"""
        user_dir = tmp_path / "empty-wfs"
        user_dir.mkdir()
        monkeypatch.setattr(workflow_config, "_USER_WORKFLOWS_DIR", user_dir)
        with pytest.raises(FileNotFoundError) as exc_info:
            workflow_config.load_goal_workflow("no_such_wf_xyz")
        assert str(user_dir) in str(exc_info.value)
        assert str(workflow_config._PRESETS_DIR) in str(exc_info.value)

    def test_list_goal_workflows_skips_corrupt_yaml_per_dir(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        caplog,
    ):
        """契约：单个坏 YAML 只 warning 跳过，预设/用户两目录其余条目照常列出（:244-267）。

        正向前提：好 YAML 与坏 YAML 同目录并存，结果里只有好条目、坏文件名出现在
        warning 里——证明跳过是逐文件的，而非整目录被丢弃。
        """
        presets_dir = tmp_path / "presets"
        user_dir = tmp_path / "user-wfs"
        presets_dir.mkdir()
        user_dir.mkdir()
        monkeypatch.setattr(workflow_config, "_PRESETS_DIR", presets_dir)
        monkeypatch.setattr(workflow_config, "_USER_WORKFLOWS_DIR", user_dir)
        (presets_dir / "goal_goodpreset.yaml").write_text(_VALID_WF_YAML, encoding="utf-8")
        (presets_dir / "goal_badpreset.yaml").write_text("- just\n- a list\n", encoding="utf-8")
        (user_dir / "gooduser.yaml").write_text(
            _VALID_WF_YAML.replace("name: tail-valid-wf", "name: user-good-wf"), encoding="utf-8"
        )
        (user_dir / "baduser.yaml").write_text("{ unclosed", encoding="utf-8")

        with caplog.at_level(logging.WARNING, logger="agentnodes.apps.goal.workflow_config"):
            results = workflow_config.list_goal_workflows()

        assert {r["name"] for r in results} == {"tail-valid-wf", "user-good-wf"}
        listed_paths = {r["path"] for r in results}
        assert str(presets_dir / "goal_goodpreset.yaml") in listed_paths
        assert str(user_dir / "gooduser.yaml") in listed_paths
        assert "goal_badpreset.yaml" in caplog.text
        assert "baduser.yaml" in caplog.text

    def test_save_restores_backup_when_atomic_write_fails(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        """契约：原子写失败时先用 .bak 恢复旧内容再原样重抛（:465-471）。

        正向前提：首次 save 成功落盘；第二次 save 注入写失败后，目标文件
        内容与首版逐字一致（恢复成功），且 .bak 已被 os.replace 消费。
        """
        path = tmp_path / "wf.yaml"
        workflow_config.save_goal_workflow(path, _config(name="backup-wf"))
        old_content = path.read_text(encoding="utf-8")

        def _boom(path_arg: Path, content: str, **kwargs: Any) -> Path:
            raise OSError("simulated disk full")

        monkeypatch.setattr(io_utils, "atomic_write_text", _boom)
        with pytest.raises(OSError, match="simulated disk full"):
            workflow_config.save_goal_workflow(path, _config(name="backup-wf", description="changed"))

        assert path.read_text(encoding="utf-8") == old_content
        bak_path = path.with_suffix(path.suffix + ".bak")
        assert not bak_path.exists()

    def test_branches_round_trip_through_save_and_load(self, tmp_path: Path):
        """契约：branches 随 save 写出 YAML 块（:438-447），load 归一化回 BranchConfig（:210-216）。

        正向前提：save 后的文件确实含 ``branches:`` 键；未给 reason 的分支
        经 load 后归一化为空字符串。
        """
        path = tmp_path / "branch_wf.yaml"
        config = _config(
            name="branch-wf",
            branches=[BranchConfig(condition="progress < 0.5", action="skip", target="a")],
        )
        workflow_config.save_goal_workflow(path, config)
        text = path.read_text(encoding="utf-8")
        assert "branches:" in text

        loaded = workflow_config.load_goal_workflow(str(path))
        assert len(loaded.branches) == 1
        assert loaded.branches[0].condition == "progress < 0.5"
        assert loaded.branches[0].action == "skip"
        assert loaded.branches[0].target == "a"
        assert loaded.branches[0].reason == ""


# ── workflow_hook：RunStore / 证据 / 自动完成 / metrics ───────────────────


class _ExplodingRunStore:
    def save_agent_output(self, run_id: str, agent_id: str, payload: dict) -> None:
        raise RuntimeError("run store disk full")


class _ExplodingCompletionStrategy:
    async def complete(self, context: Any) -> bool:
        raise RuntimeError("audit engine exploded")


class TestWorkflowHookDefensivePaths:
    def test_run_store_save_failure_only_warns(self, store: GoalStore, caplog):
        """契约：RunStore 保存失败只 warning，不阻断证据入库与事件发射（workflow_hook.py:260-267）。

        正向前提：证据确实入库（count==1）且 agent_complete 事件在失败之后仍发出。
        """
        goal = _goal(store)
        hook, obs = _hook(store, goal.goal_id, run_store=_ExplodingRunStore(), run_id="run-1")
        with caplog.at_level(logging.WARNING, logger="agentnodes.apps.goal.workflow_hook"):
            hook.on_agent_complete("researcher", {"answer": "a sufficiently long agent output"}, {})
        assert hook.evidence_count == 1
        assert store.count_evidence(goal.goal_id) == 1
        assert "agent_complete" in [name for name, _ in obs.events]
        assert any("RunStore save failed" in rec.getMessage() for rec in caplog.records)

    def test_collect_evidence_failure_returns_false(self, store: GoalStore, monkeypatch, caplog):
        """契约：单条证据收集失败返回 False（该条视为未满足），不影响后续（workflow_hook.py:396-411）。

        正向前提：同一 hook 在注入失败前对同一 criterion 收集成功（返回 True 且落库），
        证明 False 来自失败分支而非前置 guard。
        """
        goal = _goal(store)
        hook, _obs = _hook(store, goal.goal_id)
        assert hook._collect_evidence("researcher", "a sufficiently long agent output", 0) is True
        assert store.count_evidence(goal.goal_id) == 1

        def _boom(*args: Any, **kwargs: Any) -> None:
            raise RuntimeError("evidence pipeline exploded")

        monkeypatch.setattr(store, "append_evidence", _boom)
        with caplog.at_level(logging.WARNING, logger="agentnodes.apps.goal.workflow_hook"):
            result = hook._collect_evidence("researcher", "another sufficiently long output", 0)
        assert result is False
        assert store.count_evidence(goal.goal_id) == 1
        assert any("Evidence collection failed" in rec.getMessage() for rec in caplog.records)

    def test_auto_complete_failure_is_visible_but_not_raised(self, store: GoalStore, caplog):
        """契约：自动完成失败 error 可见（日志 + workflow_failed 事件）但 hook 内不抛（:457-467）。

        正向前提：注入抛错的 completion strategy；失败后 ``completed`` 保持
        False，goal 仍 ACTIVE，workflow_failed 事件携带异常文本。
        """
        goal = _goal(store)
        _cover_all(store, goal.goal_id)
        hook, obs = _hook(store, goal.goal_id, completion_strategy=_ExplodingCompletionStrategy())
        assert store.get_goal(goal.goal_id).status is GoalStatus.ACTIVE

        with caplog.at_level(logging.ERROR, logger="agentnodes.apps.goal.workflow_hook"):
            hook._auto_complete()

        assert hook.completed is False
        failed = [data for name, data in obs.events if name == "workflow_failed"]
        assert len(failed) == 1
        assert "audit engine exploded" in failed[0]["error"]
        assert any("Auto-completion failed" in rec.getMessage() for rec in caplog.records)
        assert store.get_goal(goal.goal_id).status is GoalStatus.ACTIVE

    def test_extract_metrics_skips_corrupt_entries(self):
        """契约：坏 JSON 输出整条跳过、不可转数值的 metric 单键跳过（workflow_hook.py:488-499）。

        正向前提：同一 results 里合法条目的指标被完整提取，绝对值断言。
        """
        results = {
            "broken_json": {"answer": "{definitely not json"},
            "non_numeric": {"output": json.dumps({"sharpe": "not-a-number"})},
            "good": {"output": json.dumps({"sharpe": 1.5, "calmar": 2.0})},
        }
        metrics = GoalWorkflowHook._extract_metrics(results)
        assert metrics == {"sharpe": 1.5, "calmar": 2.0}

    def test_meets_metric_targets_unknown_operator_is_false(self, caplog):
        """契约：未知 metric 操作符 → False + warning，不抛错（workflow_hook.py:524-527）。

        正向前提：合法操作符 ``>=`` 对同一输入返回 True，证明 False 来自
        操作符分支而非数据本身。
        """
        metrics = {"sharpe": 1.5}
        assert GoalWorkflowHook._meets_metric_targets(
            metrics, [{"name": "sharpe", "op": ">=", "value": 1.0}]
        ) is True
        with caplog.at_level(logging.WARNING, logger="agentnodes.apps.goal.workflow_hook"):
            result = GoalWorkflowHook._meets_metric_targets(
                metrics, [{"name": "sharpe", "op": "!~", "value": 1.0}]
            )
        assert result is False
        assert any("Unknown operator" in rec.getMessage() for rec in caplog.records)


# ── checkpoint_store：不完整 / 损坏 / env 覆盖 ────────────────────────────


class TestCheckpointStoreDefensivePaths:
    def test_base_dir_override_precedence(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
        """契约：base_dir 优先级 显式 arg > 规范名 env > 历史名 env（checkpoint_store.py:54-63）。

        正向前提：两级 env 同时设置时规范名优先（批 E-2 修正的历史名分支形同虚设问题）。
        """
        new_dir = tmp_path / "cp-new"
        old_dir = tmp_path / "cp-old"
        monkeypatch.setenv("AGENTNODES_CHECKPOINTS_DIR", str(new_dir))
        monkeypatch.setenv("STRATEGY_RESEARCH_CHECKPOINT_BASE_DIR", str(old_dir))

        assert CheckpointStore(base_dir=tmp_path / "cp-explicit")._base_dir == tmp_path / "cp-explicit"
        assert CheckpointStore()._base_dir == new_dir

        monkeypatch.delenv("AGENTNODES_CHECKPOINTS_DIR")
        assert CheckpointStore()._base_dir == old_dir

    @pytest.mark.parametrize(
        ("target", "mode", "message"),
        [
            ("state.json", "unlink", "Incomplete checkpoint"),
            ("layer_results.json", "unlink", "Incomplete checkpoint"),
            ("meta.json", "unlink", "Incomplete checkpoint"),
            ("state.json", "corrupt", "Failed to load checkpoint"),
        ],
    )
    def test_damaged_checkpoint_loads_none(
        self, tmp_path: Path, caplog, target: str, mode: str, message: str
    ):
        """契约：缺 state/layer_results/meta 任一或任一文件坏 JSON → warning + None
        （checkpoint_store.py:133-149）。

        正向前提：破坏前 load 返回完整 dict（三件齐全确实可载）；缺文件与
        坏 JSON 分别命中「Incomplete checkpoint」与「Failed to load
        checkpoint」两条不同的 warning。
        """
        base = tmp_path / "cps"
        cp_dir = _save_checkpoint(base, "s1", "g1")
        store = CheckpointStore(base_dir=base)
        assert store.load("s1", "g1") is not None
        assert (cp_dir / target).exists()
        if mode == "corrupt":
            (cp_dir / target).write_text("{corrupt", encoding="utf-8")
        else:
            (cp_dir / target).unlink()

        with caplog.at_level(logging.WARNING, logger="agentnodes.apps.goal.checkpoint_store"):
            assert store.load("s1", "g1") is None
        assert message in caplog.text

    def test_list_skips_corrupt_meta_but_keeps_rest(self, tmp_path: Path):
        """契约：单个 meta.json 损坏/缺失只跳过该条，其余条目照常返回（checkpoint_store.py:183-188）。

        正向前提：好条目经 save 真实落盘（meta 可解析），坏/空目录与其并存。
        """
        base = tmp_path / "cps"
        _save_checkpoint(base, "s1", "g_ok", workflow="good-wf")
        bad_dir = base / "s1" / "g_bad"
        bad_dir.mkdir(parents=True)
        (bad_dir / "meta.json").write_text("{corrupt", encoding="utf-8")
        (base / "s1" / "g_empty").mkdir()

        metas = CheckpointStore(base_dir=base).list_checkpoints("s1")
        assert len(metas) == 1
        assert metas[0]["goal_id"] == "g_ok"
        assert metas[0]["workflow_name"] == "good-wf"


# ── store：完成审计 / claim / hash / reload / goal-complete hook ──────────


class TestGoalStoreDefensivePaths:
    @pytest.mark.parametrize(
        ("result", "evidence_ids", "notes", "match"),
        [
            ("partly_done", [], "some notes", "is not satisfied"),
            ("satisfied", [], "notes", "require verified evidence"),
            ("not_applicable_user_accepted", [], "   ", "acceptance notes"),
            ("satisfied", ["ev_ghost"], "notes", "unknown evidence_id: ev_ghost"),
        ],
        ids=["bogus-result", "satisfied-without-evidence", "not-applicable-no-notes", "unknown-evidence"],
    )
    def test_completion_audit_rejects_invalid_rows(
        self,
        store: GoalStore,
        result: str,
        evidence_ids: list[str],
        notes: str,
        match: str,
    ):
        """契约：``_validate_completion_audit`` 对非法审计行逐条 ValueError（store.py:1225-1235）。

        正向前提：goal active；拒绝后事务回滚、goal 仍 active——证明拒绝发生在
        写入完成之前而非写入之后。
        """
        goal = _goal(store)
        criterion = store.list_criteria(goal.goal_id)[0]
        assert store.get_goal(goal.goal_id).status is GoalStatus.ACTIVE
        row = AuditRow(
            criterion_id=criterion.criterion_id,
            result=result,
            evidence_ids=evidence_ids,
            notes=notes,
        )
        with pytest.raises(ValueError, match=match):
            store.update_status(
                session_id="session-1",
                goal_id=goal.goal_id,
                expected_goal_id=goal.goal_id,
                status=GoalStatus.COMPLETE,
                audit=[row],
            )
        assert store.get_goal(goal.goal_id).status is GoalStatus.ACTIVE

    def test_require_claim_rejects_unknown_claim_id(self, store: GoalStore):
        """契约：证据引用不存在的 claim_id → ValueError（store.py:1200-1210）。

        正向前提：replace_goal 生成的真实 claim 先走通（evidence 落库且
        claim_id 回读一致），证明拒绝针对的是未知 claim 而非 claim 通道本身。
        """
        goal = _goal(store)
        claims = store.list_claims(goal.goal_id)
        assert len(claims) == 1
        linked = _evidence(store, goal.goal_id, claim_id=claims[0].claim_id)
        assert linked.claim_id == claims[0].claim_id

        with pytest.raises(ValueError, match="unknown claim_id: claim_ghost"):
            _evidence(store, goal.goal_id, text="ghost claim evidence", claim_id="claim_ghost")

    def test_artifact_hash_matches_returns_false_on_unreadable_path(self, tmp_path: Path):
        """契约：``_artifact_hash_matches`` 读取失败（OSError）→ False 不抛（store.py:1177-1184）。

        正向前提：真实文件 + 正确 sha256 → True（含 ``sha256:`` 前缀剥离）；
        目录路径 read_bytes 必抛 OSError，走 except 分支返回 False。
        """
        artifact = tmp_path / "artifact.txt"
        artifact.write_text("payload", encoding="utf-8")
        digest = hashlib.sha256(artifact.read_bytes()).hexdigest()
        assert GoalStore._artifact_hash_matches(artifact, f"sha256:{digest}") is True
        assert GoalStore._artifact_hash_matches(tmp_path, f"sha256:{digest}") is False
        assert GoalStore._artifact_hash_matches(artifact, None) is False

    def test_append_evidence_reload_failure_raises_runtime_error(self, store: GoalStore, monkeypatch):
        """契约：证据写库后重载失败 → RuntimeError（store.py:852-854）。

        正向前提：stub 前正常路径能写并读回（count==1）。重载在事务提交
        之后（store.py:852 位于 ``with write_transaction`` 块外），因此抛错
        前写入已持久化——直连计数应看到第二条。
        """
        goal = _goal(store)
        _evidence(store, goal.goal_id)
        assert store.count_evidence(goal.goal_id) == 1

        monkeypatch.setattr(store, "_get_evidence", lambda evidence_id: None)
        with pytest.raises(RuntimeError, match="created evidence could not be reloaded"):
            _evidence(store, goal.goal_id, text="second evidence")
        assert store.count_evidence(goal.goal_id) == 2

    def test_update_status_reload_failure_raises_runtime_error(
        self, store: GoalStore, monkeypatch: pytest.MonkeyPatch
    ):
        """契约：状态写库后重载失败 → RuntimeError（store.py:929-931）。

        正向前提：stub 的 get_goal 第一次仍返回真实 goal（guard 通过），
        只有收尾重载返回 None。重载在事务提交之后（store.py:929 位于
        ``with write_transaction`` 块外），因此写入已持久化、异常在提交后
        抛出——直连查询应读到 PAUSED。
        """
        goal = _goal(store)
        original = store.get_goal
        calls = {"count": 0}

        def _flaky_get_goal(goal_id: str) -> Any:
            calls["count"] += 1
            if calls["count"] == 1:
                return original(goal_id)
            return None

        monkeypatch.setattr(store, "get_goal", _flaky_get_goal)
        with pytest.raises(RuntimeError, match="updated goal could not be reloaded"):
            store.update_status(
                session_id="session-1",
                goal_id=goal.goal_id,
                expected_goal_id=goal.goal_id,
                status=GoalStatus.PAUSED,
            )
        assert calls["count"] == 2
        row = store._conn.execute(
            "SELECT status FROM goals WHERE goal_id = ?", (goal.goal_id,)
        ).fetchone()
        assert row["status"] == GoalStatus.PAUSED.value

    def test_complete_lite_reload_failure_raises_runtime_error(
        self, store: GoalStore, monkeypatch: pytest.MonkeyPatch
    ):
        """契约：lite 完成写库后重载失败 → RuntimeError（store.py:1025-1027）。

        正向前提：全部 criterion 已覆盖（lite 校验可过）；stub 只让收尾
        重载返回 None。重载在事务提交之后（store.py:1025 位于
        ``with write_transaction`` 块外），因此完成态已持久化——直连查询
        应读到 complete。
        """
        goal = _goal(store)
        _cover_all(store, goal.goal_id)
        original = store.get_goal
        calls = {"count": 0}

        def _flaky_get_goal(goal_id: str) -> Any:
            calls["count"] += 1
            if calls["count"] == 1:
                return original(goal_id)
            return None

        monkeypatch.setattr(store, "get_goal", _flaky_get_goal)
        with pytest.raises(RuntimeError, match="updated goal could not be reloaded"):
            store.complete_lite(
                session_id="session-1",
                goal_id=goal.goal_id,
                expected_goal_id=goal.goal_id,
            )
        assert calls["count"] == 2
        row = store._conn.execute(
            "SELECT status FROM goals WHERE goal_id = ?", (goal.goal_id,)
        ).fetchone()
        assert row["status"] == GoalStatus.COMPLETE.value

    def test_on_goal_complete_transitions_validated_hypotheses(
        self, store: GoalStore, monkeypatch: pytest.MonkeyPatch
    ):
        """契约：goal 完成时 validated/testing 的联动 hypothesis 转 monitoring（store.py:1052-1071）。

        正向前提：complete_lite 真正到达 COMPLETE；fake registry 记录到的
        更新恰好是 validated 那条，superseded 状态不被触碰（:1057 条件）。
        """
        goal = _goal(store)
        updates: list[tuple[str, str | None, str | None]] = []

        class _FakeRegistry:
            def list_by_goal(self, goal_id: str) -> list[SimpleNamespace]:
                return [
                    SimpleNamespace(hypothesis_id="h-1", status="validated", invalidation_notes=""),
                    SimpleNamespace(hypothesis_id="h-2", status="superseded", invalidation_notes=""),
                ]

            def update(self, hypothesis_id: str, **kwargs: Any) -> bool:
                updates.append((hypothesis_id, kwargs.get("status"), kwargs.get("invalidation_notes")))
                return True

        _install_hypothesis_module(monkeypatch, _FakeRegistry)
        _cover_all(store, goal.goal_id)
        done = store.complete_lite(
            session_id="session-1",
            goal_id=goal.goal_id,
            expected_goal_id=goal.goal_id,
        )
        assert done.status is GoalStatus.COMPLETE
        assert updates == [("h-1", "monitoring", f"Goal {goal.goal_id} completed")]

    def test_on_goal_complete_skips_valueerror_transition(
        self, store: GoalStore, monkeypatch: pytest.MonkeyPatch, caplog
    ):
        """契约：单条 hypothesis 迁移抛 ValueError 只 debug 跳过，goal 完成不受影响（store.py:1072-1076）。

        正向前提：COMPLETE 真实达成（complete_lite 返回终态），跳过日志可见。
        """
        goal = _goal(store)

        class _FakeRegistry:
            def list_by_goal(self, goal_id: str) -> list[SimpleNamespace]:
                return [SimpleNamespace(hypothesis_id="h-bad", status="testing", invalidation_notes="")]

            def update(self, hypothesis_id: str, **kwargs: Any) -> bool:
                raise ValueError("invalid transition")

        _install_hypothesis_module(monkeypatch, _FakeRegistry)
        _cover_all(store, goal.goal_id)
        with caplog.at_level(logging.DEBUG, logger="agentnodes.apps.goal.store"):
            done = store.complete_lite(
                session_id="session-1",
                goal_id=goal.goal_id,
                expected_goal_id=goal.goal_id,
            )
        assert done.status is GoalStatus.COMPLETE
        assert any("transition skipped" in rec.getMessage() for rec in caplog.records)

    def test_on_goal_complete_survives_registry_crash(
        self, store: GoalStore, monkeypatch: pytest.MonkeyPatch, caplog
    ):
        """契约：registry 整体崩溃只 info 吞掉，goal 完成照常提交（store.py:1077-1079）。

        正向前提：complete_lite 返回 COMPLETE——hook 的失败被隔离在
        best-effort 分支内，没有打断完成事务。
        """
        goal = _goal(store)

        class _FakeRegistry:
            def list_by_goal(self, goal_id: str) -> list[SimpleNamespace]:
                raise RuntimeError("registry backend down")

        _install_hypothesis_module(monkeypatch, _FakeRegistry)
        _cover_all(store, goal.goal_id)
        with caplog.at_level(logging.INFO, logger="agentnodes.apps.goal.store"):
            done = store.complete_lite(
                session_id="session-1",
                goal_id=goal.goal_id,
                expected_goal_id=goal.goal_id,
            )
        assert done.status is GoalStatus.COMPLETE
        assert any("Goal-complete hook failed" in rec.getMessage() for rec in caplog.records)

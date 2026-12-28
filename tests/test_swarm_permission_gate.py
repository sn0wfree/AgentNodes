"""SwarmRuntime 的 Tier 1 权限闸门回归。

覆盖上一批权限边界修复（子 Agent/grep）遗留的同型旁路：
``SwarmRuntime._execute_agent`` 构造 AgentExecutor 时把 ``ctx`` 原样传入，
从未给 ``LoopSpec.permission`` 注入 evaluator / gateway —— swarm 里的 LLM
agent 工具调用实际没有权限判定。

口径：
  * 缺少 evaluator → LLM agent 失败关闭（不派发 AgentExecutor）；
  * 注入 evaluator / gateway → 经 ``context["spec"]`` 进入子 AgentLoop，
    target 权限规则真实生效（DENY 不泄露文件内容）；
  * ``spec`` 不进提示词 Current Context。
"""
from __future__ import annotations

import json

from subagent_model_stub import install_model, make_repo

import agentnodes.kernel.agent.plugins.registry as plugin_registry
from agentnodes.foundation.llm import LLMResponse, ToolCall
from agentnodes.kernel.agent.loop.spec import LoopSpec, PermissionSpec
from agentnodes.kernel.agent.plugins.executor import (
    AgentExecutionResult,
    AgentExecutor,
)
from agentnodes.kernel.agent.plugins.plugin import AgentPlugin
from agentnodes.kernel.permission.evaluator import PermissionEvaluator
from agentnodes.kernel.permission.schema import PermissionAction, PermissionRule
from agentnodes.kernel.swarm.runtime import SwarmRuntime
from agentnodes.kernel.swarm.types import SwarmPreset
from agentnodes.kernel.workflow.types import AgentCall, AgentStatus


class _FakePluginRegistry:
    """只含一个插件的 registry 替身（避免污染全局插件表）。"""

    def __init__(self, plugin: AgentPlugin) -> None:
        self._plugin = plugin

    def get(self, _plugin_id: str) -> AgentPlugin:
        return self._plugin


def _llm_plugin(agent_id: str = "a1") -> AgentPlugin:
    return AgentPlugin(
        id=agent_id,
        name=agent_id,
        category="execution",
        description="",
        system_prompt="You are a swarm permission probe agent.",
        tools=("read",),
    )


def _preset(agent_id: str = "a1") -> SwarmPreset:
    return SwarmPreset(
        name="perm_probe",
        agents=[AgentCall(agent_name=agent_id, prompt="", context={"tools": ["read"]})],
        dag={agent_id: []},
    )


def test_llm_agent_fails_closed_without_permission_evaluator(tmp_path, monkeypatch):
    plugin = _llm_plugin()
    monkeypatch.setattr(
        plugin_registry, "get_default_registry", lambda: _FakePluginRegistry(plugin),
    )
    calls: list[bool] = []

    def unexpected_execute(self, *args, **kwargs):
        calls.append(True)
        raise AssertionError("AgentExecutor.execute called without evaluator")

    monkeypatch.setattr(AgentExecutor, "execute", unexpected_execute)

    result = SwarmRuntime().execute(_preset(), tmp_path, "task")

    payload = result.agent_results["a1"]
    assert payload.status == AgentStatus.ERROR
    assert "permission evaluator" in (payload.error or "").lower()
    assert calls == [], "缺少 evaluator 时不得派发 LLM agent"


def test_llm_agent_receives_permission_spec_through_context(tmp_path, monkeypatch):
    plugin = _llm_plugin()
    monkeypatch.setattr(
        plugin_registry, "get_default_registry", lambda: _FakePluginRegistry(plugin),
    )
    captured: dict = {}

    def capture_context(self, plugin, task, workspace, *, context=None, **kwargs):
        captured.update(context or {})
        return AgentExecutionResult(agent_id=plugin.id, status="success", output="ok")

    monkeypatch.setattr(AgentExecutor, "execute", capture_context)
    evaluator = PermissionEvaluator()
    gateway = object()

    result = SwarmRuntime(
        permission_evaluator=evaluator, permission_gateway=gateway,
    ).execute(_preset(), tmp_path, "task")

    assert result.success
    spec = captured["spec"]
    assert isinstance(spec, LoopSpec)
    assert isinstance(spec.permission, PermissionSpec)
    assert spec.permission.permission_evaluator is evaluator
    assert spec.permission.permission_gateway is gateway

    # spec / tools 都不应进入提示词
    text = AgentExecutor(_FakePluginRegistry(plugin)).build_task_text(
        plugin, "task", captured, None, None,
    )
    assert "permission_evaluator" not in text
    assert "spec" not in text


class _RecordingReadModel:
    """第一次模型调用发出 read 工具调用，之后记录收到的消息并收尾。"""

    def __init__(self) -> None:
        self.requests: list[str] = []

    def reply(self, kind: str, messages: list[dict], kwargs: dict) -> LLMResponse:
        self.requests.append(json.dumps(messages, ensure_ascii=False))
        if len(self.requests) == 1:
            return LLMResponse(
                content="",
                tool_calls=[ToolCall(
                    id="read-1", name="read",
                    arguments={"path": "strategies/seed.txt"},
                )],
                finish_reason="tool_calls",
            )
        return LLMResponse(content="done", tool_calls=[], finish_reason="stop")


def _run_read_probe(monkeypatch, tmp_path, evaluator: PermissionEvaluator):
    repo = make_repo(tmp_path)
    plugin = _llm_plugin()
    monkeypatch.setattr(
        plugin_registry, "get_default_registry", lambda: _FakePluginRegistry(plugin),
    )
    model = _RecordingReadModel()
    install_model(monkeypatch, model)
    result = SwarmRuntime(permission_evaluator=evaluator).execute(
        _preset(), repo, "读取种子文件",
    )
    return result, model


def test_llm_agent_tool_denied_by_inherited_evaluator(tmp_path, monkeypatch):
    evaluator = PermissionEvaluator()
    evaluator.add_rule(PermissionRule(
        permission="read", pattern="strategies/seed.txt",
        action=PermissionAction.DENY,
    ))

    result, model = _run_read_probe(monkeypatch, tmp_path, evaluator)

    payload = result.agent_results["a1"]
    assert payload.status == AgentStatus.SUCCESS, payload.error
    assert len(model.requests) >= 2, "LLM 工具环没有跑起来"
    assert "Permission denied" in model.requests[1]
    assert "seed-content" not in model.requests[1], "DENY 后文件内容泄露给模型"
    assert "seed-content" not in (payload.output or "")


def test_llm_agent_allowed_read_reaches_model(tmp_path, monkeypatch):
    result, model = _run_read_probe(monkeypatch, tmp_path, PermissionEvaluator())

    payload = result.agent_results["a1"]
    assert payload.status == AgentStatus.SUCCESS, payload.error
    assert len(model.requests) >= 2
    assert "seed-content" in model.requests[1], "正向对照：放行的 read 应返回内容"


def test_goal_workflow_runner_forwards_permission_to_swarm(monkeypatch):
    import asyncio
    from types import SimpleNamespace

    import agentnodes.kernel.swarm.runtime as swarm_runtime_mod
    from agentnodes.apps.goal.workflow import (
        GoalAgentConfig,
        GoalWorkflowConfig,
        GoalWorkflowGoalConfig,
        GoalWorkflowRunner,
    )
    from agentnodes.kernel.swarm.runtime import SwarmResult

    captured: dict = {}

    class _FakeRuntime:
        def __init__(self, **kwargs):
            captured.update(kwargs)

        def execute(self, preset, workspace, task, hooks):
            return SwarmResult(
                run_id="r", preset_name=preset.name, success=True,
                elapsed_s=0.0, agent_results={}, final_output="ok",
            )

    monkeypatch.setattr(swarm_runtime_mod, "SwarmRuntime", _FakeRuntime)
    store = SimpleNamespace(
        replace_goal=lambda **kwargs: SimpleNamespace(goal_id="g1"),
    )
    evaluator = PermissionEvaluator()
    gateway = object()
    config = GoalWorkflowConfig(
        name="wf", description="",
        agents=[GoalAgentConfig(id="a", prompt_file=".prompts/a.md")],
        dag={"a": []},
        goal=GoalWorkflowGoalConfig(default_criteria=["c1"]),
    )
    runner = GoalWorkflowRunner(
        config, "s1", store=store,
        permission_evaluator=evaluator, permission_gateway=gateway,
    )
    runner.launch_monitor = lambda: None

    goal_id = asyncio.run(runner.start("objective"))

    assert goal_id == "g1"
    assert captured["permission_evaluator"] is evaluator
    assert captured["permission_gateway"] is gateway

"""阶段 5 批②：真实委派 + worktree 隔离（**不** patch AgentExecutor.execute）。

验收口径取自设计 §5.3 批②：
  * 真实委托：子 agent 能 read（证 D-b 已修，工具面非空）；
  * 同一响应两个 ``isolation="worktree"``：各自在不同 lease 里写**同名文件**，
    两份内容互不覆盖，两次 tool_result 都成功；
  * 异常支：其 lease 置 failed 并保留现场，另一支不受连坐；
  * 成功支：归并走审阅闸；无审批通道时 fail-closed（零落盘 + 保留现场）。

模型见 ``tests/subagent_model_stub.py``：只换模型，委托链全部真跑。
"""

from __future__ import annotations

import json
import threading
from pathlib import Path

from subagent_model_stub import (
    ScriptedModel,
    install_model,
    make_repo,
    task_payloads_from_events,
)

from agentnodes.foundation.llm import LLMConfig, ToolCall
from agentnodes.kernel.agent.builtin_tools import build_default_registry
from agentnodes.kernel.agent.loop.core import AgentLoop
from agentnodes.kernel.agent.loop.spec import LoopSpec, PermissionSpec
from agentnodes.kernel.agent.tools.core import ToolContext
from agentnodes.kernel.agent.worktree import LeaseStore, worktree_root
from agentnodes.kernel.permission.evaluator import PermissionEvaluator
from agentnodes.kernel.permission.schema import PermissionAction, PermissionRule


def _loop(
    repo: Path,
    permission_evaluator: PermissionEvaluator | None = None,
) -> tuple[AgentLoop, list[tuple[str, dict]]]:
    if permission_evaluator is None:
        permission_evaluator = PermissionEvaluator()
        permission_evaluator.add_rule(PermissionRule(
            permission="task", pattern="*", action=PermissionAction.ALLOW,
        ))
    loop = AgentLoop(
        config=LLMConfig(api_key="sk-test"),
        registry=build_default_registry(),
        workspace=repo,
        stream_mode=False,
        max_iterations=8,
        spec=LoopSpec(permission=PermissionSpec(
            permission_evaluator=permission_evaluator,
        )),
    )
    events: list[tuple[str, dict]] = []
    loop._on_event = lambda et, data: events.append((et, data or {}))
    return loop, events


def _task(call_id: str, task: str, **extra) -> ToolCall:
    return ToolCall(id=call_id, name="task", arguments={"task": task, **extra})


def test_task_fails_closed_without_parent_permission_evaluator(tmp_path, monkeypatch):
    from agentnodes.kernel.agent.plugins.executor import AgentExecutor

    calls = []

    def unexpected_execute(*args, **kwargs):
        calls.append(True)
        raise AssertionError("child executor was dispatched")

    monkeypatch.setattr(AgentExecutor, "execute", unexpected_execute)
    task_tool = build_default_registry().get("task")
    assert task_tool is not None
    result = json.loads(task_tool.execute(
        task="untrusted child task",
        workspace=tmp_path,
        ctx=ToolContext(workspace=tmp_path),
    ))

    assert result["status"] == "error"
    assert not calls, "child executor ran without a permission evaluator"
    assert "permission evaluator" in result["error"].lower()


def test_task_passes_parent_permissions_to_child_executor(tmp_path, monkeypatch):
    from agentnodes.kernel.agent.plugins.executor import (
        AgentExecutionResult,
        AgentExecutor,
    )

    evaluator = PermissionEvaluator()
    gateway = object()
    captured = {}

    def capture_context(
        self, plugin, task, workspace, *, context=None, **kwargs
    ):
        captured.update(context or {})
        return AgentExecutionResult(
            agent_id=plugin.id, status="success", output="child complete",
        )

    monkeypatch.setattr(AgentExecutor, "execute", capture_context)
    install_model(monkeypatch, ScriptedModel())
    task_tool = build_default_registry().get("task")
    assert task_tool is not None
    result = json.loads(task_tool.execute(
        task="delegated task",
        workspace=tmp_path,
        ctx=ToolContext(
            workspace=tmp_path,
            permission_evaluator=evaluator,
            permission_gateway=gateway,
        ),
    ))

    assert result["status"] == "ok", result
    permission = captured["spec"].permission
    assert permission.permission_evaluator is evaluator
    assert permission.permission_gateway is gateway


async def test_real_child_gets_tools_and_can_read(tmp_path, monkeypatch):
    """D-b：真实委托下子 agent 的工具面非空，并且真的读到了文件。

    改动前这条路径会先在 ``_exec_llm`` 的 prompt 闸上失败（``has no prompt_file``
    ⇒ status=error、iterations=0、零工具事件）；再往后是空 registry。
    """
    repo = make_repo(tmp_path)
    model = ScriptedModel()
    model.task_calls = [_task("c1", "读取种子文件并汇报")]
    install_model(monkeypatch, model)

    loop, events = _loop(repo)
    _result = await loop.arun("委派一个读取任务")

    payload = task_payloads_from_events(events)["c1"]
    assert payload["status"] == "ok", payload
    assert payload["tool_calls_made"] == 1, payload
    assert payload["iterations"] >= 2, payload

    child_calls = [c for c in model.seen if "task" not in c["tools"]]
    assert child_calls, "子 agent 没有发起任何模型调用（委托链没跑起来）"
    assert "read" in child_calls[0]["tools"], "子 agent 的工具面是空的（D-b 回归）"
    # 嵌套委派仍然禁止：子 agent 的工具面 = 父集 - task
    assert "task" not in child_calls[0]["tools"]

    assert "seed-content" in json.dumps(events, ensure_ascii=False), (
        "子 agent 的 read 结果没有回传"
    )


async def test_real_child_inherits_parent_permission_evaluator(
    tmp_path, monkeypatch
):
    repo = make_repo(tmp_path)
    model = ScriptedModel()
    model.task_calls = [_task("c1", "读取种子文件")]
    install_model(monkeypatch, model)

    evaluator = PermissionEvaluator()
    evaluator.add_rule(PermissionRule(
        permission="task", pattern="*", action=PermissionAction.ALLOW,
    ))
    evaluator.add_rule(PermissionRule(
        permission="read", pattern="strategies/seed.txt",
        action=PermissionAction.DENY,
    ))
    loop, events = _loop(repo, permission_evaluator=evaluator)
    await loop.arun("委派读取任务")

    payload = task_payloads_from_events(events)["c1"]
    assert payload["status"] == "ok", payload
    child_calls = [call for call in model.seen if "task" not in call["tools"]]
    assert child_calls, "子 agent 没有实际运行"
    assert "seed-content" not in json.dumps(events, ensure_ascii=False)
    denied = [
        data for event, data in events
        if event == "tool.denied" and data.get("tool_name") == "read"
    ]
    assert denied, "父级 read DENY 规则未应用到子 agent"


async def test_two_worktree_children_write_same_path(tmp_path, monkeypatch):
    """两个 worktree 委派各写同名文件：内容互不覆盖，且都没落主工作区。"""
    repo = make_repo(tmp_path)
    model = ScriptedModel()
    model.child_action = "write"
    model.barrier = threading.Barrier(2)  # 串行执行会让它超时 ⇒ 真并行的判据
    model.task_calls = [
        _task("c1", "分支A：写文件", isolation="worktree", label="A"),
        _task("c2", "分支B：写文件", isolation="worktree", label="B"),
    ]
    install_model(monkeypatch, model)

    loop, events = _loop(repo)
    _result = await loop.arun("并行两个分支")

    payloads = task_payloads_from_events(events)
    assert {"c1", "c2"} <= set(payloads), payloads
    branch_a, branch_b = payloads["c1"], payloads["c2"]
    assert branch_a["status"] == "ok", branch_a
    assert branch_b["status"] == "ok", branch_b

    # 两个不同的 lease；改动清单一致（都改了自己那份 strategies/out.txt）
    assert branch_a["lease_id"] != branch_b["lease_id"]
    assert branch_a["changed_files"] == ["strategies/out.txt"]
    assert branch_b["changed_files"] == ["strategies/out.txt"]
    assert Path(branch_a["worktree"]).parent == worktree_root(repo)

    # 各自回读到的都是**自己**写的内容（互不覆盖）
    assert "from-A" in branch_a["answer"], branch_a["answer"]
    assert "from-B" in branch_b["answer"], branch_b["answer"]

    # 批③ 起：成功支要走归并审阅闸，而这条 loop 没有审批通道 ⇒ fail-closed
    # （零落盘 + 保留现场）。「成功即删」只在归并成功时成立（见
    # tests/test_worktree_merge_tool.py::TestFinishLease）。
    assert not (repo / "strategies" / "out.txt").exists()
    for branch in (branch_a, branch_b):
        assert branch["merged"] == [], branch
        assert branch["merge_status"] == "failed", branch
        assert branch["lease_retained"] is True, branch
        assert "review" in (branch["merge_error"] or ""), branch
        assert Path(branch["worktree"]).exists(), "归并没落盘 ⇒ 现场必须保留"


async def test_failed_branch_keeps_lease_and_other_branch_succeeds(
    tmp_path, monkeypatch
):
    """一支在模型层抛错：它只影响自己，lease 置 failed 并保留现场。"""
    repo = make_repo(tmp_path)
    model = ScriptedModel()
    model.child_action = "write"
    model.boom_branch = "A"
    model.task_calls = [
        _task("c1", "分支A：会失败", isolation="worktree", label="A"),
        _task("c2", "分支B：正常", isolation="worktree", label="B"),
    ]
    install_model(monkeypatch, model)

    loop, events = _loop(repo)
    _result = await loop.arun("一支失败一支正常")

    payloads = task_payloads_from_events(events)
    assert {"c1", "c2"} <= set(payloads), payloads
    assert payloads["c1"]["status"] == "error"
    assert payloads["c2"]["status"] == "ok", payloads["c2"]

    failed_lease = LeaseStore(repo).get(payloads["c1"]["lease_id"])
    assert failed_lease is not None
    assert failed_lease.status == "failed"
    assert Path(failed_lease.path).exists(), "失败支的 lease 应保留现场（等 TTL）"
    # 批③：成功支的子 agent 确实成功，但这条 loop 没有审批通道 ⇒ 归并 fail-closed，
    # 同样保留现场（改动只在 lease 里，没进主工作区）
    ok_lease = LeaseStore(repo).get(payloads["c2"]["lease_id"])
    assert ok_lease is not None and ok_lease.status == "failed"
    assert Path(ok_lease.path).exists()
    assert not (repo / "strategies" / "out.txt").exists()


async def test_default_isolation_keeps_parent_workspace(tmp_path, monkeypatch):
    """默认 isolation=none：子 agent 仍在父工作区，结果里没有 lease 字段。"""
    repo = make_repo(tmp_path)
    model = ScriptedModel()
    model.child_action = "write"
    model.task_calls = [_task("c1", "分支A：写文件")]
    install_model(monkeypatch, model)

    loop, events = _loop(repo)
    _result = await loop.arun("默认隔离")

    payload = task_payloads_from_events(events)["c1"]
    assert payload["status"] == "ok", payload
    assert "lease_id" not in payload
    assert "merged" not in payload
    assert (repo / "strategies" / "out.txt").read_text(encoding="utf-8") == "from-A"
    assert not worktree_root(repo).exists(), "默认路径不该建 lease 目录"

async def test_worktree_on_non_git_workspace_fails_closed(tmp_path, monkeypatch):
    """不是 git 仓库时 isolation=worktree **显式失败**，绝不静默回落父工作区。"""
    plain = tmp_path / "not-a-repo"
    (plain / "strategies").mkdir(parents=True)
    model = ScriptedModel()
    model.child_action = "write"
    model.task_calls = [_task("c1", "分支A：写文件", isolation="worktree")]
    install_model(monkeypatch, model)

    loop, events = _loop(plain)
    await loop.arun("在非 git 目录里要求隔离")

    payload = task_payloads_from_events(events)["c1"]
    assert payload["status"] == "error"
    assert payload["reason"] == "not_a_git_repo"
    assert "isolation=none" in payload["hint"]
    assert "无法建立隔离工作树" in payload["error"]
    # 没有静默降级：文件没被写进父工作区
    assert not (plain / "strategies" / "out.txt").exists()


async def test_turn_start_sweeps_stale_leases(tmp_path, monkeypatch):
    """保险②已接线：每轮开工前扫掉过期 lease（挂点在 LoopPrepare）。"""
    repo = make_repo(tmp_path)
    monkeypatch.setenv("AGENTNODES_WORKTREE_TTL_HOURS", "0")

    from agentnodes.kernel.agent.worktree import WorktreeCoordinator

    coordinator = WorktreeCoordinator(repo)
    lease = coordinator.acquire(session_id="s-old", label="stale")
    assert Path(lease.path).exists()

    model = ScriptedModel()  # 本轮不委派：只验证开工清扫
    install_model(monkeypatch, model)
    loop, _events = _loop(repo)
    result = await loop.arun("跑一轮什么都不委派的任务")
    assert result.answer == "parent done"

    record = LeaseStore(repo).get(lease.lease_id)
    assert record is not None and record.status == "removed", record
    assert not Path(lease.path).exists()

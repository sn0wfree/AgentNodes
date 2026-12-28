"""P1 安全类审查条目（1-1 ~ 1-4）的行为钉子。

对应 docs/design/code-logic-architecture-review-20261213.md §8 第 1 批：

- 1-1 子 agent 继承父 evaluator / gateway，父规则 deny 时子 agent 的 shell 被拒
- 1-2 空工具调用 id 与 evaluator 构造失败改拒
- 1-3 路径边界：Windows 归一化、读类工具拒绝凭据文件名、list 绝对路径被拒、
      后台命令路径走白名单
- 1-4 网络出口：去掉 verify=False；逐跳校验重定向目标与解析出的 IP

先在未修复树上以 strict xfail 钉住；修完转绿即摘标。
1-1 已在 7a0a0c73 落地，钉子的 strict xfail 应立即 XPASS（已满足）。
"""
from __future__ import annotations

import asyncio
import json
import socket

from subagent_model_stub import ScriptedModel, install_model, make_repo, task_payloads_from_events

from agentnodes.foundation.web import fetch as web_fetch
from agentnodes.kernel.agent.builtin_tools import build_default_registry
from agentnodes.kernel.agent.builtin_tools.bg_tools import RunBgCommandTool
from agentnodes.kernel.agent.builtin_tools.file_tools import ListFilesTool, ReadFileTool
from agentnodes.kernel.agent.builtin_tools.grep_tools import GrepTool
from agentnodes.kernel.agent.builtin_tools.shell_tools import register_shell_tools
from agentnodes.kernel.agent.loop.core import AgentLoop
from agentnodes.kernel.agent.loop.spec import LoopSpec, PermissionSpec
from agentnodes.kernel.agent.tools.core import BaseTool, ToolContext, ToolRegistry
from agentnodes.kernel.permission import (
    PermissionAction,
    PermissionDeniedError,
    PermissionEvaluator,
    PermissionGateway,
)
from agentnodes.kernel.permission.schema import PermissionRule


def _fake_public_dns(monkeypatch, mapping: dict[str, str] | None = None):
    overrides = mapping or {}

    def fake_getaddrinfo(host, port, *args, **kwargs):
        ip = overrides.get(str(host), "93.184.216.34")
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, 0))]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)


class _FakeResp:
    def __init__(
        self,
        status_code: int = 200,
        headers: dict | None = None,
        text: str = "",
        url: str | None = None,
    ) -> None:
        self.status_code = status_code
        self.headers = headers or {"content-type": "text/plain"}
        self.text = text
        self.url = url
        self.reason_phrase = "OK" if status_code < 400 else "Found"

    def raise_for_status(self) -> None:
        return None


# ── 1-1 子 agent 继承父 evaluator（已由 7a0a0c73 修复，预期直接 XPASS）──


class _ShellChildModel(ScriptedModel):
    def _first_tool(self, branch: str):
        from agentnodes.foundation.llm import ToolCall

        return ToolCall(
            id=f"sh-{branch}",
            name="shell",
            arguments={"command": "echo CHILD-SHELL-RAN > child_ran.txt"},
        )


async def test_1_1_child_shell_denied_by_parent_rule(tmp_path, monkeypatch):
    repo = make_repo(tmp_path)
    model = _ShellChildModel()
    model.task_calls = [_task("c1", "运行 shell")]
    install_model(monkeypatch, model)

    evaluator = PermissionEvaluator()
    evaluator.add_rule(PermissionRule(
        permission="task", pattern="*", action=PermissionAction.ALLOW,
    ))
    evaluator.add_rule(PermissionRule(
        permission="shell", pattern="*", action=PermissionAction.DENY,
    ))
    reg = build_default_registry()
    register_shell_tools(reg)
    loop = AgentLoop(
        config=__import__("agentnodes.foundation.llm", fromlist=["LLMConfig"]).LLMConfig(api_key="sk-test"),
        registry=reg,
        workspace=repo,
        stream_mode=False,
        max_iterations=8,
        spec=LoopSpec(permission=PermissionSpec(permission_evaluator=evaluator)),
    )
    events: list[tuple[str, dict]] = []
    loop._on_event = lambda et, data: events.append((et, data or {}))

    await loop.arun("委派 shell 任务")

    assert not (repo / "child_ran.txt").exists(), "父规则 deny 时子 agent 的 shell 不应执行"
    denied = [
        data for event, data in events
        if event == "tool.denied" and data.get("tool_name") == "shell"
    ]
    assert denied, "父级 shell DENY 规则未应用到子 agent"
    payload = task_payloads_from_events(events)["c1"]
    assert payload["status"] == "ok", payload


def _task(call_id: str, task: str):
    from agentnodes.foundation.llm import ToolCall

    return ToolCall(id=call_id, name="task", arguments={"task": task})


# ── 1-2 空工具调用 id / evaluator 构造失败 ────────────────────────────


class _EchoTool(BaseTool):
    name = "echo_tool"
    description = "Test echo"
    effects = frozenset({"fs"})

    def execute(self, ctx, **kwargs):
        return f"ok:{kwargs.get('msg', '')}"


def test_1_2_ask_without_tool_call_id_is_denied(tmp_path):
    gateway = PermissionGateway(rules_path=tmp_path / "perm.yaml", timeout_s=1.0)
    ctx = ToolContext(
        session_id="s1",
        permission_evaluator=gateway.evaluator,
        permission_gateway=gateway,
        tool_call_id=None,
    )
    try:
        result = asyncio.run(_EchoTool().ainvoke({"msg": "open"}, ctx=ctx))
    except PermissionDeniedError:
        return
    raise AssertionError(f"ASK 且空 tool_call_id 必须拒绝，实际返回 {result!r}")


def test_1_2_gateway_rejects_when_evaluator_construction_fails(monkeypatch):
    from agentnodes.kernel.agent.factory import chat_loop
    from agentnodes.kernel.gateway import singleton

    def boom():
        raise RuntimeError("evaluator builder boom")

    monkeypatch.setattr(chat_loop, "build_default_permission_evaluator", boom)
    singleton.reset_gateway()
    try:
        try:
            gw = singleton.get_gateway(client=object(), registry=ToolRegistry())
        except RuntimeError as exc:
            assert "fail-closed" in str(exc)
            return
        raise AssertionError(
            f"evaluator 构造失败必须拒绝构造，实际返回 evaluator={gw.controller._permission_evaluator!r}"
        )
    finally:
        singleton.reset_gateway()


def test_d2_chat_factory_wires_evaluator_even_when_gateway_given(monkeypatch):
    from agentnodes.kernel.agent.factory import chat_loop

    class _Cfg:
        provider = "test"
        model = "m"
        api_key = "sk-test"
        base_url = "https://example.invalid/v1"
        max_iterations = 3
        timeout_s = 30
        max_retries = 0
        enable_thinking = False
        model_context_tokens = 100000
        model_max_output_tokens = 4096
        compact_config = None

    monkeypatch.setattr(chat_loop, "build_default_permission_gateway", lambda: object())
    loop = chat_loop.build_chat_agent_loop(
        config=_Cfg(), session_id="s-d2", permission_gateway=object(),
    )
    assert getattr(loop, "_permission_evaluator", None) is not None


# ── 1-3 路径边界 ──────────────────────────────────────────────────────


def test_1_3_windows_env_variants_hard_denied():
    ev = PermissionEvaluator()
    for path in (".ENV", ".env.", ".env ", "sub\\.ENV", "sub/./.Env. "):
        d = ev.evaluate("read", {"path": path})
        assert d.action == PermissionAction.DENY, f"read {path!r} -> {d.action.value}"
        assert getattr(d, "hard", False), f"read {path!r} 未走 hard_deny"


def test_1_3_read_tool_rejects_windows_env_variant(tmp_path):
    (tmp_path / ".ENV").write_text("SECRET-READ-ENV=1\n", encoding="utf-8")
    out = json.loads(ReadFileTool().execute(ToolContext(workspace=tmp_path), path=".ENV"))
    assert out.get("status") == "error", f"read .ENV 应被拒，实际 {out}"
    assert "SECRET-READ-ENV" not in json.dumps(out, ensure_ascii=False)


def test_1_3_grep_skips_windows_env_variant(tmp_path):
    (tmp_path / ".ENV").write_text("OPENAI_API_KEY=SECRET-GREP-ENV\n", encoding="utf-8")
    out = json.loads(GrepTool().execute(
        ToolContext(workspace=tmp_path, permission_evaluator=PermissionEvaluator()),
        pattern="SECRET-GREP-ENV",
    ))
    assert out.get("status") == "ok", out
    assert "SECRET-GREP-ENV" not in json.dumps(out.get("matches", []), ensure_ascii=False)
    assert out.get("files_skipped", 0) >= 1


def test_1_3_list_rejects_absolute_path(tmp_path):
    (tmp_path / "a.txt").write_text("x", encoding="utf-8")
    out = json.loads(ListFilesTool().execute(
        ToolContext(workspace=tmp_path), path=str(tmp_path),
    ))
    assert out.get("status") == "error", f"list 绝对路径应被拒，实际 {out}"
    assert "entries" not in out


def test_1_3_bg_command_rejects_cwd_outside_workspace(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    out = json.loads(RunBgCommandTool().execute(
        ToolContext(workspace=ws),
        action="start",
        command="echo hi",
        cwd=str(outside),
    ))
    assert out.get("status") == "error", f"cwd 越界应被拒，实际 {out}"
    err = str(out.get("error", "")).lower()
    assert any(k in err for k in ("absolute", "workspace", "path", "root")), out


# ── 1-4 网络出口 ──────────────────────────────────────────────────────


def test_1_4_redirect_to_metadata_denied(monkeypatch):
    _fake_public_dns(monkeypatch)
    calls: list[str] = []

    def fake_get(url, **kwargs):
        calls.append(url)
        if len(calls) == 1:
            return _FakeResp(
                status_code=302,
                headers={"location": "http://169.254.169.254/latest/meta-data/"},
            )
        return _FakeResp(status_code=200, text="SECRET-METADATA")

    monkeypatch.setattr(web_fetch.httpx, "get", fake_get)
    out = json.loads(web_fetch.read_url("https://example.com/start"))
    assert out.get("status") == "error", f"重定向到 metadata 应被拒，实际 {out}"
    assert len(calls) == 1, f"不应真正请求 metadata 地址，calls={calls}"


def test_1_4_redirect_to_private_ip_denied(monkeypatch):
    _fake_public_dns(monkeypatch, {"intranet.example": "10.0.0.5"})
    calls: list[str] = []

    def fake_get(url, **kwargs):
        calls.append(url)
        if len(calls) == 1:
            return _FakeResp(
                status_code=302,
                headers={"location": "http://intranet.example/secret"},
            )
        return _FakeResp(status_code=200, text="SECRET-INTRANET")

    monkeypatch.setattr(web_fetch.httpx, "get", fake_get)
    out = json.loads(web_fetch.read_url("https://example.com/start"))
    assert out.get("status") == "error", f"重定向到内网应被拒，实际 {out}"
    assert len(calls) == 1, f"不应真正请求内网地址，calls={calls}"


def test_1_4_fetch_enables_tls_verification_and_manual_redirects(monkeypatch):
    _fake_public_dns(monkeypatch)
    seen: dict = {}

    def fake_get(url, **kwargs):
        seen["url"] = url
        seen.update(kwargs)
        return _FakeResp(status_code=200, text="ok")

    monkeypatch.setattr(web_fetch.httpx, "get", fake_get)
    out = json.loads(web_fetch.read_url("https://example.com/ok"))
    assert out.get("status") == "ok", out
    assert seen.get("verify") is not False, f"verify=False 仍在：{seen}"
    assert seen.get("follow_redirects") is False, f"必须逐跳跟随重定向：{seen}"

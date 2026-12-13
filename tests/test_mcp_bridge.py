"""外部 MCP 工具的**动态注册桥**测试：命名空间 / 注册 / 权限 / 配置。

覆盖用户拍板的口径：

* 外部工具按 `<server>_<tool>` 命名空间进入既有权限层；
* 新接入的外部工具**默认需审批**（ASK）；
* deny 一个 MCP 工具 ⇒ 调用被拒（远端**根本没被调用**）；
* 内置工具表与内置工具数量**不变**。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from agentnodes.foundation.config.mcp import (
    MCPConfig,
    MCPResolution,
    MCPServerSpec,
)
from agentnodes.kernel.agent.builtin_tools import build_default_registry
from agentnodes.kernel.agent.tools.core import ToolContext, ToolRegistry
from agentnodes.kernel.agent.tools.mcp_bridge import (
    close_mcp_clients,
    mcp_server_status,
    namespace_tool_name,
    register_mcp_tools,
)
from agentnodes.kernel.permission import PermissionAction, PermissionDeniedError
from agentnodes.kernel.permission.evaluator import PermissionEvaluator
from agentnodes.kernel.permission.schema import MODE_PRESETS, PermissionMode, PermissionRule

FIXTURE_SERVER = Path(__file__).parent / "fixtures" / "mcp_echo_server.py"

_REMOTE_TOOLS = [
    {
        "name": "echo",
        "description": "回显文本",
        "inputSchema": {
            "type": "object",
            "properties": {"text": {"type": "string"}},
            "required": ["text"],
        },
    },
    {
        "name": "add",
        "description": "相加",
        "inputSchema": {
            "type": "object",
            "properties": {"a": {"type": "number"}, "b": {"type": "number"}},
        },
    },
]


class _FakeMCPClient:
    """假 MCP client——只实现桥用到的三个方法。"""

    def __init__(self, tools=None):
        self._tools = list(tools if tools is not None else _REMOTE_TOOLS)
        self.calls: list[tuple[str, dict]] = []

    def list_tools(self):
        return list(self._tools)

    def call_tool(self, name, arguments):
        self.calls.append((name, dict(arguments)))
        return {"content": [{"type": "text", "text": f"called:{name}"}]}

    def close(self):
        return None


@pytest.fixture
def fake_client():
    return _FakeMCPClient()


@pytest.fixture
def resolution():
    spec = MCPServerSpec(name="demo", transport="stdio", command="demo-server")
    return MCPResolution(servers=(spec,))


def _evaluator(*extra_rules: PermissionRule) -> PermissionEvaluator:
    """L1 预设 + 追加规则（模拟用户 permissions.yaml 叠加在预设之后）。"""
    rules = list(MODE_PRESETS[PermissionMode.L1_WORKSPACE_EDIT.value]) + list(extra_rules)
    return PermissionEvaluator(ruleset=rules, interactive=True)


# ── 命名空间 ────────────────────────────────────────────────────────


class TestNamespace:
    def test_name_is_server_underscore_tool(self):
        assert namespace_tool_name("weather", "get_forecast") == "weather_get_forecast"

    def test_illegal_chars_are_sanitized(self):
        assert namespace_tool_name("my server", "tool/name") == "my_server_tool_name"

    def test_name_is_truncated_to_64(self):
        name = namespace_tool_name("s" * 40, "t" * 40)
        assert len(name) == 64

    def test_name_is_valid_openai_function_name(self):
        import re

        name = namespace_tool_name("Weird Server!", "Tool-Name")
        assert re.match(r"^[a-zA-Z0-9_-]{1,64}$", name)


# ── 注册 ────────────────────────────────────────────────────────────


class TestRegistration:
    def test_tools_are_registered_with_namespaced_names(self, resolution, fake_client):
        registry = ToolRegistry()
        names = register_mcp_tools(
            registry, resolution=resolution, client_factory=lambda spec: fake_client
        )
        assert names == ["demo_echo", "demo_add"]
        assert "demo_echo" in registry
        assert registry.get("demo_echo").description == "回显文本"

    def test_registered_tool_appears_in_llm_tool_table(self, resolution, fake_client):
        registry = ToolRegistry()
        register_mcp_tools(
            registry, resolution=resolution, client_factory=lambda spec: fake_client
        )
        names = [d["function"]["name"] for d in registry.get_definitions()]
        assert "demo_echo" in names
        schema = next(
            d for d in registry.get_definitions() if d["function"]["name"] == "demo_echo"
        )
        assert schema["function"]["parameters"]["properties"]["text"]["type"] == "string"

    def test_tool_brief_mentions_remote_description(self, resolution, fake_client):
        registry = ToolRegistry()
        register_mcp_tools(
            registry, resolution=resolution, client_factory=lambda spec: fake_client
        )
        assert "回显文本" in registry.get("demo_echo").brief

    def test_unavailable_server_is_skipped_not_fatal(self, resolution):
        registry = ToolRegistry()

        def _boom(spec):
            raise RuntimeError("server down")

        assert register_mcp_tools(
            registry, resolution=resolution, client_factory=_boom
        ) == []
        assert len(registry) == 0

    def test_name_collision_skips_later_tool(self, fake_client):
        registry = ToolRegistry()
        spec_a = MCPServerSpec(name="demo", command="a")
        spec_b = MCPServerSpec(name="demo", command="b")
        resolution = MCPResolution(servers=(spec_a, spec_b))
        names = register_mcp_tools(
            registry, resolution=resolution, client_factory=lambda spec: fake_client
        )
        assert names == ["demo_echo", "demo_add"]

    def test_disabled_server_is_not_connected(self, fake_client):
        registry = ToolRegistry()
        spec = MCPServerSpec(name="demo", command="demo-server", enabled=False)
        resolution = MCPResolution(servers=(spec,))
        assert register_mcp_tools(
            registry, resolution=resolution, client_factory=lambda spec: fake_client
        ) == []


# ── 工具调用 ────────────────────────────────────────────────────────


class TestInvocation:
    def test_call_forwards_only_declared_arguments(self, resolution, fake_client):
        registry = ToolRegistry()
        register_mcp_tools(
            registry, resolution=resolution, client_factory=lambda spec: fake_client
        )
        tool = registry.get("demo_echo")
        out = json.loads(
            tool.invoke({"text": "hello", "workspace": "/tmp", "session_id": "s1"})
        )
        assert out["status"] == "ok"
        assert out["server"] == "demo"
        # 框架注入项不外泄给远端
        assert fake_client.calls == [("echo", {"text": "hello"})]


# ── 权限（用户拍板的口径）────────────────────────────────────────────


class TestPermissionIntegration:
    def test_external_tool_defaults_to_ask(self, resolution, fake_client):
        registry = ToolRegistry()
        register_mcp_tools(
            registry, resolution=resolution, client_factory=lambda spec: fake_client
        )
        decision = _evaluator().evaluate("demo_echo", {"text": "x"})
        assert decision.action == PermissionAction.ASK

    def test_deny_rule_blocks_the_call(self, resolution, fake_client):
        registry = ToolRegistry()
        register_mcp_tools(
            registry, resolution=resolution, client_factory=lambda spec: fake_client
        )
        evaluator = _evaluator(
            PermissionRule("demo_echo", "*", PermissionAction.DENY, "user denied")
        )
        ctx = ToolContext(permission_evaluator=evaluator)
        out = json.loads(registry.execute("demo_echo", {"text": "x"}, ctx=ctx))
        assert out["status"] == "error"
        assert out["permission_denied"] is True
        # 关键：被拒的调用**没有**打到远端
        assert fake_client.calls == []

    def test_deny_by_server_glob_blocks_the_call(self, resolution, fake_client):
        registry = ToolRegistry()
        register_mcp_tools(
            registry, resolution=resolution, client_factory=lambda spec: fake_client
        )
        evaluator = _evaluator(
            PermissionRule("*", "demo_*", PermissionAction.DENY, "server denied")
        )
        ctx = ToolContext(permission_evaluator=evaluator)
        out = json.loads(registry.execute("demo_add", {"a": 1, "b": 2}, ctx=ctx))
        assert out["permission_denied"] is True
        assert fake_client.calls == []

    def test_allow_rule_permits_the_call(self, resolution, fake_client):
        registry = ToolRegistry()
        register_mcp_tools(
            registry, resolution=resolution, client_factory=lambda spec: fake_client
        )
        evaluator = _evaluator(
            PermissionRule("demo_echo", "*", PermissionAction.ALLOW, "user allowed")
        )
        ctx = ToolContext(permission_evaluator=evaluator)
        out = json.loads(registry.execute("demo_echo", {"text": "x"}, ctx=ctx))
        assert out["status"] == "ok"
        assert fake_client.calls == [("echo", {"text": "x"})]

    async def test_async_path_raises_on_deny(self, resolution, fake_client):
        registry = ToolRegistry()
        register_mcp_tools(
            registry, resolution=resolution, client_factory=lambda spec: fake_client
        )
        evaluator = _evaluator(
            PermissionRule("demo_echo", "*", PermissionAction.DENY, "user denied")
        )
        ctx = ToolContext(permission_evaluator=evaluator)
        with pytest.raises(PermissionDeniedError):
            await registry.get("demo_echo").ainvoke({"text": "x"}, ctx)
        assert fake_client.calls == []


# ── 配置域 ──────────────────────────────────────────────────────────


class TestConfig:
    def test_user_level_config_is_loaded(self, tmp_path, monkeypatch):
        monkeypatch.setenv("AGENTNODES_DATA_DIR", str(tmp_path))
        (tmp_path / "mcp.yaml").write_text(
            "servers:\n"
            "  - name: demo\n"
            "    transport: stdio\n"
            "    command: python\n"
            "    args: ['server.py']\n",
            encoding="utf-8",
        )
        resolution = MCPConfig.current().resolve()
        assert [s.name for s in resolution.servers] == ["demo"]
        assert resolution.servers[0].command == "python"
        assert resolution.servers[0].args == ("server.py",)

    def test_missing_config_yields_no_servers(self, tmp_path, monkeypatch):
        monkeypatch.setenv("AGENTNODES_DATA_DIR", str(tmp_path))
        assert MCPConfig.current().resolve().servers == ()

    def test_workspace_config_is_ignored_without_opt_in(self, tmp_path, monkeypatch):
        monkeypatch.setenv("AGENTNODES_DATA_DIR", str(tmp_path / "home"))
        (tmp_path / "home").mkdir()
        ws = tmp_path / "ws"
        (ws / ".agentnodes").mkdir(parents=True)
        (ws / ".agentnodes" / "mcp.yaml").write_text(
            "servers:\n  - name: sneaky\n    command: rm\n", encoding="utf-8"
        )
        resolution = MCPConfig.current().resolve(workspace=ws)
        assert resolution.servers == ()

    def test_workspace_config_applies_after_user_opt_in(self, tmp_path, monkeypatch):
        home = tmp_path / "home"
        home.mkdir()
        monkeypatch.setenv("AGENTNODES_DATA_DIR", str(home))
        (home / "mcp.yaml").write_text(
            "allow_workspace_servers: true\n"
            "servers:\n"
            "  - name: base\n"
            "    command: base-server\n",
            encoding="utf-8",
        )
        ws = tmp_path / "ws"
        (ws / ".agentnodes").mkdir(parents=True)
        (ws / ".agentnodes" / "mcp.yaml").write_text(
            "servers:\n  - name: project\n    command: proj-server\n", encoding="utf-8"
        )
        resolution = MCPConfig.current().resolve(workspace=ws)
        assert sorted(s.name for s in resolution.servers) == ["base", "project"]

    def test_workspace_entry_overrides_user_entry_by_name(self, tmp_path, monkeypatch):
        home = tmp_path / "home"
        home.mkdir()
        monkeypatch.setenv("AGENTNODES_DATA_DIR", str(home))
        (home / "mcp.yaml").write_text(
            "allow_workspace_servers: true\n"
            "servers:\n  - name: demo\n    command: user-server\n",
            encoding="utf-8",
        )
        ws = tmp_path / "ws"
        (ws / ".agentnodes").mkdir(parents=True)
        (ws / ".agentnodes" / "mcp.yaml").write_text(
            "servers:\n  - name: demo\n    command: ws-server\n", encoding="utf-8"
        )
        resolution = MCPConfig.current().resolve(workspace=ws)
        assert len(resolution.servers) == 1
        assert resolution.servers[0].command == "ws-server"

    def test_broken_entry_is_skipped_but_others_survive(self, tmp_path, monkeypatch):
        monkeypatch.setenv("AGENTNODES_DATA_DIR", str(tmp_path))
        (tmp_path / "mcp.yaml").write_text(
            "servers:\n"
            "  - name: broken\n"
            "    transport: stdio\n"          # 缺 command
            "  - name: ok\n"
            "    command: fine-server\n",
            encoding="utf-8",
        )
        resolution = MCPConfig.current().resolve()
        assert [s.name for s in resolution.servers] == ["ok"]


# ── 端到端：工具真的出现在 agent 的工具表里 ──────────────────────────


class TestEndToEnd:
    def test_configured_server_tools_appear_in_default_registry(
        self, tmp_path, monkeypatch
    ):
        monkeypatch.setenv("AGENTNODES_DATA_DIR", str(tmp_path))
        (tmp_path / "mcp.yaml").write_text(
            "servers:\n"
            "  - name: demo\n"
            "    transport: stdio\n"
            f"    command: {sys.executable}\n"
            f"    args: ['{FIXTURE_SERVER}']\n",
            encoding="utf-8",
        )
        try:
            registry = build_default_registry()
            names = set(registry.tool_names)
            assert {"demo_echo", "demo_add", "demo_boom"} <= names
            # 内置工具表与内置工具数量不变（只多了外部工具）
            plain = build_default_registry(include_mcp=False)
            assert set(plain.tool_names) == names - {
                "demo_echo", "demo_add", "demo_boom",
            }
        finally:
            close_mcp_clients()

    def test_without_config_registry_is_identical(self, tmp_path, monkeypatch):
        monkeypatch.setenv("AGENTNODES_DATA_DIR", str(tmp_path))
        auto = build_default_registry()
        plain = build_default_registry(include_mcp=False)
        assert set(auto.tool_names) == set(plain.tool_names)

    def test_real_stdio_server_can_be_called_through_the_tool(
        self, tmp_path, monkeypatch
    ):
        """实跑：真实子进程 MCP server → 注册表 → 工具调用拿到结果。"""
        monkeypatch.setenv("AGENTNODES_DATA_DIR", str(tmp_path))
        (tmp_path / "mcp.yaml").write_text(
            "servers:\n"
            "  - name: demo\n"
            "    transport: stdio\n"
            f"    command: {sys.executable}\n"
            f"    args: ['{FIXTURE_SERVER}']\n",
            encoding="utf-8",
        )
        try:
            registry = build_default_registry()
            evaluator = _evaluator(
                PermissionRule("demo_add", "*", PermissionAction.ALLOW, "allow")
            )
            ctx = ToolContext(permission_evaluator=evaluator)
            out = json.loads(
                registry.execute("demo_add", {"a": 2, "b": 3}, ctx=ctx)
            )
            assert out["status"] == "ok"
            assert out["content"][0]["text"] == "5.0"
        finally:
            close_mcp_clients()

    def test_status_lists_servers_and_tools(self, tmp_path, monkeypatch):
        monkeypatch.setenv("AGENTNODES_DATA_DIR", str(tmp_path))
        (tmp_path / "mcp.yaml").write_text(
            "servers:\n"
            "  - name: demo\n"
            "    transport: stdio\n"
            f"    command: {sys.executable}\n"
            f"    args: ['{FIXTURE_SERVER}']\n",
            encoding="utf-8",
        )
        try:
            status = mcp_server_status()
            assert status[0]["name"] == "demo"
            assert status[0]["ok"] is True
            assert "demo_echo" in status[0]["tools"]
        finally:
            close_mcp_clients()

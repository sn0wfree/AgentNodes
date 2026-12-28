"""Tests for swarm MCP execution tools: run_swarm, get_swarm_status."""

from __future__ import annotations

import json
from unittest.mock import patch

import pytest


@pytest.fixture
def server():
    from agentnodes.interfaces.mcp.server import MCPServer
    s = MCPServer()
    s.register_default_tools()
    return s


def _extract_body(result: dict) -> dict:
    if "content" in result:
        text = result["content"][0]["text"]
        return json.loads(text)
    elif "error" in result:
        return {"status": "error", "error": result["error"]}
    else:
        raise AssertionError(f"Unexpected result: {result}")


# ============================================================
# run_swarm
# ============================================================


class TestRunSwarm:
    def test_requires_preset_name(self, server):
        result = server.call_tool("run_swarm", {})
        body = _extract_body(result)
        assert body["status"] == "error"
        assert "preset_name" in body["error"].lower()

    def test_requires_workspace(self, server):
        result = server.call_tool("run_swarm", {
            "preset_name": "quant_research_team",
        })
        body = _extract_body(result)
        assert body["status"] == "error"
        assert "workspace" in body["error"].lower()

    def test_preset_not_found(self, server, tmp_path):
        result = server.call_tool("run_swarm", {
            "preset_name": "nonexistent_preset_xyz",
            "workspace": str(tmp_path),
        })
        body = _extract_body(result)
        assert body["status"] == "error"
        assert "not found" in body["error"].lower()

    def test_run_swarm_wires_default_permission_gate(self, server, tmp_path):
        """run_swarm 构造 SwarmRuntime 时必须注入权限 evaluator / gateway。"""
        from agentnodes.kernel.swarm.runtime import SwarmResult

        captured: dict = {}

        class _FakeRuntime:
            def __init__(self, **kwargs):
                captured.update(kwargs)

            def execute(self, preset, workspace, task):
                return SwarmResult(
                    run_id="perm_run_001", preset_name=preset.name,
                    success=True, elapsed_s=0.0, agent_results={},
                    final_output="ok",
                )

        with patch("agentnodes.kernel.swarm.SwarmRuntime", _FakeRuntime):
            result = server.call_tool("run_swarm", {
                "preset_name": "quant_research_team",
                "workspace": str(tmp_path),
                "task": "test task",
            })
        body = _extract_body(result)
        assert body["status"] == "ok"
        assert captured.get("permission_evaluator") is not None
        assert captured.get("permission_gateway") is not None

    def test_stores_result(self, server, tmp_path):
        """执行完成后 RunStore 应有结果。"""
        # 用 mock 避免真正调用 LLM
        with patch("agentnodes.kernel.swarm.runtime.SwarmRuntime.execute") as mock_exec:
            from agentnodes.kernel.swarm.runtime import AgentResult, SwarmResult
            from agentnodes.kernel.workflow.types import AgentStatus

            mock_exec.return_value = SwarmResult(
                run_id="test_run_001",
                preset_name="quant_research_team",
                success=True,
                elapsed_s=1.5,
                agent_results={
                    "researcher": AgentResult(
                        agent_id="researcher",
                        status=AgentStatus.SUCCESS,
                        output="test output",
                        elapsed_s=1.0,
                    ),
                },
                final_output="test output",
            )

            result = server.call_tool("run_swarm", {
                "preset_name": "quant_research_team",
                "workspace": str(tmp_path),
                "task": "test task",
            })
            body = _extract_body(result)
            assert body["status"] == "ok"
            assert body["run_id"] == "test_run_001"
            assert body["success"] is True

    def test_get_status_after_run(self, server, tmp_path):
        """run_swarm 后 get_swarm_status 应能找到。"""
        with patch("agentnodes.kernel.swarm.runtime.SwarmRuntime.execute") as mock_exec:
            from agentnodes.kernel.swarm.runtime import SwarmResult

            mock_exec.return_value = SwarmResult(
                run_id="status_test_001",
                preset_name="quant_research_team",
                success=True,
                elapsed_s=1.0,
                agent_results={},
                final_output="done",
            )

            run_result = server.call_tool("run_swarm", {
                "preset_name": "quant_research_team",
                "workspace": str(tmp_path),
            })
            run_body = _extract_body(run_result)
            assert run_body["status"] == "ok"

            # 查询状态
            status_result = server.call_tool("get_swarm_status", {
                "run_id": "status_test_001",
            })
            status_body = _extract_body(status_result)
            assert status_body["status"] == "ok"
            assert status_body["run_status"] == "completed"


# ============================================================
# get_swarm_status
# ============================================================


class TestGetSwarmStatus:
    def test_requires_run_id(self, server):
        result = server.call_tool("get_swarm_status", {})
        body = _extract_body(result)
        assert body["status"] == "error"
        assert "run_id" in body["error"].lower()

    def test_not_found(self, server):
        result = server.call_tool("get_swarm_status", {
            "run_id": "nonexistent_run_id",
        })
        body = _extract_body(result)
        assert body["status"] == "ok"
        assert body["run_status"] == "not_found"

    def test_format(self, server):
        result = server.call_tool("get_swarm_status", {
            "run_id": "test",
        })
        body = _extract_body(result)
        assert "status" in body
        assert "run_status" in body


# ============================================================
# 批1 #5（三前端一核心）：timeout 契约欺骗修复
# ============================================================


class TestRunSwarmTimeoutContract:
    def test_schema_no_timeout_advertised(self, server):
        """schema 不得再宣告 timeout——此前宣告「默认 300」但 handler
        从未使用（SwarmRuntime.execute 无超时形参），属契约欺骗。"""
        tools = {t["name"]: t for t in server.list_tools()}
        assert "run_swarm" in tools
        dumped = json.dumps(tools["run_swarm"])
        assert "timeout" not in dumped

    def test_description_does_not_promise_timeout(self, server):
        tools = {t["name"]: t for t in server.list_tools()}
        desc = tools["run_swarm"].get("description", "")
        assert "超时" not in desc

    def test_legacy_timeout_kwarg_still_accepted(self, server, tmp_path):
        """旧客户端仍传 timeout → **kwargs 吸收，行为不变
        （走 preset not found 路径即可证明不炸）。"""
        result = server.call_tool("run_swarm", {
            "preset_name": "nonexistent_preset_xyz",
            "workspace": str(tmp_path),
            "timeout": 999,
        })
        body = _extract_body(result)
        assert body["status"] == "error"
        assert "not found" in body["error"].lower()

    def test_run_swarm_success_with_legacy_timeout_kwarg(self, server, tmp_path):
        """成功路径 + legacy timeout 参数并存——**kwargs 吸收不影响结果。"""
        with patch("agentnodes.kernel.swarm.runtime.SwarmRuntime.execute") as mock_exec:
            from agentnodes.kernel.swarm.runtime import AgentResult, SwarmResult
            from agentnodes.kernel.workflow.types import AgentStatus

            mock_exec.return_value = SwarmResult(
                run_id="timeout_legacy_001",
                preset_name="quant_research_team",
                success=True,
                elapsed_s=0.5,
                agent_results={
                    "researcher": AgentResult(
                        agent_id="researcher",
                        status=AgentStatus.SUCCESS,
                        output="ok",
                        elapsed_s=0.1,
                    ),
                },
                final_output="ok",
            )
            result = server.call_tool("run_swarm", {
                "preset_name": "quant_research_team",
                "workspace": str(tmp_path),
                "task": "legacy timeout client",
                "timeout": 300,
            })
            body = _extract_body(result)
            assert body["status"] == "ok"
            assert body["run_id"] == "timeout_legacy_001"
            assert body["success"] is True

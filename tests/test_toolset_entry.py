# -*- coding: utf-8 -*-
"""命名工具集入口（阶段 3 · 批 1）：主 agent 也能按**角色名**收窄工具面。

**背景**：仓库早已有按角色分的命名工具集（``tools/toolsets.py::TOOLSETS``：
minimal / chat / explorer / coder / planner / critic / orchestrator / general），
子 agent 侧也早就接通了（``subagent_tool.py`` 把 ``toolset`` 参数转成白名单）。
**缺的是主 agent 侧**：它只认 ``allowed_tools`` 白名单列表，收不了角色名。

**钉的契约**：

1. 不传 ⇒ 工具面与今天**逐项相等**（默认路径零变化）；
2. ``toolset="explorer"`` ⇒ 每请求只带该角色集；
3. **白名单优先于角色名**（与子 agent 侧既有约定「与 tools 二选一，tools 优先」一致）；
4. 未知角色名 ⇒ **fail-safe 到 minimal**（``toolsets.py:15`` 的既有约定）；
5. 收窄只做减法 ⇒ 工具面 ⊆ 注册面（**不绕过权限闸**）。

全部用假件（不碰 provider、不碰真库）。
"""
from __future__ import annotations

from typing import Any

from agentnodes.foundation.llm import LLMConfig
from agentnodes.kernel.agent.loop.core import AgentLoop
from agentnodes.kernel.agent.loop.spec import LoopSpec
from agentnodes.kernel.agent.tools.core import ToolRegistry
from agentnodes.kernel.agent.tools.toolsets import TOOLSETS, resolve_toolset


class _FakeTool:
    """最小工具替身（registry 只要求 ``to_openai_schema`` + 名字）。"""

    def __init__(self, name: str) -> None:
        self.name = name
        self.is_readonly = True

    def to_openai_schema(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": f"{self.name} 替身",
                "parameters": {"type": "object", "properties": {}},
            },
        }


def _registry(names: list[str]) -> ToolRegistry:
    reg = ToolRegistry()
    for n in names:
        reg.register(_FakeTool(n))
    return reg


_ALL = [
    "read", "list", "grep", "edit", "write", "git_diff", "list_history",
    "websearch", "webfetch", "shell", "run_bg_command", "task", "skill",
    "list_skills", "todowrite", "show_chart", "show_report", "read_document",
    "tool_help", "budget", "read_tool_result",
]


def _loop(tmp_path, **kw) -> AgentLoop:
    return AgentLoop(
        config=LLMConfig(api_key="sk-test"),
        registry=_registry(_ALL),
        workspace=tmp_path,
        **kw,
    )


def _names(loop: AgentLoop) -> set[str]:
    return set(loop.registry._tools)


class TestToolsetEntry:
    def test_default_is_unchanged(self, tmp_path):
        """不传 toolset ⇒ 工具面与今天**逐项相等**（默认路径零变化）。"""
        loop = _loop(tmp_path)
        assert _names(loop) == set(_ALL)

    def test_named_toolset_trims_registry(self, tmp_path):
        """``toolset="explorer"`` ⇒ 只带该角色集。"""
        loop = _loop(tmp_path, toolset="explorer")
        expected = set(resolve_toolset("explorer") or [])
        assert _names(loop) == expected
        assert "read" in _names(loop)
        assert "write" not in _names(loop)

    def test_whitelist_wins_over_toolset(self, tmp_path):
        """**白名单优先于角色名**（与子 agent 侧既有约定一致）。"""
        loop = _loop(tmp_path, toolset="minimal", allowed_tools=["read", "git_diff"])
        assert _names(loop) == {"read", "git_diff"}

    def test_unknown_name_falls_back_to_minimal(self, tmp_path):
        """未知角色名 ⇒ fail-safe 到 minimal（``toolsets.py:15`` 既有约定）。"""
        loop = _loop(tmp_path, toolset="no-such-toolset")
        assert _names(loop) == set(TOOLSETS["minimal"])

    def test_trimmed_set_is_subset_of_registry(self, tmp_path):
        """收窄**只做减法** ⇒ 工具面 ⊆ 注册面（不绕过权限闸）。"""
        loop = _loop(tmp_path, toolset="coder")
        assert _names(loop) <= set(_ALL)
        assert len(_names(loop)) < len(_ALL)

    def test_spec_carries_toolset(self, tmp_path):
        """``LoopSpec`` 的 Context 段能带 toolset（spec 路径与 kwargs 路径一致）。"""
        from agentnodes.kernel.agent.loop.spec import ContextSpec

        spec = LoopSpec(context=ContextSpec(toolset="planner"))
        assert spec.context.toolset == "planner"


class TestTokenEffect:
    def test_toolset_shrinks_request_payload(self, tmp_path):
        """工具面变小 ⇒ 每请求 schema 变小（阶段 3 的核心指标）。

        用仓库自己的 token 估算器（``estimate_tokens_text``），口径与
        ``scripts/dev/tool_surface_budget.py`` 一致。
        """
        import json

        from agentnodes.foundation.utils.token_utils import estimate_tokens_text

        def _tokens(loop: AgentLoop) -> int:
            defs = loop.registry.get_definitions()
            return estimate_tokens_text(json.dumps(defs, ensure_ascii=False))

        full = _tokens(_loop(tmp_path))
        trimmed = _tokens(_loop(tmp_path, toolset="explorer"))
        assert trimmed < full, f"角色收窄后应更小：{trimmed} vs {full}"

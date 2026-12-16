"""阶段 6 批②（G9）：治理分层 + paths 作用域测试。"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from agentnodes.foundation.config.settings import EnvConfig
from agentnodes.foundation.llm import LLMConfig, ToolCall
from agentnodes.kernel.agent.loop.core import AgentLoop, LoopResult
from agentnodes.kernel.agent.prompt.governance import (
    GOVERNANCE_MARKER,
    PRECEDENCE_LINE,
    apply_governance_block,
    discover_layers,
    load_governance_block,
    render_scoped_for_tool,
    reset_warnings,
)
from agentnodes.kernel.agent.tools.core import BaseTool, ToolRegistry

_END_MARKER = "<!-- /agentnodes:governance:agents-md -->"


@pytest.fixture(autouse=True)
def _clean_warnings():
    reset_warnings()
    yield
    reset_warnings()


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))
    return path


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _enable_layers(monkeypatch) -> None:
    monkeypatch.setenv("AGENTNODES_GOVERNANCE_LAYERS_ENABLED", "1")


def _make_three_layers(tmp_path: Path) -> tuple[Path, Path, Path]:
    root = _write(tmp_path / "AGENTS.md", "# root rules\nroot-body\n")
    mid = _write(tmp_path / "sub" / "AGENTS.md", "# mid rules\nmid-body\n")
    deep = _write(tmp_path / "sub" / "deep" / "AGENTS.md", "# deep rules\ndeep-body\n")
    return root, mid, deep


# ── 开关关：逐字节不变 ─────────────────────────────────────────────


class TestSwitchOff:
    def test_switch_off_output_matches_frozen_expected_string(
        self, monkeypatch, tmp_path
    ):
        """开关关 ⇒ 与阶段 1 冻结期望串逐字节相同。"""
        raw = "规则一\n规则二\n".encode("utf-8")
        path = tmp_path / "AGENTS.md"
        path.write_bytes(raw)
        monkeypatch.setenv("AGENTNODES_GOVERNANCE_AGENTS_PATH", str(path))
        monkeypatch.delenv("AGENTNODES_GOVERNANCE_LAYERS_ENABLED", raising=False)
        monkeypatch.delenv("AGENTNODES_GOVERNANCE_MAX_BYTES", raising=False)

        # 冻结期望：sha256("规则一\n规则二\n") 硬编码；无 layer / precedence 行。
        expected = (
            "基础提示词\n\n"
            "<!-- agentnodes:governance:agents-md -->\n"
            f"source: {path}\n"
            "sha256: 89efcbc6f0c7320f38e8a80ceca426eb226dc8a065d4d710eaaeea672efa9b05\n"
            "status: FULL (20 bytes)\n"
            "规则一\n规则二\n"
            "<!-- /agentnodes:governance:agents-md -->"
        )
        assert apply_governance_block("基础提示词", workspace=tmp_path) == expected

    def test_switch_off_ignores_nested_files(self, monkeypatch, tmp_path):
        root, mid, deep = _make_three_layers(tmp_path)
        monkeypatch.setenv("AGENTNODES_GOVERNANCE_AGENTS_PATH", str(root))
        monkeypatch.delenv("AGENTNODES_GOVERNANCE_LAYERS_ENABLED", raising=False)

        block = load_governance_block(workspace=tmp_path)
        assert block is not None
        assert block.count(GOVERNANCE_MARKER) == 1
        assert "root-body" in block
        assert "mid-body" not in block
        assert "deep-body" not in block
        assert "layer:" not in block
        assert PRECEDENCE_LINE not in block

    def test_switch_off_scoped_lookup_returns_none(self, monkeypatch, tmp_path):
        _write(tmp_path / "AGENTS.md", "# root\n")
        _write(
            tmp_path / "src" / "AGENTS.md",
            "---\npaths: [\"src/**\"]\n---\nscoped-body\n",
        )
        monkeypatch.setenv("AGENTNODES_GOVERNANCE_AGENTS_PATH", "AGENTS.md")
        monkeypatch.delenv("AGENTNODES_GOVERNANCE_LAYERS_ENABLED", raising=False)

        assert render_scoped_for_tool(
            tmp_path, {"path": "src/a.py"}
        ) is None


# ── 开关开：分层渲染 ───────────────────────────────────────────────


class TestLayeredRendering:
    def test_three_layers_render_root_to_nested_order(self, monkeypatch, tmp_path):
        root, mid, deep = _make_three_layers(tmp_path)
        monkeypatch.setenv("AGENTNODES_GOVERNANCE_AGENTS_PATH", "AGENTS.md")
        _enable_layers(monkeypatch)

        block = load_governance_block(workspace=tmp_path)
        assert block is not None
        assert block.count(GOVERNANCE_MARKER) == 3
        assert block.count(_END_MARKER) == 3
        idx_root = block.index(f"source: {root}")
        idx_mid = block.index(f"source: {mid}")
        idx_deep = block.index(f"source: {deep}")
        assert idx_root < idx_mid < idx_deep

        assert "layer: root" in block
        assert block.count("layer: nested") == 2
        assert "root-body" in block and "mid-body" in block and "deep-body" in block

    def test_each_block_has_independent_source_and_sha256(
        self, monkeypatch, tmp_path
    ):
        root, mid, deep = _make_three_layers(tmp_path)
        monkeypatch.setenv("AGENTNODES_GOVERNANCE_AGENTS_PATH", "AGENTS.md")
        _enable_layers(monkeypatch)

        blocks = load_governance_block(workspace=tmp_path).split(GOVERNANCE_MARKER)[1:]
        assert len(blocks) == 3
        for block, path in zip(blocks, (root, mid, deep)):
            assert f"source: {path}" in block
            assert f"sha256: {_digest(path)}" in block
            assert "status: FULL" in block
        digests = {_digest(p) for p in (root, mid, deep)}
        assert len(digests) == 3

    def test_precedence_line_only_in_root_block(self, monkeypatch, tmp_path):
        _make_three_layers(tmp_path)
        monkeypatch.setenv("AGENTNODES_GOVERNANCE_AGENTS_PATH", "AGENTS.md")
        _enable_layers(monkeypatch)

        block = load_governance_block(workspace=tmp_path)
        assert block.count(PRECEDENCE_LINE) == 1
        first, *rest = block.split(GOVERNANCE_MARKER)[1:]
        assert PRECEDENCE_LINE in first
        for other in rest:
            assert PRECEDENCE_LINE not in other

    def test_same_file_hit_by_root_and_discovery_rendered_once(
        self, monkeypatch, tmp_path
    ):
        root = _write(tmp_path / "AGENTS.md", "# root rules\n")
        nested = _write(tmp_path / "sub" / "AGENTS.md", "# nested rules\n")
        monkeypatch.setenv("AGENTNODES_GOVERNANCE_AGENTS_PATH", str(root))
        _enable_layers(monkeypatch)

        block = load_governance_block(workspace=tmp_path)
        # 根文件同时被 AGENTS_PATH 与 workspace 发现命中 → 只渲染一次
        assert block.count(GOVERNANCE_MARKER) == 2
        assert block.count(f"source: {root}") == 1
        assert block.count(f"source: {nested}") == 1
        assert block.count("layer: root") == 1
        assert block.count("layer: nested") == 1

    def test_max_depth_limits_nested_discovery(self, monkeypatch, tmp_path):
        _write(tmp_path / "AGENTS.md", "root\n")
        _write(tmp_path / "a" / "AGENTS.md", "depth1\n")
        _write(tmp_path / "a" / "b" / "AGENTS.md", "depth2\n")
        _write(tmp_path / "a" / "b" / "c" / "AGENTS.md", "depth3\n")
        monkeypatch.setenv("AGENTNODES_GOVERNANCE_AGENTS_PATH", "AGENTS.md")
        _enable_layers(monkeypatch)

        # 默认深度 3：根 + 1/2/3 层全部发现
        default_block = load_governance_block(workspace=tmp_path)
        assert default_block.count(GOVERNANCE_MARKER) == 4

        monkeypatch.setenv("AGENTNODES_GOVERNANCE_MAX_DEPTH", "1")
        limited = load_governance_block(workspace=tmp_path)
        assert limited.count(GOVERNANCE_MARKER) == 2
        assert "depth1" in limited and "depth2" not in limited

    def test_apply_is_idempotent_when_layers_enabled(self, monkeypatch, tmp_path):
        _make_three_layers(tmp_path)
        monkeypatch.setenv("AGENTNODES_GOVERNANCE_AGENTS_PATH", "AGENTS.md")
        _enable_layers(monkeypatch)

        first = apply_governance_block("BASE", workspace=tmp_path)
        assert first.startswith("BASE\n\n")
        assert first.count(GOVERNANCE_MARKER) == 3
        second = apply_governance_block(first, workspace=tmp_path)
        assert second is first


# ── 开关开：预算超限 ───────────────────────────────────────────────


class TestLayeredBudget:
    def test_budget_drops_deepest_layer_with_dropped_status(
        self, monkeypatch, tmp_path
    ):
        root = _write(tmp_path / "AGENTS.md", "# r\n")          # 4 bytes
        mid = _write(tmp_path / "sub" / "AGENTS.md", "# m\n")   # 4 bytes
        deep = _write(tmp_path / "sub" / "deep" / "AGENTS.md", "# d1\n")  # 5 bytes
        monkeypatch.setenv("AGENTNODES_GOVERNANCE_AGENTS_PATH", "AGENTS.md")
        monkeypatch.setenv("AGENTNODES_GOVERNANCE_MAX_BYTES", "10")
        _enable_layers(monkeypatch)

        block = load_governance_block(workspace=tmp_path)
        assert block.count(GOVERNANCE_MARKER) == 3
        parts = block.split(GOVERNANCE_MARKER)[1:]
        assert "source: " + str(root) in parts[0] and "status: FULL (4 bytes)" in parts[0]
        assert "source: " + str(mid) in parts[1] and "status: FULL (4 bytes)" in parts[1]
        assert "source: " + str(deep) in parts[2]
        assert "status: DROPPED (budget)" in parts[2]
        assert "# d1" not in parts[2]
        assert f"sha256: {_digest(deep)}" in parts[2]

    def test_budget_drops_multiple_deepest_layers(self, monkeypatch, tmp_path):
        _write(tmp_path / "AGENTS.md", "# r\n")
        _write(tmp_path / "sub" / "AGENTS.md", "# m\n")
        _write(tmp_path / "sub" / "deep" / "AGENTS.md", "# d1\n")
        monkeypatch.setenv("AGENTNODES_GOVERNANCE_AGENTS_PATH", "AGENTS.md")
        monkeypatch.setenv("AGENTNODES_GOVERNANCE_MAX_BYTES", "5")
        _enable_layers(monkeypatch)

        block = load_governance_block(workspace=tmp_path)
        assert "status: FULL (4 bytes)" in block
        assert block.count("status: DROPPED (budget)") == 2
        assert "# m" not in block and "# d1" not in block

    def test_root_over_budget_is_truncated_like_legacy(
        self, monkeypatch, tmp_path
    ):
        root = _write(tmp_path / "AGENTS.md", "line1\nline2\nline3\n")
        monkeypatch.setenv("AGENTNODES_GOVERNANCE_AGENTS_PATH", "AGENTS.md")
        monkeypatch.setenv("AGENTNODES_GOVERNANCE_MAX_BYTES", "12")
        _enable_layers(monkeypatch)

        block = load_governance_block(workspace=tmp_path)
        assert "status: TRUNCATED" in block
        assert f"sha256: {_digest(root)}" in block
        assert "line1" in block
        assert "line3" not in block


# ── 开关开：paths 作用域 ────────────────────────────────────────────


class TestScopedPaths:
    def _scoped_workspace(self, tmp_path: Path) -> Path:
        _write(tmp_path / "AGENTS.md", "# root rules\n")
        return _write(
            tmp_path / "src" / "AGENTS.md",
            "---\npaths: [\"src/agentnodes/kernel/**\", \"tests/**\"]\n---\n"
            "# kernel 专用规则\n只在 kernel 生效\n",
        )

    def test_scoped_file_not_rendered_in_system_prompt(
        self, monkeypatch, tmp_path
    ):
        self._scoped_workspace(tmp_path)
        monkeypatch.setenv("AGENTNODES_GOVERNANCE_AGENTS_PATH", "AGENTS.md")
        _enable_layers(monkeypatch)

        block = load_governance_block(workspace=tmp_path)
        assert block is not None
        assert block.count(GOVERNANCE_MARKER) == 1
        assert "layer: root" in block
        assert "只在 kernel 生效" not in block
        assert "layer: scoped" not in block

    def test_scoped_rule_matches_relative_path(self, monkeypatch, tmp_path):
        scoped = self._scoped_workspace(tmp_path)
        monkeypatch.setenv("AGENTNODES_GOVERNANCE_AGENTS_PATH", "AGENTS.md")
        _enable_layers(monkeypatch)

        out = render_scoped_for_tool(
            tmp_path, {"path": "src/agentnodes/kernel/foo/bar.py"}
        )
        assert out is not None
        assert out.startswith(GOVERNANCE_MARKER)
        assert "layer: scoped" in out
        assert f"source: {scoped}" in out
        assert f"sha256: {_digest(scoped)}" in out
        assert "只在 kernel 生效" in out
        assert PRECEDENCE_LINE not in out
        assert "paths:" not in out

    def test_scoped_rule_matches_absolute_and_other_globs(
        self, monkeypatch, tmp_path
    ):
        self._scoped_workspace(tmp_path)
        monkeypatch.setenv("AGENTNODES_GOVERNANCE_AGENTS_PATH", "AGENTS.md")
        _enable_layers(monkeypatch)

        abs_target = tmp_path / "src" / "agentnodes" / "kernel" / "a.py"
        assert render_scoped_for_tool(tmp_path, {"path": str(abs_target)}) is not None
        assert render_scoped_for_tool(tmp_path, {"path": "tests/test_a.py"}) is not None
        assert render_scoped_for_tool(tmp_path, {"path": "docs/a.md"}) is None
        assert render_scoped_for_tool(tmp_path, {"path": "src/other.py"}) is None

    def test_scoped_rule_block_list_frontmatter(self, monkeypatch, tmp_path):
        _write(tmp_path / "AGENTS.md", "root\n")
        _write(
            tmp_path / "tools" / "AGENTS.md",
            "---\npaths:\n  - \"tools/**\"\n  - scripts/**\n---\n"
            "tools-scoped-body\n",
        )
        monkeypatch.setenv("AGENTNODES_GOVERNANCE_AGENTS_PATH", "AGENTS.md")
        _enable_layers(monkeypatch)

        out = render_scoped_for_tool(tmp_path, {"path": "tools/x.py"})
        assert out is not None and "tools-scoped-body" in out
        assert render_scoped_for_tool(tmp_path, {"path": "scripts/y.py"}) is not None

    def test_scoped_rule_truncated_over_budget(self, monkeypatch, tmp_path):
        _write(tmp_path / "AGENTS.md", "root\n")
        _write(
            tmp_path / "src" / "AGENTS.md",
            "---\npaths: [\"src/**\"]\n---\n" + ("long-scoped-line\n" * 10),
        )
        monkeypatch.setenv("AGENTNODES_GOVERNANCE_AGENTS_PATH", "AGENTS.md")
        monkeypatch.setenv("AGENTNODES_GOVERNANCE_MAX_BYTES", "20")
        _enable_layers(monkeypatch)

        out = render_scoped_for_tool(tmp_path, {"path": "src/a.py"})
        assert out is not None
        assert "status: TRUNCATED" in out

    def test_discover_layers_marks_scoped_layer(self, monkeypatch, tmp_path):
        self._scoped_workspace(tmp_path)
        monkeypatch.setenv("AGENTNODES_GOVERNANCE_AGENTS_PATH", "AGENTS.md")
        _enable_layers(monkeypatch)

        layers = discover_layers(workspace=tmp_path)
        assert [layer.layer for layer in layers] == ["root", "scoped"]
        assert layers[1].paths == ("src/agentnodes/kernel/**", "tests/**")


class _EchoPathTool(BaseTool):
    name = "echo_path"
    description = "echo path for scoped rules test"

    def execute(self, **kwargs):
        return json.dumps(
            {"status": "ok", "echo": str(kwargs.get("path"))},
            ensure_ascii=False,
        )


def _make_loop(tmp_path: Path) -> AgentLoop:
    registry = ToolRegistry()
    registry.register(_EchoPathTool())
    return AgentLoop(
        stream_mode=False,
        config=LLMConfig(api_key="sk-test"),
        registry=registry,
        workspace=tmp_path,
    )


class TestScopedInjectionInLoop:
    def test_tool_result_prefixed_when_target_matches(
        self, monkeypatch, tmp_path
    ):
        _write(tmp_path / "AGENTS.md", "# root rules\n")
        _write(
            tmp_path / "src" / "AGENTS.md",
            "---\npaths: [\"src/agentnodes/kernel/**\"]\n---\n"
            "只在 kernel 生效\n",
        )
        monkeypatch.setenv("AGENTNODES_GOVERNANCE_AGENTS_PATH", "AGENTS.md")
        _enable_layers(monkeypatch)
        loop = _make_loop(tmp_path)
        tc = ToolCall(
            id="c1",
            name="echo_path",
            arguments={"path": "src/agentnodes/kernel/a.py"},
        )
        out = loop._execute_tool_call(tc, LoopResult())
        content = out["content"]
        assert content.startswith(GOVERNANCE_MARKER)
        assert "layer: scoped" in content
        assert "只在 kernel 生效" in content
        assert content.index("只在 kernel 生效") < content.index("echo")

    def test_tool_result_unchanged_when_target_does_not_match(
        self, monkeypatch, tmp_path
    ):
        _write(tmp_path / "AGENTS.md", "# root rules\n")
        _write(
            tmp_path / "src" / "AGENTS.md",
            "---\npaths: [\"src/agentnodes/kernel/**\"]\n---\n"
            "只在 kernel 生效\n",
        )
        monkeypatch.setenv("AGENTNODES_GOVERNANCE_AGENTS_PATH", "AGENTS.md")
        _enable_layers(monkeypatch)
        loop = _make_loop(tmp_path)
        tc = ToolCall(id="c2", name="echo_path", arguments={"path": "docs/a.md"})
        out = loop._execute_tool_call(tc, LoopResult())
        assert GOVERNANCE_MARKER not in out["content"]
        assert "docs/a.md" in out["content"]

    def test_tool_result_unchanged_when_switch_off(self, monkeypatch, tmp_path):
        _write(tmp_path / "AGENTS.md", "# root rules\n")
        _write(
            tmp_path / "src" / "AGENTS.md",
            "---\npaths: [\"src/agentnodes/kernel/**\"]\n---\n"
            "只在 kernel 生效\n",
        )
        monkeypatch.setenv("AGENTNODES_GOVERNANCE_AGENTS_PATH", "AGENTS.md")
        monkeypatch.delenv("AGENTNODES_GOVERNANCE_LAYERS_ENABLED", raising=False)
        loop = _make_loop(tmp_path)
        tc = ToolCall(
            id="c3",
            name="echo_path",
            arguments={"path": "src/agentnodes/kernel/a.py"},
        )
        out = loop._execute_tool_call(tc, LoopResult())
        assert GOVERNANCE_MARKER not in out["content"]


# ── 配置声明 ───────────────────────────────────────────────────────


class TestGovernanceLayerSettings:
    def test_new_settings_declared_with_defaults(self):
        table = EnvConfig.ENV_TABLE
        enabled = table["AGENTNODES_GOVERNANCE_LAYERS_ENABLED"]
        assert enabled.kind == "bool"
        assert enabled.default is False
        depth = table["AGENTNODES_GOVERNANCE_MAX_DEPTH"]
        assert depth.kind == "int"
        assert depth.default == 3

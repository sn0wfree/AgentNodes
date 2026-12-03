"""组合工具（combo）门禁（P3-6 补测批 · 2026-12-03）。

依据：``docs/design/test-coverage-audit-and-plan-20261203.md`` §5-P3。

**为什么补这里**：``kernel/agent/plugins/combo.py`` 实测覆盖 55.4%
（138 语句 / 53 未覆盖）。组合工具是**工作流节点依赖**的能力：一份声明式
配置（``workspace/tools/combo/*.yml``）被实例化成「对 LLM 是一个原子工具、
内部按 steps 依次调子工具」的复合体。

它的语义里有几条**改错就静默出错**的规则，值得钉死：

- **参数映射**（``input.*`` 引输入、``stepN.*`` 引前一步结果）：映射错了
  不会报错，只会传错值；
- **中间结果不进上下文**：正常路径只返回最后一步的关键输出（组合工具的
  设计前提——否则 N 步就把上下文撑爆）；
- **错误定位**：子工具失败要**完整透传**并标注 ``combo_step`` /
  ``combo_tool``（否则模型只知道「失败了」，不知道是哪一步）；
- **配置非法要跳过而不是崩**：一个坏 yml 不该让整个工具集加载失败；
- **嵌套深度 = 1**：组合工具不能引用另一个组合工具（否则组合套组合，
  说明书与上下文都不可控）。

诚实边界：不覆盖真实子工具的副作用（那是子工具自己的事），只覆盖组合层
的编排语义。
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from agentnodes.kernel.agent.plugins.combo import (
    ComboConfigError,
    CompositeTool,
    _resolve_param,
    _validate_config,
    load_combo_tools,
)
from agentnodes.kernel.agent.tools.core import BaseTool, ToolRegistry

# ── 假件 ─────────────────────────────────────────────────────────────


class _FakeTool(BaseTool):
    """返回固定 JSON 的假工具。"""

    name = "fake"
    description = "fake tool"
    parameters: dict = {}

    def __init__(self, name: str, payload: Any = None, *, effects=()):
        super().__init__()
        self.name = name
        self.payload = payload if payload is not None else {"status": "ok"}
        self.effects = frozenset(effects)
        self.calls: list[dict] = []

    def execute(self, ctx: Any, **inputs: Any) -> str:
        self.calls.append(inputs)
        return json.dumps(self.payload, ensure_ascii=False)


class _SchemaTool(_FakeTool):
    """带 schema 的假工具（供输入类型推断）。"""

    def __init__(self, name: str, schema: dict, payload: Any = None):
        super().__init__(name, payload)
        self._schema = schema

    def to_openai_schema(self) -> dict:
        return {"function": {"parameters": self._schema}}


def _registry(*tools: BaseTool) -> ToolRegistry:
    reg = ToolRegistry()
    for t in tools:
        reg.register(t)
    return reg


# ── 1. 参数映射 ─────────────────────────────────────────────────────


class TestResolveParam:
    def test_input_reference(self):
        assert _resolve_param("input.path", {"path": "a.txt"}, []) == "a.txt"

    def test_nested_input_reference(self):
        assert _resolve_param("input.a.b", {"a": {"b": 7}}, []) == 7

    def test_missing_input_reference_raises(self):
        with pytest.raises(KeyError, match="missing reference"):
            _resolve_param("input.nope", {}, [])

    def test_step_reference_uses_previous_result(self):
        """``stepN.result.<path>``（文档口径，见 agent-tools-reference.md）。"""
        results = [{"rows": [1, 2]}]
        assert _resolve_param("step1.result.rows", {}, results) == [1, 2]

    def test_step_index_is_one_based(self):
        results = [{"x": "first"}, {"x": "second"}]
        assert _resolve_param("step1.result.x", {}, results) == "first"
        assert _resolve_param("step2.result.x", {}, results) == "second"

    def test_out_of_range_step_reference_falls_back_to_literal(self):
        """引用不存在的步骤 → 透传原值（不抛）。"""
        assert _resolve_param("step9.result.x", {}, [{"x": 1}]) == "step9.result.x"

    def test_two_part_step_reference_is_not_a_reference(self):
        """``stepN.<path>``（少一段）不是引用语法 → 当字面量透传。"""
        assert _resolve_param("step1.rows", {}, [{"rows": [1]}]) == "step1.rows"

    def test_literal_strings_pass_through(self):
        assert _resolve_param("literal", {}, []) == "literal"

    def test_non_string_values_pass_through(self):
        assert _resolve_param(42, {}, []) == 42
        assert _resolve_param(True, {}, []) is True
        assert _resolve_param(None, {}, []) is None

    def test_list_and_dict_are_resolved_recursively(self):
        out = _resolve_param(
            {"a": ["input.x", 1], "b": {"c": "input.y"}},
            {"x": "vx", "y": "vy"},
            [],
        )
        assert out == {"a": ["vx", 1], "b": {"c": "vy"}}


# ── 2. 构造：输入参数收集与类型推断 ────────────────────────────────


class TestCompositeToolConstruction:
    def test_collects_input_params_from_steps(self):
        t1 = _FakeTool("t1")
        combo = CompositeTool(
            name="combo", description="d", category="组合",
            steps=[
                {"tool": "t1", "params": {"path": "input.path"}},
                {"tool": "t1", "params": {"other": "input.other"}},
            ],
            registry=_registry(t1),
        )
        assert set(combo.parameters["properties"]) == {"path", "other"}
        assert combo.parameters["required"] == ["path", "other"]

    def test_infers_param_type_from_subtool_schema(self):
        t1 = _SchemaTool("t1", {
            "type": "object",
            "properties": {"count": {"type": "integer"}},
        })
        combo = CompositeTool(
            name="combo", description="d", category="组合",
            steps=[{"tool": "t1", "params": {"count": "input.count"}}],
            registry=_registry(t1),
        )
        assert combo.parameters["properties"]["count"]["type"] == "integer"

    def test_unknown_tool_falls_back_to_string_type(self):
        combo = CompositeTool(
            name="combo", description="d", category="组合",
            steps=[{"tool": "missing", "params": {"x": "input.x"}}],
            registry=_registry(),
        )
        assert combo.parameters["properties"]["x"]["type"] == "string"

    def test_effects_are_unioned_from_subtools(self):
        t1 = _FakeTool("t1", effects={"fs"})
        t2 = _FakeTool("t2", effects={"db"})
        combo = CompositeTool(
            name="combo", description="d", category="组合",
            steps=[
                {"tool": "t1", "params": {}},
                {"tool": "t2", "params": {}},
            ],
            registry=_registry(t1, t2),
        )
        assert combo.effects == frozenset({"fs", "db"})

    def test_spec_doc_lists_steps_and_inputs(self):
        t1 = _FakeTool("t1")
        combo = CompositeTool(
            name="combo", description="组合说明", category="组合",
            steps=[{"tool": "t1", "params": {"path": "input.path"}}],
            registry=_registry(t1),
        )
        doc = combo.__doc__ or ""
        assert "组合说明" in doc
        assert "t1" in doc
        assert "path" in doc


# ── 3. 执行：编排语义 ───────────────────────────────────────────────


class TestCompositeToolExecute:
    def test_runs_steps_in_order_and_returns_last_payload(self):
        t1 = _FakeTool("t1", {"status": "ok", "value": 1})
        t2 = _FakeTool("t2", {"status": "ok", "value": 2})
        combo = CompositeTool(
            name="combo", description="d", category="组合",
            steps=[
                {"tool": "t1", "params": {}},
                {"tool": "t2", "params": {}},
            ],
            registry=_registry(t1, t2),
        )
        out = json.loads(combo.execute(ctx=None))
        assert out["value"] == 2
        assert len(t1.calls) == 1 and len(t2.calls) == 1

    def test_input_mapping_is_passed_to_subtool(self):
        t1 = _FakeTool("t1")
        combo = CompositeTool(
            name="combo", description="d", category="组合",
            steps=[{"tool": "t1", "params": {"path": "input.path"}}],
            registry=_registry(t1),
        )
        combo.execute(ctx=None, path="a.txt")
        assert t1.calls[0]["path"] == "a.txt"

    def test_step_output_feeds_next_step_params(self):
        t1 = _FakeTool("t1", {"status": "ok", "rows": [1, 2]})
        t2 = _FakeTool("t2")
        combo = CompositeTool(
            name="combo", description="d", category="组合",
            steps=[
                {"tool": "t1", "params": {}},
                {"tool": "t2", "params": {"rows": "step1.result.rows"}},
            ],
            registry=_registry(t1, t2),
        )
        combo.execute(ctx=None)
        assert t2.calls[0]["rows"] == [1, 2]

    def test_unregistered_tool_is_located(self):
        combo = CompositeTool(
            name="combo", description="d", category="组合",
            steps=[{"tool": "ghost", "params": {}}],
            registry=_registry(),
        )
        out = json.loads(combo.execute(ctx=None))
        assert out["status"] == "error"
        assert out["combo_step"] == 1
        assert out["combo_tool"] == "ghost"

    def test_missing_mapping_reference_is_located(self):
        t1 = _FakeTool("t1")
        combo = CompositeTool(
            name="combo", description="d", category="组合",
            steps=[{"tool": "t1", "params": {"x": "input.absent"}}],
            registry=_registry(t1),
        )
        out = json.loads(combo.execute(ctx=None))
        assert out["status"] == "error"
        assert out["combo_step"] == 1
        assert "fix" in out, "映射缺失必须给出可操作提示"

    def test_subtool_error_is_passed_through_with_location(self):
        t1 = _FakeTool("t1", {"status": "error", "error": "子工具炸了"})
        combo = CompositeTool(
            name="combo", description="d", category="组合",
            steps=[{"tool": "t1", "params": {}}],
            registry=_registry(t1),
        )
        out = json.loads(combo.execute(ctx=None))
        assert out["status"] == "error"
        assert out["error"] == "子工具炸了"
        assert out["combo"] == "combo"
        assert out["combo_step"] == 1

    def test_non_json_output_is_reported(self):
        class _TextTool(_FakeTool):
            def execute(self, ctx: Any, **inputs: Any) -> str:
                return "不是 JSON"

        combo = CompositeTool(
            name="combo", description="d", category="组合",
            steps=[{"tool": "t1", "params": {}}],
            registry=_registry(_TextTool("t1")),
        )
        out = json.loads(combo.execute(ctx=None))
        assert out["status"] == "error"
        assert "non-JSON" in out["error"]

    def test_with_summary_lists_steps(self):
        t1 = _FakeTool("t1", {"status": "ok"})
        combo = CompositeTool(
            name="combo", description="d", category="组合",
            steps=[{"tool": "t1", "params": {}}],
            registry=_registry(t1),
            with_summary=True,
        )
        out = json.loads(combo.execute(ctx=None))
        assert out["combo_summary"] == [{"step": 1, "tool": "t1"}]


# ── 4. 配置校验与加载 ───────────────────────────────────────────────


class TestComboConfig:
    def test_missing_name_is_rejected(self, tmp_path):
        with pytest.raises(ComboConfigError, match="missing 'name'"):
            _validate_config({"steps": []}, tmp_path / "c.yml")

    def test_missing_steps_is_rejected(self, tmp_path):
        with pytest.raises(ComboConfigError, match="missing/empty 'steps'"):
            _validate_config({"name": "c"}, tmp_path / "c.yml")

    def test_step_without_tool_is_rejected(self, tmp_path):
        with pytest.raises(ComboConfigError, match="missing 'tool'"):
            _validate_config(
                {"name": "c", "steps": [{"params": {}}]}, tmp_path / "c.yml",
            )

    def test_step_without_params_is_rejected(self, tmp_path):
        with pytest.raises(ComboConfigError, match="missing 'params'"):
            _validate_config(
                {"name": "c", "steps": [{"tool": "t"}]}, tmp_path / "c.yml",
            )

    def test_valid_config_passes(self, tmp_path):
        _validate_config(
            {"name": "c", "steps": [{"tool": "t", "params": {}}]},
            tmp_path / "c.yml",
        )


class TestLoadComboTools:
    def _write(self, workspace, name: str, body: str):
        d = workspace / "tools" / "combo"
        d.mkdir(parents=True, exist_ok=True)
        (d / name).write_text(body, encoding="utf-8")

    def test_missing_dir_returns_zero(self, tmp_path):
        assert load_combo_tools(tmp_path, ToolRegistry()) == 0

    def test_loads_valid_combo(self, tmp_path):
        self._write(tmp_path, "c.yml", (
            "name: my_combo\n"
            "description: 组合\n"
            "steps:\n"
            "  - tool: t1\n"
            "    params: {}\n"
        ))
        reg = _registry(_FakeTool("t1"))
        assert load_combo_tools(tmp_path, reg) == 1
        assert reg.get("my_combo") is not None

    def test_invalid_config_is_skipped_not_fatal(self, tmp_path):
        """一个坏 yml 不该让整个工具集加载失败。"""
        self._write(tmp_path, "bad.yml", "steps: []\n")
        self._write(tmp_path, "good.yml", (
            "name: my_combo\n"
            "steps:\n"
            "  - tool: t1\n"
            "    params: {}\n"
        ))
        reg = _registry(_FakeTool("t1"))
        assert load_combo_tools(tmp_path, reg) == 1
        assert reg.get("my_combo") is not None

    def test_nested_composite_is_rejected(self, tmp_path):
        """嵌套深度 = 1：组合工具不能引用另一个组合工具。"""
        self._write(tmp_path, "a.yml", (
            "name: combo_a\n"
            "steps:\n"
            "  - tool: t1\n"
            "    params: {}\n"
        ))
        self._write(tmp_path, "b.yml", (
            "name: combo_b\n"
            "steps:\n"
            "  - tool: combo_a\n"
            "    params: {}\n"
        ))
        reg = _registry(_FakeTool("t1"))
        assert load_combo_tools(tmp_path, reg) == 1, "combo_b 必须被拒"
        assert reg.get("combo_b") is None


if __name__ == "__main__":  # pragma: no cover
    pytest.main([__file__, "-q"])

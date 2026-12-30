"""三层配置盘点（批 0）：声明完整性、快照一致与 fail-closed 防线。

对应规格：``docs/design/foundation-param-layers-20261207.md``（批 0）。
本批只加 ``layer`` 元数据与盘点/门禁，**零行为变化**。
"""
from __future__ import annotations

import dataclasses
import json
import logging
from dataclasses import dataclass
from pathlib import Path

import pytest

from agentnodes.foundation import compact_config
from agentnodes.foundation.compact_config import PROPOSABLE_COMPACTION_FIELDS, CompactConfig
from agentnodes.foundation.config import layers
from agentnodes.foundation.config.config_hub import GatewayConfig, MailboxConfig, PlatformConfig
from agentnodes.foundation.config.mcp import MCPConfig
from agentnodes.foundation.config.paths import PathsConfig
from agentnodes.foundation.config.settings import LAYERS, EnvConfig, Setting
from agentnodes.foundation.llm.config import LLMConfig

ROOT = Path(__file__).resolve().parents[1]
BASELINE = ROOT / "tests" / "baselines" / "config_layers.json"


def _baseline() -> dict:
    return json.loads(BASELINE.read_text(encoding="utf-8"))


def test_live_inventory_matches_baseline_snapshot():
    """实跑盘点必须与提交的快照逐项一致（改数字必须显式改快照）。"""
    live = layers.snapshot()
    base = _baseline()
    assert layers.diff_snapshot(live, base) == []
    assert live == base


def test_snapshot_totals_are_internally_consistent():
    snap = _baseline()
    assert snap["total"] == len(snap["items"])
    assert sum(snap["by_layer"].values()) == snap["total"]
    assert sum(snap["by_domain"].values()) == snap["total"]
    for domain, counts in snap["by_domain_layer"].items():
        assert set(counts) == set(LAYERS)
        assert sum(counts.values()) == snap["by_domain"][domain]


def test_setting_layer_is_required_without_default():
    field = {f.name: f for f in dataclasses.fields(Setting)}["layer"]
    assert field.default is dataclasses.MISSING
    assert field.default_factory is dataclasses.MISSING
    with pytest.raises(TypeError):
        Setting(name="X", kind="str")  # type: ignore[call-arg]
    with pytest.raises(ValueError):
        Setting("X", "str", "not-a-layer")  # type: ignore[arg-type]
    assert Setting("X", "str", "platform").layer == "platform"


def test_setting_factories_require_keyword_only_layer():
    for factory, args in [
        (Setting.of_str, ("X", "paths", "")),
        (Setting.of_int, ("X", "paths", 1)),
        (Setting.of_float, ("X", "paths", 1.0)),
        (Setting.of_bool, ("X", "paths", False)),
        (Setting.of_flag, ("X", "paths")),
    ]:
        with pytest.raises(TypeError):
            factory(*args)  # type: ignore[call-arg]
        s = factory(*args, layer="agent")
        assert s.layer == "agent"
    with pytest.raises(ValueError):
        Setting.of_str("X", "paths", "", layer="bogus")  # type: ignore[arg-type]


def test_env_layer_distribution_and_validity():
    table = EnvConfig.ENV_TABLE
    assert len(table) == 84
    assert all(s.layer in LAYERS for s in table.values())
    snapshot = layers.snapshot()
    assert snapshot["by_domain"]["env"] == 84
    assert snapshot["by_domain_layer"]["env"] == {
        "platform": 54, "agent": 30, "gene": 0,
    }
    # gene 语义域标签的两条 env 按「部署者手改、启动期固定」判据归 platform
    assert table["AGENTNODES_RSI_ROLE"].domain == "gene"
    assert table["AGENTNODES_RSI_ROLE"].layer == "platform"
    assert table["AGENTNODES_RSI_TOOLSET"].layer == "platform"


def test_domain_class_layers_are_declared():
    assert PathsConfig.LAYER == "platform"
    assert PlatformConfig.LAYER == "platform"
    assert GatewayConfig.LAYER == "platform"
    assert MailboxConfig.LAYER == "platform"
    assert MCPConfig.LAYER == "platform"
    assert LLMConfig.LAYER == "platform"
    assert CompactConfig.LAYER == "platform"
    layers.validate_domain_classes()
    layers.validate_setting_layer_required()


def test_llm_exceptions_and_container():
    assert LLMConfig.LAYER_EXCEPTIONS == {
        "model": "agent",
        "provider": "agent",
        "max_iterations": "agent",
        "agent_max_iterations": "agent",
        "model_context_tokens": "agent",
        "model_max_output_tokens": "agent",
        "model_supports_vision": "agent",
        "model_supports_reasoning": "agent",
    }
    assert LLMConfig.CONTAINER_FIELDS == frozenset({"compact_config"})
    field_names = {f.name for f in dataclasses.fields(LLMConfig)}
    assert set(LLMConfig.LAYER_EXCEPTIONS) <= field_names
    assert "compact_config" not in LLMConfig.LAYER_EXCEPTIONS
    snap = _baseline()
    assert snap["by_domain"]["llm"] == 27
    assert snap["by_domain_layer"]["llm"] == {"platform": 19, "agent": 8, "gene": 0}


def test_compact_exceptions_derive_from_proposable_constant():
    assert CompactConfig.LAYER_EXCEPTIONS == {
        name: "gene" for name in PROPOSABLE_COMPACTION_FIELDS
    }
    assert set(PROPOSABLE_COMPACTION_FIELDS) == {
        "tail_turns", "preserve_recent_tokens", "quality_decay", "summary_template",
    }
    snap = _baseline()
    assert snap["by_domain"]["compact"] == 25
    assert snap["by_domain_layer"]["compact"] == {"platform": 21, "agent": 0, "gene": 4}
    # 常量仍可从 compact_config 模块与类型引用处取到
    assert compact_config.PROPOSABLE_COMPACTION_FIELDS is PROPOSABLE_COMPACTION_FIELDS


def test_platform_counts_leaf_fields_only():
    assert PlatformConfig.CONTAINER_FIELDS == frozenset({"gateway", "mailbox"})
    assert PlatformConfig.SECTIONS == {"gateway": GatewayConfig, "mailbox": MailboxConfig}
    assert len(dataclasses.fields(GatewayConfig)) == 4
    assert len(dataclasses.fields(MailboxConfig)) == 5
    snap = _baseline()
    assert snap["by_domain"]["platform"] == 9
    assert snap["by_domain_layer"]["platform"] == {"platform": 9, "agent": 0, "gene": 0}
    assert "platform:gateway.workers" in snap["items"]
    assert "platform:mailbox.cap" in snap["items"]
    assert "platform:gateway" not in snap["items"]


def test_mcp_top_level_keys_counted_once_each():
    assert MCPConfig.LAYER == "platform"
    assert set(MCPConfig.TOP_LEVEL_KEYS) == {"allow_workspace_servers", "servers"}
    snap = _baseline()
    assert snap["by_domain"]["mcp"] == 2
    assert snap["items"]["mcp:servers"] == "platform"
    assert snap["items"]["mcp:allow_workspace_servers"] == "platform"
    source = (ROOT / "src/agentnodes/foundation/config/mcp.py").read_text(encoding="utf-8")
    assert "allow_workspace_servers" in source
    assert 'user_data.get("servers")' in source


def test_asset_schema_governance_paths_is_gene_with_warn_policy():
    specs = [s for s in layers.ASSET_SCHEMAS if s.asset == "governance_frontmatter"]
    assert len(specs) == 1
    spec = specs[0]
    assert spec.field == "paths"
    assert spec.layer == "gene"
    assert spec.allowed_keys == ("paths",)
    assert spec.unknown_policy == "warn"
    assert layers.allowed_asset_keys("governance_frontmatter") == ("paths",)
    assert layers.unknown_asset_keys("governance_frontmatter", ["paths", "owner"]) == ["owner"]
    snap = _baseline()
    assert snap["items"]["asset_schema:governance_frontmatter.paths"] == "gene"


def test_governance_frontmatter_unknown_key_warns_only(tmp_path, caplog):
    from agentnodes.kernel.agent.prompt import governance

    path = tmp_path / "AGENTS.md"
    path.write_text(
        '---\npaths: ["src/**"]\nowner: me\n---\nbody\n', encoding="utf-8"
    )
    governance.reset_warnings()
    try:
        with caplog.at_level(
            logging.WARNING, logger="agentnodes.kernel.agent.prompt.governance"
        ):
            layer = governance._read_layer(path, layer=governance.LAYER_ROOT, depth=0)
    finally:
        governance.reset_warnings()
    assert layer is not None
    assert layer.layer == governance.LAYER_SCOPED
    assert layer.paths == ("src/**",)
    assert layer.body.strip() == "body"
    assert any("unknown keys" in rec.getMessage() for rec in caplog.records)
    assert any("owner" in rec.getMessage() for rec in caplog.records)


def test_governance_frontmatter_without_unknown_keys_has_no_warning(tmp_path, caplog):
    from agentnodes.kernel.agent.prompt import governance

    path = tmp_path / "AGENTS.md"
    path.write_text('---\npaths: ["src/**"]\n---\nbody\n', encoding="utf-8")
    governance.reset_warnings()
    try:
        with caplog.at_level(
            logging.WARNING, logger="agentnodes.kernel.agent.prompt.governance"
        ):
            layer = governance._read_layer(path, layer=governance.LAYER_ROOT, depth=0)
    finally:
        governance.reset_warnings()
    assert layer is not None
    assert not any("unknown keys" in rec.getMessage() for rec in caplog.records)


def test_session_default_budget_registered_as_agent_layer():
    from agentnodes.kernel.orchestration import budget_gate

    assert budget_gate.DEFAULT_SESSION_BUDGET_LAYER == "agent"
    assert budget_gate.DEFAULT_SESSION_BUDGET.max_tokens == 200_000
    assert budget_gate.DEFAULT_SESSION_BUDGET.max_llm_calls == 200
    assert budget_gate.DEFAULT_SESSION_BUDGET.wallclock_seconds == 1800.0
    items = [item for item in layers.STATIC_ITEMS if item.id == "DEFAULT_SESSION_BUDGET"]
    assert len(items) == 1
    assert items[0].layer == "agent"
    snap = _baseline()
    assert snap["items"]["static:DEFAULT_SESSION_BUDGET"] == "agent"


def test_dataclass_domain_fails_closed_without_layer():
    @dataclass(frozen=True)
    class NoLayer:
        value: int = 1

    with pytest.raises(layers.LayerConfigError, match="missing class-level LAYER|LAYER"):
        layers._dataclass_field_layers(NoLayer)


def test_dataclass_domain_fails_closed_on_bad_exception_or_conflict():
    @dataclass(frozen=True)
    class UnknownException:
        LAYER = "platform"
        LAYER_EXCEPTIONS = {"nope": "agent"}
        value: int = 1

    with pytest.raises(layers.LayerConfigError, match="unknown field"):
        layers._dataclass_field_layers(UnknownException)

    @dataclass(frozen=True)
    class Conflict:
        LAYER = "platform"
        LAYER_EXCEPTIONS = {"value": "agent"}
        CONTAINER_FIELDS = frozenset({"value"})
        value: int = 1

    with pytest.raises(layers.LayerConfigError, match="both container and exception"):
        layers._dataclass_field_layers(Conflict)


def test_unregistered_domain_field_changes_inventory_and_is_detected(monkeypatch):
    @dataclass(frozen=True)
    class NewFieldDomain:
        LAYER = "agent"
        new_tunable: int = 1

    spec = layers.DataclassDomain(
        "synthetic", NewFieldDomain, "src/agentnodes/foundation/config/layers.py"
    )
    monkeypatch.setattr(
        layers, "DATACLASS_DOMAINS", layers.DATACLASS_DOMAINS + (spec,)
    )
    live = layers.snapshot()
    base = _baseline()
    assert live["items"]["synthetic:new_tunable"] == "agent"
    diffs = layers.diff_snapshot(live, base)
    assert diffs, "未登记的配置域字段必须让快照比对报差异"


def test_build_inventory_has_unique_ids():
    items = layers.build_inventory()
    ids = [item.id for item in items]
    assert len(ids) == len(set(ids)) == len(items)

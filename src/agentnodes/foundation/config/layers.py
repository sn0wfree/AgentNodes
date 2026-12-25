"""三层配置盘点（批 0：仅声明，零行为变化）。

每个配置面必须且只有一种登记形态：

1. 参数项的 ``layer`` 元数据——``Setting.layer``（必填、无默认值），或各配置域
   类级 ``LAYER`` + ``LAYER_EXCEPTIONS`` / ``CONTAINER_FIELDS``；
2. 基因层资产的内嵌格式字段——``ASSET_SCHEMAS``（未知键只告警，不改文件格式/行为）。

层判据：

- ``platform``：只由部署者/用户手改、启动期固定；
- ``agent``：每次 AgentLoop 装配或每请求决定；
- ``gene``：只能经提案 → 门 → 基因版本链改。

声明缺失或冲突一律 fail-closed（``build_inventory()`` 抛 ``LayerConfigError``），
不允许「暂未分类」。

快照锚点：``tests/baselines/config_layers.json``（由 ``snapshot()`` 生成，
门禁 ``scripts/arch/check_config_layers.py`` 与
``tests/test_config_three_layers.py`` 双处比对）。
"""
from __future__ import annotations

import dataclasses
import inspect
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Mapping

from agentnodes.foundation.compact_config import CompactConfig
from agentnodes.foundation.config.config_hub import (
    GatewayConfig,
    MailboxConfig,
    PlatformConfig,
)
from agentnodes.foundation.config.mcp import MCPConfig
from agentnodes.foundation.config.paths import PathsConfig
from agentnodes.foundation.config.settings import LAYERS, EnvConfig, Layer, Setting
from agentnodes.foundation.llm.config import LLMConfig

__all__ = [
    "ASSET_SCHEMAS",
    "DATACLASS_DOMAINS",
    "DOMAIN_CLASSES",
    "STATIC_ITEMS",
    "AssetSchema",
    "DataclassDomain",
    "InventoryItem",
    "LayerConfigError",
    "StaticItem",
    "allowed_asset_keys",
    "build_inventory",
    "diff_snapshot",
    "dump_snapshot_json",
    "snapshot",
    "unknown_asset_keys",
    "validate_domain_classes",
    "validate_setting_layer_required",
]


class LayerConfigError(RuntimeError):
    """三层配置声明缺失 / 冲突（fail-closed）。"""


@dataclass(frozen=True)
class InventoryItem:
    """盘点表里的一条配置面。"""

    domain: str
    name: str
    layer: str
    kind: str
    group: str = ""
    owner: str = ""

    @property
    def id(self) -> str:
        return f"{self.domain}:{self.name}"


@dataclass(frozen=True)
class DataclassDomain:
    """一个按 dataclass 字段盘点的配置域。"""

    name: str
    cls: type
    owner: str


#: 参数项按 dataclass 字段盘点的域（域级 LAYER + 例外映射 + 容器字段）。
DATACLASS_DOMAINS: tuple[DataclassDomain, ...] = (
    DataclassDomain("llm", LLMConfig, "src/agentnodes/foundation/llm/config.py"),
    DataclassDomain("compact", CompactConfig, "src/agentnodes/foundation/compact_config.py"),
)

#: 必须声明类级 ``LAYER`` 的配置域类（路径域无 dataclass 字段，但类级层仍登记）。
DOMAIN_CLASSES: dict[str, type] = {
    "paths": PathsConfig,
    "platform": PlatformConfig,
    "gateway": GatewayConfig,
    "mailbox": MailboxConfig,
    "mcp": MCPConfig,
    "llm": LLMConfig,
    "compact": CompactConfig,
}

#: 允许的未知键策略：仅告警（不改行为）/ 失败。
UNKNOWN_KEY_POLICIES: tuple[str, ...] = ("warn", "fail")


@dataclass(frozen=True)
class AssetSchema:
    """基因层资产的内嵌格式字段登记。"""

    asset: str
    field: str
    layer: Layer
    allowed_keys: tuple[str, ...]
    unknown_policy: str
    owner: str
    note: str = ""


#: 资产 schema 登记表：治理文件 frontmatter 的 ``paths:`` 作用域字段（gene 层）。
#: 本批只登记 + 未知键只告警：文件格式、解析与渲染行为不变；是否进入基因版本链
#: 由只读评估另立项，不在本批。
ASSET_SCHEMAS: tuple[AssetSchema, ...] = (
    AssetSchema(
        asset="governance_frontmatter",
        field="paths",
        layer="gene",
        allowed_keys=("paths",),
        unknown_policy="warn",
        owner="src/agentnodes/kernel/agent/prompt/governance.py",
        note="AGENTS.md frontmatter 的 paths: 作用域 glob 列表（内嵌格式字段）",
    ),
)


@dataclass(frozen=True)
class StaticItem:
    """不属于上述配置类字段、但必须进盘点的静态配置项。"""

    id: str
    layer: Layer
    owner: str
    symbol: str
    note: str = ""

    @property
    def layer_attr(self) -> str:
        return f"{self.symbol}_LAYER"


#: 静态配置项登记：会话默认预算 = Agent 运行层（本批不开放 env 覆盖）。
STATIC_ITEMS: tuple[StaticItem, ...] = (
    StaticItem(
        id="DEFAULT_SESSION_BUDGET",
        layer="agent",
        owner="src/agentnodes/kernel/orchestration/budget_gate.py",
        symbol="DEFAULT_SESSION_BUDGET",
        note="会话缺省预算（Agent 运行层；本批不开放 env 覆盖）",
    ),
)


def _repo_root() -> Path:
    """仓库根目录（src/agentnodes/foundation/config/layers.py 向上 4 层）。"""
    return Path(__file__).resolve().parents[4]


def _check_layer(value: Any, where: str) -> str:
    if value not in LAYERS:
        raise LayerConfigError(
            f"{where}: invalid layer {value!r} (expected one of {LAYERS})"
        )
    return value


def validate_setting_layer_required() -> None:
    """``Setting.layer`` 必填、无默认值；五个工厂的 ``layer`` 都是必填 keyword-only。"""
    field = {f.name: f for f in dataclasses.fields(Setting)}.get("layer")
    if field is None:
        raise LayerConfigError("Setting.layer is missing")
    if (
        field.default is not dataclasses.MISSING
        or field.default_factory is not dataclasses.MISSING
    ):
        raise LayerConfigError("Setting.layer must be required (no default)")
    for name in ("of_str", "of_int", "of_float", "of_bool", "of_flag"):
        factory = getattr(Setting, name, None)
        if factory is None:
            raise LayerConfigError(f"Setting.{name} is missing")
        param = inspect.signature(factory).parameters.get("layer")
        if (
            param is None
            or param.kind is not inspect.Parameter.KEYWORD_ONLY
            or param.default is not inspect.Parameter.empty
        ):
            raise LayerConfigError(
                f"Setting.{name}: layer must be a required keyword-only parameter"
            )


def validate_domain_classes() -> None:
    """各配置域类必须声明合法类级 ``LAYER``。"""
    for name, cls in DOMAIN_CLASSES.items():
        layer = getattr(cls, "LAYER", None)
        if layer is None:
            raise LayerConfigError(f"{cls.__name__} ({name}): missing class-level LAYER")
        _check_layer(layer, f"{cls.__name__}.LAYER")


def _dataclass_field_layers(cls: type) -> list[tuple[str, str]]:
    """按域级 LAYER + 例外映射 + 容器字段展开一个 dataclass 的逐字段层。"""
    default_layer = getattr(cls, "LAYER", None)
    _check_layer(default_layer, f"{cls.__name__}.LAYER")
    exceptions = getattr(cls, "LAYER_EXCEPTIONS", {}) or {}
    containers = getattr(cls, "CONTAINER_FIELDS", frozenset()) or frozenset()
    if not isinstance(exceptions, Mapping):
        raise LayerConfigError(f"{cls.__name__}.LAYER_EXCEPTIONS must be a mapping")
    field_names = [f.name for f in dataclasses.fields(cls)]
    field_set = set(field_names)
    for name in containers:
        if name not in field_set:
            raise LayerConfigError(
                f"{cls.__name__}.CONTAINER_FIELDS references unknown field {name!r}"
            )
    for name, layer in exceptions.items():
        if name not in field_set:
            raise LayerConfigError(
                f"{cls.__name__}.LAYER_EXCEPTIONS references unknown field {name!r}"
            )
        if name in containers:
            raise LayerConfigError(
                f"{cls.__name__}: field {name!r} cannot be both container and exception"
            )
        _check_layer(layer, f"{cls.__name__}.LAYER_EXCEPTIONS[{name!r}]")
    out: list[tuple[str, str]] = []
    for name in field_names:
        if name in containers:
            continue
        layer = exceptions.get(name, default_layer)
        _check_layer(layer, f"{cls.__name__}.{name}")
        out.append((name, layer))
    return out


def _env_items() -> list[InventoryItem]:
    owner = "src/agentnodes/foundation/config/settings.py"
    out: list[InventoryItem] = []
    for name, setting in sorted(EnvConfig.ENV_TABLE.items()):
        if not isinstance(setting, Setting):
            raise LayerConfigError(f"env:{name}: not a Setting")
        if setting.name != name:
            raise LayerConfigError(
                f"env:{name}: table key != Setting.name {setting.name!r}"
            )
        layer = _check_layer(setting.layer, f"Setting {name!r}.layer")
        out.append(InventoryItem("env", name, layer, "setting", setting.domain, owner))
    return out


def _platform_items() -> list[InventoryItem]:
    owner = "src/agentnodes/foundation/config/config_hub.py"
    sections = getattr(PlatformConfig, "SECTIONS", None)
    if not isinstance(sections, Mapping) or not sections:
        raise LayerConfigError("PlatformConfig.SECTIONS must be a non-empty mapping")
    containers = set(getattr(PlatformConfig, "CONTAINER_FIELDS", frozenset()) or frozenset())
    if containers != set(sections):
        raise LayerConfigError(
            "PlatformConfig.CONTAINER_FIELDS must match PlatformConfig.SECTIONS keys"
        )
    items: list[InventoryItem] = []
    for section_name, section_cls in sorted(sections.items()):
        for field_name, layer in _dataclass_field_layers(section_cls):
            items.append(
                InventoryItem(
                    "platform",
                    f"{section_name}.{field_name}",
                    layer,
                    "field",
                    section_cls.__name__,
                    owner,
                )
            )
    return items


def _mcp_items() -> list[InventoryItem]:
    owner = "src/agentnodes/foundation/config/mcp.py"
    keys = getattr(MCPConfig, "TOP_LEVEL_KEYS", None)
    if not isinstance(keys, tuple) or not keys:
        raise LayerConfigError("MCPConfig.TOP_LEVEL_KEYS must be a non-empty tuple")
    if len(set(keys)) != len(keys):
        raise LayerConfigError("MCPConfig.TOP_LEVEL_KEYS contains duplicates")
    base = _check_layer(getattr(MCPConfig, "LAYER", None), "MCPConfig.LAYER")
    exceptions = getattr(MCPConfig, "LAYER_EXCEPTIONS", {}) or {}
    if not isinstance(exceptions, Mapping):
        raise LayerConfigError("MCPConfig.LAYER_EXCEPTIONS must be a mapping")
    for key in exceptions:
        if key not in keys:
            raise LayerConfigError(
                f"MCPConfig.LAYER_EXCEPTIONS references unknown top-level key {key!r}"
            )
        _check_layer(exceptions[key], f"MCPConfig.LAYER_EXCEPTIONS[{key!r}]")
    out: list[InventoryItem] = []
    for key in keys:
        if not isinstance(key, str) or not key:
            raise LayerConfigError("MCPConfig.TOP_LEVEL_KEYS entries must be non-empty strings")
        layer = _check_layer(exceptions.get(key, base), f"MCPConfig[{key!r}]")
        out.append(InventoryItem("mcp", key, layer, "top_level_key", "MCPConfig", owner))
    return out


def _asset_items() -> list[InventoryItem]:
    root = _repo_root()
    seen: set[tuple[str, str]] = set()
    out: list[InventoryItem] = []
    for spec in ASSET_SCHEMAS:
        if not spec.asset or not spec.field:
            raise LayerConfigError("ASSET_SCHEMAS entry requires asset and field")
        if not spec.allowed_keys or any(not isinstance(k, str) or not k for k in spec.allowed_keys):
            raise LayerConfigError(f"ASSET_SCHEMAS {spec.asset}: allowed_keys must be non-empty strings")
        if spec.field not in spec.allowed_keys:
            raise LayerConfigError(
                f"ASSET_SCHEMAS {spec.asset}.{spec.field}: field must be in allowed_keys"
            )
        if spec.unknown_policy not in UNKNOWN_KEY_POLICIES:
            raise LayerConfigError(
                f"ASSET_SCHEMAS {spec.asset}.{spec.field}: invalid unknown_policy {spec.unknown_policy!r}"
            )
        layer = _check_layer(spec.layer, f"ASSET_SCHEMAS[{spec.asset}.{spec.field}]")
        key = (spec.asset, spec.field)
        if key in seen:
            raise LayerConfigError(f"ASSET_SCHEMAS duplicate entry: {spec.asset}.{spec.field}")
        seen.add(key)
        if not (root / spec.owner).is_file():
            raise LayerConfigError(f"ASSET_SCHEMAS {spec.asset}.{spec.field}: owner file missing: {spec.owner}")
        out.append(
            InventoryItem(
                "asset_schema",
                f"{spec.asset}.{spec.field}",
                layer,
                "asset_field",
                spec.asset,
                spec.owner,
            )
        )
    return out


def _static_items() -> list[InventoryItem]:
    root = _repo_root()
    seen: set[str] = set()
    out: list[InventoryItem] = []
    for item in STATIC_ITEMS:
        if not item.id or item.id in seen:
            raise LayerConfigError(f"STATIC_ITEMS duplicate/invalid id: {item.id!r}")
        seen.add(item.id)
        layer = _check_layer(item.layer, f"STATIC_ITEMS[{item.id}].layer")
        if not (root / item.owner).is_file():
            raise LayerConfigError(f"STATIC_ITEMS[{item.id}]: owner file missing: {item.owner}")
        out.append(InventoryItem("static", item.id, layer, "static", item.symbol, item.owner))
    return out


def build_inventory() -> tuple[InventoryItem, ...]:
    """构建全量三层配置盘点表（fail-closed）。"""
    validate_setting_layer_required()
    validate_domain_classes()
    root = _repo_root()
    items: list[InventoryItem] = []
    items.extend(_env_items())
    for spec in DATACLASS_DOMAINS:
        if not (root / spec.owner).is_file():
            raise LayerConfigError(f"domain {spec.name}: owner file missing: {spec.owner}")
        for field_name, layer in _dataclass_field_layers(spec.cls):
            items.append(
                InventoryItem(
                    spec.name,
                    field_name,
                    layer,
                    "field",
                    spec.cls.__name__,
                    spec.owner,
                )
            )
    items.extend(_platform_items())
    items.extend(_mcp_items())
    items.extend(_asset_items())
    items.extend(_static_items())
    ids = [item.id for item in items]
    dupes = sorted({item_id for item_id in ids if ids.count(item_id) > 1})
    if dupes:
        raise LayerConfigError(f"duplicate inventory ids: {dupes}")
    return tuple(sorted(items, key=lambda item: item.id))


def allowed_asset_keys(asset: str) -> tuple[str, ...]:
    """资产 schema 允许的顶层键（未知键判定用）。"""
    keys: list[str] = []
    for spec in ASSET_SCHEMAS:
        if spec.asset != asset:
            continue
        for key in spec.allowed_keys:
            if key not in keys:
                keys.append(key)
    if not keys:
        raise KeyError(f"unknown asset schema: {asset!r}")
    return tuple(keys)


def unknown_asset_keys(asset: str, keys: Iterable[str]) -> list[str]:
    """返回未登记的顶层键（去重、排序）。"""
    allowed = allowed_asset_keys(asset)
    return sorted({key for key in keys if key not in allowed})


def snapshot() -> dict[str, Any]:
    """当前代码树的三层配置盘点快照（确定性排序，可写入基线 JSON）。"""
    items = build_inventory()
    by_layer: dict[str, int] = {layer: 0 for layer in LAYERS}
    by_domain: dict[str, int] = {}
    by_domain_layer: dict[str, dict[str, int]] = {}
    item_map: dict[str, str] = {}
    for item in items:
        by_layer[item.layer] += 1
        by_domain[item.domain] = by_domain.get(item.domain, 0) + 1
        per_domain = by_domain_layer.setdefault(item.domain, {layer: 0 for layer in LAYERS})
        per_domain[item.layer] += 1
        item_map[item.id] = item.layer
    return {
        "total": len(items),
        "by_layer": by_layer,
        "by_domain": dict(sorted(by_domain.items())),
        "by_domain_layer": {key: by_domain_layer[key] for key in sorted(by_domain_layer)},
        "items": dict(sorted(item_map.items())),
    }


def dump_snapshot_json(data: Mapping[str, Any] | None = None) -> str:
    """把快照序列化为提交进仓库的稳定 JSON 文本（LF 换行）。"""
    payload = snapshot() if data is None else data
    return json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def diff_snapshot(
    live: Mapping[str, Any], baseline: Mapping[str, Any]
) -> list[str]:
    """比较 live 与 baseline 快照，返回逐项差异（空列表 = 一致）。"""
    problems: list[str] = []
    for key in sorted(set(live) | set(baseline)):
        if key == "items":
            continue
        if live.get(key) != baseline.get(key):
            problems.append(
                f"{key}: live={live.get(key)!r} baseline={baseline.get(key)!r}"
            )
    live_items = live.get("items") or {}
    base_items = baseline.get("items") or {}
    for item_id in sorted(set(live_items) | set(base_items)):
        if live_items.get(item_id) != base_items.get(item_id):
            problems.append(
                f"items[{item_id}]: live={live_items.get(item_id)!r} "
                f"baseline={base_items.get(item_id)!r}"
            )
    return problems

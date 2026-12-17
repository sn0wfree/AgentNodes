"""class 化批次 3 零残留断言（llm/config.py 的模块级函数必须彻底删除）。

**为什么需要这个测试**：批次 3 把 ``llm/config.py`` 的 17 个模块级函数
归入 ``LLMConfig`` 类成员。旧函数若残留，会形成「两个入口」——
同一份逻辑既有模块级函数又有类方法，谁生效取决于调用点（模块级函数
不会被类方法覆盖），这类漂移没有任何门禁能自动发现。

断言三层：
1. **结构断言**：``llm/config.py`` 顶层**零函数**（AST 判定，不是 grep）——
   残留一个 ``def`` 就在这层红。
2. **归属断言**：17 个能力都有类内归属（类方法/静态方法/实例方法）。
3. **消费点断言**：全仓不再 import 那些旧名字（grep 判定）。
"""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

from agentnodes.foundation.llm.config import LLMConfig

REPO_ROOT = Path(__file__).resolve().parents[1]
CONFIG_PY = REPO_ROOT / "src" / "agentnodes" / "foundation" / "llm" / "config.py"

#: 批次 3 迁走的 17 个模块级函数 -> 类内新名字。
MIGRATED: dict[str, str] = {
    "_build_provider_defaults": "_build_provider_defaults",
    "_resolve_bridge_path": "resolve_bridge_path",
    "_try_load_dotenv": "try_load_dotenv",
    "_bridge_env_override_fields": "bridge_env_override_fields",
    "_load_bridge_dict": "load_bridge_dict",
    "_resolve_active_profile": "resolve_active_profile",
    "_build_compact_config": "build_compact_config",
    "_apply_provider_defaults": "apply_provider_defaults",
    "_catalog_window": "catalog_window",
    "_coerce_int": "coerce_int",
    "_coerce_bool": "coerce_bool",
    "_env_to_overrides": "env_to_overrides",
    "_cli_to_overrides": "cli_to_overrides",
    "resolve_max_tokens": "resolve_max_tokens",
    "load_api_key_from_env": "load_api_key_from_env",
    "apply_api_key": "apply_api_key",
    "find_llm_config_path": "find_config_path",
}

#: 这些名字**留在模块级**是规格决定（常量/快照不是「功能」）。
MODULE_LEVEL_ALLOWED = {
    "PROVIDER_DEFAULTS",
    "LLM_JSON_RUNTIME_DEFAULTS",
    "ENV_API_KEY",
    "ENV_BASE_URL",
    "ENV_MODEL",
    "ENV_CONFIG_PATH",
    "ENV_PROFILE_ACTIVE",
    "ENV_LLM_API_KEY",
    "ENV_PROFILE",
    "DEFAULT_LLM_CONFIG_PATH",
    "_DEFAULT_MAX_TOKENS",
    "_MIN_OUTPUT_TOKENS",
    "_THINKING_MIN_OUTPUT_TOKENS",
}


def _module_level_funcs() -> list[str]:
    tree = ast.parse(CONFIG_PY.read_text(encoding="utf-8"))
    return [n.name for n in tree.body if isinstance(n, ast.FunctionDef)]


class TestNoModuleLevelFuncs:
    def test_config_module_has_zero_module_level_functions(self):
        """llm/config.py 顶层零函数 —— 旧函数必须彻底删除，不留转发。"""
        assert _module_level_funcs() == []

    @pytest.mark.parametrize("old_name", sorted(MIGRATED))
    def test_old_name_not_defined_at_module_level(self, old_name):
        """每个迁走的旧名字都不再是模块级属性（防止「转发壳」复活）。"""
        import agentnodes.foundation.llm.config as cfg_mod

        assert not hasattr(cfg_mod, old_name), (
            f"{old_name} 仍是模块级属性 —— 批次 3 要求彻底删除，不留转发壳"
        )


class TestClassOwnership:
    @pytest.mark.parametrize("new_name", sorted(MIGRATED.values()))
    def test_capability_lives_on_class(self, new_name):
        """17 个能力都有类内归属。"""
        assert hasattr(LLMConfig, new_name), f"LLMConfig 缺少 {new_name}"

    def test_instance_methods_are_instances(self):
        """resolve_max_tokens / apply_api_key 是实例方法（吃 self 的配置值）。"""
        assert callable(LLMConfig.resolve_max_tokens)
        assert callable(LLMConfig.apply_api_key)
        # 实例方法必须能作用在真实例上
        cfg = LLMConfig(provider="openai", model="gpt-4o-mini")
        assert isinstance(cfg.resolve_max_tokens(None), int)

    def test_module_constants_still_exported(self):
        """留在模块级的常量/快照仍可 import（外部消费点未破坏）。"""
        import agentnodes.foundation.llm.config as cfg_mod

        for name in MODULE_LEVEL_ALLOWED:
            assert hasattr(cfg_mod, name), f"{name} 不应被搬走"


class TestNoStaleImports:
    def test_no_source_or_test_imports_old_names(self):
        """全仓不再 import 批次 3 迁走的旧名字。"""
        stale: list[str] = []
        for base in ("src", "tests"):
            for path in (REPO_ROOT / base).rglob("*.py"):
                if "attic" in path.parts or "testcase" in path.parts:
                    continue
                text = path.read_text(encoding="utf-8", errors="replace")
                for old in MIGRATED:
                    needle = f"import {old}"
                    if needle in text or f", {old}" in text or f"{old}," in text:
                        stale.append(f"{path.relative_to(REPO_ROOT)}: {old}")
        assert not stale, "仍在 import 旧名字:\n" + "\n".join(stale)

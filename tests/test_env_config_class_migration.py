"""class 化批次 5 零残留断言（settings 的模块级函数必须彻底删除）。

**为什么需要这个测试**：批次 5 把 `foundation/config/settings.py` 的 28 个模块级
函数归入 `EnvConfig` 类。旧函数若残留，会形成「两个入口」——同一份逻辑既有
模块级函数又有类方法，谁生效取决于调用点（模块级函数不会被类方法覆盖），
这类漂移没有任何门禁能自动发现。

断言四层：
1. **结构断言**：`settings.py` 顶层**零函数**（AST 判定，不是 grep）——
   残留一个 `def` 就在这层红。
2. **归属断言**：16 个公开能力 + 12 个私有辅助都有类内归属
   （声明构造器归位到 `Setting.of_*`，是「声明类型自己的工厂」）。
3. **消费点断言**：全仓不再 import 旧名字（grep 判定）。
4. **共享实例语义**：`EnvConfig.current()` 必须是**同一个实例**——告警去重集
   是实例状态，若每个消费点各自 new，同一条旧名会被反复告警（告警疲劳）。
"""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

from agentnodes.foundation.config.settings import EnvConfig, Setting

REPO_ROOT = Path(__file__).resolve().parents[1]
SETTINGS_PY = REPO_ROOT / "src" / "agentnodes" / "foundation" / "config" / "settings.py"

#: 批次 5 迁走的 16 个公开模块级函数 -> 类内新名字。
PUBLIC_MIGRATED: dict[str, str] = {
    "get": "get",
    "get_bool": "get_bool",
    "get_float": "get_float",
    "get_int": "get_int",
    "get_legacy": "get_legacy",
    "get_str": "get_str",
    "is_set": "is_set",
    "known_names": "known_names",
    "legacy_names": "legacy_names",
    "legacy_risk": "legacy_risk",
    "legacy_usage": "legacy_usage",
    "legacy_usage_summary": "legacy_usage_summary",
    "reset_warnings": "reset_warnings",
    "resolve_canonical": "resolve_canonical",
    "snapshot": "snapshot",
    "unknown_env_vars": "unknown_env_vars",
}

#: 批次 5 迁走的 12 个私有模块级辅助 -> 类内新名字。
#:
#: `_s` / `_i` / `_f` / `_b` / `_flag` 是**声明构造器**——它们归位到
#: `Setting.of_*`（声明类型自己的工厂），不是 `EnvConfig` 的方法。
PRIVATE_MIGRATED: dict[str, str] = {
    "_coerce": "_coerce",
    "_default_of": "_default_of",
    "_mask": "_mask",
    "_get_logger": "_get_logger",
    "_warn_legacy": "_warn_legacy",
    "_warn_unknown": "_warn_unknown",
    "_resolve": "_resolve",
}

#: 声明构造器：模块级私有函数 -> `Setting` 上的类方法。
DECL_FACTORIES: dict[str, str] = {
    "_s": "of_str",
    "_i": "of_int",
    "_f": "of_float",
    "_b": "of_bool",
    "_flag": "of_flag",
}

#: 留在模块级的**类型**（不是函数）：声明记录 / 审计记录 / 风险档别名。
MODULE_LEVEL_TYPES = ("Setting", "LegacyUsage", "LegacyRisk", "EnvConfig")


def _module_level_funcs() -> list[str]:
    tree = ast.parse(SETTINGS_PY.read_text(encoding="utf-8"))
    return [n.name for n in tree.body if isinstance(n, ast.FunctionDef)]


class TestNoModuleLevelFuncs:
    def test_settings_module_has_zero_module_level_functions(self):
        """settings.py 顶层零函数 —— 旧函数必须彻底删除，不留转发。"""
        assert _module_level_funcs() == []

    @pytest.mark.parametrize("old_name", sorted(PUBLIC_MIGRATED))
    def test_old_public_name_not_defined_at_module_level(self, old_name):
        """每个迁走的公开名字都不再是模块级属性（防止「转发壳」复活）。"""
        import agentnodes.foundation.config.settings as settings_mod

        assert not hasattr(settings_mod, old_name), (
            f"{old_name} 仍是模块级属性 —— 批次 5 要求彻底删除，不留转发壳"
        )

    @pytest.mark.parametrize("old_name", sorted(PRIVATE_MIGRATED) + sorted(DECL_FACTORIES))
    def test_old_private_name_not_defined_at_module_level(self, old_name):
        """私有辅助同样必须清零（含声明构造器 `_s` / `_i` / `_f` / `_b` / `_flag`）。"""
        import agentnodes.foundation.config.settings as settings_mod

        assert not hasattr(settings_mod, old_name), (
            f"{old_name} 仍是模块级属性 —— 批次 5 要求彻底删除"
        )


class TestClassOwnership:
    @pytest.mark.parametrize("new_name", sorted(PUBLIC_MIGRATED.values()))
    def test_public_capability_lives_on_class(self, new_name):
        """16 个公开能力都有类内归属。"""
        assert hasattr(EnvConfig, new_name), f"EnvConfig 缺少 {new_name}"

    @pytest.mark.parametrize("new_name", sorted(PRIVATE_MIGRATED.values()))
    def test_private_helper_lives_on_class(self, new_name):
        """私有辅助也有类内归属。"""
        assert hasattr(EnvConfig, new_name), f"EnvConfig 缺少 {new_name}"

    @pytest.mark.parametrize("new_name", sorted(DECL_FACTORIES.values()))
    def test_declaration_factory_lives_on_setting(self, new_name):
        """声明构造器归位到 `Setting`（声明类型自己的工厂）。"""
        assert hasattr(Setting, new_name), f"Setting 缺少 {new_name}"

    def test_module_types_still_exported(self):
        """留在模块级的类型仍可 import（外部消费点未破坏）。"""
        import agentnodes.foundation.config.settings as settings_mod

        for name in MODULE_LEVEL_TYPES:
            assert hasattr(settings_mod, name), f"{name} 不应被搬走"

    def test_declaration_table_is_a_class_attribute(self):
        """声明表归位到类（唯一对外入口）。"""
        # 批③ 加 AGENTNODES_WORKTREE_REVIEW（归并审阅开关）= 75
        # 阶段 6 批① 加 AGENTNODES_SKILLS_STRICT_FORMAT = 76
        # 阶段 6 批③ 加 AGENTNODES_OTEL_ENABLED / _SERVICE_NAME / _ENDPOINT = 79
        # 阶段 6 批② 加 AGENTNODES_GOVERNANCE_LAYERS_ENABLED / MAX_DEPTH = 81
        # 阶段 6 批④ 加 2 条上下文预算配置（NOTICE / WARN_RATIO）= 83
        # 阶段 6 批⑤ 加 AGENTNODES_PLAN_APPROVAL_TIMEOUT（plan 审批超时）= 84
        assert len(EnvConfig.ENV_TABLE) == 84
        assert EnvConfig.ENV_TABLE["AGENTNODES_LOG_LEVEL"].kind == "str"
        assert "AGENTNODES_LOG_LEVEL" in EnvConfig.known_names(EnvConfig.current())


class TestSharedInstance:
    def test_current_returns_the_same_instance(self):
        """`current()` 必须是进程级单例——告警去重状态靠它保持唯一。"""
        assert EnvConfig.current() is EnvConfig.current()

    def test_new_instance_has_its_own_warning_state(self):
        """独立实例的去重集与共享实例互不影响（测试可造干净实例）。"""
        shared = EnvConfig.current()
        fresh = EnvConfig()
        assert fresh is not shared
        assert fresh._warned_legacy is not shared._warned_legacy

    def test_reset_warnings_is_instance_method(self):
        """`reset_warnings()` 是实例方法（去重集是实例状态）。"""
        assert callable(EnvConfig.current().reset_warnings)
        import agentnodes.foundation.config.settings as settings_mod

        assert not hasattr(settings_mod, "reset_warnings")

    def test_warning_state_is_not_shared_between_instances(self):
        """告警去重是**实例级**：一个实例清空不影响另一个。"""
        shared = EnvConfig.current()
        fresh = EnvConfig()
        shared._warned_legacy.add("SOME_LEGACY_NAME")
        assert "SOME_LEGACY_NAME" in shared._warned_legacy
        assert "SOME_LEGACY_NAME" not in fresh._warned_legacy
        shared.reset_warnings()
        assert "SOME_LEGACY_NAME" not in shared._warned_legacy


class TestNoStaleImports:
    def test_no_source_or_test_imports_the_settings_module_as_alias(self):
        """全仓不再 `from agentnodes.foundation.config import settings`。

        新的唯一入口是 `from agentnodes.foundation.config.settings import EnvConfig`。
        """
        stale: list[str] = []
        self_path = Path(__file__).resolve()
        for base in ("src", "tests"):
            for path in (REPO_ROOT / base).rglob("*.py"):
                if "attic" in path.parts or "testcase" in path.parts:
                    continue
                if path.resolve() == self_path:
                    continue          # 本文件自带这些字面量（断言用），不自查
                text = path.read_text(encoding="utf-8", errors="replace")
                for needle in (
                    "from agentnodes.foundation.config import settings",
                    "from agentnodes.foundation.config.settings import get_",
                    "from agentnodes.foundation.config.settings import reset_warnings",
                ):
                    if needle in text:
                        stale.append(f"{path.relative_to(REPO_ROOT)}: {needle}")
        assert not stale, "仍在 import 旧入口:\n" + "\n".join(stale)

    def test_gate_reads_tables_from_the_class(self):
        """门禁的登记表改读类属性（`EnvConfig.ENV_TABLE`）。"""
        gate = (REPO_ROOT / "scripts" / "arch" / "check_env_access.py").read_text(
            encoding="utf-8"
        )
        assert "EnvConfig.ENV_TABLE" in gate
        assert "EnvConfig.EXTERNAL_ENV_VARS" in gate
        assert "settings.ENV_TABLE" not in gate

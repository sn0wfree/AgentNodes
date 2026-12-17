"""class 化批次 4 零残留断言（paths 的模块级函数必须彻底删除）。

**为什么需要这个测试**：批次 4 把 `foundation/config/paths.py` 的 10 个模块级
纯函数归入 `PathsConfig` 类。旧函数若残留，会形成「两个入口」——同一份路径
推导既有模块级函数又有类方法，谁生效取决于调用点（模块级函数不会被类方法
覆盖），这类漂移没有任何门禁能自动发现。

断言四层：
1. **结构断言**：`paths.py` 顶层**零函数**（AST 判定，不是 grep）——
   残留一个 `def` 就在这层红。
2. **归属断言**：10 个公开能力都有类内归属。
3. **消费点断言**：全仓不再 import 旧名字（grep 判定）。
4. **共享实例语义**：`PathsConfig.current()` 必须是**同一个实例**——
   路径推导是纯函数（每次调用重读 env），单例保证「配置域只有一个入口对象」，
   与 `EnvConfig.current()` 同一范式。

**替身有效性**：`test_reload_user_dotenv.py` 用 monkeypatch 打
`PathsConfig.dotenv_path`（**类属性**，不是模块属性、不是实例属性）——
打模块属性会静默失效（假绿），打实例属性在回滚后会留残留在单例上。
这里断言「打类属性确实生效」。
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

from agentnodes.foundation.config.paths import (
    DEFAULT_PROFILE,
    LEGACY_DIRS,
    PROFILE_ENV,
    PROFILE_ENV_LEGACY,
    PROFILES,
    DataProfile,
    PathsConfig,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
PATHS_PY = REPO_ROOT / "src" / "agentnodes" / "foundation" / "config" / "paths.py"

#: 批次 4 迁走的 10 个模块级函数 -> 类内方法名（同名改实例方法）。
MIGRATED: dict[str, str] = {
    "active_profile": "active_profile",
    "data_dir": "data_dir",
    "data_subdir": "data_subdir",
    "display_data_dir": "display_data_dir",
    "display_data_file": "display_data_file",
    "display_llm_json_path": "display_llm_json_path",
    "dotenv_path": "dotenv_path",
    "env_override": "env_override",
    "llm_json_path": "llm_json_path",
    "session_db_filename": "session_db_filename",
}

#: 留在模块级的**常量与类型**（施工计划 §4.3 K5 裁决：常量留模块级）。
MODULE_LEVEL_NAMES = (
    "DEFAULT_PROFILE",
    "LEGACY_DIRS",
    "PROFILES",
    "PROFILE_ENV",
    "PROFILE_ENV_LEGACY",
    "DataProfile",
)


def _module_level_funcs() -> list[str]:
    tree = ast.parse(PATHS_PY.read_text(encoding="utf-8"))
    return [n.name for n in tree.body if isinstance(n, ast.FunctionDef)]


class TestNoModuleLevelFuncs:
    def test_paths_module_has_zero_module_level_functions(self):
        """paths.py 顶层零函数 —— 旧函数必须彻底删除，不留转发。"""
        assert _module_level_funcs() == []

    @pytest.mark.parametrize("old_name", sorted(MIGRATED))
    def test_old_name_not_defined_at_module_level(self, old_name):
        """每个迁走的名字都不再是模块级属性（防止「转发壳」复活）。"""
        import agentnodes.foundation.config.paths as paths_mod

        assert not hasattr(paths_mod, old_name), (
            f"{old_name} 仍是模块级属性 —— 批次 4 要求彻底删除，不留转发壳"
        )


class TestClassOwnership:
    @pytest.mark.parametrize("new_name", sorted(MIGRATED.values()))
    def test_capability_lives_on_class(self, new_name):
        """10 个公开能力都有类内归属。"""
        assert hasattr(PathsConfig, new_name), f"PathsConfig 缺少 {new_name}"

    @pytest.mark.parametrize("new_name", sorted(MIGRATED.values()))
    def test_capability_is_an_instance_method(self, new_name):
        """能力是**实例方法**（不是 staticmethod/classmethod）。"""
        import inspect

        raw = inspect.getattr_static(PathsConfig, new_name)
        assert inspect.isfunction(raw), f"{new_name} 应是普通实例方法"
        assert not isinstance(raw, (staticmethod, classmethod)), (
            f"{new_name} 不应是 staticmethod/classmethod"
        )

    @pytest.mark.parametrize("name", MODULE_LEVEL_NAMES)
    def test_module_level_constants_still_exported(self, name):
        """留在模块级的常量/类型仍可 import（K5 裁决）。"""
        import agentnodes.foundation.config.paths as paths_mod

        assert hasattr(paths_mod, name), f"{name} 不应被搬走"

    def test_profiles_stay_at_module_level(self):
        """PROFILES 是规则锚点（R-005 + 路径字面量门禁豁免名单），留在模块级。"""
        assert PROFILES["agentnodes"].home_dir_name == ".agentnodes"
        assert PROFILES["quantnodes"].home_dir_name == ".quantnodes"
        assert DEFAULT_PROFILE == "agentnodes"
        assert PROFILE_ENV == "AGENTNODES_PROFILE"
        assert PROFILE_ENV_LEGACY == "AN_DATA_PROFILE"
        assert len(LEGACY_DIRS) == 2

    def test_dataclass_type_still_constructible(self):
        """DataProfile 仍是模块级的 frozen dataclass（构造签名不变）。"""
        prof = DataProfile("x", ".x", "x.db")
        assert prof.name == "x"
        with pytest.raises(Exception):
            prof.name = "y"  # frozen


class TestSharedInstance:
    def test_current_returns_the_same_instance(self):
        """`current()` 必须是进程级单例。"""
        assert PathsConfig.current() is PathsConfig.current()

    def test_current_is_the_only_recommended_entry(self):
        """共享实例入口存在且返回 PathsConfig。"""
        assert isinstance(PathsConfig.current(), PathsConfig)

    def test_new_instance_is_equivalent_but_distinct(self):
        """本类无实例状态：新建实例与共享实例行为等价，但对象不同。"""
        shared = PathsConfig.current()
        fresh = PathsConfig()
        assert fresh is not shared
        assert fresh.data_dir() == shared.data_dir()


class TestNoStaleImports:
    def test_no_source_or_test_imports_the_old_entry_points(self):
        """全仓不再 import 旧入口。

        新的唯一入口是 `from agentnodes.foundation.config.paths import PathsConfig`。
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
                    "from agentnodes.foundation.config import paths",
                    "from agentnodes.foundation.config.paths import active_profile",
                    "from agentnodes.foundation.config.paths import data_dir",
                    "from agentnodes.foundation.config.paths import data_subdir",
                    "from agentnodes.foundation.config.paths import display_",
                    "from agentnodes.foundation.config.paths import dotenv_path",
                    "from agentnodes.foundation.config.paths import env_override",
                    "from agentnodes.foundation.config.paths import llm_json_path",
                    "from agentnodes.foundation.config.paths import session_db_filename",
                ):
                    if needle in text:
                        stale.append(f"{path.relative_to(REPO_ROOT)}: {needle}")
        assert not stale, "仍在 import 旧入口:\n" + "\n".join(stale)

    def test_no_source_calls_the_old_module_level_functions(self):
        """全仓不再出现「模块名 + 旧函数名」这种模块属性调用。

        **只判裸名调用**（`paths.data_dir(...)` —— `paths` 是模块对象）。
        **属性链不算**：`hub.paths.data_dir(...)` 里 `paths` 是 **facade 的
        属性**（`ConfigHub.paths` → `PathsConfig`），不是模块——2026-12-13
        S6 facade 落地后这是合法入口，被子串匹配误伤属假红。
        """
        hits: list[str] = []
        self_path = Path(__file__).resolve()
        for base in ("src", "tests"):
            for path in (REPO_ROOT / base).rglob("*.py"):
                if "attic" in path.parts or "testcase" in path.parts:
                    continue
                if path.resolve() == self_path:
                    continue          # 本文件自带这些字面量（断言用），不自查
                text = path.read_text(encoding="utf-8", errors="replace")
                for fname in MIGRATED:
                    for prefix in ("paths.", "P.", "paths_mod."):
                        needle = f"{prefix}{fname}("
                        for m in re.finditer(re.escape(needle), text):
                            prev = text[m.start() - 1] if m.start() > 0 else ""
                            if prev and (prev.isalnum() or prev in "._"):
                                continue  # 属性链（hub.paths.data_dir(）或标识符的一部分
                            hits.append(f"{path.relative_to(REPO_ROOT)}: {needle}")
        assert not hits, "仍有模块属性调用:\n" + "\n".join(hits)


class TestSubstituteIsEffective:
    """替身有效性验证：monkeypatch 必须**测得到东西**。

    批次 4 的替身打点是类属性 `PathsConfig.dotenv_path`。打模块属性会静默
    失效（假绿），打实例属性在 monkeypatch 回滚后会留残留在共享单例上。
    """

    def test_patching_the_class_attribute_changes_behaviour(self, monkeypatch):
        """打类属性确实生效 —— 替身有效，不是假绿。"""
        import agentnodes.foundation.config.paths as paths_mod

        sentinel = Path("Z:/fake-dotenv-path")
        monkeypatch.setattr(PathsConfig, "dotenv_path", lambda self, *a, **k: sentinel)
        assert PathsConfig.current().dotenv_path() == sentinel
        assert paths_mod.PathsConfig.dotenv_path(PathsConfig.current()) == sentinel

    def test_patching_a_module_attribute_would_be_ineffective(self):
        """模块级没有 `dotenv_path` 属性可打 —— 这正是「打模块属性假绿」的原因。"""
        import agentnodes.foundation.config.paths as paths_mod

        assert not hasattr(paths_mod, "dotenv_path")

"""goal 域校验注册与存储工具门禁（P3-1 补测批 · 2026-12-03）。

依据：``docs/design/test-coverage-audit-and-plan-20261203.md`` §5-P3。

**为什么补这里**：``apps/goal/validator_registry.py``（54.1%）与
``apps/goal/store_utils.py``（55.4%）是 B 研究域里最低覆盖的两个文件，
而 goal 是仓库**唯一的大业务域**。两块内容都是**纯函数 / 纯注册表**，
补测成本极低，但语义权重不低：

- ``_safe_run_id`` 是**路径穿越防护**：bare run id 只允许「单段、非绝对、
  不是 . 或 ..」——改松 = 用户给的 ``../../etc`` 能逃出工作区；
- ``_label_similarity`` 是 goal 判重的相似度口径（字符三元组 Jaccard），
  改口径 = 判重结果漂移、历史可比性断掉；
- ``ValidatorRegistry`` 是 workflow YAML 按 agent 名引用校验器的入口，
  ``is_valid_result`` 的 None 语义（**缺结果不算无效**）决定流程是
  「拦住」还是「放行」。

诚实边界：不覆盖 ``goal/store.py`` / ``workflow.py`` 的数据库主干路径
（需要构造旧库样本与多表关系，属另一批）。
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from pathlib import Path

import pytest

from agentnodes.apps.goal import store_utils
from agentnodes.apps.goal.validator_registry import (
    ValidatorRegistry,
    register_default_validators,
)

# ── validator_registry ───────────────────────────────────────────────


class _Val:
    def __init__(self, valid: bool = True, errors: list[str] | None = None):
        self.valid = valid
        self.errors = errors or []

    def validate(self, agent_name: str, output: dict):  # noqa: ANN001, ANN202
        return self


@dataclass
class _Plain:
    pass


class _Color(Enum):
    RED = "red"
    BLUE = "blue"


@dataclass
class _WithEnum:
    name: str
    color: _Color


class TestValidatorRegistry:
    @pytest.fixture(autouse=True)
    def _clean(self):
        ValidatorRegistry.clear()
        yield
        ValidatorRegistry.clear()

    @pytest.fixture()
    def stub_validator_module(self, monkeypatch):
        """把真实的 ``AgentValidator`` 换成轻量替身。

        真模块 ``agentnodes.kernel.workflow.validator`` 会拉 **pandas**
        （进而 numpy）——在带 coverage 的跑批里会撞上 numpy 的
        "cannot load module more than once per process"（pandas 在自己
        ``__init__`` 里 ``__import__("numpy")``，与 coverage 的导入时机
        撞车）。这里测的是 **bootstrap 逻辑**（注册哪 9 个名字、是否共用
        一个实例），不需要真的校验器实现。
        """
        import sys
        import types

        stub = types.ModuleType("agentnodes.kernel.workflow.validator")

        class _AgentValidator:
            def validate(self, agent_name: str, output: dict) -> None:
                return None

        stub.AgentValidator = _AgentValidator
        monkeypatch.setitem(
            sys.modules, "agentnodes.kernel.workflow.validator", stub,
        )
        return stub

    def test_register_get_list(self):
        v = _Val()
        ValidatorRegistry.register("researcher", v)
        assert ValidatorRegistry.get("researcher") is v
        assert ValidatorRegistry.list_registered() == ["researcher"]

    def test_get_missing_returns_none(self):
        assert ValidatorRegistry.get("nobody") is None

    def test_register_overwrites(self):
        ValidatorRegistry.register("a", _Val())
        second = _Val()
        ValidatorRegistry.register("a", second)
        assert ValidatorRegistry.get("a") is second
        assert ValidatorRegistry.list_registered() == ["a"]

    def test_clear_drops_everything(self):
        ValidatorRegistry.register("a", _Val())
        ValidatorRegistry.clear()
        assert ValidatorRegistry.list_registered() == []

    def test_is_valid_result_none_means_valid(self):
        """None → 有效（缺结果不等于结果非法）。"""
        assert ValidatorRegistry.is_valid_result(None) is True

    def test_is_valid_result_reads_valid_flag(self):
        assert ValidatorRegistry.is_valid_result(_Val(valid=True)) is True
        assert ValidatorRegistry.is_valid_result(_Val(valid=False)) is False

    def test_is_valid_result_without_flag_defaults_to_valid(self):
        assert ValidatorRegistry.is_valid_result(_Plain()) is True

    def test_default_bootstrap_registers_nine_agents(self, stub_validator_module):
        register_default_validators()
        names = set(ValidatorRegistry.list_registered())
        assert names == {
            "researcher",
            "factor_analyst",
            "strategist",
            "risk_controller",
            "anti_overfit_analyst",
            "data_quality",
            "portfolio_construction",
            "attribution_analyst",
            "backtest_diagnostics",
        }

    def test_default_bootstrap_shares_one_instance(self, stub_validator_module):
        """9 个 agent 共用一个内部按名分派的校验器实例。"""
        register_default_validators()
        instances = {
            id(ValidatorRegistry.get(n))
            for n in ValidatorRegistry.list_registered()
        }
        assert len(instances) == 1

    def test_bootstrap_survives_missing_validator_module(self, monkeypatch):
        """依赖缺失 → 警告并跳过（不炸启动）。

        用 ``sys.modules[name] = None`` 让导入失败——**不要**去 patch
        ``builtins.__import__``：那会破坏 import 系统的递归保护
        （numpy/pandas 在自己 ``__init__`` 里会 ``__import__("numpy")``，
        被劫持后报 "cannot load module more than once per process"）。
        """
        import sys

        monkeypatch.setitem(
            sys.modules, "agentnodes.kernel.workflow.validator", None,
        )
        register_default_validators()
        assert ValidatorRegistry.list_registered() == []


# ── store_utils ──────────────────────────────────────────────────────


class TestJsonDict:
    def test_enum_values_are_unwrapped(self):
        out = store_utils._to_json_dict(_WithEnum(name="x", color=_Color.RED))
        assert out == {"name": "x", "color": "red"}

    def test_plain_dataclass(self):
        out = store_utils._to_json_dict(_Plain())
        assert out == {}


class TestSafeArtifactPath:
    def test_empty_is_none(self):
        assert store_utils._safe_artifact_path(None) is None
        assert store_utils._safe_artifact_path("") is None

    def test_relative_is_resolved_to_absolute(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        out = store_utils._safe_artifact_path("sub/file.txt")
        assert out is not None
        assert out.is_absolute()

    def test_user_prefix_is_expanded(self, monkeypatch, tmp_path):
        monkeypatch.setenv("USERPROFILE", str(tmp_path))
        monkeypatch.setenv("HOME", str(tmp_path))
        out = store_utils._safe_artifact_path("~/artifact.txt")
        assert out is not None
        assert str(tmp_path) in str(out)


class TestSafeRunId:
    """bare run id → 路径（**路径穿越防护**）。"""

    def test_empty_is_none(self):
        assert store_utils._safe_run_id(None) is None
        assert store_utils._safe_run_id("") is None
        assert store_utils._safe_run_id("   ") is None

    def test_single_segment_accepted(self):
        out = store_utils._safe_run_id("run-001")
        assert out is not None
        assert out.name == "run-001"

    def test_absolute_path_rejected(self):
        assert store_utils._safe_run_id("C:/Windows/System32") is None
        assert store_utils._safe_run_id("/etc/passwd") is None

    def test_traversal_rejected(self):
        """多段路径（含 ..）一律拒绝。"""
        assert store_utils._safe_run_id("../escape") is None
        assert store_utils._safe_run_id("a/b") is None
        assert store_utils._safe_run_id("..") is None
        assert store_utils._safe_run_id(".") is None


class TestLabelSimilarity:
    def test_empty_is_zero(self):
        assert store_utils._label_similarity("", "abc") == 0.0
        assert store_utils._label_similarity("abc", "") == 0.0

    def test_identical_is_one(self):
        assert store_utils._label_similarity("momentum", "momentum") == 1.0
        assert store_utils._label_similarity("Momentum", "momentum") == 1.0

    def test_shorter_than_trigram_is_zero(self):
        """不足 3 个字符 → 没有三元组 → 0（不是 1.0）。"""
        assert store_utils._label_similarity("ab", "abc") == 0.0

    def test_similar_labels_score_high(self):
        near = store_utils._label_similarity("momentum_20", "momentum_30")
        far = store_utils._label_similarity("momentum_20", "volatility_breakout")
        assert near > far
        assert 0.0 < near <= 1.0

    def test_is_symmetric(self):
        a, b = "alpha_gamma", "alpha_gamma_v2"
        assert store_utils._label_similarity(a, b) == store_utils._label_similarity(b, a)


class TestDefaultDbPath:
    """goal 库路径解析：规范名优先 → 旧别名兜底 → 数据目录默认。

    这条优先级链是「同一事实来源」契约（``foundation.storage.sqlite``
    的 ``resolve_db_path``）：L1 入口（API / CLI ``--goal-db``）与
    ``apps/goal`` 必须解析到**同一个库**，否则会出现「界面改的是 A、
    agent 写的是 B」。
    """

    _ALL_ENV = (
        "AGENTNODES_GOAL_DB_PATH",
        "AN_GOAL_DB_PATH",
        "QUANTNODES_RESEARCH_GOAL_DB_PATH",
        "STRATEGY_RESEARCH_GOAL_DB",
    )

    @pytest.fixture()
    def _no_env(self, monkeypatch):
        for name in self._ALL_ENV:
            monkeypatch.delenv(name, raising=False)

    def test_canonical_env_wins_over_legacy(self, monkeypatch, tmp_path, _no_env):
        canonical = tmp_path / "canonical.db"
        legacy = tmp_path / "legacy.db"
        monkeypatch.setenv("AGENTNODES_GOAL_DB_PATH", str(canonical))
        monkeypatch.setenv("AN_GOAL_DB_PATH", str(legacy))
        assert store_utils._default_db_path() == canonical

    def test_legacy_env_is_fallback(self, monkeypatch, tmp_path, _no_env):
        legacy = tmp_path / "legacy.db"
        monkeypatch.setenv("AN_GOAL_DB_PATH", str(legacy))
        assert store_utils._default_db_path() == legacy

    def test_default_is_data_dir(self, _no_env):
        out = store_utils._default_db_path()
        assert out.name == "goals.db"
        assert isinstance(out, Path)


if __name__ == "__main__":  # pragma: no cover
    pytest.main([__file__, "-q"])

"""Tests for LLMConfig 4-layer merge.

Covers:
    - Code defaults
    - Bridge layer (``~/.agentnodes/llm.json`` via quantnodes_bridge)
    - Env var overrides
    - CLI overrides
    - Priority chain (CLI > env > bridge > defaults)
    - .env loading (no-op when python-dotenv missing)
    - CLI flag mapping helpers

(Yaml/profile system retired in v0.5.0; see ``quantnodes_bridge.py`` for
the canonical reader.)
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from agentnodes.foundation.llm import LLMConfig
from agentnodes.foundation.llm.config import (
    DEFAULT_LLM_CONFIG_PATH,
    ENV_API_KEY,
    ENV_BASE_URL,
    ENV_CONFIG_PATH,
    ENV_LLM_API_KEY,
    ENV_MODEL,
    ENV_PROFILE,
    LLM_JSON_RUNTIME_DEFAULTS,
)

# conftest._purge_llm_env replaces LLMConfig.try_load_dotenv with a no-op per test;
# capture the original here (module import happens before any fixture runs)
# so dotenv-loading tests can re-enable the real implementation.
_ORIGINAL_TRY_LOAD_DOTENV = LLMConfig.try_load_dotenv


# ── Fixtures ────────────────────────────────────────────────────────


@pytest.fixture
def fake_llm_json(tmp_path: Path, monkeypatch) -> Path:
    """Bridge-shaped JSON file pointing LLMConfig at tmp_path."""
    p = tmp_path / "llm.json"
    monkeypatch.setattr(
        "agentnodes.foundation.llm.config.LLMConfig.resolve_bridge_path",
        lambda env: p,
    )
    return p


@pytest.fixture
def clear_env(monkeypatch):
    for k in (ENV_API_KEY, ENV_BASE_URL, ENV_MODEL, ENV_LLM_API_KEY,
              "AGENTNODES__LLM__PROVIDER", "AGENTNODES__LLM__MODEL",
              "AGENTNODES__LLM__BASE_URL", "AGENTNODES__LLM__API_KEY",
              "AGENTNODES__LLM__TIMEOUT", "AGENTNODES__LLM__MAX_RETRIES",
              "AGENTNODES__LLM__MAX_TOKENS", "AGENTNODES__LLM__ENABLED"):
        monkeypatch.delenv(k, raising=False)


# ── Code defaults ────────────────────────────────────────────────────


class TestCodeDefaults:
    def test_defaults_when_no_config(self, clear_env, fake_llm_json):
        fake_llm_json.write_text(json.dumps({"llm": {}}))
        cfg = LLMConfig.load()
        assert cfg.provider == "auto"
        assert cfg.base_url == "https://api.openai.com/v1"
        assert cfg.model == "gpt-4o-mini"
        assert cfg.temperature == 0.7
        # max_tokens falls through to the global conservative default when
        # no provider is specified (provider="auto" → no provider default).
        from agentnodes.foundation.llm.config import _DEFAULT_MAX_TOKENS
        assert cfg.max_tokens == _DEFAULT_MAX_TOKENS
        assert cfg.timeout_s == 60.0
        assert cfg.max_retries == 3
        assert cfg.stream is True
        # Iteration budget defaults (chat bounded, agent high ceiling)
        assert cfg.max_iterations == 50
        assert cfg.agent_max_iterations == 9999


class TestIterationBudget:
    """max_iterations / agent_max_iterations from llm.json."""

    def test_custom_values_from_json(self, clear_env, fake_llm_json):
        fake_llm_json.write_text(json.dumps({
            "llm": {"max_iterations": 30, "agent_max_iterations": 5000},
        }))
        cfg = LLMConfig.load()
        assert cfg.max_iterations == 30
        assert cfg.agent_max_iterations == 5000

    def test_partial_override_preserves_default(self, clear_env, fake_llm_json):
        fake_llm_json.write_text(json.dumps({"llm": {"max_iterations": 7}}))
        cfg = LLMConfig.load()
        assert cfg.max_iterations == 7
        assert cfg.agent_max_iterations == 9999  # untouched default

    def test_non_numeric_ignored(self, clear_env, fake_llm_json):
        fake_llm_json.write_text(json.dumps({
            "llm": {"max_iterations": "many", "agent_max_iterations": 123},
        }))
        cfg = LLMConfig.load()
        # invalid int is dropped → default survives
        assert cfg.max_iterations == 50
        assert cfg.agent_max_iterations == 123


# ── Bridge layer ─────────────────────────────────────────────────────


class TestBridgeLayer:
    def test_bridge_provider_overrides_default(self, clear_env, fake_llm_json):
        fake_llm_json.write_text(json.dumps({"llm": {"provider": "anthropic"}}))
        cfg = LLMConfig.load()
        assert cfg.provider == "anthropic"

    def test_bridge_timeout_overrides_default(self, clear_env, fake_llm_json):
        fake_llm_json.write_text(json.dumps({"llm": {"timeout": 600}}))
        cfg = LLMConfig.load()
        assert cfg.timeout_s == 600.0

    def test_bridge_provider_to_base_url_fallback(
        self, clear_env, fake_llm_json
    ):
        """If provider is set but base_url is omitted, the bridge
        translator falls back to PROVIDER_DEFAULTS."""
        fake_llm_json.write_text(json.dumps({"llm": {"provider": "minimax"}}))
        cfg = LLMConfig.load()
        assert cfg.base_url == "https://api.minimaxi.com/v1"

    def test_bridge_preserves_other_top_level_keys(
        self, clear_env, fake_llm_json
    ):
        """B-side keys like "tools" / "agents" survive the bridge read."""
        fake_llm_json.write_text(json.dumps({
            "tools": ["mcp_tool"],
            "agents": {"planner": "haiku"},
            "llm": {"provider": "openai"},
        }))
        # Reload + verify by re-reading file
        cfg = LLMConfig.load()
        assert cfg.provider == "openai"
        # File still has the B-side keys
        data = json.loads(fake_llm_json.read_text())
        assert data["tools"] == ["mcp_tool"]
        assert data["agents"] == {"planner": "haiku"}

    def test_enabled_false_skips_bridge(
        self, clear_env, fake_llm_json
    ):
        fake_llm_json.write_text(json.dumps(
            {"llm": {"provider": "anthropic", "enabled": False}}
        ))
        cfg = LLMConfig.load()
        assert cfg.provider == "auto"  # bridge disabled → defaults


# ── Env layer ────────────────────────────────────────────────────────


class TestEnvLayer:
    def test_env_model_overrides_default(self, clear_env, fake_llm_json, monkeypatch):
        monkeypatch.setenv(ENV_MODEL, "gpt-4-turbo")
        cfg = LLMConfig.load()
        assert cfg.model == "gpt-4-turbo"

    def test_env_base_url_overrides_default(self, clear_env, fake_llm_json, monkeypatch):
        monkeypatch.setenv(ENV_BASE_URL, "https://custom.example/v1")
        cfg = LLMConfig.load()
        assert cfg.base_url == "https://custom.example/v1"

    def test_env_overrides_bridge(self, clear_env, fake_llm_json, monkeypatch):
        fake_llm_json.write_text(json.dumps({"llm": {"model": "bridge-model"}}))
        monkeypatch.setenv(ENV_MODEL, "env-model")
        cfg = LLMConfig.load()
        assert cfg.model == "env-model"


# ── CLI layer ────────────────────────────────────────────────────────


class TestCliLayer:
    def test_cli_overrides_env(self, clear_env, fake_llm_json, monkeypatch):
        monkeypatch.setenv(ENV_MODEL, "env-model")
        cfg = LLMConfig.load(cli_overrides={"llm_model": "cli-model"})
        assert cfg.model == "cli-model"

    def test_cli_overrides_bridge(self, clear_env, fake_llm_json):
        fake_llm_json.write_text(json.dumps({"llm": {"model": "bridge-model"}}))
        cfg = LLMConfig.load(cli_overrides={"llm_model": "cli-model"})
        assert cfg.model == "cli-model"

    def test_cli_ignores_none_values(self, clear_env, fake_llm_json):
        cfg = LLMConfig.load(cli_overrides={"llm_model": None})
        assert cfg.model == "gpt-4o-mini"  # default

    def test_cli_stream_no_stream(self, clear_env, fake_llm_json):
        cfg = LLMConfig.load(cli_overrides={"llm_stream": False})
        assert cfg.stream is False
        cfg = LLMConfig.load(cli_overrides={"llm_no_stream": True})
        assert cfg.stream is False


# ── Priority chain ───────────────────────────────────────────────────


class TestPriority:
    def test_cli_wins_over_all(
        self, clear_env, fake_llm_json, monkeypatch
    ):
        fake_llm_json.write_text(json.dumps(
            {"llm": {"model": "bridge", "base_url": "https://bridge/v1"}}
        ))
        monkeypatch.setenv(ENV_MODEL, "env")
        monkeypatch.setenv(ENV_BASE_URL, "https://env/v1")
        cfg = LLMConfig.load(cli_overrides={
            "llm_model": "cli",
            "llm_base_url": "https://cli/v1",
        })
        assert cfg.model == "cli"
        assert cfg.base_url == "https://cli/v1"

    def test_env_wins_over_bridge(
        self, clear_env, fake_llm_json, monkeypatch
    ):
        fake_llm_json.write_text(json.dumps(
            {"llm": {"model": "bridge"}}
        ))
        monkeypatch.setenv(ENV_MODEL, "env")
        cfg = LLMConfig.load()
        assert cfg.model == "env"


# ── Helpers ──────────────────────────────────────────────────────────


class TestHelpers:
    def test_env_to_overrides_only_known_keys(self):
        out = LLMConfig.env_to_overrides({
            ENV_BASE_URL: "x", ENV_MODEL: "y",
            "UNRELATED_KEY": "z",
        })
        assert out == {"base_url": "x", "model": "y"}

    def test_env_to_overrides_skips_empty(self):
        out = LLMConfig.env_to_overrides({ENV_BASE_URL: "", ENV_MODEL: "y"})
        assert out == {"model": "y"}

    def test_cli_to_overrides_only_llm_prefixed(self):
        out = LLMConfig.cli_to_overrides({
            "llm_model": "x", "model": "y", "unrelated": "z",
        })
        assert out["model"] == "x"
        assert "unrelated" not in out

    def test_cli_to_overrides_handles_special_keys(self):
        out = LLMConfig.cli_to_overrides({
            "llm_temperature": "0.5",
            "llm_max_tokens": "100",
            "llm_timeout": "120",
            "llm_max_retries": "5",
            "llm_seed": "42",
        })
        assert out["temperature"] == 0.5
        assert out["max_tokens"] == 100
        assert out["timeout_s"] == 120.0
        assert out["max_retries"] == 5
        assert out["seed"] == 42

    def test_load_api_key_precedence(self, monkeypatch):
        monkeypatch.delenv(ENV_API_KEY, raising=False)
        monkeypatch.delenv(ENV_LLM_API_KEY, raising=False)
        # Neither set
        assert LLMConfig.load_api_key_from_env() == ""
        # Only LLM_API_KEY
        monkeypatch.setenv(ENV_LLM_API_KEY, "sk-quantnodes")
        assert LLMConfig.load_api_key_from_env() == "sk-quantnodes"
        # Both set: OPENAI wins
        monkeypatch.setenv(ENV_API_KEY, "sk-openai")
        assert LLMConfig.load_api_key_from_env() == "sk-openai"

    def test_apply_api_key_only_when_empty(self):
        cfg = LLMConfig(api_key="")
        out = cfg.apply_api_key(env={ENV_API_KEY: "sk-x"})
        assert out.api_key == "sk-x"
        # already set → unchanged
        cfg2 = LLMConfig(api_key="existing")
        out2 = cfg2.apply_api_key(env={ENV_API_KEY: "sk-x"})
        assert out2.api_key == "existing"

    def test_find_llm_config_path(self, monkeypatch):
        # conftest sets AGENTNODES_LLM_CONFIG for test isolation;
        # clear it here to verify the default path resolution.
        monkeypatch.delenv(ENV_CONFIG_PATH, raising=False)
        p = LLMConfig.find_config_path()
        assert p.name == "llm.json"
        assert ".agentnodes" in str(p)


# ── llm.json 缺键时的运行时默认值 ─────────────────────────────────


class TestRuntimeDefaults:
    """llm.json 缺键 → 运行时真正生效的默认值（config_audit 的报告口径）。

    回归：config_audit 曾把 init 向导建议值（300 / 2）当成默认值报告，
    与运行时实际值（60.0 / 3）矛盾。
    """

    def test_missing_timeout_key_falls_back_to_60(self, clear_env, fake_llm_json):
        """llm.json 无 timeout 键 → timeout_s 取 dataclass 默认 60.0。"""
        fake_llm_json.write_text(json.dumps({"llm": {"provider": "minimax"}}))
        cfg = LLMConfig.load()
        assert cfg.timeout_s == 60.0

    def test_missing_max_retries_key_falls_back_to_3(self, clear_env, fake_llm_json):
        """llm.json 无 max_retries 键 → max_retries 取 dataclass 默认 3。"""
        fake_llm_json.write_text(json.dumps({"llm": {"provider": "minimax"}}))
        cfg = LLMConfig.load()
        assert cfg.max_retries == 3

    def test_runtime_defaults_table_matches_dataclass(self):
        """单一真源：表里的数必须就是 LLMConfig 的 dataclass 默认值。

        改了 dataclass 默认值而表没跟上 → 报告又会与运行时漂移。
        """
        assert LLM_JSON_RUNTIME_DEFAULTS["timeout"] == LLMConfig.timeout_s == 60.0
        assert LLM_JSON_RUNTIME_DEFAULTS["max_retries"] == LLMConfig.max_retries == 3

    def test_runtime_defaults_table_covers_audited_fields(self):
        """C4 审计的字段都要能在表里查到（timeout 走 timeout_s 改名映射）。"""
        from agentnodes.foundation.llm.config_audit import _REQUIRED_LLM_FIELDS

        for field in _REQUIRED_LLM_FIELDS:
            assert field in LLM_JSON_RUNTIME_DEFAULTS


# ── Constants ────────────────────────────────────────────────────────


class TestConstants:
    def test_env_vars_present(self):
        assert ENV_API_KEY == "OPENAI_API_KEY"
        assert ENV_BASE_URL == "OPENAI_BASE_URL"
        assert ENV_MODEL == "OPENAI_MODEL"
        assert ENV_CONFIG_PATH == "AGENTNODES_LLM_CONFIG"
        assert ENV_LLM_API_KEY == "LLM_API_KEY"

    def test_legacy_env_profile_kept(self):
        """ENV_PROFILE is a back-compat alias and still importable."""
        assert ENV_PROFILE == "AGENTNODES_LLM_PROFILE"

    def test_default_config_path_points_at_quantnodes(self):
        assert DEFAULT_LLM_CONFIG_PATH.name == "llm.json"
        assert ".agentnodes" in str(DEFAULT_LLM_CONFIG_PATH)


# ── .env loading ─────────────────────────────────────────────────────


class TestDotenvLoading:
    def test_no_crash_when_no_dotenv(self, clear_env, fake_llm_json):
        fake_llm_json.write_text(json.dumps({"llm": {}}))
        # Should not raise even if dotenv import fails
        cfg = LLMConfig.load(load_dotenv=False)
        assert cfg.provider == "auto"

    def test_load_dotenv_false_skips(self, clear_env, fake_llm_json):
        fake_llm_json.write_text(json.dumps({"llm": {}}))
        cfg = LLMConfig.load(load_dotenv=False)
        assert cfg.api_key == ""

    def _restore_dotenv(self, monkeypatch) -> None:
        """Re-enable the real LLMConfig.try_load_dotenv (neutralized by conftest)."""
        monkeypatch.setattr(
            LLMConfig, "try_load_dotenv", staticmethod(_ORIGINAL_TRY_LOAD_DOTENV)
        )

    def test_cwd_dotenv_loaded_from_library_frame(self, monkeypatch, tmp_path):
        """Regression: bare ``load_dotenv()`` searches from the library file's
        location, not the process cwd, so a workspace ``.env`` was never
        picked up in the serve process. The fix loads ``cwd/.env`` explicitly.
        """
        (tmp_path / ".env").write_text("AN_DOTENV_CWD_ONLY=1\n")
        # Isolate from the host's ~/.agentnodes/.env (real API keys).
        monkeypatch.setenv("HOME", str(tmp_path))
        monkeypatch.setenv("USERPROFILE", str(tmp_path))
        monkeypatch.chdir(tmp_path)
        monkeypatch.delenv("AN_DOTENV_CWD_ONLY", raising=False)
        self._restore_dotenv(monkeypatch)
        _ORIGINAL_TRY_LOAD_DOTENV()
        assert os.environ.get("AN_DOTENV_CWD_ONLY") == "1"

    def test_cwd_dotenv_does_not_override_process_env(self, monkeypatch, tmp_path):
        """dotenv uses override=False: explicit process env vars always win."""
        (tmp_path / ".env").write_text("AN_DOTENV_CWD_ONLY=from-file\n")
        monkeypatch.setenv("AN_DOTENV_CWD_ONLY", "from-process-env")
        monkeypatch.setenv("HOME", str(tmp_path))
        monkeypatch.setenv("USERPROFILE", str(tmp_path))
        monkeypatch.chdir(tmp_path)
        self._restore_dotenv(monkeypatch)
        _ORIGINAL_TRY_LOAD_DOTENV()
        assert os.environ["AN_DOTENV_CWD_ONLY"] == "from-process-env"

    def test_quantnodes_dotenv_still_loaded(self, monkeypatch, tmp_path):
        """The canonical ~/.agentnodes/.env load must keep working."""
        qdir = tmp_path / ".agentnodes"
        qdir.mkdir()
        (qdir / ".env").write_text("AN_DOTENV_QUANTNODES=1\n")
        monkeypatch.setenv("HOME", str(tmp_path))
        monkeypatch.setenv("USERPROFILE", str(tmp_path))
        monkeypatch.chdir(tmp_path)  # cwd has no .env — only quantnodes has it
        self._restore_dotenv(monkeypatch)
        _ORIGINAL_TRY_LOAD_DOTENV()
        assert os.environ.get("AN_DOTENV_QUANTNODES") == "1"

    def test_cwd_dotenv_takes_priority_over_quantnodes_env(self, monkeypatch, tmp_path):
        """cwd .env is loaded before ~/.agentnodes/.env; with override=False
        the earlier (cwd) value wins over a conflicting quantnodes value."""
        (tmp_path / ".env").write_text("AN_DOTENV_BOTH=cwd\n")
        qdir = tmp_path / ".agentnodes"
        qdir.mkdir()
        (qdir / ".env").write_text("AN_DOTENV_BOTH=quantnodes\n")
        monkeypatch.setenv("HOME", str(tmp_path))
        monkeypatch.setenv("USERPROFILE", str(tmp_path))
        monkeypatch.chdir(tmp_path)
        self._restore_dotenv(monkeypatch)
        _ORIGINAL_TRY_LOAD_DOTENV()
        assert os.environ.get("AN_DOTENV_BOTH") == "cwd"

# ── dotenv 读取位置跟随 profile ─────────────────────────────────────


class TestDotenvLoadingFollowsProfile:
    """dotenv 读取位置必须跟随 profile（与向导写入位置一致）。

    **回归锁**：此前读侧硬编码 ``~/.agentnodes/.env``，不读 profile——
    quantnodes 档下向导把密钥写进 ``~/.quantnodes/.env``，而
    ``LLMConfig.load()`` 仍读 ``~/.agentnodes/.env``，密钥读不到（用户表现为
    「init 说成功了，但 LLM 还是没配上」）。
    """

    @pytest.fixture
    def default_profile(self, monkeypatch):
        """强制默认档并清掉数据目录覆盖（宿主可能带着 quantnodes 档）。"""
        for var in (
            "AGENTNODES_PROFILE",
            "AN_DATA_PROFILE",
            "AGENTNODES_DATA_DIR",
        ):
            monkeypatch.delenv(var, raising=False)

    @staticmethod
    def _restore_dotenv(monkeypatch) -> None:
        """Re-enable the real LLMConfig.try_load_dotenv (neutralized by conftest)."""
        monkeypatch.setattr(
            LLMConfig, "try_load_dotenv", staticmethod(_ORIGINAL_TRY_LOAD_DOTENV)
        )

    @staticmethod
    def _isolate_home(monkeypatch, tmp_path) -> None:
        """把 home 指到 tmp_path（Windows 下 Path.home() 读 USERPROFILE）。"""
        monkeypatch.setenv("HOME", str(tmp_path))
        monkeypatch.setenv("USERPROFILE", str(tmp_path))
        monkeypatch.chdir(tmp_path)  # cwd 无 .env —— 只有 profile 目录有

    def test_quantnodes_profile_reads_quantnodes_env(
        self, default_profile, monkeypatch, tmp_path
    ):
        """quantnodes 档：读到的是 ~/.quantnodes/.env（向导写入的位置）。"""
        self._isolate_home(monkeypatch, tmp_path)
        monkeypatch.setenv("AGENTNODES_PROFILE", "quantnodes")
        qdir = tmp_path / ".quantnodes"
        qdir.mkdir()
        (qdir / ".env").write_text("AN_DOTENV_PROFILE_QUANTNODES=1\n")
        monkeypatch.delenv("AN_DOTENV_PROFILE_QUANTNODES", raising=False)
        self._restore_dotenv(monkeypatch)
        _ORIGINAL_TRY_LOAD_DOTENV()
        assert os.environ.get("AN_DOTENV_PROFILE_QUANTNODES") == "1"

    def test_quantnodes_profile_ignores_agentnodes_env(
        self, default_profile, monkeypatch, tmp_path
    ):
        """quantnodes 档下不再读 ~/.agentnodes/.env（旧行为会读它）。"""
        self._isolate_home(monkeypatch, tmp_path)
        monkeypatch.setenv("AGENTNODES_PROFILE", "quantnodes")
        adir = tmp_path / ".agentnodes"
        adir.mkdir()
        (adir / ".env").write_text("AN_DOTENV_PROFILE_AGENTNODES=1\n")
        monkeypatch.delenv("AN_DOTENV_PROFILE_AGENTNODES", raising=False)
        self._restore_dotenv(monkeypatch)
        _ORIGINAL_TRY_LOAD_DOTENV()
        assert os.environ.get("AN_DOTENV_PROFILE_AGENTNODES") is None

    def test_default_profile_reads_agentnodes_env(
        self, default_profile, monkeypatch, tmp_path
    ):
        """默认档：仍是 ~/.agentnodes/.env（行为不变）。"""
        self._isolate_home(monkeypatch, tmp_path)
        adir = tmp_path / ".agentnodes"
        adir.mkdir()
        (adir / ".env").write_text("AN_DOTENV_PROFILE_DEFAULT=1\n")
        monkeypatch.delenv("AN_DOTENV_PROFILE_DEFAULT", raising=False)
        self._restore_dotenv(monkeypatch)
        _ORIGINAL_TRY_LOAD_DOTENV()
        assert os.environ.get("AN_DOTENV_PROFILE_DEFAULT") == "1"

    def test_data_dir_override_follows_read_side(
        self, default_profile, monkeypatch, tmp_path
    ):
        """``AGENTNODES_DATA_DIR`` 覆盖数据目录时，读侧也跟着走。"""
        self._isolate_home(monkeypatch, tmp_path)
        custom = tmp_path / "customdata"
        custom.mkdir()
        (custom / ".env").write_text("AN_DOTENV_PROFILE_DATADIR=1\n")
        monkeypatch.delenv("AN_DOTENV_PROFILE_DATADIR", raising=False)
        monkeypatch.setenv("AGENTNODES_DATA_DIR", str(custom))
        self._restore_dotenv(monkeypatch)
        _ORIGINAL_TRY_LOAD_DOTENV()
        assert os.environ.get("AN_DOTENV_PROFILE_DATADIR") == "1"


# ── compact 段未知键：必须可见（typo 不能静默失效）────────────────────


class TestCompactSectionDeprecatedKeys:
    """compact 段写了**已废弃键**（字段存在但运行期不读）⇒ 告警，措辞与未知键区分。

    回归（讨论纪要裁决 13）：这 7 个字段在 ``RUNTIME_IGNORED_FIELDS`` 里，改它们
    「看起来生效了」其实毫无作用 —— 比 typo 更难自查。未知键 = 键名不在字段集；
    废弃键 = 字段名合法但运行期不读。两类都要可见，且必须能分辨。
    """

    def test_deprecated_key_warns_with_distinct_wording(
        self, clear_env, fake_llm_json, caplog
    ):
        """废弃键告警含键名，且**不**被说成未知键。"""
        fake_llm_json.write_text(
            json.dumps({"llm": {"compact": {"collapse_keep_recent": 3}}}),
        )
        with caplog.at_level("WARNING", logger="agentnodes.foundation.llm.config"):
            cfg = LLMConfig.load()
        messages = [rec.getMessage() for rec in caplog.records]
        assert any("已废弃" in m and "collapse_keep_recent" in m for m in messages)
        assert not any("未知键" in m for m in messages)
        # 字段存在 ⇒ 值仍被接受（本批只标注、不删字段）
        assert cfg.compact_config is not None
        assert cfg.compact_config.collapse_keep_recent == 3

    def test_active_field_does_not_warn(self, clear_env, fake_llm_json, caplog):
        """活字段（资源轴的 threshold_tokens）不产生任何告警。"""
        fake_llm_json.write_text(
            json.dumps({"llm": {"compact": {"threshold_tokens": 8000}}}),
        )
        with caplog.at_level("WARNING", logger="agentnodes.foundation.llm.config"):
            cfg = LLMConfig.load()
        assert not any("已废弃" in rec.getMessage() for rec in caplog.records)
        assert not any("已退役" in rec.getMessage() for rec in caplog.records)
        assert cfg.compact_config.threshold_tokens == 8000


class TestCompactSectionRetiredKeys:
    """M3：行为轴 4 项在 llm.json **退役** ⇒ 告警 + 不参与判定（资源轴不动）。

    回归：行为轴 4 项的真值源在基因域版本链（``tier1_active["compaction"]``），
    llm.json 的同名字段读到即告警、**此值被忽略** —— 写它等于白改。
    """

    def test_retired_key_warns_and_is_ignored(self, clear_env, fake_llm_json, caplog):
        """退役键告警含键名，且**不**被采用；资源轴同段仍生效。"""
        fake_llm_json.write_text(
            json.dumps({
                "llm": {"compact": {
                    "tail_turns": 5,
                    "summary_template": "自定义摘要",
                    "threshold_tokens": 8000,
                }},
            }),
        )
        with caplog.at_level("WARNING", logger="agentnodes.foundation.llm.config"):
            cfg = LLMConfig.load()
        messages = [rec.getMessage() for rec in caplog.records]
        assert any("已退役" in m and "tail_turns" in m for m in messages)
        assert any("已退役" in m and "summary_template" in m for m in messages)
        # 退役键不参与判定 ⇒ 取 dataclass 默认值
        assert cfg.compact_config is not None
        assert cfg.compact_config.tail_turns == 2
        assert cfg.compact_config.summary_template is None
        # 资源轴不动 ⇒ 仍生效
        assert cfg.compact_config.threshold_tokens == 8000

    def test_retired_warning_distinct_from_unknown_and_deprecated(
        self, clear_env, fake_llm_json, caplog
    ):
        """退役键的措辞与未知键 / 废弃键都不同（三类可分辨）。"""
        fake_llm_json.write_text(
            json.dumps({"llm": {"compact": {"tail_turns": 5}}}),
        )
        with caplog.at_level("WARNING", logger="agentnodes.foundation.llm.config"):
            LLMConfig.load()
        messages = [rec.getMessage() for rec in caplog.records]
        assert not any("未知键" in m for m in messages)
        assert not any("已废弃" in m for m in messages)

    def test_only_retired_keys_fall_back_to_defaults(self, clear_env, fake_llm_json):
        """compact 段只剩退役键 ⇒ 基线回落默认，不保留旧值。"""
        fake_llm_json.write_text(
            json.dumps({"llm": {"compact": {"tail_turns": 5}}}),
        )
        cfg = LLMConfig.load()
        assert cfg.compact_config is None or cfg.compact_config.tail_turns == 2


class TestCompactSectionUnknownKeys:
    """llm.json 的 compact 段写了未知键 ⇒ 告警（但仍忽略，不硬失败）。

    回归：``LLMConfig.build_compact_config`` 只取 ``valid_fields`` 交集，多余键
    静默丢弃 ⇒ typo（如 ``threshhold_tokens``）= 配置写了等于没写，且无信号。
    """

    def test_unknown_key_warns(self, clear_env, fake_llm_json, caplog):
        """未知键出现在告警里（含键名）。"""
        fake_llm_json.write_text(
            json.dumps({"llm": {"compact": {"threshhold_tokens": 8000}}}),
        )
        with caplog.at_level("WARNING", logger="agentnodes.foundation.llm.config"):
            LLMConfig.load()
        assert any("threshhold_tokens" in rec.getMessage() for rec in caplog.records)

    def test_known_keys_do_not_warn(self, clear_env, fake_llm_json, caplog):
        """合法键不产生任何告警。"""
        fake_llm_json.write_text(
            json.dumps({
                "llm": {"compact": {
                    "goal_evidence_truncate_chars": 500,
                    "serialize_tool_max_chars": 8000,
                }},
            }),
        )
        with caplog.at_level("WARNING", logger="agentnodes.foundation.llm.config"):
            cfg = LLMConfig.load()
        assert not any("未知键" in rec.getMessage() for rec in caplog.records)
        # 已知键照常生效
        assert cfg.compact_config is not None
        assert cfg.compact_config.goal_evidence_truncate_chars == 500
        assert cfg.compact_config.serialize_tool_max_chars == 8000

    def test_unknown_key_does_not_break_loading(self, clear_env, fake_llm_json):
        """未知键不硬失败：其余键照常解析，加载结果与改动前一致。"""
        fake_llm_json.write_text(
            json.dumps({
                "llm": {"compact": {
                    "threshhold_tokens": 8000,
                    "goal_evidence_truncate_chars": 500,
                }},
            }),
        )
        cfg = LLMConfig.load()
        assert cfg.compact_config is not None
        assert cfg.compact_config.goal_evidence_truncate_chars == 500
        assert not hasattr(cfg.compact_config, "threshhold_tokens")


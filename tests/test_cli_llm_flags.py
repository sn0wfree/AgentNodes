"""Tests for CLI --llm-* flags + integration.

Profile system retired in v0.5.0; LLM config now lives in
``~/.quantnodes/llm.json``. Tests exercise the new model.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from unittest.mock import patch

import pytest

from agentnodes.foundation.config.paths import PathsConfig
from agentnodes.interfaces.cli import (
    _cli_overrides_from_args,
    _cmd_llm_list_profiles,
    build_llm_config,
    main,
)
from agentnodes.interfaces.cli.llm_config import _LLM_PARENT

# ── Parent parser has all expected flags ─────────────────────────────


class TestLLMParentParser:
    def test_parent_parser_has_model(self):
        ns = _LLM_PARENT.parse_args(["--llm-model", "gpt-4o"])
        assert ns.llm_model == "gpt-4o"

    def test_parent_parser_has_base_url(self):
        ns = _LLM_PARENT.parse_args(["--llm-base-url", "https://x"])
        assert ns.llm_base_url == "https://x"

    def test_parent_parser_has_temperature(self):
        ns = _LLM_PARENT.parse_args(["--llm-temperature", "0.5"])
        assert ns.llm_temperature == 0.5

    def test_parent_parser_has_max_tokens(self):
        ns = _LLM_PARENT.parse_args(["--llm-max-tokens", "2048"])
        assert ns.llm_max_tokens == 2048

    def test_parent_parser_has_top_p(self):
        ns = _LLM_PARENT.parse_args(["--llm-top-p", "0.9"])
        assert ns.llm_top_p == 0.9

    def test_parent_parser_has_timeout(self):
        ns = _LLM_PARENT.parse_args(["--llm-timeout", "30"])
        assert ns.llm_timeout == 30.0

    def test_parent_parser_has_max_retries(self):
        ns = _LLM_PARENT.parse_args(["--llm-max-retries", "5"])
        assert ns.llm_max_retries == 5

    def test_parent_parser_has_seed(self):
        ns = _LLM_PARENT.parse_args(["--llm-seed", "42"])
        assert ns.llm_seed == 42

    def test_parent_parser_stream_true(self):
        ns = _LLM_PARENT.parse_args(["--llm-stream"])
        assert ns.llm_stream is True

    def test_parent_parser_no_stream(self):
        ns = _LLM_PARENT.parse_args(["--llm-no-stream"])
        assert ns.llm_stream is False

    def test_parent_parser_defaults_none(self):
        ns = _LLM_PARENT.parse_args([])
        assert ns.llm_model is None
        assert ns.llm_temperature is None
        assert ns.llm_stream is None

    def test_parent_parser_unknown_flag_rejected(self):
        with pytest.raises(SystemExit):
            _LLM_PARENT.parse_args(["--llm-bogus", "x"])

    def test_parent_parser_accepts_profile_flag(self):
        """--llm-profile is accepted (single-run provider profile override)."""
        ns = _LLM_PARENT.parse_args(["--llm-profile", "deepseek"])
        assert ns.llm_profile == "deepseek"

    def test_parent_parser_profile_defaults_none(self):
        ns = _LLM_PARENT.parse_args([])
        assert ns.llm_profile is None


# ── Helper functions ─────────────────────────────────────────────────


class TestCliOverridesFromArgs:
    def test_extracts_llm_keys(self):
        ns = argparse.Namespace(
            llm_temperature=0.3,
            llm_stream=True,
            strategy="foo",  # not llm_*
        )
        d = _cli_overrides_from_args(ns)
        assert d == {"llm_temperature": 0.3, "llm_stream": True}

    def test_skips_none_values(self):
        ns = argparse.Namespace(
            llm_model="x", llm_temperature=None,
        )
        d = _cli_overrides_from_args(ns)
        assert d == {"llm_model": "x"}

    def test_none_input(self):
        assert _cli_overrides_from_args(None) == {}

    def test_empty_namespace(self):
        ns = argparse.Namespace()
        assert _cli_overrides_from_args(ns) == {}


class TestBuildLLMConfig:
    def test_no_args_returns_defaults(self, monkeypatch):
        """Without any config source, returns dataclass defaults."""
        # Clear everything and point bridge path at a missing file
        for k in ("OPENAI_API_KEY", "OPENAI_BASE_URL", "OPENAI_MODEL",
                  "LLM_API_KEY", "AGENTNODES__LLM__PROVIDER"):
            monkeypatch.delenv(k, raising=False)
        monkeypatch.setattr(
            "agentnodes.foundation.llm.config.LLMConfig.resolve_bridge_path",
            lambda env: Path("/tmp/__definitely_missing__.json"),
        )
        cfg = build_llm_config()
        assert cfg.model == "gpt-4o-mini"
        assert cfg.provider == "auto"

    def test_bridge_overrides_defaults(self, tmp_path, monkeypatch):
        """bridge layer sets provider→model/base_url."""
        for k in ("OPENAI_API_KEY", "OPENAI_BASE_URL", "OPENAI_MODEL",
                  "LLM_API_KEY", "AGENTNODES__LLM__PROVIDER"):
            monkeypatch.delenv(k, raising=False)
        llm = tmp_path / "llm.json"
        llm.write_text(json.dumps({"llm": {
            "provider": "anthropic",
            "model": "claude-3-5-sonnet-latest",
            "base_url": "https://api.anthropic.com/v1",
        }}))
        monkeypatch.setattr(
            "agentnodes.foundation.llm.config.LLMConfig.resolve_bridge_path",
            lambda env: llm,
        )
        cfg = build_llm_config()
        assert cfg.provider == "anthropic"
        assert cfg.model == "claude-3-5-sonnet-latest"
        assert cfg.base_url == "https://api.anthropic.com/v1"

    def test_cli_overrides_bridge(self, tmp_path, monkeypatch):
        llm = tmp_path / "llm.json"
        llm.write_text(json.dumps({"llm": {"model": "bridge-model"}}))
        monkeypatch.setattr(
            "agentnodes.foundation.llm.config.LLMConfig.resolve_bridge_path",
            lambda env: llm,
        )
        cfg = build_llm_config(cli_overrides={"llm_model": "cli-model"})
        assert cfg.model == "cli-model"


class TestListProfiles:
    def test_no_bridge_returns_helpful_message(
        self, tmp_path, monkeypatch, capsys
    ):
        monkeypatch.setattr(
            "agentnodes.foundation.llm.config.LLMConfig.find_config_path",
            lambda: tmp_path / "missing.json",
        )
        result = _cmd_llm_list_profiles()
        assert result == 0
        captured = capsys.readouterr()
        assert "LLM config" in captured.out


# ── Top-level CLI integration ────────────────────────────────────────


class TestMainCLI:
    def test_llm_list_profiles_exits_zero(
        self, tmp_path, monkeypatch, capsys
    ):
        monkeypatch.setattr(
            "agentnodes.foundation.llm.config.LLMConfig.find_config_path",
            lambda: tmp_path / "missing.json",
        )
        with patch("sys.argv", ["prog", "--llm-list-profiles"]):
            assert main() == 0
        captured = capsys.readouterr()
        assert "LLM config" in captured.out

    def test_subcommand_without_llm_flags(self):
        """`init` runs the credentials wizard (tested with --help)."""
        with patch("sys.argv", ["prog", "init", "--help"]):
            try:
                main()
            except SystemExit as exc:
                assert exc.code == 0, "init --help should exit 0"
            except Exception:
                pass

    def test_no_command_shows_help(self, capsys):
        with patch("sys.argv", ["prog"]):
            assert main() == 0
        captured = capsys.readouterr()
        assert "usage" in captured.out.lower() or "agentnodes" in captured.out




# ── llm 子命令帮助文本：路径必须指向真实读写位置 ────────────────────


def _home_relative(text: str) -> Path:
    """把 ``~/.agentnodes/llm.json`` 还原成真实绝对路径。"""
    assert text.startswith('~/'), f'期望 home 相对写法，实际: {text!r}'
    return Path.home() / text[2:]


class TestLLMSubcommandHelpPaths:
    """``agentnodes llm --help`` 的路径文案必须跟着当前 profile 走。

    **回归锁**：此前帮助文本硬编码 ``~/.quantnodes/llm.json`` /
    ``~/.quantnodes/.env``，而该命令实际读写的是当前 profile 解析出的
    位置（默认档 ``~/.agentnodes/``）——用户照着帮助文本去排查会白跑一趟。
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
    def _run_help() -> None:
        """跑一次 ``agentnodes llm --help``（argparse 打印后退出）。"""
        with patch("sys.argv", ["prog", "llm", "--help"]):
            with pytest.raises(SystemExit) as exc:
                main()
        assert exc.value.code == 0

    def test_help_points_at_actual_paths(self, default_profile, capsys):
        self._run_help()
        out = capsys.readouterr().out

        # 旧品牌路径不再出现在用户可见的帮助文本里。
        assert "~/.quantnodes/llm.json" not in out
        assert "~/.quantnodes/.env" not in out
        # 默认档的真实位置确实出现在帮助文本里。
        assert "~/.agentnodes/llm.json" in out
        assert "~/.agentnodes/.env" in out

    def test_help_paths_match_resolved_targets(self, default_profile, capsys):
        """帮助文本里的路径还原后 == 该命令真正读写的路径（不是自证同源）。"""
        self._run_help()
        out = capsys.readouterr().out

        rendered_llm_json = PathsConfig.current().display_llm_json_path()
        rendered_dotenv = PathsConfig.current().display_data_file(
            PathsConfig.current().dotenv_path()
        )
        assert rendered_llm_json in out
        assert rendered_dotenv in out
        # 还原成绝对路径后，必须等于本命令真正读写的目标。
        assert (_home_relative(rendered_llm_json)
                == PathsConfig.current().llm_json_path())
        assert (_home_relative(rendered_dotenv)
                == PathsConfig.current().dotenv_path())

    def test_help_follows_profile_switch(self, default_profile, monkeypatch, capsys):
        """切到 quantnodes 档后，帮助文本跟着走。"""
        monkeypatch.setenv("AGENTNODES_PROFILE", "quantnodes")
        self._run_help()
        out = capsys.readouterr().out

        assert "~/.quantnodes/llm.json" in out
        assert "~/.quantnodes/.env" in out
        assert "~/.agentnodes/llm.json" not in out

    def test_no_args_output_shows_resolved_paths(self, default_profile, capsys):
        """无参运行时打印的用法文案同样指向真实位置。"""
        from types import SimpleNamespace

        from agentnodes.interfaces.cli.commands import llm as llm_cmd

        args = SimpleNamespace(list=False, use=None, show=False, add_key=None)
        assert llm_cmd.cmd_llm(args) == 0
        out = capsys.readouterr().out

        assert PathsConfig.current().display_llm_json_path() in out
        assert (PathsConfig.current().display_data_file(
            PathsConfig.current().dotenv_path()) in out)
        assert "~/.quantnodes/llm.json" not in out

# ── End-to-end config propagation ────────────────────────────────────


class TestConfigPropagation:
    """Verify CLI flags → LLMConfig.load() → LLMConfig instance."""

    def test_flags_override_bridge(self, tmp_path, monkeypatch):
        llm = tmp_path / "llm.json"
        llm.write_text(json.dumps({"llm": {"model": "bridge-model"}}))
        monkeypatch.setattr(
            "agentnodes.foundation.llm.config.LLMConfig.resolve_bridge_path",
            lambda env: llm,
        )
        from agentnodes.foundation.llm import LLMConfig
        cfg = LLMConfig.load(cli_overrides={
            "llm_temperature": 0.05,
            "llm_max_tokens": 1024,
        })
        assert cfg.model == "bridge-model"
        assert cfg.temperature == 0.05
        assert cfg.max_tokens == 1024

    def test_env_var_priority(self, tmp_path, monkeypatch):
        llm = tmp_path / "llm.json"
        llm.write_text(json.dumps({"llm": {"model": "bridge-model"}}))
        monkeypatch.setattr(
            "agentnodes.foundation.llm.config.LLMConfig.resolve_bridge_path",
            lambda env: llm,
        )
        from agentnodes.foundation.llm import LLMConfig
        cfg = LLMConfig.load(
            cli_overrides={"llm_model": "cli-model"},
            env={"OPENAI_MODEL": "env-model"},
        )
        assert cfg.model == "cli-model"  # CLI > env > bridge

    def test_4_layer_priority(self, tmp_path, monkeypatch):
        """CLI > env > bridge > defaults."""
        llm = tmp_path / "llm.json"
        llm.write_text(json.dumps({"llm": {"model": "bridge-model"}}))
        monkeypatch.setattr(
            "agentnodes.foundation.llm.config.LLMConfig.resolve_bridge_path",
            lambda env: llm,
        )
        from agentnodes.foundation.llm import LLMConfig

        # env override
        cfg_env = LLMConfig.load(env={"OPENAI_MODEL": "env-model"})
        assert cfg_env.model == "env-model"

        # CLI override
        cfg_cli = LLMConfig.load(cli_overrides={"llm_model": "cli-model"})
        assert cfg_cli.model == "cli-model"

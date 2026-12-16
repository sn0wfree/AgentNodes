"""LLM 超时 / 数值转换契约（缺陷收尾项 4）。

**缺陷**：``LLMConfig.load_bridge_dict`` 用 ``coerce_int(out, "timeout_s",
raw.get("timeout"))`` 做类型转换——``int(0.5)`` 静默截断成 **0**：
0.5 秒超时变成 0 秒超时（httpx 收到 0 → 立刻超时），配置里写的和实际
生效的完全是两回事。

同一处还有三个相邻问题：

* ``"0.5"``（字符串）→ ``int()`` 抛 ValueError → 整条转换被跳过 → 回落到
  默认 60 秒（值被静默丢弃）；
* 负数/0 → 原样写进配置（httpx 直接报错）；
* 非法值只记 debug 日志 → 用户看不到任何提示。

**修复**：超时改走 ``coerce_float``（小数按原值保留，非法/边界值记
warning 后保留默认值）；``coerce_int`` 不再截断非整数浮点（记 warning
并跳过）。
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest

from agentnodes.foundation.llm import LLMConfig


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
    for k in (
        "OPENAI_API_KEY", "OPENAI_BASE_URL", "OPENAI_MODEL", "LLM_API_KEY",
        "AGENTNODES__LLM__PROVIDER", "AGENTNODES__LLM__MODEL",
        "AGENTNODES__LLM__BASE_URL", "AGENTNODES__LLM__API_KEY",
        "AGENTNODES__LLM__TIMEOUT", "AGENTNODES__LLM__MAX_RETRIES",
        "AGENTNODES__LLM__MAX_TOKENS", "AGENTNODES__LLM__ENABLED",
        "AGENTNODES_LLM_WALLCLOCK_TIMEOUT",
    ):
        monkeypatch.delenv(k, raising=False)


class TestTimeoutFromBridge:
    """llm.json 的 timeout → LLMConfig.timeout_s。"""

    def test_fractional_timeout_is_preserved(self, clear_env, fake_llm_json):
        """0.5 秒就是 0.5 秒——修复前被截成 0（立刻超时）。"""
        fake_llm_json.write_text(json.dumps({"llm": {"timeout": 0.5}}))
        cfg = LLMConfig.load()
        assert cfg.timeout_s == 0.5

    def test_fractional_timeout_string_is_parsed(self, clear_env, fake_llm_json):
        """字符串 "0.5" 也按数值解析（修复前整条转换被跳过 → 回落 60）。"""
        fake_llm_json.write_text(json.dumps({"llm": {"timeout": "0.5"}}))
        cfg = LLMConfig.load()
        assert cfg.timeout_s == 0.5

    def test_integer_timeout_still_applies(self, clear_env, fake_llm_json):
        fake_llm_json.write_text(json.dumps({"llm": {"timeout": 600}}))
        cfg = LLMConfig.load()
        assert cfg.timeout_s == 600.0

    def test_invalid_timeout_keeps_default_and_warns(
        self, clear_env, fake_llm_json, caplog
    ):
        """非法值保留默认值，且**有 warning**（不再静默吞掉）。"""
        fake_llm_json.write_text(json.dumps({"llm": {"timeout": "abc"}}))
        with caplog.at_level(logging.WARNING):
            cfg = LLMConfig.load()
        assert cfg.timeout_s == 60.0
        assert any("timeout_s" in r.message for r in caplog.records)

    def test_zero_timeout_keeps_default(self, clear_env, fake_llm_json):
        """0 超时 = 立刻超时 = 非法边界值 → 保留默认值。"""
        fake_llm_json.write_text(json.dumps({"llm": {"timeout": 0}}))
        cfg = LLMConfig.load()
        assert cfg.timeout_s == 60.0

    def test_negative_timeout_keeps_default(self, clear_env, fake_llm_json):
        fake_llm_json.write_text(json.dumps({"llm": {"timeout": -5}}))
        cfg = LLMConfig.load()
        assert cfg.timeout_s == 60.0


class TestCoerceFloat:
    """coerce_float 自身的边界契约。"""

    def test_zero_is_rejected_by_default(self):
        out: dict = {}
        LLMConfig.coerce_float(out, "timeout_s", 0)
        assert "timeout_s" not in out

    def test_zero_is_allowed_when_asked(self):
        out: dict = {}
        LLMConfig.coerce_float(out, "wallclock_timeout_s", 0, allow_zero=True)
        assert out["wallclock_timeout_s"] == 0.0

    def test_nan_and_inf_are_rejected(self):
        out: dict = {}
        LLMConfig.coerce_float(out, "timeout_s", float("nan"))
        LLMConfig.coerce_float(out, "timeout_s", float("inf"))
        assert "timeout_s" not in out

    def test_bool_is_rejected(self):
        out: dict = {}
        LLMConfig.coerce_float(out, "timeout_s", True)
        assert "timeout_s" not in out


class TestCoerceIntNoTruncation:
    """coerce_int 不再把非整数浮点截断成整数。"""

    def test_fractional_value_is_rejected_not_truncated(self):
        out: dict = {}
        LLMConfig.coerce_int(out, "max_tokens", 0.5)
        assert "max_tokens" not in out

    def test_integral_float_is_accepted(self):
        out: dict = {}
        LLMConfig.coerce_int(out, "max_tokens", 8192.0)
        assert out["max_tokens"] == 8192

    def test_bool_is_rejected(self):
        out: dict = {}
        LLMConfig.coerce_int(out, "max_retries", True)
        assert "max_retries" not in out


class TestWallclockEnv:
    """AGENTNODES_LLM_WALLCLOCK_TIMEOUT 的 0 / 非法值。"""

    def test_zero_disables_wallclock(self, clear_env, fake_llm_json):
        fake_llm_json.write_text(json.dumps({"llm": {}}))
        cfg = LLMConfig.load(env={"AGENTNODES_LLM_WALLCLOCK_TIMEOUT": "0"})
        assert cfg.wallclock_timeout_s == 0.0

    def test_invalid_wallclock_keeps_default(self, clear_env, fake_llm_json):
        fake_llm_json.write_text(json.dumps({"llm": {}}))
        cfg = LLMConfig.load(env={"AGENTNODES_LLM_WALLCLOCK_TIMEOUT": "abc"})
        assert cfg.wallclock_timeout_s == 1800.0

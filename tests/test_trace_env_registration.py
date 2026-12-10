"""Regression: trace 的三个 env 变量必须登记进 settings 且经 settings 读取。

P0 修复：`kernel/agent/telemetry/trace.py` 此前用 ``os.getenv(参数)`` 裸读
``AGENTNODES_TRACE_*``，且三者**均未登记** ``ENV_TABLE``——违反 R-002
（配置读取唯一入口），并同时穿透 ``check_env_access.py`` 与
``tests/test_settings.py`` 两道门禁（两者的扫描器都只认字面量名，
参数形态的读取点对它们不可见）。

本测试锁定：
1. 三个变量在 ``ENV_TABLE`` 中且默认值与源码一致；
2. 源码里**不再有**裸读这三个变量的地方（读取点必须是字面量名）；
3. 行为不变：未设置 / 非法值 / 非正数 → 回落默认；合法正整数 → 生效。
"""
from __future__ import annotations

import importlib
import os
import pathlib
import re

import pytest

from agentnodes.foundation.config.settings import EnvConfig

SRC = pathlib.Path(__file__).resolve().parents[1] / "src" / "agentnodes"

TRACE_VARS = (
    "AGENTNODES_TRACE_TOOL_RESULT_INLINE_LIMIT",
    "AGENTNODES_TRACE_TEXT_INLINE_LIMIT",
    "AGENTNODES_TRACE_PREVIEW_CHARS",
)

EXPECTED_DEFAULTS = {
    "AGENTNODES_TRACE_TOOL_RESULT_INLINE_LIMIT": 50_000,
    "AGENTNODES_TRACE_TEXT_INLINE_LIMIT": 50_000,
    "AGENTNODES_TRACE_PREVIEW_CHARS": 500,
}


def test_trace_vars_are_declared_in_env_table():
    for name in TRACE_VARS:
        assert name in EnvConfig.ENV_TABLE, f"{name} 未登记进 ENV_TABLE"
        setting = EnvConfig.ENV_TABLE[name]
        assert setting.default == EXPECTED_DEFAULTS[name]
        assert setting.kind == "int"


def test_trace_source_has_no_bare_read_of_these_vars():
    """源码里不得再出现这三个变量的裸读（os.getenv / os.environ.get）。"""
    offenders = []
    for path in SRC.rglob("*.py"):
        if "__pycache__" in path.parts:
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        for name in TRACE_VARS:
            for m in re.finditer(
                r"(?:os\.environ\.get|os\.getenv)\([^)]*\b" + name + r"\b", text
            ):
                line_no = text.count("\n", 0, m.start()) + 1
                offenders.append(f"{path.relative_to(SRC)}:{line_no}: {name}")
    assert not offenders, "仍存在裸读：\n" + "\n".join(offenders)


def _reload_trace():
    """重新导入 trace 模块（常量在导入期求值，需要重载才能反映 env 变化）。"""
    mod = importlib.import_module("agentnodes.kernel.agent.telemetry.trace")
    return importlib.reload(mod)


def test_trace_constants_use_defaults_when_unset(monkeypatch):
    for name in TRACE_VARS:
        monkeypatch.delenv(name, raising=False)
    trace = _reload_trace()
    assert trace.TOOL_RESULT_OFFLOAD_THRESHOLD == 50_000
    assert trace.TRACE_TEXT_OFFLOAD_THRESHOLD == 50_000
    assert trace.OFFLOAD_PREVIEW_CHARS == 500


def test_trace_constants_honor_valid_positive_values(monkeypatch):
    monkeypatch.setenv("AGENTNODES_TRACE_TOOL_RESULT_INLINE_LIMIT", "1234")
    monkeypatch.setenv("AGENTNODES_TRACE_TEXT_INLINE_LIMIT", "4321")
    monkeypatch.setenv("AGENTNODES_TRACE_PREVIEW_CHARS", "42")
    trace = _reload_trace()
    assert trace.TOOL_RESULT_OFFLOAD_THRESHOLD == 1234
    assert trace.TRACE_TEXT_OFFLOAD_THRESHOLD == 4321
    assert trace.OFFLOAD_PREVIEW_CHARS == 42


@pytest.mark.parametrize("bad", ["0", "-5", "not-a-number", ""])
def test_trace_constants_fall_back_on_invalid_values(monkeypatch, bad):
    """非法值 / 非正数 → 回落默认（与修复前 _env_int 的语义一致）。"""
    monkeypatch.setenv("AGENTNODES_TRACE_TOOL_RESULT_INLINE_LIMIT", bad)
    trace = _reload_trace()
    assert trace.TOOL_RESULT_OFFLOAD_THRESHOLD == 50_000
    # 恢复默认，避免污染后续用例
    for name in TRACE_VARS:
        os.environ.pop(name, None)

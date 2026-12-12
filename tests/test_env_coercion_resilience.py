"""非法环境变量值不得让进程崩溃（缺陷 C，2026-12-12）。

**缺陷**：多处代码用 ``int(EnvConfig.current().get_str(...))`` /
``float(...)`` 读环境变量。EnvConfig 本就提供 ``get_int`` / ``get_float``
——非法值**回落声明默认值**，不抛错。强转写法绕过了这层兜底：用户把
``AGENTNODES_CHAT_ATTEMPT_TIMEOUT`` 写成 ``abc``，进程在 **import 期**就抛
``ValueError: invalid literal for int()``，CLI / API 根本起不来。

**为什么用子进程**：模块级常量（``DEFAULT_STALL_TIMEOUT`` 等）只在 import
时求值一次 —— 同一进程里改 env 再 import 不算数，必须起独立解释器。
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
SRC = str(ROOT / "src")


def _run_in_subprocess(code: str, env_extra: dict[str, str]) -> subprocess.CompletedProcess:
    """在独立解释器里跑一段代码（PYTHONPATH 指向本仓 src）。"""
    env = dict(os.environ)
    env["PYTHONPATH"] = SRC + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    env.update(env_extra)
    return subprocess.run(
        [sys.executable, "-c", code],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )


# (模块, 模块级常量名, 环境变量名, 声明默认值)
_IMPORT_CASES = [
    (
        "agentnodes.foundation.utils.bg_proc",
        "DEFAULT_STALL_TIMEOUT",
        "AGENTNODES_BACKTEST_STALL_TIMEOUT",
        "300.0",
    ),
    (
        "agentnodes.kernel.session.service",
        "_CHAT_ATTEMPT_TIMEOUT",
        "AGENTNODES_CHAT_ATTEMPT_TIMEOUT",
        "600",
    ),
    (
        "agentnodes.kernel.agent.loop.core",
        "_TOOL_RESULT_HISTORY_MAX",
        "AGENTNODES_TOOL_RESULT_MAX_CHARS",
        "30000",
    ),
]


@pytest.mark.parametrize(
    "module,attr,env_name,expected",
    _IMPORT_CASES,
    ids=[c[0].rsplit(".", 1)[-1] for c in _IMPORT_CASES],
)
def test_illegal_env_value_does_not_break_module_import(module, attr, env_name, expected):
    """非法 env 值 → import 成功，常量回落到声明默认值。"""
    code = f"import {module} as m; print(repr(getattr(m, {attr!r})))"
    proc = _run_in_subprocess(code, {env_name: "not-a-number"})
    assert proc.returncode == 0, f"import 崩了:\n{proc.stderr}"
    assert expected in proc.stdout, f"未回落到声明默认值 {expected}: {proc.stdout!r}"


def test_illegal_env_value_does_not_break_offload_threshold(monkeypatch):
    """运行时读取点：非法阈值不得让事件外置逻辑抛异常。"""
    from agentnodes.kernel.session.loop_events import _LoopEventForwarder

    monkeypatch.setenv("AGENTNODES_LLM_REQUEST_OFFLOAD_THRESHOLD", "12x")
    fake_self = SimpleNamespace(event_bus=SimpleNamespace(_db_path=None))
    out = _LoopEventForwarder._offload_large_fields(
        fake_self, {"system_prompt": "x" * 10}
    )
    # 回落默认阈值 4096 → 10 字符不触发外置
    assert out["system_prompt"] == "x" * 10
    assert "system_prompt_path" not in out


def test_illegal_env_value_does_not_break_cache_config(monkeypatch):
    """缓存配置：非法数值 / 非法枚举 → 回落声明默认值，不抛异常。"""
    from agentnodes.kernel.session.state.cache import CacheConfig, EvictionPolicy

    monkeypatch.setenv("AGENTNODES_CACHE_MIN_ENTRIES", "abc")
    monkeypatch.setenv("AGENTNODES_CACHE_RE_RESOLVE_SEC", "x.y")
    monkeypatch.setenv("AGENTNODES_CACHE_EVICTION", "not-a-policy")
    monkeypatch.setenv("AGENTNODES_CACHE_WRITE_POLICY", "not-a-policy")

    cfg = CacheConfig.from_env()

    assert cfg.min_entries == 1000
    assert cfg.re_resolve_interval_seconds == 60.0
    assert cfg.eviction_policy == EvictionPolicy.LRU

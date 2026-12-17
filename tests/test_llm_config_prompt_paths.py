"""用户可见的 LLM 配置提示 —— 路径必须指向**实际被检查的**文件。

**为什么有这张卡**："serve" 的启动 banner 与 gateway 的 provider 解析报错
此前都硬编码 "~/.quantnodes/llm.json"，而实际检查/解析的是当前 profile 解析出
的 llm.json（默认档 "~/.agentnodes/llm.json"）——用户照着提示去一个根本没被
检查的目录排查，白跑一趟。

**为什么渲染规则落在 foundation（L4）**：这两处文案分属 L1（CLI）与 L3（kernel），
而 L3 不能上行引用 L1（会破层门禁 H2，棘轮基线 L3>L1 已到 2）——所以规则只有
一份、放在两层都能向下依赖的 L4。

本文件锁定：
1. foundation.config.paths 的渲染规则（含 profile 切换）；
2. L3 gateway 的报错文案不再出现旧品牌路径。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from agentnodes.foundation.config.paths import PathsConfig


@pytest.fixture
def default_profile(monkeypatch):
    """强制默认档（agentnodes）并清掉数据目录覆盖。

    **必须清**：宿主环境可能带着 AGENTNODES_PROFILE / AGENTNODES_DATA_DIR
    （quantnodes 档或自定义数据根），那会把渲染结果变成另一条路径——断言就不成立。
    """
    for var in (
        "AGENTNODES_PROFILE",
        "AN_DATA_PROFILE",
        "AGENTNODES_DATA_DIR",
    ):
        monkeypatch.delenv(var, raising=False)


# ── 渲染规则（L4 单源）────────────────────────────────────────────


def test_display_data_dir_renders_home_relative_for_dot_dir(default_profile):
    """点目录（profile 槽位名）→ "~/" + 目录名。"""
    assert (PathsConfig.current().display_data_dir(Path.home() / ".agentnodes")
            == "~/.agentnodes")


def test_display_data_dir_renders_absolute_for_plain_name(default_profile):
    """非点目录（AGENTNODES_DATA_DIR 覆盖等）→ 绝对路径，提示必须能照着走。"""
    target = Path("D:/data/agentnodes")
    assert PathsConfig.current().display_data_dir(target) == str(target)


def test_display_data_file_renders_home_relative(default_profile):
    """文件按父目录规则渲染 → "~/.agentnodes/llm.json"。"""
    assert (
        PathsConfig.current().display_data_file(Path.home() / ".agentnodes" / "llm.json")
        == "~/.agentnodes/llm.json"
    )


def test_display_llm_json_path_defaults_to_agentnodes(default_profile):
    """默认档 → "~/.agentnodes/llm.json"（**不是** "~/.quantnodes/llm.json"）。"""
    assert (PathsConfig.current().display_llm_json_path()
            == "~/.agentnodes/llm.json")


def test_display_llm_json_path_follows_profile(default_profile, monkeypatch):
    """profile 切换时文案自动跟随——提示与实际检查路径永不漂移。"""
    monkeypatch.setenv("AGENTNODES_PROFILE", "quantnodes")
    assert (PathsConfig.current().display_llm_json_path()
            == "~/.quantnodes/llm.json")


def test_display_llm_json_path_is_runtime_evaluated(default_profile, monkeypatch):
    """运行时求值：调用前后 profile 变了，返回值跟着变（不是 import 时快照）。"""
    before = PathsConfig.current().display_llm_json_path()
    monkeypatch.setenv("AGENTNODES_PROFILE", "quantnodes")
    after = PathsConfig.current().display_llm_json_path()
    assert before == "~/.agentnodes/llm.json"
    assert after == "~/.quantnodes/llm.json"


# ── L3 gateway 的报错文案 ────────────────────────────────────────


def test_gateway_provider_error_points_at_actual_llm_json(default_profile, monkeypatch):
    """provider 解析失败时，报错指向**当前 profile 的** llm.json。

    **回归锁**：此前文案硬编码 "~/.quantnodes/llm.json"——默认档下那不是被
    解析的文件，用户会去错误目录排查。
    """
    from agentnodes.foundation.llm import model_hub
    from agentnodes.kernel.gateway import singleton

    def _boom():
        raise ValueError("unknown provider 'nope'")

    monkeypatch.setattr(model_hub, "get_client", _boom)
    singleton.reset_gateway()
    try:
        with pytest.raises(RuntimeError) as ei:
            singleton.get_gateway()
    finally:
        singleton.reset_gateway()

    msg = str(ei.value)
    assert "~/.agentnodes/llm.json" in msg
    assert "~/.quantnodes/llm.json" not in msg


def test_gateway_provider_error_follows_profile(default_profile, monkeypatch):
    """切到 quantnodes 档后，报错文案跟着走——提示永远指向被解析的那份文件。"""
    from agentnodes.foundation.llm import model_hub
    from agentnodes.kernel.gateway import singleton

    def _boom():
        raise ValueError("unknown provider 'nope'")

    monkeypatch.setenv("AGENTNODES_PROFILE", "quantnodes")
    monkeypatch.setattr(model_hub, "get_client", _boom)
    singleton.reset_gateway()
    try:
        with pytest.raises(RuntimeError) as ei:
            singleton.get_gateway()
    finally:
        singleton.reset_gateway()

    assert "~/.quantnodes/llm.json" in str(ei.value)

"""组合式 ``ConfigHub`` facade 的验收测试（S6 · 2026-12-13）。

覆盖面（对应三层配置体系「剩余施工项」S6 的验收条目）：

1. **单例语义**：两次 ``ConfigHub.current()`` 是同一实例；
2. **五域统一取用**：env / paths / llm / compact / platform 都能从 facade 拿到；
3. **不缓存**：admin ``PUT /system/llm`` 写完 llm.json 后 ``hub.llm`` **立即**
   读到新值（facade 缓存 ⇒「改了配置不生效」的回归）；
4. **不 re-export**：``agentnodes.foundation.config`` 包属性上**没有**
   ``ConfigHub``（R-014：re-export 会让 monkeypatch 静默失效）。
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from agentnodes.foundation.compact_config import CompactConfig
from agentnodes.foundation.config.config_hub import PlatformConfig
from agentnodes.foundation.config.hub import ConfigHub
from agentnodes.foundation.config.paths import PathsConfig
from agentnodes.foundation.config.settings import EnvConfig
from agentnodes.foundation.llm.config import LLMConfig


@pytest.fixture
def llm_json_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """把 admin 的**写入目标**与 bridge 的**读取目标**指向同一份临时 llm.json。

    - ``AGENTNODES_LLM_CONFIG`` = bridge 的**单文件覆盖**（命中即只用它，不建链）；
    - ``system._LLM_JSON_PATH`` = admin ``PUT /system/llm`` 的写入目标。

    两者指向同一文件 ⇒ admin 写完，facade 读到的**就是** admin 写的那一份，
    测试才是端到端而非「模拟写入」。
    """
    path = tmp_path / "llm.json"
    monkeypatch.setenv("AGENTNODES_LLM_CONFIG", str(path))
    # profile 选择走 env 优先；清掉宿主残留，免得测试受环境影响。
    monkeypatch.delenv("AGENTNODES_LLM_PROFILE", raising=False)

    from agentnodes.interfaces.api.routers import system

    monkeypatch.setattr(system, "_LLM_JSON_PATH", path)
    return path


# ── 1. 单例语义 ────────────────────────────────────────────────────────


def test_current_returns_same_instance() -> None:
    """进程级单例：两次 current() 是同一实例（与 EnvConfig.current() 同范式）。"""
    assert ConfigHub.current() is ConfigHub.current()
    assert isinstance(ConfigHub.current(), ConfigHub)


# ── 2. 五域统一取用 ────────────────────────────────────────────────────


def test_five_domains_reachable_through_facade() -> None:
    hub = ConfigHub.current()
    assert isinstance(hub.env, EnvConfig)
    assert isinstance(hub.paths, PathsConfig)
    assert isinstance(hub.llm, LLMConfig)
    assert isinstance(hub.compact, CompactConfig)
    assert isinstance(hub.platform, PlatformConfig)


def test_env_and_paths_are_shared_process_instances() -> None:
    """env / paths 走共享实例——告警去重集（进程级状态）不能分裂。"""
    hub = ConfigHub.current()
    assert hub.env is EnvConfig.current()
    assert hub.paths is PathsConfig.current()


def test_domains_are_usable_through_facade(monkeypatch: pytest.MonkeyPatch) -> None:
    """facade 取到的域对象能正常干活（不是空壳）。"""
    hub = ConfigHub.current()
    monkeypatch.setenv("AGENTNODES_PROFILE", "agentnodes")
    assert hub.env.get_str("AGENTNODES_PROFILE") == "agentnodes"
    assert hub.paths.data_dir().name
    assert hub.platform.mailbox.cap >= 2


# ── 3. 不缓存：改了配置立即生效 ────────────────────────────────────────


async def test_admin_llm_write_takes_effect_immediately(llm_json_path: Path) -> None:
    """admin 改 llm.json ⇒ ``hub.llm`` **立刻**生效（facade 不缓存）。

    这是本 facade 最硬的约束（foundation-param-remaining-work-plan-20261210.md
    §6 Q1）：facade 若把 llm 缓存在单例里，admin 端写完配置后系统仍读旧值
    ⇒ 一处明确的「改了配置不生效」回归。
    """
    from agentnodes.interfaces.api.routers.system import LLMConfigUpdate, update_llm_config

    hub = ConfigHub.current()

    await update_llm_config(LLMConfigUpdate(provider="openai", model="gpt-4o-mini"))
    assert llm_json_path.exists(), "admin 写盘失败——测试前提不成立"

    # 写入后立刻读到新值（没有缓存窗口）。
    assert hub.llm.provider == "openai"
    assert hub.llm.model == "gpt-4o-mini"

    # admin 再改一次——仍须立即生效（证明不是「第一次恰好对」）。
    await update_llm_config(LLMConfigUpdate(provider="openai", model="gpt-4.1-mini"))
    assert hub.llm.model == "gpt-4.1-mini"


def test_llm_is_reloaded_not_cached(llm_json_path: Path) -> None:
    """两次取 ``hub.llm`` 是**两个**实例（每次重新 load，不是缓存）。"""
    hub = ConfigHub.current()
    first = hub.llm
    second = hub.llm
    assert first is not second
    assert isinstance(first, LLMConfig)


def test_compact_is_reloaded_not_cached(llm_json_path: Path) -> None:
    """compact 域同样不缓存：llm.json 的 compact 段改了立即生效。

    用的字段是 ``summary_output_tokens``——**不是**行为轴 4 项
    （``tail_turns`` / ``preserve_recent_tokens`` / ``quality_decay`` /
    ``summary_template``，M3 已退役：真值源在基因域版本链，llm.json 里的
    同名字段读到即告警、不参与判定）。
    """
    hub = ConfigHub.current()

    llm_json_path.write_text(
        json.dumps({"llm": {"compact": {"summary_output_tokens": 1234}}}),
        encoding="utf-8",
    )
    assert hub.compact.summary_output_tokens == 1234

    llm_json_path.write_text(
        json.dumps({"llm": {"compact": {"summary_output_tokens": 4321}}}),
        encoding="utf-8",
    )
    assert hub.compact.summary_output_tokens == 4321


def test_compact_falls_back_to_dataclass_defaults(llm_json_path: Path) -> None:
    """llm.json 没有 compact 段 ⇒ 回落 ``CompactConfig()`` 的 dataclass 默认值。"""
    llm_json_path.write_text(json.dumps({"llm": {"provider": "openai"}}), encoding="utf-8")
    hub = ConfigHub.current()
    assert hub.compact == CompactConfig()


def test_platform_is_reloaded_not_cached(monkeypatch: pytest.MonkeyPatch) -> None:
    """平台域不缓存：env 层改了立即生效（与生产调用点同一条装载路径）。"""
    hub = ConfigHub.current()
    monkeypatch.setenv("QNODES_MAILBOX__CAP", "7")
    assert hub.platform.mailbox.cap == 7
    monkeypatch.setenv("QNODES_MAILBOX__CAP", "9")
    assert hub.platform.mailbox.cap == 9


# ── 4. import 路径：走完整路径，包内不做 re-export ────────────────────


def test_import_path_is_full_module_path() -> None:
    """唯一推荐入口：``from agentnodes.foundation.config.hub import ConfigHub``。"""
    from agentnodes.foundation.config.hub import ConfigHub as Direct

    assert Direct is ConfigHub


def test_config_package_does_not_reexport() -> None:
    """``foundation.config`` 包属性上**没有** ConfigHub（R-014：不做 re-export）。

    re-export 会让 ``monkeypatch.setattr(包, "X", ...)`` 打到包属性，
    而消费方 import 的是模块里的那个符号 ⇒ 替身**静默失效**（假绿）。
    """
    import agentnodes.foundation.config as cfg_pkg

    assert not hasattr(cfg_pkg, "ConfigHub")

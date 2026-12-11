"""批 D · LLM 配置双路径兼容 + config.yaml 新格式。

设计：docs/design/llm-config-dual-path-and-yaml-20261111.md。

核心不变量：

1. **`~/.quantnodes/llm.json` 必须能读到**（本批修的真 bug：2026-11-05
   统一数据目录时 CONFIG_PATH 改了、CONFIG_PATHS 没跟上，旧路径退出链）；
2. 链顺序 config.yaml → `.agentnodes/llm.json` → `.quantnodes/llm.json`；
3. `AGENTNODES_LLM_CONFIG` **单文件覆盖**，命中即不建链；
4. **坏文件不静默跳过**（返回 {}，不是 None）——否则用户的坏配置看起来
   像"没配置"；
5. YAML 与 JSON **同一套 `llm` 段 schema**（不是第二套格式）。
"""
from __future__ import annotations

import json

import pytest

from agentnodes.foundation.llm import config as C
from agentnodes.foundation.llm import quantnodes_bridge as QB
from agentnodes.foundation.llm.config import LLMConfig

# ── 1. 路径链定义 ────────────────────────────────────────────────────


def test_config_paths_has_three_entries():
    """链必须是三元素：config.yaml → .agentnodes/llm.json → .quantnodes/llm.json。"""
    assert len(QB.CONFIG_PATHS) == 3
    names = [p.name for p in QB.CONFIG_PATHS]
    assert names == ["config.yaml", "llm.json", "llm.json"]


def test_quantnodes_path_is_in_the_chain():
    """**本批核心回归**：quantnodes 的 llm.json 必须在读取链上。

    2026-11-05 的 bd3f6009 把 CONFIG_PATH 从 quantnodes 目录改到
    agentnodes 目录，但 CONFIG_PATHS 仍是 `(CONFIG_PATH,)`——旧路径就此
    退出读取链，而十几处 docstring 仍宣称它是"兼容回退"。
    """
    from agentnodes.foundation.config.paths import PROFILES

    qn_home = PROFILES["quantnodes"].home_dir_name
    quantnodes_path = QB.CONFIG_PATHS[-1]
    assert quantnodes_path == C.Path.home() / qn_home / "llm.json"
    assert quantnodes_path in QB.CONFIG_PATHS


def test_chain_dirs_come_from_profiles():
    """链里的目录名来自 ``foundation.config.paths.PROFILES``，不是硬编码字面量。

    路径字面量门禁（``check_path_literals``）拦下过一版硬编码旧品牌；
    这条测试保证"取自 PROFILES"这个性质不被后续改动破坏。
    """
    from agentnodes.foundation.config.paths import PROFILES

    an = PROFILES["agentnodes"].home_dir_name
    qn = PROFILES["quantnodes"].home_dir_name
    assert QB.CONFIG_PATHS[0].parent.name == an
    assert QB.CONFIG_PATHS[1].parent.name == an
    assert QB.CONFIG_PATHS[2].parent.name == qn


def test_switching_profile_moves_the_chain(monkeypatch):
    """profile 的目录名若改变，链跟着变（证明不是硬编码）。"""
    from agentnodes.foundation.config.paths import DataProfile

    fake_profiles = {
        "agentnodes": DataProfile("agentnodes", ".renamed-an", "x.db"),
        "quantnodes": DataProfile("quantnodes", ".renamed-qn", "y.db"),
    }
    # 按**模块属性路径**打（字符串形式）：PROFILES 是模块级常量（批次 4 K5 裁决），
    # 不是类属性——全仓已清零「别名 import 模块」的写法。
    monkeypatch.setattr("agentnodes.foundation.config.paths.PROFILES", fake_profiles)
    paths = QB._llm_config_paths()
    assert paths[0].parent.name == ".renamed-an"
    assert paths[2].parent.name == ".renamed-qn"


def test_config_path_is_default_write_target():
    """CONFIG_PATH 现在是"默认写入目标"，不再是"唯一读取位置"。"""
    assert QB.CONFIG_PATH == C.Path.home() / ".agentnodes" / "llm.json"
    assert QB.CONFIG_PATH in QB.CONFIG_PATHS


# ── 2. 链的解析优先级 ────────────────────────────────────────────────


@pytest.fixture
def sandbox_home(tmp_path, monkeypatch):
    """把三个候选路径指到 tmp_path 下（monkeypatch CONFIG_PATHS）。"""
    an = tmp_path / ".agentnodes"
    qn = tmp_path / ".quantnodes"
    an.mkdir()
    qn.mkdir()
    paths = (an / "config.yaml", an / "llm.json", qn / "llm.json")
    monkeypatch.setattr(QB, "CONFIG_PATHS", paths)
    monkeypatch.setattr(C, "CONFIG_PATHS", paths)
    return {"agentnodes": an, "quantnodes": qn, "paths": paths}


def _write_json(path, model: str) -> None:
    path.write_text(json.dumps({"llm": {
        "active_profile": "p",
        "profiles": {"p": {"provider": "minimax", "model": model}},
    }}), encoding="utf-8")


def _write_yaml(path, model: str) -> None:
    path.write_text(
        "version: 2\n"
        "llm:\n"
        "  active_profile: p\n"
        "  profiles:\n"
        "    p:\n"
        "      provider: minimax\n"
        f"      model: {model}\n",
        encoding="utf-8",
    )


def test_yaml_wins_over_both_json(sandbox_home):
    """config.yaml 优先于两个 llm.json。"""
    _write_yaml(sandbox_home["agentnodes"] / "config.yaml", "from-yaml")
    _write_json(sandbox_home["agentnodes"] / "llm.json", "from-an-json")
    _write_json(sandbox_home["quantnodes"] / "llm.json", "from-qn-json")

    resolved = LLMConfig.resolve_bridge_path({})
    assert resolved.name == "config.yaml"
    assert LLMConfig.load_bridge_dict(resolved).get("model") == "from-yaml"


def test_agentnodes_json_wins_over_quantnodes(sandbox_home):
    """没有 config.yaml 时，.agentnodes 优先于 .quantnodes。"""
    _write_json(sandbox_home["agentnodes"] / "llm.json", "from-an-json")
    _write_json(sandbox_home["quantnodes"] / "llm.json", "from-qn-json")

    resolved = LLMConfig.resolve_bridge_path({})
    assert resolved == sandbox_home["paths"][1]
    assert LLMConfig.load_bridge_dict(resolved).get("model") == "from-an-json"


def test_quantnodes_json_is_read_when_it_is_the_only_one(sandbox_home):
    """**本批核心回归**：只有 quantnodes 的 llm.json 时能读到。

    这正是修复前完全失效的场景——quantnodes 用户只有那份配置。
    """
    _write_json(sandbox_home["quantnodes"] / "llm.json", "from-qn-json")

    resolved = LLMConfig.resolve_bridge_path({})
    assert resolved == sandbox_home["paths"][2]
    assert LLMConfig.load_bridge_dict(resolved).get("model") == "from-qn-json"


def test_falls_back_to_write_target_when_nothing_exists(sandbox_home):
    """三个候选都不存在 → 返回写入目标（给诊断用，不崩）。"""
    resolved = LLMConfig.resolve_bridge_path({})
    assert resolved == QB.CONFIG_PATH


# ── 3. env 单文件覆盖 ────────────────────────────────────────────────


def test_env_override_uses_single_file_no_chain(sandbox_home, tmp_path):
    """AGENTNODES_LLM_CONFIG 命中即只用它，不建链。"""
    _write_yaml(sandbox_home["agentnodes"] / "config.yaml", "from-yaml")
    custom = tmp_path / "custom.json"
    _write_json(custom, "from-env")

    resolved = LLMConfig.resolve_bridge_path({"AGENTNODES_LLM_CONFIG": str(custom)})
    assert resolved == custom
    assert LLMConfig.load_bridge_dict(resolved).get("model") == "from-env"


# ── 4. 坏文件不静默跳过 ──────────────────────────────────────────────


def test_broken_yaml_returns_empty_not_none(tmp_path):
    """坏 YAML → {}（"找到了但为空"），**不是** None（"没找到"）。

    返回 None 会让链跳到下一个候选——用户的坏 config.yaml 被静默忽略，
    看起来像"没配置"。这是批 E 治的那类静默失效。
    """
    bad = tmp_path / "config.yaml"
    bad.write_text("llm: [this is: not: valid: yaml", encoding="utf-8")
    assert QB._load_any_path(bad) == {}


def test_broken_json_returns_empty_not_none(tmp_path):
    bad = tmp_path / "llm.json"
    bad.write_text("{not json", encoding="utf-8")
    assert QB._load_any_path(bad) == {}


def test_missing_file_returns_none(tmp_path):
    """真不存在才返回 None（让链继续）。"""
    assert QB._load_any_path(tmp_path / "nope.yaml") is None
    assert QB._load_any_path(tmp_path / "nope.json") is None


def test_broken_yaml_blocks_fallback(sandbox_home):
    """坏 config.yaml **阻止**回退到 llm.json（不静默跳过）。"""
    (sandbox_home["agentnodes"] / "config.yaml").write_text(
        "llm: [bad: yaml", encoding="utf-8")
    _write_json(sandbox_home["agentnodes"] / "llm.json", "should-not-be-used")

    resolved = LLMConfig.resolve_bridge_path({})
    assert resolved.name == "config.yaml"      # 选中了坏的那个
    assert LLMConfig.load_bridge_dict(resolved) == {}  # 解析为空


def test_public_load_does_not_skip_broken_high_priority_config(sandbox_home, caplog):
    (sandbox_home["agentnodes"] / "config.yaml").write_text(
        "llm: [bad: yaml", encoding="utf-8"
    )
    _write_json(sandbox_home["quantnodes"] / "llm.json", "fallback-must-not-win")

    cfg = C.LLMConfig.load(env={}, load_dotenv=False)

    assert cfg.model == "gpt-4o-mini"
    assert "config.yaml" in caplog.text


def test_public_load_explicit_file_overrides_existing_chain(sandbox_home, tmp_path):
    _write_yaml(sandbox_home["agentnodes"] / "config.yaml", "chain-model")
    explicit = tmp_path / "explicit.json"
    _write_json(explicit, "explicit-model")

    cfg = C.LLMConfig.load(
        env={"AGENTNODES_LLM_CONFIG": str(explicit)}, load_dotenv=False
    )

    assert cfg.model == "explicit-model"


def test_empty_yaml_file_is_explicit_empty_config(tmp_path):
    """空 YAML 文件 = 显式空配置（与 JSON 的 {} 同义），不是"没找到"。"""
    empty = tmp_path / "config.yaml"
    empty.write_text("", encoding="utf-8")
    assert QB._load_any_path(empty) == {}


def test_yaml_without_llm_section_is_empty(tmp_path):
    """有内容但没有 llm 段 → {}。"""
    p = tmp_path / "config.yaml"
    p.write_text("version: 2\nother: thing\n", encoding="utf-8")
    assert QB._load_any_path(p) == {}


def test_yaml_top_level_not_mapping(tmp_path):
    p = tmp_path / "config.yaml"
    p.write_text("- just\n- a\n- list\n", encoding="utf-8")
    assert QB._load_any_path(p) == {}


# ── 5. YAML 与 JSON 同一套 schema ────────────────────────────────────


def test_yaml_and_json_produce_same_config(tmp_path):
    """同一份逻辑配置，YAML 与 JSON 解析出**完全相同**的字段。

    这是"不是第二套 schema"的证据：profiles / active_profile / timeout
    的解析路径共用。
    """
    body = {
        "active_profile": "p",
        "timeout": 123,
        "max_retries": 5,
        "profiles": {"p": {
            "provider": "minimax",
            "model": "m1",
            "base_url": "https://example.invalid/v1",
        }},
    }
    js = tmp_path / "a.json"
    js.write_text(json.dumps({"llm": body}), encoding="utf-8")
    yml = tmp_path / "a.yaml"
    yml.write_text(
        "version: 2\nllm:\n  active_profile: p\n  timeout: 123\n"
        "  max_retries: 5\n  profiles:\n    p:\n      provider: minimax\n"
        "      model: m1\n      base_url: https://example.invalid/v1\n",
        encoding="utf-8",
    )

    assert LLMConfig.load_bridge_dict(js) == LLMConfig.load_bridge_dict(yml)


def test_yaml_supports_env_api_key_reference(tmp_path, monkeypatch):
    """YAML 里的 ``api_key: env:VAR`` 与 JSON 同语法、同展开。"""
    monkeypatch.setenv("BATCH_D_TEST_KEY", "sk-from-yaml")
    p = tmp_path / "config.yaml"
    p.write_text(
        "llm:\n  active_profile: p\n  profiles:\n    p:\n"
        "      provider: minimax\n      model: m\n"
        "      api_key: env:BATCH_D_TEST_KEY\n",
        encoding="utf-8",
    )
    md = LLMConfig.load_bridge_dict(p)
    assert md.get("api_key") == "sk-from-yaml"


def test_yaml_never_inlines_plaintext_key(tmp_path):
    """YAML 里写 env: 引用时，config 不持有明文（与 llm.json 同规则）。"""
    p = tmp_path / "config.yaml"
    p.write_text(
        "llm:\n  active_profile: p\n  profiles:\n    p:\n"
        "      provider: minimax\n      model: m\n"
        "      api_key: env:NOT_SET_ANYWHERE_XYZ\n",
        encoding="utf-8",
    )
    md = LLMConfig.load_bridge_dict(p)
    assert md.get("api_key") in ("", None)


# ── 6. yml 后缀同样支持 ──────────────────────────────────────────────


def test_yml_suffix_also_parsed_as_yaml(tmp_path):
    p = tmp_path / "config.yml"
    p.write_text(
        "llm:\n  active_profile: p\n  profiles:\n    p:\n"
        "      provider: minimax\n      model: from-yml\n",
        encoding="utf-8",
    )
    assert LLMConfig.load_bridge_dict(p).get("model") == "from-yml"

# ── 7. per-turn 换模型：模型能力四字段按新模型重解析 ──────────────────
#
# 2026-12-08 缺陷：llm.json 为 model-a 声明的能力覆盖，在 per-turn 换到
# model-b 后原样沿用 → 压缩阈值与图片准入按 A 的数据算（实测：ctx 仍 2000000、
# vision 仍 True）。
# 判据：生效 (provider, model) 对 ≠ 配置层解析出的对 ⇒ 按新模型重新解析。
# 设计：docs/design/per-turn-model-capability-resolve-20261208.md


@pytest.fixture
def capability_llm_json(tmp_path):
    """llm.json：为 model-a 声明四项能力覆盖（值刻意夸张，便于识别串味）。"""
    from agentnodes.foundation.llm import model_catalog

    path = tmp_path / "llm.json"
    path.write_text(json.dumps({"llm": {
        "provider": "openai",
        "model": "model-a",
        "model_context_tokens": 2000000,
        "model_max_output_tokens": 32000,
        "model_supports_vision": True,
        "model_supports_reasoning": True,
    }}), encoding="utf-8")
    # 目录单例的内存缓存跨用例共享——清掉，避免别的用例污染本次断言。
    model_catalog.reset_cache_for_tests()
    yield path
    model_catalog.reset_cache_for_tests()


def _resolve_with(path, **kwargs):
    """按指定 llm.json 解析 provider/model。"""
    from agentnodes.foundation.llm import model_hub

    return model_hub.resolve(env={"AGENTNODES_LLM_CONFIG": str(path)}, **kwargs)


def test_same_model_keeps_declared_capability_fields(capability_llm_json):
    """声明针对的就是当前模型 ⇒ 原样保留（不被重解析改写）。

    这是另一半不变量：修复不能变成"一律重解析"——用户为当前模型写的窗口
    与能力位必须仍然生效。
    """
    cfg = _resolve_with(
        capability_llm_json, provider="openai", model="model-a"
    ).config

    assert cfg.model == "model-a"
    assert cfg.model_context_tokens == 2000000
    assert cfg.model_max_output_tokens == 32000
    assert cfg.model_supports_vision is True
    assert cfg.model_supports_reasoning is True


def test_declared_vision_still_applies_to_the_same_model(capability_llm_json):
    """同模型时，消费侧的图片准入仍认用户的 vision 声明。"""
    from agentnodes.foundation.llm.model_catalog import get_default_catalog
    from agentnodes.foundation.llm.vision import model_supports_images

    cfg = _resolve_with(
        capability_llm_json, provider="openai", model="model-a"
    ).config

    assert model_supports_images(cfg, get_default_catalog()) is True


def test_switching_model_uses_new_models_catalog_values(capability_llm_json):
    """换到目录里有数据的模型 ⇒ 四个字段取**新模型**的目录值。

    绝对值断言（R-009）：内置目录 data/providers/openai/gpt-4o-mini.toml
    写的是 [limit] context=128_000 / output=16_384、modalities.input 含 image、
    reasoning=false。
    """
    cfg = _resolve_with(
        capability_llm_json, provider="openai", model="gpt-4o-mini"
    ).config

    assert cfg.model == "gpt-4o-mini"
    assert cfg.model_context_tokens == 128000
    assert cfg.model_max_output_tokens == 16384
    assert cfg.model_supports_vision is True
    assert cfg.model_supports_reasoning is False


def test_switching_to_unknown_model_does_not_keep_old_overrides(capability_llm_json):
    """目录里没有的新模型 ⇒ 回落既有默认值链，**不沿用** A 的声明。

    回落链与装载层同源（LLMConfig.apply_provider_defaults →
    LLMConfig.catalog_window）：上下文窗口取目录的通用 fallback（
    data/_default_fallback.json 的 context_tokens=200000），输出窗口取不到
    真实数据 ⇒ None；vision / reasoning 无真实条目 ⇒ None（未知），
    消费侧 fail-closed 按 False 处理。
    """
    cfg = _resolve_with(
        capability_llm_json, provider="openai", model="model-b"
    ).config

    assert cfg.model == "model-b"
    assert cfg.model_context_tokens == 200000
    assert cfg.model_context_tokens != 2000000
    assert cfg.model_max_output_tokens is None
    assert cfg.model_supports_vision is None
    assert cfg.model_supports_reasoning is None


def test_new_model_rejects_images_though_old_model_declared_vision(capability_llm_json):
    """消费侧后果：旧模型的 vision=True 不得让新模型放行图片。"""
    from agentnodes.foundation.llm.model_catalog import get_default_catalog
    from agentnodes.foundation.llm.vision import model_supports_images

    cfg = _resolve_with(
        capability_llm_json, provider="openai", model="model-b"
    ).config

    assert model_supports_images(cfg, get_default_catalog()) is False


def test_switching_back_restores_declared_fields(capability_llm_json):
    """换走再换回 ⇒ 声明侧的值原样回来（每次 resolve 都重新装载配置）。"""
    _resolve_with(capability_llm_json, provider="openai", model="model-b")
    cfg = _resolve_with(
        capability_llm_json, provider="openai", model="model-a"
    ).config

    assert cfg.model_context_tokens == 2000000
    assert cfg.model_supports_vision is True


def test_switching_provider_only_resolves_capabilities_again(capability_llm_json):
    """provider 换了、模型名没换 ⇒ 目录键已变，能力字段同样要重解析。"""
    cfg = _resolve_with(
        capability_llm_json, provider="deepseek", model="model-a"
    ).config

    assert cfg.provider == "deepseek"
    assert cfg.model_context_tokens == 200000
    assert cfg.model_context_tokens != 2000000
    assert cfg.model_max_output_tokens is None
    assert cfg.model_supports_vision is None


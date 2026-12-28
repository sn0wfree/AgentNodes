"""LLMConfig — immutable LLM configuration with 4-layer merge.

Layers (high priority overrides low):
    1. CLI overrides      (argparse namespace dict; ``llm_*`` keys)
    2. Environment vars   (OPENAI_API_KEY / OPENAI_BASE_URL / OPENAI_MODEL /
                           LLM_API_KEY for credentials)
    3. Bridge layer       (path chain via quantnodes_bridge, which also
                           applies AGENTNODES__LLM__* env overrides).
                           Translator turns the bridge output into the keys
                           this dataclass uses.
    4. Code defaults      (dataclass field defaults)

Bridge layer sources of truth (lazy-read by the QuantNodes reader):

**批 D（2026-11-11）起是路径链**（按序，第一个存在的赢）：

    1. ``~/.agentnodes/config.yaml``    —— agentnodes 新格式（优先）
    2. ``~/.agentnodes/llm.json``       —— agentnodes 老位置（写入目标）
    3. ``~/.quantnodes/llm.json``       —— **quantnodes 契约**（它只写这份）

``AGENTNODES_LLM_CONFIG`` 是**单文件覆盖**：设了就只用它，不建链
（测试/工具大量依赖这个语义）。

> 修复记录：2026-11-05 的"数据目录统一"（bd3f6009）把 ``CONFIG_PATH``
> 从 ``~/.quantnodes`` 改到 ``~/.agentnodes``，但 ``CONFIG_PATHS`` 仍是
> 单元素——那份 docstring 一直宣称的"quantnodes 兼容回退"实际不存在。
> 批 D 把三元素链补回。

- ``AGENTNODES__LLM__*`` env vars (applied inside the bridge).
- Wizard writes ``~/.agentnodes/llm.json`` via ``cli/onboard.py`` after init.

Design notes:
    - frozen=True: every override returns a NEW instance (no mutation).
    - api_key resolution priority: OPENAI_API_KEY > LLM_API_KEY
      > bridge-resolved env:VAR.
    - provider→base_url / provider→model fallbacks are applied after the
      bridge load (the canonical JSON may omit base_url).
    - .env loading is best-effort (python-dotenv is optional).
"""

from __future__ import annotations

import dataclasses
import logging
import math
import os
from pathlib import Path
from typing import Any, ClassVar, Mapping

from agentnodes.foundation.compact_config import PROPOSABLE_COMPACTION_FIELDS, RUNTIME_IGNORED_FIELDS, CompactConfig
from agentnodes.foundation.config.paths import PathsConfig
from agentnodes.foundation.config.settings import EnvConfig
from agentnodes.foundation.llm.quantnodes_bridge import (
    CONFIG_PATH as QUANTNODES_LLM_JSON,
)
from agentnodes.foundation.llm.quantnodes_bridge import (
    CONFIG_PATHS,
    load_quantnodes_llm_config,
)

logger = logging.getLogger(__name__)

# ── Public constants ────────────────────────────────────────────────

# Legacy alias kept for compatibility: tests / external CLI callers that
# still set AGENTNODES_LLM_CONFIG to point at the LLM config.
DEFAULT_LLM_CONFIG_PATH = QUANTNODES_LLM_JSON

# Env var names (only these are read from environment for direct overrides)
ENV_API_KEY = "OPENAI_API_KEY"
ENV_BASE_URL = "OPENAI_BASE_URL"
ENV_MODEL = "OPENAI_MODEL"
# **批 E-3（2026-11-11）**：已登记进 settings.ENV_TABLE（llm/path/None）。
# 读取仍走本模块的映射参数（load(env=...) 测试注入设计），不经
# _settings —— 所以 test_settings 的 RESERVED 里有它的登记位。
ENV_CONFIG_PATH = "AGENTNODES_LLM_CONFIG"
# Selects an active provider profile from llm.json["llm"]["profiles"].
# Beats the file's "active_profile" field; CLI --llm-profile beats both.
#
# **批次 E-2（2026-11-10）**：原为 ``LLM_PROFILE``（旧名，靠 settings 的
# alias 索引解析）——兼容层删除后旧名失效，统一为 canonical。
ENV_PROFILE_ACTIVE = "AGENTNODES_LLM_PROFILE"

# Wizard writes this into the active profile's .env; we accept
# it as a credential source so users with the new wizard don't need to
# also export OPENAI_API_KEY (which would defeat the point of putting
# the secret in the local .env). Precedence still prefers OPENAI_API_KEY.
#
# **不是 settings 配置**——是凭据名（与 OPENAI_API_KEY 同级），不受
# 批 E-2 的 alias 删除影响。
ENV_LLM_API_KEY = "LLM_API_KEY"

# ── Back-compat aliases (legacy yaml/profile knobs kept for tests + 3rd-party) ──
# The old yaml/profile system was retired in favor of the bridge to
# ~/.quantnodes/llm.json. These names are preserved so existing callers
# (and tests) don't have to change simultaneously with the migration.
ENV_PROFILE: str = "AGENTNODES_LLM_PROFILE"     # no longer read

# Global conservative fallback when neither user config nor provider
# recommendation supplies ``max_tokens``.  Safe for most chat workloads
# without being so low that long answers get truncated.
_DEFAULT_MAX_TOKENS = 8192

# Floor for max_tokens when a caller asks for something absurdly small.
# Generic non-thinking adapters may go lower via ``ProviderAdapter.min_output_tokens``.
_MIN_OUTPUT_TOKENS = 256

# Thinking providers override ``min_output_tokens`` to at least this.
_THINKING_MIN_OUTPUT_TOKENS = 4096

#: 回退链的**备选数量**上限（主 provider 不计入）。
#:
#: 口径：业界（OpenRouter / LiteLLM / Anthropic 官方指引）普遍只建议
#: 1~2 个备选——备选越多，一次故障要串行试的端点越多，最坏耗时越长，
#: 且「到底退到了哪一家」越难排查。3 是本仓的硬上限：超出部分在**解析
#: 配置时截断并告警**（不允许静默丢弃，见 ``parse_fallback_chain``）。
MAX_FALLBACK_CHAIN_LEN = 3


@dataclasses.dataclass(frozen=True)
class FallbackSpec:
    """回退链上的一个备选 provider。

    落点是既有 ``llm.json`` 的 ``llm`` 段或任一 ``profiles.<name>``
    （走既有 bridge → LLMConfig 合并，不新增加载方式）。

    两种写法（见 ``parse_fallback_chain``）：

    - 字符串 ``"ollama"`` → 只给 provider 名（端点/模型取 registry 默认，
      密钥继承主配置）；
    - 对象 ``{"provider": ..., "model": ..., "base_url": ..., "api_key": ...}``
      → 逐项覆盖；``api_key`` 支持 ``env:VAR`` 引用（R-006：密钥不内联明文）。
    """

    provider: str
    model: str | None = None
    base_url: str | None = None
    api_key: str | None = None

    def to_dict(self) -> dict[str, Any]:
        """Plain-dict view (used by ``LLMConfig.to_dict``)."""
        return dataclasses.asdict(self)


@dataclasses.dataclass(frozen=True)
class LLMConfig:
    """Immutable LLM configuration.

    Construct directly, or use LLMConfig.load() to apply 4-layer merge.
    Use .with_config(**kwargs) to derive a tweaked instance.
    """

    #: 三层配置归属（批 0）：域级层 platform；8 个例外归 Agent 运行层
    #: （model/provider + 迭代上限 2 项 + 模型能力 4 字段）。
    LAYER: ClassVar[str] = "platform"
    LAYER_EXCEPTIONS: ClassVar[dict[str, str]] = {
        "model": "agent",
        "provider": "agent",
        "max_iterations": "agent",
        "agent_max_iterations": "agent",
        "model_context_tokens": "agent",
        "model_max_output_tokens": "agent",
        "model_supports_vision": "agent",
        "model_supports_reasoning": "agent",
    }
    #: 容器字段：不计入 LLM 27 项（其内 CompactConfig 字段在 compact 域计数）。
    CONTAINER_FIELDS: ClassVar[frozenset[str]] = frozenset({"compact_config"})

    # ── Endpoint ─────────────────────────────────
    base_url: str = "https://api.openai.com/v1"
    api_key: str = ""
    model: str = "gpt-4o-mini"
    provider: str = "auto"                         # auto|<注册表里的 provider 名>|custom

    # ── Sampling ────────────────────────────────
    temperature: float = 0.7
    top_p: float = 1.0
    max_tokens: int | None = None
    frequency_penalty: float = 0.0
    presence_penalty: float = 0.0
    stop: tuple[str, ...] | None = None
    seed: int | None = None

    # ── Network ──────────────────────────────────
    timeout_s: float = 60.0
    # Wall-clock ceiling for a single LLM request (streaming included).
    # Guards against "slow-trickle" streams that keep httpx's per-read
    # timeout from ever firing while producing no finish_reason. 0/None
    # disables. Configurable via env AGENTNODES_LLM_WALLCLOCK_TIMEOUT
    # (seconds, default 1800 = 30min)——**批 E-3 改名**，原
    # AN_AGENT_WALLCLOCK_TIMEOUT 已失效（旧名进 settings 诊断清单）。
    wallclock_timeout_s: float = 1800.0
    max_retries: int = 3                            # total attempts (default 3)
    retry_backoff_s: float = 1.0
    proxy: str | None = None

    # ── Behaviour ───────────────────────────────
    stream: bool = True
    parallel_tool_calls: bool = True
    tool_choice: str = "auto"                      # auto|required|none|{"name":..}

    # ── Iteration budget ─────────────────────────
    # AgentLoop iteration caps. Chat mode is bounded (default 50) so a
    # failing tool loop cannot grow the prompt unboundedly; agent/goal
    # workflows get a much higher ceiling. Read from llm.json; falls back
    # to these defaults when absent.
    max_iterations: int = 50                        # chat / send_message
    agent_max_iterations: int = 9999                # agent / goal workflows

    # ── Thinking ─────────────────────────────────
    enable_thinking: bool = True                   # emit thinking tokens (when provider supports them)

    # ── Fallback chain ─────────────────────────────
    # 主 provider 调用失败（且失败属于「可回退」类）时按顺序退到的备选
    # provider。**空元组 = 不回退**——此时客户端走改造前的原路径，行为
    # 逐字不变（默认路径不得因为加了这个能力而改变语义）。
    # 上限 MAX_FALLBACK_CHAIN_LEN；口径见 docs/design/llm-fallback-chain-20261213.md。
    fallback_chain: tuple[FallbackSpec, ...] = ()

    # ── Model metadata overrides ─────────────────
    # When set, these values override whatever the ModelCatalog would
    # otherwise derive (from models.dev fetch or bundled fallback). When
    # None, the catalog resolution path is used as-is.
    model_context_tokens: int | None = None        # e.g. 2000000
    model_max_output_tokens: int | None = None     # e.g. 32000
    model_supports_vision: bool | None = None
    model_supports_reasoning: bool | None = None

    # ── Compaction ───────────────────────────────
    compact_config: CompactConfig | None = None

    # ── Methods ──────────────────────────────────

    def __post_init__(self) -> None:
        """规范化 ``fallback_chain``（frozen dataclass 也保证字段形态一致）。

        直接 ``LLMConfig(fallback_chain=[{...}])`` 构造时字段拿到的是**原始
        list**，不是 ``tuple[FallbackSpec, ...]`` —— 形态不统一会让下游
        （provider 层解析、``to_dict``、掩码）各写一套分支。这里统一收口。
        """
        chain = getattr(self, "fallback_chain", ())
        if not isinstance(chain, tuple) or not all(
            isinstance(item, FallbackSpec) for item in chain
        ):
            object.__setattr__(
                self, "fallback_chain", LLMConfig.parse_fallback_chain(chain)
            )

    def with_config(self, **kwargs: Any) -> "LLMConfig":
        """Return a new LLMConfig with the given fields overridden."""
        if "fallback_chain" in kwargs:
            kwargs["fallback_chain"] = LLMConfig.parse_fallback_chain(
                kwargs["fallback_chain"]
            )
        return dataclasses.replace(self, **kwargs)

    def to_dict(self) -> dict[str, Any]:
        """Return a plain dict representation (api_key included for debug)."""
        return dataclasses.asdict(self)

    def masked_dict(self) -> dict[str, Any]:
        """Return a dict with api_key masked (for logging)."""
        d = self.to_dict()
        if d.get("api_key"):
            key = d["api_key"]
            if len(key) > 8:
                d["api_key"] = key[:4] + "***" + key[-4:]
            else:
                d["api_key"] = "***"
        # 回退链里的密钥同样要掩码（否则 --show / 日志会漏出备选 provider 的 key）
        for entry in d.get("fallback_chain") or []:
            if isinstance(entry, dict) and entry.get("api_key"):
                entry["api_key"] = "***"
        return d

    # ── Factory ──────────────────────────────────

    @classmethod
    def load(
        cls,
        *,
        cli_overrides: Mapping[str, Any] | None = None,
        env: Mapping[str, str] | None = None,
        yaml_path: Path | None = None,
        load_dotenv: bool = True,
    ) -> "LLMConfig":
        """Construct an LLMConfig by merging 4 layers.

        Args:
            cli_overrides: argparse-namespace dict (e.g. vars(args)); only
                           truthy keys applied.
            env:           Custom env mapping (defaults to os.environ).
            yaml_path:     Legacy kwarg, kept for compatibility. When given,
                           it overrides the bridge path (otherwise defaults
                           to ``$AGENTNODES_LLM_CONFIG`` → ``~/.quantnodes/llm.json``).
            load_dotenv:   Whether to call dotenv.load_dotenv() (no-op if
                           not installed).

        Returns:
            Fully merged LLMConfig instance.

        Raises:
            OSError: If the bridge path exists but is unreadable and the
                     underlying error is not JSON/OS decode related (the
                     reader swallows JSON/OS errors silently by design).
        """
        env_map = dict(env if env is not None else os.environ)

        if load_dotenv:
            LLMConfig.try_load_dotenv()

        # 1) Code defaults
        cfg = cls()

        # 2) Bridge layer (~/.quantnodes/llm.json)
        eff_bridge_path = (
            Path(yaml_path).expanduser()
            if yaml_path is not None
            else LLMConfig.resolve_bridge_path(env_map)
        )
        bridge_data = LLMConfig.load_bridge_dict(eff_bridge_path)
        if bridge_data:
            cfg = cfg._merge_flat(bridge_data)

        # 3) Env var layer (only the documented env vars)
        env_overrides = LLMConfig.env_to_overrides(env_map)
        if env_overrides:
            cfg = cfg._merge_flat(env_overrides)

        # 4) CLI override layer (only truthy keys; values pass through as-is)
        if cli_overrides:
            cli_flat = LLMConfig.cli_to_overrides(cli_overrides)
            if cli_flat:
                cfg = cfg._merge_flat(cli_flat)

        # api_key handled separately: prefer direct OPENAI_API_KEY, fall
        # back to LLM_API_KEY (QuantNodes convention / wizard output),
        # then to whatever the bridge resolved. Never from yaml.
        if not cfg.api_key:
            cfg = cfg.with_config(api_key=LLMConfig.load_api_key_from_env(env_map))

        # Auto max_tokens when no layer supplied it (model-aware).
        if cfg.max_tokens is None:
            cfg = cfg.with_config(max_tokens=cfg.resolve_max_tokens())

        return cfg

    # ── Internal helpers ─────────────────────────

    def _merge_flat(self, data: Mapping[str, Any]) -> "LLMConfig":
        """Return new LLMConfig with dataclass fields updated from data.

        Unknown keys are silently ignored (forward-compat with new fields).
        Tuple fields (stop) are reconstructed as tuple.
        Int fields guard against non-int values (e.g. a mistyped
        max_iterations in llm.json) by falling back to the current value.
        """
        valid_fields = {f.name for f in dataclasses.fields(self)}
        field_types = {f.name: f.type for f in dataclasses.fields(self)}
        kwargs: dict[str, Any] = {}
        for key, value in data.items():
            if key in valid_fields and value is not None:
                if key == "fallback_chain":
                    kwargs[key] = LLMConfig.parse_fallback_chain(value)
                elif key == "stop" and isinstance(value, list):
                    kwargs[key] = tuple(value)
                elif field_types.get(key) == "int" and not isinstance(value, int):
                    # Keep the current (default) value rather than injecting
                    # a non-int that would break int-typed consumers.
                    logger.debug(
                        "llm.json %s=%r not an int; keeping default", key, value,
                    )
                else:
                    kwargs[key] = value
        if not kwargs:
            return self
        return dataclasses.replace(self, **kwargs)

    # ── 装载层工具（class 化批次 3：原模块级函数归位类成员）──────────
    @staticmethod
    def _build_provider_defaults() -> dict[str, dict[str, Any]]:
        """Build PROVIDER_DEFAULTS from the provider adapter registry.

        Adding a new provider = new file in provider/ + register in __init__.py.
        This dict auto-updates.
        """
        from agentnodes.foundation.llm.provider import _REGISTRY, get_provider_defaults  # noqa: PLC2701
        out: dict[str, dict[str, Any]] = {}
        for name in sorted(_REGISTRY):
            out[name] = get_provider_defaults(name)
        return out

    @staticmethod
    def resolve_bridge_path(env: Mapping[str, str]) -> Path:
        """Resolve the bridge config path.

        批 D（2026-11-11）起这是**路径链的解析**，不再是"唯一文件"：

        1. ``AGENTNODES_LLM_CONFIG`` env —— **单文件覆盖**，命中即只用它
           （不建链；用户拍板的语义，测试/工具大量依赖）。
        2. 否则按 :data:`CONFIG_PATHS` 顺序找**第一个存在的**文件：
           ``~/.agentnodes/config.yaml`` → ``~/.agentnodes/llm.json``
           → ``~/.quantnodes/llm.json``（末项是 quantnodes 契约，本批修复）。
        3. 都不存在时返回写入目标 ``CONFIG_PATH``（``~/.agentnodes/llm.json``）
           ——给诊断用，读取会得到空配置并 warn。
        """
        p = env.get(ENV_CONFIG_PATH)
        if p:
            return Path(p).expanduser()
        for candidate in CONFIG_PATHS:
            if candidate.exists():
                return candidate
        return QUANTNODES_LLM_JSON

    @staticmethod
    def try_load_dotenv() -> None:
        """Best-effort .env load; no-op if python-dotenv is not installed.

        Loads ``.env`` from the current directory first, then the **active
        profile's** secrets file (wizard-written API keys) when it exists.
        Explicit process env vars always win (override=False).

        **路径随 profile 解析**（2026-12-08）：读侧原先硬编码
        ``~/.agentnodes/.env``，不读 profile——quantnodes 档下向导把密钥写进
        ``~/.quantnodes/.env``，而读取侧仍看 ``~/.agentnodes/.env``，密钥读不到
        （用户表现为「init 说成功了，但 LLM 还是没配上」）。现在读侧走
        ``PathsConfig.current().dotenv_path()``，与写侧（``cli/onboard.py`` 的
        ``_quantnodes_dotenv_path()``）同源；``AGENTNODES_DATA_DIR`` 覆盖
        数据目录时两侧同样一起跟随。
        """
        try:
            from dotenv import load_dotenv as _ld
        except ImportError:
            logger.debug("python-dotenv not installed; skipping .env load")
            return
        try:
            _ld()  # find_dotenv from the caller frame (best-effort)
            # Explicitly load cwd's .env: bare load_dotenv() searches from the
            # library file's location, not the process cwd, so a workspace
            # .env (e.g. qn-research/.env with AGENTNODES_ALLOW_SHELL_TOOLS) would
            # otherwise never be picked up in the serve process.
            cwd_env = Path.cwd() / ".env"
            if cwd_env.exists():
                _ld(cwd_env)
            profile_env = PathsConfig.current().dotenv_path()
            if profile_env.exists():
                _ld(profile_env)
        except Exception as exc:                       # noqa: BLE001
            logger.debug("dotenv load failed: %s", exc)

    @staticmethod
    def bridge_env_override_fields() -> set[str]:
        """Names of llm.json fields that AGENTNODES__LLM__* env vars set.

        Used by profile resolution so a profile never clobbers a runtime
        env override (env priority is higher than the file/profile layer).
        """
        from agentnodes.foundation.llm.quantnodes_bridge import _ENV_OVERRIDE_KEYS
        fields: set[str] = set()
        for key in _ENV_OVERRIDE_KEYS:
            if os.environ.get(key):
                fields.add(key.rsplit("__", 1)[-1].lower())
        return fields

    @staticmethod
    def load_bridge_dict(path: Path) -> dict[str, Any]:
        """Read the bridge config and translate into LLMConfig field names.

        Plus: provider→base_url fallback when the JSON omitted base_url.

        Unknown keys are passed through verbatim so user-config overrides
        (model_context_tokens, etc.) survive the bridge translation.

        Returns {} silently when the file is missing or the section is empty —
        callers (the load() cascade) then fall through to env vars and code
        defaults.
        """
        raw = load_quantnodes_llm_config(path)
        if not raw:
            return {}
        if raw.get("enabled") is False:
            return {}

        # ── Provider profile resolution ─────────────────────────────────
        raw = LLMConfig.resolve_active_profile(raw)

        out: dict[str, Any] = {}

        # Pass through all non-empty fields. _merge_flat in LLMConfig silently
        # ignores unknown keys; this preserves user-config extension fields.
        for key, value in raw.items():
            if key in ("profiles", "active_profile"):
                continue
            if value is None or value == "":
                continue
            out[key] = value

        # api_key may have been re-written by the profile after the bridge
        # already expanded the base section's env:VAR reference.
        api_key = out.get("api_key")
        if isinstance(api_key, str) and api_key.startswith("env:"):
            out["api_key"] = os.environ.get(api_key[4:], "")

        # Typed conversions
        # timeout 走 coerce_float：小数按原值保留（0.5 秒 ≠ 0 秒）。
        LLMConfig.coerce_float(out, "timeout_s", raw.get("timeout"))
        LLMConfig.coerce_int(out, "max_retries", raw.get("max_retries"))
        LLMConfig.coerce_int(out, "max_tokens", raw.get("max_tokens"))
        LLMConfig.coerce_int(out, "max_iterations", raw.get("max_iterations"))
        LLMConfig.coerce_int(out, "agent_max_iterations", raw.get("agent_max_iterations"))
        # llm.json 的 "timeout" 是桥接层的旧键名（映射到 timeout_s）——
        # 无论解析成功与否都从透传字典里摘掉，脏键不进 merge。
        out.pop("timeout", None)

        for int_field in (
            "model_context_tokens",
            "model_max_output_tokens",
        ):
            LLMConfig.coerce_int(out, int_field, raw.get(int_field))

        for bool_field in ("model_supports_vision", "model_supports_reasoning"):
            LLMConfig.coerce_bool(out, bool_field, raw.get(bool_field))

        # ── CompactConfig from "compact" section ───────────────────────
        LLMConfig.build_compact_config(out, raw)

        # Provider→base_url/model/max_tokens fallback when the JSON omitted them.
        LLMConfig.apply_provider_defaults(out)

        return out

    @staticmethod
    def resolve_active_profile(raw: dict[str, Any]) -> dict[str, Any]:
        """Merge the active provider profile on top of the base llm fields.

        Priority: env overrides > profile > base.
        """
        profile_name = EnvConfig.current().get_str("AGENTNODES_LLM_PROFILE") or raw.get("active_profile")
        if not profile_name:
            return raw
        profiles = raw.get("profiles")
        profile = profiles.get(profile_name) if isinstance(profiles, dict) else None
        if not isinstance(profile, dict):
            logger.warning(
                "LLM profile %r not found in llm.json profiles; "
                "using base config", profile_name,
            )
            return raw
        env_overridden = LLMConfig.bridge_env_override_fields()
        merged = dict(raw)
        for key, value in profile.items():
            if key in ("profiles", "active_profile"):
                continue
            if key in env_overridden:
                continue
            if value is None or value == "":
                continue
            merged[key] = value
        return merged

    @staticmethod
    def build_compact_config(out: dict[str, Any], raw: dict[str, Any]) -> None:
        """Populate ``out["compact_config"]`` from the raw ``compact`` section.

        **未知键必须可见**：compact 段里写了 CompactConfig 没有的键（多半是
        typo，如 ``threshhold_tokens``）此前被**静默丢弃** —— 配置写了等于没写，
        且没有任何信号。加载结果不变（未知键仍忽略），但必须**告警**：这是本仓
        一贯的「静默丢弃 = 白改且无信号」纪律。

        与 ``_merge_flat`` 对未知键的「静默忽略、向后兼容」约定一致：**只告警、
        不硬失败** —— llm.json 是用户手写文件，未知键可能来自新版配置下沉，不得
        因此让整个配置加载失败。

        **已废弃键同样必须可见，但措辞要与未知键区分**（讨论纪要裁决 13）：
        未知键 = 键名不在字段集（多半是 typo）；废弃键 = 字段**存在**但在
        ``RUNTIME_IGNORED_FIELDS`` 里、运行期根本不读 —— 用户改它「看起来生效了」
        其实毫无作用，这比 typo 更难自查。两类都只 warning，不硬失败。

        **行为轴 4 项已退役**（M3 · 讨论纪要裁决 3 的第三步）：它们的真值源在
        基因域版本链（``tier1_active["compaction"]``），llm.json 的同名字段
        **读到即告警且不参与判定** —— 写它等于白改。迁移入口是
        ``agentnodes gene migrate-compaction``（它读的正是这份原始段）。
        """
        compact_raw = raw.get("compact")
        if not isinstance(compact_raw, dict):
            return
        valid_fields = {f.name for f in dataclasses.fields(CompactConfig)}
        compact_kwargs: dict[str, Any] = {}
        unknown_keys: list[str] = []
        deprecated_keys: list[str] = []
        retired_keys: list[str] = []
        for k, v in compact_raw.items():
            if k not in valid_fields:
                unknown_keys.append(k)
                continue
            if k in PROPOSABLE_COMPACTION_FIELDS:
                # M3：行为轴 4 项**退役** —— 真值源在基因域版本链，
                # llm.json 的同名字段不参与任何判定（读到即告警）。
                retired_keys.append(k)
                continue
            if k in RUNTIME_IGNORED_FIELDS:
                deprecated_keys.append(k)
            if v is not None:
                compact_kwargs[k] = v
        if unknown_keys:
            logger.warning(
                "llm.json compact 段含未知键（已忽略，疑似拼写错误）: %s",
                ", ".join(sorted(unknown_keys)),
            )
        if deprecated_keys:
            logger.warning(
                "llm.json compact 段含已废弃键（字段存在但运行期不读，改它不生效）: %s",
                ", ".join(sorted(deprecated_keys)),
            )
        if retired_keys:
            logger.warning(
                "llm.json compact 段含已退役键（行为轴，真值源已迁往基因域，此值被忽略）: %s；"
                "如已迁移请手动从该文件删除这些键（系统不会自动改用户文件）；"
                "未迁移请先执行 `agentnodes gene migrate-compaction`",
                ", ".join(sorted(retired_keys)),
            )
        if compact_kwargs:
            out["compact_config"] = CompactConfig(**compact_kwargs)

    @staticmethod
    def apply_provider_defaults(out: dict[str, Any]) -> None:
        """Fill provider→base_url/model/max_tokens/window fallbacks."""
        p = out.get("provider")
        if not p:
            return
        defaults = PROVIDER_DEFAULTS.get(p)
        if not defaults:
            return
        if not out.get("base_url"):
            out["base_url"] = defaults["base_url"]
        if not out.get("model") and defaults.get("model"):
            out["model"] = defaults["model"]
        # Context/output window fallback chain (profile → catalog → adapter default).
        if out.get("model_context_tokens") is None:
            ctx = LLMConfig.catalog_window(p, out.get("model") or defaults.get("model"))
            if ctx is None and defaults.get("context_tokens"):
                ctx = defaults["context_tokens"]
            if ctx:
                out["model_context_tokens"] = ctx
        if out.get("model_max_output_tokens") is None:
            out_ctx = LLMConfig.catalog_window(
                p, out.get("model") or defaults.get("model"), output=True
            )
            if out_ctx:
                out["model_max_output_tokens"] = out_ctx

        # ``max_tokens`` 的取值链（2026-11-10 修）：
        #   显式 max_tokens > 用户写的 model_max_output_tokens > adapter 默认。
        #
        # **此前 model_max_output_tokens 只用于 compaction 的阈值推算，
        # 从不影响实际请求的 max_tokens** —— 用户在 llm.json 里写
        # ``"model_max_output_tokens": 32000`` 以为限制了输出，实际请求仍用
        # adapter 默认值（静默失效）。实测发现（test_llm_profiles 报
        # cfg.max_tokens=524288 而 profile 写的是 32000）。
        if out.get("max_tokens") is None:
            user_output = out.get("model_max_output_tokens")
            if isinstance(user_output, int) and user_output > 0:
                out["max_tokens"] = user_output
            elif defaults.get("max_tokens"):
                out["max_tokens"] = defaults["max_tokens"]

    @staticmethod
    def parse_fallback_chain(value: Any) -> tuple[FallbackSpec, ...]:
        """把 llm.json 的 ``fallback_chain`` 解析成 ``tuple[FallbackSpec, ...]``。

        接受数组，元素两种写法：

        - 字符串 ``"ollama"`` → 只给 provider 名（端点/模型取 registry 默认，
          密钥继承主配置）；
        - 对象 ``{"provider": ..., "model": ..., "base_url": ..., "api_key": ...}``
          → 逐项覆盖（``api_key`` 支持 ``env:VAR`` 引用）。

        **未知键 / 非法条目 / 超长链一律告警**（R-012：静默丢弃 = 白改且无信号）。
        超长链截断到 ``MAX_FALLBACK_CHAIN_LEN``。
        """
        if value is None:
            return ()
        if isinstance(value, (str, dict)):
            value = [value]          # 单条也接受（少写一对括号）
        if not isinstance(value, (list, tuple)):
            logger.warning(
                "llm.json fallback_chain 必须是数组，已忽略（类型=%s）",
                type(value).__name__,
            )
            return ()
        specs: list[FallbackSpec] = []
        for index, item in enumerate(value):
            spec = LLMConfig._parse_fallback_entry(item, index)
            if spec is not None:
                specs.append(spec)
        if len(specs) > MAX_FALLBACK_CHAIN_LEN:
            logger.warning(
                "llm.json fallback_chain 有 %d 个备选，超过上限 %d——只保留前 %d 个，"
                "其余被丢弃",
                len(specs), MAX_FALLBACK_CHAIN_LEN, MAX_FALLBACK_CHAIN_LEN,
            )
            specs = specs[:MAX_FALLBACK_CHAIN_LEN]
        return tuple(specs)

    @staticmethod
    def _parse_fallback_entry(item: Any, index: int) -> FallbackSpec | None:
        """解析回退链上的一个条目；非法条目返回 None（已告警）。"""
        if isinstance(item, FallbackSpec):
            return item
        if isinstance(item, str):
            name = item.strip()
            if not name:
                logger.warning(
                    "llm.json fallback_chain[%d] 是空字符串，已忽略", index,
                )
                return None
            return FallbackSpec(provider=name)
        if isinstance(item, dict):
            known = {"provider", "model", "base_url", "api_key"}
            unknown = sorted(set(item) - known)
            if unknown:
                logger.warning(
                    "llm.json fallback_chain[%d] 含未知键（已忽略，疑似拼写错误）: %s",
                    index, ", ".join(unknown),
                )
            provider = str(item.get("provider") or "").strip()
            if not provider:
                logger.warning(
                    "llm.json fallback_chain[%d] 缺 provider，已忽略该条目", index,
                )
                return None

            def _opt(key: str) -> str | None:
                raw = item.get(key)
                if raw is None:
                    return None
                text = str(raw).strip()
                return text or None

            return FallbackSpec(
                provider=provider,
                model=_opt("model"),
                base_url=_opt("base_url"),
                api_key=_opt("api_key"),
            )
        logger.warning(
            "llm.json fallback_chain[%d] 类型不支持（%s），已忽略该条目",
            index, type(item).__name__,
        )
        return None

    @staticmethod
    def catalog_window(
        provider: str, model: str | None, *, output: bool = False
    ) -> int | None:
        """Query the model catalog's bundled/cached window data (no network).

        Returns the model's context (or max-output) window from the
        bundled TOML / disk cache, or None when the catalog has no real
        data for this model. Callers then use the adapter default or stay
        conservative.

        Heuristic: entries that carry the exact placeholder defaults
        (8192 context / 4096 output) are treated as "unknown model" —
        models.dev returns no entry for such models, and refresh_async
        persists the placeholder as ``fetched``. The ``source`` field is
        unreliable (a real fetch, a user-config override, and a bundled
        hit all produce different sources), so we trust the VALUE only:
        any context window that is not the placeholder is real data,
        regardless of where it came from.
        """
        if not model:
            return None
        try:
            from agentnodes.foundation.llm.model_catalog import get_model_info

            info = get_model_info(provider, model)
        except Exception:  # noqa: BLE001  模型目录查询是可选增强，失败＝窗口未知返回 None，由上层按未知处理
            return None
        if output:
            value = info.max_output_tokens
            if value == 4096:
                return None  # placeholder default — no real data
        else:
            value = info.context_tokens
            if value == 8192:
                return None  # placeholder default — no real data
        if isinstance(value, int) and value > 0:
            return value
        return None

    @staticmethod
    def coerce_int(out: dict[str, Any], dst: str, src: Any) -> None:
        """Convert ``src`` to int and write to ``out[dst]``. No-op on failure.

        **不静默截断**：非整数的浮点过去被 ``int()`` 截断（``0.5`` → ``0``）
        ——对超时这类字段是语义改变，不是取整。现在记 warning 并跳过，保留
        默认值。bool 也拒绝（``True`` 不是计数）。
        """
        if src is None or src == "":
            return
        if isinstance(src, bool):
            logger.warning("bridge: %s %r is not an int (bool) — ignored", dst, src)
            return
        if isinstance(src, int):
            out[dst] = src
            return
        try:
            value = float(src)
        except (TypeError, ValueError):
            logger.warning("bridge: cannot parse %s %r as int — ignored", dst, src)
            return
        if not value.is_integer():
            logger.warning(
                "bridge: %s %r is not an integer — ignored (截断会改变语义)",
                dst, src,
            )
            return
        out[dst] = int(value)

    @staticmethod
    def coerce_float(
        out: dict[str, Any], dst: str, src: Any, *, allow_zero: bool = False
    ) -> None:
        """Convert ``src`` to float and write to ``out[dst]``. No-op on failure.

        **不静默截断**：小数按原值写入——``0.5`` 秒超时就是 0.5 秒，不是 0 秒
        （``coerce_int`` 会把它截成 0，httpx 收到 0 立刻超时）。

        非法 / 边界值记 warning 后跳过，保留默认值，不再无声吞掉：
        非数字（``"abc"``）、bool、负数、NaN/inf；``allow_zero=True`` 时 0 合法
        （wallclock 超时用 0 表示「不设上限」）。
        """
        if src is None or src == "":
            return
        if isinstance(src, bool):
            logger.warning("bridge: %s %r is not a number (bool) — ignored", dst, src)
            return
        try:
            value = float(src)
        except (TypeError, ValueError):
            logger.warning("bridge: cannot parse %s %r as float — ignored", dst, src)
            return
        if not math.isfinite(value):
            logger.warning("bridge: %s %r is not a finite number — ignored", dst, src)
            return
        if value < 0 or (value == 0 and not allow_zero):
            logger.warning(
                "bridge: %s %r out of range (must be > 0) — ignored", dst, src,
            )
            return
        out[dst] = value

    @staticmethod
    def coerce_bool(out: dict[str, Any], dst: str, src: Any) -> None:
        """Convert ``src`` to bool and write to ``out[dst]``. No-op on failure."""
        if src is None or src == "":
            return
        if isinstance(src, bool):
            out[dst] = src
        elif isinstance(src, str):
            out[dst] = src.lower() in ("1", "true", "yes", "on")
        else:
            out[dst] = bool(src)

    @staticmethod
    def env_to_overrides(env: Mapping[str, str]) -> dict[str, Any]:
        """Translate the documented env vars to config overrides.

        Handles only the direct env vars (OPENAI_*). AGENTNODES__LLM__* is
        applied inside the bridge layer; AGENTNODES_LLM_PROFILE is
        retired (no profile concept anymore).

        **批 E-3**：wallclock 变量改为规范名
        ``AGENTNODES_LLM_WALLCLOCK_TIMEOUT``（原 ``AN_AGENT_WALLCLOCK_TIMEOUT``
        从未登记过 alias，改名即失效——设了旧名的环境请改新名，
        `agentnodes config audit-legacy` 能报出来）。
        """
        overrides: dict[str, Any] = {}
        if ENV_BASE_URL in env and env[ENV_BASE_URL]:
            overrides["base_url"] = env[ENV_BASE_URL]
        if ENV_MODEL in env and env[ENV_MODEL]:
            overrides["model"] = env[ENV_MODEL]
        wc_raw = env.get("AGENTNODES_LLM_WALLCLOCK_TIMEOUT", "").strip()
        if wc_raw:
            # 0 合法（表示「不设上限」）；非法值记 warning 后保留默认值。
            LLMConfig.coerce_float(
                overrides, "wallclock_timeout_s", wc_raw, allow_zero=True,
            )
        return overrides

    @staticmethod
    def cli_to_overrides(cli: Mapping[str, Any]) -> dict[str, Any]:
        """Translate argparse namespace to config overrides.

        Mapping rule: --llm-foo-bar  →  cli["llm_foo_bar"]
        Only keys starting with 'llm_' and with non-None values are mapped.
        """
        overrides: dict[str, Any] = {}
        for key, value in cli.items():
            if not key.startswith("llm_"):
                continue
            if value is None:
                continue
            # Strip 'llm_' prefix and map to dataclass field name
            field = key[len("llm_"):]
            # Handle special cases
            if field == "stream":
                overrides["stream"] = bool(value)
                continue
            if field == "no_stream":
                overrides["stream"] = not bool(value)
                continue
            if field == "list_profiles":
                # legacy CLI flag; no profile concept anymore — ignored
                continue
            if field == "temperature":
                overrides["temperature"] = float(value)
            elif field == "max_tokens":
                overrides["max_tokens"] = int(value)
            elif field == "top_p":
                overrides["top_p"] = float(value)
            elif field == "timeout":
                LLMConfig.coerce_float(overrides, "timeout_s", value)
            elif field == "max_retries":
                overrides["max_retries"] = int(value)
            elif field == "seed":
                overrides["seed"] = int(value) if value != "" else None
            elif field == "model":
                overrides["model"] = str(value)
            elif field == "base_url":
                overrides["base_url"] = str(value)
            else:
                # Pass through unknown llm_* keys (forward compat)
                overrides[field] = value
        return overrides

    def resolve_max_tokens(
        self,
        requested: int | None = None,
        *,
        adapter: Any | None = None,
    ) -> int:
        """Pick the optimal ``max_tokens`` — full model budget unless explicit.

        Policy:

        - **Unset** (``None`` / non-positive / non-int): use the model's full
          output ceiling. This is the most reasonable default — never truncates,
          and providers bill on actual usage, not the cap.
        - **Explicit** (positive int): honour it, but clamp into
          ``[floor, ceiling]`` so tiny budgets cannot starve thinking models
          and oversized values cannot exceed the model's output window.

        Ceiling: ``model_max_output_tokens`` → adapter ``default_max_tokens``
        → ``_DEFAULT_MAX_TOKENS``.
        Floor: adapter ``min_output_tokens`` (thinking models need CoT room)
        → ``_MIN_OUTPUT_TOKENS``.
        """
        if adapter is None:
            try:
                from agentnodes.foundation.llm.provider import get_provider  # noqa: PLC2701

                # **绑定当前模型**（V5）：adapter 的窗口/下限随模型而变
                # （读该模型 toml 的 [limit]），不绑就是渠道默认值。
                adapter = get_provider(self.provider, self.model)
            except Exception:  # noqa: BLE001  provider 适配器解析失败退回渠道默认窗口与下限（adapter=None），不阻断配置解析
                adapter = None

        floor = getattr(adapter, "min_output_tokens", None)
        if not isinstance(floor, int) or floor <= 0:
            floor = _MIN_OUTPUT_TOKENS

        ceiling = self.model_max_output_tokens
        if not isinstance(ceiling, int) or ceiling <= 0:
            ceiling = getattr(adapter, "default_max_tokens", None)
        if not isinstance(ceiling, int) or ceiling <= 0:
            ceiling = _DEFAULT_MAX_TOKENS

        if ceiling < floor:
            ceiling = floor

        # Unset / invalid → optimal default (full output budget).
        if requested is None:
            return ceiling
        try:
            value = int(requested)
        except (TypeError, ValueError):
            return ceiling
        if value <= 0:
            return ceiling

        # Explicit: clamp into the model's safe range.
        return max(floor, min(value, ceiling))

    @staticmethod
    def load_api_key_from_env(env: Mapping[str, str] | None = None) -> str:
        """Load the API key.

        Precedence:
          1. ``OPENAI_API_KEY`` (legacy / direct).
          2. ``LLM_API_KEY`` (QuantNodes convention; written by the wizard
             into the active profile's ``.env``).
        Returns "" if neither is set.
        """
        env_map = env if env is not None else os.environ
        return env_map.get(ENV_API_KEY) or env_map.get(ENV_LLM_API_KEY, "")

    def apply_api_key(self, env: Mapping[str, str] | None = None) -> "LLMConfig":
        """Return a new LLMConfig with api_key set from env (if self.api_key is empty)."""
        if self.api_key:
            return self
        key = LLMConfig.load_api_key_from_env(env)
        if not key:
            return self
        return self.with_config(api_key=key)

    @staticmethod
    def find_config_path() -> Path:
        """Return the path the bridge layer will read from.

        Useful for tooling to display "you can edit this file" hints.
        """
        return LLMConfig.resolve_bridge_path(os.environ)

# Provider defaults are now sourced from the provider adapter registry
# (provider/*.py). This dict is kept for backward compatibility — it is
# dynamically rebuilt from the adapter registry on import.
PROVIDER_DEFAULTS: dict[str, dict[str, Any]] = LLMConfig._build_provider_defaults()



# ── llm.json 键 → LLMConfig 字段 ─────────────────────────────────────
#
# llm.json 的键名与 dataclass 字段名**不完全同名**：桥接层把 llm.json 的
# "timeout" 翻译成 "timeout_s"（见 load_bridge_dict 的 coerce_float 调用）。
# 任何「这个键缺了会取到什么值」的问题都必须跟着这张映射走 —— 表住在
# config.py（唯一知道该改名的地方），调用方只引用结果。
_LLM_JSON_KEY_TO_CONFIG_FIELD: dict[str, str] = {
    "base_url": "base_url",
    "timeout": "timeout_s",
    "max_retries": "max_retries",
}

# LLMConfig 的 dataclass 字段默认值（default_factory 字段没有 .default，
# 取不到就不进表 —— 调用方按「查不到即不适用」处理）。
_LLM_CONFIG_FIELD_DEFAULTS: dict[str, Any] = {
    f.name: f.default
    for f in dataclasses.fields(LLMConfig)
    if f.default is not dataclasses.MISSING
}

#: llm.json 缺键时**运行时真正生效**的默认值（单一真源）。
#:
#: 取自 LLMConfig 的 dataclass 默认值 —— 改 dataclass 默认值这里自动跟随，
#: 审计报告因此不会与实际行为漂移。
#:
#: base_url 例外：provider 命中时生效值是 PROVIDER_DEFAULTS[provider] 的
#: base_url（见 _apply_provider_defaults），此处的 dataclass 默认值只在
#: 没有 provider 覆盖时才是生效值 —— 审计侧对 base_url 仍按 provider 取。
LLM_JSON_RUNTIME_DEFAULTS: dict[str, Any] = {
    key: _LLM_CONFIG_FIELD_DEFAULTS.get(field)
    for key, field in _LLM_JSON_KEY_TO_CONFIG_FIELD.items()
}





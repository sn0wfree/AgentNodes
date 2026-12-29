"""Provider 回退链（G-15）——主 provider 调用失败后换下一家。

**这不是 ``provider/fallback.py``**。那里的 ``FallbackAdapter`` 是「provider
名没注册时的兜底适配器」（身份属性 + 思考标签告警），不持有第二个 provider、
也不会在失败后改换端点。本模块是**回退链**：把配置里的备选条目解析成
「每个备选一套 (provider, model, base_url, api_key, 协议 adapter)」，
并给出**哪些失败允许回退**的判定。

口径全文见 ``docs/design/llm-fallback-chain-20261213.md``，要点：

- **可回退（白名单）**：网络错误（`httpx.TransportError`）、超时
  （`LLMTimeoutError`）、5xx（`LLMServerError`）、限流
  （`LLMRateLimitError`）、配额耗尽（`LLMQuotaError`）。
- **不可回退**：鉴权失败（`LLMAuthError`）、配置错误（`LLMConfigError`）、
  响应解析失败（`LLMMalformedResponseError`）及其它未列入白名单的异常——
  这类退到下一个通常同样失败，只会把真实错误掩盖。
- **未配置回退链 = 走原路径**，本模块不参与默认调用语义。
"""

from __future__ import annotations

import dataclasses
import logging
import os
from typing import Any

import httpx

from agentnodes.foundation.llm.config import (
    MAX_FALLBACK_CHAIN_LEN,
    FallbackSpec,
    LLMConfig,
)
from agentnodes.foundation.llm.errors import (
    LLMConfigError,
    LLMQuotaError,
    LLMRateLimitError,
    LLMServerError,
    LLMTimeoutError,
    LLMTransportError,
)

logger = logging.getLogger(__name__)

__all__ = [
    "MAX_FALLBACK_CHAIN_LEN",
    "FallbackAttempt",
    "FallbackTarget",
    "is_fallbackable_error",
    "resolve_fallback_targets",
]


#: 可回退异常的白名单（其余一律不退回）。
#:
#: ``httpx.TimeoutException`` 是 ``httpx.TransportError`` 的子类，
#: 所以超时已包含在内；``LLMTimeoutError`` 是本仓自己的超时异常
#: （重试耗尽后抛出），单列。
_FALLBACKABLE_ERRORS: tuple[type[BaseException], ...] = (
    httpx.TransportError,
    LLMTransportError,
    LLMTimeoutError,
    LLMServerError,
    LLMRateLimitError,
    LLMQuotaError,
)


def is_fallbackable_error(exc: BaseException) -> bool:
    """该异常是否允许退到下一个 provider。

    白名单语义：**只有明确列出的"对方侧/容量侧"故障可回退**，
    鉴权 / 配置 / 解析类错误直接报错——退到下一个通常也是失败，
    只会把真实错误掩盖成"别的 provider 的错"。
    """
    return isinstance(exc, _FALLBACKABLE_ERRORS)


@dataclasses.dataclass(frozen=True)
class FallbackAttempt:
    """一次失败的尝试（用于日志与异常载荷）。

    带 ``base_url`` 是因为**端点才是身份**：同一个 provider 名可以配不同
    端点（OpenRouter / 自建网关），只报 provider 名排障时定位不到是哪条线。
    """

    provider: str
    model: str
    base_url: str
    error_type: str
    error_message: str

    def to_dict(self) -> dict[str, str]:
        """Plain-dict view (JSON 友好，不含任何密钥)。"""
        return dataclasses.asdict(self)

    def summary(self) -> str:
        """一行摘要（进日志）。"""
        return (
            f"{self.provider}/{self.model}@{self.base_url}: "
            f"{self.error_type}: {self.error_message}"
        )


@dataclasses.dataclass(frozen=True)
class FallbackTarget:
    """回退链上的一个目标——已解析成可直接发请求的配置。

    ``config`` 是**主配置派生出的一份**（换 provider / model / base_url /
    api_key，并清空 fallback_chain 防止递归），协议差异由该 provider 的
    adapter 承担（跨协议回退因此天然可行）。
    """

    provider: str
    model: str
    base_url: str
    api_key: str
    config: LLMConfig

    def to_dict(self) -> dict[str, str]:
        """Plain-dict view (不含 api_key)。"""
        return {
            "provider": self.provider,
            "model": self.model,
            "base_url": self.base_url,
        }


def _expand_env_key(value: str) -> str:
    """把 ``env:VAR`` 引用展开成实际值（R-006：密钥只写引用）。

    未设置的环境变量展开为空串（与 bridge 对 ``api_key`` 的处理一致）。
    """
    if value.startswith("env:"):
        return os.environ.get(value[4:], "")
    return value


def _provider_defaults(provider: str) -> dict[str, Any]:
    """取 provider registry 的渠道级默认值（未知 provider 返回空 dict）。"""
    from agentnodes.foundation.llm.provider import get_provider_defaults

    return get_provider_defaults(provider)


def _requires_api_key(provider: str) -> bool:
    """该 provider 是否必须带 API key（本地端点为 False）。"""
    from agentnodes.foundation.llm.provider import get_provider

    adapter = get_provider(provider)
    flag = getattr(adapter, "requires_api_key", None)
    if not callable(flag):
        return True
    try:
        return bool(flag())
    except Exception:  # noqa: BLE001  适配器行为异常时按「需要 key」处理，失败可回退性由错误类型决定
        return True


def resolve_fallback_targets(config: LLMConfig) -> tuple[FallbackTarget, ...]:
    """把配置里的回退链解析成可执行的目标序列。

    每个目标的取值口径：

    - ``provider``：条目自带；
    - ``model``：条目自带 → registry 渠道默认 → 主配置的 model；
    - ``base_url``：条目自带 → registry 渠道默认（未知 provider 且未给
      base_url 时**跳过该条目**并告警——没有端点就没法发请求）；
    - ``api_key``：条目自带（支持 ``env:VAR``）→ 主配置的 key。

    返回空元组 = 没配回退链（或全部条目非法）= 调用方走原路径。
    """
    specs = getattr(config, "fallback_chain", ()) or ()
    if not specs:
        return ()

    targets: list[FallbackTarget] = []
    for index, spec in enumerate(specs):
        target = _resolve_one(config, spec, index)
        if target is not None:
            targets.append(target)
    return tuple(targets)


def _resolve_one(
    config: LLMConfig, spec: FallbackSpec, index: int
) -> FallbackTarget | None:
    """解析单个回退条目；无法构成有效目标时返回 None（已告警）。"""
    provider = spec.provider
    defaults = _provider_defaults(provider)

    base_url = (spec.base_url or defaults.get("base_url") or "").strip()
    if not base_url:
        logger.warning(
            "回退链第 %d 项（provider=%s）既没有 base_url、也不在 provider "
            "registry 里——已跳过该条目",
            index + 1, provider,
        )
        return None

    model = spec.model or defaults.get("model") or config.model
    api_key = _expand_env_key(spec.api_key) if spec.api_key else ""
    if not api_key:
        api_key = config.api_key
        if api_key and _requires_api_key(provider):
            logger.warning(
                "回退链第 %d 项（provider=%s）未配置 api_key——沿用主 provider 的"
                "密钥；若不是同一家服务，鉴权会失败（鉴权失败不触发回退）",
                index + 1, provider,
            )

    target_config = config.with_config(
        provider=provider,
        model=model,
        base_url=base_url,
        api_key=api_key,
        # 主 provider 的输出上限对另一个 provider 无效——清掉，让新 adapter
        # 自己的渠道默认生效（否则会用主模型的上限去夹新模型的 max_tokens）。
        model_max_output_tokens=None,
        # 目标自身不再带链——回退由上层统一驱动，避免递归。
        fallback_chain=(),
    )
    return FallbackTarget(
        provider=provider,
        model=model,
        base_url=base_url,
        api_key=api_key,
        config=target_config,
    )


def build_attempt(
    provider: str, model: str, base_url: str, exc: BaseException
) -> FallbackAttempt:
    """把一次失败整理成可观测的尝试记录。"""
    return FallbackAttempt(
        provider=provider,
        model=model,
        base_url=base_url,
        error_type=type(exc).__name__,
        error_message=str(exc),
    )


def describe_error(exc: BaseException) -> str:
    """异常的一行描述（进日志 / 异常消息）。"""
    return f"{type(exc).__name__}: {exc}"


def ensure_key_or_raise(target: FallbackTarget) -> None:
    """目标需要密钥但没有 → 抛**不可回退**的配置错误。

    链中止（而不是继续退）：缺密钥是配置问题，换一家也是同样问题。
    """
    if not target.api_key and _requires_api_key(target.provider):
        raise LLMConfigError(
            f"回退目标 {target.provider} 需要 API key，但未配置"
            f"（可在 llm.json 的 fallback_chain 条目里写 api_key: \"env:VAR\"）"
        )

"""LLM-specific exception types.

These leaf exceptions are part of the unified ``StrategyResearchError``
hierarchy via :class:`foundation.errors.ConfigError`. LLM provider failures
typically reflect configuration problems (bad api_key, missing model
settings, etc.) so ``ConfigError`` is the natural parent.
"""

from __future__ import annotations

from typing import Any

from agentnodes.foundation.errors import ConfigError


class LLMError(ConfigError):
    """Base class for all LLM-related errors."""


class LLMAuthError(LLMError):
    """401/403 — invalid or missing API key."""


class LLMRateLimitError(LLMError):
    """429 — rate limit hit. Client should back off and retry."""


class LLMQuotaError(LLMError):
    """Quota / billing limit exceeded (distinct from per-minute rate limit).

    Raised when the provider returns a specific quota-exceeded error,
    e.g. MiniMax's 5-hour quota limit. The error body is preserved in
    ``self.args[0]`` for upstream logging.
    """


class LLMTimeoutError(LLMError):
    """Request timed out (after configured timeout_s)."""


class LLMTransportError(LLMError):
    """Transport-layer failure (connect/reset/protocol) after retries exhausted.

    P1-09：非流式与流式入口对同一传输层错误抛同一异常；列入回退链白名单
    （与 ``httpx.TransportError`` 同口径），避免转成基类 ``LLMError`` 后
    失去回退资格。
    """


class LLMServerError(LLMError):
    """5xx — server-side error. Client may retry."""


class LLMMalformedResponseError(LLMError):
    """Response could not be parsed (unexpected shape or invalid JSON)."""


class LLMConfigError(LLMError):
    """Configuration invalid (e.g., missing api_key at call time)."""


class LLMFallbackExhaustedError(LLMError):
    """回退链上的 provider 全部失败（**只在配置了回退链时**可能抛出）。

    口径：

    - 未配置回退链时**不会**出现这个异常——原异常原样抛出，类型与消息不变。
    - 只有「可回退」类失败才会一路退到底；不可回退类失败（鉴权 / 配置 /
      响应解析）**原样抛出**，不会被包成这个异常——避免掩盖真实错误。
    - ``attempts`` 保留每一次失败的 provider / 模型 / 错误类型 / 错误消息；
      ``__cause__` 指向最后一次原始异常。

    口径全文见 ``docs/design/llm-fallback-chain-20261213.md``。
    """

    def __init__(self, message: str, *, attempts: tuple[Any, ...] = ()) -> None:
        super().__init__(message)
        self.attempts = attempts


__all__ = [
    "LLMError",
    "LLMAuthError",
    "LLMRateLimitError",
    "LLMQuotaError",
    "LLMTimeoutError",
    "LLMTransportError",
    "LLMServerError",
    "LLMMalformedResponseError",
    "LLMConfigError",
    "LLMFallbackExhaustedError",
]

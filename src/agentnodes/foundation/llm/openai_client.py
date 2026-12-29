"""OpenAI-compatible chat completion client.

Supports any provider that follows the OpenAI Chat Completions API:
    - OpenAI      (default)
    - DeepSeek    (api.deepseek.com/v1)
    - Kimi        (api.moonshot.cn/v1)
    - Qwen        (dashscope.aliyuncs.com/compatible-mode/v1)
    - Custom      (any base_url + model)

Features:
    - Sync (chat) + Async (achat) + Streaming (stream)
    - Retry with exponential backoff on 429/5xx
    - 4-stage error mapping (401/403/429/5xx/timeout)
    - Proxy support
    - Tool calls with auto JSON parsing (delegated to parser)
    - with_config(**kw) returns a derived client
"""

from __future__ import annotations

import asyncio
import datetime
import email.utils
import json
import logging
import random
import time
from typing import Any, AsyncIterator, Callable, Iterator

import httpx

from agentnodes.foundation.llm.config import LLMConfig
from agentnodes.foundation.llm.errors import (
    LLMAuthError,
    LLMConfigError,
    LLMError,
    LLMFallbackExhaustedError,
    LLMMalformedResponseError,
    LLMRateLimitError,
    LLMServerError,
    LLMTimeoutError,
    LLMTransportError,
)
from agentnodes.foundation.llm.parser import LLMResponse, StreamChunk, parse_chat_response, parse_stream_chunk
from agentnodes.foundation.llm.provider import get_provider
from agentnodes.foundation.llm.provider.fallback_chain import (
    FallbackAttempt,
    build_attempt,
    is_fallbackable_error,
    resolve_fallback_targets,
)

logger = logging.getLogger(__name__)


# ── Helpers ──────────────────────────────────────────────────────────


def _is_retryable_status(status: int) -> bool:
    return status == 429 or 500 <= status < 600


def _backoff_delay(attempt: int, base: float) -> float:
    """Exponential backoff: base * 2^attempt, capped at 60s."""
    return min(base * (2 ** attempt), 60.0)


def _jitter_backoff(attempt: int, base: float) -> float:
    """Exponential backoff with jitter, capped at 60s."""
    delay = _backoff_delay(attempt, base)
    jitter = random.uniform(0.7, 1.3)
    return min(delay * jitter, 60.0)


def _parse_retry_after(header_value: str) -> float | None:
    """Parse Retry-After header (seconds or HTTP-date). Returns seconds or None."""
    if not header_value:
        return None
    # Try seconds (int)
    try:
        return max(0.0, float(header_value))
    except ValueError:
        pass
    # Try HTTP-date
    try:
        dt = email.utils.parsedate_to_datetime(header_value)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=datetime.timezone.utc)
        delta = dt - datetime.datetime.now(datetime.timezone.utc)
        return max(0.0, delta.total_seconds())
    except (TypeError, ValueError):
        return None


def _compute_retry_delay(
    response: httpx.Response,
    attempt: int,
    base_backoff: float,
    max_backoff: float = 60.0,
    jitter_fraction: float = 0.3,
) -> float:
    """Compute retry delay with exponential backoff, Retry-After, and jitter.

    Args:
        response: the HTTP response with Retry-After header
        attempt: zero-based attempt index (0 = first retry)
        base_backoff: base backoff in seconds
        max_backoff: maximum backoff cap in seconds
        jitter_fraction: random jitter ±fraction (0.3 = ±30%)

    Returns:
        Delay in seconds.
    """
    # Start with exponential backoff
    delay = _backoff_delay(attempt, base_backoff)
    # Honor Retry-After if present
    retry_after = response.headers.get("Retry-After")
    if retry_after:
        ra_seconds = _parse_retry_after(retry_after)
        if ra_seconds is not None:
            delay = max(delay, min(ra_seconds, max_backoff * 5))
    # Apply ±jitter_fraction random jitter
    if jitter_fraction > 0:
        jitter = random.uniform(1 - jitter_fraction, 1 + jitter_fraction)
        delay = delay * jitter
    # Final cap
    return min(delay, max_backoff)


def _ensure_api_key(config: LLMConfig) -> str:
    if not config.api_key:
        raise LLMConfigError(
            "API key not configured. Set OPENAI_API_KEY environment variable "
            "or pass api_key explicitly to LLMConfig."
        )
    return config.api_key


def _adapter_hook(adapter: Any, name: str, *args: Any) -> Any:
    """调用 adapter 上的可选钩子（不存在 / 不可调用 → None）。

    用于协议差异钩子（``requires_api_key`` / ``auth_headers`` /
    ``chat_url`` / ``normalize_response`` / ``normalize_stream_payload``）：
    老 adapter 或鸭子类型的桩对象没有这些方法时，行为退回 OpenAI 兼容
    协议的默认实现。
    """
    hook = getattr(adapter, name, None)
    if not callable(hook):
        return None
    return hook(*args)


def _build_headers(config: LLMConfig, adapter: Any) -> dict[str, str]:
    """构建请求头——**鉴权方式由 adapter 决定**。

    - 默认（OpenAI 兼容）：``Authorization: Bearer <key>``
    - Anthropic：``x-api-key``（它把 Bearer 解释成 OAuth token，
      两种鉴权并存语义未定义，所以必须二选一）
    - 本地端点（Ollama / LM Studio）：免 key，完全不发鉴权头
    """
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    flag = _adapter_hook(adapter, "requires_api_key")
    needs_key = True if flag is None else bool(flag)
    if needs_key:
        _ensure_api_key(config)
    auth = _adapter_hook(adapter, "auth_headers", config)
    if isinstance(auth, dict) and auth:
        headers.update(auth)
    elif needs_key:
        headers["Authorization"] = f"Bearer {config.api_key}"
    headers.update(adapter.custom_headers(config))
    return headers


def _build_payload(
    config: LLMConfig,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]] | None,
    tool_choice: Any,
    overrides: dict[str, Any],
    adapter: Any,
) -> dict[str, Any]:
    """Build OpenAI Chat Completions request body."""

    payload: dict[str, Any] = {
        "model": overrides.get("model") or config.model,
        "messages": list(messages),
    }

    # Sampling params (use overrides if provided, else config)
    if "temperature" in overrides or config.temperature is not None:
        payload["temperature"] = overrides.get("temperature", config.temperature)
    if "top_p" in overrides or config.top_p != 1.0:
        payload["top_p"] = overrides.get("top_p", config.top_p)
    # ``max_tokens`` is resolved to a model-aware safe value:
    # auto-sized when unset, floored/clamped when the request is too
    # small or larger than the model's output cap (thinking models
    # otherwise return empty content under tiny budgets).
    _requested = overrides.get("max_tokens", config.max_tokens)
    payload["max_tokens"] = config.resolve_max_tokens(_requested, adapter=adapter)
    if config.frequency_penalty:
        payload["frequency_penalty"] = config.frequency_penalty
    if config.presence_penalty:
        payload["presence_penalty"] = config.presence_penalty
    if config.stop:
        payload["stop"] = list(config.stop)
    if config.seed is not None:
        payload["seed"] = config.seed

    # Tools
    if tools:
        payload["tools"] = list(tools)
        payload["tool_choice"] = tool_choice or config.tool_choice
        payload["parallel_tool_calls"] = config.parallel_tool_calls

    # Provider-specific payload modifications
    payload = adapter.custom_payload(payload, config)

    # Provider-specific stream_options
    stream_opts = adapter.custom_stream_options()
    if stream_opts is not None:
        payload["stream_options"] = stream_opts

    return payload


def _extract_error_code(body: Any) -> str:
    """Extract error code from provider response body (lowercased).

    Handles common shapes:
        {"error": {"code": "quota_exceeded", ...}}
        {"error": "some message", "code": "quota_exceeded"}
        {"code": "quota_exceeded"}
    Returns empty string when no code is found.
    """
    if not isinstance(body, dict):
        return ""
    error_section = body.get("error", {})
    if isinstance(error_section, dict) and error_section.get("code"):
        return str(error_section["code"]).lower()
    if isinstance(error_section, str) and error_section:
        return error_section.lower()
    if body.get("code"):
        return str(body["code"]).lower()
    return ""


def _raise_for_status(response: httpx.Response, adapter: Any = None) -> None:
    """Map httpx status to LLM-specific exception.

    Provider-specific error semantics are delegated to the ProviderAdapter
    (e.g. MiniMax uses 403 for quota, not auth failure). None = fallback.
    """

    status = response.status_code
    if status < 400:
        return
    try:
        body = response.json()
    except Exception:                              # noqa: BLE001
        body = {"raw": response.text[:500]}

    # Provider-specific error mapping (e.g. MiniMax 403-as-quota).
    # Defence: some call sites used to pass ``config.provider`` (a str)
    # instead of the resolved adapter — resolve it rather than crashing
    # with AttributeError and masking the real HTTP error.
    if adapter is None or isinstance(adapter, str):
        from agentnodes.foundation.llm.provider import get_provider

        adapter = get_provider(adapter if isinstance(adapter, str) else None)
    custom_exception = adapter.handle_error(status, body)
    if custom_exception is not None:
        raise custom_exception

    # Default status-code mapping
    if status in (401, 403):
        raise LLMAuthError(f"auth failed ({status}): {body}")
    if status == 429:
        raise LLMRateLimitError(f"rate limited (429): {body}")
    if 500 <= status < 600:
        raise LLMServerError(f"server error ({status}): {body}")
    raise LLMError(f"unexpected status {status}: {body}")


# ── Client ───────────────────────────────────────────────────────────


class OpenAICompatClient:
    """OpenAI-compatible chat completion client.

    Example:
        config = LLMConfig.load(profile="deepseek")
        client = OpenAICompatClient(config)
        resp = client.chat([{"role": "user", "content": "hi"}])
        print(resp.content)

        # Tool calls
        resp = client.chat(
            messages, tools=[{"type": "function",
                              "function": {"name": "read", ...}}]
        )
        for tc in resp.tool_calls:
            ...

        # Override at call time
        resp = client.chat(messages, temperature=0.2, model="gpt-4o")

        # Streaming
        for chunk in client.stream(messages):
            print(chunk.delta_content, end="")
    """

    # ── Provider adapter（批次 14 · V5：带模型名，装载 [channel] 配置）──

    def _adapter(self) -> Any:
        """按当前 config 解析 adapter，并装载该**模型**的渠道行为配置。

        与直接调 ``get_provider(name)`` 的差别：多传 ``config.model``，
        于是 ``ChannelAdapter`` 子类会读
        ``data/providers/<id>/<model>.toml`` 的 ``[channel]`` 段
        （思考字段/标签/错误映射按模型生效）。

        每次调用新建实例（adapter 含请求内状态，如跨 chunk 缓冲器）——
        与改造前语义一致。
        """
        return get_provider(self.config.provider, self.config.model)


    def __init__(
        self,
        config: LLMConfig,
        *,
        transport: httpx.BaseTransport | None = None,
    ):
        self.config = config
        self._transport = transport

    # ── Public API ─────────────────────────────────

    def parse_response(self, raw: dict[str, Any]) -> LLMResponse:
        """Parse a raw Chat Completions response through the provider adapter.

        Unified facade — callers (e.g. AgentLoop) hand over the raw
        payload they assembled instead of reaching into ``parser``
        themselves. The adapter is resolved per call (no shared state
        is needed on the message path).
        """
        from agentnodes.foundation.llm.parser import parse_chat_response

        return parse_chat_response(raw, adapter=self._adapter())

    def chat(
        self,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        tool_choice: Any = None,
        **overrides: Any,
    ) -> LLMResponse:
        """Synchronous chat completion with retry (+ optional fallback chain).

        未配置回退链时走 ``_chat_once`` —— 与改造前逐字一致的路径。
        """
        chain = self._fallback_chain()
        if not chain:
            return self._chat_once(
                messages, tools=tools, tool_choice=tool_choice, **overrides
            )
        return self._with_fallback(
            chain,
            lambda client: client._chat_once(
                messages,
                tools=tools,
                tool_choice=tool_choice,
                **self._overrides_for(client, overrides),
            ),
        )

    def _chat_once(
        self,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        tool_choice: Any = None,
        **overrides: Any,
    ) -> LLMResponse:
        """Synchronous chat completion with retry."""
        adapter = self._adapter()
        payload = _build_payload(self.config, messages, tools, tool_choice, overrides, adapter)
        payload["stream"] = False

        response = self._request_with_retry(payload, stream=False, adapter=adapter)
        try:
            raw = response.json()
        except json.JSONDecodeError as exc:
            raise LLMMalformedResponseError(
                f"response is not JSON: {response.text[:200]}"
            ) from exc
        # 非 OpenAI 兼容协议（Anthropic）在这里归一化成 OpenAI 形状。
        normalized = _adapter_hook(adapter, "normalize_response", raw)
        if isinstance(normalized, dict):
            raw = normalized
        return parse_chat_response(raw, adapter=adapter)

    async def achat(
        self,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        tool_choice: Any = None,
        **overrides: Any,
    ) -> LLMResponse:
        """Async chat completion with retry (+ optional fallback chain).

        未配置回退链时走 ``_achat_once`` —— 与改造前逐字一致的路径。
        """
        chain = self._fallback_chain()
        if not chain:
            return await self._achat_once(
                messages, tools=tools, tool_choice=tool_choice, **overrides
            )
        return await self._with_fallback_async(
            chain,
            lambda client: client._achat_once(
                messages,
                tools=tools,
                tool_choice=tool_choice,
                **self._overrides_for(client, overrides),
            ),
        )

    async def _achat_once(
        self,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        tool_choice: Any = None,
        **overrides: Any,
    ) -> LLMResponse:
        """Async chat completion with retry."""
        adapter = self._adapter()
        payload = _build_payload(self.config, messages, tools, tool_choice, overrides, adapter)
        payload["stream"] = False

        response = await self._arequest_with_retry(payload, adapter=adapter)
        try:
            raw = response.json()
        except json.JSONDecodeError as exc:
            raise LLMMalformedResponseError(
                f"response is not JSON: {response.text[:200]}"
            ) from exc
        # 非 OpenAI 兼容协议（Anthropic）在这里归一化成 OpenAI 形状。
        normalized = _adapter_hook(adapter, "normalize_response", raw)
        if isinstance(normalized, dict):
            raw = normalized
        return parse_chat_response(raw, adapter=adapter)

    def stream(
        self,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        tool_choice: Any = None,
        **overrides: Any,
    ) -> Iterator[StreamChunk]:
        """SSE streaming chat completion (+ optional fallback chain).

        未配置回退链时走 ``_stream_once`` —— 与改造前逐字一致的路径。
        配置了回退链时：**首个 chunk 产出之前**的失败会退到下一个 provider；
        已经吐过 chunk 之后的失败原样抛出（内容已经发出去了，不能重放）。
        """
        chain = self._fallback_chain()
        if not chain:
            yield from self._stream_once(
                messages, tools=tools, tool_choice=tool_choice, **overrides
            )
            return
        yield from self._stream_with_fallback(
            chain, messages, tools, tool_choice, overrides
        )

    def _stream_once(  # noqa: C901
        self,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        tool_choice: Any = None,
        **overrides: Any,
    ) -> Iterator[StreamChunk]:
        """SSE streaming chat completion with retry on transient failures.

        Yields StreamChunk objects. The last chunk has finish_reason set.
        Retries only BEFORE the first chunk is yielded (HTTP errors,
        connection failures, timeouts before stream starts).
        Does NOT retry mid-stream (after first chunk yielded → LLMError).

        The adapter is resolved once per request and passed through the
        whole stream — its pipeline hooks (fix_delta / sanitize_delta /
        extract_thinking) run on the same instance for every chunk, so
        reserved cross-chunk state is naturally per-request isolated.
        """  # noqa: C901
        adapter = self._adapter()
        payload = _build_payload(self.config, messages, tools, tool_choice, overrides, adapter)
        payload["stream"] = True
        # stream_options moved to ProviderAdapter.custom_stream_options()

        headers = _build_headers(self.config, adapter)
        url = self._chat_url(adapter)
        client_kwargs = self._client_kwargs()

        # Wall-clock ceiling for the whole request (retries included):
        # guards against slow-trickle streams that never trigger the
        # per-read timeout. deadline=None → disabled.
        deadline = self._wallclock_deadline()

        last_response: httpx.Response | None = None
        for attempt in range(self.config.max_retries):
            self._check_wallclock(deadline)
            started = False
            try:
                with httpx.Client(**client_kwargs) as client:
                    with client.stream("POST", url, json=payload, headers=headers) as response:
                        if response.status_code >= 400:
                            response.read()
                        last_response = response
                        # Retryable HTTP error before any content
                        if _is_retryable_status(response.status_code):
                            if attempt == self.config.max_retries - 1:
                                _raise_for_status(response, adapter)
                            delay = _compute_retry_delay(
                                response, attempt, self.config.retry_backoff_s
                            )
                            logger.warning(
                                "stream retryable status %s (attempt %d/%d); sleeping %.1fs",
                                response.status_code, attempt + 1, self.config.max_retries, delay,
                            )
                            time.sleep(delay)
                            continue
                        # Non-retryable error → raise immediately
                        if response.status_code >= 400:
                            _raise_for_status(response, adapter)
                        # Stream content
                        try:
                            pending_finish: StreamChunk | None = None
                            trailing_usage: dict[str, int] | None = None
                            for line in response.iter_lines():
                                self._check_wallclock(deadline)
                                chunk = parse_stream_chunk(line, adapter=adapter)
                                is_done = line.strip() == "data: [DONE]"
                                if chunk is not None:
                                    if pending_finish is not None:
                                        # P1-08：finish 帧之后的收尾帧（usage-only /
                                        # [DONE] 的重复 finish_reason）只取用量，不再产出。
                                        if chunk.usage:
                                            trailing_usage = chunk.usage
                                    elif chunk.finish_reason:
                                        # P1-08：不立即 yield/return——OpenAI 兼容端在
                                        # finish 帧之后才发 usage 帧（include_usage），
                                        # 提前返回会丢掉用量。挂起 finish 帧，读到流尾再发。
                                        pending_finish = chunk
                                    else:
                                        started = True
                                        yield chunk
                                if is_done:
                                    break
                            if pending_finish is not None:
                                if trailing_usage and not pending_finish.usage:
                                    pending_finish.usage = trailing_usage
                                started = True
                                yield pending_finish
                        finally:
                            try:
                                for _ in response.iter_lines():
                                    pass
                            except Exception:  # noqa: BLE001
                                pass
                # If we got here with no yield, it's an empty stream — exit
                return
            except httpx.TimeoutException as exc:
                if started or attempt == self.config.max_retries - 1:
                    raise LLMTimeoutError(
                        f"stream timed out after {self.config.timeout_s}s "
                        f"({self.config.max_retries} attempts)"
                    ) from exc
                delay = _jitter_backoff(attempt, self.config.retry_backoff_s)
                logger.warning(
                    "stream timeout (attempt %d/%d); sleeping %.1fs",
                    attempt + 1, self.config.max_retries, delay,
                )
                time.sleep(delay)
            except httpx.TransportError as exc:
                if started or attempt == self.config.max_retries - 1:
                    raise LLMTransportError(f"stream transport error: {exc}") from exc
                delay = _jitter_backoff(attempt, self.config.retry_backoff_s)
                logger.warning(
                    "stream transport error (attempt %d/%d); sleeping %.1fs",
                    attempt + 1, self.config.max_retries, delay,
                )
                time.sleep(delay)

        # Exhausted retries
        if last_response is not None:
            _raise_for_status(last_response, adapter)
        raise LLMError("stream max retries exhausted")

    async def astream(
        self,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        tool_choice: Any = None,
        **overrides: Any,
    ) -> AsyncIterator[StreamChunk]:
        """Async SSE streaming chat completion (+ optional fallback chain).

        与同步 ``stream`` 同口径：未配置回退链时走 ``_astream_once``；
        配置后仅在**首个 chunk 之前**的失败上回退。
        """
        chain = self._fallback_chain()
        if not chain:
            async for chunk in self._astream_once(
                messages, tools=tools, tool_choice=tool_choice, **overrides
            ):
                yield chunk
            return
        async for chunk in self._astream_with_fallback(
            chain, messages, tools, tool_choice, overrides
        ):
            yield chunk

    async def _astream_once(  # noqa: C901
        self,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        tool_choice: Any = None,
        **overrides: Any,
    ) -> AsyncIterator[StreamChunk]:
        """Async SSE streaming chat completion with retry on transient failures.

        Retries only BEFORE the first chunk is yielded.
        Does NOT retry mid-stream (after first chunk yielded → LLMError).

        Same per-request adapter semantics as :meth:`stream`.
        """  # noqa: C901
        adapter = self._adapter()
        payload = _build_payload(self.config, messages, tools, tool_choice, overrides, adapter)
        payload["stream"] = True
        # Anthropic 的 Messages API 是严格 schema——``stream_options`` 会 400。
        supports = _adapter_hook(adapter, "supports_stream_options")
        if supports is None or bool(supports):
            payload["stream_options"] = {"include_usage": True}

        headers = _build_headers(self.config, adapter)
        url = self._chat_url(adapter)
        client_kwargs = self._client_kwargs()

        # Wall-clock ceiling (see sync stream).
        deadline = self._wallclock_deadline()

        last_response: httpx.Response | None = None
        for attempt in range(self.config.max_retries):
            self._check_wallclock(deadline)
            started = False
            try:
                async with httpx.AsyncClient(**client_kwargs) as client:
                    async with client.stream("POST", url, json=payload, headers=headers) as response:
                        if response.status_code >= 400:
                            await response.aread()
                        last_response = response
                        # Retryable HTTP error before any content
                        if _is_retryable_status(response.status_code):
                            if attempt == self.config.max_retries - 1:
                                _raise_for_status(response, adapter)
                            delay = _compute_retry_delay(
                                response, attempt, self.config.retry_backoff_s
                            )
                            logger.warning(
                                "astream retryable status %s (attempt %d/%d); sleeping %.1fs",
                                response.status_code, attempt + 1, self.config.max_retries, delay,
                            )
                            await asyncio.sleep(delay)
                            continue
                        # Non-retryable error → raise immediately
                        if response.status_code >= 400:
                            _raise_for_status(response, adapter)
                        # Stream content
                        try:
                            pending_finish: StreamChunk | None = None
                            trailing_usage: dict[str, int] | None = None
                            async for line in response.aiter_lines():
                                self._check_wallclock(deadline)
                                if not started and line.startswith("data: "):
                                    logger.debug("[DIAG] astream first raw line: %.200s", line)
                                chunk = parse_stream_chunk(line, adapter=adapter)
                                is_done = line.strip() == "data: [DONE]"
                                if chunk is not None:
                                    if not hasattr(chunk, '_diag_logged'):
                                        logger.debug(
                                            "[DIAG] astream chunk: delta_content=%.100r delta_thinking=%.100r "
                                            "finish_reason=%r tool_calls=%d usage=%r",
                                            chunk.delta_content[:100] if chunk.delta_content else "",
                                            chunk.delta_thinking[:100] if chunk.delta_thinking else "",
                                            chunk.finish_reason,
                                            len(chunk.delta_tool_calls),
                                            chunk.usage,
                                        )
                                        chunk._diag_logged = True  # type: ignore[attr-defined]
                                    if pending_finish is not None:
                                        # P1-08：finish 帧之后的收尾帧只取用量，不再产出。
                                        if chunk.usage:
                                            trailing_usage = chunk.usage
                                    elif chunk.finish_reason:
                                        # P1-08：挂起 finish 帧，读到流尾再发（保留其后 usage 帧）。
                                        pending_finish = chunk
                                    else:
                                        started = True
                                        yield chunk
                                if is_done:
                                    break
                            if pending_finish is not None:
                                if trailing_usage and not pending_finish.usage:
                                    pending_finish.usage = trailing_usage
                                started = True
                                yield pending_finish
                        finally:
                            try:
                                async for _ in response.aiter_lines():
                                    pass
                            except Exception:  # noqa: BLE001
                                pass
                # Empty stream
                return
            except httpx.TimeoutException as exc:
                if started or attempt == self.config.max_retries - 1:
                    raise LLMTimeoutError(
                        f"stream timed out after {self.config.timeout_s}s "
                        f"({self.config.max_retries} attempts)"
                    ) from exc
                delay = _jitter_backoff(attempt, self.config.retry_backoff_s)
                logger.warning(
                    "astream timeout (attempt %d/%d); sleeping %.1fs",
                    attempt + 1, self.config.max_retries, delay,
                )
                await asyncio.sleep(delay)
            except httpx.TransportError as exc:
                if started or attempt == self.config.max_retries - 1:
                    raise LLMTransportError(f"stream transport error: {exc}") from exc
                delay = _jitter_backoff(attempt, self.config.retry_backoff_s)
                logger.warning(
                    "astream transport error (attempt %d/%d); sleeping %.1fs",
                    attempt + 1, self.config.max_retries, delay,
                )
                await asyncio.sleep(delay)

        if last_response is not None:
            _raise_for_status(last_response, adapter)
        raise LLMError("stream max retries exhausted")

    # ── Fallback chain（可选能力）────────────────────────────────
    #
    # **未配置回退链时下面这些方法一个都不会被调用**——四个公开入口先看
    # ``_fallback_chain()`：空链直接走原路径，行为与改造前逐字一致。
    #
    # 口径全文见 ``docs/design/llm-fallback-chain-20261213.md``。

    def _fallback_chain(self) -> tuple["OpenAICompatClient", ...]:
        """回退链上的 client 序列（**不含**主 client）。

        空元组 = 没配回退链。链上每个目标是一个换了
        provider / model / base_url / api_key 的同款 client——协议差异由该
        provider 的 adapter 承担（所以跨协议回退天然可行）。
        """
        targets = resolve_fallback_targets(self.config)
        return tuple(
            OpenAICompatClient(target.config, transport=self._transport)
            for target in targets
        )

    def _overrides_for(
        self, client: "OpenAICompatClient", overrides: dict[str, Any]
    ) -> dict[str, Any]:
        """回退目标的调用参数。

        主 client 保持原样；回退目标去掉 ``model`` 覆盖——那是**主**
        provider 的模型，发给另一个 provider 必然 400。
        """
        if client is self:
            return overrides
        return {k: v for k, v in overrides.items() if k != "model"}

    @staticmethod
    def _log_fallback_target(
        attempt: FallbackAttempt,
        target_provider: str,
        target_model: str,
        target_base_url: str,
        index: int,
        total: int,
    ) -> None:
        """回退可观测性：带端点的一条 WARNING。

        端点必须带上——**端点才是身份**：同一个 provider 名可以配不同端点
        （OpenRouter / 自建网关），只报 provider 名排障时定位不到哪条线。
        """
        logger.warning(
            "LLM 回退：provider=%s model=%s base_url=%s 调用失败（%s: %s）→ "
            "退到 provider=%s model=%s base_url=%s（回退 %d/%d）",
            attempt.provider,
            attempt.model,
            attempt.base_url,
            attempt.error_type,
            attempt.error_message,
            target_provider,
            target_model,
            target_base_url,
            index,
            total,
        )

    def _with_fallback(
        self,
        chain: tuple["OpenAICompatClient", ...],
        call: Callable[["OpenAICompatClient"], Any],
    ) -> Any:
        """同步：按链执行 ``call(client)``，失败且可回退时退到下一个。

        - 不可回退的错误**原样抛出**（类型与消息不变）——鉴权 / 配置类问题
          退到下一个通常也是失败，只会把真实错误掩盖；
        - 链耗尽 → ``LLMFallbackExhaustedError``（携带每次尝试的记录）。
        """
        clients = (self,) + tuple(chain)
        attempts: list[FallbackAttempt] = []
        last_exc: BaseException | None = None
        for index, client in enumerate(clients):
            try:
                return call(client)
            except Exception as exc:  # noqa: BLE001 - 回退要先接住异常再按白名单分类；不可回退的原样重抛
                last_exc = exc
                attempt = build_attempt(
                    client.config.provider,
                    client.config.model,
                    client.config.base_url,
                    exc,
                )
                attempts.append(attempt)
                if not is_fallbackable_error(exc):
                    raise
                if index == len(clients) - 1:
                    break
                nxt = clients[index + 1]
                self._log_fallback_target(
                    attempt,
                    nxt.config.provider,
                    nxt.config.model,
                    nxt.config.base_url,
                    index + 1,
                    len(clients) - 1,
                )
        raise LLMFallbackExhaustedError(
            "回退链上的 {} 个 provider 全部失败：{}".format(
                len(clients), "; ".join(a.summary() for a in attempts)
            ),
            attempts=tuple(a.to_dict() for a in attempts),
        ) from last_exc

    async def _with_fallback_async(
        self,
        chain: tuple["OpenAICompatClient", ...],
        call: Callable[["OpenAICompatClient"], Any],
    ) -> Any:
        """异步版 ``_with_fallback``（口径完全一致）。"""
        clients = (self,) + tuple(chain)
        attempts: list[FallbackAttempt] = []
        last_exc: BaseException | None = None
        for index, client in enumerate(clients):
            try:
                return await call(client)
            except Exception as exc:  # noqa: BLE001 - 回退要先接住异常再按白名单分类；不可回退的原样重抛
                last_exc = exc
                attempt = build_attempt(
                    client.config.provider,
                    client.config.model,
                    client.config.base_url,
                    exc,
                )
                attempts.append(attempt)
                if not is_fallbackable_error(exc):
                    raise
                if index == len(clients) - 1:
                    break
                nxt = clients[index + 1]
                self._log_fallback_target(
                    attempt,
                    nxt.config.provider,
                    nxt.config.model,
                    nxt.config.base_url,
                    index + 1,
                    len(clients) - 1,
                )
        raise LLMFallbackExhaustedError(
            "回退链上的 {} 个 provider 全部失败：{}".format(
                len(clients), "; ".join(a.summary() for a in attempts)
            ),
            attempts=tuple(a.to_dict() for a in attempts),
        ) from last_exc

    def _stream_with_fallback(
        self,
        chain: tuple["OpenAICompatClient", ...],
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None,
        tool_choice: Any,
        overrides: dict[str, Any],
    ) -> Iterator[StreamChunk]:
        """流式回退：只在**首个 chunk 之前**的失败上退。

        已经吐过 chunk 之后的失败原样抛出——内容已经发出去了，重放会
        让调用方收到重复内容。
        """
        clients = (self,) + tuple(chain)
        attempts: list[FallbackAttempt] = []
        last_exc: BaseException | None = None
        for index, client in enumerate(clients):
            started = False
            try:
                for chunk in client._stream_once(
                    messages,
                    tools=tools,
                    tool_choice=tool_choice,
                    **self._overrides_for(client, overrides),
                ):
                    started = True
                    yield chunk
                return
            except Exception as exc:  # noqa: BLE001 - 流式回退要先接住异常再按白名单分类；已开始产出则原样重抛
                last_exc = exc
                attempt = build_attempt(
                    client.config.provider,
                    client.config.model,
                    client.config.base_url,
                    exc,
                )
                attempts.append(attempt)
                if started or not is_fallbackable_error(exc):
                    raise
                if index == len(clients) - 1:
                    break
                nxt = clients[index + 1]
                self._log_fallback_target(
                    attempt,
                    nxt.config.provider,
                    nxt.config.model,
                    nxt.config.base_url,
                    index + 1,
                    len(clients) - 1,
                )
        raise LLMFallbackExhaustedError(
            "回退链上的 {} 个 provider 全部失败：{}".format(
                len(clients), "; ".join(a.summary() for a in attempts)
            ),
            attempts=tuple(a.to_dict() for a in attempts),
        ) from last_exc

    async def _astream_with_fallback(
        self,
        chain: tuple["OpenAICompatClient", ...],
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None,
        tool_choice: Any,
        overrides: dict[str, Any],
    ) -> AsyncIterator[StreamChunk]:
        """异步流式回退（口径与同步版一致）。"""
        clients = (self,) + tuple(chain)
        attempts: list[FallbackAttempt] = []
        last_exc: BaseException | None = None
        for index, client in enumerate(clients):
            started = False
            try:
                async for chunk in client._astream_once(
                    messages,
                    tools=tools,
                    tool_choice=tool_choice,
                    **self._overrides_for(client, overrides),
                ):
                    started = True
                    yield chunk
                return
            except Exception as exc:  # noqa: BLE001 - 流式回退要先接住异常再按白名单分类；已开始产出则原样重抛
                last_exc = exc
                attempt = build_attempt(
                    client.config.provider,
                    client.config.model,
                    client.config.base_url,
                    exc,
                )
                attempts.append(attempt)
                if started or not is_fallbackable_error(exc):
                    raise
                if index == len(clients) - 1:
                    break
                nxt = clients[index + 1]
                self._log_fallback_target(
                    attempt,
                    nxt.config.provider,
                    nxt.config.model,
                    nxt.config.base_url,
                    index + 1,
                    len(clients) - 1,
                )
        raise LLMFallbackExhaustedError(
            "回退链上的 {} 个 provider 全部失败：{}".format(
                len(clients), "; ".join(a.summary() for a in attempts)
            ),
            attempts=tuple(a.to_dict() for a in attempts),
        ) from last_exc

    def with_config(self, **kwargs: Any) -> "OpenAICompatClient":
        """Return a new client with overridden config fields."""
        return OpenAICompatClient(self.config.with_config(**kwargs))

    # ── Internal helpers ──────────────────────────

    def _chat_url(self, adapter: Any = None) -> str:
        """Chat 端点 URL——**由 adapter 决定**。

        OpenAI 兼容协议是 ``{base_url}/chat/completions``；Anthropic
        原生 Messages API 是 ``{base_url}/messages``。
        """
        if adapter is None:
            adapter = self._adapter()
        url = _adapter_hook(adapter, "chat_url", self.config.base_url)
        if isinstance(url, str) and url:
            return url
        return f"{self.config.base_url.rstrip('/')}/chat/completions"

    def _client_kwargs(self) -> dict[str, Any]:
        """Build httpx client kwargs (timeout, proxy, optional transport)."""
        kwargs: dict[str, Any] = {"timeout": self.config.timeout_s}
        if self.config.proxy:
            kwargs["proxy"] = self.config.proxy
        if self._transport is not None:
            kwargs["transport"] = self._transport
        return kwargs

    # ── wall-clock ceiling (slow-trickle guard) ────────────────────

    def _wallclock_deadline(self) -> float | None:
        """Deadline (monotonic) for the whole request, or None if disabled."""
        wc = getattr(self.config, "wallclock_timeout_s", 0.0) or 0.0
        if wc <= 0:
            return None
        return time.monotonic() + wc

    def _check_wallclock(self, deadline: float | None) -> None:
        """Raise LLMTimeoutError once the deadline passed (retries included)."""
        if deadline is not None and time.monotonic() > deadline:
            # 接缝加固：hanging_events 是平台基础设施（observability），
            # 不是研究域件——平台不得 import core.study。
            from agentnodes.foundation.observability.hanging_events import record_event
            from agentnodes.foundation.observability.trace import _session_id
            record_event(
                "wallclock_timeout",
                session_id=_session_id.get(),
                detail=(
                    f"model={self.config.model} "
                    f"wallclock={self.config.wallclock_timeout_s:.0f}s"
                ),
            )
            raise LLMTimeoutError(
                f"stream wall-clock timeout after "
                f"{self.config.wallclock_timeout_s:.0f}s"
            )

    def _request_with_retry(
        self, payload: dict[str, Any], *, stream: bool, adapter: Any = None,
    ) -> httpx.Response:
        """Sync HTTP request with retry on transient failures (total attempts = max_retries)."""
        headers = _build_headers(self.config, adapter)
        url = self._chat_url(adapter)
        client_kwargs = self._client_kwargs()

        last_response: httpx.Response | None = None
        for attempt in range(self.config.max_retries):
            try:
                with httpx.Client(**client_kwargs) as client:
                    response = client.post(url, json=payload, headers=headers)
                if response.status_code < 400:
                    return response
                last_response = response
                # Non-retryable → raise immediately
                if not _is_retryable_status(response.status_code):
                    _raise_for_status(response, adapter)  # raises
                # Retryable but last attempt → raise final error
                if attempt == self.config.max_retries - 1:
                    _raise_for_status(response, adapter)
                # Retry
                delay = _compute_retry_delay(
                    response, attempt, self.config.retry_backoff_s
                )
                logger.warning(
                    "retryable status %s (attempt %d/%d); sleeping %.1fs",
                    response.status_code, attempt + 1, self.config.max_retries, delay,
                )
                time.sleep(delay)
            except httpx.TimeoutException as exc:
                if attempt == self.config.max_retries - 1:
                    raise LLMTimeoutError(
                        f"request timed out after {self.config.timeout_s}s "
                        f"({self.config.max_retries} attempts)"
                    ) from exc
                delay = _backoff_delay(attempt, self.config.retry_backoff_s)
                jitter = random.uniform(0.7, 1.3)
                delay = min(delay * jitter, 60.0)
                logger.warning(
                    "timeout (attempt %d/%d); sleeping %.1fs",
                    attempt + 1, self.config.max_retries, delay,
                )
                time.sleep(delay)
            except httpx.TransportError as exc:
                # P1-09：非流式入口此前只捕超时，连接重置/协议错误直接穿透；
                # 与流式入口同口径重试，耗尽后抛 LLMTransportError。
                if attempt == self.config.max_retries - 1:
                    raise LLMTransportError(
                        f"request transport error: {exc}"
                    ) from exc
                delay = _backoff_delay(attempt, self.config.retry_backoff_s)
                jitter = random.uniform(0.7, 1.3)
                delay = min(delay * jitter, 60.0)
                logger.warning(
                    "transport error (attempt %d/%d); sleeping %.1fs",
                    attempt + 1, self.config.max_retries, delay,
                )
                time.sleep(delay)

        # Should not reach here
        if last_response is not None:
            _raise_for_status(last_response, adapter)
        raise LLMError("max retries exhausted")

    async def _arequest_with_retry(
        self, payload: dict[str, Any], adapter: Any = None,
    ) -> httpx.Response:
        """Async HTTP request with retry on transient failures (total attempts = max_retries)."""
        headers = _build_headers(self.config, adapter)
        url = self._chat_url(adapter)
        client_kwargs = self._client_kwargs()

        last_response: httpx.Response | None = None
        for attempt in range(self.config.max_retries):
            try:
                async with httpx.AsyncClient(**client_kwargs) as client:
                    response = await client.post(url, json=payload, headers=headers)
                if response.status_code < 400:
                    return response
                last_response = response
                if not _is_retryable_status(response.status_code):
                    _raise_for_status(response, adapter)
                if attempt == self.config.max_retries - 1:
                    _raise_for_status(response, adapter)
                delay = _compute_retry_delay(
                    response, attempt, self.config.retry_backoff_s
                )
                logger.warning(
                    "async retryable status %s (attempt %d/%d); sleeping %.1fs",
                    response.status_code, attempt + 1, self.config.max_retries, delay,
                )
                await asyncio.sleep(delay)
            except httpx.TimeoutException as exc:
                if attempt == self.config.max_retries - 1:
                    raise LLMTimeoutError(
                        f"request timed out after {self.config.timeout_s}s "
                        f"({self.config.max_retries} attempts)"
                    ) from exc
                delay = _backoff_delay(attempt, self.config.retry_backoff_s)
                jitter = random.uniform(0.7, 1.3)
                delay = min(delay * jitter, 60.0)
                logger.warning(
                    "async timeout (attempt %d/%d); sleeping %.1fs",
                    attempt + 1, self.config.max_retries, delay,
                )
                await asyncio.sleep(delay)
            except httpx.TransportError as exc:
                # P1-09：与同步/流式入口同口径——传输层错误重试，耗尽抛 LLMTransportError。
                if attempt == self.config.max_retries - 1:
                    raise LLMTransportError(
                        f"request transport error: {exc}"
                    ) from exc
                delay = _backoff_delay(attempt, self.config.retry_backoff_s)
                jitter = random.uniform(0.7, 1.3)
                delay = min(delay * jitter, 60.0)
                logger.warning(
                    "async transport error (attempt %d/%d); sleeping %.1fs",
                    attempt + 1, self.config.max_retries, delay,
                )
                await asyncio.sleep(delay)

        if last_response is not None:
            _raise_for_status(last_response, adapter)
        raise LLMError("max retries exhausted")

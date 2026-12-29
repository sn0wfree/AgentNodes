"""Tests for LLM retry behavior across chat/achat/stream/astream.

Uses httpx.MockTransport injected via the transport= constructor kwarg.
"""

from __future__ import annotations

import datetime
import email.utils
import json

import httpx
import pytest

from agentnodes.foundation.llm import (
    LLMConfig,
    LLMRateLimitError,
    LLMServerError,
    LLMTimeoutError,
    LLMTransportError,
    OpenAICompatClient,
)
from agentnodes.foundation.llm import openai_client as oc_mod

# ── Fixtures ─────────────────────────────────────────────────────────


@pytest.fixture(autouse=True)
def _fast_backoff(monkeypatch):
    """Make all retry backoffs near-zero so tests are fast."""
    monkeypatch.setattr(oc_mod, "_backoff_delay", lambda a, b: 0.001)


@pytest.fixture()
def fast_config():
    return LLMConfig(
        api_key="sk-test",
        model="gpt-4o-mini",
        max_retries=3,
        retry_backoff_s=0.001,
    )


# ── Helpers ──────────────────────────────────────────────────────────


def _ok_chat_response() -> dict:
    return {
        "id": "chatcmpl-1",
        "object": "chat.completion",
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": "hello"},
                "finish_reason": "stop",
            }
        ],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
    }


def _sse_lines(content: str = "hello", finish: bool = True) -> list[bytes]:
    delta = {"choices": [{"delta": {"content": content}, "finish_reason": "stop" if finish else None}]}
    lines = [
        f"data: {_json(delta)}\n\n".encode(),
    ]
    if finish:
        lines.append(b"data: [DONE]\n\n")
    return lines


def _json(obj) -> str:
    import json
    return json.dumps(obj)


# ── chat() retry tests ───────────────────────────────────────────────


class TestChatRetry:
    def test_loaded_config_drives_request_and_retry_budget(self, tmp_path):
        config_path = tmp_path / "llm.json"
        config_path.write_text(
            json.dumps({"llm": {"model": "configured-model", "max_retries": 2}}),
            encoding="utf-8",
        )
        cfg = LLMConfig.load(
            env={"AGENTNODES_LLM_CONFIG": str(config_path), "OPENAI_API_KEY": "sk-test"},
            load_dotenv=False,
        )
        requests = []

        def handler(request):
            requests.append((json.loads(request.content), request.headers["Authorization"]))
            return httpx.Response(429, json={"error": {"message": "rate limit"}})

        client = OpenAICompatClient(cfg, transport=httpx.MockTransport(handler))
        with pytest.raises(LLMRateLimitError):
            client.chat([{"role": "user", "content": "hi"}])

        assert len(requests) == 2
        assert all(body["model"] == "configured-model" for body, _ in requests)
        assert all(authorization == "Bearer sk-test" for _, authorization in requests)

    def test_timeout_exhaustion_reports_llm_timeout(self, fast_config):
        requests = 0

        def handler(request):
            nonlocal requests
            requests += 1
            raise httpx.ReadTimeout("upstream timed out", request=request)

        client = OpenAICompatClient(fast_config, transport=httpx.MockTransport(handler))
        with pytest.raises(LLMTimeoutError, match="3 attempts"):
            client.chat([{"role": "user", "content": "hi"}])
        assert requests == 3

    def test_429_retries_then_succeeds(self, fast_config):
        call_count = 0

        def handler(request):
            nonlocal call_count
            call_count += 1
            if call_count < 3:
                return httpx.Response(429, json={"error": {"message": "rate limit"}})
            return httpx.Response(200, json=_ok_chat_response())

        client = OpenAICompatClient(fast_config, transport=httpx.MockTransport(handler))
        resp = client.chat([{"role": "user", "content": "hi"}])
        assert resp.content == "hello"
        assert call_count == 3  # 2 failures + 1 success = 3 total attempts

    def test_429_exhausted_raises_rate_limit_error(self, fast_config):
        call_count = 0

        def handler(request):
            nonlocal call_count
            call_count += 1
            return httpx.Response(429, json={"error": {"message": "rate limit"}})

        client = OpenAICompatClient(fast_config, transport=httpx.MockTransport(handler))
        with pytest.raises(LLMRateLimitError):
            client.chat([{"role": "user", "content": "hi"}])
        assert call_count == 3  # exactly max_retries total attempts

    def test_500_exhausted_raises_server_error(self, fast_config):
        call_count = 0

        def handler(request):
            nonlocal call_count
            call_count += 1
            return httpx.Response(500, text="internal error")

        client = OpenAICompatClient(fast_config, transport=httpx.MockTransport(handler))
        with pytest.raises(LLMServerError):
            client.chat([{"role": "user", "content": "hi"}])
        assert call_count == 3

    def test_401_no_retry(self, fast_config):
        call_count = 0

        def handler(request):
            nonlocal call_count
            call_count += 1
            return httpx.Response(401, json={"error": {"message": "unauthorized"}})

        client = OpenAICompatClient(fast_config, transport=httpx.MockTransport(handler))
        from agentnodes.foundation.llm import LLMAuthError
        with pytest.raises(LLMAuthError):
            client.chat([{"role": "user", "content": "hi"}])
        assert call_count == 1  # no retry on auth errors

    def test_total_attempts_equals_max_retries(self, fast_config):
        """max_retries is the total number of attempts, not retries."""
        call_count = 0

        def handler(request):
            nonlocal call_count
            call_count += 1
            return httpx.Response(429, json={"error": {"message": "rate limit"}})

        cfg = fast_config.with_config(max_retries=5)
        client = OpenAICompatClient(cfg, transport=httpx.MockTransport(handler))
        with pytest.raises(LLMRateLimitError):
            client.chat([{"role": "user", "content": "hi"}])
        assert call_count == 5


# ── achat() retry tests ──────────────────────────────────────────────


class TestAchatRetry:
    @pytest.mark.asyncio
    async def test_429_retries_then_succeeds(self, fast_config):
        call_count = 0

        def handler(request):
            nonlocal call_count
            call_count += 1
            if call_count < 3:
                return httpx.Response(429, json={"error": {"message": "rate limit"}})
            return httpx.Response(200, json=_ok_chat_response())

        client = OpenAICompatClient(fast_config, transport=httpx.MockTransport(handler))
        resp = await client.achat([{"role": "user", "content": "hi"}])
        assert resp.content == "hello"
        assert call_count == 3

    @pytest.mark.asyncio
    async def test_429_exhausted_raises_rate_limit(self, fast_config):
        call_count = 0

        def handler(request):
            nonlocal call_count
            call_count += 1
            return httpx.Response(429, json={"error": {"message": "rate limit"}})

        client = OpenAICompatClient(fast_config, transport=httpx.MockTransport(handler))
        with pytest.raises(LLMRateLimitError):
            await client.achat([{"role": "user", "content": "hi"}])
        assert call_count == 3


# ── Retry-After tests ────────────────────────────────────────────────


class TestRetryAfter:
    def test_parse_retry_after_seconds(self):
        assert oc_mod._parse_retry_after("10") == 10.0
        assert oc_mod._parse_retry_after("0") == 0.0
        assert oc_mod._parse_retry_after("") is None
        assert oc_mod._parse_retry_after("invalid-stuff") is None

    def test_parse_retry_after_http_date(self):
        future = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(seconds=30)
        header = email.utils.formatdate(future.timestamp(), usegmt=True)
        result = oc_mod._parse_retry_after(header)
        assert result is not None
        assert 25 < result < 35  # allow some drift

    def test_chat_honors_retry_after_header(self, fast_config, monkeypatch):
        """Retry delay should be at least Retry-After value."""
        delays = []
        original_compute = oc_mod._compute_retry_delay

        def track_delay(response, attempt, base, **kw):
            d = original_compute(response, attempt, base, **kw)
            delays.append(d)
            return d

        monkeypatch.setattr(oc_mod, "_compute_retry_delay", track_delay)

        call_count = 0

        def handler(request):
            nonlocal call_count
            call_count += 1
            if call_count < 3:
                return httpx.Response(
                    429,
                    json={"error": {"message": "rate limit"}},
                    headers={"Retry-After": "5"},
                )
            return httpx.Response(200, json=_ok_chat_response())

        client = OpenAICompatClient(fast_config, transport=httpx.MockTransport(handler))
        resp = client.chat([{"role": "user", "content": "hi"}])
        assert resp.content == "hello"
        assert call_count == 3
        assert len(delays) == 2
        # Both retry delays should be at least 5s (from Retry-After)
        # but capped by 60s and with jitter
        for d in delays:
            assert 3.0 <= d <= 60.0  # jitter down to 70% of 5s = 3.5, allow margin


# ── stream() retry tests ─────────────────────────────────────────────


class TestStreamRetry:
    @pytest.mark.parametrize("error_type", [httpx.ReadTimeout, httpx.RemoteProtocolError])
    def test_read_failure_before_first_chunk_retries(self, fast_config, error_type):
        requests = 0

        class FailedBody(httpx.SyncByteStream):
            def __iter__(self):
                raise error_type("disconnected before first chunk")
                yield b""

        def handler(request):
            nonlocal requests
            requests += 1
            if requests == 1:
                return httpx.Response(200, stream=FailedBody())
            return httpx.Response(200, content=b"".join(_sse_lines("recovered")))

        client = OpenAICompatClient(fast_config, transport=httpx.MockTransport(handler))
        chunks = list(client.stream([{"role": "user", "content": "hi"}]))

        assert [chunk.delta_content for chunk in chunks] == ["recovered"]
        assert chunks[-1].finish_reason == "stop"
        assert requests == 2

    def test_429_retries_then_succeeds(self, fast_config):
        call_count = 0

        def handler(request):
            nonlocal call_count
            call_count += 1
            if call_count < 3:
                return httpx.Response(429, json={"error": {"message": "rate limit"}})
            content = b"".join(_sse_lines("hello world"))
            return httpx.Response(200, content=content, headers={"Content-Type": "text/event-stream"})

        client = OpenAICompatClient(fast_config, transport=httpx.MockTransport(handler))
        chunks = list(client.stream([{"role": "user", "content": "hi"}]))
        assert any(c.finish_reason for c in chunks)
        assert call_count == 3

    def test_429_exhausted_raises_rate_limit(self, fast_config):
        call_count = 0

        def handler(request):
            nonlocal call_count
            call_count += 1
            return httpx.Response(429, json={"error": {"message": "rate limit"}})

        client = OpenAICompatClient(fast_config, transport=httpx.MockTransport(handler))
        with pytest.raises(LLMRateLimitError):
            list(client.stream([{"role": "user", "content": "hi"}]))
        assert call_count == 3

    def test_500_exhausted_raises_server_error(self, fast_config):
        call_count = 0

        def handler(request):
            nonlocal call_count
            call_count += 1
            return httpx.Response(500, text="boom")

        client = OpenAICompatClient(fast_config, transport=httpx.MockTransport(handler))
        with pytest.raises(LLMServerError):
            list(client.stream([{"role": "user", "content": "hi"}]))
        assert call_count == 3

    def test_total_attempts_equals_max_retries(self, fast_config):
        call_count = 0

        def handler(request):
            nonlocal call_count
            call_count += 1
            return httpx.Response(429, json={"error": {"message": "rate limit"}})

        cfg = fast_config.with_config(max_retries=4)
        client = OpenAICompatClient(cfg, transport=httpx.MockTransport(handler))
        with pytest.raises(LLMRateLimitError):
            list(client.stream([{"role": "user", "content": "hi"}]))
        assert call_count == 4

    def test_401_no_retry(self, fast_config):
        call_count = 0

        def handler(request):
            nonlocal call_count
            call_count += 1
            return httpx.Response(401, json={"error": {"message": "unauth"}})

        from agentnodes.foundation.llm import LLMAuthError
        client = OpenAICompatClient(fast_config, transport=httpx.MockTransport(handler))
        with pytest.raises(LLMAuthError):
            list(client.stream([{"role": "user", "content": "hi"}]))
        assert call_count == 1

    def test_success_no_retry(self, fast_config):
        call_count = 0

        def handler(request):
            nonlocal call_count
            call_count += 1
            content = b"".join(_sse_lines("ok"))
            return httpx.Response(200, content=content, headers={"Content-Type": "text/event-stream"})

        client = OpenAICompatClient(fast_config, transport=httpx.MockTransport(handler))
        chunks = list(client.stream([{"role": "user", "content": "hi"}]))
        assert any(c.finish_reason for c in chunks)
        assert call_count == 1


# ── astream() retry tests ────────────────────────────────────────────


class TestAstreamRetry:
    @pytest.mark.asyncio
    async def test_429_retries_then_succeeds(self, fast_config):
        call_count = 0

        def handler(request):
            nonlocal call_count
            call_count += 1
            if call_count < 3:
                return httpx.Response(429, json={"error": {"message": "rate limit"}})
            content = b"".join(_sse_lines("hello async"))
            return httpx.Response(200, content=content, headers={"Content-Type": "text/event-stream"})

        client = OpenAICompatClient(fast_config, transport=httpx.MockTransport(handler))
        chunks = []
        async for chunk in client.astream([{"role": "user", "content": "hi"}]):
            chunks.append(chunk)
        assert any(c.finish_reason for c in chunks)
        assert call_count == 3

    @pytest.mark.asyncio
    async def test_429_exhausted_raises_rate_limit(self, fast_config):
        call_count = 0

        def handler(request):
            nonlocal call_count
            call_count += 1
            return httpx.Response(429, json={"error": {"message": "rate limit"}})

        client = OpenAICompatClient(fast_config, transport=httpx.MockTransport(handler))
        with pytest.raises(LLMRateLimitError):
            async for _ in client.astream([{"role": "user", "content": "hi"}]):
                pass
        assert call_count == 3


# ── mid-stream no-retry tests ────────────────────────────────────────


class TestStreamMidStreamNoRetry:
    """Verify stream() does NOT retry after first chunk is yielded.

    Once `started=True` is set, any further transport error must propagate
    as LLMError to the caller (typically raising a mid-stream error that
    the agent loop surfaces to the user).
    """

    def test_transport_error_after_first_chunk_does_not_retry(self, fast_config):
        # First chunk (a valid SSE delta) followed by disconnect
        first_chunk = b'data: {"choices": [{"delta": {"content": "hi"}, "finish_reason": null}]}\n\n'

        class FailingTransport(httpx.BaseTransport):
            def __init__(self):
                self.calls = 0

            def handle_request(self, request: httpx.Request) -> httpx.Response:
                self.calls += 1

                class _RaisingBody(httpx.SyncByteStream):
                    def __iter__(self):
                        yield first_chunk
                        raise httpx.RemoteProtocolError(
                            "simulated mid-stream disconnect"
                        )

                    def close(self):
                        pass

                return httpx.Response(
                    200,
                    headers={"Content-Type": "text/event-stream"},
                    stream=_RaisingBody(),
                )

        transport = FailingTransport()
        client = OpenAICompatClient(fast_config, transport=transport)

        from agentnodes.foundation.llm import LLMError
        with pytest.raises(LLMError):
            for _chunk in client.stream([{"role": "user", "content": "hi"}]):
                pass

        # Critical assertion: only ONE request was made (no retry after
        # first chunk yielded).
        assert transport.calls == 1

    def test_timeout_after_first_chunk_preserves_partial_output_without_retry(self, fast_config):
        requests = 0

        class TimedOutBody(httpx.SyncByteStream):
            def __iter__(self):
                yield b'data: {"choices":[{"delta":{"content":"partial"},"finish_reason":null}]}\n\n'
                raise httpx.ReadTimeout("stream timed out")

        def handler(request):
            nonlocal requests
            requests += 1
            return httpx.Response(200, stream=TimedOutBody())

        client = OpenAICompatClient(fast_config, transport=httpx.MockTransport(handler))
        chunks = client.stream([{"role": "user", "content": "hi"}])
        assert next(chunks).delta_content == "partial"
        with pytest.raises(LLMTimeoutError):
            next(chunks)
        assert requests == 1

    @pytest.mark.asyncio
    async def test_atransport_error_after_first_chunk_does_not_retry(self, fast_config):
        first_chunk = b'data: {"choices": [{"delta": {"content": "hi"}, "finish_reason": null}]}\n\n'

        class FailingAsyncTransport(httpx.AsyncBaseTransport):
            def __init__(self):
                self.calls = 0

            async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
                self.calls += 1

                class _RaisingAsyncBody(httpx.AsyncByteStream):
                    async def __aiter__(self):
                        yield first_chunk
                        raise httpx.RemoteProtocolError(
                            "simulated mid-stream async disconnect"
                        )

                    async def aclose(self):
                        pass

                return httpx.Response(
                    200,
                    headers={"Content-Type": "text/event-stream"},
                    stream=_RaisingAsyncBody(),
                )

        transport = FailingAsyncTransport()
        client = OpenAICompatClient(fast_config, transport=transport)

        from agentnodes.foundation.llm import LLMError
        with pytest.raises(LLMError):
            async for _ in client.astream([{"role": "user", "content": "hi"}]):
                pass

        assert transport.calls == 1


# ── P1-08：finish 帧之后的 usage 帧不得被丢弃 ───────────────────────


def _sse_with_trailing_usage(content: str = "hello") -> list[bytes]:
    """OpenAI include_usage 形态：finish 帧之后还有一条 usage-only 帧。"""
    finish = {"choices": [{"delta": {"content": content}, "finish_reason": "stop"}]}
    usage = {
        "choices": [],
        "usage": {"prompt_tokens": 7, "completion_tokens": 3, "total_tokens": 10},
    }
    return [
        f"data: {_json(finish)}\n\n".encode(),
        f"data: {_json(usage)}\n\n".encode(),
        b"data: [DONE]\n\n",
    ]


class TestStreamUsageFrame:
    """P1-08：流式响应在 finish 帧之后的 usage 帧必须被读到并挂到末帧。"""

    def test_sync_stream_keeps_trailing_usage(self, fast_config):
        content = b"".join(_sse_with_trailing_usage("hello"))

        def handler(request):
            return httpx.Response(
                200, content=content, headers={"Content-Type": "text/event-stream"}
            )

        client = OpenAICompatClient(fast_config, transport=httpx.MockTransport(handler))
        chunks = list(client.stream([{"role": "user", "content": "hi"}]))
        assert [c.delta_content for c in chunks if c.delta_content] == ["hello"]
        assert chunks[-1].finish_reason == "stop"
        assert chunks[-1].usage == {
            "prompt_tokens": 7, "completion_tokens": 3, "total_tokens": 10,
        }

    def test_sync_consumer_breaking_on_finish_reason_still_sees_usage(self, fast_config):
        """消费端（loop/stream.py）在 finish_reason 处 break——用量必须同帧到达。"""
        content = b"".join(_sse_with_trailing_usage("hi"))

        def handler(request):
            return httpx.Response(
                200, content=content, headers={"Content-Type": "text/event-stream"}
            )

        client = OpenAICompatClient(fast_config, transport=httpx.MockTransport(handler))
        seen_usage = None
        for chunk in client.stream([{"role": "user", "content": "hi"}]):
            if chunk.usage:
                seen_usage = chunk.usage
            if chunk.finish_reason:
                break
        assert seen_usage == {
            "prompt_tokens": 7, "completion_tokens": 3, "total_tokens": 10,
        }

    @pytest.mark.asyncio
    async def test_async_stream_keeps_trailing_usage(self, fast_config):
        content = b"".join(_sse_with_trailing_usage("hello"))

        def handler(request):
            return httpx.Response(
                200, content=content, headers={"Content-Type": "text/event-stream"}
            )

        client = OpenAICompatClient(fast_config, transport=httpx.MockTransport(handler))
        chunks = []
        async for chunk in client.astream([{"role": "user", "content": "hi"}]):
            chunks.append(chunk)
        assert [c.delta_content for c in chunks if c.delta_content] == ["hello"]
        assert chunks[-1].finish_reason == "stop"
        assert chunks[-1].usage == {
            "prompt_tokens": 7, "completion_tokens": 3, "total_tokens": 10,
        }

    def test_done_sentinel_does_not_override_tool_calls_finish_reason(self, fast_config):
        """[DONE] 解析出的 finish_reason=stop 不得覆盖真实的 tool_calls。"""
        finish = {
            "choices": [{
                "delta": {"tool_calls": [{
                    "index": 0, "id": "c1", "type": "function",
                    "function": {"name": "f", "arguments": "{}"},
                }]},
                "finish_reason": "tool_calls",
            }]
        }
        content = b"".join([
            f"data: {_json(finish)}\n\n".encode(),
            b"data: [DONE]\n\n",
        ])

        def handler(request):
            return httpx.Response(
                200, content=content, headers={"Content-Type": "text/event-stream"}
            )

        client = OpenAICompatClient(fast_config, transport=httpx.MockTransport(handler))
        chunks = list(client.stream([{"role": "user", "content": "hi"}]))
        assert chunks[-1].finish_reason == "tool_calls"
        assert chunks[-1].delta_tool_calls


# ── P1-09：非流式入口捕获传输层错误（与流式同口径）──────────────────


class TestChatTransportErrorRetry:
    @pytest.mark.parametrize("error_type", [httpx.ConnectError, httpx.RemoteProtocolError])
    def test_chat_retries_transport_error_then_raises_llm_transport_error(
        self, fast_config, error_type
    ):
        requests = 0

        def handler(request):
            nonlocal requests
            requests += 1
            raise error_type("connection dropped", request=request)

        client = OpenAICompatClient(fast_config, transport=httpx.MockTransport(handler))
        with pytest.raises(LLMTransportError):
            client.chat([{"role": "user", "content": "hi"}])
        assert requests == 3

    def test_chat_transport_error_recovers_on_retry(self, fast_config):
        calls = 0

        def handler(request):
            nonlocal calls
            calls += 1
            if calls == 1:
                raise httpx.ConnectError("refused", request=request)
            return httpx.Response(200, json=_ok_chat_response())

        client = OpenAICompatClient(fast_config, transport=httpx.MockTransport(handler))
        resp = client.chat([{"role": "user", "content": "hi"}])
        assert resp.content == "hello"
        assert calls == 2

    @pytest.mark.asyncio
    async def test_achat_retries_transport_error_then_raises_llm_transport_error(
        self, fast_config
    ):
        requests = 0

        def handler(request):
            nonlocal requests
            requests += 1
            raise httpx.ConnectError("connection dropped", request=request)

        client = OpenAICompatClient(fast_config, transport=httpx.MockTransport(handler))
        with pytest.raises(LLMTransportError):
            await client.achat([{"role": "user", "content": "hi"}])
        assert requests == 3

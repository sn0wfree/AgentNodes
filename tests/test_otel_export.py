"""Tests for the optional OTel export bridge (阶段 6 批③ · G10).

锁定五件事（对应设计 §5.4 的五条验收）：

1. **关闭零 import**：开关默认关 ⇒ 本包 import 后 `sys.modules` 里没有
   `opentelemetry`，且 `span()` 期间**一次 import 尝试都没有**（用
   `sys.meta_path` 钩子记录，安装与否都成立）。
2. **未装 SDK 不崩**：开关开 + 无 SDK ⇒ 一条 warning + 降级空壳（真环境路径）。
3. **属性白名单**：正文类键名 / 容器 / None 一律不发；字符串截断。
4. **三处接缝**：turn / llm_call / tool_call 三个 span 各自带对属性，嵌套时
   走 `start_as_current_span`（父子关系由 OTel 的 context 决定）。
5. **观测层永不连累业务**：tracer 抛异常、业务体抛异常，都不能被这个模块改写。
"""

from __future__ import annotations

import logging
import sys

import pytest

from agentnodes.foundation.config.settings import EnvConfig
from agentnodes.foundation.observability import otel
from agentnodes.kernel.agent.tools.core import BaseTool, ToolError

OTEL_LOGGER = "agentnodes.foundation.observability.otel"


def _sdk_available() -> bool:
    """用 **包元数据** 判 [otel] extra 装没装。

    不能用 ``importlib.util.find_spec("opentelemetry.sdk")``：对带点的名字，
    find_spec 会先把父包 import 进来——那会在模块导入期污染 sys.modules，
    让「关闭态零 import」那条用例永远只能 skip（自己把自己测废）。
    """
    try:
        from importlib.metadata import version

        version("opentelemetry-sdk")
        return True
    except Exception:  # noqa: BLE001 - 未装 / 元数据缺失都算「没装」
        return False


# ── 假 tracer（不需要安装任何依赖照样测结构）──────────────────────────


class _FakeSpan:
    def __init__(self, tracer: "_FakeTracer", name: str, attributes) -> None:
        self.tracer = tracer
        self.name = name
        self.attributes = dict(attributes or {})
        self.parent = tracer.current
        self.ended = False
        self.error = False

    def set_attribute(self, key, value):
        self.attributes[key] = value

    def set_attributes(self, attributes):
        self.attributes.update(attributes)

    def is_recording(self) -> bool:
        return True


class _FakeTracer:
    """只实现 `start_as_current_span`——本模块唯一允许使用的 API。

    如果实现里有人改用 `start_span`（不进 context，父子关系会断），
    这里会直接 AttributeError。
    """

    def __init__(self) -> None:
        self.current: _FakeSpan | None = None
        self.spans: list[_FakeSpan] = []
        self.calls: list[str] = []
        self.fail_on_start = False

    def start_as_current_span(self, name, attributes=None):
        self.calls.append(name)
        if self.fail_on_start:
            raise RuntimeError("tracer exploded")
        tracer = self

        class _CM:
            span: _FakeSpan | None = None

            def __enter__(self_inner):
                self_inner.span = _FakeSpan(tracer, name, attributes)
                tracer.spans.append(self_inner.span)
                tracer.current = self_inner.span
                return self_inner.span

            def __exit__(self_inner, exc_type, exc, tb):
                span = self_inner.span
                assert span is not None
                if exc_type is not None:
                    span.error = True
                span.ended = True
                tracer.current = span.parent
                return False

        return _CM()


class _ImportBlocker:
    """记录（并被 Python 询问）是否有 opentelemetry 的 import 尝试。"""

    def __init__(self) -> None:
        self.attempts: list[str] = []

    def find_spec(self, name, path=None, target=None):  # noqa: ARG002
        if name == "opentelemetry" or name.startswith("opentelemetry."):
            self.attempts.append(name)
        return None


@pytest.fixture(autouse=True)
def _clean_otel_state(monkeypatch):
    """每个用例前后都清掉 tracer 缓存与三个 env（状态是进程级的）。"""
    otel._reset_state()
    for name in (
        "AGENTNODES_OTEL_ENABLED",
        "AGENTNODES_OTEL_SERVICE_NAME",
        "AGENTNODES_OTEL_ENDPOINT",
    ):
        monkeypatch.delenv(name, raising=False)
    yield
    otel._reset_state()


def _enable(monkeypatch) -> None:
    monkeypatch.setenv("AGENTNODES_OTEL_ENABLED", "1")


# ── 1. 关闭态：零 import、零成本 ─────────────────────────────────────


def test_disabled_by_default():
    assert otel.is_enabled() is False


@pytest.mark.parametrize("value", ["1", "true", "TRUE", "yes", "on"])
def test_enabled_flag_truthy(monkeypatch, value):
    monkeypatch.setenv("AGENTNODES_OTEL_ENABLED", value)
    assert otel.is_enabled() is True


@pytest.mark.parametrize("value", ["0", "false", "", "off", "nope"])
def test_enabled_flag_falsey(monkeypatch, value):
    monkeypatch.setenv("AGENTNODES_OTEL_ENABLED", value)
    assert otel.is_enabled() is False


def test_disabled_never_attempts_opentelemetry_import():
    """关闭态：`span()` 期间**零 import 尝试**（不 import 也不建对象）。

    **为什么不断言 `sys.modules`**：本机 site-packages 的 `langsmith` 在
    自己的 client 里 `from opentelemetry.sdk.trace import ...`（它 try/except
    包着），只要 import 了 agentnodes 的任一上游，`opentelemetry` 这个顶
    层包就已经在 sys.modules 里了——那是第三方依赖的行为，不是本模块的。
    能证明「本模块没碰」的判据只有一个：**这段窗口里没有任何 import 尝试**。
    """
    blocker = _ImportBlocker()
    sys.meta_path.insert(0, blocker)
    try:
        assert otel.is_enabled() is False
        for _ in range(3):
            with otel.span("agent.turn", session_id="s1") as handle:
                handle.set_attribute("ignored", 1)
    finally:
        sys.meta_path.remove(blocker)

    assert blocker.attempts == [], f"关闭态仍尝试 import: {blocker.attempts}"


def test_disabled_span_is_noop_handle():
    with otel.span("agent.turn", session_id="s1") as handle:
        assert handle.is_recording() is False
        handle.set_attribute("x", 1)          # 不抛
        handle.set_attributes({"y": 2})       # 不抛
        handle.add_event("e")                 # 不抛


# ── 2. 开关开但没装 SDK：一条 warning + 降级 ─────────────────────────


@pytest.mark.skipif(_sdk_available(), reason="SDK 已安装，走不到「未装」分支")
def test_enabled_without_sdk_warns_once_and_degrades(monkeypatch, caplog):
    _enable(monkeypatch)
    with caplog.at_level(logging.WARNING, logger=OTEL_LOGGER):
        for _ in range(3):
            with otel.span("agent.turn", session_id="s1") as handle:
                assert handle.is_recording() is False
    warnings = [r for r in caplog.records if "not installed" in r.getMessage()]
    assert len(warnings) == 1, "未装 SDK 只该报一次，不能每次 span 都刷"


def test_shutdown_without_provider_is_noop():
    otel.shutdown()  # 不抛、不建对象


# ── 3. 配置登记（新增开关必须有真消费者）────────────────────────────


def test_env_declarations_registered():
    table = EnvConfig.ENV_TABLE
    enabled = table["AGENTNODES_OTEL_ENABLED"]
    assert enabled.default is False
    assert enabled.domain == "log"
    assert table["AGENTNODES_OTEL_SERVICE_NAME"].default == "agentnodes"
    assert table["AGENTNODES_OTEL_ENDPOINT"].default == ""


def test_env_defaults_take_effect_when_unset():
    assert otel.is_enabled() is False
    # 未设 endpoint ⇒ _make_processors 走 console 分支（这里只验不抛）
    assert callable(otel._make_processors)


# ── 4. 属性白名单（隐私面）──────────────────────────────────────────


def test_sanitize_drops_payload_keys_and_non_scalars():
    cleaned = otel._sanitize_attrs({
        "system_prompt": "sk-live-abcdef",
        "tools_schema": "[]",
        "prompt": "hi",
        "messages": [{"role": "user", "content": "hi"}],
        "content": "hi",
        "args": {"path": "x"},
        "result": "ok",
        "text": "hi",
        "body": "hi",
        "payload": "hi",
        # 该留的
        "system_prompt_hash": "0f1e2d3c4b5a6978",
        "tools_count": 21,
        "ok": True,
        "duration_ms": 1.25,
        "none": None,
        "nested": {"a": 1},
        "long": "x" * 500,
    })
    assert set(cleaned) == {
        "system_prompt_hash", "tools_count", "ok", "duration_ms", "long",
    }
    assert cleaned["system_prompt_hash"] == "0f1e2d3c4b5a6978"
    assert cleaned["duration_ms"] == 1.25
    assert len(cleaned["long"]) == otel._MAX_ATTR_STR


def test_secret_never_reaches_export(monkeypatch):
    _enable(monkeypatch)
    tracer = _FakeTracer()
    monkeypatch.setattr(otel, "_ensure_tracer", lambda: tracer)

    secret = "sk-live-DEADBEEF0123456789"
    with otel.span(
        "agent.llm_call",
        system_prompt=secret,
        tools_schema=secret,
        prompt=secret,
        system_prompt_hash="abc123",
    ):
        pass

    span = tracer.spans[0]
    assert secret not in repr(span.attributes)
    assert "system_prompt_hash" in span.attributes


# ── 5. span 生命周期（失败/异常都不许连累业务）──────────────────────


def test_span_uses_start_as_current_span_and_nests(monkeypatch):
    _enable(monkeypatch)
    tracer = _FakeTracer()
    monkeypatch.setattr(otel, "_ensure_tracer", lambda: tracer)

    with otel.span("agent.turn", session_id="s1", mode="build"):
        with otel.span("agent.llm_call", iteration=1, tools_count=21):
            with otel.span("agent.tool_call", tool="echo"):
                pass

    assert tracer.calls == ["agent.turn", "agent.llm_call", "agent.tool_call"]
    turn, llm, tool = tracer.spans
    assert turn.parent is None
    assert llm.parent is turn
    assert tool.parent is llm
    assert all(s.ended for s in tracer.spans)
    assert turn.attributes == {"session_id": "s1", "mode": "build"}


def test_span_handle_sets_attributes_late(monkeypatch):
    _enable(monkeypatch)
    tracer = _FakeTracer()
    monkeypatch.setattr(otel, "_ensure_tracer", lambda: tracer)

    with otel.span("agent.tool_call", tool="echo") as handle:
        handle.set_attribute("ok", True)
        handle.set_attribute("duration_ms", 3.5)

    assert tracer.spans[0].attributes == {
        "tool": "echo", "ok": True, "duration_ms": 3.5,
    }


def test_span_reraises_body_exception_and_marks_error(monkeypatch):
    _enable(monkeypatch)
    tracer = _FakeTracer()
    monkeypatch.setattr(otel, "_ensure_tracer", lambda: tracer)

    with pytest.raises(ValueError):
        with otel.span("agent.turn", session_id="s1"):
            raise ValueError("boom")

    span = tracer.spans[0]
    assert span.ended is True
    assert span.error is True


def test_tracer_failure_does_not_break_business(monkeypatch, caplog):
    _enable(monkeypatch)
    tracer = _FakeTracer()
    tracer.fail_on_start = True
    monkeypatch.setattr(otel, "_ensure_tracer", lambda: tracer)

    with caplog.at_level(logging.WARNING, logger=OTEL_LOGGER):
        with otel.span("agent.turn", session_id="s1") as handle:
            assert handle.is_recording() is False
    assert any("start span" in r.getMessage() for r in caplog.records)


def test_shutdown_flushes_provider_once(monkeypatch):
    _enable(monkeypatch)
    calls: list[str] = []

    class _Provider:
        def shutdown(self):
            calls.append("shutdown")

    tracer = _FakeTracer()
    monkeypatch.setattr(otel, "_ensure_tracer", lambda: tracer)
    otel._STATE["provider"] = _Provider()

    otel.shutdown()
    otel.shutdown()          # 第二次已经没有 provider
    assert calls == ["shutdown"]


# ── 6. 三处接缝 ──────────────────────────────────────────────────────


class _EchoTool(BaseTool):
    name = "echo"
    parameters = {}

    def execute(self, **kwargs) -> str:  # noqa: ARG002
        return "fine"


class _BadTool(BaseTool):
    name = "bad"
    parameters = {}

    def execute(self, **kwargs) -> str:  # noqa: ARG002
        raise ToolError("nope")


def test_tool_invoke_emits_span_with_ok_and_duration(monkeypatch):
    _enable(monkeypatch)
    tracer = _FakeTracer()
    monkeypatch.setattr(otel, "_ensure_tracer", lambda: tracer)

    assert _EchoTool().invoke({}) == "fine"

    span = tracer.spans[0]
    assert span.name == "agent.tool_call"
    assert span.attributes["tool"] == "echo"
    assert span.attributes["ok"] is True
    assert span.attributes["duration_ms"] >= 0


def test_tool_error_envelope_marks_ok_false(monkeypatch):
    """tool_errors 会把 ToolError 吞成错误信封 ⇒ ok 必须由结果本身判定。"""
    _enable(monkeypatch)
    tracer = _FakeTracer()
    monkeypatch.setattr(otel, "_ensure_tracer", lambda: tracer)

    out = _BadTool().invoke({})
    assert out.startswith('{"status": "error"')

    span = tracer.spans[0]
    assert span.attributes["ok"] is False


def test_llm_request_emits_hashes_without_prompt(monkeypatch):
    _enable(monkeypatch)
    tracer = _FakeTracer()
    monkeypatch.setattr(otel, "_ensure_tracer", lambda: tracer)

    from agentnodes.kernel.agent.telemetry.agent_telemetry import trace_llm_request

    emitted: list[tuple[str, dict]] = []

    class _Loop:
        session_id = "sess-1"

        def _emit(self, event_type, data):
            emitted.append((event_type, data))

    messages = [
        {"role": "system", "content": "sk-live-SYSTEMSECRET"},
        {"role": "user", "content": "hi"},
    ]
    trace_llm_request(_Loop(), messages, 2, tools=[{"type": "function"}])

    span = tracer.spans[0]
    assert span.name == "agent.llm_call"
    assert span.attributes["iteration"] == 2
    assert span.attributes["session_id"] == "sess-1"
    assert span.attributes["tools_count"] == 1
    for key in ("system_prompt_hash", "tools_hash", "history_hash", "ctx_hash_id"):
        assert key in span.attributes
    assert not (set(span.attributes) & otel._PAYLOAD_KEYS)
    assert "SYSTEMSECRET" not in repr(span.attributes)
    # 事件侧照旧：llm_request 仍然发出去（span 不替代事件）
    assert [e for e, _ in emitted] == ["context.breakdown", "llm_request"]


async def test_turn_wrapper_emits_span(monkeypatch):
    _enable(monkeypatch)
    tracer = _FakeTracer()
    monkeypatch.setattr(otel, "_ensure_tracer", lambda: tracer)

    from agentnodes.apps.chat import send_turn as st

    async def _stub(inp, deps):  # noqa: ARG001
        return st.SendTurnResult(accepted=True, message_id="m1")

    monkeypatch.setattr(st, "_send_turn_body", _stub)

    result = await st.send_turn(
        st.SendTurnInput(session_id="sess-1", content="hi", mode="plan"), None,
    )

    assert result.accepted is True
    span = tracer.spans[0]
    assert span.name == "agent.turn"
    assert span.attributes["session_id"] == "sess-1"
    assert span.attributes["mode"] == "plan"
    assert span.attributes["receipt_only"] is False
    # 没有绑定 trace ContextVar ⇒ 不带 trace_id 属性（None 被丢）
    assert "trace_id" not in span.attributes


# ── 7. 真 SDK 集成（装了 [otel] extra 才跑）──────────────────────────


@pytest.mark.skipif(not _sdk_available(), reason="需要 opentelemetry-sdk（[otel] extra）")
def test_real_sdk_records_parented_spans(monkeypatch, capsys):
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
        InMemorySpanExporter,
    )

    exporter = InMemorySpanExporter()
    monkeypatch.setattr(
        otel, "_make_processors", lambda: [SimpleSpanProcessor(exporter)],
    )
    _enable(monkeypatch)
    otel._reset_state()

    with otel.span("agent.turn", session_id="s1"):
        with otel.span("agent.tool_call", tool="echo") as handle:
            handle.set_attribute("ok", True)
    otel.shutdown()

    spans = exporter.get_finished_spans()
    assert [s.name for s in spans] == ["agent.tool_call", "agent.turn"]
    child, parent = spans
    assert child.parent is not None
    assert child.parent.span_id == parent.context.span_id
    assert child.attributes["tool"] == "echo"
    otel._reset_state()

"""Observability - trace context + structured logging + event vocabulary.

阶段 6 批③（G10）：新增可选 OTel 导出层 ``otel``（默认关、未装 SDK 时 no-op）。
这里只把三个入口抬到包面（``span`` / ``is_enabled`` / ``shutdown``）——它们是
「薄桥」的全部对外契约，也是一道显式的**可选性**声明：本包被 import 时
不会因此 import ``opentelemetry``。
"""

from agentnodes.foundation.observability.event_vocab import (
    LLM_REQUEST_STRIP_FIELDS,
    SUMMARY_EVENT_TYPES,
    strip_llm_request_fields,
)
from agentnodes.foundation.observability.logging_setup import (
    DEFAULT_TEXT_FORMAT,
    configure_logging,
    dual_log,
    resolve_level,
    timed_deco,
)
from agentnodes.foundation.observability.otel import (
    is_enabled,
    shutdown,
    span,
)
from agentnodes.foundation.observability.trace import (
    JsonFormatter,
    TraceFilter,
    bind_trace,
    get_trace_context,
    new_trace_id,
    setup_trace_logging,
)

__all__ = [
    "DEFAULT_TEXT_FORMAT",
    "JsonFormatter",
    "LLM_REQUEST_STRIP_FIELDS",
    "SUMMARY_EVENT_TYPES",
    "TraceFilter",
    "bind_trace",
    "configure_logging",
    "dual_log",
    "get_trace_context",
    "is_enabled",
    "new_trace_id",
    "resolve_level",
    "setup_trace_logging",
    "shutdown",
    "span",
    "strip_llm_request_fields",
    "timed_deco",
]

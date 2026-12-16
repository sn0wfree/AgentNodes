"""可选 OTel 导出层（阶段 6 批③ · G10 薄桥）。

**定位：导出视图，不是事实源。** ``event_log`` 仍是唯一事实源（``EventStore`` +
``EventType`` 注册表 + hash 指纹）；本模块只把三个**既有接缝**映射成 span：

| span | 包住 | 位置 |
|---|---|---|
| ``agent.turn`` | 一次 chat 发送 | ``apps/chat/send_turn.py`` |
| ``agent.llm_call`` | 一次 LLM 请求信封 | ``kernel/agent/telemetry/agent_telemetry.py`` |
| ``agent.tool_call`` | 一次工具执行 | ``kernel/agent/tools/core.py::BaseTool.invoke`` |

三条硬约束（任何一条破了就不算「薄桥」）：

1. **默认关**（``AGENTNODES_OTEL_ENABLED`` 默认 false）。关闭时 ``span()`` 直接
   yield 空壳——**不 import opentelemetry、不建对象**（``tests/test_otel_export.py``
   用 meta_path 钩子断言「关闭期零 import 尝试」）。
2. **依赖是可选 extra**（``pyproject.toml`` 的 ``[project.optional-dependencies].otel``）。
   启用但未装 SDK ⇒ **一条 warning + 降级 no-op，绝不抛**；导出器自身出错也
   不许把异常带回调用方（观测层坏了不能掀翻 agent 循环）。
3. **属性白名单**。只允许标量（str / int / float / bool），并且：
   - 正文类键名（``system_prompt`` / ``tools_schema`` / ``prompt`` / ``messages`` /
     ``content`` / ``args`` / ``result`` / ``text``）**直接丢弃**；
   - 字符串截断到 ``_MAX_ATTR_STR``；容器（list/dict）一律丢弃——它们可能装正文。

   先例是 ``event_vocab.LLM_REQUEST_STRIP_FIELDS``（同样剥 ``system_prompt`` /
   ``tools_schema``）：事件侧已经这么做过，span 侧照同一口径。

**为什么不自建全局 TracerProvider**：``provider.get_tracer(...)`` 只服务本模块的
三个接缝，不调 ``trace.set_tracer_provider``——后者是进程级单例，宿主（用户自己
接的 OTel 栈）先设过就会冲突。层级关系仍成立：``start_as_current_span`` 用的是
OTel 的 context（contextvars），与「全局 provider 是谁」无关。

**本批不做的**（避免语义层扩写）：
- 不把事件词汇映射成 span event（``SUMMARY_EVENT_TYPES`` 17 类映射表是现成的，
  但那是另一个决定，见设计 §3.5「本阶段不做」）；
- 不给 LLM span 测 provider 往返时长（那是 ``loop/core.py`` 的批④ 面）；
  ``agent.llm_call`` 的属性只有 hash / 计数，时长 = 请求信封构造耗时。
"""

from __future__ import annotations

import logging
import sys
from contextlib import contextmanager
from typing import Any, Iterator

from agentnodes.foundation.config.settings import EnvConfig

logger = logging.getLogger(__name__)

__all__ = ["is_enabled", "span", "shutdown"]

#: 属性里的字符串上限——hash 是 16 字符、id 是 12~36 字符，120 足够，
#: 又不至于让一段意外传入的正文整段进导出记录。
_MAX_ATTR_STR = 120

#: 正文类键名黑名单（与 event_vocab.LLM_REQUEST_STRIP_FIELDS 同口径）。
#: 命中即丢弃，**不截断**——截断后的正文片段一样是泄密。
_PAYLOAD_KEYS = frozenset({
    "system_prompt",
    "tools_schema",
    "prompt",
    "messages",
    "content",
    "args",
    "result",
    "text",
    "body",
    "payload",
})

#: 进程级状态。``tracer`` 缓存的是本模块自己 provider 的 tracer（不是全局的）。
_STATE: dict[str, Any] = {"tracer": None, "provider": None, "warned": False}


# ── 空壳（关闭 / 未装时的唯一出口）────────────────────────────────────

class _NoopSpan:
    """与 ``opentelemetry.trace.Span`` 的最小交集，全部 no-op。

    调用点写 ``if is_enabled(): ...`` 会把开关判断散到三个接缝里；统一
    yield 一个空壳，调用点就不用关心开关——这是「关闭期零成本」的实现方式。
    """

    __slots__ = ()

    def set_attribute(self, key: str, value: Any) -> None:
        return None

    def set_attributes(self, attributes: dict[str, Any]) -> None:
        return None

    def add_event(self, name: str, attributes: dict[str, Any] | None = None) -> None:
        return None

    def is_recording(self) -> bool:
        return False


_NOOP = _NoopSpan()


# ── 开关与属性净化 ───────────────────────────────────────────────────

def is_enabled() -> bool:
    """``AGENTNODES_OTEL_ENABLED``（默认 false）。

    每次现读 env（不缓存）：单次成本是一次 ENV_TABLE 查表 + 一次 environ
    读取，而「测试里现改现生效」比省这一微秒重要。
    """
    return bool(EnvConfig.current().get_bool("AGENTNODES_OTEL_ENABLED", False))


def _sanitize_attrs(attrs: dict[str, Any]) -> dict[str, Any]:
    """只留标量、丢正文、截断长串。见模块 docstring 第 3 条。"""
    out: dict[str, Any] = {}
    for key, value in attrs.items():
        if not key or key in _PAYLOAD_KEYS:
            continue
        if value is None:
            continue
        if isinstance(value, bool) or isinstance(value, (int, float)):
            out[key] = value
        elif isinstance(value, str):
            out[key] = value[:_MAX_ATTR_STR]
        # 其它类型（list / dict / 对象）一律丢弃：可能是整段正文
    return out


# ── provider / tracer 惰性装配 ───────────────────────────────────────

def _warn_unavailable(what: str) -> None:
    """一条 warning，进程内只报一次（逐次 span 刷 warning 会淹掉日志）。"""
    if _STATE["warned"]:
        return
    _STATE["warned"] = True
    logger.warning(
        "otel: %s not installed - span export disabled "
        "(AGENTNODES_OTEL_ENABLED=1 needs the [otel] extra)",
        what,
    )


def _make_processors() -> list[Any]:
    """导出器选择：console 打底，配了 endpoint 才走 OTLP。

    设计 Q5 的裁决是「console 打底 + OTLP 配置可选」：没 endpoint 时把 span
    打到 stdout，便于本地调试；配了 endpoint 就走 HTTP OTLP。OTLP 导出器
    装不上（只装了 api/sdk）时退回 console 并留一条 warning——不静默丢数据。
    """
    endpoint = EnvConfig.current().get_str("AGENTNODES_OTEL_ENDPOINT", "") or ""
    try:
        from opentelemetry.sdk.trace.export import (
            BatchSpanProcessor,
            ConsoleSpanExporter,
            SimpleSpanProcessor,
        )
    except Exception:  # noqa: BLE001 - 缺 sdk：调用方已判过，这里只兜底
        return []
    if not endpoint:
        return [SimpleSpanProcessor(ConsoleSpanExporter())]
    try:
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import (
            OTLPSpanExporter,
        )

        return [BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint))]
    except Exception:  # noqa: BLE001 - 缺 otlp extra：退回 console，不丢 span
        logger.warning(
            "otel: OTLP exporter unavailable; falling back to console exporter",
            exc_info=True,
        )
        return [SimpleSpanProcessor(ConsoleSpanExporter())]


def _build_provider() -> Any | None:
    """建 TracerProvider（console / OTLP）+ resource service.name。

    返回 None 表示「装不上」——调用方据此降级为 no-op。
    """
    try:
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
    except Exception:  # noqa: BLE001 - 未装 [otel] extra 的正常路径
        _warn_unavailable("opentelemetry-sdk")
        return None

    service_name = (
        EnvConfig.current().get_str("AGENTNODES_OTEL_SERVICE_NAME", "agentnodes")
        or "agentnodes"
    )
    try:
        provider = TracerProvider(
            resource=Resource.create({"service.name": service_name})
        )
        for processor in _make_processors():
            provider.add_span_processor(processor)
    except Exception:  # noqa: BLE001 - 装配失败：观测层不许连累宿主
        logger.warning("otel: tracer provider init failed; export disabled",
                       exc_info=True)
        return None
    return provider


def _ensure_tracer() -> Any | None:
    """惰性装配并缓存 tracer（进程内一次）。"""
    if _STATE["tracer"] is not None:
        return _STATE["tracer"]
    try:
        from opentelemetry import trace as _otel_trace  # noqa: F401 - 仅探活 api
    except Exception:  # noqa: BLE001 —— opentelemetry-api 未安装或导入失败：按不可用降级并继续运行
        _warn_unavailable("opentelemetry-api")
        return None
    provider = _build_provider()
    if provider is None:
        return None
    try:
        tracer = provider.get_tracer("agentnodes")
    except Exception:  # noqa: BLE001 —— 获取 tracer 失败只 warning 并禁用导出：观测不可用不阻断业务
        logger.warning("otel: get_tracer failed; export disabled", exc_info=True)
        return None
    _STATE["provider"] = provider
    _STATE["tracer"] = tracer
    return tracer


# ── 对外出口 ─────────────────────────────────────────────────────────

@contextmanager
def span(name: str, **attrs: Any) -> Iterator[Any]:
    """开一个 span 作为「当前 span」；关闭/未装时 yield 空壳。

    用 ``start_as_current_span`` 而不是 ``start_span``：前者把它设为当前
    context 的 span，嵌套调用才有父子关系（turn → llm_call → tool_call）。

    **telemetry 永远不许把异常带回业务**：``start_as_current_span`` 建不起来
    （provider 坏 / 导出器坏）就降级空壳；关闭 span 出错只记 debug。业务体
    自己的异常在 ``except BaseException`` 分支里**原样重抛**，并交给
    ``__exit__` 让 span 记下 ERROR 状态。
    """
    if not is_enabled():
        yield _NOOP
        return
    tracer = _ensure_tracer()
    if tracer is None:
        yield _NOOP
        return
    try:
        cm = tracer.start_as_current_span(name, attributes=_sanitize_attrs(attrs))
        handle = cm.__enter__()
    except Exception:  # noqa: BLE001 - 建 span 失败：业务照跑
        logger.warning("otel: start span %r failed; continuing without it",
                       name, exc_info=True)
        yield _NOOP
        return
    try:
        yield handle
    except BaseException:
        try:
            cm.__exit__(*sys.exc_info())
        except Exception:  # noqa: BLE001 - otel span 收尾失败只 debug：不许盖掉原异常并继续重抛
            logger.debug("otel: closing span %r failed", name, exc_info=True)
        raise
    else:
        try:
            cm.__exit__(None, None, None)
        except Exception:  # noqa: BLE001 —— 正常路径 otel span 收尾失败只 debug：关闭观测不阻断业务
            logger.debug("otel: closing span %r failed", name, exc_info=True)


def shutdown() -> None:
    """进程退出前 flush（``BatchSpanProcessor`` 的 backlog）。

    没用过 / 未装 / 已关 → 纯 no-op。宿主在 lifespan 收尾调用一次即可。
    """
    provider = _STATE.get("provider")
    if provider is None:
        return
    try:
        provider.shutdown()
    except Exception:  # noqa: BLE001 - provider shutdown 失败只 debug：退出路径不许抛异常
        logger.debug("otel: provider shutdown failed", exc_info=True)
    finally:
        _STATE["provider"] = None
        _STATE["tracer"] = None


def _reset_state() -> None:
    """测试专用：清掉缓存的 tracer/provider/warned（不动 env、不建对象）。"""
    _STATE["tracer"] = None
    _STATE["provider"] = None
    _STATE["warned"] = False

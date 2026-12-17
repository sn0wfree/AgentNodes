"""rule_check 观测绑定 —— 规则判定挂到行为点上（基因系统仪表②）。

**它回答的问题**：这次会话里，某条规则（`rule_id`）在**哪个行为点**
上被判定过，判定结果是什么。

**为什么需要「两侧」（实测纠偏，不是设计偏好）**：

本仓真实 trace.jsonl 里**没有** `tool_call` 条目——
只有 `tool_result`（请求侧参数不在 trace 里）。
而规则判定大多要看**请求侧**（Bash 命令原文、编辑内容），
结果侧只有 preview。于是：

| 半边 | 来源 | 带什么 |
|---|---|---|
| 请求侧 | event_log 的 `tool_call` 事件 | tool + arguments + call_id + iter |
| 结果侧 | trace.jsonl 的 `tool_result` 条目 | tool + call_id + **`iteration`** |

**归一化**：trace 侧写的是 `iteration`，event 侧写的是 `iter`。
本模块读侧统一取 `iter`，**不改任何生产写入点**
（改 loop 写入点会牵动生命周期，属 R-014 的方案先行范围）。

**join 主键**：`call_id`（两侧都有）；`iter` 是辅助定位。

**它不做什么**：

- **不阻断**。regex 通道只记账——判定结论用于表达谱统计，
  阻断由 script 门禁（batch_gate）负责（M2 细则 §7 第 4 条）。
- **不伪造证据**。没有请求侧就只报「仅锚定到会话」的粗粒度结论，
  不猜 call_id。
- **不改 trace 写入点**、不新增存储（沿用 trace.jsonl，零平行账本）。

**层**：L3（kernel），与坐标系同带——观测侧与身份侧同层。
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from typing import Any, Iterable

from agentnodes.kernel.events.event_v2 import EventV2

logger = logging.getLogger(__name__)

#: 判定结果（四态，取自 M2 细则 §2）。
#: **「未触发」不是其中一态**——未触发就不落 rule_check 条目
#: （把它记成 uncertain 会污染遵守率的分母，M2 细则 §2 ★）。
VERDICTS: frozenset[str] = frozenset({"complied", "violated", "uncertain"})

#: 观测通道（与上游通道矩阵同名）。
CHANNELS: frozenset[str] = frozenset({"script", "regex", "judge", "human"})

#: trace 条目类型 → 归一化后的迭代键。
#: 实测：生产 loop 写 `iteration`（tools.py:349-355），
#: 而 `TraceWriter.write_tool_result` 写 `iter` 且无生产调用点。
#: 两个键都读，谁先到算谁——读侧归一，不动写入侧。
_ITER_KEYS: tuple[str, ...] = ("iter", "iteration")

__all__ = [
    "CHANNELS",
    "VERDICTS",
    "Anchor",
    "BehaviorPoint",
    "HitCounter",
    "RuleCheck",
    "build_rule_check",
    "flatten_events",
    "normalize_iter",
    "read_tool_calls",
    "read_tool_results",
]


def flatten_events(
    events: Iterable[EventV2 | dict[str, Any]],
) -> list[dict[str, Any]]:
    """把一个会话的账本事件摊平成归因条目。

    **三种入参形状**（生产主路径是第一种）：

    | 形状 | 来源 | 载荷取法 |
    |---|---|---|
    | ``EventV2`` | ``EventStore.replay()`` | ``event.data`` |
    | ``{"type": ..., "data": {...}}`` | 信封行 | ``data`` 键 |
    | ``{"type": ..., "data_json": "<json>"}`` | PlatformStore 账本行 | 解析 ``data_json`` |

    三者摊平后的形状一致：**载荷键 + ``type``**（信封/列的 ``type``
    优先于载荷内的同名键）。

    **账本行为什么要单独处理**：它的载荷在 ``data_json`` 列里，不在
    ``data`` 键里。此前 dict 分支只取 ``event.get("data", event)``，
    账本行会退回整行本身——载荷留在 ``data_json`` 字符串里没展开，
    产出缺 ``call_id`` 等字段的条目（**归因静默少算，比报错更难查**）。
    现在载荷损坏 / 类型不符 / 缺 ``type`` 列一律抛 ``ValueError``。
    """
    entries: list[dict[str, Any]] = []
    for event in events:
        if not isinstance(event, (EventV2, dict)):
            raise TypeError("event must be an EventV2 or a dictionary")
        kind = event.type if isinstance(event, EventV2) else event.get("type")
        if not isinstance(kind, str) or not kind:
            raise ValueError("event type must be a non-empty string")
        data = event.data if isinstance(event, EventV2) else _row_payload(event)
        if isinstance(data, str):
            data = json.loads(data)
        if not isinstance(data, dict):
            raise ValueError("event data must be an object")
        entries.append({**data, "type": kind})
    return entries


def _row_payload(row: dict[str, Any]) -> Any:
    """取出一行 dict 事件的载荷。

    - ``data_json`` 列（PlatformStore 账本行）→ 解析 JSON 载荷；
    - ``data`` 键（信封行）→ 原样；
    - 其余 → 整行即载荷（``type`` 之外的键都是载荷字段）。
    """
    if "data_json" in row:
        return _decode_ledger_payload(row["data_json"])
    return row.get("data", row)


def _decode_ledger_payload(raw: Any) -> dict[str, Any]:
    """解析 PlatformStore 账本行的 ``data_json`` 列。

    载荷损坏 / 类型不符一律抛 ``ValueError``——不产出缺字段的条目。
    """
    if isinstance(raw, str):
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ValueError(
                f"ledger row data_json is not valid JSON: {exc}"
            ) from exc
    elif isinstance(raw, dict):
        payload = raw
    else:
        raise ValueError(
            "ledger row data_json must be a JSON string, got "
            f"{type(raw).__name__}"
        )
    if not isinstance(payload, dict):
        raise ValueError("ledger row data_json must encode a JSON object")
    return payload


@dataclass(frozen=True)
class BehaviorPoint:
    """一个行为点（请求侧 + 可选结果侧）。

    :param call_id: 行为点主键；两侧都有。
    :param iter: 归一化后的迭代号。
    :param tool: 工具名（真实名，如 `shell` / `edit`）。
    :param arguments: 请求参数原文（JSON 字符串）。判定必须打在它上面——
        结果侧只有 preview，「commit message 是否中文」这类判定拿不到原文。
    :param status: 结果侧状态（`ok` / `error`）；None = 无结果侧。
    :param result_preview: 结果侧预览。
    """

    call_id: str
    iter: int | None
    tool: str
    arguments: str = ""
    status: str | None = None
    result_preview: str = ""

    @property
    def has_result_side(self) -> bool:
        return self.status is not None


@dataclass(frozen=True)
class RuleCheck:
    """一条规则判定记录（落 trace.jsonl 的形状）。"""

    rule_id: str
    verdict: str
    channel: str
    recorded_by: str
    iter: int | None = None
    call_id: str | None = None
    span: str | None = None
    excerpt: str | None = None
    registry_sha256: str = ""

    def to_entry(self) -> dict[str, Any]:
        """序列化成 trace 条目。"""
        evidence: dict[str, Any] = {}
        if self.iter is not None:
            evidence["iter"] = self.iter
        if self.call_id:
            evidence["call_id"] = self.call_id
        if self.span:
            evidence["span"] = self.span
        if self.excerpt:
            evidence["excerpt"] = self.excerpt
        entry: dict[str, Any] = {
            "type": "rule_check",
            "rule_id": self.rule_id,
            "verdict": self.verdict,
            "channel": self.channel,
            "recorded_by": self.recorded_by,
            "evidence": evidence,
        }
        if self.registry_sha256:
            entry["registry_sha256"] = self.registry_sha256
        return entry

    @property
    def confidence(self) -> str:
        """两级置信（上游 §3.2 join 语义）。

        - `anchored`：能锚到具体行为点（有 call_id）。
        - `session_only`：只锚到会话（无 call_id）。

        报告里两者必须分开计数——混在一起就是把粗粒度说成精确。
        """
        return "anchored" if self.call_id else "session_only"


@dataclass(frozen=True)
class Anchor:
    """规则锚点（前件 + 后件），M2 细则 §3 的 schema。

    **前件（trigger）匹配才算这条规则被「触发」**；后件决定 verdict。
    没有前件的纯后件检查会把「没触发」误判成「不确定」——
    这是锚点设计的头号错误（M2 细则 §2）。

    :param anchor_id: 锚点唯一 ID。
    :param rule_id: 关联的规则 ID（坐标系里的 `gene_id`）。
    :param kind: 锚点类型：`tool_call` / `text` /
        `negative` / `sequence`。
    :param trigger: 前件正则。**不匹配 = 未触发 = 不落条目**。
    :param compliance: 后件正则（合规形态）。None = 该锚点无合规形态。
    :param violation: 后件正则（违规形态）。None = 该锚点无违规形态。
    :param tools: 只在这些工具上生效（None = 全部）。
    :param hit_cap: 单会话命中上限；超过则告警而不记账（防 False positive 洪水）。
    """

    anchor_id: str
    rule_id: str
    kind: str = "tool_call"
    trigger: str = ""
    compliance: str | None = None
    violation: str | None = None
    tools: tuple[str, ...] | None = None
    hit_cap: int = 500

    def __post_init__(self) -> None:
        if not self.trigger:
            raise ValueError(f"anchor {self.anchor_id!r} has no trigger")
        if self.compliance is None and self.violation is None:
            raise ValueError(
                f"anchor {self.anchor_id!r} has neither compliance nor violation"
            )

    def applies_to(self, point: BehaviorPoint) -> bool:
        """工具面是否命中（`tools` 限定）。"""
        if self.tools is None:
            return True
        return point.tool in self.tools

    def triggered(self, point: BehaviorPoint) -> bool:
        """前件是否匹配（匹配才算触发）。"""
        if not self.applies_to(point):
            return False
        return bool(re.search(self.trigger, point.arguments or ""))


@dataclass
class HitCounter:
    """单会话的锚点命中计数（M2 细则 §4 的上限检查）。

    **为什么要有**：锚点失控时（False positive 洪水）继续记账会污染遵守率
    的分母。超过上限就**告警而不记账**（M2 细则 §4 第 4 条）。

    **作用域是会话**：计数随会话结束而失效——跨会话累计会把正常的高频
    触发误判成失控。
    """

    counts: dict[str, int] = field(default_factory=dict)

    def record(self, anchor_id: str) -> int:
        """记一次命中，返回累计命中数。"""
        n = self.counts.get(anchor_id, 0) + 1
        self.counts[anchor_id] = n
        return n

    def over_cap(self, anchor: "Anchor") -> bool:
        """累计命中是否已超过该锚点的 `hit_cap`。"""
        return self.counts.get(anchor.anchor_id, 0) > anchor.hit_cap


def build_rule_check(
    anchor: Anchor,
    point: BehaviorPoint,
    *,
    recorded_by: str = "kernel/regex_hook",
    registry_sha256: str = "",
    excerpt_chars: int = 200,
    counter: HitCounter | None = None,
) -> RuleCheck | None:
    """对一个行为点跑锚点，产出判定记录。

    **未触发返回 None**（不落条目）——M2 细则 §2 ★。

    verdict 映射（M2 细则 §2）：

    | 前件 | 后件 | verdict |
    |---|---|---|
    | 匹配 | 合规形态匹配 | `complied` |
    | 匹配 | 违规形态匹配 | `violated` |
    | 匹配 | 两者都模糊 | `uncertain` |

    **合规优先**：同时匹配合规与违规形态时判 complied——
    合规形态是「确实按规矩做了」的正面证据，违规形态可能只是子串误命中。

    :param counter: 单会话命中计数。给出时启用 `hit_cap` 上限检查
        （M2 细则 §4 第 4 条）：命中数超限 → 告警并**不记账**（返回 None）。
        None = 不启用上限检查（单次调用的既有行为不变）。
    """
    if not anchor.triggered(point):
        return None

    # 上限检查（M2 细则 §4 第 4 条）：命中数超过 hit_cap → 告警而不记账。
    # 没有 counter 时不启用上限检查（单次调用的既有行为不变）。
    if counter is not None:
        hits = counter.record(anchor.anchor_id)
        if hits > anchor.hit_cap:
            logger.warning(
                "rule_check anchor %r exceeded hit_cap (%d > %d); not recorded",
                anchor.anchor_id, hits, anchor.hit_cap,
            )
            return None

    text = point.arguments or ""
    compliance_hit = (
        anchor.compliance is not None and bool(re.search(anchor.compliance, text))
    )
    violation_hit = (
        anchor.violation is not None and bool(re.search(anchor.violation, text))
    )

    if compliance_hit:
        verdict = "complied"
    elif violation_hit:
        verdict = "violated"
    else:
        verdict = "uncertain"

    return RuleCheck(
        rule_id=anchor.rule_id,
        verdict=verdict,
        channel="regex",
        recorded_by=recorded_by,
        iter=point.iter,
        call_id=point.call_id or None,
        excerpt=text[:excerpt_chars] or None,
        registry_sha256=registry_sha256,
    )


def normalize_iter(entry: dict[str, Any]) -> int | None:
    """从 trace / event 条目里取迭代号（归一化 `iter` / `iteration`）。

    读侧归一，**不改任何写入点**——实测两处键名并存
    （loop 写 `iteration`，TraceWriter 写 `iter`）。
    """
    for key in _ITER_KEYS:
        value = entry.get(key)
        if isinstance(value, bool):
            continue
        if isinstance(value, int):
            return value
        if isinstance(value, str) and value.strip().lstrip("-").isdigit():
            return int(value.strip())
    return None


def _tool_name(event: dict[str, Any]) -> str:
    for key in ("tool", "name"):
        value = event.get(key)
        if isinstance(value, str) and value:
            return value
    return ""


def _arguments_text(event: dict[str, Any]) -> str:
    """请求参数原文。

    event_log 的 `tool_call` 事件里 arguments 可能是 dict（已被 JSON 化）
    或已是字符串；两种都要能取到原文。
    """
    raw = event.get("arguments")
    if raw is None:
        raw = event.get("input")
    if raw is None:
        return ""
    if isinstance(raw, str):
        return raw
    if isinstance(raw, dict):
        import json

        return json.dumps(raw, ensure_ascii=False, sort_keys=True)
    return str(raw)


def read_tool_calls(
    events: Iterable[dict[str, Any]],
) -> dict[str, BehaviorPoint]:
    """从 event_log 事件里抽请求侧行为点（按 call_id 索引）。

    取 `tool_call` 和脱敏的 `rule_behavior`；后者不含请求参数。
    """
    out: dict[str, BehaviorPoint] = {}
    for event in events:
        if not isinstance(event, dict):
            continue
        if event.get("type") not in ("tool_call", "rule_behavior"):
            continue
        call_id = event.get("call_id") or event.get("id")
        if not isinstance(call_id, str) or not call_id:
            continue
        out[call_id] = BehaviorPoint(
            call_id=call_id,
            iter=normalize_iter(event),
            tool=_tool_name(event),
            arguments=_arguments_text(event),
        )
    return out


def read_tool_results(
    entries: Iterable[dict[str, Any]],
) -> dict[str, BehaviorPoint]:
    """从 trace 条目里抽结果侧行为点（按 call_id 索引）。

    只取 `tool_result` 类型——实测 trace 里**没有** tool_call 条目，
    请求侧不在这里。
    """
    out: dict[str, BehaviorPoint] = {}
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        if entry.get("type") != "tool_result":
            continue
        call_id = entry.get("call_id")
        if not isinstance(call_id, str) or not call_id:
            continue
        out[call_id] = BehaviorPoint(
            call_id=call_id,
            iter=normalize_iter(entry),
            tool=_tool_name(entry),
            status=entry.get("status"),
            result_preview=str(entry.get("output_preview") or ""),
        )
    return out


def merge_points(
    request_side: dict[str, BehaviorPoint],
    result_side: dict[str, BehaviorPoint],
) -> tuple[BehaviorPoint, ...]:
    """把两侧合并成完整行为点。

    **以请求侧为主**（判定要打在 arguments 上），
    结果侧补 status / preview；只有结果侧的行为点也保留
    （它说明「有行为但没拿到请求侧」——粗粒度可用，不能丢）。
    """
    merged: list[BehaviorPoint] = []
    for call_id, point in request_side.items():
        result = result_side.get(call_id)
        if result is None:
            merged.append(point)
            continue
        merged.append(
            BehaviorPoint(
                call_id=point.call_id,
                # 迭代号以请求侧为准；请求侧缺失才回落结果侧。
                iter=point.iter if point.iter is not None else result.iter,
                tool=point.tool or result.tool,
                arguments=point.arguments,
                status=result.status,
                result_preview=result.result_preview,
            )
        )
    for call_id, point in result_side.items():
        if call_id not in request_side:
            merged.append(point)
    return tuple(merged)

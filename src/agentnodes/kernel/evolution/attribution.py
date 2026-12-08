"""归因 join —— 规则 → 行为点 → 分数 → 提案（基因系统仪表③）。

**它回答的问题**：哪条规则起了作用？

上游说「没有这三件，系统只能说『某提案过了没过』，说不出『哪条规则起了作用』」。
本模块把四段链路接起来，**纯只读、零新存储**：

```text
rule_check  ──(rule_id)──▶  规则
    │                          ▲
    │(evidence.call_id)        │(evidence_refs: rule:<gene_id>@<sha8>)
    ▼                          │
行为点（event_log tool_call）   │
    │                          │
    └──────▶ 提案 ──▶ 分数（proposal 的 validation_summary）
```

**三条诚实边界**（照抄上游，仍然有效）：

1. 结论是**证据性**的，不是因果性的。
2. 一规则 → 多行为、多规则 → 一行为是常态（多效性 / 上位性），
   报告**不得写成单射**——所以每条规则记的是**计数**，不是唯一归属。
3. 表达 ≠ 遵守：transcribed（表达过）与 enforced（被判定过）分开记。

**两级置信**：`anchored`（能锚到具体行为点，有 call_id）与
`session_only`（只锚到会话）**分开计数**——
混在一起就是把粗粒度说成精确。

**层**：L3（kernel），与坐标系 / 观测绑定同带。
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Any, Iterable, Sequence

logger = logging.getLogger(__name__)

#: 提案证据引用 URI 的三种 scheme（上游 §3.5）。
SCHEME_RULE = "rule"
SCHEME_TRACE = "trace"
SCHEME_EVAL = "eval"

#: `rule:<gene_id>@<sha8>` —— 哈希短前缀是版本锚。
_RULE_REF_RE = re.compile(
    r"^rule:(?P<gene_id>[A-Za-z0-9][A-Za-z0-9_.-]*)"
    r"(?:@(?P<sha>[0-9a-f]{8,64}))?$"
)
_TRACE_REF_RE = re.compile(
    r"^trace:(?P<session_id>[^#]+)(?:#(?P<fragment>.*))?$"
)
_EVAL_REF_RE = re.compile(r"^eval:(?P<run_id>.+)$")

#: validation_summary 的字段（实测形态）：
#: `metric 0.9150 -> 0.9650; degradation=-5.46%; heldout=-2.38%; ...`
_SUMMARY_RE = re.compile(
    r"metric\s+(?P<before>[-\d.]+)\s*->\s*(?P<after>[-\d.]+)"
    r"(?:.*?degradation=(?P<deg>[-\d.]+))?"
)

__all__ = [
    "AttributionReport",
    "EvidenceRefs",
    "ProposalScore",
    "RuleAttribution",
    "build_attribution",
    "parse_evidence_refs",
    "parse_validation_summary",
]


@dataclass(frozen=True)
class EvidenceRefs:
    """一份提案的证据引用（按 scheme 分类）。"""

    rule_refs: tuple[tuple[str, str | None], ...] = ()
    trace_refs: tuple[str, ...] = ()
    eval_refs: tuple[str, ...] = ()
    unknown: tuple[str, ...] = ()

    @property
    def rule_ids(self) -> tuple[str, ...]:
        return tuple(gene_id for gene_id, _ in self.rule_refs)


def parse_evidence_refs(
    refs: Iterable[str],
    *,
    strict: bool = True,
) -> EvidenceRefs:
    """解析提案的 `evidence_refs`（上游 §3.5 的 URI 规范化）。

    :param strict: True = 遇到未知 scheme 抛错（上游「fail loud」）；
        False = 归入 `unknown` 不报错。

    **为什么默认 strict**：上游设计要求 fail loud。但仓内**现有**提案的
    evidence_refs 是自由格式（如 `experiment:a1-prime`、
    `a1p:self-check-clause`）——strict 会让历史提案读不出来。
    因此这里两种模式都给：写新提案时用 strict（挡住坏 scheme），
    读历史数据时用 strict=False（并把未知项**显式列出**，不静默吞）。
    """
    rule_refs: list[tuple[str, str | None]] = []
    trace_refs: list[str] = []
    eval_refs: list[str] = []
    unknown: list[str] = []

    for raw in refs or ():
        if not isinstance(raw, str) or not raw.strip():
            continue
        ref = raw.strip()
        m = _RULE_REF_RE.match(ref)
        if m:
            rule_refs.append((m.group("gene_id"), m.group("sha")))
            continue
        if _TRACE_REF_RE.match(ref):
            trace_refs.append(ref)
            continue
        if _EVAL_REF_RE.match(ref):
            eval_refs.append(ref)
            continue
        if strict:
            raise ValueError(f"unknown evidence_ref scheme: {ref!r}")
        unknown.append(ref)

    return EvidenceRefs(
        rule_refs=tuple(rule_refs),
        trace_refs=tuple(trace_refs),
        eval_refs=tuple(eval_refs),
        unknown=tuple(unknown),
    )


@dataclass(frozen=True)
class ProposalScore:
    """一个提案的分数与其生效版本。"""

    proposal_id: str
    metric_before: float | None = None
    metric_after: float | None = None
    degradation: float | None = None
    version_id: str | None = None
    status: str = ""

    @property
    def delta(self) -> float | None:
        """分数变化（after - before）；缺任一端则为 None。"""
        if self.metric_before is None or self.metric_after is None:
            return None
        return round(self.metric_after - self.metric_before, 6)


@dataclass(frozen=True)
class RuleAttribution:
    """一条规则的归因汇总。

    **计数而非唯一归属**——多效性 / 上位性是常态（上游 §4 诚实边界 2）。
    """

    gene_id: str
    title: str = ""
    observations: int = 0
    complied: int = 0
    violated: int = 0
    uncertain: int = 0
    anchored: int = 0
    session_only: int = 0
    unverified: int = 0
    version_mismatch: int = 0
    behavior_points: tuple[str, ...] = ()
    unverified_points: tuple[str, ...] = ()
    proposals: tuple[str, ...] = ()
    scores: tuple[ProposalScore, ...] = ()

    @property
    def compliance_rate(self) -> float | None:
        """遵守率 = complied / (complied + violated)。

        **uncertain 不进分母**——它是「判不了」，不是「遵守」也不是「违反」。
        分母口径错了，遵守率就没法比。
        """
        decided = self.complied + self.violated
        if decided == 0:
            return None
        return round(self.complied / decided, 4)


@dataclass(frozen=True)
class AttributionReport:
    """归因报告（只读 join 的结果）。"""

    rules: tuple[RuleAttribution, ...] = ()
    zero_expression: tuple[str, ...] = ()
    unverified_rules: tuple[str, ...] = ()
    unknown_evidence_refs: tuple[str, ...] = ()

    def get(self, gene_id: str) -> RuleAttribution | None:
        for rule in self.rules:
            if rule.gene_id == gene_id:
                return rule
        return None


def parse_validation_summary(summary: str | None) -> tuple[float | None, float | None, float | None]:
    """从 validation_summary 解析 (before, after, degradation)。

    **解析不出就返回 (None, None, None)**——不猜、不填 0。
    自由文本解析失败时静默填 0 会让「没退化」看起来像「退化 0」，
    这正是分数闸最不能错的地方。
    """
    if not summary:
        return (None, None, None)
    m = _SUMMARY_RE.search(summary)
    if not m:
        return (None, None, None)
    before = float(m.group("before"))
    after = float(m.group("after"))
    deg = m.group("deg")
    return (before, after, float(deg) if deg is not None else None)


def _known_call_ids(behavior_points: Iterable[Any]) -> set[str]:
    """抽出已知行为点的 call_id 集合（核验 anchored 的依据）。

    接受三种形态：`call_id` 字符串、带 `call_id` 属性的对象
    （`rule_check.BehaviorPoint`）、以及 dict（取 `call_id` 键）。

    **空集合意味着「没有核验依据」**：此时任何携带 call_id 的判定都记为未核验——
    没有行为点可比对时，无从证明它 join 上了。
    """
    out: set[str] = set()
    for point in behavior_points or ():
        if isinstance(point, str):
            if point:
                out.add(point)
            continue
        if isinstance(point, dict):
            cid = point.get("call_id")
        else:
            cid = getattr(point, "call_id", None)
        if isinstance(cid, str) and cid:
            out.add(cid)
    return out


def _proposal_scores(events: Sequence[dict[str, Any]]) -> dict[str, ProposalScore]:
    """从提案事件账本抽出每个提案的分数与版本。"""
    out: dict[str, ProposalScore] = {}
    for event in events:
        if not isinstance(event, dict):
            continue
        pid = event.get("proposal_id")
        if not isinstance(pid, str) or not pid:
            continue
        kind = event.get("type")
        current = out.get(pid) or ProposalScore(proposal_id=pid)
        if kind == "validated":
            before, after, deg = parse_validation_summary(
                event.get("validation_summary")
            )
            current = ProposalScore(
                proposal_id=pid,
                metric_before=before,
                metric_after=after,
                degradation=deg,
                version_id=current.version_id,
                status=str(event.get("status") or ""),
            )
        elif kind == "activated":
            current = ProposalScore(
                proposal_id=pid,
                metric_before=current.metric_before,
                metric_after=current.metric_after,
                degradation=current.degradation,
                version_id=str(event.get("version_id") or "") or None,
                status=current.status,
            )
        out[pid] = current
    return out


def _proposal_rule_links(
    events: Sequence[dict[str, Any]],
) -> tuple[dict[str, set[str]], tuple[str, ...]]:
    """提案 → 规则 ID 集合（从 evidence_refs 的 rule: URI 解析）。

    **只认带 scheme 的引用**：自由格式（如 `experiment:a1-prime`）
    表达不出「关联哪条规则」，不猜。
    """
    links: dict[str, set[str]] = {}
    unknown: list[str] = []
    for event in events:
        if not isinstance(event, dict) or event.get("type") != "created":
            continue
        pid = event.get("proposal_id")
        if not isinstance(pid, str) or not pid:
            continue
        refs = parse_evidence_refs(
            event.get("evidence_refs") or (), strict=False
        )
        unknown.extend(refs.unknown)
        links.setdefault(pid, set()).update(refs.rule_ids)
    return (links, tuple(unknown))


def build_attribution(
    registry: Any,
    rule_check_entries: Iterable[dict[str, Any]],
    proposal_events: Iterable[dict[str, Any]] = (),
    behavior_points: Iterable[Any] = (),
) -> AttributionReport:
    """做四段 join，产出归因报告。

    :param registry: `LocusRegistry`（仪表①）。
    :param rule_check_entries: trace 里的 `rule_check` 条目。
    :param proposal_events: 提案事件账本（`ProposalStore.load_all()` 的形状）。
    :param behavior_points: **已知行为点**（`rule_check.merge_points()` 的结果，
        或任何带 `call_id` 的对象 / 字符串）。这是核验「真的 join 上」的依据。

    **anchored 必须被核验过**：只有当 `rule_check.evidence.call_id`
    **确实出现在已知行为点里**才算 `anchored`。仅仅「携带一个 call_id」
    不构成锚定——那是「携带 ID」而非「证明已 join 到行为点」，
    照着记会把不存在的证据点算成精确归因。核验不上的单列 `unverified`。

    **规则版本也要核验**：条目带了 `registry_sha256` 而它与当前坐标系
    指纹不一致 → 记 `version_mismatch`（判定是在别的版本上做的）。

    **零表达规则**（登记了但一条 rule_check 都没有）单独列出——
    它们是「候选降级评审名单」（上游 §4 表达谱）：零表达 × 零遵守。
    但**零表达也可能只是没触发**（前件没命中），不等于无用——
    报告把两者分开，不替用户下结论。
    """
    events = [e for e in proposal_events if isinstance(e, dict)]
    scores = _proposal_scores(events)
    links, unknown_refs = _proposal_rule_links(events)

    # 已知行为点（核验 anchored 的依据）：接受 call_id 字符串或带 call_id 属性的对象。
    known_points = _known_call_ids(behavior_points)
    # 当前坐标系指纹（核验判定是不是在别的版本上做的）。
    registry_sha = str(getattr(registry, "locus_set_sha256", "") or "")

    # 规则 → 观测
    per_rule: dict[str, dict[str, Any]] = {}
    behavior_points_seen: dict[str, list[str]] = {}
    unverified_points: dict[str, list[str]] = {}
    for entry in rule_check_entries:
        if not isinstance(entry, dict) or entry.get("type") != "rule_check":
            continue
        gene_id = str(entry.get("rule_id") or "")
        if not gene_id:
            continue
        verdict = str(entry.get("verdict") or "")
        evidence = entry.get("evidence") or {}
        call_id = evidence.get("call_id") if isinstance(evidence, dict) else None
        bucket = per_rule.setdefault(
            gene_id,
            {
                "observations": 0, "complied": 0, "violated": 0,
                "uncertain": 0, "anchored": 0, "session_only": 0,
                "unverified": 0, "version_mismatch": 0,
            },
        )
        bucket["observations"] += 1
        if verdict in ("complied", "violated", "uncertain"):
            bucket[verdict] += 1
        # 规则版本核验：条目带的指纹与当前坐标系不一致 → 判定是在别的版本上做的。
        entry_sha = str(entry.get("registry_sha256") or "")
        if entry_sha and registry_sha and entry_sha != registry_sha:
            bucket["version_mismatch"] += 1
        if call_id:
            # **核验**：携带 call_id ≠ 已 join 到行为点。查不到就是未核验。
            if str(call_id) in known_points:
                bucket["anchored"] += 1
                behavior_points_seen.setdefault(gene_id, []).append(str(call_id))
            else:
                bucket["unverified"] += 1
                unverified_points.setdefault(gene_id, []).append(str(call_id))
        else:
            bucket["session_only"] += 1

    # 规则 → 提案 → 分数
    rule_proposals: dict[str, list[str]] = {}
    for pid, gene_ids in links.items():
        for gene_id in gene_ids:
            rule_proposals.setdefault(gene_id, []).append(pid)

    # 组装报告
    rows: list[RuleAttribution] = []
    zero_expression: list[str] = []
    unverified_rules: list[str] = []
    for locus in registry.list_loci():
        bucket = per_rule.get(locus.gene_id)
        if bucket is None:
            zero_expression.append(locus.gene_id)
            continue
        if bucket["unverified"]:
            unverified_rules.append(locus.gene_id)
        pids = tuple(sorted(rule_proposals.get(locus.gene_id, ())))
        rows.append(
            RuleAttribution(
                gene_id=locus.gene_id,
                title=locus.title,
                observations=bucket["observations"],
                complied=bucket["complied"],
                violated=bucket["violated"],
                uncertain=bucket["uncertain"],
                anchored=bucket["anchored"],
                session_only=bucket["session_only"],
                unverified=bucket["unverified"],
                version_mismatch=bucket["version_mismatch"],
                behavior_points=tuple(sorted(set(behavior_points_seen.get(locus.gene_id, ())))),
                unverified_points=tuple(sorted(set(unverified_points.get(locus.gene_id, ())))),
                proposals=pids,
                scores=tuple(scores[p] for p in pids if p in scores),
            )
        )

    return AttributionReport(
        rules=tuple(rows),
        zero_expression=tuple(zero_expression),
        unverified_rules=tuple(unverified_rules),
        unknown_evidence_refs=tuple(sorted(set(unknown_refs))),
    )

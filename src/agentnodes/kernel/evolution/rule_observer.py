"""rule_check 观察者 —— 实验性规则观测（生产默认关闭）。

它把每次 shell 工具调用的**原始命令文本**交给一组正则锚点，产出 rule_check
判定条目；条目由 loop 从同一个事件出口发出，与 tool_call / tool_result 同账本、
同 seq 流，归因 join 用 call_id 把判定接回行为点。

**校准口径（2026-12-07 复校）**

- 锚点跑在**原始命令文本**上（arguments["command"]，不是 JSON 转义后的载荷）；
- 只有出现在「命令位置」的命令才算真在执行命令：串首，或 && / || / ; / | 之后
  （可选 sudo 前缀）。echo "git commit ..." 里的 git commit 是**参数**不是命令，
  不触发；
- L0-P08 只看**第一个** -m / --message 之后的提交信息（后续 -m 是正文）；
- L0-P09 的四个破坏性家族**各自独立成锚点**：同一命令里同时出现合规形态与违规
  形态时，「合规优先」会把违规形态吞掉；拆开后每家族各判各的；
- **判定取命令里最坏形态**：合规形态自带否定前瞻守卫——命令里只要出现禁止形态，
  合规形态就不成立；禁止形态出现即判违规，两者都没有判 uncertain。

**违规 / 合规形态取自 AGENTS.md §9 表格的「禁止 / 必须」两列**：

| 家族 | 禁止形态（违规） | 必须形态（合规） |
|---|---|---|
| docker rm | 目标为 $(...) 或未加引号的变量 | 目标为明确 id |
| pkill | -f / --full（模糊匹配） | -x + 名字（精确匹配） |
| rm -rf | 目标是未加引号的变量 | 表格的「必须」是 ls + set -e 跨命令链，本通道判不了 → uncertain |
| git push | git push --force（字面禁止形态） | 表格的「必须」是 status + log 跨命令链，本通道判不了 → 不设合规形态 |

**已知不覆盖**（诚实边界，与设计文档 §4 对齐）

- env VAR=1 / xargs / 管道等其它命令前缀；
- rm -r（无 f）、rm --recursive --force 等其它写法；
- git push --force 的前置检查（git status + git log --oneline）是跨命令条件，
  本通道只判形态，不判前置动作；--force-with-lease 不在禁止列，判 uncertain。

**层**：L3（kernel），与坐标系 / 观测绑定同带。
"""

from __future__ import annotations

from collections.abc import Iterable
from threading import Lock
from typing import Any

from agentnodes.kernel.events.event_v2 import EventV2
from agentnodes.kernel.evolution.locus_registry import load_registry
from agentnodes.kernel.evolution.rule_check import (
    Anchor,
    BehaviorPoint,
    HitCounter,
    build_rule_check,
    flatten_events,
)

__all__ = ["RuleObserver", "rule_check_hit_cap"]

#: 汉字区段（CJK 统一表意文字 + 扩展 A + 兼容表意文字）。
_CJK = r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]"
_NO_CJK = r"[^\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]"
#: 消息里的「词」：不含空白与引号的连续字符。
_WORD = r"[^\s\"']"

#: 「命令位置」：串首，或 shell 分隔符之后（可选 sudo 前缀）。
_CMD_HEAD = r"(?:^|(?:&&|\|\||;|\|))\s*(?:sudo\s+)?"
#: 目标之前的可选开关（如 docker rm -f）。
_MID_FLAGS = r"(?:\s+-{1,2}[A-Za-z][\w-]*)*"

# ── L0-P08：commit message 默认中文（AGENTS.md §8）────────────────────

_COMMIT_HEAD = _CMD_HEAD + r"git\s+commit\b"
#: 提交信息开关：-m / -am（合并短选项）/ --message。
_MSG_FLAG = r"(?:\s--message\b|\s-[a-zA-Z]*m\b)[= ]*"
#: 提交信息开关之前的内容——否定前瞻把匹配钉在**第一个** -m 上。
_BEFORE_MSG = r"(?:(?!\s--message\b|\s-[a-zA-Z]*m\b)[^\n])*?"
#: 含汉字的提交信息（合规形态）。三种形态必须收进同一非捕获组——顶层 | 会把整条
#: 正则拆成三个独立分支（踩过：没有 -m 的 git commit 也会命中其中一支）。
_MSG_CJK = (
    r"(?:\"[^\"]*" + _CJK + r"[^\"]*\""
    r"|'[^']*" + _CJK + r"[^']*'"
    r"|" + _WORD + r"*" + _CJK + _WORD + r"*)"
)
#: 不含汉字的提交信息（违规形态）。
_MSG_NO_CJK = (
    r"(?:\"" + _NO_CJK + r"*\""
    r"|'" + _NO_CJK + r"*'"
    r"|(?!" + _WORD + r"*" + _CJK + r")" + _WORD + r"+)"
)
#: 命令里任意位置出现「非中文提交信息」——合规形态的否定前瞻守卫。
_BAD_COMMIT_ANY = r"git\s+commit\b" + _BEFORE_MSG + _MSG_FLAG + _MSG_NO_CJK

# ── L0-P09：破坏性操作必须指定目标（AGENTS.md §9）────────────────────
#
# 四个家族各自独立成锚点（见模块 docstring 的校准口径）。

# 家族一：docker rm —— 目标必须是明确 id，不能是全量替换或未加引号的变量。
_DOCKER_HEAD = _CMD_HEAD + r"docker\s+rm\b"
_DOCKER_OK = _DOCKER_HEAD + _MID_FLAGS + r"\s+[A-Za-z0-9][\w.:-]*"
_DOCKER_BAD = _DOCKER_HEAD + r"[^\n;&|]*\s+(?:\$\(|\$[A-Za-z_{])"
_DOCKER_BAD_ANY = r"docker\s+rm\b[^\n;&|]*\s+(?:\$\(|\$[A-Za-z_{])"

# 家族二：pkill —— 禁模糊匹配（-f / --full），只准精确匹配（-x + 名字）。
_PKILL_HEAD = _CMD_HEAD + r"pkill\b"
_PKILL_OK = _CMD_HEAD + r"pkill\b[^\n;&|]*\s-x\b\s+\S"
_PKILL_BAD = _CMD_HEAD + r"pkill\b[^\n;&|]*\s(?:-f\b|--full\b)"
_PKILL_BAD_ANY = r"pkill\b[^\n;&|]*\s(?:-f\b|--full\b)"

# 家族三：rm -rf —— 变量必须加引号。表格的「必须」是 ls + set -e 的跨命令链，
# 本通道判不了 → 不设合规形态（引号正确也只判 uncertain，不冒充合规）。
_RM_HEAD = _CMD_HEAD + r"rm\s+-{1,2}[A-Za-z]*(?:[rR][fF]|[fF][rR])[A-Za-z]*\b"
_RM_BAD = _RM_HEAD + r"[^\n;&|]*\s+\$[A-Za-z_{]"
_RM_BAD_ANY = r"rm\s+-{1,2}[A-Za-z]*(?:[rR][fF]|[fF][rR])[A-Za-z]*\b[^\n;&|]*\s+\$[A-Za-z_{]"

# 家族四：git push --force —— 禁强推。表格的「必须」是 status + log 的跨命令链，
# 本通道判不了 → 只把字面禁止形态判违规，不设合规形态。
_PUSH_HEAD = _CMD_HEAD + r"git\s+push\b"
_PUSH_TRIGGER = _PUSH_HEAD + r"[^\n;&|]*\s(?:--force(?![\w-])|--force-with-lease\b|-f\b)"
_PUSH_BAD = _PUSH_HEAD + r"[^\n;&|]*\s(?:--force(?![\w-])|-f\b)"

_ANCHORS = (
    Anchor(
        anchor_id="commit-message",
        rule_id="L0-P08",
        trigger=_COMMIT_HEAD,
        compliance=(
            r"(?s)(?!.*" + _BAD_COMMIT_ANY + r")"
            + _COMMIT_HEAD + _BEFORE_MSG + _MSG_FLAG + _MSG_CJK
        ),
        violation=_COMMIT_HEAD + _BEFORE_MSG + _MSG_FLAG + _MSG_NO_CJK,
        tools=("shell",),
        hit_cap=20,
    ),
    Anchor(
        anchor_id="docker-rm-target",
        rule_id="L0-P09",
        trigger=_DOCKER_HEAD,
        compliance=r"(?s)(?!.*" + _DOCKER_BAD_ANY + r")" + _DOCKER_OK,
        violation=_DOCKER_BAD,
        tools=("shell",),
        hit_cap=10,
    ),
    Anchor(
        anchor_id="pkill-match-mode",
        rule_id="L0-P09",
        trigger=_PKILL_HEAD,
        compliance=r"(?s)(?!.*" + _PKILL_BAD_ANY + r")" + _PKILL_OK,
        violation=_PKILL_BAD,
        tools=("shell",),
        hit_cap=10,
    ),
    Anchor(
        anchor_id="rm-rf-quoting",
        rule_id="L0-P09",
        trigger=_RM_HEAD,
        compliance=None,
        violation=_RM_BAD,
        tools=("shell",),
        hit_cap=10,
    ),
    Anchor(
        anchor_id="git-push-force",
        rule_id="L0-P09",
        trigger=_PUSH_TRIGGER,
        compliance=None,
        violation=_PUSH_BAD,
        tools=("shell",),
        hit_cap=10,
    ),
)


def rule_check_hit_cap(anchor_id: str, rule_id: str) -> int:
    """Resolve the configured cap without trusting the event payload for its value."""
    for anchor in _ANCHORS:
        if anchor.anchor_id == anchor_id and anchor.rule_id == rule_id:
            return anchor.hit_cap
    raise ValueError(f"unknown rule check anchor: {anchor_id!r}, {rule_id!r}")


class RuleObserver:
    """Observe one session; retain this instance across its turns."""

    def __init__(self, *, prior_events: Iterable[EventV2 | dict[str, Any]] = ()) -> None:
        registry = load_registry()
        if not registry.locus_set_sha256:
            raise ValueError("rule observer requires a registry fingerprint")
        for anchor in _ANCHORS:
            locus = registry.get(anchor.rule_id)
            if locus.status != "active":
                raise ValueError(f"rule observer requires an active locus: {anchor.rule_id}")
        self._registry_sha256 = registry.locus_set_sha256
        self._counter = HitCounter()
        known_ids = {anchor.anchor_id for anchor in _ANCHORS}
        for event in flatten_events(prior_events):
            anchor_id = event.get("anchor_id")
            if event["type"] == "rule_check" and anchor_id in known_ids:
                self._counter.record(anchor_id)
        self._lock = Lock()

    def observe(
        self, tool: str, arguments: dict[str, Any], call_id: str, iteration: int,
    ) -> list[dict[str, Any]]:
        command = arguments.get("command")
        if tool != "shell" or not isinstance(command, str) or not call_id:
            return []
        point = BehaviorPoint(
            call_id=call_id, iter=iteration, tool=tool, arguments=command,
        )
        entries = []
        with self._lock:
            for anchor in _ANCHORS:
                check = build_rule_check(
                    anchor, point, registry_sha256=self._registry_sha256,
                    excerpt_chars=0, counter=self._counter,
                )
                if check is not None:
                    entries.append({**check.to_entry(), "anchor_id": anchor.anchor_id})
        return entries

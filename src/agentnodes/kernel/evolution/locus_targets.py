"""locus ↔ target_component 映射 —— 治理位点的提案靶面判定（2026-12-13）。

**为什么存在**：仓库里有两套身份体系，此前**互不相通**：

- **权限口径**（`genome_proposals.TIER0_COMPONENTS` / `TIER1_COMPONENTS`）：
  「哪些组件不许改 / 可以改」，组件级（`budget` / `stop_policy` /
  `state_machine` / `methodology` / `prompt` / `skill` / `tool_set` /
  `compaction`）。
- **身份口径**（`gene-locus-manifest-20261206.json`）：「有哪些治理文本、
  长什么样」，原则级 / 规则级（`L0-P01..L0-P10` + `R-001..R-020`，
  另 2 个结构块 `L0-S01` / `L0-S02`）。

两套 ID 此前没有映射，locus ID 也**不是**提案靶面。而 manifest 里的
`tier="stable"` 全仓只被 `locus_registry` 当字符串传递、零决策消费
⇒「30 个 locus 全属稳定层」是**纸面保证**：改 manifest 的 `tier` 标签
不改变任何行为。

**本模块是判定源**：提案入口按本表判定「这个 `target_component`
是不是治理 locus、能不能提案」。**不读 manifest 的 `tier` 字段**——
那是标签，不是真相（上游 `docs/design/tier0-vs-30-loci-gap-20261210.md` §5：
「不把 manifest 的 `tier` 字段当唯一真相」）。

**取值域**：

- `"frozen"`——该 locus 是治理文本本身（AGENTS.md 原则 / .rules 规则），
  **不是任何组件的提案靶面**：提它一律 `TierViolation`。
- 四个 Tier 1 组件名之一（`prompt` / `skill` / `tool_set` /
  `compaction`）——该 locus 归该组件管辖，其变更可经该组件的提案流程提出。

**为什么取值域保留 Tier 1 组件名**（今天 32 条全是 `"frozen"`）：
让「闸可开」成为**结构性质**而不是硬编码——映射表放行一条，提案就进 gate
（反向注入用例钉住这条，见 `tests/test_tier0_locus_gate.py`）。

**覆盖**：清单登记的全部 32 个位点（30 个 locus + 2 个结构块）逐条有归属，
无孤儿。**不新增第五个组件名**，**不把 locus ID 塞进 `target_component`
白名单**（上游 §5 明令）。

**只读**：本模块只提供判定，不写任何文件、不改任何运行时行为。
"""

from __future__ import annotations

from typing import Iterable, Optional

#: 归属值：治理文本本身，**不是**任何组件的提案靶面。
FROZEN_TARGET = "frozen"

#: locus ↔ target_component 映射表（**判定源**）。
#:
#: 键＝位点清单里的 locus ID（`L0-P01..L0-P10` / `R-001..R-020` /
#: `L0-S01` / `L0-S02`）；值＝该位点的提案靶面归属。
#:
#: **为什么 32 条全是 `"frozen"`**：逐条读过 30 条治理文本的全文后，
#: 把它们的内容域与 Tier 1 四组件（角色提示词 / 技能包 / 工具白名单 /
#: 压缩配置）的内容域逐条对照——**无一条交集**。20 条 R-规则的题目域是
#: 分层架构、配置读取入口、旧名降级、兼容层审计、目录名来源、LLM 配置链、
#: 提交三件套、LLM 替身入口、断言前提、xfail、门禁语义、文档纪律、
#: commit 纪律、Loop 结构方案、接线对象退休、fallback 出口网、并行隔离判定、
#: 安全断言形态、门禁注入法、死代码工序——没有一条是「某个 Tier 1 组件的
#: 内容怎么改」。治理文本是**定义源**，按裁决③「登记现状、只读」。
#:
#: **逐条依据**见 `docs/design/tier0-locus-gate-20261213.md` §3。
#: **改归属就是改闸**：本表是提案入口的判定依据，改它会改变行为
#: （反向注入用例钉住「放行 ⇒ 进 gate」）。
LOCUS_TARGET_COMPONENT: dict[str, str] = {
    # ── AGENTS.md 核心原则（10 条）──────────────────────────────
    "L0-P01": FROZEN_TARGET,  # Think Before Coding
    "L0-P02": FROZEN_TARGET,  # Simplicity First
    "L0-P03": FROZEN_TARGET,  # Surgical Changes
    "L0-P04": FROZEN_TARGET,  # Goal-Driven Execution
    "L0-P05": FROZEN_TARGET,  # Context First
    "L0-P06": FROZEN_TARGET,  # Verify-Then-Proceed
    "L0-P07": FROZEN_TARGET,  # Loop Until Done
    "L0-P08": FROZEN_TARGET,  # Memory Hygiene
    "L0-P09": FROZEN_TARGET,  # Safety First
    "L0-P10": FROZEN_TARGET,  # Git First, Doc First
    # ── .rules/rules.md R-规则（20 条）──────────────────────────
    "R-001": FROZEN_TARGET,  # 四层单向依赖
    "R-002": FROZEN_TARGET,  # 环境变量只经 settings 读
    "R-003": FROZEN_TARGET,  # 旧名降级为诊断事实
    "R-004": FROZEN_TARGET,  # 删兼容层前先建只读审计
    "R-005": FROZEN_TARGET,  # 目录名只从 PROFILES 取
    "R-006": FROZEN_TARGET,  # LLM 配置三路径链
    "R-007": FROZEN_TARGET,  # 提交前三件套
    "R-008": FROZEN_TARGET,  # LLM 替身挂满 4 个入口
    "R-009": FROZEN_TARGET,  # 断言必须有正向前提
    "R-010": FROZEN_TARGET,  # 不提交红测试
    "R-011": FROZEN_TARGET,  # 门禁绿 ≠ 无违规
    "R-012": FROZEN_TARGET,  # 先文档后代码
    "R-013": FROZEN_TARGET,  # 一批准一个 commit
    "R-014": FROZEN_TARGET,  # Loop 结构变更前先给方案
    "R-015": FROZEN_TARGET,  # 删「接线对象」前满足四项
    "R-016": FROZEN_TARGET,  # 删 fallback 前先有出口网
    "R-017": FROZEN_TARGET,  # 并行失败先判隔离还是缺陷
    "R-018": FROZEN_TARGET,  # 安全断言覆盖真实入口形态
    "R-019": FROZEN_TARGET,  # 门禁价值 = 注入违规后会不会红
    "R-020": FROZEN_TARGET,  # 死代码删除是最后一道工序
    # ── AGENTS.md 结构区块（登记但不计入 30）──────────────────
    "L0-S01": FROZEN_TARGET,  # Before Acting Checklist
    "L0-S02": FROZEN_TARGET,  # 分层加载 + 晋升细则
}

__all__ = [
    "FROZEN_TARGET",
    "LOCUS_TARGET_COMPONENT",
    "is_frozen_locus",
    "is_locus_id",
    "locus_target_component",
    "missing_target_mappings",
    "resolve_locus_component",
]


def locus_target_component(locus_id: str) -> Optional[str]:
    """该位点的靶面归属；未登记返回 `None`。

    未登记 ≠ 冻结：**未登记的位点**按「未知组件」处理（提案入口另有
    拒绝分支），**已登记但归属 `"frozen"`** 才表示「不是提案靶面」。
    两者混同会让错误信息指向错误的修复方向。
    """
    return LOCUS_TARGET_COMPONENT.get(locus_id)


def is_locus_id(value: str) -> bool:
    """这个 `target_component` 是不是登记在册的治理 locus。"""
    return value in LOCUS_TARGET_COMPONENT


def is_frozen_locus(locus_id: str) -> bool:
    """该位点是否被判定为「不是提案靶面」。"""
    return LOCUS_TARGET_COMPONENT.get(locus_id) == FROZEN_TARGET


def resolve_locus_component(locus_id: str) -> Optional[str]:
    """该位点归管的**可提案组件名**；冻结或未登记返回 `None`。

    返回 `None` 有两种含义，调用方必须先用 :func:`is_locus_id` 区分：
    未登记（→ 未知组件）与已登记但冻结（→ 明确不是提案靶面）。
    """
    target = LOCUS_TARGET_COMPONENT.get(locus_id)
    if target is None or target == FROZEN_TARGET:
        return None
    return target


def missing_target_mappings(locus_ids: Iterable[str]) -> tuple[str, ...]:
    """清单登记了、但映射表里**没有归属**的位点（无孤儿判据）。

    返回空元组 = 无孤儿。清单新增位点而映射表没跟上 ⇒ 这里报出来。

    **未映射 ≠ 可提案**：未映射的位点在提案入口按「未知组件」被拒
    （fail-closed），本函数只负责让漂移**可见**。
    """
    return tuple(sorted(x for x in locus_ids if x not in LOCUS_TARGET_COMPONENT))

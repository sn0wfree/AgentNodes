# Tier 0 与「30 项原则」缺口分析（2026-12-10）

> 性质：**差距分析 + 补齐建议**，不含实现。
> 触发：整理版基线 §8 第 6 项——“代码 `TIER0_COMPONENTS` 只冻结 4 项组件，
> 而原则层要求 30 个 locus 全属稳定层”，该缺口至今未解。
> 依据：`genome_proposals.py` / `validation_gate.py` / `tier0_snapshot.py` /
> `locus_registry.py` / `gene-locus-manifest-20261206.json` / `compact_config.py`
> 的 2026-12-10 工作树实测。

---

## 1. 两者的定义与适用范围

### 1.1 Tier 0 —— 代码里的**变异权限白名单**

| 项 | 内容 |
|---|---|
| 定义位置 | `kernel/evolution/genome_proposals.py:31-38` `TIER0_COMPONENTS` |
| 成员 | **4 个组件名**：`budget` / `stop_policy` / `state_machine` / `methodology` |
| 粒度 | **组件级**（一个字符串 key），不是条款级 |
| 作用 | `GenomeProposal.new()` 构造时抛 `TierViolation`；`validation_gate.py:387` 验证时二次拒绝 |
| 配套 | `tier0_snapshot.py::collect_tier0()` 采 4 类冻结值写入 `GenomeVersion.tier0_frozen`，可回答“某版本生效时预算是多少” |
| 可变性 | **冻结**：不可提案、不可变异；值只被快照、被继承 |

**Tier 1（对照）**：`prompt` / `skill` / `tool_set` / `compaction` 四个组件（2026-12-07 移除 `graph_shape`）。
`compaction` 再按字段分轴，只有 `PROPOSABLE_COMPACTION_FIELDS` 四项可提案
（`tail_turns` / `preserve_recent_tokens` / `quality_decay` / `summary_template`）。

### 1.2 30 项原则 —— 清单里的**身份与稳定标记**

| 项 | 内容 |
|---|---|
| 定义位置 | `kernel/evolution/gene-locus-manifest-20261206.json` |
| 成员 | **30 个 locus**：`L0-P01..P10`（AGENTS.md 核心原则）+ `R-001..R-020`（rules.md 规则）；另 2 个结构块 `L0-S01/S02` |
| 粒度 | **原则级 / 规则级**（一条原则或一条 R-规则 = 一个 locus） |
| 字段 | `id` / `kind` / `tier` / `source` / `start_line` / `end_line` / `title` / `level` / `content_sha256` / `version` / `status` |
| `tier` 实测值 | **30 个全为 `"stable"`**，2 个结构块为 `"meta"` |
| 作用 | `locus_registry.py` 用它做身份解析与内容校验（`rule:R-002@f6e53199` 带哈希短前缀） |
| 可变性 | **语义上冻结**（裁决③：定义源、登记现状），但代码里无强制 |

### 1.3 一句话区分

> **Tier 0 是「不许改什么」的闸；30 locus 是「有什么、长什么样」的身份证。**
> 前者管权限，后者管身份。两者本应同源，当前却是两套体系。

---

## 2. 逐项对照

| 维度 | Tier 0 | 30 项原则 | 差距 |
|---|---|---|---|
| **目标要求** | 冻结不可提案的四类组件 | 裁决③：定义源登记现状，不改写不增补 | 目标一致（都要求稳定），但实现路径不同 |
| **覆盖范围** | 4 个组件名 | 30 条治理文本 + 2 结构块 | **4 vs 30**：26 个 locus 有“稳定”标签却无冻结机制 |
| **粒度** | 组件级字符串 | 原则/规则级，带行段与内容哈希 | **组件 vs 条款**：无法定位“改的是哪条原则” |
| **标识方式** | `target_component` 字符串 | `locus_id` + `content_sha256` 短前缀 | **两套 ID**，无映射表 |
| **强制点** | 构造时 `TierViolation` + gate 二次拒绝 | **无**：`tier` 字段只被 `locus_registry.py:281` 读成字符串，全仓零决策消费 | **30 个 stable 是纯标签**，改 manifest 不触发任何拒绝 |
| **快照** | `tier0_frozen` 写进每个GenomeVersion | `content_sha256` 写进 manifest，但不是按版本的快照 | 一个随版本继承，一个全局最新——**无历史对照** |
| **漂移检测** | 无专门闸（冻结值随代码变） | `gene_locus_inventory.py --check`（已注入验证） | 30 侧有闸、Tier 0 侧无；方向不对称 |
| **提案靶面** | 只能传 4 个 Tier 0 名之一才能被拒 | locus ID **不能作为 `target_component`**——传 `R-002` 直接 `TierViolation: unknown target_component` | **身份体系无法接入提案流程** |

---

## 3. 主要差距、成因、影响与风险

### G1 · 两套身份体系，无映射（**P0**）

- **差距**：Tier 0 用组件名，locus 用 `L0-Pnn/R-nnn`；`GenomeProposal` 只认前者，
  `locus_registry` 只认后者。
- **成因**：两者在不同批次独立产生——Tier 0 随 RSI 早期设计落地，locus 随 12-05 基因系统讨论落地；
  裁决③“定义源登记现状”只落到清单，未回流到提案层。
- **影响**：无法提出“修改 R-002 的失败字段”这类条款级提案；也无法声明“L0-P09 是 Tier 0”。
- **风险**：把 30 个 locus 接进 RSI 时，要么另造一套 ID（违反 P5 单一中枢），
  要么硬塞进 `target_component`（违反现有白名单）——两条路都会产生平行账本。

### G2 · 30 个 `stable` 是标签不是闸（**P0**）

- **差距**：全仓唯一读 `tier` 的地方是 `locus_registry.py:281` 的
  `tier=str(raw.get("tier") or "")`——只做数据传递，没有任何判断。
- **成因**：`tier` 字段由 12-06 盘点脚本写入时是**语义标注**，当时未要求代码强制。
- **影响**：把 manifest 里某条 `tier` 从 `stable` 改成 `mutable`，系统照常运行。
- **风险**：原则层宣称“30 个 locus 全锁定为稳定层”，但这是**纸面保证**。
  一旦有人按标签做事（例如生成器据此放宽检查），会得到无强制的假安全——
  与 R-011「门禁绿≠无违规」同型。

### G3 · 冻结值快照不含治理文本（**P1**）

- **差距**：`collect_tier0()` 采 budget / stop_policy / state_machine / methodology 四类，
  其中 methodology 采的是 `templates/.prompts/_common/principles.md`，**不是 AGENTS.md 的 10 条原则**；
  rules.md 的 20 条一条都没进快照。
- **成因**：tier0_snapshot 写于 11 月，早于裁决③把 AGENTS.md 定为定义源。
- **影响**：无法回答“某版本生效时，L0-P09  safety 的原文是什么”——
  而 GEP-RSI 的种系屏障要求治理文本可追溯。
- **风险**：版本链能回溯预算，却回溯不了治理底线；审计链在最关键处断开。

### G4 · 漂移闸方向不对称（**P1**）

- **差距**：30 locus 有 `--check` 注入验证过的漂移闸；Tier 0 四组件的值漂移无闸。
- **成因**：`gene_locus_inventory.py` 是 12-06 新增；Tier 0 快照是审计资产、不参与门禁。
- **影响**：治理文本改动会报警，但 `BudgetLimits` 等冻结值被改不会。
- **风险**：Tier 0 的“冻结”只冻结了提案入口，没冻结值本身——
  代码直接改预算不需要经过任何 gate，这是合法路径，但不可观测。

### G5 · 子集的语义重叠未裁决（**P2**）

- **差距**：Tier 0 的 `methodology` 与 locus `L0-P01..P10`、结构块 `L0-S02` 在语义上重叠；
  `budget`/`stop_policy` 对应三层参数体系的宿主域字段，不是 locus。
- **成因**：三套概念（RSI 组件冻结 / 治理 locus / 参数三域）各自独立形成。
- **影响**：同一条约束可能同时属于三套口径，改一处不知道另外两处要不要同步。
- **风险**：出现“文档说已冻结、代码说可提案、参数域说属宿主”的三方矛盾。

---

## 4. 补齐建议（按优先级）

### P0-1 · 建立 locus ↔ target_component 映射表

- **改什么**：在 `locus_registry` 增加 `target_component` 字段或独立映射文件，
  把 30 个 locus 归入现有四个 Tier 1 组件或标为 `frozen`。
  推荐映射：`L0-P01..P10` + `L0-S02` → `frozen`；`R-001..R-020` → 按内容归 `frozen` 或对应组件。
- **不改什么**：不新增第五个组件名；不把 locus ID 直接塞进 `target_component`（会破坏白名单）。
- **验收**：`GenomeProposal.new("R-002", ...)` 被拒且错误明确指向“ locus 非提案靶面”；
  映射表覆盖 30/30 locus，无孤儿。

### P0-2 · 让 `tier` 成为真闸

- **改什么**：在提案入口读 manifest 的 `tier`；`tier == "stable"` 的 locus 一律 `TierViolation`。
  或在 P0-1 的映射表里直接表达冻结，不再依赖 manifest 的 `tier` 字段。
- **验收**：注入测试——改 manifest 中一条 `tier` 为 `mutable`，提案该 locus 仍被拒
  （证明不靠标签）；反向注入——映射表放行一条，提案进入 gate（证明闸可开）。
  两条都按 R-019 注入法验证。

### P1-1 · 扩展 tier0 快照覆盖治理文本

- **改什么**：`collect_tier0()` 新增 `governance_loci` 项，按 locus ID 记录
  `content_sha256` + 来源行段；`methodology` 项明确指向 `L0-Pnn` 而非只采 principles.md。
- **验收**：任意 `GenomeVersion` 的 `tier0_frozen` 能回答“当时 30 个 locus 的哈希集合”；
  历史版本回放时哈希与 manifest 当时值一致。

### P1-2 · Tier 0 值漂移闸

- **改什么**：把 `collect_tier0()` 的四类值纳入 `gene_locus_inventory.py --check`
  或独立断言，检测“冻结值被代码改动”。
- **验收**：改 `BudgetLimits` 默认值 → 闸红并报出具体字段；恢复后绿。

### P2-1 · 三套口径归一

- **改什么**：在 `integration-plan-20261205.md` 或新 ADR 中明确
  Tier 0（权限）/ locus（身份）/ 参数三域（作用域）的正交关系，
  给每条治理文本标注它在三套里的位置。
- **验收**：30 个 locus 每个都有唯一三元组 `(tier0成员?, locus_id, 参数域)`；无歧义、无双重归属。

---

## 5. 不做什么

- 不把 30 个 locus 全部塞进 `TIER0_COMPONENTS`——那会把组件白名单变成另一个账号本，
  且与 `target_component` 的现有语义冲突。
- 不改 AGENTS.md / rules.md 任何字符（裁决③：登记现状）。
- 不把 manifest 的 `tier` 字段当唯一真相——它是标签，真相应在提案入口的判定逻辑。
- 不在这轮排 W0–W5 施工顺序（裁决⑥后议）。

---

## 6. 诚实边界

- 本文为静态代码核对 + 文档对照，**未跑注入实验**；
  G2 的“tier 无消费”结论来自全仓 `grep`（`src/agentnodes` 下零命中）。
- `tier0_snapshot.py` 的 methodology 采集范围只读了模块头与函数签名，
  未逐行验证它是否间接覆盖了 AGENTS.md；G3 按文档自述判定。
- 清单指纹 `a3a23a0c3c5e` 为 12-10 实测；6 项 M3 在途改动落地后可能再变。
- 未改任何源码、文档或清单，未提交。

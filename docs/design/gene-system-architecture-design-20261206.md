# 基因系统 · 架构设计（2026-12-06）

> **性质**：设计稿，**不是实施授权**。本文把「基因」从四类资产的混称收敛为可实现的
> 对象模型与分层架构；不写代码、不排最终施工波次。
>
> **输入**：
> [整理版基线](./gene-system-consolidated-20261206.md) ·
> [核心原则](./gene-system-principles-20261205.md) ·
> [位点切分](./gene-locus-cut-20261205.md) ·
> [位点清单](./gene-locus-manifest-20261206.md) ·
> [基因配置设计](./gene-config-agent-architecture-design-20261205.md) ·
> [评审](./gene-config-agent-architecture-review-20261205.md) ·
> [实施计划](./gene-config-implementation-plan-20261205.md) ·
> `docs/prompt-genome/` 研究线 · GEP-RSI v1.1 图 · R-002 走查。
>
> **基线**：HEAD `2cf12a79` + 工作树（含 `AGENTS.md` 注入、版本链 `active.json` 修复、
> 并行会话在途改动）。代码事实以 `gene-foundation-design-memory-20261205.md` §9 的
> F1–F18 与本文章节引用为准；两者冲突时，先看代码/复现，再改文档。
>
> **与既有文档的关系**：`gene-system-consolidated-20261206.md` 是**现行裁决与口径**的
> 单一入口；本文是它的**架构展开**。裁决冲突时以 consolidated 为准；对象模型/接缝
> 设计以本文为准。
> **施工计划**：D7/D8 的可执行步骤见
> [`gene-d7-d8-executable-plan-20261206.md`](./gene-d7-d8-executable-plan-20261206.md)。

---

## 0. 一句话

**基因不是「四类资产相加」，而是「一条有身份、有版本、可回滚的行为声明」。**

- **Locus**：稳定身份（如 `L0-P01`、`R-002`、`role:researcher#p3`），永不随内容变化。
- **GeneVersion**：某个 locus 的一次具体内容 + `content_sha256` + 版本。
- **GenomeVersion**：一次生效的 `{locus: gene_version}` 集合 + 选择/装配策略。
- **Expression**：某次运行实际装配出的程序 + 表达快照。
- **Phenotype / Evidence**：执行、trace、rule_check、eval、成本；**不是基因**。
- **RSI**：证据 → 提案 → 验证 → 维护者评审 → 受控 activate → 回滚；只有写回 G 层的
  变异才可遗传。

这条切分同时解决三处长期混用：参数/提示词/规则不是同一种资产；trace 不是基因；
`Tier 0`（运行时冻结）不等于「30 个稳定 locus」（治理层不可自动变异）。

---

## 1. 对「四类资产」概念图的校正

用户提供的概念图：

```text
参数 64+   提示词 23   规则 20   trace 字段
     \        |         |        /
      \       v         v       /
       +--> 基因 G（ID·内容哈希·版本·Tier）
                 |
                 v
          行为与判定（执行·观测·eval）
                 |
                 +---- 写回才遗传（Tier 0 冻结不可写）
```

这张图作为**资产盘点**是有效的，但它把三个不同层次画成了同一层。校正如下：

| 图中的框 | 实际类别 | 归属 | 是基因吗 | 处理 |
|---|---|---|---|---|
| 参数 64+ | **参数槽位**（settings / LoopSpec） | L4 / L3 | **登记为参数，不是行为基因** | 首批只登记、不调优；密钥/敏感值排除 |
| 提示词 23 | **倾向基因**（Tier 1 载体） | L2 `templates/.prompts` | **是**（role prompt / skill 块） | 可提案、可验证、可回滚；需 locus 化 |
| 规则 20 | **稳定定义**（AGENTS.md 原则 + rules.md） | L0/L1 治理层 | **是**（30 个原则级 locus） | 只登记现状；不自动变异；维护者显式编辑 |
| trace 字段 | **表型/观测 schema** | L3/L4 trace/event | **不是** | 用 `gene_id` 外键回连；不进入基因组 |
| 「基因 G」框 | 把 locus / gene version / genome 混成一个 | — | — | 拆成三层对象（见 §2） |
| 「行为与判定」框 | E 表达 + P 表型 | L3 / evals | **不是** | 执行、观测、评估分层 |
| 虚线「写回才遗传」 | RSI 回路 | L3 / L1 | — | 证据 → 提案 → 验证 → 评审 → activate；不是基因组成 |

**参数规模的时点更正**：图中写 64+、consolidated 写 64；2026-12-06 实测
`foundation/config/settings.py::ENV_TABLE` 为 **70** 项（含新增的 governance 两项）。
数字会随配置演进漂移，引用时必须带时点；本文用「70（2026-12-06 实测）」。

**最重要的纠正**：`trace 字段`不是基因的输入。把 trace 放进 G 会让被度量者用自己的
输出证明自己，破坏进程外 verifier。正确关系是 `G → E → P → evidence`，不是
`G = 参数 + 提示词 + 规则 + trace`。

校正后的总图：

```text
G · 基因组（声明层）
  ├─ stable definitions：AGENTS.md 10 原则 + rules.md 20 R-规则（30 locus，只读登记）
  ├─ tendency genes：prompt / skill / tool_set / graph_shape / compaction（Tier 1，可提案）
  └─ parameter slots：ENV_TABLE 70 + LoopSpec（首批只登记，不调优）
        │
        ▼ 选择/装配（AssemblyService）
E · 表达层：genome + task_signature + role + capabilities
  → prompt / skill / tool_set / compaction 的实际组合
  → ExpressionSnapshot（实际用了哪些基因版本、为什么、降级了什么）
        │
        ▼ 执行
P · 表型层：行为 + trace(iter/call_id) + rule_check + eval + cost
        │
        ▼ 证据（不是基因）
R · 进化层：evidence → proposal → validation → maintainer review
             → activate(new G version) → rollback
  只有写回 G 的变异可遗传；stable / Tier 0 不自动变异。
```

---

## 2. 对象模型

### 2.1 Locus / GeneVersion / GenomeVersion / Expression

| 对象 | 定义 | 关键字段 | 谁拥有 |
|---|---|---|---|
| **Locus** | 稳定身份；内容变、ID 不变 | `locus_id` · `kind` · `layer` · `authority` · `tier_class` | Gene Registry（只读） |
| **GeneVersion** | 某 locus 的一次具体内容 | `locus_id` · `version` · `content_sha256` · `source_span` · `status` · `provenance` | Gene Registry / carrier |
| **GenomeVersion** | 一次生效的基因版本集合 | `genome_version_id` · `genes{locus: version}` · `policy` · `activated_by_proposal` · `content_hash` | GenomeService |
| **Expression** | 某次运行实际装配的程序与选择理由 | `expression_id` · `genome_version_id` · `task_signature` · `selected_genes[]` · `assembly_chain` · `rendered_hashes` · `degradations[]` | AssemblyService / Recorder |
| **Evidence** | 行为与结果的观测 | `rule_check` · `trace` · `eval` · `cost` | Observation / evals |

**命名约定**：

- `gene_id` 在运行期就是 **locus_id**；一条「基因」的当前内容由 `active_version` 决定。
- 不再用「gene G」同时表示身份、内容和集合；三种东西分开命名，避免再次出现
  「ID 变了但内容没变 / 内容变了但 ID 也变」的歧义。

### 2.2 四类资产归位

| 类别 | 例子 | 是否进基因组 | 是否可自动变异 | 说明 |
|---|---|---|---|---|
| **稳定定义** | AGENTS.md 10 原则 + rules.md 20 R-规则 | 是（`tier_class=stable`） | 否（维护者显式编辑） | 30 个 locus；只登记现状；运行时是否注入是另一问题 |
| **倾向基因** | role prompt、skill、tool_set、graph_shape、compaction | 是（`tier_class=tendency`） | 是（提案 → gate → 评审） | Tier 1 五类；当前主要可测面 |
| **参数槽位** | `ENV_TABLE` 70 项、`LoopSpec` 六组 | 是（`tier_class=parameter`） | 首批否 | 只登记身份/值/作用域；预算/停止等属运行时 Tier 0 |
| **表型证据** | trace、rule_check、eval、cost | 否 | — | 用 `gene_id` / `genome_version_id` 回连；不是基因 |

### 2.3 建议的对象 schema（设计稿，非代码）

```jsonc
// GeneVersion（注册表返回的只读描述）
{
  "locus_id": "R-002",
  "kind": "rule",                    // principle|rule|prompt|skill|tool_set|graph_shape|compaction|parameter
  "layer": "L1",                     // 治理层/物理层口径另见 §3.2
  "authority": "governance",         // governance|templates|settings|code
  "tier_class": "stable",            // stable|tendency|parameter
  "version": 3,
  "content_sha256": "…",
  "source": {"file": ".rules/rules.md", "start_line": 33, "end_line": 49},
  "status": "active",                // active|proposed|deprecated|retired
  "provenance": {"origin": "…", "created_at": "…", "evidence_refs": []},
  "relations": [{"type": "depends_on", "target": "R-004"}],
  "verifier": {"type": "script", "ref": "scripts/arch/check_env_access.py"}
}

// GenomeVersion
{
  "genome_version_id": "gv-…",
  "genes": {"R-002": 3, "role:researcher#p3": 1, "skill:json-output": 2},
  "policy": {"selection": "global", "task_signature": "…"},
  "content_hash": "…",
  "tier0_frozen": {"budget": "…", "stop_policy": "…"},
  "activated_by_proposal": "gpr-…",
  "activated_at": "…"
}

// ExpressionSnapshot
{
  "expression_id": "exp-…",
  "genome_version_id": "gv-…",
  "task_signature": "…",
  "selected_genes": [
    {"locus_id": "R-002", "version": 3, "content_sha256": "…", "reason": "stable-definition"},
    {"locus_id": "role:researcher#p3", "version": 1, "content_sha256": "…", "reason": "tier1"}
  ],
  "assembly_chain": ["PromptBuilderFactory", "SkillRegistry", "ToolRegistry", "CompactConfig"],
  "rendered_hashes": {"system_prompt": "…", "tool_schema": "…"},
  "degradations": [{"locus_id": "tool:foo", "reason": "capability-missing"}]
}
```

### 2.4 关系

```text
Locus 1 ── n GeneVersion
GenomeVersion n ── m GeneVersion (by locus/version)
Expression 1 ── 1 GenomeVersion
Expression 1 ── n RuleCheck
Proposal n ── m Locus (targets)
Proposal 1 ── 0..1 Approval
RuleCheck n ── 1 Locus (gene_id)
RuleCheck n ── 1 Expression / session (iter/call_id)
Eval n ── 1 GenomeVersion (scorecard fingerprint)
```

---

## 3. 架构分层与组件

### 3.1 逻辑分层

```text
┌─────────────────────────────────────────────────────────────┐
│ L1 interfaces   CLI / API / WebUI / MCP / RSI 只读视图       │
├─────────────────────────────────────────────────────────────┤
│ L2 apps         templates/.prompts / .skills / swarm presets │
│                 （载体；不拥有身份与版本）                    │
├─────────────────────────────────────────────────────────────┤
│ L3 kernel       GeneRegistry · GenomeService · ProposalService│
│                 AssemblyService · ExpressionRecorder ·        │
│                 ObservationService · AttributionService       │
├─────────────────────────────────────────────────────────────┤
│ L4 foundation   genome_store(chain+active) · event_store ·    │
│                 trace · sqlite · config                       │
├─────────────────────────────────────────────────────────────┤
│ evals（旁挂）    golden_sets · scorecard · held-in/out        │
└─────────────────────────────────────────────────────────────┘
        ▲ 治理层（定义源，不是物理层）
        AGENTS.md 10 原则 + .rules/rules.md 20 R-规则
        ——只读登记；不因 L1/L2 目录变化而移动
```

**关键边界**：G/E/P 是语义轴，不是物理层；L0/L1 治理层与代码 L1–L4 编号是两套体系，
文档中必须加限定语（例如「治理层 L0/L1」vs「物理层 L1 interfaces」），不能混用。

### 3.2 组件职责

| 组件 | 职责 | 明确不做什么 |
|---|---|---|
| **GeneRegistry** | locus 身份、版本、内容哈希、source span、关系、状态；只读查询 | 不执行、不装配、不写 carrier |
| **GeneCatalog** | 按 `GeneVersion` 定位/读取 carrier 内容（prompt/skill/config） | 不做选择策略、不做版本裁决 |
| **GenomeService** | 组合/激活/回滚 genome；维护 active pointer；版本链 | 不解析 carrier、不跑 eval |
| **ProposalService** | 创建提案、验证、`pending_review`、审批、激活请求、回滚记录 | 不直接写 active genome；不绕过审批 |
| **AssemblyService** | 按 genome + task_signature + role 选择基因，渲染 prompt/tool/skill/compaction，产出 ExpressionSnapshot | 不在每次迭代里读全局配置；不修改 genome |
| **ExpressionRecorder** | 持久化表达快照；查询 | 不决定选哪些基因；不写业务表 |
| **ObservationService** | 写 `rule_check` / 事件；按 gene_id + iter/call_id join | 不自评、不改 verdict 来源 |
| **AttributionService** | 只读 join：gene → 行为点 → eval → 提案 | 不做因果断言；不替代人工评审 |
| **Governor** | stable/tendency/parameter 策略、审批权限、冲突/失败语义 | 不由被度量 agent 改写 |
| **RSI Driver** | 证据 → 提案 → 验证 → 请求评审 | 不能直接 activate；不能改 gate |

### 3.3 中枢：逻辑统一，不是物理搬家

P5 的「单一中枢」应落成**逻辑中枢**：

- **唯一身份分配**：`GeneRegistry` 发 `locus_id`；其他模块不得自造。
- **唯一版本入口**：`GenomeService.activate()` 只接受已批准提案；`ProposalService` 是唯一提案写入口。
- **唯一真相查询**：当前 genome / gene version 只问中枢；不读散落的文件时间戳。
- **唯一回滚锚**：`GenomeService.rollback_to(version_id)`；不从进程状态猜。

**不物理搬家**：settings / templates / genome_store 可以留在原位；中枢只做 ID/版本/
真相/回滚的裁决。任何资产若存在两个可写入口，就不算中枢化。

**层门禁问题**：当前 `kernel/agent/prompt/builder.py` 用 `read_text()` 直接读 L2 的
`templates/.prompts`，import 门禁看不见。架构要求：

1. 基因 carrier 由 `GeneCatalog` 统一读取；kernel 其他模块不直接 `read_text` 基因文件；
2. 每个 carrier 在 registry 中登记 `authority` + `content_sha256` + `source`；
3. 门禁至少校验「登记的 hash 与文件一致」；层归属仍按 `layer_matrix.py`，不因基因系统
   把 L2 资产搬进 L3。

### 3.4 载体 / 权威 / 变异矩阵

| 资产 | 物理载体 | 权威 | `tier_class` | 变异方式 |
|---|---|---|---|---|
| AGENTS.md 10 原则 | 仓根 / 外部 gist | 治理定义源 | `stable` | 维护者显式编辑；RSI 可提案但不自动生效（待裁决） |
| rules.md 20 R-规则 | `.rules/rules.md` | 治理定义源 | `stable` | 同上 |
| role prompt | `templates/.prompts/*.md` | L2 carrier | `tendency` | Tier 1 提案 → gate → 评审 → activate |
| skill | `templates/.skills/<name>/SKILL.md` | L2 carrier | `tendency` | 同上 |
| tool_set | `ToolRegistry` + policy | L3 机制 | `tendency` | 只做减法；提案 → gate |
| graph_shape | `apps/swarm_presets` / workflow | L2 carrier | `tendency` | 提案 → gate |
| compaction | `CompactConfig` | L3/L2 配置 | `tendency` | 提案 → gate |
| 参数 | `settings.ENV_TABLE` / `LoopSpec` | L4/L3 | `parameter` | 首批只登记；预算/停止等为运行时 Tier 0 |
| trace/eval | trace/event/scorecard | L3/L4 | `evidence` | 不进入基因组 |

### 3.5 Tier 0 / stable / tendency 的正交关系

| 轴 | 取值 | 作用 | 代码现状 |
|---|---|---|---|
| **运行时冻结** | `TIER0_COMPONENTS` = budget / stop_policy / state_machine / methodology | 运行时不可被提案改写 | `genome_proposals.py` / `validation_gate.py` / `skill_memory.py` |
| **变异频率/治理** | `stable` / `tendency` / `parameter` / `evidence` | 决定谁可提案、谁可自动生效 | 设计层；尚无统一注册表 |
| **提案组件** | Tier 1 五类 prompt / skill / graph_shape / tool_set / compaction | 当前 gate 的变更对象 | `TIER1_COMPONENTS` |

**不要强行把 30 个 stable locus 塞进 `TIER0_COMPONENTS`**：

- `TIER0_COMPONENTS` 是**运行时保护**（参数/停止/状态机/方法论），不是治理文本分类。
- 30 个 stable locus 是**治理定义**，其中很多并不参与运行时注入（例如 R-013 提交纪律）。
- 正确映射：`tier_class=stable` → `mutation_policy=maintainer_only`；`TIER0_COMPONENTS`
  继续管运行时冻结；两者可以重叠，但不是同一集合。
- consolidated §8 第 6 项「代码 Tier 0 只有四项，与 30 locus 全稳定不一致」因此不是
  bug，而是**两个轴被误当成一个轴**；本文明确拆开。

---

## 4. 关键流程

### 4.1 登记（只读，已完成治理层）

```text
AGENTS.md / rules.md
  → gene_locus_inventory.py（原则级解析）
  → gene-locus-manifest-20261206.json（30 locus + hash + source span + relations）
  → --check 门禁（注入法验证会红）
```

现状：30 个 locus、2 个结构区块、5 条 R→R 引用边、2 条层间引用；清单指纹
`f2dba3f6639c…`；`--check` 通过。**AGENTS.md / rules.md 未改一个字符**。

下一步登记（未做）：role prompt / skill / 参数槽位。原则同上：只读、稳定 ID、
内容哈希、source span；不先做通用规则语言。

### 4.2 选择与装配（E 层）

```text
input: role, task_signature, workspace, available capabilities
  → GenomeService.current()（当前全局 genome；task_signature 先作标签）
  → 选择 gene versions（stable/tendency/parameter）
  → GeneCatalog 读取 carrier
  → AssemblyService:
       prompt  = PromptBuilder / _compose
       skill   = SkillRegistry
       tool_set= ToolRegistry 交集（只减不加）
       compact = CompactConfig replace
  → ExpressionSnapshot（selected genes + rendered hashes + degradations）
  → 执行
```

**现状约束（必须写进设计）**：

- `task_signature` 当前**不参与选择**；先按「全局 genome + 签名标签」实现，避免
  假装有 per-signature 选择。若要 per-signature，需新增 `SelectionPolicy` 与存储。
- 生产有 **3 处直接 + 1 处间接** `resolve_harness()`；`harness_resolver.assemble()`
  仍只被测试使用。装配口不统一，表达快照没有天然落点；必须先收口或明确「多入口」。
- `apply_tool_set` / `apply_skill_set` 生产未调用，逻辑在 `ToolRegistry.resolve_harness_for`
  与 `PromptBuilder._resolve_skill_block` 内联重复；收口时一并处理。

### 4.3 表达快照（E → P 的桥）

**字段**（见 §2.3）：`genome_version_id`、`task_signature`、`selected_genes[]`、
`assembly_chain`、`rendered_hashes`、`degradations`、`workspace/session`。

**落点**：优先复用 trace / event_log，新增 `genome_snapshot` entry；不先建独立账本。
若现有 trace 的权限/一致性不足，再评估独立只读账本。

**写入语义**：

- 普通聊天：best-effort；失败发事件，不阻塞主流程。
- RSI / eval 运行：**必须成功**；否则无法归因，本轮判为无效（不是「无退化」）。

**粒度**：一次装配一条；重装配追加，不覆盖。保留策略先定（不删 / 按大小轮转），
再上线；trace 当前无 GC。

### 4.4 观测与归因（P 层）

```text
执行 → tool_call/tool_result（iter/call_id）
     → rule_check {gene_id, verdict, channel, evidence{iter, call_id, span}, genome_version_id}
     → eval scorecard {genome_version_id, expression_id, metric, cost, tokens}
     → AttributionService（只读 join）
```

四层观测必须分开：**在场 / 触发 / 遵守 / 结果**。没有触发场景时，零观测不能解释为
「规则无效」。条款效应以触发场景集为主表型；held-in 47 只看一般行为，held-out 23
只判回归；禁止用 47/23 分数差当条款效应量。

### 4.5 提案与进化（R 层）

```text
证据 → ProposalService.create(targets, change, evidence_refs)
     → ValidationGate（held-in/held-out/cost；per-component schema）
     → pending_review（维护者）
     → approved（记录 reviewer / evidence / time）
     → GenomeService.activate(proposal_id)（校验 approved）
     → 新 GenomeVersion + ExpressionSnapshot
     → rollback_to(version_id) 可回滚
```

**必须修的三处**（详见 `gene-foundation-design-memory-20261205.md` §9）：

1. **验证链消费 genome**：D8-1 已修——eval runner 走 `assemble_loop_parts` +
   `task_signature` + compaction，不再用硬编码 prompt。
2. **change schema**：D8-2 已修——prompt 顶层 `{"text": ...}` 会被
   `validate_change` 拒绝；role-keyed 形状才合法。
3. **审批/生效分离**：D7-1/2/3/4 已落地——`pending_review` + `ProposalService` +
   `ProposalStore` + CLI + `activate_approved`；gate 不再自动 activate；replay
   用进程内 overlay，`chain.jsonl` 不再写 `replay:` 临时版本。剩余显式
   `harness_source` 注入（可选硬化）。

**版本链修复（2026-12-06 工作树）**：`GenomeStore` 新增 `active.json`（`version_id`
权威指针），`GenomeVersionStore._resolve_active_index()` 按 ID 恢复；旧库整数游标一次性
迁移；指针损坏/越界显式失败。`tests/test_genome_persistence.py` 19 passed（目标测试，
未跑全量）。本文的架构以该修复为前提，但提交前仍需全量门禁。

### 4.6 失败语义

| 情形 | 语义 | 理由 |
|---|---|---|
| 单条强制规则缺执行能力 | 视 `enforcement`：`hard` 拒绝受保护动作/装配；`advisory` 跳过 + 事件 + 快照标记 | 不能静默把提示当强制 |
| 配置/注册表格式非法 | 整次装配拒启 | 配错不猜默认 |
| 可识别规则冲突 | 拒绝装配该项并可见上报 | 冲突不能静默 |
| 不可识别冲突 | 维护者评审；不可上线 | 自然语言冲突不能保证自动识别 |
| 表达快照写失败 | RSI/eval 判无效；普通运行可见降级 | 无快照无法归因 |
| 版本指针损坏/越界 | 显式失败，不静默改指 | 恢复错版比崩溃更危险 |
| 评测候选未变化 | 判 replay 无效，不判「无退化」 | 防止 no-op 提案被激活 |

---

## 5. 关键设计决策（推荐）

| # | 决策 | 推荐 | 理由 |
|---|---|---|---|
| D1 | trace 是否入基因 | **否** | P6；自证问题；证据用 gene_id 回连 |
| D2 | 四类资产是否都叫基因 | **否**：stable / tendency / parameter / evidence 四类 | 变异权限与载体不同 |
| D3 | 30 stable locus 是否塞进 `TIER0_COMPONENTS` | **否**，两轴分开 | 运行时冻结 ≠ 治理层不可自动变异 |
| D4 | `task_signature` 是否按签名选不同 genome | **先全局 + 标签**；per-signature 作为后续 policy | 当前代码不选择；避免假装 |
| D5 | 表达快照落点 | **trace/event 的 `genome_snapshot`**；不先建独立账本 | 零新存储；先证明现有介质不足 |
| D6 | 中枢物理还是逻辑 | **逻辑**：ID/版本/真相/回滚单点；文件留原位 | 避免物理搬迁与双份漂移 |
| D7 | 提案/审批/生效 | **三段分离**；stable 可被 RSI 提案但只能维护者批准生效 | 满足「所有选项可提案」+「不得自行生效」 |
| D8 | 评测 harness | **必须走生产装配核**；候选必须变化 | 不消费 genome 的验证是自证 |
| D9 | 参数首批 | **只登记，不调优**；密钥排除 | 用户裁决「不涉及参数」+ 统计功效 |
| D10 | 版本指针 | **version_id 权威指针**；损坏拒启 | 已用 active.json 修复；整数游标只作迁移 |

---

## 6. 与现有代码的映射与缺口

| 设计组件 | 现有代码 | 状态 | 缺口 |
|---|---|---|---|
| GeneRegistry | `scripts/dev/gene_locus_inventory.py` + manifest | **治理层已有** | 无运行时 registry；prompt/skill/参数未登记 |
| GeneCatalog | `templates` read_text、`SkillRegistry`、`settings` | 部分 | 无统一 hash/authority；kernel 直接读 L2 |
| GenomeService | `GenomeVersionStore` + `GenomeStore` | **已有**；`active.json` 指针修复已入库 | 无内容哈希；需后续审计硬化 |
| ProposalService | `GenomeProposal` + `ValidationGate` + `ProposalService` + `ProposalStore`（2026-12-06） | **D7-1/2/3/4 已落地**：`pending_review` / `reviewed_by` / store-backed approve/activate / CLI / replay overlay / `activate_approved` 守门 | replay 仍用进程内 overlay；显式 `harness_source` 可后续硬化 |
| AssemblyService | `assemble_loop_parts` / `PromptBuilder` / `harness_resolver` | 部分 | 3+1 入口；`task_signature` 不选择 |
| ExpressionRecorder | 无（`genome_snapshot` 零命中） | **缺** | 字段/落点/保留策略 |
| ObservationService | trace `iter/call_id` | 部分 | 无 `gene_id` / `rule_check` |
| AttributionService | 无 | **缺** | join/report |
| Governor | `TIER0_COMPONENTS` 四项 | 部分 | stable/tendency/parameter 策略 |
| Eval harness | `golden_eval` + `run_evals_llm` + `assemble_loop_parts` + `expression.py` | **D8-1/2/3 已落地**：role/task_signature + change schema + effect check；D8-4 基线 0.965/0.820 | 仍用进程内 overlay；候选 gate 因 429 未验证 |
| RSI Driver | `apps/evolution/cycle_driver` + `interfaces/rsi_wiring` | 有 | 自动批准；replay 落盘 |

---

## 7. 分阶段落地（设计建议，不是施工令）

| 阶段 | 内容 | 验收 | 前置 |
|---|---|---|---|
| **0. 裁决** | 确认 §5 的 D1–D10；确认 stable 提案是否允许 RSI 创建 | 决策表逐项有结论 | — |
| **1. 只读注册** | 30 locus 已有；扩展 role prompt / skill / 参数槽位 | 清单 `--check` 可重复；无内容改写 | 0 |
| **2. 版本与审批** | 提交 active.json 修复；D7-1/2/3/4 已有 `pending_review` / `ProposalService` / `ProposalStore` / CLI / overlay / `activate_approved` | 回滚→重启→激活测试；未批准不可生效 | 0/1 |
| **3. 装配收口** | 3+1 入口收口；`assemble()` 成为生产入口或明确多入口；快照落点 | 一处装配；快照可反查 | 2 |
| **4. 评测接线** | D8-1/2/3 已让 eval runner 走生产装配核、校验 change 形状并在 gate 前拒绝 no-op；D8-4 基线已跑，候选因 429 未验证 | 改变 prompt 的提案确实改变候选；no-op 被拒 | 3 |
| **5. A1'** | 1 提案 + 1 次 gate；触发场景集 | 第一份真实 Δeffect；假 null 可识别 | 4 |
| **6. 观测归因** | `rule_check` + join + 健康度 | gene→行为点→分数可回查 | 3/5 |
| **7. 治理/退役** | 审批 UI/CLI；零表达退役；held-out CI | 回滚演练；审计链完整 | 2/6 |

**排序理由**：表达式快照与 A1' 都依赖「装配口 + 评测消费 genome」；审批与版本恢复是
「可回滚」的前提；只读注册可以先做且不改变行为。

---

## 8. 待裁决问题

1. **stable 提案**：RSI 是否可以对 30 个 stable locus 创建提案？若可以，提案只进
   `pending_review`，不自动生效；若不可以，需说明与「所有选项可提案」的差异。
2. **locus 编号规则**：稳定序号 + 内容哈希双轨？删除/拆分/合并是否复用 ID？（推荐不复用）
3. **prompt/skill 的 locus 粒度**：role prompt 整篇一条，还是 clause 级？Tier 1 当前是整段替换。
4. **task_signature 语义**：全局 + 标签，还是 per-signature 选择？若是后者，选择策略存哪。
5. **表达快照粒度/保留**：会话/回合/装配；trace 无 GC，先定策略。
6. **审批角色/证据**：谁签、留什么、是否双人、紧急回滚谁有权。
7. **中枢形态**：逻辑统一是否足够？是否需要把 settings/templates 的读入口收进 GeneCatalog。
8. **参数边界**：70 项 env 全部登记，还是只登记行为相关子集？密钥如何排除。
9. **held-out CI**：23 条在仓外；复制进 CI 制品，还是只在有 held-out 的环境验证。
10. **与 W0–W5 的关系**：并入 W1 边界收口，还是另立波次？在途 8 个 `src/` 文件未收口前不动装配链路。
11. **成本基线**：整文件注入、resolver、快照写入、held-out 回放的真实成本。

---

## 9. 来源

| 结论域 | 来源 |
|---|---|
| 现行裁决/原则/边界 | `gene-system-consolidated-20261206.md` §2–§4；`gene-system-principles-20261205.md` §0–§8 |
| 30 locus 与结构区块 | `gene-locus-cut-20261205.md` §2–§4；`gene-locus-manifest-20261206.{md,json}`；`scripts/dev/gene_locus_inventory.py` |
| 位点 hash/行号/指纹 | `gene-locus-manifest-20261206.json`：30 loci、2 structural、`locus_set_sha256=f2dba3f6639c…` |
| 配置化边界/治理闸/四层观测 | `gene-config-agent-architecture-design-20261205.md` §3–§6 |
| 独立评审/缺口 | `gene-config-agent-architecture-review-20261205.md` §1–§6 |
| 六阶段/W 波次 | `gene-config-implementation-plan-20261205.md` §3–§8 |
| 代码级 P0/P1 事实 | `gene-foundation-design-memory-20261205.md` §9（F1–F18） |
| 版本链修复 | 工作树 `foundation/storage/genome_store.py`（`active.json`、`load_active`）· `kernel/orchestration/genome_version.py`（`_resolve_active_index`）· `tests/test_genome_persistence.py`（19 passed） |
| 提案/Tier | `kernel/evolution/genome_proposals.py` · `validation_gate.py` · `orchestration/genome_version.py` |
| 装配/评测 | `kernel/agent/factory/harness_resolver.py` · `prompt/builder.py` · `loop/assembly.py` · `evals/run_evals_llm.py` · `kernel/evolution/golden_eval.py` |
| G/E/P/种系屏障 | `docs/GEP-RSI 架构说明图 · v1.1 校准版.html` |
| 12-02 重定位/47+23/A1' | `docs/prompt-genome/重规划 · 20261202 · 前提漂移与重新定位.md` §2–§6 |
| 可行性/困难 | `docs/prompt-genome/可行性研究 · 困难与证伪点 · 20261120.md` §0–§7 |

---

## 10. 诚实边界

- 本文是**架构设计**，不是实施授权；D1–D10 与 §8 未裁决前不得据此施工。
- 代码状态是 2026-12-06 工作树：版本链 `active.json` 修复**未提交**；`tests/test_genome_persistence.py`
  19 passed 是目标测试，不是全量门禁。
- F1（eval 不消费 genome）、F4（change 形状）等结论来自静态读码；未用真实 provider 跑 A1'。
- 30 locus 清单只覆盖 `AGENTS.md` + `rules.md`；prompt/skill/参数尚未切分。
- 数字（70 / 23 / 20 / 30 / 6 / 47 / 23）有时点；并行会话仍在改动，引用须带日期。
- 本文没有改 `AGENTS.md` / `rules.md` / 任何实现代码；也没有提交。

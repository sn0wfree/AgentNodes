# 文档记忆 · 基因系统（Gene System）

> **性质**：本项目的**设计记忆**——把「其他 agent 产出的 gene 设计资料」与「本仓现状」对齐后的
> 梳理结论、评估结果与来源固化于此，供后续讨论与实施直接引用。
> **本轮动作**：只读梳理与评估。**未改任何实现代码**，未施工。
> **核验基线**：`refactor/session-lifecycle-kernel` @ `89b5aa57`（工作树含并行会话在途改动）。
> **标注**：**[已确认]** = 本轮实测或读码确认；**[推断]** = 由已确认事实推导；**[未确认]** = 需进一步验证。
> **来源标记**：每条结论后括注来源（`→` 后为出处），§8 为完整来源索引。
> **后续（2026-12-05 深夜）**：代码级复核、P0 版本恢复/验证链断点与更正见
> [`gene-foundation-design-memory-20261205.md`](./gene-foundation-design-memory-20261205.md) §9；
> 两文冲突时以该节为准（尤其本文 §0 的“换主战场”表述）。

## 0. 一句话

基因系统的**方向成立且仓内已有大半条链路**；2026-12-05 的裁决把 AGENTS.md 定为**基因组的定义源**
（登记 30 个 locus 的稳定层），**日常 RSI 变异靶面仍在 Tier 1**（`templates/.prompts` / `.skills`）——
**定义源在 L0/L1，变异靶面在 Tier 1**（据 `gene-system-principles-20261205.md` §3.1、
`gene-locus-cut-20261205.md` §4.1，23:09 补记）。

**但仓内现有四处 P0 事实缺陷，使「可追溯进化」「可回滚」目前只是口径**：① 默认 golden eval 不消费被激活的
基因组（候选与基线跑同一配置）；② 版本链回滚后重启恢复错版；③ 验证通过即自动批准并生效，无维护者评审态；
④ 提案 `change` 形状与 resolver 契约不匹配，会静默 no-op 并被 gate 判为「无退化」。
⇒ 当前最紧急的不是「建基因系统」，而是先修这三处 + 收口装配口。详见
`gene-foundation-design-memory-20261205.md` §9（该文 §9 为代码级复核，与本文冲突时以 §9 为准）。

## 1. 资料地图（读了什么）

| 文档 | 性质 | 状态 |
|---|---|---|
| `docs/design/gene-system-principles-20261205.md`（本轮附件） | 原则层 · 六条核心原则 P1–P6 + 六项用户裁决 | 未跟踪 · **本轮输入** |
| `docs/design/gene-system-design-discussion-20261205.md` | 系统设计讨论 · 概念定义、四类资产归位、机制、与现状关系 | 未跟踪 · 同批 |
| `docs/design/gene-locus-cut-20261205.md` | 只读实测 · 原则级位点切分（30 个 locus） | 未跟踪 · 同批 |
| `docs/design/gene-config-agent-architecture-design-20261205.md` | 概念设计 · 规则基因概念模型与治理闸 | 已入库 `221e0d78` |
| `docs/design/gene-config-agent-architecture-review-20261205.md` | 独立评审 · 逐条核对与缺口清单 | 已入库 `221e0d78` / `89b5aa57` |
| `docs/design/gene-foundation-design-memory-20261205.md` | **底层 Gene 设计记忆**（另一 agent）· §9 为 18 条代码级复核 F1–F18；**冲突时以其 §9 为准** | 未跟踪 · **本轮 §2.9 的来源** |
| `docs/gene-config-workflow-20261205.html` | 全流程工作图（另一 agent） | 未跟踪 · **与 `docs/design/` 那份非重复**：本图=全流程视角，`docs/design/` 那份=规则生命周期视角（8 阶段 + 4 闸门）|
| `docs/gene-config-workflow-simple-20261205.html` | 极简流程图（另一 agent） | 未跟踪 · 同上，非重复 |
| `docs/design/gene-config-implementation-plan-20261205.md` | 六阶段实施计划 · 与 W 波次对表 | 未跟踪 · 本会话产出 |
| `docs/prompt-genome/` 20 份（含 INDEX、R-002 走查、重规划 20261202、可行性研究 20261120） | 研究线族 | 已跟踪 |
| `docs/GEP-RSI 架构说明图 · v1.1 校准版.html` | 架构说明图 · G/E/P 三层 + 种系屏障 | 已跟踪 |
| `AGENTS.md`（L0）+ `.rules/rules.md`（L1） | 治理层文本 · 10 原则 + 20 R-规则 | 已跟踪 |
| `docs/design/agents-md-loader-upgrade-20261205.md` | 实施设计 · AGENTS.md 加载阶段 1（含 §1.4 绕过路径清单）| 未跟踪 · **本记录 §2.6 依据** |
| `docs/agents-md-loading-industry-research-20261205.md` | 业界调研 · 各 harness 的 AGENTS.md 加载形态 | 已跟踪 |
| 提交 `6cb65aae` | `feat(governance): 新增 AGENTS.md 加载器与配置`（+283 行，含 26 passed 测试）| 已入库 · 23:18 |

## 2. 梳理结论

### 2.1 设计目标

把**参数系统、配置系统、trace、RSI 能力**（含参数、提示词、agents.md 规则逻辑）整合升级为统一
「基因系统」；基因 = 一条**可 diff、可版本化、可回滚、可归因的行为倾向声明**（→ 设计讨论 §0/§1）。

六条原则（→ 原则文档 §6）：

| # | 原则 | 一句话 |
|---|---|---|
| P1 | 倾向而非结果 | 基因决定偏向，不保证行为；判定只能统计显著 |
| P2 | 原则即基因 | 每条原则 / R-规则一个可编号、可哈希、可回滚的最小单位（**不切 bullet**）|
| P3 | 治理层为核心 | AGENTS.md + rules 是基因主战场，不是参照系 |
| P4 | 双层结构 | 底层稳定基因不可自动变异；倾向基因才是进化主体 |
| P5 | 单一中枢 | 身份、版本、真相、回滚四件事只有一个入口 |
| P6 | 表达不入基因 | trace / verdict / 分数是表型证据，用 gene_id 回连，不进基因组 |

### 2.2 核心模块与既有对应

| 概念层 | 仓内既有对应 | 状态（本轮实测）|
|---|---|---|
| 基因身份（gene_id + 内容哈希） | `kernel/evolution/locus_registry.py` | **[已确认 · 2026-12-06]** 已落地：载入 30 locus 清单；gene_id 沿用 `L0-Pxx`/`R-0xx`，文本哈希沿用清单 `content_sha256`（同一份事实、一个名字）；引用形态 `gene_id@sha8` |
| 版本链 | `GenomeVersionStore`（`genome_version.py`） | **[已确认]** 已有；`activate()` 强制 `proposal_id`（:159-160, :177）|
| 回滚锚 | `validation_gate._rollback` + `rollback()/rollback_to()` | **[已确认]** 已有 |
| 变异面 | `GenomeProposal` + `ValidationGate` 双集双门 | **[已确认]** 已有；Tier 0 构造期拒（:82-90）、Tier 1 仅 5 类组件（:41-51）|
| 表达装配 | `skill_memory.resolve()` → `harness_resolver` → `prompt/builder._compose` | **[已确认]** 已有 |
| 运行期持有 | `genome_runtime` 持有位 | **[已确认 · 2026-12-06]** 已有；工作树（并行会话）改为**按 workspace 分槽**，不再是进程级单槽 |
| 表达证据（trace） | `OPTIONAL_IRR_TRACE_FIELDS` 6 项 + iter/call_id | **[已确认 · 2026-12-06]** 存在，仍**无 gene_id 外键**（观测条目由 `rule_check.py` 按需产出，尚未接入生产 loop） |
| 规则绑定（rule_check） | `kernel/evolution/rule_check.py` | **[已确认 · 2026-12-06]** 已落地：出 `rule_check` 条目（verdict / channel / evidence），按 call_id join 请求侧与结果侧；**实测生产 trace 的迭代键是 `iteration`（不是 `iter`）**，读侧已归一 |
| 归因 join（rule → 行为点 → 分数） | `kernel/evolution/attribution.py` | **[已确认 · 2026-12-06]** 已落地：规则 → 行为点 → 提案 → 分数的只读 join；三级置信分开计数（anchored / session_only / unverified），零表达规则单列 |
| 治理层接入（AGENTS.md 注入） | `kernel/agent/prompt/governance.py`（151 行）+ 接线点 | **[已确认] 已落地但仅部分路径**，见 §2.6（基线 `6cb65aae`，23:18 合入）|

⇒ **「三件仪表零命中」曾属实**（12-02 检索结论）；**2026-12-06 三件仪表已落地**
（见上三行 + [`gene-instruments-design-20261206.md`](./gene-instruments-design-20261206.md)）。
四个判据里「可 diff」与「可归因」两项**从「不满足」转为「有机制」**——
但**机制 ≠ 已有真实观测数据**：rule_check 尚未接入生产 loop，归因报告目前只在构造样本上跑通。
### 2.3 关键流程

```
[治理层 L0/L1]  AGENTS.md 10 原则 + rules.md 20 R-规则      <- P3：主战场
       |  整文件注入已通（governance.py）；条款级编译仍缺
       v
[中枢]  gene_id 分配 / 版本入口 / 真相查询 / 回滚锚        <- P5：目前只有概念
       |
       v
[倾向层] Tier 1 五类组件（prompt/skill/graph_shape/tool_set/compaction）
       |  GenomeProposal（构造期拒 Tier 0）-> ValidationGate
       |  held-in 47 / held-out 23 * sample_size 10 * cost 门 30% * 回滚 3 次
       v
[表达]  skill_memory.resolve()（Tier 0 键结构性丢弃）
       |  harness_resolver -> prompt/builder._compose
       v
[行为]  提示性（进 prompt） / 强制性（tool_set 只做减法）
       |
       v
[证据]  trace（无 gene_id）-> 归因 join（不存在）-> 提案
```

**[已确认] 关键断层（口径已更新，见 §2.6）**：12-02 实测 F4 说「src 内无 AGENTS.md 注入点」，
该事实**在 2026-12-05 23:18（`6cb65aae`）已改变**——现在有加载器且已接线到 `ContextBuilder`。
但断层并未消失，只是**下沉了一层**：已接上的是「整份文件 → 提示词」的搬运，
缺的仍是「条款级解析 + 条款级哈希 + 按 task_signature 选规则」这层**编译契约**。
覆盖范围：`ContextBuilder`（AgentLoop 最终提示词）、`SessionController` 两个早退分支、
**插件执行器路径**均已注入；**`_registry is None` 的纯 LLM 节点**不覆盖（设计上不构造提示词）。

**[已确认] 一处易混淆点**：`prompt/builder.py:61` 的 `_PRINCIPLES_FILE` = 
`templates/.prompts/_common/principles.md`（**Tier 1 的 common 层**），**不是**仓库根 `AGENTS.md`。
即：仓内确有 common 层注入（`builder.py:26` 写明「always prepended to every role」），
但注入的是 templates 内的副本，**治理层原文并未参与表达**。

### 2.4 接口 / 数据关系

- **[已确认] 既有基因载体（Tier 1）**：`GenomeProposal.change` 是**自由 dict**，`target_component` 只到
  5 类组件，**无 locus 概念**；Tier 1 覆盖是**整段替换**（-> 原则文档 §2.3）。
  `validation_gate.py:380` 按 `TIER0_COMPONENTS` 拒；`:401` 用 `{target_component: change}` 落盘。
- **[已确认] 原则级与现状不兼容**：P2 要求「其余逐字不变」的可 diff 语义，而现行为整段替换——
  这是**原则冲突而非实现细节**（-> 原则文档 §2.3）。
- **[已确认] 变更面只到组件级**：`genome_proposals.py` 的 `TIER1_COMPONENTS` = prompt / skill /
  graph_shape / tool_set / compaction，**无 locus / 条款级字段**。
- **[已确认] 环境变量规模**：`foundation/config/settings.py` 的 `ENV_TABLE` 实测 **70 项**（见 §5；`6cb65aae` 前为 68）。
- **[已确认] 治理层规模**：`AGENTS.md` 10 个 `###` 原则标题（:10/:15/:19/:25/:29/:34/:39/:43/:48/:62）
  + 4 个 `##` 区块；`.rules/rules.md` 的 R-编号实测 **R-001…R-020 共 20 个**（27 行含引用）。

### 2.5 约束与假设

**排除集**（不是基因）：trace / verdict / eval 分数（表型证据）、实现代码、运行时编译产物、
当前会话临时状态（-> 原则文档 §1.2）。

**分层三问**（-> 原则文档 §4.3）：① 变了之后安全边界是否改变？② 是否定义「什么时候停 / 什么不能做」？
③ 是否只影响「偏向哪种做法」？三问都否 -> 不是基因。

**硬边界**（-> 设计讨论 §5）：Tier 0 四类冻结；只有写入 G 层的变异可遗传；verifier 进程外；
成本/延迟作为硬维度。

**不能做**（-> 设计讨论 §5）：不能保证同因同果（LLM 非确定性）；不能用 47/23 分数差当条款效应量；
不能让 RSI 的度量与闸门自我进化；不能把 apps 领域实现配置化。
**注意**：设计讨论原文的「不能把 AGENTS.md 规则当成 agentnodes 内可执行基因」一条，与 P3
（治理层为核心）**直接冲突**——该冲突见 §3.5 风险 2，属待裁决项而非定论。

### 2.6 2026-12-05 23:18 变更：AGENTS.md 加载器已落地（本轮复核时发现，原结论需更新）

> 本轮梳理期间（约 23:0x）`git grep AGENTS.md -- src` 仍为零命中；23:18 并行会话合入 `6cb65aae`
> `feat(governance): 新增 AGENTS.md 加载器与配置`，随后本记录复核发现该事实已改变。以下为复核后的准确现状。

**[已确认] 新增组件**：

| 项 | 内容 |
|---|---|
| 加载器 | `src/agentnodes/kernel/agent/prompt/governance.py`（151 行）|
| 接口 | `load_governance_block(*, workspace)` / `apply_governance_block(system_prompt, *, workspace)` |
| 接线点 | `kernel/agent/context/core.py:127`（占位符展开后、缓存前）；`kernel/gateway/session_controller.py:957-965` |
| 配置 | `AGENTNODES_GOVERNANCE_AGENTS_PATH`（默认空 = **关闭**）、`AGENTNODES_GOVERNANCE_MAX_BYTES`（默认 32768）|
| 稳定标记 | `<!-- agentnodes:governance:agents-md -->` … `<!-- /agentnodes:governance:agents-md -->` |
| 哈希 | **整份文件原始字节**的 sha256（截断只影响注入正文，哈希仍可与磁盘逐字节核对）|
| 截断状态 | 显式 `status: TRUNCATED (injected X/Y bytes)` / `FULL` |
| 幂等 | 提示词已含标记则原样返回 |
| 失败语义 | 缺失 / 不可读 / 超限 / 非法 UTF-8 **均不抛异常**，告警一次后跳过 |
| 配套设计稿 | `docs/design/agents-md-loader-upgrade-20261205.md`（含 `docs/agents-md-loading-industry-research-20261205.md` 调研）|

**[已确认] 明确不做（设计稿 §2.2 自述）**：不解析条款、不按 `task_signature` 选规则子集、
不改 `_common/principles.md`（Tier 0 冻结）、不做目录树自动发现、不做热重载、不改 CLI/API/Gateway 签名。

**[已确认] 覆盖范围（据 `548a7177` diff 逐条核对）**：

| 路径 | 是否注入 | 依据 |
|---|---|---|
| AgentLoop 最终提示词（`ContextBuilder.get_system_prompt`）| **是** | `context/core.py:127`，占位符展开后、缓存前 |
| SessionController 早退分支 `_turn_system_prompt` / `_system` | **是** | `session_controller.py:961/965`（设计稿 §1.4 绕过路径 ② 已补齐）|
| 插件执行器路径 | **是** | `plugins/executor.py:367` 构造 `AgentLoop(system_prompt=)` → `ContextBuilder.build_system_prompt()` 在两个分支**之后统一追加**治理块（`context/core.py:127`）；测试见 `tests/test_governance_loader.py:110-153` |
| `_registry is None` 的纯 LLM 节点 | **否** | 该分支 `return None`，不构造提示词——**设计上不覆盖** |

**对本记录三处结论的影响**：

| 原结论 | 更新后 |
|---|---|
| 「src 内无 AGENTS.md 注入点」（F4）| **已过时**：加载器与接线点均存在 |
| 「两者之间没有编译契约」| **部分成立**：搬运层已通，**条款级编译仍缺** |
| 「设计讨论称不能把 AGENTS.md 当可执行基因」| **需重新评估**：其依据正是「无接入点」，该前提已变 |

**[推断] 一处值得注意的一致性**：加载器把**整份文件 sha256** 写进治理块，这恰好是实现 P2/P3 所需的
「可编号、可哈希、可版本化」前置的**第一层**（文件级）。条款级哈希仍需另做，但方向与既有实现一致，
不需要推翻重来。


### 2.9 2026-12-06 复核：四处 P0 事实缺陷（本轮实测复核，非转述）

> 另一 agent 的 `gene-foundation-design-memory-20261205.md` §9 提出 F1–F18 共 18 条代码级结论。
> 本轮复核了其中影响本文结论的 8 条，**按证据来源分列**（不混为一谈）：
>
> - **[本轮实测]** F1、F3、F4、F5、F6、F8、F15 —— 本轮 grep / 读码 / 常量枚举直接确认；
> - **[本轮实测复现]** F2 —— 本轮在临时目录跑出确定复现（见下）；
> - **[本轮 grep 确认调用链]** F6 中「1 处经 `apply_compaction_overrides()` 间接调用」：本轮 grep 得
>   `harness_resolver.py:158` → `resolve_harness()`，链路成立；
>   该行号最初引自 §9 的 F6，本轮已独立核对。
> - **[本轮复核发现需更正]** F6 原文的链首 `session_controller.py:840` 随 3a 已失效——该处今日不再施加基因域覆盖；
>   覆盖统一由装配期 `loop/core.py::_effective_compact_config` 施加（见 `loop/core.py:631` 调 `assemble()`）。
>
> 其中 F1–F4 是 P0，直接使本文 §3.3 的 A1' 读数前提失效，故在此单列。

**[已确认 · 本轮实测复现] P0-1 · 默认 golden eval 不消费被激活的基因组（F1）**

- `evals/run_evals_llm.py:114` 用**硬编码中文 system prompt** 构造 `AgentLoop`，不调用
  `PromptBuilderFactory`，也不传 `task_signature`。
- 而 `ValidationGate` 的 replay 会临时 `activate` 提案（`interfaces/rsi_wiring.py:391-426`）。
- ⇒ **候选与基线跑的是同一配置**；`prompt` / `skill` / `tool_set` / `compaction` 四类 Tier 1 提案
  在默认评测路径中**不改变候选行为**，读数只反映噪声与采样。
- ⇒ **A1' 会产出假 null，或凭噪声通过**。§3.3 的「20 次 LLM 调用」在修好前**测不到条款效应**。
- **2026-12-06 D8-1/2/3 已修（工作树）**：`_run_one` 改走
  `assemble_loop_parts` + `task_signature` + compaction；`GoldenTask` 增可选
  `role` / `task_signature`；`validate_change` 拒绝 no-op；`ExpressionSnapshot`
  在 gate 前拒绝无变化候选。`test_eval_runner_assembly.py` 2 passed、
  `test_expression_snapshot.py` 6 passed。

**[已确认 · 本轮实测复现] P0-2 · 版本链回滚后重启恢复错版（F2）**

本轮在临时目录复现（构造签名 `GenomeVersionStore(store=store, tier0={})`）：

```
activated A = gv-6aed8dcb   |  activated B = gv-913fe593
after rollback_to(A): current = gv-6aed8dcb
activated C = gv-e2e91d21
in-memory current  = gv-e2e91d21   tier1 = {...text: C}
after reload       = gv-913fe593   tier1 = {...text: B}    <- 期望 C
MATCH = False   |  disk chain rows = 4   disk cursor = 2
```

- 成因：`activate()` 在**内存**裁剪 cursor 之后的分支（`genome_version.py:179-183`），
  而 `GenomeStore` **只追加**（`genome_store.py:55-64`）；`load_chain()` 读回全部行，
  `load_cursor()` 读整数 2，`__init__` 用这个整数索引**含被弃分支的磁盘链**，于是指向 B。
- ⇒ **`GenomeStore` 不能作为可信回滚/审计锚**；「基因组活过进程」当前不成立。
- **2026-12-06 工作树已修**：`GenomeStore` 新增 `active.json`（`version_id` 权威指针），
  `GenomeVersionStore._resolve_active_index()` 按 ID 恢复；旧库整数游标一次性迁移；
  指针损坏/越界显式失败（`gateway_wiring` 不再退化成纯内存）。`tests/test_genome_persistence.py`
  **19 passed**（目标测试，未跑全量）。
  **2026-12-06 二次修复（本批）**：版本记录 `parent_version_id`，重启沿父谱系恢复；
  `rollback()` 回直接父版本、`rollback_to()` 只接受当前祖先；写入走跨进程事务 +
  活动指针 revision 拒绝过期写者；旧血缘歧义显式失败、不猜。全量 **9,510 passed / 0 failed**、
  `batch_gate` **ALL GREEN**。复现保留为回归证据。

**[已确认 · 本轮读码] P0-3 · 审批与生效未分离（F3）**

- `validation_gate.py:397-403`：`result.ok` 后**直接** `working.to_approved()` + `self.genome.activate(...)`。
- `ProposalStatus`（`genome_proposals.py:22-27`）只有 DRAFT / VALIDATING / APPROVED / REJECTED /
  ROLLED_BACK ——**无 `pending_review`**。
- `activate(proposal_id)` 只收一个字符串，**不反查提案是否存在或已批准**。
- ⇒ 与「初期不得由 Agent 自行修改或生效、须维护者评审后处理」的裁决直接冲突；
  `proposal_id` 只是标签，不是授权凭证。
- **2026-12-06 D7-1/2/3/4 已修（工作树）**：`ProposalStatus.PENDING_REVIEW` +
  `ProposalService` + `ProposalStore` + CLI + `activate_approved` 守门；
  `ValidationGate` 通过只进 `pending_review`，不再自动 activate；批准必须带
  `reviewed_by`；replay 改为进程内 overlay，不再写生产版本链。
  D8-1/2/3 已让 eval runner 走生产装配核、拒绝 no-op（见
  `gene-d7-d8-executable-plan-20261206.md`）。
  最终验证：全量 **9,349 passed / 0 failed / 185 skipped / 15 xfailed**，
  `batch_gate` **ALL GREEN**，总覆盖 89.3%（无方向性回归）。
  D8-4 基线已跑（held-in 0.965 / held-out 0.820）；候选 gate 的 10/10 条
  held-in 任务遇 HTTP 429，replay 走 `SlotUnavailable` 被拒，真实读数未完成
  （见 `gene-a1-prime-reading-20261206.md`）。

**[已确认 · 本轮读码] P0-4 · A1' 的 change 形状与 resolver 契约不匹配（F4）**

- 文档写 `change={"text": ...}`；但 `PromptBuilder.resolve_harness_for()`（`builder.py:521-537`）
  期望的是 `prompt_version[role] = {"text": ...}` —— 前者取到的角色块是 `{}`。
- ⇒ 按文档写法构造的提案是**静默 no-op**；gate 可能把 no-op 判为「无退化」并**激活**。
- ⇒ 与 P0-1 叠加：A1' 既不改变候选、也可能被静默通过。
- **2026-12-06 D8-2/3 已修（工作树）**：`validate_change` 拒绝顶层 `text`；
  `ExpressionSnapshot` 在 gate 前拒绝无变化候选。

**[已确认 · 2026-12-06 本轮补齐] 用户裁决「回滚与批准同级」此前**未落地**：
`ProposalService` 当时只有 create / approve / activate / reject，CLI 也没有 rollback 入口
（`gene-d7-d8-executable-plan-20261206.md` §8.2 画了 `rollback(version_id)` 的 API 草图但未实现）。
本轮补齐：`ProposalService.request_rollback()` / `approve_rollback()` / `reject_rollback()`
+ `ProposalStore` 的 `rollback_id` 事件回放 + CLI `rsi rollback` / `rsi rollback-approve`。
测试见 `tests/test_rollback_approval.py`（8 项）、`tests/test_rsi_rollback_cli.py`（4 项）与并行会话追加的
`tests/test_rollback_approval_guards.py`（42 项，全部通过）。
**与自动降级回滚的区分**（两者不是一回事）：`validation_gate._rollback`（连续 3 次验证失败退锚）是
**安全机制，保持自动**——若也停到审批，退化中的基因组会一直跑在生产上；本轮新增的只是
**人工发起**的回滚（提出 → 审批 → 执行）。测试见 `tests/test_rollback_approval.py`（8 项）与
`tests/test_rsi_rollback_cli.py`（4 项）。

**这四条对本文既有结论的影响**：

| 本文原结论 | 修正后 |
|---|---|
| §3.3「A1' = 1 提案 + 1 次 gate 调用，成本已坍缩」| 成本数字仍成立，但**读数在 P0-1/P0-4 修好前无效** |
| §4.1 第 6 步「表达快照 + A1' 读数（真正的 go/no-go）」| 顺序需前移：**先修 P0-1–P0-4**，否则 go/no-go 判据本身失真 |
| §4.1 第 5 步「中枢四唯一 + 治理层编译契约」| 治理层定位已由 23:09 补记定为**定义源**（§0 已改） |
| §3.1「方向契合（高），落地条件已改善」| 补充：**四处 P0 使「可追溯进化 / 可回滚」目前只是口径** |

## 3. 评估结果

### 3.1 架构契合度 —— 中高，但有一处硬断层

**契合的部分 [已确认]**：

- 仓内已有「装配期读取 -> 运行期持有 -> 注册期封闭 -> 提案验证 -> 版本链」五环，
  基因系统**不需要从零建管线**，而是在既有链路上加一层统一身份（-> 设计讨论 §4 结论）。
- 变异/选择机器（`GenomeProposal` + `ValidationGate`）**已在生产在跑**，基因系统要做的是补仪表。
- P4 双层结构与既有 Tier 0/1 **正交**（变更频率 vs 变异权限），不冲突。

**不契合的部分 [已确认]**：

- **治理层接入只到了一半**（§2.6）：加载器已接线，但只是整文件搬运 + 整文件 sha256；
  缺条款级解析与选择。原则文档 §3.3 的三条走向（同源化 / 双轨同步 / 外部闭环）在**接入层**已不再是
  二选一难题——同源化事实上已起步；真正未决的是**条款级语义**这一层。
- **P2 原则级 vs 现行整段替换**是语义冲突（§2.4 已述）。
- **P4 在代码里没有对应物**：现行 Tier 0 只冻结四项组件（budget / stop_policy / state_machine /
  methodology），并未把 10 条核心原则登记为不可变异（-> 位点切分 §2.1 的观察，本轮复核成立）。

判定：**方向契合（高）**，**落地条件已改善**——接入层已通（整文件注入 + sha256 锚），
剩余差异集中在「条款级语义」这一件事上。这是本轮最实质的现状更新：原先的两处阻塞减为一处。

### 3.2 实现复杂度 —— 中偏高，集中在两处改造

| 改造项 | 复杂度 | 依据 |
|---|---|---|
| 给既有资产编 gene_id + 内容哈希 | **低** | 纯索引层，不改物理位置（-> 设计讨论 §4 结论）|
| trace 加 gene_id 外键 | **低** | 加字段不破坏现有 6 项 `OPTIONAL_IRR_TRACE_FIELDS`（-> 设计讨论 §4）|
| 条款级可寻址（locus） | **中** | 需新增 locus 概念；现行 `change` 是自由 dict、`target_component` 只到组件级 |
| 治理层编译契约 | **高** | 取决于三条走向；同源化需改 harness 边界 |
| 中枢（四个「唯一」） | **中高** | 需防「两个可写入口」（-> 原则文档 §5.3）|
| 触发场景库（每规则 >=3 场景） | **中高** | 要测 N 条规则需先建 3N 个场景；是 A1' 读数的真实成本大头 |

**[已确认] 两处需更正的既有表述**：

1. **装配口**：`assemble()` 在 `src/` 内**已有生产调用**（`kernel/agent/loop/core.py:631`、`kernel/agent/prompt/builder.py:486`、
   `kernel/agent/tools/core.py:935`；本轮 grep 直接确认）；生产侧**外部直调 `resolve_harness()` 仅 1 处**
   （`kernel/evolution/expression.py:83`；本轮 grep 直接确认）；
   另有 **1 处经 `apply_compaction_overrides()` 间接调用**（`harness_resolver.py:158` →
   `resolve_harness()`；本轮 grep 确认调用链，行号引自 §9 的 F6）；
   `harness_resolver.py:85/158/184/303` 是其**自身内部调用**，不计入外部直调。
   > **本轮更正**：原文称 `assemble()` 无生产调用、外部直调 3 处（`builder.py:473`/`:493`、`tools/core.py:933`），
   > 那是 H1 口径 A 收口**之前**的状态；今日这三处已改走 `assemble()`，链首 `session_controller.py:840` 亦随 3a 失效。
2. **`task_signature` 不参与选择**：`skill_memory.resolve()` 只把签名放进返回值，读的是**全局** `tier1_active()`，
   无按签名分支。=> 「同一 task_signature ⇒ 同一套配置」成立（同一份全局配置），但「**按签名选择性转录**」
   **名不副实**。

=> 两者共同影响表达快照的落点设计（收口处天然是落点，见 §4.2 建议 6），也使 §3.3 的 A1' 读数前提受损（见下）。

### 3.3 性能与扩展性 —— 可接受，有两条硬约束

- **[已确认] 表达期开销**：Tier 1 覆盖是整段替换，原则级粒度下每次编辑需「其余逐字不变」校验，
  即 N 条原则 -> 每次编辑需重算 N-1 个哈希。30 个 locus 规模下**成本可忽略**；若未来上百，
  需改为分层哈希（按作用域分组）。
- **[已确认] 归因成本（但读数前提已失效）**：A1' 读数 = 1 提案 + 1 次 gate 调用（baseline + candidate 各 10 条任务
  = 约 20 次 LLM 调用，可重复 3 次取稳健）。**但见 §2.9 P0-1/P0-4**：默认 eval runner 不消费被激活的
  基因组、提案 change 形状不匹配会静默 no-op —— 此成本数字成立，但**读数在两处修好前无效**。
  本轮**已实测**：`DEFAULT_SAMPLE_SIZE = 10`
  （定义在 `kernel/evolution/golden_eval.py:40`）、`load_heldin_tasks()` = **47** 条、`load_heldout()` = **23** 条
  （仓外 `~/.agentnodes/eval_heldout/`；代码只要求 held-out ≥5，故 23 是本机数据而非代码保证）。
- **扩展性瓶颈 [已确认]**：held-out 集在**仓外**，换机器或 CI 环境不可用 -> `ValidationGate` 的
  held-out 门会 escalate（只允许不 activate）。即跨环境的提案验证能力**天然受限**，
  这是架构性约束而非配置问题。
- **[已确认] 观测成本**：trace 无 GC / 保留策略（只追加，storage 侧仅 SQLite
  `auto_vacuum=INCREMENTAL` 属物理回收），快照与 rule_check 记录会随会话无界增长
  （-> 可行性研究 E18）。

### 3.4 维护成本 —— 低到中，取决于是否同源

- **[已确认] 漂移风险已降一档**：治理加载器的设计目标之一就是「ZCode 与 agentnodes 读同一个文件，
  不复制内容」（`governance.py` 模块 docstring + 设计稿 §2.1 第 4 条），所以**内容层**不易漂移；
  但**条款身份层**（locus 编号）仍是两套体系，若两份文本各自演进仍会出现身份对不齐。
- **[已确认] 双份漂移的既有反例**：若 AGENTS.md 成为基因源且 rules.md 同步一份，即复制了仓内已有的
  **双份漂移模式**——`foundation/storage/schema_port.py` vs `kernel/session/db.py`，
  本轮用 `difflib` 实测**共同行 56 行**（-> 设计讨论 §2 引用的「43 行」为旧口径，见 §5）。
  P5「任何资产若存在两个可写入口，就不算中枢化」（-> 原则文档 §5.3）正是针对此类反例。
- **治理层维护成本 [推断]**：30 个 locus 需人工维护编号与哈希；`AGENTS.md` 带 `gh-managed` 标记，
  由 gist 同步，编号稳定性需与同步流程兼容（**未验证**：本轮未读同步脚本，见 §3.6 问题 7）。
- **[已确认] 现有纪律已覆盖一半**：R-012「先文档后代码」、R-013「一批准一个 commit」、
  `AGENTS.md:82-111` 的分层加载与晋升细则——后者本身是**元基因**（定义如何产生/晋升/回退基因），
  按原则文档 §2.2「绝不能是变异对象」。

### 3.5 潜在风险

| 风险 | 等级 | 依据与说明 |
|---|---|---|
| **P3 / P6 张力** | **最高** | 原则文档 §6 自陈：基因核心搬到治理层，而 verifier 在进程外、执行在 agentnodes 内 |
| 裁决③推翻 12-02 的「靶子换 Tier 1」 | **高** | 12-02 换靶子正因 AGENTS.md 不可测；裁决③要它当核心 -> **需新一轮前提核对**，否则两批文档互相矛盾 |
| locus 编号稳定性 | 中高 | bullet 增删时 ID 是否重用未定义（原则文档 §7 问题 2）；AGENTS.md 经 gh-managed 同步，改动会重排 |
| 双份漂移 | 中 | AGENTS.md + rules.md 若与 templates 内副本并存，即重演 schema 双份（实测 56 行共同）|
| 敏感值入基因 | 中 | 「全入」边界未定：70 项环境变量里密钥类如何不进基因文本（原则文档 §7 问题 6）|
| 跨环境验证不可用 | 中 | held-out 仓外 -> CI 无法做完整提案验证（§3.3）|
| 归因功效不足 | 中 | 47/23 分数差不可当条款效应量；须触发场景库（每规则 >=3 场景）|
| 观测无界增长 | 低中 | trace 无 GC；快照与 rule_check 累积 |

### 3.6 缺失信息（未确认清单）

1. **AGENTS.md 走向 A/B/C** 未定——第一因，决定后续原则能否落地（-> 原则文档 §7 问题 1）。
2. **locus ID 空间规则**：标题路径 / 序号 / 内容哈希后四位？bullet 增删时 ID 是否允许重用？
3. **底层基因「重大变更评审」执行者**：维护者人工，还是一套独立 gate？
4. **中枢是逻辑统一还是物理统一**（P5 未说明是否搬文件）。
5. **倾向层变异作用域**：AGENTS.md 条目与 role prompt bullet 是否在同一变异池？
6. **「全入」的参数边界**：70 项环境变量全部有 gene_id 后，敏感值如何排除。
7. **[本轮新增] `gh-managed` 同步流程与 locus 编号的兼容性**——未读同步脚本，无法判断编号在
   gist 同步后是否稳定。
8. **[本轮新增] 触发场景库规模与归属**——「每规则 >=3 场景」只对被测规则成立，还是 30 个 locus 全建？
9. **[本轮新增] 表达快照的落点**——原则文档未涉及；但它是 P6「用 gene_id 回连」的落地前提。
## 4. 改进建议

### 4.1 建议的推进顺序（先解依赖，再谈实现）

```
第 -1 步 · 修四处 P0 事实缺陷（**本轮新增，最优先**）
   |-- P0-1 让 golden eval 消费被激活的基因组 + 加「候选必须变化」断言
   |-- P0-2 修版本链恢复（游标存 version_id 或磁盘截断）+ 故障注入测试
   |-- P0-3 审批与生效分离（新增 pending_review 态 + activate 反查授权）
   |-- P0-4 提案 change 的 schema 校验（按组件形状，no-op 必须被拒）
   |   理由：这三处不修，「可追溯进化」「可回滚」只是口径，A1' 的 go/no-go 判据本身失真。

第 0 步 · 前提再核对（文档级，不写码）
   |-- 裁决③ vs 12-02 重规划的矛盾：重做「靶子在哪」
   "-- 产出：新一轮前提核对表（哪些结论仍成立、哪些被推翻）
        |
第 1 步 · 走向无关的前置（可与第 0 步并行）
   "-- AGENTS.md + rules.md 条款「可编号、可哈希、可版本化」
        |   <- 这一步不依赖 A/B/C 走向，是原则文档自己锁定的
        v
第 2 步 · 给既有资产编 gene_id（纯索引层，不改物理位置）
   "-- 成本最低、风险最低，且让「三件仪表」从 1/4 满到 2/4
        |
第 3 步 · trace 加 gene_id 外键 -> rule_check 绑定 -> 归因 join
   "-- 链路接通后，条款级归因才成立
        |
第 4 步 · 条款级（locus）可寻址语义
   "-- 需先裁决「整段替换是过渡态」还是「先改语义」
        |
第 5 步 · 中枢四唯一 + 治理层编译契约（按走向 A/B/C 展开）
        |
第 6 步 · 表达快照 + A1' 读数（真正的 go/no-go；须在第 -1 步之后）
```

**排序理由 [推断]**：第 1 步（条款可编号可哈希）在原则文档里被明确为**走向无关**的前置，
因此不必等 A/B/C 裁决即可做；而第 6 步的读数依赖归因链路（第 3 步）已通，否则读数无处落地。
这与 `gene-config-implementation-plan-20261205.md` §5「阶段 4 是真正的 go/no-go」判断一致，
但**本轮把主战场从 Tier 1 换到了治理层，阶段顺序须相应重排**（见 §4.3）。

### 4.2 具体改进建议

| # | 建议 | 依据 |
|---|---|---|
| 1 | **把「靶子在哪」重新提为第一因**，明写裁决③推翻了 12-02 §3 的哪几条 | 两批文档现处矛盾（§3.5 风险 2）|
| 2 | **条款可编号可哈希先行**——文件级 sha256 已由治理加载器落地，下一步把它下沉到条款级 | 原则文档 §3.3 明说「不依赖走向选择，应当先行」；§2.6 实测文件级哈希已存在 |
| 3 | **locus ID 用「稳定序号 + 内容哈希」双轨**：序号给身份、哈希给版本，**内容变更不改 ID** | P2 要求稳定 ID + 内容哈希；纯哈希作 ID 在内容变更时会漂移 |
| 4 | **中枢按「逻辑统一」起步**：各资产留原位，只由中枢分配 ID 与版本 | 避免又一次物理搬家与双份漂移（§3.4）|
| 5 | **把 P4 双层结构登记进代码**（当前 Tier 0 只冻结 4 项组件） | §3.1 实测：P4 在代码里没有对应物 |
| 6 | **收口装配口**（外部 3 处直调 + 1 处间接 -> 单一入口）：收口处天然是表达快照落点 | §3.2 实测「唯一入口」不成立 |
| 7 | **held-out 的 CI 可用性单独裁决**：复制进 CI 制品，或明确「提案验证只在有 held-out 的环境跑」 | §3.3 实测 held-out 仓外 |
| 8 | **trace 保留策略在加 gene_id 之前定** | 观测无界增长（§3.5）|
| 9 | **敏感值显式排除清单**（密钥类不入基因文本） | 原则文档 §7 问题 6 未答 |
| 10 | **L0-S02 登记为元基因**，明确不可变异 | 原则文档 §2.2：它是「进化规则的规则」 |

### 4.3 与既有规划的关系

- **[已确认]** `integration-plan-20261205.md` 的 W0–W5 与 `agent-spine-roadmap-20261202.md` 的阶段 1–6
  仍在在行；基因系统的新方案**尚未并入任何波次**（-> 原则文档 §7 问题 6、设计讨论 §6 问题 6）。
- **[已确认] 争用点**：在途 8 个 `src/` 文件（`loop/core.py`、`plugins/executor.py` 等）正是装配口链路，
  基因系统的第 3/5 步会与它们重叠 -> 需与并行会话协调后再动。

## 5. 本轮对既有文档数字的更正（已确认）

| 文档 | 原文数字 | 本轮实测 | 备注 |
|---|---|---|---|
| 设计讨论 §2 | settings **64** 项环境变量 | **70** | `foundation/config/settings.py` 的 `ENV_TABLE`，`len()` 实测：`6cb65aae` 前 68，合入治理两项后 **70** |
| 设计讨论 §2 | schema 双份共同内容 **43** 行 | **56** | `difflib` 对 `schema_port.py` vs `kernel/session/db.py` 实测共同行；口径可能不同（是否含空行）|
| 原则文档 §7.2 | R-规则 **20** 条 | **20** 成立 | `R-001…R-020` 实测 20 个唯一编号（27 行含引用）|
| 原则文档 §7.2 | AGENTS.md **10** 条核心原则 | **10** 成立 | `###` 标题实测 10 个原则 + 4 个 `##` 区块 |
| 位点切分 §2.1 | 核心原则区 **0 个 bullet** | 成立 | AGENTS.md 全文 6 个 bullet 全在变更日志（:117-122）|

**这三处差异不改变任何结论方向**，但影响「全入」的参数规模与漂移量估算；引用时以本表为准。

## 6. 待确认问题（按依赖顺序，合并三份文档 + 本轮新增）

| # | 问题 | 谁能答 | 阻塞什么 |
|---|---|---|---|
| 1 | **AGENTS.md 走向 A/B/C 选哪条**？ | 用户 | 一切后续（原则文档 §7.1）|
| 2 | **「靶子在哪」是否因裁决③推翻 12-02 的 Tier 1 结论**？ | 用户 | 前提再核对（§3.5 风险 2）|
| 3 | locus ID 空间规则 + bullet 增删时 ID 是否重用 | 用户 | 条款编号（§4.1 第 1 步）|
| 4 | 底层基因「重大变更评审」执行者 | 用户 | P4 落地 |
| 5 | 中枢逻辑统一还是物理统一 | 用户 | P5 落地 |
| 6 | 倾向层变异作用域（治理层 vs role prompt 是否同池） | 用户 | 变异面设计 |
| 7 | 70 项环境变量的敏感值排除清单 | 用户 | 「全入」边界 |
| 8 | 触发场景库规模（只测被测规则 vs 30 locus 全建） | 维护者 | 归因成本（§3.3）|
| 9 | held-out 在 CI 的可用性方案 | 维护者 | 提案验证可用范围 |
| 10 | 表达快照落点与保留策略 | 维护者 | P6 回连落地 |
| 11 | 本系统与 W0–W5 的关系：替换路线还是并入 W1 | 用户 | 并行推进争抢门禁基线 |

## 7. 诚实边界

- 本轮**只读**：读了附件 + 同批 2 份文档 + 仓内 gene 相关文档 + 治理层原文，并对关键断言做了
  grep / AST / 常量实测复核。**未改任何实现代码**，未跑实验，未改既有文档。
- 复杂度的「中/高」判断基于代码结构与模块边界推断，**不是实测工时**。
- `gh-managed` 同步脚本**本轮未读**（§3.6 问题 7 由此而来）。
- 性能判断只覆盖已定位机制（整段替换重算成本、held-out 仓外约束、trace 无 GC）；未做端到端 profile。
- 本文档是**记忆与对齐**，不是裁决：§6 的 11 项待确认**均未获答复**，不得据此推进实现。

## 8. 来源索引

| 结论域 | 主要来源 |
|---|---|
| 六条原则 P1–P6、六项用户裁决、三处根本转向 | `docs/design/gene-system-principles-20261205.md` §0 / §6 / §8（本轮附件）|
| 基因定义、四条判据、四类资产归位、机制、与现状关系、能力边界 | `docs/design/gene-system-design-discussion-20261205.md` §1–§5 |
| 30 个 locus、切分口径修订、逐条原则清单、分层三问 | `docs/design/gene-locus-cut-20261205.md` §0–§4 |
| 治理层无注入点（F4）、A1 重设计、功效重算 | `docs/prompt-genome/重规划 · 20261202 · 前提漂移与重新定位.md` §3–§6 |
| A1 成本坍缩、D1–D7 困难表、E18 trace GC | `docs/prompt-genome/可行性研究 · 困难与证伪点 · 20261120.md`（含 §7 现状漂移订正）|
| G/E/P 三层、种系屏障、校准后原则 | `docs/GEP-RSI 架构说明图 · v1.1 校准版.html` |
| 条款级变异与反事实对照 | `docs/prompt-genome/单规则生命周期示例 · R-002 走查 · 20261119.html` |
| 治理层原文（10 原则 / 20 R-规则 / 晋升细则 / R-模板） | `AGENTS.md`、`.rules/rules.md` |
| 概念模型与治理闸（规则基因 / 四层观测 / 权限四分离） | `docs/design/gene-config-agent-architecture-design-20261205.md` |
| 独立评审与缺口清单 | `docs/design/gene-config-agent-architecture-review-20261205.md` |
| 阶段划分与 W 波次对表 | `docs/design/gene-config-implementation-plan-20261205.md` |
| 本轮实测（零命中 / 常量 / 计数 / 行号） | `git grep`、AST 枚举、`ENV_TABLE` 长度、`difflib` 共同行、`golden_sets` 枚举 |
# 底层 Gene 设计 · 项目文档记忆（2026-12-05）

> **性质**：对其他 Agent 设计资料与当前项目的梳理、可行性评估及讨论备忘；不替代现行规则或实施授权。
> **核对时点**：第一轮 2026-12-05 约 23:11；第二轮深化见 §9（HEAD `05460609`，工作区含在途修改）。
> **证据口径**：标记为「资料记载」的是其他 Agent 文档的描述，未取得对应对话原文时不冒充本会话用户确认；「代码核对」仅覆盖文中引用的路径，不代表整条生产链已验证；「建议」待维护者确认。

## 1. 资料地图与目标

| 资料 | 内容与使用方式 |
|---|---|
| [基因系统原则](./gene-system-principles-20261205.md) | 其他 Agent 的六条原则、双层基因、中枢，以及 23:09 对定义源与粒度的追加记录；是本次底层设计的主要输入。 |
| [基因位点切分](./gene-locus-cut-20261205.md) | 按原则而非 bullet 切分 L0/L1 的调查；其局部分类与后续补记存在新旧并存，见 §5。 |
| [基因系统设计讨论](./gene-system-design-discussion-20261205.md) | 较早讨论参数、提示词、治理文件与 trace 的关系；其中治理镜像、Tier 0 禁提等主张不能直接当作较新裁决。 |
| [基因配置架构设计](./gene-config-agent-architecture-design-20261205.md)及[讨论记录](./gene-config-agent-architecture-discussion-20261205.md) | 本线先前明确的 Agent 行为优先、单规则粒度、所有选项可提案但初期需人审等；设计稿包含后加评审意见，仍属讨论稿。 |
| [实施计划](./gene-config-implementation-plan-20261205.md)及[评审](./gene-config-agent-architecture-review-20261205.md) | 装配、观察、验证和治理的候选步骤及代码核查；不是已经批准的施工顺序。 |
| [12-02 重规划](../prompt-genome/重规划%20·%2020261202%20·%20前提漂移与重新定位.md) | 旧基线与 A1' 实验成本推算；其治理文件仅作参照的定位须与较新原则对照。 |
| [GEP-RSI 图](../GEP-RSI%20架构说明图%20·%20v1.1%20校准版.html)及 [R-002 走查](../prompt-genome/单规则生命周期示例%20·%20R-002%20走查%20·%2020261119.html) | G/E/P 语义及单规则实例；走查中的具体会话和效应量是示意，不是实测归因。 |

**共同目标**：把基础能力与可版本化规则结合，减少重复、增加可配置性、记录可追溯的演化。基础实现与业务代码仍然必要；配置只能选择和组合已具备的能力。早先用户在本会话明确：首批 Agent 行为、单条规则但不涉及参数、所有选项可以由 RSI 提案但初期不得由 Agent 自行修改或生效、业务语义留在 apps、工作流配置后议。

**新增资料记载**：原则按逻辑而非机械 bullet 切分；trace 不属于基因；底层稳定与行为倾向分层；建设统一权威源的中枢；23:09 补记将 AGENTS.md 定位为基因组定义源、登记现状，日常靶面在其他层。这些记录与早先部分口径存在张力，不应静默合并。

## 2. 概念、模块与职责

| 概念或模块 | 设计职责 | 现状及约束 |
|---|---|---|
| foundation | 通用基础设施及存储原语，不依赖上层。 | [GenomeStore](../../src/agentnodes/foundation/storage/genome_store.py) 已提供 JSONL 与游标存储，不等于完整基因中枢。 |
| kernel | Agent 运行、装配、通用能力与演化机制。 | 有 resolver、版本链和验证闸；规则级装配和受控人审尚不能从这些零件直接推定。 |
| apps / interfaces | apps 保留业务语义；interfaces 负责入口及装配接线。 | 按 [L1 分层规则](../../.rules/rules.md) 向下依赖；规则内容的权威副本和实际加载接缝待定。 |
| 基因及位点 | 原则/R-规则为逻辑单位；应有稳定身份、版本、内容锚点和谱系。 | 资料中的 10+20 是针对两份治理文本的位点切分清点，不是现成可运行注册表。身份的生成、迁移和拆并策略未定。 |
| 基因组 | 具有版本和组合关系的行为声明集合；底层稳定与行为倾向是职能/变化频率维度。 | 现行 Tier 0/1/2 是另一套权限和存储语义，不能直接等同于新双层。 |
| 中枢 | 资料建议统一身份、版本入口、生效真相与回滚锚。 | 是目标而非现有实现；逻辑统一或物理集中、外部源同步、冲突与失败语义未定。 |
| 表达及快照 | 根据上下文选择、装配规则，并记录运行实际使用的版本和原因。 | 已有部分 prompt/skill/tool/compaction 装配，未证实有规则级表达快照。 |
| 表型与评估 | trace、观测、成本和结果作为证据，不属于可遗传基因；独立评估。 | 存在 trace 与 gate，但事实关联不等于条款级因果或评估器已完全独立。 |

物理层次 `interfaces → apps → kernel → foundation` 与 G/E/P 语义轴正交。AGENTS.md 的 L0/L1 治理层与代码目录 L1–L4 编号是**不同体系**，不能混用。

## 3. 关键流程与接口、数据关系

### 3.1 目标流程（设计，未宣称已实现）

规则/原则来源 → 中枢身份及版本登记 → 按场景选择组合 → 表达快照与运行 → trace/独立观测 → 评估 → RSI 提案 → 维护者评审 → 受控发布与可回滚版本。

推荐可核验关系：来源及版本 ↔ 位点身份/版本 ↔ 基因组版本 ↔ 运行及表达快照 ↔ 行为点/观测 ↔ 评估 ↔ 提案、评审、发布与回滚。规则的**在场、触发、遵守和最终效果**应分开；未触发、缺失证据和无法判断不能作为“通过”。

定义源、运行时内容、提示性指令、强制执行机制和评估证据不是同一种资产。AGENTS.md 被登记为定义源，不自动证明它已注入 AgentNodes 的运行时提示或可在运行轨迹中测量。

### 3.2 当前代码中实际可见的接缝

| 接缝及数据 | 核对结果 |
|---|---|
| 提案：`GenomeProposal(target_component, change, evidence_refs)` | [genome_proposals.py](../../src/agentnodes/kernel/evolution/genome_proposals.py) 在构造时禁止四类 Tier 0，只接受五类 Tier 1；没有单规则位点字段。 |
| 当前版本：`GenomeVersion` / `tier1_active` | [genome_version.py](../../src/agentnodes/kernel/orchestration/genome_version.py) 的 `activate`、`rollback_to`、`deactivate`、`set_tier2` 提供版本操作；携带提案 ID 不等于实现了身份认证、维护者批准或唯一写入口。 |
| 持久化与运行时 | [genome_store.py](../../src/agentnodes/foundation/storage/genome_store.py) 追加版本行并单独保存整数游标；[genome_runtime.py](../../src/agentnodes/kernel/orchestration/genome_runtime.py) 持有进程级活动 store。[gateway_wiring.py](../../src/agentnodes/interfaces/gateway_wiring.py) 中持久化不可用时可退回纯内存，不能默认所有运行都可跨重启追溯。 |
| 读取与装配：`resolve(task_signature)` | [skill_memory.py](../../src/agentnodes/kernel/evolution/skill_memory.py) 读取当前 `tier1_active`、丢弃 Tier 0 键并返回 prompt/tool/skill/compaction；当前函数把签名放入返回值，但代码中没有依据签名选择不同版本的分支，不能把“签名驱动选择性转录”视为已证实。 |
| 装配调用 | [harness_resolver.py](../../src/agentnodes/kernel/agent/factory/harness_resolver.py) 解析失败返回空配置；[builder.py](../../src/agentnodes/kernel/agent/prompt/builder.py) 可替换角色提示正文、追加 skill，`resolve_harness` 还有多个调用点。`assemble()` 的“唯一入口”描述不能直接证明所有生产路径都经过它。 |
| 验证和生效 | [validation_gate.py](../../src/agentnodes/kernel/evolution/validation_gate.py) 的 `validate()` 在结果通过后直接 `to_approved()` 并 `activate()`；这里没有维护者审核步骤。该处是具体代码事实，不证明所有外围调用或部署策略。 |
| 执行轨迹 | [trace.py](../../src/agentnodes/kernel/agent/telemetry/trace.py) 的 tool result 包含 `iter` 与 `call_id`；本次对 `src/agentnodes` 搜索 `gene_id`、`rule_id`、`rule_check`、`genome_snapshot` 未发现同名实现，不能排除其他命名机制。 |

## 4. 可行性评估

| 维度 | 判断依据 | 评估与建议 |
|---|---|---|
| 架构契合度 | 四层、prompt/skill 装配、版本链和 gate 是可复用资产；G/E/P 与物理层正交。 | **有条件可行**。先梳理真实接线与数据权威，补齐规则级事实、人工授权和可追溯性，而不是宣称已有完整闭环。 |
| 实现复杂度 | 同一中枢需处理 L0 外部维护文本、L1 项目规则、运行时配置、现有版本与多入口。 | **中高**。先做只读登记、最小规则级快照与单场景试点；不要先建设通用语言或同时迁移所有载体。 |
| 性能 | 多次 resolver 调用、提示组合、追踪写入与双集回放都可能增加成本；[rsi_wiring.py](../../src/agentnodes/interfaces/rsi_wiring.py) 和 [golden_sets.py](../../src/agentnodes/evals/golden_sets.py) 包含 held-in/held-out 路径。 | **无本轮性能实测**。旧稿约 20 次 LLM 调用是 A1' 推算，不能作为完整 gate 的实测上限；基线命中/缓存、held-out、重试及模型迭代均影响成本。 |
| 扩展性 | 同一规则可被多个场景引用，规则冲突、版本兼容及跨主体来源会增长。 | 用稳定身份与历史可解析的组合快照限定复杂度；按需缓存需有版本失效策略，工作流与更多载体按证据逐步扩展。 |
| 维护成本 | 新中枢可能与原文件、现有版本链和 trace 构成多份真相；治理文本含跨规则引用。 | 先明确每类资产的唯一权威、派生关系、读写人、冲突处理和漂移诊断；不因“单一中枢”要求物理搬迁。 |
| 测量可信度 | rule/trace join 只能关联；R-002 走查中的效应是示意；对照实验易受任务、模型和样本波动影响。 | 场景对照、重复运行并报告不确定性；“敲除后分数变好”最多是潜在负效应线索，不能自动断言规则有害。每规则至少 3 场景是旧稿建议，不足以单独证明统计功效。 |

### 4.1 已核实的版本恢复风险

**代码核对及内存替身实验**：[genome_version.py](../../src/agentnodes/kernel/orchestration/genome_version.py) 回滚后激活会裁剪内存分支后写入新版本，持久化侧只追加并以内存索引写游标。[genome_store.py](../../src/agentnodes/foundation/storage/genome_store.py) 恢复时按磁盘行次重建。内存替身执行「A → B → 回滚 A → 激活 C → 重新加载」时，恢复到的版本 ID **不等于 C**。这是针对存储接口的确定性小实验，**不是磁盘端到端或并发测试**。

因此现有版本链虽可复用，但回滚后分支恢复、损坏行跳过、游标失效回退及并发写入都应作为可信中枢的前置核验；不能仅凭 append-only 宣称完整可回滚。本任务只记录风险，不改实现。

## 5. 文档冲突与风险排序

| 优先级 | 问题与依据 | 影响及建议 |
|---|---|---|
| P0 | **缺失强制能力时跳过继续**：[设计稿 §4.2](./gene-config-agent-architecture-design-20261205.md)建议跳过单条规则，早先讨论则要求不能静默降级。 | 若这条规则保护写入或权限，继续相关操作可能越过预期保护。建议至少拒绝受该规则保护的动作或拒绝该装配，明确哪些可选能力允许跳过；必须保留现有保护。 |
| P0 | **评审与生效未分离**：当前 gate 成功后直接生效；[原则](./gene-system-principles-20261205.md)有“倾向层可自动变异/回滚”的表述。 | 与本会话“初期所有选项均可提案、不能自行修改或生效”存在冲突。提案资格、评估、维护者授权、执行/回滚应分别建模；自动提案不等于自动批准。 |
| P0 | **版本恢复与审计**：§4.1 的分支恢复实验，以及损坏时回退行为。 | 不应先把现有游标提升为唯一可信回滚锚；需恢复一致性和故障注入验证。 |
| P1 | **参数范围不一致**：本会话首批“不涉及参数”；[原则](./gene-system-principles-20261205.md)记载“变量全入”、含预算边界等。 | 可能是长期登记范围与首批优化范围不同，也可能是新裁决改变了范围；保留冲突，待明确后再拟 schema 和迁移。不得在文档里自行改成数值自动调优。 |
| P1 | **定义源与执行源未连通**：23:09 补记将治理文本作为定义源、日常靶面另置；当前 `src/agentnodes` 中未搜索到 `AGENTS.md` 字面量。 | 仅登记哈希不会让规则参与运行；需先明确定义、执行、评估之间的映射和可追溯范围。仓根 [AGENTS.md](../../AGENTS.md) 还声明外部同步治理，不能假定项目中枢独占它的写权限。 |
| P1 | **资料内部前后不一致**：[位点切分](./gene-locus-cut-20261205.md)仍有 26–27 稳定/3 候选旧表，而 §4.1 补记称 30 条全部稳定；[原则](./gene-system-principles-20261205.md)同样保留早期主张。 | 以带时间的补记作为资料中较新的记载，但不要删除旧表或冒认已全部核实；在后续讨论前统一版本与状态。 |
| P1 | **规则存储和退化语义冲突**：旧设计强调复用 trace/事件，[实施计划](./gene-config-implementation-plan-20261205.md)倾向独立账本且快照失败不影响主流程。 | 需要决定审计必需数据写入失败时的行为；可用性与可信留痕不应隐式取舍。先证明现有介质不足再决定是否增加账本。 |
| P2 | **进程共享状态**：活动 store 是进程级变量，prompt builder 有缓存且可修改覆盖。 | 存在多 workspace、并发装配和跨任务隔离风险；这是待实验假设，需并发和故障场景测试，不断言已发生泄漏。 |
| P2 | **实验和数据治理**：保存 trace/快照可能带敏感内容，评估成本与效果均未建立新基线。 | 确定脱敏、授权、保留、历史可解析与删除约束；用真实运行测量延迟、token 和储存成本。 |

## 6. 改进方向与验收建议

1. **先统一术语与裁决状态**：将原则级单位、稳定/倾向分类、全变量登记与首批变更范围分开；标记其他 Agent 记录的来源与时间，不覆盖历史文本。
2. **先定治理再迁移提案面**：保持现有 Tier 0 运行保护，设计允许 RSI 对任意选项提出建议的受控路径；验证、人工批准、发布、回滚分别留证。仅维护者可发起的方案若阻止 RSI 对 Tier 0 提案，就不能满足本会话裁决。
3. **深模块、少接缝**：优先让调用方通过少量明确接口查询已批准版本及取得可解释的表达快照；身份、冲突、版本与失败语义集中处理，避免各调用点各自实现规则解析。是否统一现有多个装配口，以实际调用和回归证据决定。
4. **先只读登记再选择试点**：对定义源登记身份与版本、检查漂移，但不宣称它已参与执行；选择一个真实 Agent 行为，在不削弱强制保护的前提下验证单条规则的装配、观测与人审。
5. **先验证事实链，再做归因**：故障注入覆盖历史版本恢复、未授权生效、缺失强制执行、快照不可用及跨任务隔离；对照结果与因果结论分开。
6. **建立可复查基线**：定义重复条目数、可选组合、运行可回查比例、装配/验证延迟、模型调用次数及成本的分母和采样方式；不使用旧估算当作当前实测。

## 7. 待确认问题

1. “变量全入”是长期统一登记，还是覆盖首批参数的可变更与调优？与先前“不涉及参数”如何协调，密钥和敏感值如何排除？
2. “所有选项可提案”是否包括稳定层及治理机制？与资料中“稳定层不进 RSI 变异池”如何区分提案、候选实验和发布？
3. AGENTS.md / rules.md 是全部定义源还是部分定义源？它们与实际 Agent 运行规则如何映射，何时需要运行时注入？
4. 单一中枢拥有的是索引、版本裁决还是所有资产的写入权？跨仓或外部同步发生冲突时谁裁决？
5. 单条原则的 ID、正文变更、拆分、合并、引用和历史版本保存规则是什么？三条旧候选现是否均归稳定层？
6. 强制规则无法执行时，拒绝动作、拒绝任务还是只停用某能力？哪些降级是安全且允许的？
7. 维护者身份、审批证据、紧急回滚、并行发布和权限隔离由谁负责？治理机制自身怎样变更？
8. 表达快照落点及写入失败策略是什么？多 workspace、多进程及并发运行如何隔离？
9. 先选哪个实际 Agent 场景、使用什么对照及统计方法？基线、成本与成功标准如何设定？
10. 新方案与 W0–W5、旧 A1' 与其他 Agent 在途改动如何排序和协调？

## 8. 本次核验范围

已阅读上述主要设计资料及所列代码；检索限于仓库内，工作区存在并行改动。本轮没有修改源码、测试或既有设计内容，也没有运行 LLM、真实持久化端到端或性能测试；内存替身实验结果仅支持 §4.1 的特定恢复路径判断。

---

## 9. 第二轮深化：代码级复核与可行性再评估（2026-12-05 深夜）

> **基线**：HEAD `05460609`（含 `6cb65aae` 加载器、`548a7177` 注入），工作树含并行会话在途改动。
> **方法**：只读读码 + 只读脚本/临时目录实验；未改实现代码、未提交。
> **与第一轮的关系**：§1–§8 保留；§9 是对其中代码事实的复核、更正与补充。两处冲突时，以本节给出的 `file:line` / 复现结果为准。
> **架构展开**：对象模型、分层与接口见
> [`gene-system-architecture-design-20261206.md`](./gene-system-architecture-design-20261206.md)。

### 9.0 结论先行

1. **方向仍成立，但当前 RSI 验证链有一个 P0 断点**：`ValidationGate` 会临时激活提案，但 golden eval 的默认 runner 使用的是**硬编码 system prompt**，既不读 role prompt，也不传 `task_signature`。因此 `prompt` / `skill` / `tool_set` / `compaction` 四类 Tier 1 提案在默认评测路径中**不会改变候选行为**；候选与基线跑的是同一配置，读数只反映噪声/采样，gate 可能凭噪声放行或拒绝。**2026-12-06 D8-1/2/3 已修（工作树）**：`_run_one` 改走 `assemble_loop_parts` + `task_signature` + compaction；`validate_change` 拒绝 no-op；`ExpressionSnapshot` 在 gate 前拒绝无变化候选。
2. **第二个 P0：版本链回滚后重启恢复错版**。实测 `A → B → rollback → C → reload` 恢复出的是 `B` 而不是 `C`；现有 `GenomeStore` 的“只追加 + 整数游标”与 `GenomeVersionStore` 的“内存裁剪后激活”不一致。**2026-12-06 工作树已修**：`active.json` 按 `version_id` 恢复，目标测试 19 passed；待提交 + 全量门禁（见 §9.2.1 修复记录）。
3. **第三个 P0：审批与生效未分离**。`ValidationGate.validate()` 通过后直接 `to_approved()` + `activate()`；`ProposalStatus` 没有 `pending_review`，`activate(proposal_id)` 也不反查提案是否存在/已批准。这与“初期所有选项可由 RSI 提案、但不得自行修改或生效，须维护者评审”的裁决不一致。**2026-12-06 D7-1/2/3/4 已修（工作树）**：gate 通过只进 `pending_review`；`ProposalService` + `ProposalStore` + CLI + replay overlay + `activate_approved` 守门；批准必须带 `reviewed_by`。D8-1/2/3 也已落地（见施工计划）。
4. **因此，当前最紧急的不是“建基因系统”，而是先修这三处事实缺陷 + 收口装配口**；否则“可追溯进化”“可回滚”只是口号，且 A1' 会产出假 null 或假通过。
5. **“定义源 vs 变异靶面”需要重新表述**：2026-12-05 的裁决把 AGENTS.md 定为**基因组定义源**，不是把 RSI 的变异/测量靶面搬到治理层；日常变异/测量靶面仍在 Tier 1。`gene-system-memory-20261205.md` §0 的“换主战场”表述容易被读成后者，本文不采纳该表述。
6. **2026-12-06 深夜实施状态**：D7-1/2/3/4 + D8-1/2/3 已落地；
   全量 **9,349 passed / 0 failed / 185 skipped / 15 xfailed**，
   `batch_gate` **ALL GREEN**；总覆盖 89.3%（无方向性回归）。D8-4 基线
   已跑（held-in 0.965 / held-out 0.820），候选 gate 因 10/10 条 HTTP 429
   被拒，真实 A1' 读数仍未完成（见 `gene-a1-prime-reading-20261206.md`）。

### 9.1 设计梳理

#### 9.1.1 设计目标（资料记载）

| 目标 | 内容 | 来源 |
|---|---|---|
| 首批范围 | 先覆盖 Agent 行为；工作流配置后议 | `gene-config-agent-architecture-discussion-20261205.md` §3 |
| 基因粒度 | 细到单条规则，不涉及数值参数 | 同上 §3；`gene-config-agent-architecture-design-20261205.md` §2.1 |
| 变更权限 | 所有选项允许 RSI 提案；初期 Agent 不得自行修改/生效，须维护者评审 | 同上 §3 |
| 业务归属 | 业务语义留 `apps`；基础能力在 `foundation` / `kernel`；应用由能力与组合形成 | 同上 §3；设计稿 §2.2 |
| 成功标准 | 减少重复、增加可配置性、可追溯进化 | 同上 §3 |
| 配置边界 | 配置只选择/组合**已实现**的能力，不生成新能力 | 设计稿 §1、§4.1 |

#### 9.1.2 核心模块与仓内对应

| 概念层 | 设计职责 | 仓内现状（本轮核对） | 状态 |
|---|---|---|---|
| 定义源 | AGENTS.md + rules.md 登记基因组现状；只读、可编号/哈希/版本化 | 已有整文件加载器 `kernel/agent/prompt/governance.py`；无条款解析、无 locus 注册表 | **部分** |
| 位点 / 身份 | `gene_id` / `locus` / `text_sha256` / `source_span` | `gene_id`、`rule_id`、`rule_check`、`genome_snapshot`、`locus` 在 `src/` 全库 **零命中** | **缺** |
| 基因组版本 | 版本链 + 游标 + 回滚 | `GenomeVersionStore` + `GenomeStore` 已有；恢复缺陷见 §9.2 | **有但不可信** |
| 变异 / 验证 | `GenomeProposal` → `ValidationGate` → 版本链 | 已有；Tier 0 构造期拒、held-in/held-out/cost 门；无审批态 | **有但治理缺口** |
| 装配 | 按 task_signature 选择/装配 prompt/skill/tool/compaction | `skill_memory.resolve()` → `harness_resolver` → `PromptBuilder`；生产 prompt 装配核是 `loop/assembly.assemble_loop_parts()`，`harness_resolver.assemble()` 是另一个（测试专用）聚合器；`task_signature` 不参与选择 | **多入口 + 语义空转** |
| 表达快照 | 记录本次运行实际生效的规则版本与选择原因 | `genome_snapshot` 零命中；`GenomeStore` 存的是版本链，不是运行快照 | **缺** |
| 观测 / 证据 | trace 绑定 `iter` / `call_id`；规则级 verdict | trace 有 `iter` / `call_id`；`OPTIONAL_IRR_TRACE_FIELDS` 6 项；无 `gene_id` / `rule_check` | **部分** |
| 治理 / 中枢 | 身份、版本、真相、回滚四件事单一入口 | `genome_runtime._active` 进程级单槽；`settings` / `templates` / `genome_store` 仍分散 | **概念** |
| RSI 驱动 | 提案 → 验证 → 回滚 | `apps/evolution/cycle_driver.py` + `interfaces/rsi_wiring.py` 已有 | **有** |

#### 9.1.3 关键流程（目标 vs 现状）

```text
目标：
定义源（AGENTS.md / rules.md）
  → 位点注册（gene_id + text_sha256 + source_span）
  → 按 task_signature 选择规则组合
  → 装配 prompt / skill / tool_set / compaction
  → 表达快照（本次实际规则版本 + 选择原因）
  → 执行
  → trace / rule_check / 评估
  → RSI 提案 → ValidationGate → 维护者评审 → 受控 activate → 可回滚

现状（关键断点）：
定义源 → 整文件注入（governance.py；默认关闭）
  → 无位点/无选择
  → 全局 tier1_active（不分 task_signature）
  → 生产聊天路径经 PromptBuilder 生效；golden eval 路径不读它   ← P0
  → 无表达快照
  → trace 有 iter/call_id，无 gene_id/rule_check
  → ValidationGate 通过即 auto-approve + activate              ← P0
  → 版本链可回滚，但重启恢复会错版                             ← P0
```

#### 9.1.4 接口 / 数据关系（设计契约）

| 对象 | 关键字段 | 现状 / 约束 |
|---|---|---|
| `GenomeProposal` | `proposal_id` · `target_component` · `change` · `evidence_refs` · `status` · `created_at` · `validated_at` | `target_component` 只允许 Tier 1 五类；`change` 是自由 dict，无 schema |
| `GenomeVersion` | `version_id` · `tier0_frozen` · `tier1_active` · `tier2_self_modifiable` · `activated_at` · `activated_by_proposal` | `version_id` 随机 `gv-<hex8>`，无内容哈希；`tier1_active` 是 dict（浅冻结） |
| `EffectiveHarnessConfig` | `prompt_version` · `tool_set` · `compaction_config` · `skill_set` · `task_signature` | `task_signature` 只被携带，不参与选择 |
| trace | `iter` · `call_id` · `tool_call` / `tool_result` + 6 个可选字段 | 无 `gene_id` / `rule_check` / `genome_snapshot` |
| AGENTS.md 治理块 | marker · `source` · `sha256` · `status: FULL/TRUNCATED` · 正文 | 整文件；默认关闭；32 KiB 上限 |
| 位点 schema v0.9 | `id` · `locus_id` · `tier` · `class` · `modality` · `negation` · `scope` · `eval[]` · `text_sha256` · `source_span` · `provenance` · `allele_key` | 设计稿；仓内无实现 |
| 证据 URI | `rule:<id>@sha8` · `trace:<sid>#iter&call_id` · `eval:<run_id>` | 设计稿；`evidence_refs` 现为自由字符串 |

#### 9.1.5 约束与假设

| 约束 | 含义 | 现状 |
|---|---|---|
| Tier 0 冻结 | `budget` / `stop_policy` / `state_machine` / `methodology` 不可提案 | `GenomeProposal.new()` + `ValidationGate` + `skill_memory` 三处拒绝/丢弃 |
| 只有 G 层变异可遗传 | 运行时编译产物只可选择、不可继承 | 设计约束；无表达快照，暂不可验证 |
| verifier 进程外 | 观测者 ≠ 被检方 | `batch_gate` 脚本在进程外；`governance_overhead_ms` 未被写入 |
| 配置不生成能力 | 只能选择/组合已实现能力 | `CapabilityRegistry` 注册期封闭；`apply_tool_set` 只做减法 |
| 业务语义留 apps | `goal` / `chat` 等实现不配置化 | 代码事实；`apps` 约 11,955 行 |
| 首批不调数值参数 | 只做单条规则，不做阈值/预算优化 | 与“变量全入”的长期登记口径需分开 |
| 成本/延迟是硬维度 | 装配、执行、观测成本与完成率并列 | 当前无本轮实测；只有设计估算 |
| 不得自评/自批 | 度量与闸门不可由被度量 Agent 改写 | 代码层无审批态；`ValidationGate` 自动批准 |

### 9.2 代码级核对：新增与更正的事实

> 标注：**[实测]** = 本轮脚本/临时目录复现；**[读码]** = 静态确认；**[推断]** = 由代码结构推导，未做端到端实验。

| # | 结论 | 证据 | 影响 |
|---|---|---|---|
| **F1** | **默认 golden eval 不消费被激活的基因组**：`ValidationGate` 的 replay 会临时 `activate` 提案，但 `run_evals_llm._run_one()` 用硬编码 system prompt 构造 `AgentLoop`，不调用 `PromptBuilderFactory`，也不传 `task_signature` | `interfaces/rsi_wiring.py:391-426`；`kernel/evolution/golden_eval.py:284-291`；`evals/run_evals_llm.py:109-123`；`kernel/agent/loop/core.py:1058-1066` | **P0 → D8-1/2/3 已修（2026-12-06 工作树）**：`_run_one` 走生产装配核；change no-op 与无效果候选在 gate 前拒绝 |
| **F2** | **版本链回滚后重启恢复错版**：`A → B → rollback → C → reload` 恢复出 `B` | `kernel/orchestration/genome_version.py:179-183`（内存裁剪）· `:91-105`（按磁盘行重建）· `foundation/storage/genome_store.py:76-103`（全量读 + 整数游标）；临时目录复现见 §9.2.1 | **P0 → 工作树已修（2026-12-06）**：改为 `active.json` 的 `version_id` 权威指针；目标测试 19 passed；待提交 + 全量门禁 |
| **F3** | **审批与生效未分离**：`validate()` 在 `result.ok` 后直接 `to_approved()` + `activate()`；`ProposalStatus` 无 `pending_review`；`activate(proposal_id)` 不反查提案 | `kernel/evolution/validation_gate.py:397-403`；`kernel/evolution/genome_proposals.py:22-27`、`:110-115`；`kernel/orchestration/genome_version.py:159-187` | **P0 → D7-1/2/3/4 已修（2026-12-06 工作树）**：pending_review + service/store/CLI/overlay + activate_approved 守门 |
| **F4** | **A1' 的 `change` 形状与 resolver 契约不匹配**：文档写 `change={"text": ...}`，但 `PromptBuilder.resolve_harness_for()` 期望 `prompt_version[role] = {"text": ...}`；前者返回 `{}`，候选不会变 | `docs/prompt-genome/重规划 · 20261202...` §4；`kernel/evolution/skill_memory.py:169-174`；`kernel/agent/prompt/builder.py:269、:461-474`；`tests/test_harness_wiring.py:249` | **P0 → D8-2 已修（2026-12-06 工作树）**：`validate_change` 拒绝顶层 `text`；D8-3 再拒绝无效果候选 |
| **F5** | **`task_signature` 不参与选择**：`skill_memory.resolve(task_signature)` 只把签名放进返回值，读的是全局 `tier1_active()`；无按签名分支 | `kernel/evolution/skill_memory.py:127-175`；`kernel/orchestration/genome_version.py:133-135` | **P1**：“同一 task_signature ⇒ 同一套生效配置”不成立；表达快照/选择性转录语义需重定 |
| **F6** | **`assemble()` 不是生产唯一入口**：`src` 内无生产调用；生产直接调用 `resolve_harness()` 的有 3 处，另有 1 处经 `apply_compaction_overrides()` 间接调用；`apply_tool_set` / `apply_skill_set` 生产未调用，逻辑在 `ToolRegistry.resolve_harness_for` / `PromptBuilder._resolve_skill_block` 内联重复 | `git grep "assemble(" -- src`（仅定义）；`kernel/agent/tools/core.py:933`；`kernel/agent/prompt/builder.py:473、493`；`kernel/gateway/session_controller.py:840`；`kernel/agent/factory/harness_resolver.py:72、120、223` | **P1**：设计稿“6 处直调 / 唯一入口”已过期；表达快照没有天然落点 |
| **F7** | **AGENTS.md 加载已落地，但默认关闭**：`6cb65aae` 新增加载器；`548a7177` 接入 `ContextBuilder` 与 `SessionController` 早退分支；`AGENTNODES_GOVERNANCE_AGENTS_PATH` 默认空=关闭 | `foundation/config/settings.py:166-172`；`kernel/agent/prompt/governance.py:62-151`；`kernel/agent/context/core.py:100-131`；`kernel/gateway/session_controller.py:955-969` | **P1**：不配置时行为逐字节不变；“已接入”不等于默认可用 |
| **F8** | **插件执行器路径已覆盖，纯 LLM 无 system 路径未覆盖**：插件执行器构造 `AgentLoop(system_prompt=...)`，最终经 `ContextBuilder` 注入；测试 N9 已在 `test_governance_loader.py` 覆盖；`_registry is None` 且无 system 时 `_resolve_system_prompt()` 返回 `None` | `kernel/agent/plugins/executor.py:367-417`；`tests/test_governance_loader.py:110-153`；`kernel/gateway/session_controller.py:968-969` | **P1**：第一轮记忆表把插件路径记为“否”是错的；纯 LLM 无 system 是设计上的不覆盖 |
| **F9** | **`replay:` 临时版本会落盘**：`_make_applier` 用 `genome.activate(f"replay:{proposal_id}", ...)` 应用候选，随后 `rollback_to(before)`；`activate` 会 `_persist_append` | `interfaces/rsi_wiring.py:398-421`；`kernel/orchestration/genome_version.py:167-183`；`foundation/storage/genome_store.py:55-64` | **P1**：版本链混入未批准/临时版本；与 F2 叠加会放大恢复错版与审计噪声 |
| **F10** | **`activate()` 不校验组件白名单**：`GenomeVersionStore.activate()` 可把任意 key 写进 `tier1_active`；读侧 `skill_memory` 只丢弃 Tier 0 四键 | `kernel/orchestration/genome_version.py:167-183`；`kernel/evolution/skill_memory.py:150-159` | **P2**：直接调用者可污染审计链（运行时被读侧丢弃，但版本记录不干净） |
| **F11** | **版本 ID 无内容哈希**：`gv-<uuid8>` 随机生成；`GenomeVersion` 无 `registry_sha256` / `content_hash` | `kernel/orchestration/genome_version.py:39-48、:172` | **P2**：无法用版本 ID 直接验证“同一内容”；跨库/跨机复现需另存哈希 |
| **F12** | **`_version_of()` 取错属性**：`genome.current().version`，而 `GenomeVersion` 只有 `version_id`；异常被吞，RSI 结果里的 `genome_version` 恒为空串 | `interfaces/rsi_wiring.py:150、154-158`；`kernel/orchestration/genome_version.py:43-48` | **P2**：RSI 运行结果的版本回执不可用；现有测试未覆盖 |
| **F13** | **`governance_overhead_ms` 只有声明，没有写入** | `kernel/agent/telemetry/trace.py:42-49`；全仓 `git grep governance_overhead_ms` 仅此一处 | **P2**：AGENTS.md 注入的耗时/成本没有观测；设计说“trace 可核对”目前只对哈希成立 |
| **F14** | **AGENTS.md 实测 6,862 字节；上限 32,768；默认关闭** | 本轮 `sha256`/字节实测；`settings.py:171`；`governance.py:92-108` | **P2**：每请求注入约 6.8 KB；token 数取决于分词器，未做本轮成本实测 |
| **F15** | **样本量口径**：`DEFAULT_SAMPLE_SIZE = 10` 定义在 `kernel/evolution/golden_eval.py:40`（不是 `evals/golden_sets.py:40`）；本机 held-in 47 / held-out 23；代码只要求 held-out ≥5 | `kernel/evolution/golden_eval.py:40`；`evals/golden_sets.py:76`；本轮 `load_heldin_tasks()` / `load_heldout()` 实测 | **P2**：23 是本机数据，不是代码保证；CI/他机可能不同 |
| **F16** | ~~**多 workspace 共享进程级单槽**~~ **已修（2026-12-06 工作树）**：`genome_runtime._active` 原为全局单槽；`gateway_wiring` 按 workspace 建 store；`skill_memory` 读全局槽 | `kernel/orchestration/genome_runtime.py`（按 workspace 分槽）；`interfaces/gateway_wiring.py`（按 workspace 登记）；`kernel/evolution/skill_memory.py`（按 workspace 读取） | **P2 → 已修**：持有位改为按 workspace 键分槽，各读各的；未注册的 workspace 读不到（=「未启用 RSI」默认路径），**不回落命中别的工作区**；RSI/评测主链路已显式传 workspace（本批修复）。回归测试见 `tests/test_genome_persistence.py::TestWorkspaceIsolation` 与 `tests/test_expression_snapshot.py` |
| **F17** | **30 个 locus 是人工逻辑切分，不是可解析注册表**：`AGENTS.md` 有 11 个 `###`（10 原则 + 1 晋升细则）、`rules.md` 有 20 个 R-ID；无 locus parser/schema | `gene-locus-cut-20261205.md` §2–§4；`AGENTS.md:10-94`；`.rules/rules.md` | **P1**：标题解析会因格式漂移产生不同计数；ID 稳定性未落地 |
| **F18** | **“定义源”与“变异靶面”不是同一件事**：12-02 的 AGENTS.md 不可测结论仍适用于**条款级测量**；12-05 只是把它定为定义源，并把日常变异靶面留在 Tier 1 | `docs/prompt-genome/重规划 · 20261202...` §3；`gene-system-principles-20261205.md` §3.1/§3.1.1；`gene-system-memory-20261205.md` §0（“换主战场”表述需修正） | **P1**：文档口径不统一会把“登记现状”误读成“RSI 改治理层” |

#### 9.2.1 F2 的最小复现（临时目录，非生产数据）

```text
A = gv-9436449b
B = gv-06b4d180
C = gv-2f5103a8
（版本 ID 每次随机，以上仅为本次复现的示意值）
操作：A → B → rollback() → C
内存链：gv-0, A, C（cursor=2）
磁盘链：gv-0, A, B, C（cursor=2）
重新加载：current = B   ← 期望 C
```

复现要点：`GenomeVersionStore.activate()` 在内存里裁剪 `cursor` 之后的分支，但 `GenomeStore` 只追加；`GenomeStore.load_chain()` 读回全部行，`load_cursor()` 读整数 2；`GenomeVersionStore.__init__` 用这个整数索引**含被弃分支的磁盘链**，于是指向 B。修复方向：游标存 `version_id` 而不是整数；或在 `activate()` 时对磁盘做截断/压缩；或维护独立的 active 指针。无论选哪种，都必须加 `rollback → activate → reload` 的回归测试。

**2026-12-06 修复记录（已入库，`b8077b93` 等）**：`GenomeStore` 新增 `active.json`（`version_id` 权威指针）与 `load_active()`；`GenomeVersionStore._resolve_active_index()` 按 ID 恢复；旧库只有整数游标时一次性迁移并回写；指针损坏/越界**显式失败**（`gateway_wiring` 也不再退化成纯内存）。**2026-12-06 二次修复（本批）**：版本记录 `parent_version_id`，重启后沿父谱系恢复；`rollback()` 回直接父版本，`rollback_to()` 只接受当前祖先；写入用跨进程事务 + 活动指针 revision 拒绝过期写者。`tests/test_genome_persistence.py` 分支/旧库/写失败/并发用例全绿；全量 9,510 passed / 0 failed，`batch_gate` ALL GREEN。

### 9.3 六维评估（更新）

#### 9.3.1 架构契合度：中高，但有三处硬断层

**契合**：四层结构、`CapabilityRegistry`、`GenomeProposal` / `ValidationGate` / `GenomeVersionStore`、生产聊天路径的 `PromptBuilder` + `ContextBuilder` 都可复用；不需要从零建管线。

**不契合**：
1. **验证链与执行链不是同一条**（F1）：gate 的 replay 环境不消费被激活的 genome。
2. **版本链不能可靠恢复**（F2）：append-only 与整数游标在回滚分支上不自洽——**已修**（`active.json` + 父谱系 + 事务 + revision 过期写拒绝）。
3. **治理链没有审批态**（F3）：验证通过即生效，和“维护者评审”不是同一件事。

判定：**可以作为演进底座，但不能按“已有完整闭环”描述**；先修事实缺陷，再谈条款级仪表。

#### 9.3.2 实现复杂度：低 → 高分层

| 改造项 | 复杂度 | 依据 |
|---|---|---|
| 只读 locus 注册表（30 条 + 哈希 + source span） | **低** | 纯解析/索引，不改执行路径；但需先定 ID 规则 |
| AGENTS.md 整文件注入 | **已做（低）** | `governance.py` + 两个注入点；默认关闭 |
| 表达快照（运行 → 版本） | **中** | 需先收口装配口；`genome_snapshot` 零实现 |
| `task_signature` 真正选择配置 | **中高** | 需定义签名→版本映射、存储与失效策略；当前是全局单版本 |
| 审批/生效分离 | **高** | 需新增 `pending_review`、审批人/证据、`activate` 授权校验、回滚演练 |
| 版本链恢复修复 | **中高** | 数据结构/持久化协议改动；需故障注入与并发测试 |
| 让 A1' 真正测到 prompt/skill | **高** | eval runner 要接 `PromptBuilder`/`task_signature`，或 `apply_proposal` 要直接改评测 prompt；并加“候选必须变化”的断言 |
| 条款级归因（rule_check + join） | **高** | 需 locus ID、观测通道、触发场景库、统计功效；不是纯工程 |

#### 9.3.3 性能与扩展性：可接受但未实测

- **注入成本**：AGENTS.md 实测 6,862 字节，上限 32,768；每请求追加到 system prompt。设计估算约 6.8 KB，但未做 token/延迟实测；`governance_overhead_ms` 字段未写入（F13）。
- **解析成本**：30 个 locus 的哈希/比对在毫秒级可忽略；上百/上千 locus 时需分层哈希（按作用域/文件分组）。
- **装配调用**：生产 3 个直接 `resolve_harness()` + 1 个间接；`assemble()` 未被生产使用（F6）。每次调用都会读全局 `tier1_active()`，但无缓存/指纹；目前规模小，未 profile。
- **评测成本**：A1' 的设计是 1 提案 + 1 次 gate（baseline + candidate 各 10 条 ≈ 20 次 LLM 调用），但这不是完整 gate 的上限；held-out 23 条、重试、模型迭代、report 成本另计。若 F1 不修，20 次调用测的是同一配置。
- **扩展瓶颈**：`genome_runtime` 已按 workspace 分槽（2026-12-06 工作树修 F16），多 workspace/多租户并发不再串配置；RSI/评测主链路已显式传 workspace，其余未传调用方在多 workspace 下返回 None（宁可不生效也不串用）。trace 无 GC/保留策略（可行性研究 D8/E18），快照与 rule_check 会无界增长。
- **held-out**：本机 23 条、仓外 `~/.agentnodes/eval_heldout/`；代码只要求 ≥5（F15）。CI 没有该目录时 gate 走 `reject_escalate`，无法做完整验证。

#### 9.3.4 维护成本：中，主要来自“双份真相”

- 治理文本由 `gh gist` 外部维护（`AGENTS.md` 头尾 `gh-managed`），仓内未发现同步脚本；locus ID 需要跨外部编辑保持稳定（F17）。
- 装配逻辑分散在 `skill_memory` / `harness_resolver` / `ToolRegistry` / `PromptBuilder` / `SessionController`；`apply_tool_set` / `apply_skill_set` 生产未用，内联实现重复（F6）。
- 现有两份“文档记忆”（`gene-system-memory-20261205.md` 与本文）并存；本文 §9 是代码级复核，冲突时以本文为准。
- 版本链、`genome_store`、`genome_runtime`、`settings`、`templates` 仍是多份资产；P5 的“单一中枢”目前只是概念，逻辑统一比物理搬迁更现实。

#### 9.3.5 潜在风险（按优先级）

| 级 | 风险 | 证据 | 影响 / 建议 |
|---|---|---|---|
| **P0 → 已修** | 验证链不消费提案（F1） | `run_evals_llm.py:109-123`；`golden_eval.py:284-291`；`rsi_wiring.py:391-426` | D8-1/2/3 已让 eval 走生产装配核，并在 gate 前拒绝 no-op/无效果候选 |
| **P0 → 已修（二次修复）** | 版本恢复错版（F2） | 临时目录复现；`genome_version.py`（父谱系）；`genome_store.py`（事务 + revision）；修复见 §9.2.1 | 已改为 `active.json` 的 `version_id` 权威指针，并补 `parent_version_id` 祖先链、跨进程事务与过期写者拒绝；分支回滚回归测试已绿 |
| **P0 → 已修** | 审批与生效未分离（F3） | `validation_gate.py:397-403`；`genome_proposals.py:22-27`；`proposal_service.py` | D7-1/2/3/4 已落地：pending_review + service/store/CLI/overlay + activate_approved |
| **P0 → 已修** | A1' `change` 形状 no-op（F4） | `builder.py:269、:461-474`；`test_harness_wiring.py:249` | D8-2 `validate_change` 已拒绝顶层 text；D8-3 再拒绝无效果候选 |
| **P1** | `task_signature` 语义空转（F5） | `skill_memory.py:127-175` | “选择性转录”名不副实；实现或改名 |
| **P1** | 装配口多入口 + `assemble()` 仅测试（F6） | `git grep` 实测 | 表达快照无落点；收口或明确改写“唯一入口”文案 |
| **P1** | AGENTS.md 注入默认关闭 + 覆盖不全（F7/F8） | `settings.py:169`；`session_controller.py:968-969` | 不配置=不生效；纯 LLM 无 system 路径不覆盖 |
| **P1** | 定义源/变异靶面口径冲突（F18） | 12-02 §3 vs 12-05 §3.1 vs 旧记忆 §0 | 误读为“RSI 改治理层”；统一表述为“定义源在治理层，变异/测量靶面在 Tier 1” |
| **P1** | AGENTS.md 注入的信任边界未定义（**推断**） | `governance.py` 直接读 workspace 文件并注入 system prompt | 不可信 workspace 可注入任意指令；需 allowlist/租户隔离/开关 |
| **P1** | 强制规则缺失能力的失败语义未定 | 设计稿 §4.2；本文件 §5 P0 | 跳过单条规则 vs 拒绝受保护动作；安全规则不能静默跳过 |
| **P1** | held-out 仓外，CI 不可用 | `golden_sets.py:76、:133-155`；本机 23 条 | CI 无法完整验证；需决定制品化或只允许有 held-out 的环境验证 |
| **P2** | replay 临时版本落盘（F9） | `rsi_wiring.py:398-421` | 版本链混入未批准版本；改用内存 overlay 或隔离账本 |
| **P2** | `activate` 无组件白名单（F10） | `genome_version.py:167-183` | 直接调用者可污染审计链；加 `TIER1_COMPONENTS` 校验 |
| **P2** | 版本 ID 无内容哈希（F11） | `genome_version.py:39-48` | 跨库复现/比对困难；加 `content_hash` |
| **P2** | `_version_of` 取错属性（F12） | `rsi_wiring.py:154-158` | RSI 结果版本回执恒空；修为 `version_id` 并加测试 |
| **P2** | `governance_overhead_ms` 未写入（F13） | `trace.py:42-49` | 注入成本不可观测；补埋点或删字段 |
| **P2 → 已修** | 多 workspace 全局单槽（F16） | `genome_runtime.py`（按 workspace 分槽） | 已按 workspace 隔离：各读各的，未注册 workspace 返回 None |
| **P2** | 30 locus 仅人工切分（F17） | `gene-locus-cut`；`AGENTS.md` / `rules.md` | 解析漂移；先做只读 registry + ID 规则 |
| **P2** | 70 项 env 的“全入”与敏感值 | `settings.py` `ENV_TABLE` 实测 70；原则文档 §7 问题 6 | 密钥/敏感值不能入基因文本；先定排除清单 |

#### 9.3.6 缺失信息（未确认清单）

1. **“所有选项可提案”是否包括 Tier 0**？若包括，RSI 如何提案但不生效？设计稿倾向“维护者专用提案类”，但这与“所有选项允许 RSI 提案”可能冲突。
2. **AGENTS.md / rules.md 的权威副本**：仓根、gist、还是 workspace 配置路径？`gh-managed` 同步后 locus ID 如何保持稳定？
3. **locus ID 规则**：稳定序号、标题路径、内容哈希后四位？删除/拆分/合并时是否复用编号？
4. **`task_signature` 语义**：应当选择不同基因组，还是只作为标签？若是选择，映射与失效策略是什么？
5. **prompt 变更 schema**：`{role: {"text": ...}}` 是否唯一合法形状？是否需要 `PromptChange` dataclass 与校验器？
6. **表达快照**：粒度（会话/回合/装配）、落点（trace/独立账本）、保留策略、写入失败是否影响主流程？
7. **审批角色与证据**：谁签、留什么证据、是否需要双人、紧急回滚谁有权？
8. **版本存储语义**：整数游标 vs 版本 ID；损坏行/加载失败是拒启还是新建起点；并发写如何串行化？
9. **A1' 的 eval harness**：用哪个 role / prompt / task_signature？如何证明“候选确实变了”？
10. **AGENTS.md 注入的信任边界**：web 多租户/不可信 workspace 是否默认关闭？是否需要内容清洗/转义/租户隔离？
11. **“变量全入”的范围**：70 项 env 全部登记，还是只登记影响行为的子集？密钥如何排除？
12. **与 W0–W5 的关系**：基因系统是并入 W1 边界收口，还是另立波次？在途 8 个 `src/` 文件未收口前不能动装配链路。
13. **成本基线**：整文件注入的 token/延迟、resolver 调用、快照写入、held-out 回放的真实成本，均无本轮实测。

### 9.4 改进建议（按顺序）

1. **先修 F1（P0，D8-1/2/3 已做）**：`run_evals_llm._run_one()` 已走 `assemble_loop_parts` + `task_signature` + compaction；`GoldenTask` 有可选 `role` / `task_signature`；`validate_change` 拒绝 no-op；`ExpressionSnapshot` 在 gate 前拒绝无变化候选。
2. **再修 F2（P0，已二次修复）**：`active.json` + `version_id` 权威指针已入库；本批补 `parent_version_id` 祖先链、跨进程事务、revision 过期写拒绝与“旧血缘不猜”语义。`A→B→rollback(A)→C→reload→rollback()==A`、写失败、旧库歧义与过期写者均有回归测试；全量 + `batch_gate` 已过。
3. **修 F3（P0，D7-1/2/3/4 已做）**：`pending_review` + `ProposalService` + `ProposalStore` + CLI + replay overlay + `activate_approved` 已落地，批准必须带 `reviewed_by`；`replay:` 不再写生产版本链。D8-1/2/3 也已落地。详见 `gene-d7-d8-executable-plan-20261206.md`。
4. **修 F4（P0/A1'，D8-2 已做）**：`validate_change` 已按组件校验；prompt 必须是 `{role: {"text": ...}}`；`GenomeProposal.new` 与 `ValidationGate` 双重调用。A1' 冒烟前仍需真实 provider 跑 10 条 baseline/candidate。
5. **修 F5/F6（P1）**：二选一——实现按 `task_signature` 选择版本；或明确改名为“全局生效基因组 + 签名标签”，删掉“选择性转录”的承诺。收口装配口：让 `assemble()` 成为生产唯一入口，或明确改写 docstring；表达快照挂在收口点。
6. **修 F7/F8（P1）**：把 AGENTS.md 注入的覆盖范围写成矩阵；默认关闭；为不可信 workspace 加 allowlist/租户隔离/内容清洗；补 `governance_overhead_ms` 或删字段。
7. **只读 locus registry 先行（P1）**：为 AGENTS.md 的 10 条原则 + rules.md 的 20 条 R-规则分配稳定 ID、`text_sha256`、`source_span`、`governance_layer`；不改写原文、不做物理搬迁。先证明“解析可重复 + ID 不漂移”，再谈执行。
8. **稳定层 / 倾向层落到策略表（P1）**：治理层 30 个 locus 归稳定层（只登记、不自动变异）；Tier 1 的 17 role prompt + 26 skill 归倾向层（可提案、可验证）。数值参数首批不调优；“全入”只做登记，不做优化。
9. **A1' 重新设计（P1）**：在 F1/F4 修好前不要跑；先建“触发场景集”（每规则 ≥3 场景），held-in 47 只看一般行为，held-out 23 只判回归；不要用 47/23 分数差当条款效应量。
10. **观测与保留（P2）**：先定 trace / 快照保留策略；给 `rule_check` / `genome_snapshot` 设计 schema；`governance_overhead_ms` 真正写入；补敏感信息脱敏。
11. **文档收口（P2）**：把 `gene-system-memory-20261205.md` 的“换主战场”改为“定义源上移、变异靶面仍在 Tier 1”；把 F1–F5 的更正写回 `gene-config-implementation-plan` / `gene-config-agent-architecture-review`；INDEX 已登记本文，无需新增行。

### 9.5 待确认问题（按阻塞顺序）

| # | 问题 | 谁能答 | 阻塞什么 | 建议默认 |
|---|---|---|---|---|
| 1 | “所有选项可提案”是否包括 Tier 0？RSI 可否创建 Tier 0 提案但不生效？ | 用户 | 提案面/审批模型 | 允许 RSI 创建提案、禁止自动生效；运行时 Tier 0 冻结不变 |
| 2 | AGENTS.md 的权威副本与同步流程？locus ID 如何跨 gist 编辑稳定？ | 用户/维护者 | 定义源登记 | 仓根副本只读登记；外部同步作为来源证据；ID 不复用 |
| 3 | `task_signature` 是否应选择不同基因组？ | 用户/维护者 | 装配语义/快照 | 先明确为“标签”，或实现最小映射 |
| 4 | prompt 变更的合法 schema？是否只允许 role-keyed `{"text"}`？ | 维护者 | A1'/提案校验 | role-keyed；未知形状 fail loud |
| 5 | 审批人、证据、紧急回滚权限？ | 用户/维护者 | 治理闸 | 单人维护者 + 可回查证据起步 |
| 6 | 版本存储恢复语义与损坏处理？ | 维护者 | 可信回滚 | 存 `version_id` 指针；损坏拒启 |
| 7 | 表达快照落点/保留策略？ | 维护者 | 观测链 | 先独立只读账本；失败不阻塞主流程但必须可见 |
| 8 | A1' 用哪个 eval harness / role？ | 维护者 | go/no-go | 先修 F1/F4，再做最小冒烟 |
| 9 | AGENTS.md 注入的信任边界？ | 用户/安全负责人 | 多租户上线 | 默认关闭；不可信 workspace 不启用 |
| 10 | “变量全入”的范围与敏感值排除？ | 用户 | 基因登记 | 先登记行为相关子集；密钥永不入基因文本 |
| 11 | 与 W0–W5 的排序？ | 用户/维护者 | 并行争用 | 先收口在途 `src/`，再并入 W1；不另立波次 |
| 12 | 成本/延迟基线？ | 维护者 | 性能验收 | 先量 system prompt 长度、resolver 次数、快照写入耗时 |

### 9.6 来源索引（明确）

| 结论域 | 主要来源 |
|---|---|
| 设计目标、范围、权限裁决 | `docs/design/gene-config-agent-architecture-discussion-20261205.md` §1–§3；`docs/design/gene-config-agent-architecture-design-20261205.md` §1–§2 |
| 概念模型、治理闸、四层观测、失败语义 | `docs/design/gene-config-agent-architecture-design-20261205.md` §3–§6 |
| 独立评审、缺口与待裁决 | `docs/design/gene-config-agent-architecture-review-20261205.md` §1–§6 |
| 六阶段实施计划、W 波次对表 | `docs/design/gene-config-implementation-plan-20261205.md` §3–§8 |
| 六条原则、30 个 locus、定义源裁决 | `docs/design/gene-system-principles-20261205.md` §0–§8；`docs/design/gene-locus-cut-20261205.md` §0–§7 |
| 12-02 靶面重定位、A1' 成本、47/23 功效 | `docs/prompt-genome/重规划 · 20261202 · 前提漂移与重新定位.md` §2–§6 |
| 规则基因组 v2、ID 脊柱、trace 绑定 | `docs/prompt-genome/rule-genome-design-20261117.md` §1–§6 |
| 可行性、D1–D10、A1–A4、E18 | `docs/prompt-genome/可行性研究 · 困难与证伪点 · 20261120.md` §0–§7 |
| GRL 对象、位点/等位、Tier 覆盖 | `docs/prompt-genome/GRL-基因规约语-20261118.md` §2–§4 |
| 合并 schema v0.9、字段/真源矩阵 | `docs/prompt-genome/三schema合并规格 · GRL∪Registry∪Locus · 20261120.md` §1–§4 |
| UPGF 两域/一回路、U1/U4 裁决 | `docs/prompt-genome/unified-framework-design-20261119.md` §2–§6 |
| G/E/P 三层、种系屏障 | `docs/GEP-RSI 架构说明图 · v1.1 校准版.html` |
| 单规则生命周期、反事实对照（示意） | `docs/prompt-genome/单规则生命周期示例 · R-002 走查 · 20261119.html` |
| AGENTS.md 加载/注入设计、覆盖矩阵 | `docs/design/agents-md-loader-upgrade-20261205.md` §1–§8；`docs/agents-md-loading-industry-research-20261205.md` |
| 提案/Tier 限制 | `src/agentnodes/kernel/evolution/genome_proposals.py:30-101` |
| 验证/自动批准/held-out/cost | `src/agentnodes/kernel/evolution/validation_gate.py:30-127、:360-417、:489-520` |
| 版本链/回滚/恢复 | `src/agentnodes/kernel/orchestration/genome_version.py:39-211、:294-343`；`src/agentnodes/foundation/storage/genome_store.py:40-115` |
| 运行期单槽 | `src/agentnodes/kernel/orchestration/genome_runtime.py:22-41` |
| 装配读取、`task_signature` 空转 | `src/agentnodes/kernel/evolution/skill_memory.py:127-175`；`src/agentnodes/kernel/agent/factory/harness_resolver.py:50-266` |
| prompt/skill 覆盖形状 | `src/agentnodes/kernel/agent/prompt/builder.py:249-277、:461-504`；`tests/test_harness_wiring.py:249` |
| 工具集裁剪 | `src/agentnodes/kernel/agent/tools/core.py:920-958`；`src/agentnodes/kernel/agent/loop/core.py:1058-1066` |
| compaction 覆盖 | `src/agentnodes/kernel/gateway/session_controller.py:840` |
| golden eval 默认 runner | `src/agentnodes/kernel/evolution/golden_eval.py:284-291、:379-448`；`src/agentnodes/evals/run_evals_llm.py:90-123` |
| replay 临时激活 | `src/agentnodes/interfaces/rsi_wiring.py:391-426` |
| trace 字段 | `src/agentnodes/kernel/agent/telemetry/trace.py:42-49、:114-144` |
| AGENTS.md 注入点 | `src/agentnodes/kernel/agent/context/core.py:100-131`；`src/agentnodes/kernel/gateway/session_controller.py:955-969`；`tests/test_governance_loader.py:110-153` |
| 配置默认值/上限 | `src/agentnodes/foundation/config/settings.py:166-172` |
| 提交 | `6cb65aae`（加载器）· `548a7177`（注入）· `50eb3e3d`（首版系统记忆）· `05460609`（记忆更正）· `221e0d78`（gene-config 设计/评审入库） |
| 本轮实测 | `ENV_TABLE=70`；`AGENTS.md=6,862 bytes`；`load_heldin_tasks()=47`；`load_heldout().available=True / 23`；`DEFAULT_SAMPLE_SIZE=10`；版本链复现（§9.2.1） |

### 9.7 诚实边界

- 本轮**只读**：读设计资料与代码，运行了只读脚本/临时目录实验；**未改实现代码、未跑全量 pytest、未用真实 LLM、未做磁盘并发/崩溃注入**。
- F1/F4 是静态代码路径结论，未用真实 provider 跑 A1'；F1 的后果在“默认 runner + 未传 task_signature”的组合下成立，若生产/测试使用自定义 runner 需另核。
- F2 是 `GenomeStore` + `GenomeVersionStore` 的**临时目录确定性复现**，不是生产库端到端；并发写、半写行、磁盘满等未测。
- 行号与文件路径基于工作树（含并行会话在途改动），提交后可能漂移；引用时以函数名/符号为准。
- “AGENTS.md 注入的 prompt injection 风险”是**推断**，未做攻击实验；是否可接受取决于 workspace 信任模型。
- 本文是**文档记忆/评估**，不是实施授权；§9.5 的问题未获答复前不得据此推进实现。
- 本文为未跟踪文档（`docs/design/gene-foundation-design-memory-20261205.md`），未提交；`docs/INDEX.md` 已有登记行（并行会话在途）。

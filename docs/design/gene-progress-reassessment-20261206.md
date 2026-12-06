# Gene 系统进展复核与文档记忆（2026-12-06）

> **性质**：基于当前工作树的增量梳理与评估，不是实施授权；不替代[现行设计整理](./gene-system-consolidated-20261206.md)。
> **基线**：HEAD `2786267b`；工作树还包含其他 Agent 对文档、审批、回滚、隔离及观测模块的未提交改动。下述事实仅对本次复核时点有效。
> **状态区分**：**已提交**指当前 HEAD 可见；**在途**指工作区未提交或未跟踪；**资料记载**不等同于本轮独立实测。

## 1. 新进展一览

| 方向 | 本次看到的进展 | 状态与边界 |
|---|---|---|
| 定义源与模型 | [整理版](./gene-system-consolidated-20261206.md)与[架构设计](./gene-system-architecture-design-20261206.md)区分 locus、基因版本、基因组版本、表达及表型；30 条原则级位点形成[清单](./gene-locus-manifest-20261206.md)。 | 清单及生成器已提交；本轮 `python scripts\dev\gene_locus_inventory.py --check` 退出码 0。定义源登记不等于条款级运行时表达。 |
| AGENTS.md | [治理注入](../../src/agentnodes/kernel/agent/context/core.py)在系统提示词构造时调用治理块加载。 | 已提交；更正旧记忆中“完全无注入”的时点结论。覆盖范围、信任来源及条款级追溯仍需分别核验。 |
| 审批与生效 | [验证闸](../../src/agentnodes/kernel/evolution/validation_gate.py)通过后转 `pending_review`；[ProposalService](../../src/agentnodes/kernel/evolution/proposal_service.py)提供批准和激活，提案事件由 [ProposalStore](../../src/agentnodes/kernel/evolution/proposal_store.py)记录。 | D7 主体已提交；非空 `reviewed_by` 是留痕，不自动证明维护者身份或授权。公开底层 `activate`、`set_tier2` 仍需纳入写路径和信任域审查。 |
| 评测与表达 | [评测 runner](../../src/agentnodes/evals/run_evals_llm.py)尝试使用生产装配核；[表达指纹](../../src/agentnodes/kernel/evolution/expression.py)比较部分组件的候选/基线；replay 使用候选 overlay。 | D8 主体已提交；表达指纹是效果检查，不是包含规则选择原因、来源及生命周期的完整运行快照；四种组件以外的效果检查仍有范围限制。 |
| 版本恢复 | [GenomeStore](../../src/agentnodes/foundation/storage/genome_store.py)引入按版本 ID 的 `active.json` 指针。 | 已提交；本轮内存替身验证“回滚后新版本重启恢复”已改善，但再次回滚仍有分支问题，见 §4。 |
| 人工回滚与 workspace | 手动回滚请求、审批和 CLI；活动基因组按 workspace 分槽。 | **已收口（本批）**：[proposal_service.py](../../src/agentnodes/kernel/evolution/proposal_service.py)、[rsi.py](../../src/agentnodes/interfaces/cli/commands/rsi.py)、[genome_runtime.py](../../src/agentnodes/kernel/orchestration/genome_runtime.py)及相关测试已补齐；`resolve_harness` / `expression.snapshot` / RSI effect check 已贯通 workspace，多 workspace no-op 误判有回归测试。并发隔离仍需实测。 |
| 规则观测三件仪表 | [位点注册](../../src/agentnodes/kernel/evolution/locus_registry.py)、[规则观测](../../src/agentnodes/kernel/evolution/rule_check.py)、[归因报告](../../src/agentnodes/kernel/evolution/attribution.py)。 | 三个模块及对应测试是**未跟踪在途文件**；只读搜索未见生产代码调用这些模块。模块存在不等于真实规则观测、事件 join 或因果归因已在生产闭环。 |

## 2. 当前目标关系与设计判断

目标链路是：定义源与规则 ID/版本 → 选择和装配 → 本次表达快照 → 行为与独立观测 → 评测 → RSI 提案 → 维护者评审 → 受控发布与可回滚历史。trace 是证据，不是基因；代码中的能力实现与配置声明仍是不同资产。应用业务语义留在 apps，物理依赖方向与 G/E/P 语义轴正交。

方案仍有条件可行：已能复用部分治理加载、验证、版本和 prompt 装配能力，减少从零建设；但中枢的唯一权威、规则版本历史、运行级证据及受信任的授权尚不能仅由当前模块声明证明。新增的参数“登记”与先前首批“不涉及参数”是否只是观察范围与变更范围的区别，仍需维护者确认；不可擅自推导为首批数值自动调优。

## 3. A1' 实验状态

[A1' 读数](./gene-a1-prime-reading-20261206.md)的**第二批**记载候选进入待评审、经批准后激活，held-in 0.915→0.965、held-out 0.840→0.860；第一批候选则因 429 失败。相应本地产物存在，本批只核对了结果文件顶层结构及事件类型 `created → validated → approved → activated`，**未复跑模型、未独立核实评分内容或批准人身份**。两批结果必须分开引用，不得跨批比较。

该实验是链路试验，不是条款因果证明：单次、单 seed、held-in 10 条与 held-out 5 条，成本样本只有 1 条，且实验将 `min_cost_samples` 从生产默认 3 放宽至 1。即使记录的分数上升，也不能据此认定删除规则有益或证明生产成本门满足要求。

**版本冲突**：已提交 HEAD 的同一读数文档仍写“候选因 429 未验证”，工作树改为第二批通过；[整理版](./gene-system-consolidated-20261206.md)仍有早期 429 表述。引用实验时必须注明**在途第二批资料**，待维护者核对产物、审批和文档一致性，不能简单将两批结果混为一谈。

## 4. 重点风险与验证结果

| 优先级 | 发现与证据 | 影响与建议 |
|---|---|---|
| P0 | **分支重启后再次回滚错靶**：以支持 `load_active/set_active` 的内存存储替身执行 A → B → 回滚 A → 激活 C → 重新加载，恢复 C 为真；对重启后的对象再调用 `rollback()`，结果为被弃分支 B，非 A。代码依据：[genome_version.py](../../src/agentnodes/kernel/orchestration/genome_version.py)重建整个追加链并按索引回退。 | 按 ID 保存当前值修复了首次重启落点，但未证明历史父子谱系正确。建议增加父版本关系、迁移策略与重启后的分支回滚回归；本轮未做磁盘、并发或崩溃测试。 |
| P0 | **授权与审计尚需闭环**：[ProposalService](../../src/agentnodes/kernel/evolution/proposal_service.py)检查状态和非空 `reviewed_by`；[GenomeVersionStore](../../src/agentnodes/kernel/orchestration/genome_version.py)仍暴露底层直接写方法，gate 有自动退锚路径。 | 当前实现提供审批流程和标识，不证明调用者是受授权维护者，也不证明所有路径不能绕开。区分紧急保护回滚和受审手动回滚，明确身份、权限、直接写路径及审计原子性。 |
| P1 | ~~**workspace 接缝尚未贯通**~~ **已修（本批）**：持有位按 workspace 分槽后，[resolve_harness](../../src/agentnodes/kernel/agent/factory/harness_resolver.py)、[expression.snapshot](../../src/agentnodes/kernel/evolution/expression.py)与 RSI effect check 均已携带 workspace；多 workspace 下无归属读取仍返回空（宁可不生效也不串用），但 RSI/评测链路已显式传参。 | 回归测试覆盖“注册两个 workspace 后 tool_set 效果仍可检出”；overlay 替换共享槽的并发隔离仍需真实并发测试。 |
| P1 | **归因锚点未核验**：在途 [attribution.py](../../src/agentnodes/kernel/evolution/attribution.py)仅依据 `rule_check` 中 `call_id` 是否存在记为 anchored；本轮构造一个不存在于任何事件的 ID，仍得到 `anchored=1`。 | 这是“携带 ID”而非证明已 join 到行为点；归因还未消费 event_log 或核实规则版本，不能宣称完整四段证据链或零观测等于零表达。应校验 session/事件/版本对应，未匹配单列。 |
| P1 | **所有选项可提案尚未满足**：[GenomeProposal](../../src/agentnodes/kernel/evolution/genome_proposals.py)仍拒绝 Tier 0，并限制 Tier 1 类别。 | 保留既有执行保护，同时区分 RSI 可提交建议与执行权限；先设计人审及可拒绝通道，不以放宽写入替代提案能力。 |
| P1 | **持久化故障与历史解析**：版本链读取异常仍有重新开始的分支，写入失败会记录告警但不阻断内存升版；[ProposalStore](../../src/agentnodes/kernel/evolution/proposal_store.py)会跳过损坏事件。 | 审计和当前生效事实可能脱节；需针对磁盘故障、部分写、重启及审批事件丢失明确失败语义。 |
| P2 | **部署与成本**：[locus_registry.py](../../src/agentnodes/kernel/evolution/locus_registry.py)默认从仓库 `docs/design` 读取清单；短哈希和历史版本保存策略尚需设计。 | 安装包是否包含清单尚未验证；需验证打包部署、历史可解析、漂移及清单真实性。观测数据保留/脱敏与实际延迟、token 成本也需基线。 |

## 5. 建议下一步

1. **先收口在途改动**：由当前维护者确认工作树归属和提交边界；不覆盖或合并其他 Agent 的在途工作。
2. **优先修复可信回滚与审批边界**：围绕重启分支、审批者授权、自动退锚、落盘失败建立真实路径测试；在安全底线未验证前不放宽生产写路径。
3. **贯通 workspace 与候选隔离**：主链路（resolver / 表达指纹 / RSI effect check / 评测装配）已传入同一 workspace；下一步补真实装配的并发隔离测试。
4. **让观测从样本走到真实事件**：校准锚点，核验行为点、版本和会话的 join；将缺证据和未触发单独报告。
5. **规范化 A1' 证据**：保留两批差异，核实维护者批准与实际产物，固定生产门配置，采用多次对照后再讨论规则效果。
6. **再讨论扩展**：统一定义源、参数登记范围、长期中枢与已有重构计划之间的关系；不要因模块存在就全面迁移。

## 6. 本次验证与来源

- 只读检查近期提交、工作区、上述设计与具体实现；本次无源码修改、无外部模型调用。
- 位点清单 `--check` 通过；版本分支和归因锚点各做一次进程内、无文件写入的确定性小探针，结果见 §4。
- 其他 Agent 文档中关于全量测试、目标测试及模型实验的结果均为**资料记载**，本轮没有重新运行全量测试或 LLM；实验产物仅核对存在、结构与事件类型。
- 先前 [底层设计记忆](./gene-foundation-design-memory-20261205.md)保存了旧版本结论；与本文时点冲突时，应以当前代码和后续复核为准。

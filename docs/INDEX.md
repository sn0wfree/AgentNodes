# 文档索引

> **读哪份、信哪份，看这一页。**
> 2026-11-05 重组为三层：`guides/`（照做就对）· `design/`（决策仍生效）· `archive/`（历史记录）。
> 根目录只留 `INDEX.md`、`REFERENCE.md` 和架构图。

---

## 0. 从这里开始

| 你想做什么 | 读这份 |
|---|---|
| 了解项目是什么、快速跑起来 | [`../README.md`](../README.md) |
| 查命令 / MCP 工具 / swarm preset / 环境变量 | [`REFERENCE.md`](REFERENCE.md) |
| 查提示词基因组研究专题（调研→设计→语言→决策队列） | [`prompt-genome/INDEX.md`](prompt-genome/INDEX.md) |
| 看架构长什么样（含实测数字） | [`architecture-diagram.html`](architecture-diagram.html) |
| 看 foundation 参数怎么分三层（宿主/平台 · Agent 运行 · gene 层） | [`foundation-param-layers-20261207.html`](foundation-param-layers-20261207.html)（可视化 · 裁决定稿） |
| 看 foundation 参数三层的**施工规格**（五条裁决 + 契约 G-1 + C1–C6 连带项） | [`design/foundation-param-layers-20261207.md`](design/foundation-param-layers-20261207.md) |
| 看三层参数体系的**讨论纪要与裁决台账**（10 条裁决 + 待办清单） | [`design/foundation-param-discussion-log-20261208.md`](design/foundation-param-discussion-log-20261208.md) |
| 看 CompactConfig **真值源归属与 M1–M3 迁移**（分轴方案 + 两方案对比） | [`design/compact-config-truth-source-20261208.md`](design/compact-config-truth-source-20261208.md) |
| 看配置域 **class 化**（值对象 + 组合式 ConfigHub） | [`design/config-domain-classification-20261208.md`](design/config-domain-classification-20261208.md) |
| 看 **per-turn 换模型**时模型能力四字段怎么重解析（请求级归属的落地） | [`design/per-turn-model-capability-resolve-20261208.md`](design/per-turn-model-capability-resolve-20261208.md) |
| 看**模型元数据刷新**时用户的能力声明怎么只对它声明的那个模型生效 | [`design/model-info-refresh-user-config-scope-20261208.md`](design/model-info-refresh-user-config-scope-20261208.md) |
| **理解框架理念与当前状态** | [`框架与理念 · v1.2.html`](框架与理念 · v1.2.html)（可读版）· [`design/framework-and-principles-v1.2.md`](design/framework-and-principles-v1.2.md)（md 底稿）|
| 理解四层引擎为什么这样分 | [`design/layered-skeleton-design-20261103.md`](design/layered-skeleton-design-20261103.md) |
| 知道现在拆到哪一步、接下来删什么 | [`design/subtraction-roadmap-v2-20261105.md`](design/subtraction-roadmap-v2-20261105.md) |
| 跑测试 / 门禁 / 分片 | [`guides/test-marker-lanes-design.md`](guides/test-marker-lanes-design.md) |
| 改代码前确认没有已知坑 | [`guides/known-test-defects-20261104.md`](guides/known-test-defects-20261104.md) |

---

## 1. guides/ — 现行操作手册（15 份）

**判据**：现在照着做就是对的。内容与代码同步维护。

| 文档 | 用途 |
|---|---|
| [`code-map.md`](guides/code-map.md) | 代码地图：哪个目录放什么 |
| [`agent-tools-reference.md`](guides/agent-tools-reference.md) | Agent 工具手册 |
| [`mcp-client.md`](guides/mcp-client.md) | 外部 MCP server 接入（client 侧）：配置 schema、命名空间与权限、信任边界 |
| [`extension-points.md`](guides/extension-points.md) | 扩展点放哪（7 机制分工 + 决策树） |
| [`toolset-convention.md`](guides/toolset-convention.md) | 工具集命名与组织约定 |
| [`llm-provider-setup.md`](guides/llm-provider-setup.md) | LLM 供应商配置 |
| [`model-catalog-design.md`](guides/model-catalog-design.md) | 模型目录（ModelHub 解析入口） |
| [`logging-unified-entry-design-20261102.md`](guides/logging-unified-entry-design-20261102.md) | 日志统一入口（`AN_LOG_*` 语义） |
| [`test-marker-lanes-design.md`](guides/test-marker-lanes-design.md) | 测试 lane（llm/e2e/slow）+ 本地验证矩阵 |
| [`ci-sharding-strategy.md`](guides/ci-sharding-strategy.md) | CI 分片（LPT + flaky 治理） |
| [`known-test-defects-20261104.md`](guides/known-test-defects-20261104.md) | 已知测试缺陷（与减法正交的既存问题） |
| [`xfail-tests.md`](guides/xfail-tests.md) | xfail 清单与理由 |
| [`legacy-sessiondb-tech-debt.md`](guides/legacy-sessiondb-tech-debt.md) | 历史 SessionDB 技术债 |
| [`legacy-chat-api-migration.md`](guides/legacy-chat-api-migration.md) | legacy chat API 迁移对照表（旧出口 → 新入口） |
| [`architecture-diagram-changelog.md`](guides/architecture-diagram-changelog.md) | 架构图版本史（v5.1 → 当前） |

---

## 2. design/ — 仍生效的设计与契约（252 份，2026-12-24 实测）

**判据**：文档里的决策仍在代码中执行。已被取代的移到 `archive/`。

> **份数口径（2026-12-24 实测）**：本节 **252 份** = `design/` 顶层 md **249** + `adr/` md **3**；
> 2026-12-10 新增 5 份：[`code-factory-registry-reuse-20261210.md`](design/code-factory-registry-reuse-20261210.md) · [`design-pattern-reuse-survey-20261210.md`](design/design-pattern-reuse-survey-20261210.md) · [`python-idiom-survey-20261210.md`](design/python-idiom-survey-20261210.md) · [`broad-except-contract-plan-20261210.md`](design/broad-except-contract-plan-20261210.md) · [`broad-except-classification-20261210.md`](design/broad-except-classification-20261210.md)；
> 2026-12-13 新增 4 份（Tier 0 真闸 + 审批不阻塞 + 代码逻辑架构审查这批）：[`tier0-vs-30-loci-gap-20261210.md`](design/tier0-vs-30-loci-gap-20261210.md) · [`tier0-locus-gate-20261213.md`](design/tier0-locus-gate-20261213.md) · [`loop-approval-nonblocking-20261213.md`](design/loop-approval-nonblocking-20261213.md) · [`code-logic-architecture-review-20261213.md`](design/code-logic-architecture-review-20261213.md)；
> 2026-12-16 新增 1 份（发布路径产物卫生这批）：[`publish-path-artifact-hygiene-20261216.md`](design/publish-path-artifact-hygiene-20261216.md)；
> 2026-12-24 新增 1 份（三个热点模块拆分这批）：[`hotspot-module-splits-20261224.md`](design/hotspot-module-splits-20261224.md)；
> 2026-12-24 新增 1 份（事件日志批量异步持久化这批）：[`event-log-batch-async-persist-20261224.md`](design/event-log-batch-async-persist-20261224.md)；
> 2026-12-24 新增 1 份（入口 import 冷启动优化这批）：[`import-cold-start-optimization-20261224.md`](design/import-cold-start-optimization-20261224.md)；
> 2026-12-24 新增 1 份（GoalStore 拆分这批）：[`goalstore-split-20261224.md`](design/goalstore-split-20261224.md)；
> 2026-12-24 新增 1 份（SessionService 主题拆分这批）：[`session-service-split-20261224.md`](design/session-service-split-20261224.md)；
> **份数漂移说明**：本索引 12-10 刷新时写 235 份，实际当时已 237 份（此前漏计 2 份）；
> 12-13 按实测重算为 239 份（含 Tier 0 真闸这批 2 份）；四分支合流并入主分支 tip 后为 242 份；
> 再合入 `code-logic-architecture-review-20261213.md` 后按合并后树实测为 **243 份**；
> 12-16 按实测重算为 **247 份**（此前写 243 份，实际当时已 **246 份**——顶层 md 少计 3 份；本批再新增 1 份）；
> 12-24 新增 1 份后按实测为 **248 份**（顶层 md 245 + adr 3）；同日再新增 1 份后为 **249 份**（顶层 md 246 + adr 3）；再增 1 份后为 **250 份**（顶层 md 247 + adr 3）；再增 1 份（GoalStore 拆分）后为 **251 份**（顶层 md 248 + adr 3）；再增 1 份（SessionService 主题拆分）后为 **252 份**（顶层 md 249 + adr 3）。
> `design/release-notes-20261213-four-branch-integration.md` 为本次合流的发布说明草稿，同样计入该数字。
> **html 产物单列、不并入该数字**——`design/` 下 3 份：`agent-next-round-plan-20261204.html` 与
> `gene-config-workflow-20261205.html` 已列索引；`composer-stage1-mockup.html` 未列索引（治理方案 G4 未裁决，待拍板）。

> **2026-12-04 补录**：本索引此前停在 11-24（当时 175 份），11-25 → 12-04 期间新增的
> **43 份**设计文档从未进索引——包括当前主线的六阶段路线、阶段 1/2 计划、覆盖率审计与
> 补测计划（§2.9-H）。已按主线 / 补齐 / UI 三组补入 §2.9-H 与 §2.9-I。

> **2026-12-04 归档（G2 + G3）**：本批把 **35 份**已完成的设计文档移出 `design/`——
> r014 架构收敛族 **22 份**（→ `archive/2026-11/r014/`，族入口见 §2.9-A 的
> [`r014-architecture-convergence-overview-20261204.md`](design/r014-architecture-convergence-overview-20261204.md)）
> 与减法批次族 **13 份**（→ `archive/2026-11/`）。**这些条目仍在本索引内**（链接指向归档路径），
> 归档不等于失联——任何一份 `design/` 文档都不会变成孤儿。

### 2.1 分层与拆分（当前主线）

| 文档 | 内容 |
|---|---|
| [`layered-skeleton-design-20261103.md`](design/layered-skeleton-design-20261103.md) | 四层引擎契约（层归属表、方向规则、机器门禁） |
| [`physical-layer-migration-plan-20261103.md`](design/physical-layer-migration-plan-20261103.md) | `core/` → 四层目录的迁移协议 |
| [`structure-review-graphify-20261104.md`](design/structure-review-graphify-20261104.md) | 结构评审（graphify 第二种量纲） |
| [`structure-fix-w10-design-20261104.md`](design/structure-fix-w10-design-20261104.md) | W10 结构修复 |
| [`target-directory-structure-20261026.md`](design/target-directory-structure-20261026.md) | 目标目录结构 |
| [`agentnodes-split-plan-20261104.md`](design/agentnodes-split-plan-20261104.md) | **拆分总纲**：边界定义（哪些归框架/业务） |
| [`subtraction-roadmap-v2-20261105.md`](design/subtraction-roadmap-v2-20261105.md) | **减法路线图**：批次 4–9 的执行顺序与终态预估 |
| [`hotspot-module-splits-20261224.md`](design/hotspot-module-splits-20261224.md) | **三个热点模块拆分**：SessionService._run_attempt 阶段化 / validation_gate 按检查器拆 / AgentLoop 分 mixin |
| [`event-log-batch-async-persist-20261224.md`](design/event-log-batch-async-persist-20261224.md) | **事件日志批量异步持久化**：后台写线程 + 批量事务 + 写屏障（text_delta 38.8×） |
| [`import-cold-start-optimization-20261224.md`](design/import-cold-start-optimization-20261224.md) | **入口 import 冷启动优化**：llm 懒导出 + kernel 注解导入收窄 + CLI 懒入口/懒 re-export/yaml 局部化 |
| [`goalstore-split-20261224.md`](design/goalstore-split-20261224.md) | **GoalStore 拆分**：门面保留 + schema / rows / evidence / lifecycle / journal 分模块 |
| [`session-service-split-20261224.md`](design/session-service-split-20261224.md) | **SessionService 主题拆分**：门面保留 + fork / queue / attempt / runner / history 分 mixin |
| [`batch3-study-removal-design-20261105.md`](archive/2026-11/batch3-study-removal-design-20261105.md) | 批次 3 设计（study 移除 + Ticket 提取到 L3） |
| [`seam-contract-platform-research-20261030.md`](design/seam-contract-platform-research-20261030.md) | 接缝契约（方向规则 / 触点白名单） |
| [`seam-hardening-design-20261030.md`](design/seam-hardening-design-20261030.md) | 接缝加固设计 |
| [`orchestration-layer-membership.md`](design/orchestration-layer-membership.md) | 编排层成员归属 |
| [`orchestration-triad-design.md`](design/orchestration-triad-design.md) | 编排三元组（Gateway / SessionController / Executor） |
| [`entry-controller-contract.md`](design/entry-controller-contract.md) | 入口-控制器契约 |

### 2.2 执行引擎

| 文档 | 内容 |
|---|---|
| [`unified-agent-engine-design.md`](design/unified-agent-engine-design.md) | 统一执行引擎 |
| [`deep-unification-graph-engine-design-20261031.md`](design/deep-unification-graph-engine-design-20261031.md) | Swarm 编译器化 → GraphEngine |
| [`workflow-module-design.md`](design/workflow-module-design.md) | Workflow 模块（编译器 + resume） |
| [`workflow-design.md`](design/workflow-design.md) | Workflow 层设计 |
| [`p1-1-loop-strategy-abstraction.md`](design/p1-1-loop-strategy-abstraction.md) | Loop 策略抽象 |
| [`p1-2-3-4-strategies.md`](design/p1-2-3-4-strategies.md) | 四种 Loop 策略 |

### 2.3 事件与数据平面

| 文档 | 内容 |
|---|---|
| [`p0-1-event-sourcing-design.md`](design/p0-1-event-sourcing-design.md) | 事件溯源（emit/subscribe/replay） |
| [`p0-1-a4-event-log-migration.md`](design/p0-1-a4-event-log-migration.md) | event_log 迁移 |
| [`s1-event-protocol-unification-design-20261027.md`](design/s1-event-protocol-unification-design-20261027.md) | 事件协议统一（PROTOCOL_VERSION） |
| [`projector-incremental.md`](design/projector-incremental.md) | 增量投影器 |
| [`phase2-web-session-projector-design.md`](design/phase2-web-session-projector-design.md) | Web session 投影 |
| [`p0-2-capability-seams.md`](design/p0-2-capability-seams.md) | 能力接缝 |
| [`p5-1-chat-gateway-parity-design-20261027.md`](design/p5-1-chat-gateway-parity-design-20261027.md) | Chat ↔ Gateway 一致性 |
| [`p5-1-v2-chat-persistence-design-20261027.md`](design/p5-1-v2-chat-persistence-design-20261027.md) | Chat 持久化 v2 |
| [`p5-1b-streaming-tools-design-20261027.md`](design/p5-1b-streaming-tools-design-20261027.md) | 流式工具调用 |
| [`history-sessions-design.md`](design/history-sessions-design.md) | 历史会话 |

### 2.4 上下文与压缩

| 文档 | 内容 |
|---|---|
| [`context-hub-discussion.md`](design/context-hub-discussion.md) | ContextHub 三条硬约束 |
| [`context-overflow-fix.md`](design/context-overflow-fix.md) | 上下文溢出修复 |
| [`compact-design.md`](design/compact-design.md) | 压缩机制 |
| [`compaction-final-fix.md`](design/compaction-final-fix.md) | 压缩最终修复 |
| [`compaction-history-filter.md`](design/compaction-history-filter.md) | 压缩历史过滤 |

### 2.5 交互面

| 文档 | 内容 |
|---|---|
| [`chat-service-design.md`](design/chat-service-design.md) | Chat 服务 |
| [`chat-message-queue-design.md`](design/chat-message-queue-design.md) | 消息队列 |
| [`web-ui-design.md`](design/web-ui-design.md) | Web UI（React + FastAPI） |
| [`tui-final-design.md`](design/tui-final-design.md) | TUI 最终设计 |
| [`tui-redesign-plan.md`](design/tui-redesign-plan.md) | TUI 重设计 |
| [`tui-display-philosophy.md`](design/tui-display-philosophy.md) | TUI 显示哲学 |
| [`right-panel-agent-driven.md`](design/right-panel-agent-driven.md) | 右侧面板 agent 驱动 |
| [`ui-workbench-design-20261115.md`](design/ui-workbench-design-20261115.md) | **UI 轨道主文档**：变迁链 + 8 条设计精髓 + 三表面蓝图 + §11 Grok Bot 对照（待 §6 确认） |
| [`ui-a-token-system-design-20261114.md`](design/ui-a-token-system-design-20261114.md) | U-A 令牌体系：中性化转向 + L1/L2/L3 + alpha 表/specular/刻度表 |
| [`ui-frontend-unit-test-plan-20261116.md`](design/ui-frontend-unit-test-plan-20261116.md) | 前端单元测试计划（R-014）+ §5.5–§5.8 T1–T4 实测回填（122 文件 / 1323 用例 / 89.60%） |
| [`ui-zcode-source-research-20261114.md`](ui-zcode-source-research-20261114.md) | ZCode UI 源码级逆向（§1-§10，U-A/U-B/U-D/U-E 依据） |
| [`ui-grok-bot-source-research-20261116.md`](ui-grok-bot-source-research-20261116.md) | Grok Bot UI 源码级逆向（双 alpha 表/玻璃可关层/刻度/gradient 三条件判定） |

### 2.6 其他契约

| 文档 | 内容 |
|---|---|
| [`system-one-survey-20261109.md`](design/system-one-survey-20261109.md) | System One 调研（Kev 接口事实 + 决策点普查） |
| [`system-one-decision-layer-design-20261109.md`](design/system-one-decision-layer-design-20261109.md) | System One 决策层接入（讨论稿，8 个开放问题） |
| [`typesafe-langchain-integration-survey-20261110.md`](design/typesafe-langchain-integration-survey-20261110.md) | LangChain TypeSafe 集成包调研（0.0.2 产物实测 + 与本项目交叉） |
| [`crewai-survey-20261116.md`](design/crewai-survey-20261116.md) | crewAI 调研（60k Star 微信文核查 + Crews/Flows 事实 + 与本项目对照） |
| [`crewai-design-borrow-20261116.md`](design/crewai-design-borrow-20261116.md) | crewAI 可借鉴项取舍（P0 节点产物契约；7 个开放问题） |
| [`reason-network-p2p-agent-messaging-research-20261207.md`](design/reason-network-p2p-agent-messaging-research-20261207.md) | Reason Network 调研（跨机 Agent 团队目录 + 端到端加密消息总线）——iroh 1.4 传输 / push·turn·pull 三档投递 / 15+ Agent 适配 / 名册签名准入；**与本仓对照：跨机寻址层本仓为空白**；含遥测限定与「main 领先 release 三周」评估口径；**2026-12-08 决策：只借设计、不立项**（§9）|
| [`reason-network-design-borrow-20261208.md`](design/reason-network-design-borrow-20261208.md) | Reason Network 可借鉴设计**落位**（只借设计、不立项）——D1 被动采集活动状态（复用 todo/title 底座，`reader.list_sessions` 加派生 doing）/ D2 投递层级分档（tier 由 `AgentStatus` 派生）/ D3 禁广播（工具契约层堵死）；逐条落位 + 触发条件 + 不做清单；已同步路线图阶段 3/6 与能力清单 A9/A11 |
| [`minimax-bunny-ai-butler-pattern-research-20261209.md`](design/minimax-bunny-ai-butler-pattern-research-20261209.md) | MiniMax Code「Bunny」调研（桌面端 AI 管家：一手来源为本机 `agent.md` 600+ 行行为契约 + `bunny.sqlite` 运行时表）——事项/任务/项目三层对象 + 调度闭环 7 步 + 2 轮自调查询/3 轮核验的硬约束；**深挖核对闭环**：核验对象是「用户会看到的东西」（内容级）而非「文件在不在」，不通过即退回原任务；**与本仓对照**：本仓 verified 机制是 SHA256 字节级完整性而非内容级正确性，且 agent 侧的 `complete_goal` 走 lite 弱闸绕开强闸，无「退回」路径、缺 done_when 与交付物角色二分（§4） |
| [`plug-in-contract-design.md`](design/plug-in-contract-design.md) | 插件契约 |
| [`truthfulness-common-rules-design.md`](design/truthfulness-common-rules-design.md) | 真实性通用规则 |
| [`phase3-dual-factory-design.md`](design/phase3-dual-factory-design.md) | 双工厂 |
| [`phase5-guardrails-design.md`](design/phase5-guardrails-design.md) | 护栏 |

### 2.7 项目进度与复盘

| 文档 | 内容 |
|---|---|
| [`project-progress-assessment-20261116.md`](design/project-progress-assessment-20261116.md) | **项目进度评估（复盘）**：四条工作线完成度 + 健康度实测 + 13 项遗留清单 + 处置建议（待批准）|
| [`merge-main-and-framework-v12-plan-20261116.md`](design/merge-main-and-framework-v12-plan-20261116.md) | **合并 main + 框架与理念 v1.2 方案（R-014）**：FF 合并可行性 + 架构变化盘点 + v1.2 十一节设计与验收判据（待批准）|
| [`framework-and-principles-v1.2.md`](design/framework-and-principles-v1.2.md) | **框架与理念 v1.2（现行）**：七理念检查栏回填 + 双轴总图 + **§4 MVP 三层能力集（C1–C28）** + W/R 完成度 + §6 变化总账；体量数字由 `check_framework_numbers.py` 钉住 |
| [`session-lifecycle-kernel-migration-20261116.md`](design/session-lifecycle-kernel-migration-20261116.md) | **会话生命周期下沉 kernel（方案，R-014 · 未实施）**：14 文件 / 5,774 行迁移，六批次 A–F + 回滚方式 + 验收判据；含 K1–K4 四道硬约束 |
| [`framework-and-principles-20261105.md`](design/framework-and-principles-20261105.md) | 框架与理念 v1.1（历史版，保留对照）——**已被 v1.2 取代** |

### 2.8 ADR

| 文档 | 决策 |
|---|---|
| [`adr/ADR-000-baseline-recount.md`](design/adr/ADR-000-baseline-recount.md) | 基线口径：每条 import 语句计 1 |
| [`adr/ADR-002-l1-adapter-policy.md`](design/adr/ADR-002-l1-adapter-policy.md) | L1 适配器策略 |
| [`adr/ADR-003-l3-l2-disposition.md`](design/adr/ADR-003-l3-l2-disposition.md) | L3→L2 处置（CapabilityRegistry 端口化） |

### 2.9 架构收敛与复审执行记录（2026-11-06 → 11-22 · 166 份）

**判据**：架构收敛四阶段（减法批次收口 → loop 统一 → L1 三前端一核心 → 隔离执行/L1/会话深 化四轮复审）的方案与执行记录。全部已实施并留痕；上行违规 0 由门禁持续钉住。主线入口：[`architecture-refactor-execution-roadmap-20261119.md`](design/architecture-refactor-execution-roadmap-20261119.md)。

> **份数口径（2026-12-04 实测）**：本节列出 **166 份**——其中 **132 份**仍在 `design/`，
> **34 份**已于 2026-12-04 归档（G2 的 r014 族 22 份 → `archive/2026-11/r014/`；
> G3 的减法批次族 12 份 → `archive/2026-11/`；批次 3 在 §2.1）。
> **归档条目仍保留在本节**（链接指向归档路径），确保无孤儿文档。

#### A. 主线与复审轮次

| 文档 | 内容 |
|---|---|
| [`architecture-refactor-execution-roadmap-20261119.md`](design/architecture-refactor-execution-roadmap-20261119.md) | **架构收敛执行路线图（主线）**：WP 批次与验收 |
| [`r014-architecture-convergence-overview-20261204.md`](design/r014-architecture-convergence-overview-20261204.md) | **R-014 架构收敛族总览（22 份归档入口）**：子问题→落点→状态映射表 + 族内重叠/先后关系 + 搬迁链接处理 |
| [`project-architecture-review-and-refactor-plan-20261118.md`](design/project-architecture-review-and-refactor-plan-20261118.md) | 架构评审与重构总计划 |
| [`architecture-review-20261120-round2-dispositions.md`](design/architecture-review-20261120-round2-dispositions.md) | 第二轮复审候选处置记录（#6 冻结裁决） |
| [`round4-c1-c2-c3-r014-20261121.md`](archive/2026-11/r014/round4-c1-c2-c3-r014-20261121.md) | 第四轮 C1-C3 方案+执行记录（事件翻译/窄 port/构造归一） |
| [`round4-c4-c8-r014-20261121.md`](archive/2026-11/r014/round4-c4-c8-r014-20261121.md) | 第四轮 C4-C8 方案+执行记录（写回契约/ensure_sink/session_keys 等） |
| [`review-144502-crosscheck-20261119.md`](design/review-144502-crosscheck-20261119.md) | 复审交叉核对 |
| [`sequence6-audit-20261119.md`](design/sequence6-audit-20261119.md) | sequence6 审计 |
| [`m13-workflow-registry-review-20261119.md`](design/m13-workflow-registry-review-20261119.md) | workflow registry 审查 |
| [`pending-approvals-20261119.md`](design/pending-approvals-20261119.md) | 待批准清单（旧出口删除批，时间门槛约束） |
| [`legacy-chat-api-compat-review-20261118.md`](design/legacy-chat-api-compat-review-20261118.md) | legacy chat 兼容面审查（先批审后批删） |

#### B. 隔离执行链（B2.2 → B2.5 + 深化）

| 文档 | 内容 |
|---|---|
| [`isolated-execution-b22-design-20261119.md`](design/isolated-execution-b22-design-20261119.md) | 隔离执行 B2 总设计（seam/通道/平台守卫） |
| [`isolated-executor-deepening-r014-20261120.md`](archive/2026-11/r014/isolated-executor-deepening-r014-20261120.md) | 隔离执行器深化（事件单源/编排下沉 IsolatedToolExecutor） |
| [`isolated-executor-entry-convergence-r014-20261120.md`](archive/2026-11/r014/isolated-executor-entry-convergence-r014-20261120.md) | 入口收敛（transient 复用 IsolationWorker） |
| [`admission-module-extraction-r014-20261120.md`](archive/2026-11/r014/admission-module-extraction-r014-20261120.md) | IsolationAdmission 深模块抽取（准入纯函数化） |
| [`b23-context-crossing-r014-20261120.md`](archive/2026-11/r014/b23-context-crossing-r014-20261120.md) | 上下文跨界 codec（ctx_v 白名单 + probe） |
| [`b24-production-wiring-r014-20261120.md`](archive/2026-11/r014/b24-production-wiring-r014-20261120.md) | 生产接线（per-call id / deadline/lease / E5 重注入） |
| [`b25-tool-pilot-r014-20261120.md`](archive/2026-11/r014/b25-tool-pilot-r014-20261120.md) | 真实工具试点 S5 + 准入 C1-C3 复核 |
| [`ctx-parent-validation-r014-20261120.md`](archive/2026-11/r014/ctx-parent-validation-r014-20261120.md) | 父侧 ctx 校验（validate_wire + 公开入口把关） |
| [`declared-capability-single-source-r014-20261120.md`](archive/2026-11/r014/declared-capability-single-source-r014-20261120.md) | E5 declared 单点解析（declared_capability） |
| [`channel-read-contract-r014-20261120.md`](archive/2026-11/r014/channel-read-contract-r014-20261120.md) | 通道读契约（ReadResult 三 kind + stderr_tail） |
| [`executor-host-seam-r014-20261120.md`](archive/2026-11/r014/executor-host-seam-r014-20261120.md) | _ExecHost 宿主适配器（4 能力面） |
| [`wp8-evolution-migration-checklist-20261120.md`](design/wp8-evolution-migration-checklist-20261120.md) | WP-8 evolution 迁移核对清单 |

#### C. L1 三前端一核心 + 会话生命周期

| 文档 | 内容 |
|---|---|
| [`l1-three-frontends-one-core-design-20261119.md`](design/l1-three-frontends-one-core-design-20261119.md) | L1 三前端一核心总设计（M 系列） |
| [`composition-root-convergence-20261119.md`](design/composition-root-convergence-20261119.md) | 组合根收敛（M12） |
| [`chat-send-turn-baseline-3a0-20261119.md`](design/chat-send-turn-baseline-3a0-20261119.md) | send_turn 基线（3a.0 冻结） |
| [`chat-send-turn-usecase-extraction-20261119.md`](design/chat-send-turn-usecase-extraction-20261119.md) | send_turn 用例抽取（3a.3） |
| [`session-deletion-lifecycle-r014-20261120.md`](archive/2026-11/r014/session-deletion-lifecycle-r014-20261120.md) | 删除生命周期归一（归档+投影失效单点） |
| [`session-shim-test-surface-r014-20261120.md`](archive/2026-11/r014/session-shim-test-surface-r014-20261120.md) | session 垫片测试面（kernel.session 直测） |
| [`router-service-seam-r014-20261120.md`](archive/2026-11/r014/router-service-seam-r014-20261120.md) | router 服务取用 seam（session_service_from） |
| [`available-actions-single-policy-r014-20261120.md`](archive/2026-11/r014/available-actions-single-policy-r014-20261120.md) | 可用动作矩阵单策略（含 goal lease 抑制） |

#### D. goal / RSI 深化

| 文档 | 内容 |
|---|---|
| [`gene-config-architecture-assessment-20261205.md`](design/gene-config-architecture-assessment-20261205.md) | “基础功能 + 基因配置”架构设想评估（可行性，不含实现）：方向成立但「所有过程都参数化」的全称命题不成立，须收窄为行为倾向；H1–H6 六条假设逐条判定 + 种系屏障划界 |
| [`gene-config-agent-architecture-design-20261205.md`](design/gene-config-agent-architecture-design-20261205.md) | 基础能力与规则基因配置架构（讨论稿；首批 Agent 行为与维护者评审） |
| [`gene-config-agent-architecture-discussion-20261205.md`](design/gene-config-agent-architecture-discussion-20261205.md) | 基因配置架构讨论记录（已确认、建议与待决事项） |
| [`gene-config-agent-architecture-review-20261205.md`](design/gene-config-agent-architecture-review-20261205.md) | 基础能力与规则基因架构 · 评审意见：对设计稿与讨论记录的独立评审（合理性判断 / 逐条核对 / 缺口清单 / 建议修订，非实施授权）；结论「方向合理可落地，但配置生成功能须降格为配置选择与组合已有能力」 |
| [`gene-config-implementation-plan-20261205.md`](design/gene-config-implementation-plan-20261205.md) | 基因配置架构 · 实施计划（供讨论，本轮不施工）：不另立波次编号，与 W0–W5 / 六阶段路线 / R1–R3 并行；主线「先收口、后放开」——补齐可观测、可裁决、可回滚的规则生命周期与授权闸 |
| [`gene-config-workflow-20261205.html`](design/gene-config-workflow-20261205.html) | 基因配置架构 · 规则生命周期工作流程图 · 2026-12-05（单文件 HTML，离线可开）：一条规则从文本走到被裁决的 S1–S8 主干 · 四道闸门（提案面 / 运行时隔离 / 验证 / 维护者评审）· 观测四层，对照仓内现状标注「已有 / 缺」（讨论稿 · 核验基线 4ae0fa0b）|
| [`gene-foundation-design-memory-20261205.md`](design/gene-foundation-design-memory-20261205.md) | 底层 gene 设计资料、代码关联、可行性及待决冲突的项目文档记忆（含第二轮代码级复核 §9） |
| [`gene-progress-reassessment-20261206.md`](design/gene-progress-reassessment-20261206.md) | Gene 进展增量复核：已提交与在途区分、实验边界、版本回滚和观测风险 |
| [`gene-system-design-discussion-20261205.md`](design/gene-system-design-discussion-20261205.md) | 基因系统设计讨论（不含实现）：把参数系统、配置系统、trace 与 RSI 能力整合升级为统一「基因系统」；含核心概念 / 四类资产归位 / 作用机制 / 能力边界 + §6 六个待明确问题 |
| [`gene-system-principles-20261205.md`](design/gene-system-principles-20261205.md) | 基因系统 · 核心原则与理念（用户已确认六条）：原则即最小单元 / trace 不是基因而是观测证据 / AGENTS.md 是基因组定义源（只登记现状）/ 变量全入且基因分两层 / 建中枢统一所有权威源 / W0–W5 关系后议 |
| [`gene-system-memory-20261205.md`](design/gene-system-memory-20261205.md) | 基因系统首轮文档记忆（原则/设计/六维评估/来源；第二轮代码级更正见上一行 §9） |
| [`gene-system-consolidated-20261206.md`](design/gene-system-consolidated-20261206.md) | **基因系统整理版基线**：六项裁决、六条原则、定义源/变异靶面、30 locus、冲突与待决的单一入口 |
| [`gene-system-architecture-design-20261206.md`](design/gene-system-architecture-design-20261206.md) | **基因系统架构设计**：Locus/GeneVersion/Genome/Expression 对象模型、分层组件、权威矩阵、流程、失败语义、D1–D10 与阶段表 |
| [`gene-d7-d8-executable-plan-20261206.md`](design/gene-d7-d8-executable-plan-20261206.md) | **D7 + D8 可执行修复计划**：审批三段分离（D7）与评测消费 genome（D8）的批次、文件、验收、回滚与接口字段级契约 |
| [`gene-a1-prime-reading-20261206.md`](design/gene-a1-prime-reading-20261206.md) | **A1' 最小实验读数**：researcher prompt 删自检条款；**已完成（go）**——基线 held-in 0.915 / held-out 0.840（0 错误），候选 0.965 / 0.860 双门全过并已激活；含 run-to-run 方差边界 |
| [`gene-locus-cut-20261205.md`](design/gene-locus-cut-20261205.md) | 基因位点切分（原则级）：AGENTS.md + rules.md 的只读实测 + 逻辑切分方案——口径修订为不按 bullet 切、每条原则 / R-规则本身即一个 locus |
| [`gene-locus-manifest-20261206.md`](design/gene-locus-manifest-20261206.md) | 30 个原则级 locus 的只读清单（ID/标题/行段/内容哈希/清单指纹；生成器 `scripts/dev/gene_locus_inventory.py`） |
| [`tier0-vs-30-loci-gap-20261210.md`](design/tier0-vs-30-loci-gap-20261210.md) | **Tier 0 与「30 项原则」缺口分析**（差距分析 + 补齐建议，不含实现）：两套身份体系无映射（G1）、30 个 stable 是标签不是闸（G2）、快照不含治理文本（G3）、漂移闸方向不对称（G4）；§4 给出 P0-1 映射表 / P0-2 真闸两条施工项 |
| [`tier0-locus-gate-20261213.md`](design/tier0-locus-gate-20261213.md) | **Tier 0 真闸施工方案**（P0-1 映射表 + P0-2 真闸）：新增 `locus_targets` 映射表（30 locus 全部有归属、无孤儿），提案入口与 validation_gate 两处按映射表拒绝「治理 locus 不是提案靶面」；判定读映射表而非 manifest 的 `tier` 标签（注入法双证） |
| [`locus-manifest-packaging-20261208.md`](design/locus-manifest-packaging-20261208.md) | **位点清单装包可达性修复**：清单搬入包内随 wheel 分发（修「装包后 RuleObserver 静默失效」）+ 装包布局回归钉 + 失败显式可诊断 |
| [`package-data-runtime-assets-20261208.md`](design/package-data-runtime-assets-20261208.md) | **随包运行期数据补齐**：swarm preset / held-in 评测集 / 模型目录的打包声明（修「装包后三类能力失效」）+ 声明覆盖回归钉 + held-out 隔离闸 |
| [`tui-stylesheet-packaging-20261209.md`](design/tui-stylesheet-packaging-20261209.md) | **TUI 样式表随包分发**：修「装包后 Textual 启动即崩（StylesheetError）」+ 打包声明通用断言（新增数据文件忘声明即红） |
| [`packaging-build-hygiene-20261209.md`](design/packaging-build-hygiene-20261209.md) | **构建产物卫生**：修「本地 wheel 混入已删除模块（幽灵条目）」+ 从 sdist 构建的构建入口 + 残留/幽灵检测 |
| [`publish-path-artifact-hygiene-20261216.md`](design/publish-path-artifact-hygiene-20261216.md) | **发布路径的产物卫生**：修「CI 发布仍走 `python -m build` ⇒ `dist/` 陈旧产物被 `twine upload dist/*` 一并发到 PyPI」⇒ CI 改走仓库构建入口 + 输出目录只含本次产物的复核 |
| [`gene-instruments-design-20261206.md`](design/gene-instruments-design-20261206.md) | **基因系统三件仪表设计**：locus 坐标系 / `rule_check` 观测绑定 / 归因 join 的契约与实测纠偏（trace 无 `tool_call`、迭代键为 `iteration`、真实工具名 `shell`/`edit`） |
| [`goal-coverage-unification-r014-20261120.md`](archive/2026-11/r014/goal-coverage-unification-r014-20261120.md) | 覆盖判定单源（all_criteria_covered/rows_for） |
| [`goal-completion-deep-operation-r014-20261120.md`](archive/2026-11/r014/goal-completion-deep-operation-r014-20261120.md) | 完成编排归一（CompletionContext 单参 + complete_goal） |
| [`goal-hook-runner-interface-r014-20261120.md`](archive/2026-11/r014/goal-hook-runner-interface-r014-20261120.md) | hook/runner 公开面 + from_snapshot |
| [`consumer-injection-port-r014-20261120.md`](archive/2026-11/r014/consumer-injection-port-r014-20261120.md) | 消费者注入口归一（删 run_cycle 第二 seam） |
| [`strong-candidates-g1-s1-r014-20261120.md`](archive/2026-11/r014/strong-candidates-g1-s1-r014-20261120.md) | G1 emit 显式 port + S1 归属校验深 helper |
| [`gateway-timeout-and-strict-history-design-20261118.md`](design/gateway-timeout-and-strict-history-design-20261118.md) | Gateway 超时与严格历史（E5 契约） |
| [`goal-gateway-session-lease-design-20261118.md`](design/goal-gateway-session-lease-design-20261118.md) | goal ↔ gateway 执行租约 |

#### E. loop 统一与执行引擎（2026-11-07 → 11-13）

| 文档 | 内容 |
|---|---|
| [`loop-unification-design-20261111.md`](design/loop-unification-design-20261111.md) | loop 统一总设计 |
| [`loop-engine-inventory-20261111.md`](design/loop-engine-inventory-20261111.md) | 双引擎盘点 |
| [`loop-engine-industry-survey-20261111.md`](design/loop-engine-industry-survey-20261111.md) | 引擎业界调研 |
| [`lobehub-agent-loop-survey-20261112.md`](design/lobehub-agent-loop-survey-20261112.md) | LobeHub agent loop 调研 |
| [`loop-final-design-20261112.md`](design/loop-final-design-20261112.md) | loop 终版设计 |
| [`step-protocol-migration-20261112.md`](design/step-protocol-migration-20261112.md) | step 协议迁移 |
| [`decider-crash-isolation-20261113.md`](design/decider-crash-isolation-20261113.md) | decider 崩溃隔离 |
| [`ctx-hash-id-design-20261112.md`](design/ctx-hash-id-design-20261112.md) | ctx 指纹（U6） |
| [`langgraph-implicit-dep-fix-20261113.md`](design/langgraph-implicit-dep-fix-20261113.md) | langgraph 隐式依赖修复 |
| [`unified-loop-adoption-20261107.md`](design/unified-loop-adoption-20261107.md) | 统一 loop 采纳（B3） |
| [`unified-loop-adoption-eval-20261107.md`](design/unified-loop-adoption-eval-20261107.md) | 采纳评估 |
| [`v2-live-llm-e2e-20261109.md`](design/v2-live-llm-e2e-20261109.md) | v2 真 LLM E2E |
| [`v3-path-convergence-decision-20261109.md`](design/v3-path-convergence-decision-20261109.md) | v3 路径收敛决策 |

#### F. 减法批次与阶段收口（2026-11-05 → 11-09）

| 文档 | 内容 |
|---|---|
| [`batch4-backtest-removal-design-20261105.md`](archive/2026-11/batch4-backtest-removal-design-20261105.md) | 批次 4（backtest 移除） |
| [`batch4d-kernel-noun-removal-20261106.md`](archive/2026-11/batch4d-kernel-noun-removal-20261106.md) | 批次 4d（kernel 名词清理） |
| [`batch5-data-domain-removal-design-20261105.md`](archive/2026-11/batch5-data-domain-removal-design-20261105.md) | 批次 5（数据域移除） |
| [`batch6-permission-hardening-20261107.md`](archive/2026-11/batch6-permission-hardening-20261107.md) | 批次 6（permission 加固） |
| [`batch7-capability-enable-20261107.md`](archive/2026-11/batch7-capability-enable-20261107.md) | 批次 7（capability enable + 技能归档） |
| [`batch9-b1-protocol-unification-20261107.md`](archive/2026-11/batch9-b1-protocol-unification-20261107.md) | 批次 9（B1 协议统一 + 重命名） |
| [`batch10-b2-deciders-20261107.md`](archive/2026-11/batch10-b2-deciders-20261107.md) | 批次 10（B2 deciders） |
| [`batch11-b3-skeleton-shadow-20261108.md`](archive/2026-11/batch11-b3-skeleton-shadow-20261108.md) | 批次 11（B3 skeleton shadow） |
| [`batch12-b3-stage2-subtraction-20261109.md`](archive/2026-11/batch12-b3-stage2-subtraction-20261109.md) | 批次 12（B3 stage2 减法） |
| [`batch13-appendix-same-class-audit-20261109.md`](archive/2026-11/batch13-appendix-same-class-audit-20261109.md) | 批次 13（同类审计） |
| [`batch13-b3-s3-mixin-dissolution-20261109.md`](archive/2026-11/batch13-b3-s3-mixin-dissolution-20261109.md) | 批次 13（B3-S3 mixin 解体） |
| [`b1-status-and-b2-plan-20261107.md`](design/b1-status-and-b2-plan-20261107.md) | B1 状态与 B2 计划 |
| [`goal-capability-merge-design-20261105.md`](design/goal-capability-merge-design-20261105.md) | goal capability 合并设计 |
| [`phase1-closure-report-20261107.md`](design/phase1-closure-report-20261107.md) | Phase 1 收口报告 |
| [`phase1-definition-of-done-20261107.md`](design/phase1-definition-of-done-20261107.md) | Phase 1 DoD |
| [`phase1-completion-verification-plan-20261109.md`](design/phase1-completion-verification-plan-20261109.md) | Phase 1 完成验证计划 |
| [`three-phase-roadmap-20261106.md`](design/three-phase-roadmap-20261106.md) | 三阶段路线图 |
| [`progress-and-plan-20261106.md`](design/progress-and-plan-20261106.md) | 进度与计划 |
| [`framework-review-20261106.md`](design/framework-review-20261106.md) | 框架评审（v1.1 后） |

#### G. 配置 / 结构治理与专项调研（2026-11-05 → 11-22）

| 文档 | 内容 |
|---|---|
| [`llm-config-dual-path-and-yaml-20261111.md`](design/llm-config-dual-path-and-yaml-20261111.md) | LLM 配置双路径 + YAML |
| [`llm-config-construction-convergence-20261116.md`](design/llm-config-construction-convergence-20261116.md) | LLM 配置构造收敛 |
| [`llm-config-audit-c4-defaults-20261207.md`](design/llm-config-audit-c4-defaults-20261207.md) | **C4 审计默认值修正**：报告的「实际生效默认值」改为跟 LLMConfig 真值（timeout 60.0 / max_retries 3），与「修复写入值」（300 / 2）在文案里分开表述 |
| [`cli-an-prefix-20261111.md`](design/cli-an-prefix-20261111.md) | CLI `an` 前缀决策 |
| [`settings-declaration-hygiene-20261111.md`](design/settings-declaration-hygiene-20261111.md) | settings 声明卫生 |
| [`legacy-env-audit-command-20261110.md`](design/legacy-env-audit-command-20261110.md) | legacy 环境变量审计命令（E-2） |
| [`param-naming-unification-20261109.md`](design/param-naming-unification-20261109.md) | 参数命名统一 |
| [`data-dir-unification-20261109.md`](design/data-dir-unification-20261109.md) | 数据目录统一 |
| [`test-suite-health-and-speedup-20261109.md`](design/test-suite-health-and-speedup-20261109.md) | 测试套件健康与提速 |
| [`workflow-sqlite-lock-fix-20261114.md`](design/workflow-sqlite-lock-fix-20261114.md) | workflow SQLite 锁修复 |
| [`u6-2-terminal-cleanup-design-20261114.md`](design/u6-2-terminal-cleanup-design-20261114.md) | U6.2 终端清理 |
| [`prepare-algo-kernel-extract-20261114.md`](design/prepare-algo-kernel-extract-20261114.md) | algo kernel 抽取准备 |
| [`agent-dir-structuring-plan-20261117.md`](design/agent-dir-structuring-plan-20261117.md) | agent 目录结构规划 |
| [`agents-md-loader-upgrade-20261205.md`](design/agents-md-loader-upgrade-20261205.md) | AGENTS.md 加载升级设计（阶段 1：最小闭环）：让 agentnodes 自己载入同一份 AGENTS.md 并进入 system prompt（默认关闭、带路径与 sha256 可核对）；ContextBuilder 注入 + SessionController 早退补齐，目录树自动发现留阶段 2 |
| [`builtin-tools-flatten-placement-survey-20261117.md`](design/builtin-tools-flatten-placement-survey-20261117.md) | builtin_tools 平铺选址调查 |
| [`absolute-imports-migration-20261117.md`](design/absolute-imports-migration-20261117.md) | 绝对 import 迁移 |
| [`arch-diagram-l3-clusters-v2-20261117.md`](design/arch-diagram-l3-clusters-v2-20261117.md) | L3 聚合架构图 v2 |
| [`mvp-tier-revision-20261117.md`](design/mvp-tier-revision-20261117.md) | MVP 归层修订 |
| [`service-coverage-plan-20261117.md`](design/service-coverage-plan-20261117.md) | SessionService 覆盖计划 |
| [`foundation-structure-review-20261117.md`](design/foundation-structure-review-20261117.md) | foundation 结构评审 |
| [`kernel-module-splitting-design-20261118.md`](design/kernel-module-splitting-design-20261118.md) | kernel 模块拆分评估（K5：validation_gate 不拆） |
| [`logging-unified-hub-design-20261117.md`](design/logging-unified-hub-design-20261117.md) | 日志统一 hub |
| [`asset-value-review-20261111.md`](design/asset-value-review-20261111.md) | 资产价值评审 |
| [`layer-attribution-review-20261105.md`](design/layer-attribution-review-20261105.md) | 层归属评审 |
| [`architecture-consistency-scan-20261105.md`](design/architecture-consistency-scan-20261105.md) | 架构一致性扫描 |
| [`code-quality-audit-20261204.md`](design/code-quality-audit-20261204.md) | 代码质量全面扫描报告：474 个 Python 文件 / 77,812 有效行 / 3,695 函数的只读扫描（ruff + 自写 AST 扫描器，未改源码）；P0 0 项、P1 5 项（门禁缺 ruff、shell 提权 glob 可绕过、chat.py 约 300 行死代码、AgentLoop 44 参数等）、P2 5 项 |
| [`code-reuse-and-class-refactoring-survey-20261209.md`](design/code-reuse-and-class-refactoring-survey-20261209.md) | **代码复用与 class 化梳理**（现状测绘 + 改造判据，基线 commit `6a4b8718` 干净树、AST 探针实测）：官方口径 **480 文件 / 107,565 行 / 3,978 函数** —— 真重复只有 3 类（时间戳 helper 10 处但分 3 种语义 / SQLite store 生命周期 4 处 / LLM 配置读取 2 处）；class 化真收益在 Step 族 `bind_agent_loop` 样板（8 份，6 份已继承 `StepHandler`）与 `edit_backups.py`（0 类、20 函数共享 `workspace` 首参）；**明确不做**：router 层、分派表 handler、B/C 类时间戳合并。复现工具 [`scripts/dev/reuse_probe.py`](../scripts/dev/reuse_probe.py) |
| [`step-bind-agent-loop-base-class-20261209.md`](design/step-bind-agent-loop-base-class-20261209.md) | **Step 族 `bind_agent_loop` 样板收敛**（实施设计 + 实测回填）：8 处逐字相同的绑定样板收进 `kernel/agent/_core_types.py::AgentLoopBound` mixin（**8 → 1**，运行时行为不变）；6 个执行型经 `StepHandler` 间接继承、2 个判定型直接继承 mixin；新增 `tests/test_step_bind_agent_loop.py`（31 用例，AST 锁死样板唯一性）；实测 9,916 passed / 2 failed（既存漂移，已隔离归因） |
| [`code-factory-registry-reuse-20261210.md`](design/code-factory-registry-reuse-20261210.md) | **代码工厂 / 注册表维度复用梳理**（现状测绘 + 判据，基线 commit `6b384931` 干净树、AST 探针实测）：工厂/注册表类 **20** 个、module 级 `register_*` **41** 个、字符串派发链 14 条（映射表**零重复**）；通用基类 `Registry[T]` **生产消费者 0**（12 个手搓注册表要的**不是同一件事** ⇒ 不迁移）；本批实施 **3 项真重复**：`read_json_dict`（llm.json 读取 3 → 1，顺带**修复** `llm_config_check` 缺 `isinstance` 判定的 `AttributeError`）、`KeyedLockMap`（锁映射 2 → 1，L4 公共件）、`Registry.restricted()` 保留子类类型 |
| [`design-pattern-reuse-survey-20261210.md`](design/design-pattern-reuse-survey-20261210.md) | **设计模式维度复用梳理**（第四维度，基线 commit `6b384931` 干净 worktree、AST + **逐字实现体哈希**比对）：策略/观察者/空对象**已用对**（观察者两套并存是「进程内扇出」vs「持久化+回放」⇒ 不合并）；本批实施 **2 项逐字真重复**：provider 层 DSML 过滤器 6 方法**逐字相同** → 抽**模板方法**基类 `DsmlFilteringAdapter`（既有 `test_provider_dsml.py` 未改一行即绿）、`UserDB.user_count` 转调 `count_users` |
| [`python-idiom-survey-20261210.md`](design/python-idiom-survey-20261210.md) | **Python 惯用法维度调研**（第五维度，基线 commit `6b384931`、AST 实测 + 运行时复现）：结构化类型**已是主流**（Protocol **32** vs ABC **4** · dataclass **90** · PEP 604 **1751**）⇒ 不需再引入新模式；真正缺口是**异常层级不完整**——`ConfigError` 曾**被定义两份**（同名不同类，两处 except 捕获集合互不相交）、**9 个异常类游离在家族外** ⇒ 本轮全部收口（6 个真错误并入 `StrategyResearchError`、3 个控制流信号改走 `BaseException`，并加 `tests/test_exception_hierarchy_contract.py` 回归锁）；`match`/`singledispatch`/`cached_property` 实测**收益不足**（§4 附理由） |
| [`broad-except-contract-plan-20261210.md`](design/broad-except-contract-plan-20261210.md) | **宽泛 `except Exception` 显式契约化计划**（目标二，**方案不改代码**；基线 HEAD `2efd6978` AST 实测）：`except Exception` **558** 处 / 163 文件，未标注 **176** 处（log 54 · pass 49 · other 35 · return_default 28 · raise_wrap 10）；裸重抛 **16** 处（其中 **7** 处 log+raise 重复记录候选）；`raise` 缺 `from` **7** 处（`routers/goal.py` ×5 · `routers/workflow.py` ×2）；`except BaseException` 仅 **1** 处（sync_bridge，勿动）；未标注最集中 `interfaces/cli/tui/app.py` **34 处（19%）**；`ruff --select BLE001` 实测 **132** 处（与 176 差 44：ruff 不报「捕获后立即重抛」）；手法 4（BaseException 信号对齐）已由 `05353d73` 完成 ⇒ 只剩验收；门禁受 `test_no_looser_complexity_anchor_is_wired_into_gates` 红线约束 |
| [`code-logic-architecture-review-20261213.md`](design/code-logic-architecture-review-20261213.md) | **代码逻辑与架构审查**（只读调研 + 实施设计；基线 HEAD `30ac64c5`；只读 AST 探针 + 14 个切片审查 + 主会话逐条复核）：2 条 P0（子 agent 绕过权限链、grep 读凭据）+ 约 35 条 P1（长会话历史取最旧 100 条、已吊销 token 可换新、失败被记成 completed、TUI 多轮零历史等）+ 五个跨切片架构主题；附六阶段实施计划与 7 项待裁决 |
| [`timestamp-helper-consolidation-20261209.md`](design/timestamp-helper-consolidation-20261209.md) | **A 类时间戳 helper 收敛到 `now_iso`**（实施设计 + 实测回填）：5 份 tz-aware ISO 实现收进公共件 `foundation/storage/sqlite.py::now_iso`（**5 → 1**，输出格式逐字节不变）；B 类 4 处（秒级 + `Z`，事件 schema 约束）与 C 类 1 处（naive，逐字节兼容不变量）**零改动**；`kernel/session/{models,store}.py` 保留 `_utc_now_iso` 委托（迁移契约钉死名字与 `__module__`）；新增 `tests/test_timestamp_helper_consolidation.py`（17 用例，AST 锁死实现唯一性）；顺带修 `data_store.py` 的 pandas 顶层导入（仅类型注解用），4 模块导入链不再拖 pandas（`model_catalog` 0.410s→0.311s）；实测 9,933 passed / 2 failed（既存漂移，已隔离归因） |
| [`industry-survey-knowledge-base-20261106.md`](design/industry-survey-knowledge-base-20261106.md) | 业界调研知识库 |
| [`ui-ua-reuse-assessment-20261122.md`](design/ui-ua-reuse-assessment-20261122.md) | U-A 复用评估（UI 轨道） |
| [`ui-ua-frontend-execution-plan-20261122.md`](design/ui-ua-frontend-execution-plan-20261122.md) | U-A 前端实现分步计划（会话 MVP → 完整前端 + 验收清单） |
| [`ux-side-panel-industry-survey-20261123.md`](design/ux-side-panel-industry-survey-20261123.md) | 侧边栏三栏设计业界调研（rail/会话栏/右面板 10 模式 + 映射建议） |
| [`p1-4-trace-field-mapping-20261123.md`](design/p1-4-trace-field-mapping-20261123.md) | P1-4 Trace 字段映射（示意字段→现有/可推导/缺失 + 脱敏/错误矩阵） |
| [`p2-2-rsi-readonly-contract-20261123.md`](design/p2-2-rsi-readonly-contract-20261123.md) | P2-2 RSI 只读契约骨架（引擎真/UI 契约零，无端点不建 UI） |
| [`p1-1-token-migration-plan-20261123.md`](design/p1-1-token-migration-plan-20261123.md) | P1-1 令牌迁移方案（示意29↔现网令牌映射/消费通道93:1/五批结构/设计内部12项未裁决策） |
| [`rename-entry-consolidation-20261123.md`](design/rename-entry-consolidation-20261123.md) | 重命名入口合并方案（顶栏/侧栏两实现合一，单一 TopBar 编辑 + 侧栏 hover 触发切换） |
| [`remove-session-tabs-20261123.md`](design/remove-session-tabs-20261123.md) | 移除顶栏 SessionTabs 方案（未采纳，保留作反方论证记录） |
| [`auto-title-and-remove-tab-plus-20261123.md`](design/auto-title-and-remove-tab-plus-20261123.md) | B+A 方案：首次发送自动标题（接回已有 auto_title_session + SSE patch）+ 删 tab 加号 |
| [`trace-panel-and-dag-hide-20261123.md`](design/trace-panel-and-dag-hide-20261123.md) | Trace 独立入口+权限（403 已存在）+ DAG 前端5入口撤销/API24路由保留方案（R-014 待批准） |
| [`sidebar-navigation-redesign-20261123.md`](design/sidebar-navigation-redesign-20261123.md) | 导航侧边框调整方案+实施——DAG 5入口撤销(路由/API保留)、Trace 独立入口(调研 ZCode/OpenClaw/OpenCode/Codex/Claude)、Agents 等 P1-P3 候选 |
| [`nav-rail-collapse-tooltip-20261123.md`](design/nav-rail-collapse-tooltip-20261123.md) | 图标栏两态折叠 + 统一 Tooltip 方案（R-014 待批准/零代码）——衔接侧栏改造，纯前端，键盘可达 |
| [`e2e-complete-build-and-repair-20261123.md`](design/e2e-complete-build-and-repair-20261123.md) | 完整 E2E 构建与问题修复方案（R-014 待批准/零代码）——E0 信任修复/E1 四 skip 转真断言/E2 路由 smoke/E3 业务流/E4 稳定性，14 路由覆盖差集与 6 孤儿基线清单 |
| [`model-picker-key-gating-20261124.md`](design/model-picker-key-gating-20261124.md) | Chat 模型下拉按密钥状态置灰方案（R-014 已批准）——key_configured=false 的模型 disabled+标注「未配置密钥」，修清除密钥后仍可选中导致发送失败；数据后端已给、仅改展示层 |
| [`context-usage-agent-survey-20261124.md`](design/context-usage-agent-survey-20261124.md) | 各 agent 上下文用量实现调研（零代码）——结论：生产 chat 无任何 token 事件下发(翻译层丢弃)、DAG/swarm 后端根本没算；9 条路径口径对照 + 17 项缺口清单 + 9 条后端修复建议(P0-a 事件透传等)+ 4 个待决策点 |
| [`composer-layout-industry-benchmark-20261124.md`](design/composer-layout-industry-benchmark-20261124.md) | 输入框布局对标调研（零代码）——ZCode 一手 bundle 源码直证：大圆角容器包住编辑器+工具条、左+更多/模式/后台、右用量/模型+推理档位/语音/圆形品牌蓝发送、排队消息编辑条、用量7段弹层、无常驻Markdown按钮；MimoCode/WorkBuddy 无公开布局资料(仅确认产品身份)；含 5 项建议(A 框内工具条/B 圆形发送按钮/C 分段用量依赖后端/D 编辑态/E 语音) |
| [`composer-layout-abcd-20261124.md`](design/composer-layout-abcd-20261124.md) | 输入框布局对标改造方案——A 状态行并入输入框容器(rounded-2xl 大卡片)、B 圆形品牌色发送按钮（用户已批准实施）；C 7段分段用量、D 排队消息编辑态待后端契约调研后细化 |
| [`composer-cd-subplan-20261124.md`](design/composer-cd-subplan-20261124.md) | C/D 子方案（待确认零代码）——C 分两步(C-1 实测值透传低风险/C-2 7段定义缺2段概念需决策)；D 分两步(D-1 Mailbox replace_pending/remove_pending+gateway封装+数据一致性/D-2 端点+事件+编辑条UI)；含4个决策点与建议顺序(C-1→D→C-2) |
| [`context-breakdown-ring-r014-20261124.md`](archive/2026-11/r014/context-breakdown-ring-r014-20261124.md) | 7段分段用量+圆环呈现 R-014 方案（待批准零代码）——现状:实测总量未通(C-1代码改但实机无效)、7段无数据源(2段概念缺失)；H0 C-1排障(5层排查顺序+3根因假设)→H1 定义7段数据(需决策5段/7段)→H2 圆环UI(SVG分段着色+hover弹层明细)；含验收与2个决策点 |
| [`color-audit-20261124.md`](design/color-audit-20261124.md) | 前端配色审查（手动操作+WCAG 量化，零代码）——暗色基本健康(7项边缘)、亮色系统性弱(53项低对比)；根因 emerald/violet/rose 语义色 60+ 处硬编码未令牌化；建议 B-3 语义令牌化 |
| [`semantic-color-unification-20261124.md`](design/semantic-color-unification-20261124.md) | 语义色统一方案（R-014 待批准/零代码）——令牌已存在(success/danger/warning/viz)仅缺 Tailwind 映射+60+处组件接线；C1补令牌映射/C2高频替换/C3全量清扫+门禁/C4验收；目标单点可调、亮色低对比53→≤10 |
| [`composer-toolbar-evaluation-20261124.md`](design/composer-toolbar-evaluation-20261124.md) | 输入框工具行评估（零代码）——6 类控件均真接后端契约；实测 4 个问题：Plan/Build 持久化失效(__srModeSession 零调用)、角色下拉混裸id+编排助手+顺序不稳、列表/引用行中插错、格式化无快捷键；业界对照：8 图标常驻过密(375 下 4 行)宜改选中浮出 |
| [`composer-toolbar-p0p1-fix-20261124.md`](design/composer-toolbar-p0p1-fix-20261124.md) | 输入框工具行 P0→P1 修复方案（R-014 待批准/零代码）——F0 mode 持久化(store 自持 sessionId 删 window 钩子)/F1 personas 过滤(11 项固定序,排除内部角色+编排助手)/F2 applyMarkdown 行首多行语义/F3 删 8 图标+补 Cmd+B/I/E 快捷键；含去图标的能力取舍说明；375 宽 4 行→2 行 |

#### H. 骨架重构主线：六阶段路线 · 阶段 1 收官 · 阶段 2 排期 · 覆盖率补测（2026-12-01 → 12-04）

> **这一组是当前主线的权威入口**。从「长期路线」到「阶段 1 已完成什么」到「阶段 2 下一步做什么」
> 到「覆盖率的现状与补测安排」，四份文档构成一条可读的链条。

| 文档 | 内容 |
|---|---|
| [`agent-spine-roadmap-20261202.md`](design/agent-spine-roadmap-20261202.md) | **长期路线六阶段**（顺序骨架）——阶段 1「最朴素的 Agent 做对」→ 阶段 2「骨架瘦身：边界外移」→ 工具面 → 上下文记忆 → harness 账本 → 规模化；每阶段带**可判定**的退出条件 |
| [`agent-design-arch-not-prompt-research-20261202.md`](design/agent-design-arch-not-prompt-research-20261202.md) | 调研《别把该做架构的事，写进 Prompt》并与本仓逐条对照（loop 是骨架 / 上下文是注意力 / 工具面是接口）——六阶段路线的外部依据 |
| [`agent-stage1-bare-loop-plan-20261202.md`](design/agent-stage1-bare-loop-plan-20261202.md) | 阶段 1 实施计划：语义契约 + bare 形态 + 参照实现 + 差分测试 + 不变量门禁（**已收官**） |
| [`agent-stage1-b1-bare-plan-20261202.md`](design/agent-stage1-b1-bare-plan-20261202.md) | B1 bare 形态方案终版（注册表第 5 个 strategy + `LoopSpec.minimal` 旁路位，非新引擎非产品入口） |
| [`bare-live-completeness-matrix-20261203.md`](design/bare-live-completeness-matrix-20261203.md) | bare 真机完整性矩阵（22 场景全 PASS）——阶段 1 退出条件的最后一环 |
| [`agent-loop-intrusion-map-20261203.md`](design/agent-loop-intrusion-map-20261203.md) | **侵入点清单**：loop 体内「环境 / 拐杖 / 已有归属」逐条判定（S1–S10）+ 阶段 2 的 P0–P4 排期 |
| [`agent-stage2-execution-plan-20261204.md`](design/agent-stage2-execution-plan-20261204.md) | **阶段 2 执行计划（第一批「减法与收口」）**：对侵入点清单的源码级复核（5 处修正）+ 批 0–4 的改动清单 / 断言锚 / 验证清单 / 与并行会话的互斥窗口 |
| [`agent-stage3-tool-surface-plan-20261204.md`](design/agent-stage3-tool-surface-plan-20261204.md) | **阶段 3 执行计划（工具面：检索 + 按需装载）**：基线实测（21 工具 / 每请求 2,449 tokens）+ 三种形态的 token 对照（阶段装载 40–60% / 工具卡+检索 28%）+ 用现成 eval 通道量「成功率不下降」 |
| [`agent-next-round-plan-20261204.md`](design/agent-next-round-plan-20261204.md) | **全项目梳理与下一轮规划**：旧计划族 × 现状逐条对照（收官/在途/未启动/被取代）+ 需进一步分析清单（阶段 4-6 无计划、参数共现分析、shell 绕过集、减法批次证据）+ **优化/复用/删除三线**（删除候选逐个经核验：7 个零入边模块只有 1 个是真候选）+ 每步可执行细节 |
| [`docs-governance-plan-20261204.md`](design/docs-governance-plan-20261204.md) | **文档治理方案**（只规划）：各目录实测份数与 INDEX 自述的差异 + 可合并（r014 同轮族 22 份）/ 可归档（批次编号族 13 份）/ 已逐份反证**不能动**的三类 + G1–G5 执行批次 |
| [`docs-consolidation-plan-20261204.md`](design/docs-consolidation-plan-20261204.md) | **归并与架构文件夹方案**（只规划）：实测 design md **精确重复 0 组** ⇒ 不是去重而是**缺族级入口**；7 个散落族（m3 / composer / p5-1 / phase1 / framework / unified / tui）逐族核验（p5-1 族按 git 提交判定，与文档自述相反）+ 3 份可归档（逐份确认取代关系且已跟踪）+ 根级 20 份散落处置 + **架构文件夹三方案**（推荐全量迁入 `docs/architecture/`，须改 **5 脚本 + 1 测试**路径常量，其中 **2 脚本 + 1 测试在 CI 链路上**，另有 3 调试脚本 + 4 处注释同步）+ G6–G9 执行批次 + 4 个未决裁决点 |
| [`agent-next-round-plan-20261204.html`](design/agent-next-round-plan-20261204.html) | 上一条的可视化版（单文件 HTML，离线可开）：计划族 × 现状对照 · 下一轮 7 步流程轨 · 优化/复用/删除三线 · 文档治理概览 |
| [`tool-surface-baseline-20261204.md`](design/tool-surface-baseline-20261204.md) | 工具面基线快照（数字）：21 工具 / 2,449 tokens 每请求 · 最贵工具榜 · 三形态对照 · tier-1 裁剪面现状（未配 harness 时不裁剪） |
| [`project-structure-map-20261202.md`](design/project-structure-map-20261202.md) | 项目结构测绘（两套口径先说清：官方层归属按 `layer_matrix`） |
| [`current-data-flow-20261202.md`](design/current-data-flow-20261202.md) | 现状数据流图（主干 + loop 内部 + 事实源与投影） |
| [`preexisting-issues-fix-20261202.md`](design/preexisting-issues-fix-20261202.md) | 既有问题修复 E1–E11（前端 fixture 对齐、settings 声明缺口等） |
| [`test-coverage-audit-and-plan-20261203.md`](design/test-coverage-audit-and-plan-20261203.md) | 覆盖率审计与补测规划（八档现状 + 低覆盖清单 + 命名盲区） |
| [`test-round2-execution-plan-20261204.md`](design/test-round2-execution-plan-20261204.md) | 补测第二轮执行计划（P0-A 墙钟抗噪 → P1 五项）——与阶段 2 计划**共享文件范围**，两边须对齐 |
| [`test-suite-analysis-20261204.md`](design/test-suite-analysis-20261204.md) | **全量测试套件分析与优化**（阶段 3 批 2）：套件画像 + 三轴归类 + 四类慢根因 + 4 处热点修复（−35s 串行）+ **分片成本模型重建**（599/599 全覆盖，CI 均衡度 max/mean 1.35 → 1.00） |
| [`global-review-20261205.md`](design/global-review-20261205.md) | 全局梳理与重规划：全局状态梳理 + 测试侧重排规划（与三轮路线 / 测试套件分析对齐，避免重复施工）；两个硬信号——m3c 已知缺陷未标 xfail 致全量偶红、阶段 4 批 C 召回过滤链与 shell 绕过测试集待补 |
| [`integration-plan-20261205.md`](design/integration-plan-20261205.md) | 重构规划整合（规划，不施工）：把外部勘察的 15 项问题按 W0–W5 波次落到既有规划空隙（护栏复位 → 边界收口 → … → 六阶段路线收口），前置在途收口 |

#### I. 能力补齐 / 会话分叉 / UI 批次（2026-11-23 → 11-30）

| 文档 | 内容 |
|---|---|
| [`agent-capability-gap-closure-plan-20261129.md`](design/agent-capability-gap-closure-plan-20261129.md) | **功能补齐计划（复审版）**——A0–A11 批次总览 + F1–F8 复审发现（会话分叉的边界语义 / 动作覆盖 / 重试参数 / 草稿 / 并发原子性） |
| [`agent-capability-gap-closure-plan-20261128.md`](design/agent-capability-gap-closure-plan-20261128.md) | 上一版补齐计划（已被 11-29 复审版取代，保留对照） |
| [`m2-baseline-findings-20261130.md`](design/m2-baseline-findings-20261130.md) | M2 基线取证：A2 身份/权限/隔离 + A3 任务生命周期/队列/SSE/Plan |
| [`m2-industry-practices-20261130.md`](design/m2-industry-practices-20261130.md) | M2 业界对标：权限/隔离/队列/恢复/取消（一手来源） |
| [`m2a-quickfix-plan-20261130.md`](design/m2a-quickfix-plan-20261130.md) | M2-A 快修包实施方案（D1–D5 已裁决） |
| [`m2-closure-review-20261201.md`](design/m2-closure-review-20261201.md) | M2 收口复核 |
| [`m2b-cancel-plan-20261201.md`](design/m2b-cancel-plan-20261201.md) / [`m2c-persistence-plan-20261201.md`](design/m2c-persistence-plan-20261201.md) / [`m2d-token-plan-20261201.md`](design/m2d-token-plan-20261201.md) | M2 B/C/D 三批：取消语义 / 持久化 / token |
| [`m3-baseline-findings-20261201.md`](design/m3-baseline-findings-20261201.md) | M3 基线取证 |
| [`m3a-tools-plan-20261201.md`](design/m3a-tools-plan-20261201.md) / [`m3b-file-edit-plan-20261201.md`](design/m3b-file-edit-plan-20261201.md) | M3 A/B：编码工具补全 / file_edit 接线 |
| [`m3c-restore-plan-20261201.md`](design/m3c-restore-plan-20261201.md) / [`m3c-m3d-completion-plan-20261201.md`](design/m3c-m3d-completion-plan-20261201.md) | M3-C 回退 / M3-C+M3-D 收口（含 **D3 的 catalog 源优先级阻塞裁决**） |
| [`m3d-image-input-plan-20261201.md`](design/m3d-image-input-plan-20261201.md) / [`m3d-wiring-plan-20261201.md`](design/m3d-wiring-plan-20261201.md) / [`m3d-d3-acceptance-plan-20261202.md`](design/m3d-d3-acceptance-plan-20261202.md) | M3-D 图片链路：准入设计 / 接线 / D3 端到端验收 |
| [`a0-fork-baseline-findings-20261129.md`](design/a0-fork-baseline-findings-20261129.md) | A0 取证：会话分叉基线（只读） |
| [`fork-atomicity-discussion-20261129.md`](design/fork-atomicity-discussion-20261129.md) / [`fork-atomicity-plan-b-20261129.md`](design/fork-atomicity-plan-b-20261129.md) | 分叉原子性：讨论稿 / 方案 B 实施（已裁决） |
| [`session-fork-turn-navigation-plan-20261128.md`](design/session-fork-turn-navigation-plan-20261128.md) | 会话分叉与回合导航实施规划（**B1–B3 已实施**） |
| [`p0-bugfix-batch-20261127.md`](archive/2026-11/p0-bugfix-batch-20261127.md) | P0 缺陷修复批次（后端 · 只修已取证的真缺陷） |
| [`ruff-backlog-cleanup-20261128.md`](design/ruff-backlog-cleanup-20261128.md) | ruff 存量清理批次（I001 / F401 / F841；C901 明确不修） |
| [`frontend-p0-low-cost-high-value-20261127.md`](design/frontend-p0-low-cost-high-value-20261127.md) / [`frontend-ui-optimization-proposal-20261127.md`](design/frontend-ui-optimization-proposal-20261127.md) | 前端 P0 底层优化（已批准实施）/ 页面优化美化讨论稿 |
| [`composer-zcode-inspired-plan-20261125.md`](design/composer-zcode-inspired-plan-20261125.md) | 输入框分阶段改造（借鉴 ZCode · 已实施） |
| [`context-usage-unify-plan-20261125.md`](design/context-usage-unify-plan-20261125.md) | 上下文用量统一数据源（已实施并真机验证） |
| [`sse-reconnect-reliability-20261124.md`](design/sse-reconnect-reliability-20261124.md) | SSE 重连与恢复修复（**待验收**） |
| [`frontend-test-findings-20261125.md`](design/frontend-test-findings-20261125.md) | 前端页面完整测试记录（真机 GUI + 截图留证） |
| [`account-settings-merge-20261123.md`](design/account-settings-merge-20261123.md) | 用户管理与设置合并方案（待批准 / 零代码） |
| [`frontend-dev-launcher-20261123.md`](design/frontend-dev-launcher-20261123.md) | Python 管理前端热更新启动方案 |


---

## 3. prompt-genome/ — 提示词基因组研究专题（20 份）

**判据**：单一研究线（2026-11-17 起：业界调研 → 概念框架 → 规则基因组设计 → GRL 规则语言）的专属归档文件夹，**自带索引**——这是三层结构（guides/design/archive）之外的专题例外，入口统一走：

| 文档 | 内容 |
|---|---|
| [`prompt-genome/INDEX.md`](prompt-genome/INDEX.md) | **专题入口**：文档地图 + 阅读路径 + 决策队列（★ 六项）+ GRL↔设计 schema 接口表 |
| [`prompt-genome/提示词基因框架-业界先例调研-20261117.md`](prompt-genome/提示词基因框架-业界先例调研-20261117.md) | 业界先例地图（45 项先例 / 空白地图 / 框架草案） |
| [`prompt-genome/CL4R1T4S-项目评估-20261117.md`](prompt-genome/CL4R1T4S-项目评估-20261117.md) | 语料评估（判决：值得读 / 不值得整仓吃进管道） |
| [`prompt-genome/提示词与基因组-概念对映研究-20261117.md`](prompt-genome/提示词与基因组-概念对映研究-20261117.md) | 概念对映（R1–R6 / 18 概念判定 / 失效边界） |
| [`prompt-genome/rule-genome-design-20261117.md`](prompt-genome/rule-genome-design-20261117.md) | 规则基因组设计 v2（trace 绑定版 + §10 未决 22 项） |
| [`prompt-genome/rule-genome-synthesis-20261118.md`](prompt-genome/rule-genome-synthesis-20261118.md) | 汇总锚点（六轮收敛 + 拍板要点 + 下一步） |
| [`prompt-genome/GRL-基因规约语-20261118.md`](prompt-genome/GRL-基因规约语-20261118.md) | GRL 等位层规则语言（并行会话，5526 条款闭环自证） |
| [`prompt-genome/规则基因组体系 · 概念示意图 · 20261117.html`](prompt-genome/规则基因组体系 · 概念示意图 · 20261117.html) | ID 脊柱全链图（含未决热点标注） |

> GRL 工具包 zip 为未入库工作快照，不列目。

---

## 4. archive/ — 历史施工记录（304 份）

**判据**：已完成批次的执行记录、被取代的设计、一次性调研。**不维护，仅备查**——
里面的数字与路径反映的是当时状态，不要按它操作。

```
archive/
├── 2026-08/   早期（session / study 技术债）
├── 2026-09/   调研与评估
├── 2026-10/   stage-* 施工、C1/B/R 系列、架构再评估
├── 2026-11/   拆分批次、W 系列、graphify 评审、减法批次族
│   └── r014/  R-014 架构收敛族 22 份（2026-11-20/21/24）
└── undated/   无日期标记的设计稿
```

按主题找：

| 主题 | 位置 |
|---|---|
| `stage-*` 施工记录（B1-B5 / C1 / R1-R6 / D1 / E1-E2 / F1-F4） | `archive/2026-10/` |
| `p*-*` 分阶段设计（P0-P5） | `archive/undated/` 与 `archive/2026-11/` |
| `w*-*` 周批次（W0-W12） | `archive/2026-11/` |
| 调研报告（industry / deepseek / vibe-trading / openclaw） | `archive/undated/` 与 `archive/2026-10/` |
| 过去的架构图（v6-v8 各版 svg/html） | `docs/` 根目录（保留原文件名） |
| 业务侧设计（study / goal / alpha_zoo / backtest） | `archive/2026-11/` |
| 早期设计稿（2026-08 自 `.opencode/plans/` 迁入：framework-philosophy / phase1-workflow-enhancement / study-detailpage-optimization） | `archive/undated/` |
| 减法批次族（batch3–batch13 + p0-bugfix-batch，13 份） | `archive/2026-11/` |
| R-014 架构收敛族（22 份，2026-11-20/21/24） | `archive/2026-11/r014/`（入口：`design/r014-architecture-convergence-overview-20261204.md`） |

> **状态说明**：`archive/` 里的文档大量引用了已删除的 `core/` 路径、`apps/goal`、
> `apps/alpha_zoo` 等。这是**历史事实**，不是待修的 bug——它们记录的是当时的架构。

---

## 5. 根目录保留的文件

| 文件 | 为什么留在根 |
|---|---|
| `architecture-diagram.html` | **门禁硬编码此路径**（`sync_architecture_diagram.py`），移动会让 CI 失效 |
| `REFERENCE.md` | README 的直接跳转目标，放在浅层更易发现 |
| `INDEX.md` | 本文件 |
| `architecture-*.svg` / `openclaw-architecture.html` 等 | 架构图的附属资源，被图或历史文档引用 |
| `pyright-*.json` | 工具输出快照，被 `scripts/pyright_regressions.py` 读取 |

---

## 6. 维护约定

1. **新文档先判层**：操作手册 → `guides/`；设计决策 → `design/`；一次性记录 → `archive/<YYYY-MM>/`；**专题研究线 → 自带索引的专属文件夹**（先例：`prompt-genome/`）。
2. **设计先行**：结构改动先写 `design/*-design-*.md`，再实施。完成的实施记录进 `archive/`。
3. **不重写历史**：`archive/` 的文档保留原文，即使里面的路径已失效。
4. **改名准则**：`design/` 里的文档若被代码注释引用，移动时必须同步改代码
   （`scripts/arch/check_dangling_imports.py` 不查 docs 路径，需要人工确认）。
5. **索引同步**：新增 `guides/` 或 `design/` 文档时更新本文件。

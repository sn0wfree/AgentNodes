# 项目结构测绘（2026-12-02 · 实测刷新）

> **性质**：**现状**测绘（as-is），不是方案。所有数字为本次实测（脚本
> `tmp/probe/map_structure.py`，只读）；层归属用官方口径
> （`scripts/arch/layer_matrix.py::resolve_layer`，与架构图同算法）。
> 配套：[长期路线](./agent-spine-roadmap-20261202.md)、[阶段 1 计划](./agent-stage1-bare-loop-plan-20261202.md)、
> [数据流图](./current-data-flow-20261202.md)、[架构图](./../architecture-diagram.html)。

## 0. 两套口径（先说清，避免数字打架）

| 口径 | 统计 | 说明 |
|---|---|---|
| **官方层归属** | **472 文件 / 101,090 行** | 按 `layer_matrix` 的**模块归属**判定（`evals` 记在 L3 是"让它不报违规"的记账位，`layer_matrix.py:68-74`）；`check_framework_numbers.py` 与架构图用此口径 |
| **目录口径** | 466 文件 / 99,853 行 | 按物理目录数；与官方差 6 文件 / 1,237 行，主要来自 `src/agentnodes/evals/`（按模块归属落到 L3） |
| 测试 | 619 文件 / 139,508 行 | `tests/` |
| 前端 | 336 文件 / 58,789 行（其中 **149 个测试文件**） | `webui/frontend/src/` |
| 文档 | `docs/design/*.md` **210 份** · `docs/*.html` 9 份 | |

## 1. 结构树

```
src/agentnodes/                                     472 文件 / 101,090 行
│
├── interfaces/   L1   121 文件 / 22,894 行    ← 出口面（哑适配器，不做业务判断）
│   ├── api/              routers 15 / 4,927 · session 14 / 474 · schemas 3 / 595 · 其余 9 / 2,098
│   ├── cli/              tui 25 / 3,978 · commands 21 / 3,826 · ui 4+5 · components 5 · utils 4
│   │                     interactive 3 · 顶层 10 / 3,438
│   └── mcp/              2 / 582
│
├── apps/         L2    51 文件 / 11,854 行    ← 业务能力
│   ├── goal/             19 / 6,245    （研究流水线 · 目标 · 证据）
│   ├── chat/             10 / 1,348    ★ send_turn 用例层（M3-D 入口侧在此）
│   ├── scheduled_research/ 6 / 1,184
│   ├── evolution/         3 / 803
│   ├── agent_plugins/     5 / 708
│   ├── algo/              2 / 326
│   ├── swarm_presets/     1 / 26
│   └── 顶层               5 / 1,214    （capabilities · data_store_registry · workspace_setup）
│
├── kernel/       L3   234 文件 / 53,995 行    ← 平台机制（无业务判断）
│   ├── session/          20 / 8,997    ★★ 事实源：event_log + 投影 + 消息 part + attempts
│   ├── agent/loop/       14 / 4,929    ★★ 核心任务区：循环体
│   ├── agent/strategy/   21 / 1,615    ★★ 核心任务区：Step/Decider 协议与注册表
│   ├── agent/builtin_tools/ 15 / 4,356  （工具实现：read/write/edit/grep/restore…）
│   ├── evolution/        12 / 3,475
│   ├── workflow/         14 / 3,340
│   ├── agent/tools/      13 / 3,157    （工具执行 + 权限闸 + 输出分类）
│   ├── orchestration/    12 / 2,869    （EntryPoint · Mailbox · config_hub）
│   ├── gateway/          10 / 2,846    （SessionController · 唯一控制面）
│   ├── runtimes/         10 / 1,665    （GraphEngine · 节点）
│   ├── swarm/             6 / 1,563
│   ├── agent/compact/     5 / 1,444
│   ├── permission/        5 / 1,346
│   ├── agent/telemetry/   4 / 1,182
│   ├── agent/plugins/     6 / 1,127
│   ├── agent/prompt/      3 / 1,124
│   ├── agent/context/     4 / 876
│   ├── agent/factory/     4 / 833
│   ├── context/           5 / 674
│   ├── memory/            4 / 661
│   ├── agent/guards/      5 / 648
│   ├── agent/policy/      4 / 614
│   ├── agent/sandbox/     4 / 545
│   ├── agent/capability/  2 / 531
│   ├── events/            2 / 480
│   ├── agent/runtime/     6 / 377
│   ├── agent/signals/     3 / 285
│   ├── skills/            4 / 282
│   ├── hooks/             4 / 260
│   ├── agent/validators/  2 / 227
│   └── 顶层               3 / 263
│
└── foundation/   L4    66 文件 / 12,347 行    ← 零业务知识的基础设施
    ├── llm/              26 / 5,815    （config · model_catalog · providers · vision）
    ├── storage/          13 / 2,520
    ├── config/            4 / 1,421    （settings 唯一读取入口）
    ├── observability/     5 / 931
    ├── utils/             8 / 727
    ├── web/               6 / 637
    └── 顶层               4 / 296
```

**最大的 15 个源文件**（体量集中度）：

```
1,971  kernel/session/service.py        1,780  kernel/agent/loop/core.py ★
1,809  apps/goal/store.py               1,219  interfaces/api/routers/chat.py
1,117  kernel/evolution/validation_gate.py  1,077  kernel/agent/tools/core.py
1,063  apps/goal/workflow.py             981  interfaces/cli/onboard.py
 962  foundation/config/settings.py      897  kernel/gateway/session_controller.py
 879  kernel/swarm/runtime.py            879  interfaces/cli/commands/slash_goal.py
 873  kernel/session/state/event_store.py  861  kernel/session/db.py
 823  kernel/agent/compact/core.py
```

## 2. 核心任务区：loop 的内部结构（step 化的对象）

### 2.1 `kernel/agent/loop/`（14 文件 / 4,929 行）

| 文件 | 行 | 角色 | step 化相关性 |
|---|---|---|---|
| `core.py` | 1,780 | **AgentLoop 主体**：构造器（76 参数折叠进 `LoopSpec`）、`_make_strategy_ctx`、预算记账、attempt/iteration 超时、**legacy 循环体 `_run_loop_core`（270 行）**、skeleton 入口、引擎装配 | ★★★ 拆解主战场 |
| `engine.py` | 562 | **LoopEngine**：状态机 `PRECHECK→REASON→DECIDE①→ACT→DECIDE②→OBSERVE→FINALIZE`；只做控制流，handler/decider/hook 全注入 | ★★★ 目标形态的骨架 |
| `tools.py` | 507 | loop 侧工具编排：ToolContext 装配、批量执行（只读并行/写串行）、心跳、瞬时重试、隔离执行接缝 | ★★ 工具执行该独立成 Step |
| `engine_adapters.py` | 444 | 引擎 ↔ AgentLoop 绑定：Prepare/Reasoner/Actor/Hooks/IterationStart/Finalize | ★★★ 六个 adapter = 六个可插拔件 |
| `_isolated_exec.py` | 389 | 隔离执行接线（win32-only 决策，开关默认关） | ★ 可外移 |
| `spec.py` | 284 | `LoopSpec` = 6 组 frozen dataclass + 旧 kwargs 折叠表 | ★★ 构造器收口载体 |
| `progress.py` | 278 | LLM 错误处理、assistant/tool 消息追加、hash 收集、**no-progress 审批闸** | ★★ 审批该走 pause 原语 |
| `stream.py` | 259 | 同步/异步 LLM 流式、`text.*`/`thinking_*` 协议、tool_call delta 累积 | ★★ 流式是唯一流式 Step |
| `endings.py` | 166 | 收尾纯函数：`handle_stop`/`handle_max_iter`/`handle_*_timeout`/`finalize_metrics` | ★★ FINALIZE 漏斗 |
| `assembly.py` | 89 | role_factory / chat_loop 共用的装配核 | ★ 装配层 |
| `telemetry.py` | 57 | **薄转发壳**（实现已搬到 `telemetry/agent_telemetry.py`） | ★ 外移目标 |
| `lifecycle.py` | 54 | **薄转发壳**（实现已搬到 `endings.py`） | ★ 外移目标 |
| `errors.py` | 31 | `AttemptTimeoutError`（唯一对外异常类型） | — |
| `__init__.py` | 29 | 文档索引（本包不做 re-export） | — |

### 2.2 `kernel/agent/strategy/`（21 文件 / 1,615 行）

| 文件 | 行 | 角色 |
|---|---|---|
| `factory.py` | 160 | `ReActStrategyFactory` + `CustomStrategy`（逐槽覆盖）+ `register_strategy` |
| `budget.py` | 118 | 预算实现 |
| `__init__.py` | 103 | 注册 `react`/`explorer`/`validator`/`minimal` 四个 strategy |
| `loop_strategy.py` | 94 | `LoopStrategy`（9 槽位）+ `LoopConfig`（数值包） |
| `loop_context.py` | 93 | `LoopContext`（可变共享状态） |
| `custom_steps.py` | 82 | `ClaimValidationFinalizationStep` · `NoOpToolExecutionStep`（**只此一个 no-op**） |
| `profile_resolver.py` | 79 | profile → strategy 解析 |
| `protocol.py` | 91 | 判定型四枚 Protocol（Stop/Continuation/Progress/Resilience） |
| `steps/llm_call.py` | 117 | LLM 调用（含流式降级） |
| `steps/tool_execution.py` | 101 | 工具批量执行 + 结果回灌 |
| `steps/pre_run.py` | 85 | 上下文前缀 + 注入器 |
| `steps/progress.py` | 68 | hash 窗口 |
| `steps/stop.py` | 66 | 预算/外部停止判定 |
| `steps/finalization.py` | 60 | metrics + claim validation |
| `steps/compaction.py` | 57 | 历史折叠 |
| `steps/resilience.py` | 46 | 熔断器 |
| `steps/continuation.py` | 19 | 续跑判定 |
| `steps/__init__.py` | 31 | 9 个默认 step 的导出 |
| `explorer.py` / `validator.py` / `minimal.py` | 52 / 47 / 46 | 三个预设 strategy（minimal = one-shot 无工具） |

## 3. 结构上的「双份」与痛点（step 化要处理的）

| # | 现象 | 位置 | 影响 |
|---|---|---|---|
| S1 | **两套并行循环体**：legacy `_run_loop_core`（270 行）vs skeleton `LoopEngine.run_stream`（195 行） | `core.py:1294-1563` / `engine.py:330-525` | 同一语义两份实现；U6 待删 legacy |
| S2 | **两套并行判定系统**：`policy/deciders.py` 的 10 个 decider vs `strategy/protocol.py` 的 4 枚槽位（后者只是前者的降级适配面） | `deciders.py:1-26` / `protocol.py` | 改槽位 ≠ 改判定；架构级待裁决 |
| S3 | **两套并行消息副本契约**：`_make_strategy_ctx` 浅拷贝 + 调用方必须 rebind | `core.py:135-183` / `engine_adapters.py:90-97,158` | 漏 rebind → provider 400（有历史事故记录） |
| S4 | **模式注册表有 API 无消费** | `policy/modes.py:46-59` vs `deciders_for`（`:98-179` 硬编码默认） | 「用 mode 表达形态」这条路暂时不通 |
| S5 | **构造器 76 参数**（`LoopSpec` 折叠表已备但旧参数一个未删） | `core.py:315-390` / `spec.py:139,225` | 装配面过宽 |
| S6 | **引擎死代码**：`SkeletonState`（生产路径从不使用）、`SimpleResult`、`run_to_completion`、`progress_approved` | `engine.py:64-77,527-533,552-559,60` | 认知负担 |
| S7 | **loop 状态全在内存**（迭代位置/消息历史/预算/hash 窗口/inbox/审批/挂起） | `loop_context.py:18-91`、`core.py:525,569,577-579,746-749` | 崩溃不可恢复；`session/service.py:1396-1456` 的重试是**整轮重来** |
| S8 | **薄转发壳仍在核心包内**（`lifecycle.py`/`telemetry.py`） | `loop/lifecycle.py`、`loop/telemetry.py` | 职责已搬走，壳还在 |
| S9 | **`session` 包在架构图里缺席**（它是 kernel 最大的包：20 文件 / 9.0k 行，事实源所在） | `kernel/session/` | 图过时 → 认知偏差 |
| S10 | **单文件体量集中**：`core.py` 1,780 行、`session/service.py` 1,971 行、`chat.py` 1,219 行 | 见 §1 | 改动回归成本高 |

## 4. 架构图现状 vs 实测（哪里过时了）

`docs/architecture-diagram.html`（图内数字标注 **AST 实测 2026-11-14**）：

| 图里的说法 | 实测（2026-12-02） | 判定 |
|---|---|---|
| L3 三个簇：控制面 5.7k/29 文件 · 执行面 6.1k/30 文件 · 能力面 24.9k/115 文件 | 目录口径 228 文件 / 52,758 行；`agent/*` 117 文件、`gateway+orchestration+runtimes` 32 文件 | **簇内数字已过期**（agent 已 117、编排簇已 32） |
| L3 能力面列出 `agent / permission / memory / context / hooks+skills` | **缺 `session`（20 文件 / 9.0k 行）** | **最大的包没进图**（S9） |
| L2 列出 `因子与数据 / 回测与验证 / 进化与能力供给` | 2026-11-05 做减法后 **data_source/compute_factor/db/tools/data_import/data_readiness/preflight 已移除**（图内橙字标注），现存 `goal`(19)/`chat`(10)/`evolution`(3)/`algo`(2)/`agent_plugins`(5) | 图已是"旧版+移除标注"，不再是现状结构 |
| `472 文件 / 101,090 行`（页脚） | ✅ 一致 | 仍准确 |

> **刷新记录（2026-12-02）**：L2/L3 簇已按本测绘刷新进 `architecture-diagram.html`
> （goal 重引入实况、session 进图、agent 簇实数、三簇小计可加总校验）；
> 层间矩阵边数同日复验不变（L2→L3 49 · L2→L4 21 · L3→L4 107 · 上行违规全 0）。
> 本节其余「判定」列保留为刷新前的取证记录。
| `agent · AgentLoop（22.5k，最大子模块）` | `agent/*` 实测 24.0k（117 文件） | 偏低 |

**建议**：架构图的 L3/L2 簇需要按本次测绘刷新（尤其补 `session`），否则它会持续误导"核心在哪"。
但**这属于图的重绘，不是代码改动**，建议单独一批（图内 SVG 手写坐标，需要逐框核对）。

## 5. 结论

1. **结构是清楚的**：四层单向依赖仍然成立（L1 121 / L2 51 / L3 234 / L4 66 文件），
   层内按功能域分模块，`kernel/session`（事实源）与 `kernel/agent`（能力面）是两个最大簇。
2. **核心任务区很小但很黏**：`agent/loop`（14 文件 / 4.9k 行）+ `agent/strategy`（21 文件 / 1.6k 行）
   = 6.5k 行，却承担着 S1~S8 全部痛点——**step 化的杠杆点就在这里**。
3. **最该先动的三件**（与阶段 1 计划一致）：
   ① 用**参照实现 + 差分**给循环体一个可执行语义（先裁缺口 A/B）；
   ② 让**判定与执行各自单一来源**（S1/S2：legacy 退役 + 判定系统合并或明确边界）；
   ③ 把**状态与横切关注点移出循环体**（S3/S5/S6/S7：消息副本、构造器、死代码、状态外部化）。
4. **图与代码已经脱节**（S9 + §4）：架构图需要刷新，但不急——它不影响代码正确性，
   只影响认知。可以排在阶段 1 之后、阶段 2 之前做。

# Agent Loop 侵入点清单（M3 阶段 1 · B3-b，2026-12-03）

> **性质**：现状取证 + 归属判定（阶段 2 排期输入）。
> 上位：[阶段 1 计划](./agent-stage1-bare-loop-plan-20261202.md) §3 B3、
> [长期路线](./agent-spine-roadmap-20261202.md) 阶段 2「骨架瘦身：边界外移」。
>
> **判定分类**（来自外部调研《别把该做架构的事写进 Prompt》）：
> - **环境**：模型自己给不了的物理条件（持久化、权限、沙箱、幂等、trace）
>   → **该留在基础设施**，不算侵入；
> - **拐杖**：对模型能力的预判和补偿（"必须先搜再装"、定时强制压缩、
>   各种纠偏提示）→ **该外移或删除**；
> - **已有归属**：已经在外围，loop 里只是接线 → 保持，阶段 2 只需确认无泄漏。

## 0. 一句话结论

**skeleton 引擎（`engine.py`，642 行）已经是相对干净的骨架**：注入 / 权限 /
steer / git 提交 / hypothesis 在 `engine.py` 内**全部为 0 个调用点**——
它们已被移到 `engine_adapters.py`（adapter 层）与 `core.py` 的构造/入口层。
真正的「侵入」集中在 **`core.py`（1,824 行）**：它是 legacy 循环体
（`_run_loop_core`，284 行）+ 构造器 + 装配 + telemetry 的混合体。

## 1. 取证（`tmp/probe/intrusion_census.py`，2026-12-03 实测）

`kernel/agent/loop/` 共 **14 文件 / 5,069 行**。关注点调用点分布：

| 关注点 | `core.py` 全文件 | 其中 legacy 体内 | **`engine.py`（骨架）** |
|---|---|---|---|
| 事件外发 `_emit` / `_trace_and_emit` | 6 | 2 | **2** |
| trace 写入 `_trace` / `_trace_llm_request` | 9 | 0 | **0** |
| 预算 `_record_budget_usage` / `_budget_*` | 21 | 3 | **3** |
| 注入 `_injectors` / `context_hub` | 16 | 2 | **0** |
| 审批 `_check_no_progress` / `_approval_*` | 6 | 1 | **1** |
| 权限 `_permission_*` | 3 | 0 | **0** |
| 隔离执行 `IsolatedToolExecutor` | 0（在 `tools.py`） | 0 | **0** |
| steer / inbox `_drain_inbox` / `_inbox` | 9 | 1 | **0** |
| git 提交 `_git_commit` | 9 | 2 | **0** |
| hypothesis `_maybe_auto_create_hypothesis` | 2 | 0 | **0** |
| hook `_fire` | 10 | 10 | **11** |

**读法**：`engine.py` 为 0 的六项（trace / 注入 / 权限 / 隔离 / steer / git /
hypothesis）说明 **skeleton 已把它们移出骨架**——这是阶段 1 之前几批的成果，
不是本批新做。`engine.py` 里残留的三项（事件 2 / 预算 3 / 审批 1 / hook 11）
是阶段 2 的目标。

## 2. 逐条判定

### 2.1 环境（该留；不算侵入）

| 关注点 | 位置 | 判定理由 |
|---|---|---|
| **权限闸** | `tools/core.py:658-773`（工具侧），`loop/tools.py:246`（sync 补位） | 沙箱与授权是模型给不了的物理条件。**已在工具侧，不在循环体**——`engine.py` 0 处引用，正确 |
| **trace / 指标** | `telemetry/agent_telemetry.py`，`loop/stream.py` 的 delta 事件 | 可观测性是环境。`engine.py` 0 处直接调用（经 `_emit` 间接），正确 |
| **隔离执行** | `loop/_isolated_exec.py`（389 行，开关默认关） | 进程隔离是环境。已独立成模块，**不在 `core.py` 内**，正确 |
| **预算记账** | `core.py:759-793` + `engine_adapters.py:111-116` | 预算本身是环境（成本护栏），但**记账动作混在骨架里**——见 2.2 |
| **git 提交** | `core.py:_git_commit`，`engine_adapters.py:442` | 版本控制是环境，但**不该由 loop 触发**——见 2.2 |
| **steer / inbox** | `core.py:525`（队列），`loop/tools.py` 消费 | 用户中断是环境（人机协作），但队列与 drain 混在 loop 里——见 2.2 |

### 2.2 拐杖（该外移；阶段 2 的目标）

| # | 关注点 | 位置 | 为什么是拐杖 | 外移方向 |
|---|---|---|---|---|
| **S1** | **事件分发**（`_emit` / `_trace_and_emit` 在循环体内） | `core.py`（6）+ `engine.py`（2）+ 各 step 内 | 事件是**观测**，不该由循环体决定发什么；`engine.py` 已有 `_drain_pending` 的 Distributor 雏形 | 统一进 Distributor（三写：run_stream / on_event / trace），步骤只产出 `StepResult.events` |
| **S2** | **预算记账 + 预算判定** | `core.py:759-793`、`engine_adapters.py:107-116`、`BudgetDecider` | 记账是**副作用**，混在 REASON 的 adapter 里；预算判定既是 decider（好）又依赖 adapter 回写 ctx（坏） | `BudgetHook`（记账）+ 保留 `BudgetDecider`（只读判定） |
| **S3** | **no-progress 审批**（同步阻塞在事件循环线程） | `loop/progress.py:184-276`（`threading.Event.wait` 最长 1800s） | 在事件循环里阻塞是**明确的架构缺陷**；`engine.py` 里 1 处引用（`NoProgressDecider` 的 gate 闭包） | `pause`/`resume` 原语（终态规范 §1.3 已设计） |
| **S4** | **注入器链**（per-iteration + post-response） | `core.py`（16）+ `engine_adapters.py:69-74,122-133` | 注入是 Prompt 层面的「拐杖」：goal 续跑提示、todo 注入都是替模型做判断 | `ContextHub`（已在，阶段 2 收编两种 order 语义） |
| **S5** | **两套判定系统**（`strategy` 4 槽 vs `policy/deciders` 10 个） | `strategy/protocol.py` / `policy/deciders.py` | 同一概念两份表达（槽位是 decider 的降级适配面），认知成本高 | 合并或明确边界（阶段 2 架构级裁决） |
| **S6** | **两套循环体**（legacy `_run_loop_core` 284 行 vs `engine.run_stream`） | `core.py:1310-1594` | 同一语义两份实现，靠 parity 测试维护 | 退役 legacy（U6，原计划已列） |
| **S7** | **两套消息副本契约**（`_make_strategy_ctx` 浅拷贝 + 调用方必须 rebind） | `core.py:135-183`、`engine_adapters.py:90-98,158` | 漏 rebind → provider 400（有历史事故）；是**实现耦合**而非语义 | 单一可变 messages 引用（阶段 2） |
| **S8** | **构造器 76 参数 + 薄转发壳** | `core.py:315-441`、`loop/lifecycle.py:54`、`loop/telemetry.py:57` | `LoopSpec` 折叠表已备但旧参数一个未删；两个壳文件实现已搬走但名字还在 | 删旧参数（阶段 3 既定）+ 删壳 |
| **S9** | **引擎死代码** | `engine.py:SkeletonState`、`SimpleResult`、`run_to_completion`、`progress_approved` | 生产路径不达，认知负担 | 删 |
| **S10** | **max_iter 兜底文案读错来源**（已登记小缺陷） | `endings.py:91`（读 `loop.max_iterations` 而非 effective 值） | 显式 strategy 时文案数字错（控制流无影响） | 改读 `_effective_max_iterations()` |

### 2.3 已有归属（保持；阶段 2 只需确认无泄漏）

| 关注点 | 当前归属 | 确认点 |
|---|---|---|
| LLM 客户端与重试 | `foundation/llm/` | `core.py` 只持有 client 实例 |
| 工具实现 | `kernel/agent/builtin_tools/` + `agent/tools/` | `loop/tools.py` 只做编排 |
| 会话持久化 | `kernel/session/` | loop 不直接落库（经 event_bus） |
| 权限规则 | `kernel/permission/` | loop 只传 evaluator 引用 |
| 策略/step 协议 | `kernel/agent/strategy/` | `engine_adapters` 做适配，`engine` 只调度 |

## 3. 阶段 2 排期建议（按「拐杖危害 ÷ 成本」排序）

| 序 | 项 | 理由 |
|---|---|---|
| **P0** | S9 删死代码 + S10 修文案 | 零风险、立刻降认知负担 |
| **P0** | S8 删两个薄转发壳 | 实现已搬走，删除纯减法 |
| **P1** | S6 退役 legacy | 消除两套循环体是阶段 2 的最大单笔收益；有 parity 测试护网 |
| **P1** | S7 单一 messages 引用 | 消掉历史事故类（rebind 漏了 → 400） |
| **P2** | S1 事件统一进 Distributor | 终态规范已设计；影响面大（所有 step） |
| **P2** | S3 审批改 pause 原语 | 消掉事件循环阻塞（架构缺陷） |
| **P3** | S2 预算记账进 BudgetHook | 中等 |
| **P3** | S4 注入收编 ContextHub | 中等 |
| **P4** | S5 两套判定系统合并 | 架构级，需要单独裁决 |

## 4. 诚实边界

- 本清单是**静态取证**（调用点计数 + 文件体量），不做运行时验证；
- 「拐杖」判定是**基于契约与 legacy 对比**的工程判断，个别条目
  （如 S4 注入）在特定场景（goal 长程续跑）有真实价值——阶段 2 外移时
  必须逐条评估「删掉这段，成功率变不变」，而不是一刀切；
- `engine.py` 的「0 调用点」不等于「零耦合」：它经 `_emit` 间接使用事件，
  经 adapter 间接使用预算——真正的解耦要看 adapter 层，见 S1/S2。

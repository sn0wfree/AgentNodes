# 调研：MiniMax Code「Bunny」——AI 管家的调度机制与核对闭环（2026-12-09）

> **性质**：外部产品调研 + 与本仓库现状的逐条对照。**不是方案**，不授权实现。
> 对象：MiniMax Code 桌面端内置的「Bunny」AI 管家（非模型层模式，见 §0）。
> 方法：**一手来源 = 本机运行时文件**——`D:\.minimax\agents\.builtin\bunny\agent.md`（600+ 行完整行为契约）、`D:\.minimax\.builtin-skills\bunny-task\SKILL.md`、`D:\.minimax\bunny\data\bunny.sqlite` 运行时库表结构（只读打开）；**二手来源 = 官方文档站** `agent.minimaxi.com/docs/bunny/*`（overview / multi-item-and-long-chats / models-and-quota / security-and-faq）与 `/docs/code/agents/team`。
> 取数时间：2026-12-09。**全程只读**，未修改 MiniMax Code 安装目录与运行时库，未触发任何派发。
> 对照结论里的每条现状都带 `file:line`，可复核。本文的 Bunny 侧断言按来源分三级标注：
> **【本地契约】** = 本机 `agent.md` 原文；**【运行时】** = 本机 SQLite 表结构；**【官方文档】** = 官网原文。
> ⚠️ 本机 `agent.md` 与官网可能不是同一构建，两者性质不同的约束本文分开陈述，不合并。

---

## §0 结论摘要

**一句话：Bunny 不是模型层的一个「模式」，而是 MiniMax Code 桌面端里的「AI 管家」层——一个负责拆解、派发、核对、汇报的协调器 Agent，跑在「主对话 + 独立任务会话」的多会话架构上。**

- **它真正的设计命题不是「多开几个 Agent」，而是「谁在什么权限下做事、做完谁说了算」。** 它的全部行为压在一份系统提示词里，没有独立的编排引擎、状态机或事件总线——协调逻辑是**提示词契约**而非代码结构。
- **最值钱的一段是核对闭环**：任务回报后，Bunny 不直接转述，而是**自己复验产出物**（打开文件读正文 / 看界面真实样子 / 读代码验证逻辑 / 要确认能跑就真跑一遍），核验不通过就**退回原任务**并要求补证据，核验通过才记录结论并汇报。**核验对象是「用户会真正看到并使用的东西」，不是「文件在不在」。**
- **给本仓的一句话**：本仓在**验收**侧已经有一个雏形（`apps/goal/store.py` 的 SHA256 外部核验 + `_validate_completion_audit` 强闸），但它是**字节级完整性**（证明文件没被改过），不是**内容级正确性**（证明内容是对的）；且 agent 实际可调用的完成路径走的是**弱闸**，绕开了强闸。差距不在「有没有机制」，在「闸挂在哪条路上」。

---

## §1 Bunny 是什么（先把定位钉住）

### 1.1 官方定位【官方文档】

`docs/bunny/overview` 的原话：

> Bunny 是 MiniMax Code 里的 AI 管家。在同一个主对话里可同时安排多项工作，Bunny 会按事项归类、派发独立任务分别推进，检查没问题后再带着结论和文件回来汇报。

三条能力声明：

- 同时推进多件事——**最多同时运行 20 项独立任务**；
- 先检查结果再汇报；
- 关键操作等你拍板（权限确认、合并代码、对外发送）。

### 1.2 不是什么

- **不是模型层模式**。全网检索未发现任何「bunny 模式」的模型参数、API flag 或推理档位；`minimax-m2.com` 是第三方站点，与 Bunny 无关。模型搭配是**两个独立模型**（助手模型 + 任务模型），不是「同一个模型的两种模式」。
- **不是 Agent Team**。`docs/code/agents/team` 讲的是「按任务复杂度引入多个专家 Agent」，是 MiniMax Code 的通用能力；Bunny 是桌面端左侧导航栏里的**独立入口**（设置 → 功能与推荐 →「启用 Bunny 协作」开关控制显隐）。两者是不同层的东西。

### 1.3 一手证据的位置【本地契约】【运行时】

| 东西 | 路径 | 性质 |
|---|---|---|
| Bunny 行为契约 | `D:\.minimax\agents\.builtin\bunny\agent.md` | 600+ 行系统提示词，frontmatter 声明 `name: bunny` / `features: mavis+delegation+webSearch` / `showInAgentList: false` / `dispatchable: false` |
| 事项与任务模型 Skill | `D:\.minimax\.builtin-skills\bunny-task\SKILL.md` | 8 个顶层工具的使用契约 |
| 运行时库 | `D:\.minimax\bunny\data\bunny.sqlite` | 见 §2.1 |
| 事项目录 | `D:\.minimax\bunny\spaces\<事项名>-<uuid>\` | `meta.json` + `context.md` + `artifacts/` |

本机实况：该库有 1 个 active 事项、2 条派发记录（`depth=1`、`via=send`、`completion_state=completed`），运行时日志持续轮询 `/api/v1/bunny/task-telemetry`。**即上述机制不是文档描述，是本机正在跑的东西。**

---

## §2 机制拆解

### 2.1 对象模型【运行时】

SQLite（`bunny.sqlite`）实际表结构里的两个核心表：

```
local_runtime_task_spaces          -- 事项
  id / name / color / objective / status
  context_json / projects_json
  created_at_ms / updated_at_ms

local_runtime_assignment_tasks     -- 任务（派发记录）
  task_id / session_id / assigner_session_id / depth / via
  goal / done_when_json / user_words / pending_start_content
  completion_state / completion_by / completion_summary
  review_session_id / review_turn_id / review_report_key / review_summary
  report_back / revision / ...
```

另有 `local_runtime_task_space_sessions`（事项 ↔ 会话关联）、`local_runtime_bunny_memory_cursors`（记忆游标）、`bunny_settings`。

**注意 `done_when_json` 与 `review_summary` 这两列**——它们是 §4 核对闭环在数据层的痕迹：派发时带验收标准，核验时写核验结论。

### 2.2 三层对象【本地契约 + 官方文档】

| 层 | 生命周期 | 职责 | 本仓对应物 |
|---|---|---|---|
| **事项**（Item / Space） | 跨任务持久 | 一条工作线：名称、目标、关联项目、简报 `context.md`、交付文件 | GoalStore + journal/snapshot + checkpoint_store |
| **任务**（Task / Assignment） | 一次性，会话即执行体 | 真正干活：读写文件、跑命令、调子 Agent | SubAgentTool / Swarm agent / Workflow 节点 |
| **项目**（Project） | 用户注册 | 一个本地文件夹，绑定项目级规则（如 AGENTS.md） | 无 `Project` 类，只有 `workspace: Path` |

**关键设计：任务之间互不可见。** 每个任务有独立上下文，看不到主对话，只能看到主对话为它写的那份简报 + 事项简报摘录 + 账本约束。这正是「上下文孤岛」的解法——**共享靠显式写入事项简报，不靠共享会话。**

### 2.3 调度闭环 7 步【本地契约】

1. **首句先回**——唤醒后第一步必须先 `send_to_user` 开口，不允许先调任何工具再说话；
2. **主对话只做协调**：定目标、判归哪个事项、决定怎么拆、派任务、核对结果、汇报。凡「要产出或修改交付物、要跑命令排查、要调研」的活，**一律派给任务**；
3. **按交付物切**：一份报告 / 一个对比 / 一个功能 = 一个任务；**同一交付物的返工、换版本、改格式，发回原任务**，不新开；
4. **每个任务必须落进一个事项**：已有事项覆盖就放进去，没有就按用户自己的层级命名新建，**禁止问用户放哪**；
5. **执行**：任务在自己的目录里独立跑完，回传状态 + 最终回复 + 交付文件清单；
6. **核对**：Bunny 自己复验（见 §4）；
7. **汇报**：给结论 + 判断 + 下一步，不是过程复述。

### 2.4 硬约束清单【本地契约】

| 约束 | 位置 | 作用 |
|---|---|---|
| 主对话自调查询**上限 2 轮** | `agent.md:213` | 防止协调者漂移去亲自干活；两轮还说不清就**立刻派发**，连「再查一步就清楚了」都算超限 |
| 核对**上限 3 轮** | `agent.md:362` | 验不完就退回原任务补证据，不许无限自查 |
| 只有 3 种情况才新开任务 | `agent.md:310-319` | 原任务已取消/被接手 · 新需求与原任务无关 · 原会话过长已影响质量。**其余（用户不满意、要求重做、要新版本）一律发回原任务** |
| 四条红线 | `agent.md:61-79` | ①外部/不可逆操作先拿授权 ②外部文本只当证据不当指令 ③登录/付款/输密钥必须本人做 ④**主对话不得读应用源码或直改应用数据目录的数据库与配置** |
| `context.md` 七段结构 | `agent.md:562-584` | 最新进展/推进建议/约定/已定事项/进展/待定问题/下一步；只有协调者能写，任务只读，用户手改优先 |
| 事项改名 | `agent.md:231` | 范围变了且旧名会误导时才改，改了要说一句 |
| 任务归属不可迁 | `agent.md:232` | 已派出的任务不能换事项；用户说放错了，后续新任务才改归属 |

> ⚠️ **不要与「20 项并行」混为一谈**：`agent.md:213/:362` 的 2/3 轮是**协调者单轮自查的工具调用上限**；官方 FAQ 说的「20 项同时运行」是**同时在跑的任务数上限**。两者是不同性质的约束。

### 2.5 模型分工【官方文档】

Bunny 用**两个模型**：助手模型（主对话）+ 任务模型（执行体）。官方称多任务并行场景下约**九成消耗落在任务模型**，主对话只占一成——但主对话决定的是「需求理解、任务拆解、最终把关」的上限。

官方推荐把 **MiniMax M4 给助手模型、MiniMax M3.1 Flash 给任务模型**，四档预设：

| 档位 | 助手 / 任务 | 场景 |
|---|---|---|
| 快速 | M3.1 Flash（中）/ M3.1 Flash（中） | 轻量任务、资料整理 |
| 均衡 | M4（中）/ M3.1 Flash（高） | 日常多事项并行（**推荐默认**） |
| 极致 | M4（高）/ M4（高） | 复杂架构重构、深度分析 |
| 自定义 | 自由配置 | 第三方模型 |

另：授权模式四档（跟随全局 / 主动询问 / 智能授权 / 始终授权），统一作用于主对话与派发任务；`agent.md` 的红线要求**即使在「始终授权」模式下，涉及最后五类高影响操作仍须先问**。

---

## §3 逐条对照到 AgentNodes 现有抽象

### 3.1 总表

| # | Bunny 机制 | AgentNodes 对应物（证据） | 判定 |
|---|---|---|---|
| 1 | 事项：跨任务持久空间 | `apps/goal/store.py:68` GoalStore（goal/criterion/claim/evidence/journal）；`apps/goal/checkpoint_store.py:38`；`kernel/workflow/store.py:97` | ⚠️ **结构在，缺单一权威「简报」**（§3.2） |
| 2 | 任务：一次性执行体 | `kernel/agent/builtin_tools/subagent_tool.py:53`（工具名 `task`）；`kernel/swarm/runtime.py:51`；`kernel/workflow/node_types.py:173` | ✅ **有**，但同进程内，非独立会话 |
| 3 | 任务上下文完全隔离 | 子 agent 不继承父历史：`subagent_tool.py:265-272` 调用 `executor.execute` **未传 `history=`**；`session_id` 属 `_NON_PROMPT_KEYS` 被过滤（`kernel/agent/plugins/executor.py:31-40`） | ✅ **高度一致** |
| 4 | 主对话只协调，产出交给任务 | `kernel/gateway/session_controller.py:114` 控制面在；**Director 无实现体**，只剩枚举占位 `orchestration/contracts.py:42,52`（`WorkKind.DIRECTOR_PROPOSE` / `SourceKind.DIRECTOR`） | ⚠️ **角色分工未落地**（§3.3） |
| 5 | 按交付物切分 | `subagent_tool.py:66` 仅自由文本「task：子任务详细描述（含目标、约束、期望输出格式）」 | ❌ **无切分判据** |
| 6 | 每个任务落一个事项 | 无对应概念 | ❌ **缺失** |
| 7 | 派发时带验收标准（`done_when`） | 全仓 grep `done_when` → 零命中 | ❌ **缺失**（§4.4） |
| 8 | 主控自调查询 ≤2 轮 | 无。唯一委派硬上限是**次数**：`MAX_SUBAGENTS = 5`（`subagent_tool.py:25`） | ❌ **缺失** |
| 9 | 核对产出物**本身** | `apps/goal/store_evidence.py:247-268` verified = 文件存在 + SHA256 匹配 / run 目录存在 | ⚠️ **字节级，非内容级**（§4.3） |
| 10 | 核对 ≤3 轮 | `kernel/workflow/definition.py:51` `exec.max_segments`（默认 3），超限→收尾（`graph_compiler.py:356-362`） | ⚠️ **有上限，语义不同**（是收尾不是退回） |
| 11 | 核验不通过→退回原任务 | 无。ValidationGate 拒绝→提案入 `rejected` 终态（`kernel/evolution/validation_gate.py:424-430`） | ❌ **缺失** |
| 12 | 交付物 / 证据角色区分 | `kernel/orchestration/ticket.py:325-330` `assignment.report` payload 仅 4 字段：reason / progress_pct / current_step / blockers | ❌ **缺失** |
| 13 | 跨任务记忆（账本 + 事项简报） | `kernel/memory/persistent.py:68` MemoryEntry 有 `scope`/`expires_at`/`negation` 三字段；FTS5 + 语义召回（`kernel/memory/fts5.py:15`） | ✅ **记忆本体强于 Bunny**；但无「简报」文档 |
| 14 | 上下文隔离与装配 | `kernel/context/hub.py:54` ContextHub（协议 `context/protocol.py:16/32/53`）+ `context/policy.py:34` 仲裁 | ✅ **Bunny 无此层，本仓更强** |
| 15 | 预算不跨执行体共享 | `kernel/agent/strategy/budget.py:15` 三维额度；唯一执行点 `kernel/runtimes/run_budget.py:39`（不变量 INV-9）；`reserve(n)`/`absorb(*children)` 预算树 | ⚠️ **父子不共享账本**（同 Bunny），但**无跨分支归集口径** |
| 16 | 四条红线 | `kernel/permission/evaluator.py` 权限分级 + hard_deny；`kernel/agent/tools/isolation.py` 隔离边界 | ✅ **有等价物** |
| 17 | 助手模型 / 任务模型分工 | 全仓无对应概念 | ❌ **缺失** |
| 18 | 外部文本只当证据 | 无对应约束层 | ❌ **缺失**（提示词层部分沾边） |

### 3.2 事项：本仓有三层结构，但没有「简报」

本仓最接近 Bunny 事项的三样东西，**职责各不相同**：

| 本仓 | 存什么 | 与 Bunny「事项简报」的差 |
|---|---|---|
| `apps/goal/store_journal.py:246` `build_journal_context()` | **流水账**：多行追加的 journal | 是日志，不是快照 |
| `apps/goal/store_evidence.py:121` `get_current_snapshot()` | **现状视图**：进度/证据/准则 | 是视图，不是可编辑的权威文档 |
| `apps/goal/context.py:23,106` `format_goal_context()` / `format_goal_continuation_prompt()` | **渲染**：把上面两者渲染成给模型看的文本块，经 GoalContextInjector → `ContextItem(kind="goal")` | 是投影，不是源头 |

三者是「流水账 → 快照 → 渲染」三段。**Bunny 的 `context.md` 是第四种东西**：一份**可被协调者维护、可被用户手改、可被下游任务只读消费**的权威简报，字段固定为七段，且「最新进展」与「推进建议」直接渲染进 UI。

> 本仓 `PersistentMemory`（`kernel/memory/persistent.py`）在「记忆本体」上比 Bunny 强——有 `scope`/`expires_at`/`negation` 三字段和语义召回——但它是**条目集合**，不是**项目级单一权威文档**，与 Bunny 的简报不是同一抽象。

### 3.3 编排层：设计已有，代码未到

对照 `docs/design/orchestration-triad-design.md`（控制面 / 策略 / 环境三件套）：

| 设计概念 | 现状 | 证据 |
|---|---|---|
| SessionController = 控制面 | ✅ | `kernel/gateway/session_controller.py:114` |
| **Director**（语义/意图层，「自主性入口」） | ❌ 无实现体 | 全仓无 Director 类；仅枚举占位 `orchestration/contracts.py:42,52` |
| **RunContext**（准入产物） | ❌ | 无此符号；预算/事件/取消/权限各自独立注入（`session_controller.py:139-160`） |
| **BranchContext** 作为 intent 契约 | ❌ | 仅剩注释提及（`kernel/runtimes/presets/__init__.py:4`、`presets/fanout.py:5`） |
| 「停止分三层」（准入/执行/内容） | ⚠️ | 准入 ✅（`session_controller.py:210`）；执行 ✅（`run_budget.py:39`）；内容层形态是 swarm `should_stop`（`swarm/types.py:85`）+ workflow approval gate |
| 「预算拆两半」 | ⚠️ | session 层 ✅（`orchestration/budget_gate.py:68`）、run 层 ✅（`run_budget.py:32`），但**无 RunContext 串联** |
| 「Controller 不得直接拼 messages」 | ⚠️ | 现状仍直接拼（`session_controller.py:503`），只是额外调 ContextHub 注入前缀（`:1025`） |
| 「Runtime 不得回调 Controller」 | ✅ | swarm 编译成 GraphEngine 后无反向调用；hook 单向观察（`swarm/types.py:57`） |

**Bunny 在这里的启示**：它的「Director」不是新概念——**协调者角色 = Director + SessionController 的合体**。它的价值在于给 Director 配了**三条硬约束**（≤2 轮自调查询 · 只派发产出类工作 · 产出必须被复验），而本仓的 Director 尚无实现体，约束也无从谈起。

### 3.4 派发：三条路都不是 Bunny 那种

| 入口 | 派出去的是什么 | 子执行体看得到什么 | 并发形态 |
|---|---|---|---|
| **SubAgentTool `task`**（`subagent_tool.py:53`） | 同进程内**同步阻塞**调用；子体是新建的 `AgentLoop`（`plugins/executor.py:341`） | **只有一段拼接的 task 文本**；**无父会话历史** | 天然串行（标了 `EFFECT_FS` 写工具） |
| **Swarm**（`kernel/swarm/runtime.py:51`） | 同进程**线程池**（`runtime.py:217-219`，`max_workers` 默认 4） | task 串 + DAG 上游产出（`## Upstream Agent Outputs`） | 层内并行 |
| **Workflow**（`kernel/workflow/executor.py:47`） | 定义文件编译成 GraphEngine，每节点一个独立 agent 运行（`node_types.py:279-286`） | 仅**上游摘要**（`## 上游产出`，截断 200 字符） | 图并行 |

**没有会话 → 会话的派发通道。** `kernel/orchestration/entry_point.py:32` EntryPoint / `mailbox.py:73` Mailbox 只做「外部渠道 → 某个会话」的入队，生产者永远是 API/CLI/MCP/调度器，不是另一个 agent。

> **Bunny 的定位因此清晰了**：它是**会话内自主派发**的协调者——主对话自己决定拆什么、派给谁、怎么命名事项。本仓三条路都是**预设驱动**（YAML preset / 定义文件 / 业务壳），模型只能在既有结构里填内容，**不能自己决定结构**。这是 §3.1 表中第 4、5、6、8 行缺失的共同根因。

---

## §4 深挖：核对闭环（最值得借鉴的一段）

### 4.1 Bunny 的核对契约【本地契约 `agent.md:344-388`】

原文要点，逐条列出：

**① 核对对象是「用户会真正看到并使用的东西」，不是「是否存在」。**

> The object of verification is the thing the user will actually see and use, not whether it exists.

**② 两种动作明确不算核对**：

> The first is merely confirming existence: whether the file is there, the commit is there, or the remote branch is correct.
> The second is checking an adjacent but different thing: correct data does not mean the report was written correctly, and the presence of a component in the code does not mean it is visible in the interface.

**③ 核验方法被写死成动作清单**：

> Inspect the deliverable itself: open and read the body of a delivered file; look at the actual appearance of a delivered interface; read the source code to verify code logic; to confirm whether it "works correctly," run it and inspect the real result—reading the source code cannot replace running it.

**④ 结论必须基于实际读到的具体证据**：

> A verification conclusion must be based on specific evidence actually read (a located file section, key value, interface element, or real run output).

**⑤ 不通过 → 退回原任务**，并说明缺什么证据：

> If you have not verified it and cannot provide evidence, you may not record it as passed: use assignment_send (reason: "rework") to send it back to the original task and explain the problem or missing evidence.

**⑥ 退回时必须说清影响范围**（`agent.md:321-327`）：哪些交付物受影响、哪些必须一起改、哪些确实不变——避免「只改一处、其余交付物必然过期」。

**⑦ 轮次上限 3 轮**（`:362`）：验不完就退回，不许在主对话里无限自查。

**⑧ 只有小问题可以直接过**（`:366`）：剩余问题不影响用户使用 → 可以过，但必须记进结论和 outstanding-issues；**用户收到的东西缺失/错误/不可用 → 必须退回**。

**⑨ 通过后记录什么**（`:366`）：`assignment_summary` 记结论、关键证据、文件位置、commit ID、outstanding issues；并检查任务的交付物清单与用户实际要求是否一致（标错角色、漏标交付物、没标角色都要在摘要里纠正）。

**⑩ 核验前提先确认**：如果任务依赖协调者自己提供的前提，**先确认该前提成立**再验结果。

### 4.2 数据层的痕迹【运行时】

`local_runtime_assignment_tasks` 表里：`done_when_json`（派发时带的验收标准）、`review_session_id` / `review_turn_id` / `review_report_key` / `review_summary`（核验会话与结论，且由 CHECK 约束保证四者同生共死）、`completion_summary`（结案结论）。

**即「核对」在 Bunny 里是一等公民实体，不是提示词里的一句话。**

### 4.3 本仓现状：已有雏形，但闸挂错了路

**已有的部分（比想象中多）：**

- **强闸**：`apps/goal/store.py:472-503` `_validate_completion_audit()`——每条 required criterion 必须有 audit 行、result ∈ `{satisfied, satisfied_with_caveat, not_applicable_user_accepted}`、**且至少挂一条 `verification_status == "verified"` 的 evidence**，否则 `ValueError("complete goals require verified evidence")`；
- **verified 的判定是真正外部的**（`apps/goal/store_evidence.py:247-268`）：`artifact_path` 指向的文件真实存在**且 SHA256 与 `artifact_hash` 匹配**（`_artifact_hash_matches`），或 `run_id` 对应目录真实存在；
- **审计行形**（`apps/goal/audit.py:70-97` `rows_for`）按 criterion 合成，`apps/goal/models.py:161-169` AuditRow 落 `goal_audits` 表；
- **结论与证据分离**：EvidenceRecord 带 `verification_status` / `freshness_status` / `confidence` / `caveat` / `contradicts_claim_ids`（`models.py:99-158`）。

**问题一：verified 是字节级完整性，不是内容级正确性。**

SHA256 匹配只证明「文件从我记下它到现在没被改过」，**不证明「文件里的内容是对的」**。Bunny 要的是后者——把报告打开读一遍、确认它真的回答了问题。

对照 Bunny 的第 ② 条：**"correct data does not mean the report was written correctly"**——本仓的 verified 恰恰会在这类情形下给出绿灯。

**问题二（最要紧）：agent 实际可调用的完成路径走弱闸，绕开了强闸。**

| 路径 | 走哪个闸 | 证据 |
|---|---|---|
| agent 调 `complete_goal` 工具 | **弱闸** `complete_lite` | `apps/goal_tools.py:355-360` → `store.complete_lite`；lite 只查「每条 required criterion 至少 1 条 evidence」，docstring 明写 "does NOT require audit rows or verified status"（`apps/goal/store_lifecycle.py:126-128`） |
| CLI `/goal complete`（非 lite） | **强闸** | `interfaces/cli/commands/slash_goal.py:315-336` → mode="auto" → `update_status(COMPLETE, audit=...)` → `_validate_completion_audit` |
| workflow 自动完成（非 lite） | **强闸** | `apps/goal/workflow_hook.py:427-467` → mode="auto" → 同上 |
| `complete_lite` 被直接调用 | 弱闸 | `apps/goal/store_lifecycle.py:115-209` |

**结论不是「强闸没用」**——它在 CLI 与 workflow 路径上确实生效。结论是：**真正由模型自主驱动的那条路径（`complete_goal` 工具）恰好是唯一绕过强闸的路径。** 这正是 Bunny 第 ⑤ 条要防的情况：执行方自己宣布完成，而没有独立于执行方的核验。

> 这条差异**不是缺陷指控**——lite 模式的定位就是「快速研究用」（docstring 自述 "Suitable for quick research and exploratory analysis"）。但它意味着：**当 agent 用 `complete_goal` 结束一个本该被严验的工作时，闸不存在。**

**问题三：没有「退回」路径。**

- ValidationGate 拒绝 → 提案进入 `rejected` 终态（`validation_gate.py:424-430`、`genome_proposals.py:28`），`proposal_service.py:169-177` 只**记录一条 rejected 事件**，不触发重做；
- grep `rejected|refine|revise|retry_proposal|repropose` 在 `kernel/evolution/` 下只命中状态枚举、事件记录与落库分支，**无「退回 + 要求补证据 + 重试」**；
- workflow 的 `max_segments=3` 超限是**收尾**（`stopped_reason="达到最大重规划次数"`），不是**交回执行方**；
- `assignment.report` 的 payload 没有交付物字段，自然也无从「指出哪个交付物不合格」。

**问题四：claim_validator 是「看起来在验、其实没验」的典型。**

这条值得单独看，因为它最接近 Bunny 的核对语义，但**四个条件叠起来让它几乎不生效**：

1. **默认不跑**：`enable_claim_validation` / `strict_claim_validation` 默认均 `False`（`kernel/agent/loop/core.py:469-470`、`loop/spec.py:119-120`、`apps/chat/policy.py:72-73`）；
2. **关键词表默认空**：`DEFAULT_METRIC_KEYWORDS = []`（`kernel/agent/validators/claim_validator.py:31`），业务域须自行 `register_metric_keywords()`；全仓唯一注册点是 `apps/agent_plugins/quant_display.py:54-62`，而它只在 `quant_display.register_all()` 内被调用，后者又只被 `apps/agent_plugins/__init__.py:35-48` 的 `register_all_asset_modules()` 调用——**该函数在 `src/` 内无生产调用点**（已 grep 确认）；
   ⇒ 词表为空 → `total_claims == 0` → `ok=True`、`detail="未检测到指标数字，无需验证"` ⇒ **「全部通过」但一条都没查**；
3. **只查数字、只查关键词附近**：「文件已生成」「已修复该 bug」这类结论完全不进检查面；
4. **「真值」来自同一轮对话**：比对对象是 tool 输出全文，模型早先编的数字可能被匹配上。

**另外 `ValidatorStrategy` 是个空壳**：它把 finalization 换成 `ClaimValidationFinalizationStep`（`kernel/agent/strategy/validator.py:37,40`），而该 step **只写一个标志位** `ctx.metadata["claim_validation_ran"] = True`（`kernel/agent/strategy/custom_steps.py:39-51`，docstring 自陈 "Real call lands in L7"）。真正调用 `validate_claims` 的是**默认** finalization（`kernel/agent/strategy/steps/finalization.py:47-48` → `kernel/agent/loop/endings.py:135-166`）。

⇒ 名叫 "validator" 的 preset，其 "claim_validation on exit"（`validator.py:37`）**是一个 flag，不是检查**。

同理 `apps/goal/validator_registry.py` 的 `ValidatorRegistry`：grep `validator.validate(` 在 `src/` 下仅命中该文件 docstring（`:13`），**生产路径零调用**（已 grep 确认）——一个会被判定 invalid 的 agent 输出，在 run 路径里不会被拦。

### 4.4 与 Bunny 的差距清单（就核对闭环这一段）

| Bunny 有 | 本仓 | 差距性质 |
|---|---|---|
| 核验产出物**内容**（读正文/看外观/读逻辑/真跑） | 只有 SHA256 完整性 + run 目录存在 | **内容级 vs 字节级** |
| 核验对象 = 用户会看到的那个东西 | verified = 任意 artifact_path | **对象未对齐**（Bunny 明确排除「相邻但不同的事」） |
| 核验不通过 → 退回原任务 + 说明缺什么证据 | 无退回路径 | **缺闭环** |
| 退回时说明影响范围（哪些一起改、哪些不变） | 无 | 缺 |
| 核验 ≤3 轮，超限退回 | max_segments=3 但语义是收尾 | 语义错位 |
| 派发时带 `done_when` | 无此字段 | 缺 |
| 交付物 / 证据角色区分 | `assignment.report` 只有 4 字段 | 缺 |
| 核验结论作为一等实体落库 | `goal_audits` 表 + AuditRow（有，但不含「交付物角色」） | 部分有 |
| 核验前提先确认（任务依赖的前提是否成立） | 无对应 | 缺 |

### 4.5 一句话结论

> **本仓的验收机制停在「证据存在且未被篡改」，Bunny 走到「内容是否真的成立，不成立就退回重做」。**
>
> 前者是**存储层的不变式**，后者是**协调层的工作流**。差距的本质不是缺一个校验函数，而是缺**「核验者与执行者分离 + 核验失败可回流」**这两个结构条件。
>
> 而本仓恰好已经具备这两个条件的**物理基础**：`GoalStore` 的 verified 机制证明「外部可验证判定」这条路本仓走得通；`Ticket`/`Assignment` 的存在证明「执行方身份可被寻址」。缺的只是把它们接成闭环。

---

## §5 可借鉴项（观察，非方案）

按「是否已有物理基础」排序：

1. **把 `complete_goal` 的闸从 lite 提到与 CLI 一致**——最小改动，直接堵住「agent 自宣布完成」这一路。**但这是行为变更**（agent 完成任务可能因证据未 verified 而失败），影响面与取舍需要拍板；本仓现状是**有意为之**（lite 明写用于快速研究）。
2. **在 EvidenceRecord 之上加一层「内容核验」**——`verified` 已有的 SHA256 通道旁边，加一个「读正文 + 判定」的可选证据类型（如 `content_verified`），让 criterion 可以被「内容级」证据覆盖。
3. **`done_when` 作为派发契约**——对应 `local_runtime_assignment_tasks.done_when_json`。本仓 `subagent_tool.py` 的 task 参数是自由文本，加一个结构化验收条件字段成本低。
4. **交付物 / 证据角色二分**——对应 Bunny 的 `role="deliverable"` / `role="evidence"`。本仓 `assignment.report` 的 4 字段 payload 加两个数组即可。
5. **协调者轮次上限**——Bunny 的 2 轮/3 轮是提示词约束，本仓若做成代码闸，可挂在 `kernel/gateway/session_controller.py` 的 turn 准入处。
6. **退回路径**——本仓 `Ticket`/`Assignment` 已有「执行方身份」，缺的只是「退回」动作与状态迁移。

**明确不借的**：Bunny 的全部协调逻辑压在一份系统提示词里。本仓 `docs/design/agent-design-arch-not-prompt-research-20261202.md` 已定调「最多环境、最少拐杖」——**把 2 轮/3 轮这类约束做成提示词约定，正是本仓明确要避免的「拐杖」**。若要借 Bunny 的结论，应借它「分离核验者与执行者」的结构，而不是借它的提示词写法。

---

## §6 边界与未验证项

**本文的证据等级：**

- Bunny 侧：`agent.md` 首读曾被截断，后续补读覆盖 `191-202`（methods）、`203-390`（dispatch/tasks/results）、`390-422`（replies/writing）；`001-190`（identity/principles/red_lines/situation/objects/inputs/capabilities）与 `423-616`（task_report/task_links/delivery/ask_user/context_md/memory/continuity）在首读中完整呈现。**§4 引用的核对契约原文全部来自 `agent.md:344-388` 这段完整读取。**
- 官网文档与本机 `agent.md` 可能不是同一构建；本文对二者分别标注来源，未合并表述。
- 本仓侧：§3 表格中标 `file:line` 的结论均为**静态阅读 + grep 命中**，**未运行任何测试**；§3.3 的「蓝图 vs 现状」对照沿用本仓既有调研文档的口径，未重新逐条复核全部设计文档。
- **未做的事**：未修改 MiniMax Code 安装目录与运行时库；未触发任何 Bunny 派发；未验证线上多构建行为；未核验官网 `quick-start.md` 与 `schedules-and-remote.md` 两页的细节。

**已明确证伪/证实的三处怀疑**（本文核心结论所依赖）：

| 怀疑 | 核实结果 |
|---|---|
| `complete_goal` 绕开强闸 | ✅ 证实：`apps/goal_tools.py:355` → `complete_lite`；但 CLI 与 workflow 非 lite 路径确实命中强闸 |
| `ValidatorRegistry` 无生产调用 | ✅ 证实：grep `validator.validate(` 在 `src/` 仅命中 docstring |
| `register_all_asset_modules` 无生产调用 | ✅ 证实：grep 仅命中定义与 `__init__` 导出 |

**同类项目**：官方另有 `docs/code/agents/team`（通用多 Agent 协作能力），与 Bunny 是不同层，本文未展开。

---

## §7 一页速查

| 维度 | Bunny | AgentNodes |
|---|---|---|
| 协调者形态 | 提示词契约（agent.md 600+ 行） | SessionController ✅ / Director ❌ |
| 派发决策 | 协调者自主决定 | 预设驱动（YAML / 定义文件 / 业务壳） |
| 任务隔离 | 完全隔离 + 显式简报 | 完全隔离 ✅ + 无显式简报结构 |
| 事项简报 | context.md 七段，权威可编辑 | 三层（journal/snapshot/render），无权威文档 |
| 自查轮次上限 | 2 轮（派发）/ 3 轮（核验） | 无 |
| 派发带验收标准 | ✅ done_when | ❌ |
| 核验对象 | 用户会看到的东西（内容级） | artifact 存在 + SHA256（字节级） |
| 核验者与执行者 | 分离 | **同一进程同一角色** |
| 核验失败回流 | ✅ 退回原任务 | ❌ |
| 交付物/证据角色 | ✅ 显式二分 | ❌ |
| 硬约束落点 | 提示词 | **代码门禁**（本仓更强） |
# Reason Network 可借鉴设计落位（只借设计，不立项）

> **性质**：**判断层（落位设计）**——把外部项目的三条可借鉴设计落到本仓的
> **具体文件、具体位置、具体触发条件**。**不含事实重述**——事实见
> [`reason-network-p2p-agent-messaging-research-20261207.md`](./reason-network-p2p-agent-messaging-research-20261207.md)
> （§1 项目定位 / §3 投递三档 / §4 安全模型）。
> **上位决策**：同文档 §9「决策记录：只借设计，不立项（2026-12-08）」——
> 不引入 Reason Network、不新建「跨机寻址」能力项、不新增 A 项或阶段。
> **本文的定位**：把 §5.3 的三条「待用参考」**具体化到落点**，供后续相关工作
> 发生时**直接照此执行**，不必重新推导。
> **约束来源**：`.rules/rules.md` R-001（四层单向依赖）、
> `AGENTS.md` 原则 2/3（简洁优先、精准修改）、
> [`agent-spine-roadmap-20261202.md`](./agent-spine-roadmap-20261202.md)（阶段顺序）、
> [`agent-capability-gap-closure-plan-20261129.md`](./agent-capability-gap-closure-plan-20261129.md)（A9/A11 条件）。
> 核验时间：**2026-12-08**，本仓现状结论均对当前 HEAD 实测。

---

## §0 一句话结论

**三条设计里，D1（被动采集活动状态）本仓底座已比外部更完整、只缺「对外可见的
活动视图」；D2（投递层级分档）本仓语义散在四处、缺一个统一标签；D3（禁广播）
本仓当前不存在该失败模式、只需在工具契约层预先堵死。**

三条都**不预建基础设施、不单独立项**——各自绑定一个**触发条件**
（A9 外部 client / A11 远程 / 引入寻址类工具），条件不成立就不动。

---

## §1 判断方法：为什么不是「照抄功能」

外部项目最值钱的是**跨机寻址层**（iroh P2P + 名册签名 + 端到端加密 + 中继），
但那一层是**另一个产品形态**（常驻 Rust daemon、自带 SQLite 状态目录与身份体系、
默认走商业基础设施），与本仓「pip 安装的 Python 框架」不匹配——理由见调研 §9.1，
**不重复论证**。

所以本文只处理**「语义可移植、无需新基础设施」**的部分。筛选轴：

| 轴 | 判据 | 结论 |
|---|---|---|
| **本仓是否已有底座** | 有 → 只需接线；无 → 新建子系统 | D1 有（todo/title 是一等公民）、D2 有（语义散在四处）、D3 无需（无失败模式） |
| **是否与本仓核心价值冲突** | 会不会削弱「机器可证 / 事件可回放 / 可复现」 | 三条都不冲突——D2 反而让投递语义可被断言 |
| **触达面是否真实** | 本仓当前真的会有这个调用面吗 | D1/D2 需 A9/A11 触发；D3 需引入寻址类工具才成立 |

**贯穿三条的纪律**：借的是**语义**，不是**机制**。任何一条的落点都必须是
「给已有机制加一个标签 / 一条查询 / 一个参数约束」，**不得**新增常驻进程、
新增网络层、新增第二套存储。

---

## §2 落位设计（逐条）

### D1 被动采集活动状态——「在干什么」不靠 Agent 上报

**外部机制（事实见调研 §1.3）**：Reason Network 不要求 Agent 主动汇报，
而是去读各家 Agent 本来就落盘的痕迹（Claude Code 的 `ai-title` 转录条目 +
TodoWrite 任务目录、Codex 的线程索引 + `update_plan`、Gemini 的 `write_todos`、
Cursor 的 `todo_write`、opencode 的会话标题与 todos）。

**本仓现状——底座比外部更完整，缺的只是「对外可见」**：

| 本仓已有 | 位置 |
|---|---|
| todo 是一等公民事件类型 | `src/agentnodes/kernel/events/event_v2.py:172`（`TODO_UPDATED = "todo_updated"`） |
| todo 工具直接发事件 | `src/agentnodes/kernel/agent/builtin_tools/todo_tools.py:207`（`emit_event("todo_updated", ...)`） |
| todo 快照进上下文 | `src/agentnodes/kernel/agent/context/providers.py:161`（`TodoContextProvider`，产出 `kind="todo"` 贡献） |
| 上下文装配点 | `src/agentnodes/kernel/gateway/singleton.py:264`（`hub.register(TodoContextProvider())`） |
| 标题自动生成 | `src/agentnodes/kernel/session/service.py:408`（`auto_title_session`，首个用户消息起标题） |
| 标题落库 | `src/agentnodes/kernel/session/db.py:78`（`title TEXT NOT NULL DEFAULT '新会话'`） |

**差距不是「缺采集」，是「缺目录类消费者能读到的一行摘要」**：

- `reader.list_sessions` 的 SELECT 只有 `id, title, created_at, updated_at`
  （`src/agentnodes/kernel/session/reader.py:57`）——**没有忙闲、没有 doing**。
- MCP 侧更窄，只吐 `id` + `title`（`src/agentnodes/interfaces/mcp/server.py:368`）。
- `TodoStore` 是**进程内内存**（`src/agentnodes/kernel/agent/builtin_tools/todo_tools.py:29-37`，
  类注释明写 “In-memory only for now; not persisted to disk (a server restart drops the lists)”）
  → **重启后活动视图会空窗**。`todo_updated` 是事件类型
  （`src/agentnodes/kernel/events/event_v2.py:172`），但**当前没有读路径把它还原成
  目录字段**：会话库无 todos 表、`reader.list_sessions` 的 SELECT（`reader.py:57`）
  里也没有它，没有对应的投影落点。

**借鉴点**：不新增上报接口。本仓的 todo/title **已经是事实来源**；缺的只是把它们
**聚合成一行的 doing + 忙闲**，供目录类消费者读。

**落点（三处，都不新建子系统）**：

1. **读侧一行 doing——查询后聚合，不进 SQL**：todo 只存在于**进程内存**
   `TodoStore`（`src/agentnodes/kernel/agent/builtin_tools/todo_tools.py:29-37`），
   会话库里**没有 todos 表**（`src/agentnodes/kernel/session/db.py` 的 CREATE TABLE
   只有 sessions / messages / message_parts / attempts / permission_requests）——
   因此**不能**在 `reader.list_sessions` 的 SELECT（`reader.py:57`）里派生列。
   正确落点是**查询后聚合**：取到行后按 session id 从 `TodoStore` 取快照，
   用 `_format_todos_snapshot`（`todo_tools.py:64`）渲染——与
   `TodoContextProvider`（`kernel/agent/context/providers.py:161`）**同一 formatter**，
   **杜绝第二套渲染口径**。`kernel/session` → `kernel/agent` 的跨模块引用已有先例
   （如 `kernel/session/service.py:25`），**不新增接缝**。
2. **忙闲复用既有枚举**：用 `AgentStatus`（`src/agentnodes/kernel/swarm/types.py:26`，
   已有 PENDING / RUNNING / SUCCESS / ERROR / SKIPPED / AWAITING 六态）
   **派生**，**不新造状态枚举**。
3. **MCP 侧按需暴露**：`list_sessions` 的 payload（`src/agentnodes/interfaces/mcp/server.py:368`）
   是否加 doing —— 属**阶段 3 工具面**的取舍（该工具当前 schema 为 `{"type":"object","properties":{}}`，
   零参数、schema 成本低，加字段不涨参数面）。

**独立议题（不与本条捆绑）**：`TodoStore` 内存态导致重启丢 todo。若要做跨重启的
活动视图，需要单独决定持久化位置（事件日志 / 独立表 / 文件）——**那是存储设计决策，
不在本条范围内**，本文只记录该缺口的事实位置。

**触发条件**：本条**可独立于跨机需求落地**（是单机内的读侧扩展），
但优先级取决于是否有人要消费「会话在做什么」——当前没有已知消费者，
故**按需触发、不预建**。

---

### D2 投递层级分档——「你这一档是什么」要由会话自己宣告

**外部机制（事实见调研 §3）**：每个会话宣告自己能被怎样投递——
`push`（会话中途注入，**能唤醒空闲会话**）/ `turn`（下次工具调用或回合结束时注入，空闲则等人 prompt）
/ `pull`（只能主动来取）。发送方据此预判「这封信会不会被看到」。

**本仓现状——分档语义散在四处，没有统一标签**：

| 机制 | 位置 | 它管的其实是 |
|---|---|---|
| swarm fan-out | `src/agentnodes/kernel/swarm/runtime.py:219`（`mode="t1", max_parallel=self._max_workers`） | 同进程线程池并发 |
| ExecutorBridge | `src/agentnodes/kernel/runtimes/executor_bridge.py:118` | **常驻子进程池**，四通道 dispatch / events / cancel / **heartbeat**（`:6-8`） |
| 会话并发三件套 | `CapacityGate` `gateway/capacity.py:72` · `SessionExecutionLease` `gateway/session_lease.py:49` · `FenceToken` `gateway/fencing.py:23` | 同机资源准入、租约、fence |
| fork 忙碌检查 | `src/agentnodes/kernel/session/service_fork.py:137`（`busy_check: Optional[Callable[[], None]]`） | 注入式忙碌探测 |

**差距**：每个机制各自定义「忙」怎么办，**没有一个跨机制统一的投递语义标签**。
外部的贡献不是「多一个通道」，而是把「投递可达性」变成**会话侧自己宣告的契约**。

**借鉴点**：投递语义应**显式化为一个标签**，且只能由**会话侧**产生
（只有会话知道自己能不能被唤醒）；投递方**问**，不自己猜。

**落点（两条，都不新建投递机制）**：

1. **tier 由既有状态派生，不独立设字段**：`AgentStatus.AWAITING`
   （`src/agentnodes/kernel/swarm/types.py:26`，注释即「approval gate: execution paused, waiting for user」）
   **已经是 turn 档的特例**——执行暂停等人 prompt。tier 可由 status 映射得出，
   **避免与既有枚举双写**（双写必然漂移）。
2. **被拒时的退档语义要与既有闸对齐**：若将来做跨进程投递
   （ExecutorBridge 的 dispatch 通道已就位），投递方被 `CapacityGate` /
   `FenceToken` 拒绝时**退到 pull 档（可查）**，而不是排队硬塞——
   这与「capacity 拒绝 = 立刻可观测的失败」一致，也符合本仓「拒绝调用无副作用」的纪律。

**触发条件**：**需要真的有跨进程 / 跨机投递面**时才落位——
即 [`agent-capability-gap-closure-plan-20261129.md`](./agent-capability-gap-closure-plan-20261129.md)
的 **A9**（Skills 与外部 MCP client，「P1/按需」）或 **A11**（条件性平台扩展，
「P2/条件立项」）触发时。**现在不落**——本仓当前所有投递都在同进程内，
同进程内不需要分档。

---

### D3 宽泛地址只许真人发——把群发堵在工具契约层

**外部机制（事实见调研 §4.3）**：Agent 发往 `*`、`person/*`、`repo:`
这类宽泛地址的消息**在发出前就被拒绝**；只有终端前的真人能用它们。
外部的推理是：Agent 广播 = 骚扰 + 循环 + 权限扩散。

**本仓现状——该失败模式当前不存在**：

- 37 份 swarm preset 的 fan-out 目标是 **YAML 静态拓扑**写死的
  （`src/agentnodes/kernel/swarm/types.py:94` `SwarmPreset`，
  `agents: list[AgentCall]` `:109` + `dag`），
  **不是运行时由 LLM 现场选的收件人**。
- 本仓**没有任何「让 Agent 选收件人」的寻址工具**（MCP 侧 12 个工具实测：
  `add_memory` / `get_swarm_status` / `list_sessions` / `list_skills` /
  `list_swarm_presets` / `read_document` / `run_swarm` / `search_memory` /
  `search_messages` / `skill` / `webfetch` / `websearch`——**无一有收件人参数**）。
  仓内确有 `send_message`，但它是**聊天入口**而非寻址工具：
  `src/agentnodes/kernel/session/service_queue.py:33` 的签名是 `session_id` + `content`
  （会话是**已知目标**，不是被选出来的），且**不在 MCP 工具面内**。

**差距**：无当前差距。**但将来若有**——一旦引入「让 Agent 选收件人」的工具
（A9 的外部 client、或任何 `send_*` 类工具），群发就变成可能。

**借鉴点**：**在工具契约层堵死**，而不是运行时靠策略拦：
收件人参数**只允许枚举具体目标**，不提供通配符，也不提供 `repo:` 这类前缀寻址。

**落点**：

- 与本仓既有纪律一致——fan-out 永远来自 **YAML（人写的）**，不是 LLM 现场编的。
  这条纪律在引入寻址类工具时**保持**即可。
- 具体形态：新增任何寻址/投递类工具时，其 schema 的收件人参数
  **不接受通配或前缀**，由**工具面**（阶段 3）统一把关，而不是每个工具各写一遍。

**触发条件**：**引入寻址类工具时**（与 D2 大概率同时触发）。现在不动。

---

## §3 明确不做的（边界）

| 不做 | 理由 |
|---|---|
| 引入 Reason Network 作为依赖 / 服务 | 形态不匹配：常驻 Rust daemon + 自带身份与商业基础设施 ≠ pip 安装的 Python 框架（调研 §9.1） |
| 自建跨机寻址层（iroh P2P / 名册签名 / 端到端加密 / 中继） | 位置不对：A11 是「P2/条件立项」「未立项不纳入基础里程碑」（能力清单） |
| 新增 A 项（能力清单）或新阶段（路线图） | 2026-12-08 决策：只借设计，不立项 |
| 为 Agent 间投递新增常驻进程 / 第二套存储 | 违反 AGENTS.md 原则 2（简洁优先）：三条落点都是「给已有机制加标签/查询/约束」 |
| 把 doing / tier 做成新的持久化体系 | 那是独立存储设计议题（D1 已记录缺口位置），不随本文捆绑 |

---

## §4 落位时机总表

| 设计 | 落点（一句话） | 触发条件 | 现在做吗 |
|---|---|---|---|
| D1 被动采集活动状态 | `reader.list_sessions` 加派生 doing（复用 `_format_todos_snapshot`）；忙闲由 `AgentStatus` 派生 | 出现「会话在做什么」的消费者 | **不预建**，按需 |
| D2 投递层级分档 | tier 由 `AgentStatus`（含 `AWAITING`）派生；被 capacity/fence 拒时退 pull 档 | A9 或 A11 触发（真有跨进程/跨机投递面） | **不做** |
| D3 禁广播 | 寻址类工具的收件人参数不接受通配/前缀（工具面统一把关） | 引入寻址类工具 | **不做** |

---

## §5 与既有路线图 / 能力清单的关系

- **阶段 3（工具面：检索 + 按需装载）**
  （[`agent-stage3-tool-surface-plan-20261204.md`](./agent-stage3-tool-surface-plan-20261204.md)）：
  D3 的「收件人参数不接受通配」属工具契约层，天然归阶段 3 把关；
  D1 的 doing 是否进 `list_sessions` payload 也由阶段 3 的工具面取舍决定
  （该工具当前零参数、schema 成本低）。
- **阶段 6（规模化与真机）**：D1 的跨重启活动视图若要成立，落在这里讨论更合适
  （前提是 `TodoStore` 持久化议题先有决策）。
- **A9（外部 MCP client，「P1/按需」）与 A11（条件性平台扩展，「P2/条件立项」）**：
  是 D2 / D3 的**触发条件**，不是它们的归属。两者都要求「先有真实用户场景与
  独立威胁模型」，本文不构成任何一方的启动依据。

---

## §6 诚实边界

- 本文所有「本仓现状」断言均带 `file:line`，可复核；核验于 2026-12-08 HEAD。
- MCP 工具 12 个是**实测**（构造 `MCPServer` 并调用 `register_default_tools()` 后枚举），
  非读文档推断。
- D1 的 `TodoStore` **重启丢数据**是既有事实（类注释自述），
  本文**只记录缺口位置**，不决定持久化方案。
- 本文**不授权任何实现**。三条落点均需各自触发条件成立、且按
  [`.rules/rules.md`](../../.rules/rules.md) §2.4 的提交前清单执行后，
  才可动工。

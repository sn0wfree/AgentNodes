# 代码逻辑与架构审查（2026-12-13）

> 性质：**调研 + 实施设计（方案）**。只读审查，未改任何代码；本文件是后续修复批次的依据（R-012 先文档后代码）。
> 基线：分支 `refactor/session-lifecycle-kernel`，HEAD `30ac64c5`，工作树干净（仅一个来源不明的未跟踪文件 `_tmp_msgs.txt`，未动）。
> 规模：`src/agentnodes` 486 个 Python 文件（约 10.6 万行）；前端 `webui/frontend/src` 336 个 ts/tsx（约 5.7 万行）。

## 1. 一句话结论

10138 条测试全绿、覆盖率 89.9%，但本轮查出 **2 条 P0、约 35 条 P1**（其中 23 条主会话已读代码确认）。它们能长期存在，不是因为测试少，而是四类系统性缺口：

1. **安全边界靠约定而不靠结构**：每个接线点自己决定挂不挂权限，漏一个就是一个洞。
2. **同一机制写了多份并已漂移**：读会话历史有三份实现，其中生产主路径的方向是反的。
3. **机制写了但没接线**：人工介入挂起、压缩预算截断、模型目录缓存过期、held-out 闸，都在代码里，都不生效。
4. **保障体系自身多处 fail-open**：门禁在几种常见条件下静默放行。

## 2. 方法与置信度口径

- **三步**：只读 AST 探针定位可疑点 → 14 个只读切片审查（后端 12 片 + 门禁/CI + 前端）→ 主会话逐条独立复核。
- **标记**：**已复核** = 主会话读完整条调用链；**部分复核** = 主会话读了关键代码，其余环节采信审查 agent；**agent 报告** = 仅审查 agent 的结论，主会话未复核。
- 全部结论来自静态阅读，**没有任何一条上机复现**。安全类条目建议在阶段 0 用钉子先复现。
- 既有的 20 多份审查文档已先行提炼（16 组开放问题、20 多项已否决方案），已知项与已否决项不重复报，见 §11 与 §10。

## 3. P0（均已复核，同在工具权限层）

### P0-1 子 agent 完全绕过权限判定 ✅ 已修复（2026-12-28 复核）

- `AgentExecutor` 直接构造 AgentLoop（`src/agentnodes/kernel/agent/plugins/executor.py:413-423`），整个文件与 `src/agentnodes/kernel/agent/builtin_tools/subagent_tool.py` 里没有任何权限接线。
- AgentLoop 的默认行为是「没给 evaluator 就不检查」（`src/agentnodes/kernel/agent/loop/core.py:805-807`）。
- 工具入口（`src/agentnodes/kernel/agent/tools/core.py:673-674`）只在 evaluator 非空时才走权限闸。
- **场景**：用户为父 agent 的 `task` 工具批准一次之后，子 agent 的 shell 与写文件调用不再经过任何规则；提权、`.env`、自我配置的 hard_deny 全部失效。
- **修法**：子 agent 继承父 loop 的 evaluator 与 gateway；工厂层在生产路径缺 evaluator 时报错，而不是静默为空。
- **复核（2026-12-28）**：✅ 已修复（`7a0a0c73`）。`src/agentnodes/kernel/agent/builtin_tools/subagent_tool.py:293-302` 父 evaluator 缺失时 fail-closed；`:447-450` 传 `LoopSpec(permission=PermissionSpec(...))`；`src/agentnodes/kernel/agent/plugins/executor.py:35,396-398` 将 `spec` 转发给 AgentLoop。

### P0-2 grep 能读凭据文件 ✅ 已修复（2026-12-28 复核）

- `grep` 在「纯读自动放行」名单里（`src/agentnodes/kernel/permission/evaluator.py:106-116`）。
- 目标提取不认识 grep 与 list，路径类 hard_deny 因此永远看不到路径（`src/agentnodes/kernel/permission/evaluator.py:790-806`）。
- grep 对根目录不做白名单校验，也不排除凭据文件（`src/agentnodes/kernel/agent/builtin_tools/grep_tools.py:82`）。
- **场景**：`grep {"pattern": "KEY", "glob": ".env"}` 读出密钥。2026-11-11 修掉的「read .env」被同义工具旁路。
- **修法**：读类工具统一走路径作用域校验并拒绝凭据文件名；目标提取按工具声明的路径参数泛化。
- **复核（2026-12-28）**：✅ 已修复（`7a0a0c73`）。`src/agentnodes/kernel/agent/builtin_tools/grep_tools.py:132-142` 工作区 containment；`:193-210` 逐文件 read 权限判定（DENY 跳过 / ASK 拒绝）；`src/agentnodes/kernel/permission/evaluator.py:899-900` grep 目标取 `path`；`src/agentnodes/kernel/permission/schema.py:146-147` `.env`/`.env.*` hard deny。

## 4. P1（已复核 / 部分复核）

| 编号 | 问题 | 位置 | 置信 | 状态（2026-12-28 复核） |
|---|---|---|---|---|
| P1-01 | 长会话给 LLM 的历史取**最旧** 100 条。数据库直读路径早已修成最新 N，投影路径漏修；压缩只加标记不删旧消息，会话总消息超过 100 即触发 | `src/agentnodes/kernel/session/service_attempt.py:252`、`src/agentnodes/kernel/session/projector.py:305-308`、`src/agentnodes/kernel/session/store.py:119-126` | 已复核 | ✅ 已修复（2026-12-29） |
| P1-02 | 已吊销的 token 可经查询串换新：版本补检只看请求头，而中间件接受查询串里的 token | `src/agentnodes/interfaces/api/routers/auth.py:138-158`、`src/agentnodes/interfaces/api/middleware.py:85-101` | 已复核 | ✅ 已修复（批 4，2026-12-29） |
| P1-03 | 权限闸另有两个放行口子：工具调用 id 为空时需审批的工具直接执行；evaluator 构造失败即完全不设防 | `src/agentnodes/kernel/agent/tools/core.py:809-817`、`src/agentnodes/kernel/gateway/singleton.py:115-120` | 已复核 | ✅ 已修复（1-2，2026-12-28） |
| P1-04 | Windows 上 `.ENV`、`.env.`、`.env ` 不命中 hard_deny（匹配纯大小写敏感） | `src/agentnodes/kernel/permission/evaluator.py:800-811`、`src/agentnodes/kernel/permission/evaluator.py:955-970` | 已复核代码链，未上机 | ✅ 已修复（1-3，2026-12-28） |
| P1-05 | 网页抓取工具无条件关闭证书校验并跟随重定向；权限层只对原始 URL 里的元数据地址字面量做 hard_deny，重定向到内网可绕过 | `src/agentnodes/foundation/web/fetch.py:100-135`、`src/agentnodes/kernel/permission/schema.py:148` | 已复核 | ✅ 已修复（1-4，2026-12-28） |
| P1-06 | 引擎主循环没有 try/finally：取消时跳过收尾、后置钩子与 done 事件 | `src/agentnodes/kernel/agent/loop/engine.py:642-734` | 已复核 | ✅ 已修复（2-2，2026-12-29） |
| P1-07 | 续跑标志置 True 后全仓无清除点，判定器读到即续跑 | `src/agentnodes/kernel/agent/loop/engine_adapters.py:179`、`src/agentnodes/kernel/agent/policy/deciders.py:297-304` | 标志读写已复核；控制流后果部分复核 | ✅ 已修复（2-2，2026-12-29） |
| P1-08 | 流式响应在结束理由处直接返回，其后的用量帧被丢弃 | `src/agentnodes/foundation/llm/openai_client.py:547-580`、`:692-725` | 客户端已复核；消费侧后果部分复核 | ✅ 已修复（2-3，2026-12-29） |
| P1-09 | 非流式入口不捕获传输层错误，流式入口却捕获并重试，四个入口行为分叉 | `src/agentnodes/foundation/llm/openai_client.py:1123-1140`、`:1186-1203` | 已复核 | ✅ 已修复（2-3，2026-12-29） |
| P1-10 | 失败被记成成功，三处：swarm 层边界中断后成功标志仍按已执行子集计算；工作流因步骤失败停止却写 completed；goal 运行器仅凭成功标志置 completed | `src/agentnodes/kernel/swarm/runtime.py:161-181`、`src/agentnodes/kernel/workflow/executor.py:315-330`、`src/agentnodes/apps/goal/workflow.py:641-650` | 已复核 | ✅ 已修复（2-4，2026-12-29） |
| P1-11 | 完成目标的接口不传审计行，而完成闸要求每个必需 criterion 都有审计行，outcome=complete 必然 400 | `src/agentnodes/interfaces/api/routers/goal.py:233-291`、`src/agentnodes/apps/goal/store.py:485-489` | 已复核 | ✅ 已修复（2-4，2026-12-29） |
| P1-12 | 网关单例是无锁的「先检查后构造」，并发首调可产生两个实例 | `src/agentnodes/kernel/gateway/singleton.py:77-79` | 部分复核 | ✅ 已修复（批 3，2026-12-29） |
| P1-13 | 工具重试的异常类过宽（含值错误、类型错误、键错误），且对所有工具不分读写重试，非幂等副作用可重复 | `src/agentnodes/kernel/agent/tools/core.py:91-95` | 已复核 | ✅ 已修复（批 3，2026-12-29） |
| P1-14 | 定时任务手动运行：任务在 store 的上下文管理器块内创建，协程执行时 store 已关闭，接口却返回已派发 | `src/agentnodes/interfaces/api/routers/schedule.py:206-208` | 部分复核 | ✅ 已修复（89f16b04） |
| P1-15 | server 模式下 autoresearch 任务在 async 函数里同步等待子进程，冻结 API 主循环最长 1 小时 | `src/agentnodes/apps/scheduled_research/executor.py:288-293` | 部分复核 | ✅ 已修复（2-6，2026-12-29） |
| P1-16 | held-out 闸恒过：生产接线没传提案应用器（held-in 一侧传了），候选跑的是未改动的配置 | `src/agentnodes/interfaces/rsi_wiring.py:354-357`、`:429-455` | 部分复核 | ✅ 已修复（2-6，2026-12-29） |
| P1-17 | TUI 多轮对话零历史：发往网关的请求载荷只有当前文本 | `src/agentnodes/kernel/gateway/entry_adapters.py:97-119`、`src/agentnodes/interfaces/cli/tui/session.py:237-256` | 载荷已复核；控制器侧部分复核 | ✅ 已修复（2-5，2026-12-29） |
| P1-18 | TUI 里带工作流的目标命令在运行中的事件循环上调用 asyncio.run，必然抛错（两个切片独立得出） | `src/agentnodes/interfaces/cli/commands/slash_goal.py:31-43` | 部分复核 | ✅ 已修复（批 3，2026-12-29） |
| P1-19 | 选 Ollama 的用户每次启动都被引导向导拦截：无密钥时不写 .env，而自动向导只看 .env 是否存在 | `src/agentnodes/interfaces/cli/onboard.py:1016-1023`、`src/agentnodes/interfaces/cli/_auto_onboard.py:58-73` | 部分复核 | ✅ 已修复（批 3，2026-12-29） |
| P1-20 | 永久权限规则是进程级全局：规则无属主字段，写入单一全局规则文件并即时注入进程级 evaluator | `src/agentnodes/kernel/permission/approvals.py:394` | 已复核（仅多用户部署受影响） | ✅ 已修复（批 5，2026-12-29） |
| P1-21 | 修改全局 LLM 配置的接口没有管理员校验，任意登录用户可改 base_url 与 API key | `src/agentnodes/interfaces/api/routers/system.py:413-417` | 已复核（仅多用户部署受影响） | ✅ 已修复（批 4，2026-12-29） |
| P1-22 | 列出目标的接口不做会话归属校验 | `src/agentnodes/interfaces/api/routers/goal.py:143-147` | 部分复核 | ✅ 已修复（批 4，2026-12-29） |
| P1-23 | 重规划环节的判定读「最后一个决策」；评估器不在环内时旧决策永不刷新，每轮重跑全部计划步骤 | `src/agentnodes/kernel/workflow/graph_compiler.py:162-200` | 部分复核 | ✅ 已修复（批 3，2026-12-29） |

## 5. P1（agent 报告，未复核）

- **工作流**：用户拒绝审批后新计划仍被执行；内置模板的审批门排在计划步骤之后；计划步骤的节点分派错误未捕获，run 永久停在 running；从库恢复的方法零生产调用方，重启后 awaiting 的 run 永久卡死（零调用方已由主会话 grep 确认，见 `src/agentnodes/kernel/workflow/executor.py:133`）；运行器全同步且无取消通道。
- **进化域**：提案应用器失败被当成「无需应用」，验证自证通过；「连续 3 次失败回滚」因闸每个 cycle 重建而不可达；候选 overlay 占进程级全局槽，评测期间生产流量可能读到未批准的配置。
- **网关**：会话控制器的 per-turn 覆盖字段是共享实例状态，并发时串请求；关闭 shell 工具的开关漏了后台命令工具。
- **TUI**：turn 期间整个界面冻结且无有效取消；模型回答含 `[/x]` 类序列时 TUI 崩溃。
- **API**：chat、goal、permission、schedule、workflow 五组路由在 async 端点直调阻塞 sqlite。
- **CLI**：初始化覆盖时删除的目录由配置路径推导且吞掉错误。

## 6. P2（已复核）

| 编号 | 问题 | 位置 |
|---|---|---|
| P2-01 | 会话队列消费者对读库调用没有异常处理：出错时该条消息已被取走，静默丢失，attempt 永留非终态 | `src/agentnodes/kernel/session/service_queue.py:310-417` |
| P2-02 | SSE 遇 404 自动重建会话行时，属主取「全库会话最多的用户」而非请求者 | `src/agentnodes/kernel/session/db.py:818-830` |
| P2-03 | 草稿 upsert 不校验属主，可覆盖他人草稿（读隐藏、删拒绝，三者不对称） | `src/agentnodes/interfaces/api/routers/workflow.py:484-500` |
| P2-04 | CORS 中间件在鉴权中间件内层，跨域预检请求必然 401 | `src/agentnodes/interfaces/api/app.py:269-281` |
| P2-05 | 首启管理员随机密码明文落盘；日志提示的路径与实际写入路径不一致 | `src/agentnodes/interfaces/api/user_db.py:290-317` |
| P2-06 | Stop hook：进程被杀后锁残留，最长 30 分钟静默跳过门禁；git 失败时放行；触发面只认 src 与 tests | `scripts/zcode_batch_gate_hook.py:34-43` |
| P2-07 | batch_gate 有 11 个步骤「脚本不存在即跳过并返回 0」；可选的图审计步 label 与赋值合并成一行 | `scripts/batch_gate.cmd:252-256`、`scripts/batch_gate.cmd:560` |
| P2-08 | 12 处硬编码数据目录名绕过路径配置；规则 R-005 写「禁止硬编码」，门禁注释写「散落各处是正常的」 | `src/agentnodes/interfaces/api/auth_tokens.py:76`、`scripts/arch/check_path_literals.py:49-57` |
| P2-09 | API router 之间互相 import 私有函数，HTTP 层反向依赖 CLI 命令模块 | `src/agentnodes/interfaces/api/routers/system.py:426-430` |
| P2-10 | 会话浏览读取取最旧 N 条；TUI 恢复会话时取最旧 20 条 | `src/agentnodes/kernel/session/reader.py:124-129` |
| P2-11 | 后台进程模块在 import 期解析环境变量，非法值使整个进程无法启动 | `src/agentnodes/foundation/utils/bg_proc.py:31-33` |
| P2-12 | shell 超时只杀 shell 进程，孙进程成为孤儿；输出无上限 | `src/agentnodes/kernel/agent/builtin_tools/shell_tools.py:125-141` |
| P2-13 | 工具重试常量在两个模块各定义一份，其中一份零引用；默认重试策略与常量靠一个标志并存 | `src/agentnodes/kernel/agent/loop/core.py:82-83` |
| P2-14 | TUI 里以「停」开头的消息被静默吞掉，既不发送也不回显 | `src/agentnodes/interfaces/cli/tui/session.py:141-148` |
| P2-15 | 前端：错误边界组件从未挂载；401 直接整页跳转、从不调用刷新端点；生成的类型文件零引用 | `webui/frontend/src/api/client.ts` |

## 7. 架构主题（跨切片）

| 主题 | 证据 | 方向 |
|---|---|---|
| 权限与路径边界不在基座层 | P0-1、P0-2、P1-03、P1-04 同根；路径白名单只接在 read/write/edit 上，list、grep、后台命令各自为政 | 把强制点移到工具执行信封层 |
| 失败与中断没有统一终态 | P1-10 三处；另有工作流超限停止也落 completed | 定义带「提前停止」标志的结果契约，禁止仅凭成功标志推断完成 |
| 多份实现已漂移 | 读历史三份（P1-01、P2-10）；SQLite 建连三套 PRAGMA 各异；LLM 四入口（P1-08、P1-09）；重试散在六层（P1-13、P2-13）；slash 路由表三份；golden 评测装配三处 | 先修漂移的，用一致性测试钉住，不做大统一 |
| 写了没接线 | 人工介入挂起子系统约 250 行零消费，而真实审批用阻塞等待实现；TUI 事件路由层 400 多行零生产调用；前端约 3000 行调用已删端点；另有 56 个零引用的顶层函数候选 | 接线或删除二选一；删除按 R-020 放最后 |
| 进程级单例隐含单线程假设 | 网关单例（P1-12）、会话控制器 per-turn 状态、基因组 overlay 槽、提示词构建器缓存 | 加锁，或把 per-turn 状态改为显式传参 |
| 保障体系 fail-open | P2-06、P2-07；覆盖率门禁在基线缺失、日志陈旧、CI 无覆盖步三种情况下都不拦；layer 门禁静默跳过未登记文件 | 逐个改 fail-closed，并加一条「守卫在岗」的元检查 |

## 8. 实施计划

**通则**

- 每批路径限定、单独提交（R-013），回滚方式统一为 `git revert` 该提交。
- 每条修复先有钉子：`xfail(strict=True, raises=AssertionError)`，用真实调用形态写（R-010、R-018）；修完 XPASS 即摘标。
- 改变行为的批次（1-3、2-1、2-4）回滚时，对应钉子恢复为 xfail。
- §5 的 agent 报告条目在写钉子的过程中自然完成复核：写不出红钉子的即被证伪，从清单划掉。

| 阶段 | 批次 | 内容与涉及文件 | 验收标准 |
|---|---|---|---|
| 0 定基线 | 0-1 | 新增钉子测试文件（按权限 / 会话与循环 / 接口与配置拆三份），每条对应 §3、§4、§5 的一个编号 | 新增用例全部 xfailed、0 failed、0 XPASS |
| 1 权限与网络边界 | 1-1 | 子 agent 继承父 evaluator 与 gateway；子 loop 使用过滤后的注册表。文件：`kernel/agent/plugins/executor.py`、`kernel/agent/builtin_tools/subagent_tool.py` | 父规则 deny 时子 agent 的 shell 被拒 |
| | 1-2 | 两个放行口子改拒：空工具调用 id、evaluator 构造失败。文件：`kernel/agent/tools/core.py`、`kernel/gateway/singleton.py` | 对应钉子转绿 |
| | 1-3 | 路径边界统一：工具声明路径参数；目标提取泛化；Windows 归一化；list、grep、后台命令走白名单；读类工具拒绝凭据文件名。新增门禁：带路径参数却未声明的工具即红 | `grep` 读 `.env` 被拒；`list` 绝对路径被拒；注入一个未声明的工具，门禁红（R-019） |
| | 1-4 | 网络出口：去掉 `verify=False`；逐跳跟随重定向并校验最终 URL 与解析出的 IP | 重定向到内网或元数据地址被拒 |
| | 1-5 | 多用户隔离（取决于裁决 D1）：P1-02、P1-20、P1-21、P1-22、P2-02、P2-03 | 对应钉子转绿 |
| 2 静默丢数据与错误结果 | 2-1 | 历史取最新 N；三份读取收敛为一个窗口策略函数；TUI 恢复取最近 N。文件：`kernel/session/projector.py`、`kernel/session/store.py`、`kernel/session/reader.py` | 101 条消息的会话，历史含最新一条 |
| | 2-2 | 出口收尾：引擎主循环加 finally（幂等）；续跑标志读后清除；队列消费者异常处理。文件：`kernel/agent/loop/engine.py`、`kernel/agent/loop/engine_adapters.py`、`kernel/agent/policy/deciders.py`、`kernel/session/service.py` | 取消后仍发收尾事件；读库出错时消息不丢、attempt 标 failed |
| | 2-3 | LLM 入口：读到用量帧；非流式捕获传输错误；异步流式走适配器的流选项。文件：`foundation/llm/openai_client.py` | 流式调用有 token 计量；四入口对同一错误抛同一异常 |
| | 2-4 | 终态口径：中断与失败不再记为 completed；完成目标接口改走完成策略。文件：`kernel/swarm/runtime.py`、`kernel/workflow/executor.py`、`apps/goal/workflow.py`、`interfaces/api/routers/goal.py` | 三处钉子转绿 |
| | 2-5 | TUI 携带历史。文件：`kernel/gateway/entry_adapters.py`、`kernel/gateway/session_controller.py` | TUI 第二轮请求的历史包含第一轮 |
| | 2-6 | 进化域与调度：held-out 传应用器；应用器失败走升级路径；连续失败计数持久化；调度 store 生命周期；派发移线程。文件：`interfaces/rsi_wiring.py`、`interfaces/api/routers/schedule.py`、`apps/scheduled_research/executor.py` | 提案改变配置时 held-out 基线与候选得分不同；派发期间健康检查可响应 |
| 3 保障体系（可与 1、2 并行，只动 scripts 与 CI） | 3-1 | hook：锁写 pid 并查存活；原子建锁；git 失败 fail-closed；触发面扩到 scripts、webui、pyproject | 杀掉 hook 后下一次收尾仍跑门禁 |
| | 3-2 | batch_gate：缺失脚本改失败；修 label；负退出码判失败；覆盖率日志查新鲜度 | 删掉任一门禁脚本后 batch_gate 红 |
| | 3-3 | 门禁补洞：全部源码模块必须可归属层级；路径字面量门禁按裁决 D3 调整；新增「机制接线审计」测试 | 新增未登记文件即红 |
| | 3-4 | CI：加 Windows 与 3.13；加覆盖率判定步；发布工作流加 tag 约束 | CI 矩阵可见 |
| | 3-5 | 依赖声明：rich、starlette；langgraph 懒加载或进基础依赖 | 不带 extra 的干净安装可启动 |
| 4 入口与前端 | 4-1 | TUI：目标命令接 worker；去掉「停」前缀守卫；渲染前净化 markup；turn 任务化与取消（与裁决 D6 相关） | 对应钉子转绿 |
| | 4-2 | CLI：引导判定改用配置存在性；覆盖删除前打印绝对路径二次确认；halt 清除子命令 | 对应钉子转绿 |
| | 4-3 | 前端：孤儿面处置（裁决 D7）；挂载错误边界；401 先单飞刷新；attempt id 随会话切换清空 | 首页不再轮询 404 |
| | 4-4 | API：CORS 顺序；路由内阻塞 sqlite 移线程 | 跨域预检返回 CORS 头 |
| 5 结构收敛与清理（逐项，按裁决） | 5-1 | 路径配置补齐叶子路径，12 处改写（裁决 D3） | 路径字面量门禁可收紧 |
| | 5-2 | SQLite 建连收敛到单一工厂（承接既有「store 基类」裁决） | 各库 PRAGMA 一致性测试 |
| | 5-3 | 网关单例加锁；会话控制器 per-turn 状态参数化 | 并发首调只得一个实例 |
| | 5-4 | 未接线清单逐项处置：先满足 R-015 四项，删除作为最后工序并单独提交 | 清单逐项有结论 |
| | 5-5 | 文档与口径失真修正（可提前）：R-005 文本、日志里的路径、过时的教训条目 | 文档门禁绿 |

**执行状态（2026-12-28 复核 + 第 1 批 1-1~1-4 修复 + 2026-12-29 P1-01 修复 + 2-2/2-3 修复 + 2-4 修复 + 2-5/2-6 修复 + 批 3 修复 + 批 4 修复 + 批 5 修复）**：P0-1 / P0-2 已修复（`7a0a0c73`）；1-1 按 §8 验收口径写真实父 loop→task→子 shell 钉子，实测父规则 DENY 时子 shell 未执行（D4 父 evaluator/gateway 继承，直接绿；`tests/test_p1_security_nails.py::test_1_1_child_shell_denied_by_parent_rule`）；1-2 已修复（D2 工厂层：`src/agentnodes/kernel/agent/factory/chat_loop.py:238-256` 即使传入 gateway 也装配 evaluator；`src/agentnodes/kernel/gateway/singleton.py:115-120` 构造失败抛 RuntimeError；`src/agentnodes/kernel/agent/tools/core.py:809-817` 空 tool_call_id 改拒）；1-3 已修复（`path_params` 声明 + 目标提取泛化 + Windows 归一化 + list/grep/后台命令白名单 + 读类工具拒凭据；新增门禁 `scripts/arch/check_tool_path_params.py` 接入 batch_gate 第 22 步）；1-4 已修复（`src/agentnodes/foundation/web/fetch.py:100-135` 逐跳校验 URL 与解析 IP、`verify=True`、`follow_redirects=False`）；P1-14 已修复（`89f16b04`）；P1-01 投影历史窗口已修复（2026-12-29，`projector.py` `messages[-limit:]` + 4 例回归）；P1-22 部分修复；P1-06~09 已修复（2026-12-29，批次 2-2/2-3：engine 取消收尾 + injector_continued 读后清除 + 流式 usage 帧合并 + 非流式传输错误重试/LLMTransportError）；P1-10/P1-11 已修复（2026-12-29，批次 2-4：swarm 中断判失败 + 工作流失败落 failed + goal 取消落 cancelled + 完成接口走完成策略）；P1-15/P1-16/P1-17 已修复（2026-12-29，批次 2-5/2-6：TUI 携带历史 + held-out 传应用器 + autoresearch 派发移线程）；P1-12/P1-13/P1-18/P1-19/P1-23 已修复（2026-12-29，批 3：单例加锁 + 工具重试收窄/只读限定 + slash 工作流协程离线循环 + 自动引导看 llm.json + replan 重跑 evaluator）；P1-02/P1-21/P1-22 已修复（2026-12-29，批 4：查询串 token 版本补检 + PUT /llm require_admin + goal_list 会话归属）；P1-20 已修复（2026-12-29，批 5：永久规则带 owner 属主字段、evaluator 按 owner 过滤、审批/工具/grep 从 sessions.user_id 解析属主、YAML 往返保留并登记 permission/session lazy SCC）；P0 与 P1 全部修复；逐条证据见 §13。

## 9. 待裁决事项

| 编号 | 事项 | 建议 |
|---|---|---|
| D1 | 部署定位：只支持单用户可信自托管，还是支持多用户 | 决定 P1-20、P1-21、P1-22、P2-02、P2-03 的优先级。若只支持单用户，至少在启动时告警并在文档声明 |
| D2 | AgentLoop「没给 evaluator 就不检查」的默认是否改为 fail-closed | 分两步：先在工厂层强制生产路径必须有 evaluator；改默认值需动 27 个既有测试，单独立项 |
| D3 | R-005 口径：改规则文本，还是扩门禁 | 扩门禁并补齐路径配置，同时修掉 profile 切换时认证与用户库不随迁的问题 |
| D4 | 子 agent 权限模型：继承父 evaluator，还是一律 fail-closed | 继承并透传 gateway |
| D5 | 网页抓取的网络边界：先做最小修，还是等出口代理 | 先最小修 |
| D6 | 人工介入挂起子系统：把审批迁过去，还是删除 | 与既有「两套判定系统合并」裁决一起做 |
| D7 | 前端 study/run/strategies 孤儿面：删除还是恢复后端 | 后端已按减法批次移除，应删除 |

## 10. 明确不做的事

- 不做大统一：重试框架、注册表泛型、router 层 class 化等既有否决维持不变。
- 不在 P0 与 P1 修复之前启动三大单体的拆解，否则拆的是带缺陷的代码。
- 不为覆盖率数字去补交互层测试。
- 不在本计划内处理 27 个异常类的归属与宽泛 except 三层门禁的接线（已有独立立项）。
- 阶段 1-3 只收路径边界，不解决 shell 执行面的沙箱问题（既有待裁决项）。

## 11. 与既有规划的衔接

- 三大单体拆解、AgentLoop 参数对象迁移、shell 沙箱、两套判定系统合并、SQLite store 基类、ConfigHub facade 等已知项未重复立项；本文件为其补充了新的证据，并建议调整先后顺序（见 §10）。
- 本轮新发现、此前未被记录的规则与门禁冲突：R-005（P2-08）。

## 12. 诚实边界

- 静态阅读，无一条上机复现。
- 前端只抽样了 API 层、状态管理与 SSE；工作流编辑器组件群未看。
- 审查 agent 的结论被主会话纠正过一处：会话队列消费者不是「无限循环」，而是每轮吞一条消息、有界。
- 临时产物（探针脚本、切片指针、复核台账）在 `tmp/probe/review/`，已被 gitignore，不在库内；关键结论已全部抄录进本文件。

## 13. 复核状态（2026-12-28）

> 复核基线：main `d782a83b`（PR #15 合并后）。逐条读当前代码确认；✅ 已修复 / ⚠️ 部分修复 / ❌ 仍存在。
> 复核范围：§3 P0（2 条）+ §4 P1（23 条）；§5 agent 报告项与 §6 P2 未在本轮逐条复核。

| 编号 | 状态 | 当前证据（2026-12-28） |
|---|---|---|
| P0-1 | ✅ 已修复 | `7a0a0c73`：`src/agentnodes/kernel/agent/builtin_tools/subagent_tool.py:293-302` 父 evaluator 缺失 fail-closed；`:447-450` 传 `LoopSpec(permission=PermissionSpec(...))`；`src/agentnodes/kernel/agent/plugins/executor.py:35,396-398` 将 `spec` 转发给 AgentLoop；1-1 复核钉子 `tests/test_p1_security_nails.py::test_1_1_child_shell_denied_by_parent_rule` 实测绿 |
| P0-2 | ✅ 已修复 | `7a0a0c73`：`src/agentnodes/kernel/agent/builtin_tools/grep_tools.py:132-142` 工作区 containment；`:193-210` 逐文件 read 权限判定（DENY 跳过 / ASK 拒绝）；`src/agentnodes/kernel/permission/evaluator.py:899-900` grep 目标取 `path`；`src/agentnodes/kernel/permission/schema.py:146-147` `.env`/`.env.*` hard deny |
| P1-01 | ✅ 已修复（2026-12-29） | `src/agentnodes/kernel/session/projector.py:305-308` 改为 `messages[-limit:]`（最新 N、时间顺序），与 `src/agentnodes/kernel/session/store.py:119-126` DB 直读（DESC+reverse）一致；`src/agentnodes/kernel/session/service_attempt.py:252` 调 `get_messages(limit=100)` 走该路径；回归 `tests/test_projector.py::TestProjectorHistoryWindow` 4 例 |
| P1-02 | ✅ 已修复（批 4，2026-12-29） | `src/agentnodes/interfaces/api/middleware.py:89,100` 把解析到的 token 存入 `request.state.auth_token`（public 与受保护分支均存）；`src/agentnodes/interfaces/api/routers/auth.py:122`（`get_current_user_id` 内 :141-158）版本补检改为用 `request.state.auth_token`（回退头/查询串）——`?token=` 已吊销 token 调 `/refresh` 返回 401；回归 `tests/test_m2d_token_epoch.py::TestAuthEndpoints::test_revoked_token_via_query_string_cannot_refresh` |
| P1-03 | ✅ 已修复（1-2） | `src/agentnodes/kernel/agent/tools/core.py:809-817` 空 `tool_call_id` 抛 `PermissionDeniedError`；`src/agentnodes/kernel/gateway/singleton.py:115-120` evaluator 构造失败抛 `RuntimeError`；`src/agentnodes/kernel/agent/factory/chat_loop.py:238-256` 工厂层即使传入 gateway 也装配 evaluator（D2）；钉子 `test_1_2_*` / `test_d2_*` 全部转绿 |
| P1-04 | ✅ 已修复（1-3） | `src/agentnodes/kernel/permission/evaluator.py:800-811` hard_deny 用归一化候选 + casefold 匹配；`src/agentnodes/kernel/permission/evaluator.py:955-970` `_windows_norm_target` 做大小写折叠与逐段去尾点/空格；`:977-996` 凭据路径判定复用规则源；`src/agentnodes/kernel/agent/sandbox/legacy.py:204-225` resolve_read 拒绝凭据；`src/agentnodes/kernel/agent/builtin_tools/grep_tools.py:238-240` 跳过凭据文件；`src/agentnodes/kernel/agent/builtin_tools/file_tools.py:965-990` list 走 resolve_read；`src/agentnodes/kernel/agent/builtin_tools/bg_tools.py:142,233-240` cwd/log 走白名单；门禁 `scripts/arch/check_tool_path_params.py` + `tests/test_tool_path_params_gate.py` 注入未声明工具实测红；钉子 `test_1_3_*` 转绿 |
| P1-05 | ✅ 已修复（1-4） | `src/agentnodes/foundation/web/fetch.py:100-135` 手动逐跳重定向并校验 URL 与解析 IP（仅公网）；`follow_redirects=False`、`verify=True`；字面量 IP 先直接校验；钉子 `test_1_4_*` 全部转绿 |
| P1-06 | ✅ 已修复（2-2，2026-12-29） | `src/agentnodes/kernel/agent/loop/engine.py:642-734`：`run_stream` 捕获 `asyncio.CancelledError`（`:673`）后走统一收尾 `_finalize_run`（`:709`，drain→finalize→drain→`after_run`→done），先 yield 收尾事件再原样重抛；`GeneratorExit` 等 BaseException（`:689`）只收尾不 yield；回归 `tests/test_loop_engine_gates.py::TestCancellationFinalize` 2 例 |
| P1-07 | ✅ 已修复（2-2，2026-12-29） | `src/agentnodes/kernel/agent/policy/deciders.py:297-304`：`InjectorContinuationDecider.decide` 读到 `injector_continued` 后 `pop` 清除（一次性信号）；回归 `tests/test_loop_engine_gates.py::TestInjectorContinuationFlag` 2 例 |
| P1-08 | ✅ 已修复（2-3，2026-12-29） | `src/agentnodes/foundation/llm/openai_client.py:547-580`（sync）/`:692-725`（async）：挂起 finish 帧，继续读到 `[DONE]`/流尾，把其后 usage 帧合并进 finish 帧再产出；`[DONE]` 的重复 finish_reason 不覆盖真实 `tool_calls`；回归 `tests/test_llm_retry.py::TestStreamUsageFrame` 4 例 |
| P1-09 | ✅ 已修复（2-3，2026-12-29） | `src/agentnodes/foundation/llm/errors.py:41` 新增 `LLMTransportError(LLMError)` 并列入 `provider/fallback_chain.py:61` 回退白名单；`openai_client.py:1123-1140`/`:1186-1203` 非流式入口捕获 `httpx.TransportError` 重试，耗尽抛 `LLMTransportError`；流式入口 `:596`/`:751` 同抛该类型；回归 `tests/test_llm_retry.py::TestChatTransportErrorRetry` 4 例 |
| P1-10 | ✅ 已修复（2-4，2026-12-29） | `src/agentnodes/kernel/swarm/runtime.py:161-181`：interrupt 为 dict 时置 `interrupted`，`result.success = (not interrupted) and all(...)`；`src/agentnodes/kernel/workflow/executor.py:315-330`：`segment_failures` 与 `node_dispatch_error` 统一落 `failed` + `run_failed` 事件；`src/agentnodes/apps/goal/workflow.py:641,801,912`：start/resume/sub 三处先判 `self._state.cancelled` → `status="cancelled"`；回归 `tests/test_swarm_execute_flow.py`（预算/取消中断 success=False、should_stop 仍 True）、`tests/test_workflow_segment_loop.py::test_rule_layer_stop_after_two_failures`（failed + run_failed）、`tests/test_goal_workflow.py::TestGoalWorkflowTerminalStatus` |
| P1-11 | ✅ 已修复（2-4，2026-12-29） | `src/agentnodes/interfaces/api/routers/goal.py:233-291`：`outcome=complete` 走 `_complete_goal_via_strategy` → `AutoCompleteStrategy`（`rows_for` 合成审计行），证据不足仍由完成闸抛 ValueError → 400、stale → 409；回归 `tests/test_api_goal_router.py::TestComplete` 2 例（已验证证据 200 / 无证据 400） |
| P1-12 | ✅ 已修复（批 3，2026-12-29） | `src/agentnodes/kernel/gateway/singleton.py:22` 新增 `_singleton_lock`；`:78` 双重检查加锁；`:313` `reset_gateway` 同锁；回归 `tests/test_gateway_behavior.py::test_get_gateway_concurrent_first_call_builds_single_instance`（6 线程并发首调只构造 1 个实例） |
| P1-13 | ✅ 已修复（批 3，2026-12-29） | `src/agentnodes/kernel/agent/tools/core.py:107-109` `TRANSIENT_TOOL_ERRORS` 收窄为 `(ConnectionError, TimeoutError)`；`src/agentnodes/kernel/agent/loop/tools.py:106,164` 仅只读工具重试，非只读不重试；回归 `tests/test_loop_tools_orchestration.py`：ValueError 不重试、写工具 ConnectionError 不重试、只读重试仍 2 次 |
| P1-14 | ✅ 已修复 | `89f16b04`：`src/agentnodes/interfaces/api/routers/schedule.py:206-223` store 关闭交给后台 task 的 finally |
| P1-15 | ✅ 已修复（2-6，2026-12-29） | `src/agentnodes/apps/scheduled_research/executor.py:291`：autoresearch 派发改 `await asyncio.to_thread(self._default_dispatch_subprocess, job)`，不再冻结事件循环；回归 `tests/test_scheduled_executor.py::test_legacy_autoresearch_dispatch_runs_off_event_loop` |
| P1-16 | ✅ 已修复（2-6，2026-12-29） | `src/agentnodes/interfaces/rsi_wiring.py:274`（`build_rsi_loop` 内 :356 传 `apply_proposal=_make_applier(gw)`）；`:429-455` `_heldout_kwargs` 增加并透传 `apply_proposal` 给 `heldout_gate_kwargs`；回归 `tests/test_production_wiring.py::TestRsiLoopAssembles::test_heldout_gate_receives_apply_proposal` |
| P1-17 | ✅ 已修复（2-5，2026-12-29） | `src/agentnodes/kernel/gateway/entry_adapters.py:97-119` `cli_request` 增加 keyword-only `history` 写入 `payload["history"]`；`src/agentnodes/interfaces/cli/tui/session.py:237-256` 从 `MemoryManager.get` 取 user/assistant 历史随请求携带（读取失败降级空历史）；回归 `tests/test_gateway_entry.py::test_cli_request_carries_history`、`tests/test_cli_gateway_path.py::test_cli_gateway_request_carries_history` |
| P1-18 | ✅ 已修复（批 3，2026-12-29） | `src/agentnodes/interfaces/cli/commands/slash_goal.py:31-43` 新增 `_run_coro_blocking`（已运行循环 → 独立线程 asyncio.run）；`:257`/`:805` 两处 `asyncio.run` 改走该 helper；回归 `tests/test_cli_goal_cmd.py::test_run_coro_blocking_inside_running_loop` |
| P1-19 | ✅ 已修复（批 3，2026-12-29） | `src/agentnodes/interfaces/cli/_auto_onboard.py:58-73` 新增 `_has_llm_config`（llm.json 存在且可解析出 model/provider）；`:129` `_maybe_run_onboarding` 在 .env 检查后增加配置存在性判定；回归 `tests/test_auto_onboard.py::TestMaybeRunOnboarding`（Ollama llm.json 跳过向导 / 无配置仍启动向导） |
| P1-20 | ✅ 已修复（批 5，2026-12-29） | `src/agentnodes/kernel/permission/schema.py:188` `PermissionRule.owner`（:205，空=全局规则/预设）；`src/agentnodes/kernel/permission/approvals.py:447` `_persist` 从 `args["__session_id__"]` 经 `get_session_owner` 解析属主并写入规则；`src/agentnodes/kernel/permission/evaluator.py:626` `evaluate`/`:661` `evaluate_paths` 传递 owner，`:843` `_matching_rules` 过滤带属主规则（仅 owner 相同者生效，空 owner 上下文只见全局规则）；`src/agentnodes/kernel/session/db.py:709` `get_session_owner` 读 `sessions.user_id`；`src/agentnodes/kernel/agent/tools/core.py:88` `_session_owner_for_ctx` 供 `_enforce_permission`（:755）与 `enforce_permission_sync`（:862）传 owner，`src/agentnodes/kernel/agent/loop/tools.py:590` 预检、`src/agentnodes/kernel/agent/builtin_tools/grep_tools.py:56` grep 读权限复用；`scripts/arch/check_kernel_scc.py:38` `KNOWN_LAZY_SCCS` 登记 permission/session 加入的 lazy SCC；回归 `tests/test_permission_gateway.py::test_permanent_rule_scoped_to_owner`（属主隔离 + YAML 含 `owner: alice` + 重启仍隔离）、`test_get_session_owner_reads_sessions_table`、`tests/test_permission_ainvoke.py::test_owner_scoped_rule_applies_to_owner_session_only` |
| P1-21 | ✅ 已修复（批 4，2026-12-29） | `src/agentnodes/interfaces/api/routers/system.py:414-417` `PUT /llm` 增加 `admin: str = Depends(require_admin)`（非管理员 403、匿名 401）；`webui/frontend/openapi.json` 重新导出（+x-admin-token 头参数）；回归 `tests/test_system_llm_api.py::TestPutLLMRequiresAdmin::test_non_admin_forbidden` |
| P1-22 | ✅ 已修复（批 4，2026-12-29） | `src/agentnodes/interfaces/api/routers/goal.py:133`（`goal_list` 内 :143-147）在传 `session_id` 时调用 `_session_owned`（他人会话 403），并放行 HTTPException；回归 `tests/test_api_goal_router.py::TestGoalIsolation::test_list_with_foreign_session_id_denied` |
| P1-23 | ✅ 已修复（批 3，2026-12-29） | `src/agentnodes/kernel/workflow/graph_compiler.py:162-200`：`_compile_replan` 不再用固定边覆盖条件边，新增 `__replan_eval` 节点（`:191`）重规划后重跑 evaluator 刷新 verdict；`_make_replan_fn` 置 `replan_go`，router（`:393`）据此放行 forced replan；回归 `tests/test_workflow_segment_loop.py::test_replan_reruns_evaluator_and_stops_on_fresh_stop`（replan 一次后 stop → replan_count=1，evaluator 2 次） |

## 附录 A：agent 报告的 P2/P3（未复核，按切片）

- **工具权限**：list 工具可列任意目录；后台命令的 cwd 与日志路径不校验作用域；子 agent 不传工具白名单时实际零工具、显式传入时可嵌套委派；注册标记以对象 id 记录；shell 的「永远允许」被拒后界面无感知；AST 守卫对 `.py` 后缀大小写敏感；工具注册可静默覆盖同名工具。
- **会话**：attempt 终态出口自身可失败；回填与在线写入并发；fork 孤儿事件；删列重建后索引丢失；`_attempt_results` 不清理；实时队列满时静默丢事件；多实例下启动清理误标在飞 attempt；取消只杀在飞不清排队。
- **AgentLoop**：同步桥被取消后留下孤儿线程；迭代超时出口收尾事件双发；引擎级异常的结束理由仍为 stop；只支持同步的前置步骤；消息序列自检只覆盖单向；挂起子系统与一组判定抽象零消费。
- **工作流**：失败预算跨段污染；LLM 节点流中断静默截断；等待态的工单永不收敛；邮箱 deadline 的 naive 时间；节点重试两层叠加。
- **网关与记忆**：压缩预算截断未接线，超窗且压缩失败时无兜底；字段提示注册集零读取；提示词构建器缓存被原地改写；压缩锁表只增不减；持久记忆写入无并发保护；单个坏 preset 使整个枚举失败；全文记忆检索模块零消费；最大迭代数默认五处不同源。
- **进化域**：回滚历史分支是死代码；手动运行与到点触发可双派发；基线与候选的 harness 归属不对称；combo 引用校验推迟到执行中；cron 的星期语义与标准不同；事件泵内同步跑分钟级 cycle。
- **Goal**：自动完成模式下 hook 证据恒为未验证；删除会话漏删 journal；分解目标时前序子目标被顶替；非路由创建路径的属主落匿名；检查点三文件非原子；跨库回填与 cwd 相关；断连后孤儿线程使会话互斥失效。
- **API 与 MCP**：系统信息与 LLM 配置的读接口无鉴权；MCP 工具无用户隔离、swarm 运行无超时无上限；attempt 生命周期拆在两层；组合根三份并存；已删 study 的公共前缀残留。
- **TUI**：恢复弹窗与会话可能错位；GoalPanel 在生产中永不显示；rail 三份实现；模式切换键无消费方；会话状态三处真相源。
- **CLI**：dotenv 是可选依赖而引导产物依赖它；halt 状态无命令行清除入口；流式桥整个文件未接线；备份无限累积；slash 路由表三份。
- **基础设施**：git 子进程无超时；自动修复依赖 sqlite3 命令行、失败时降级为内存库；数据目录迁移的跨进程竞态； hanging 事件每条都新建 store；artifact 与 holdout 写入非原子。
- **LLM 与网络**：异步流式覆写流选项；损坏的配置文件被当成「已找到」并终止读取链；写入方不感知读取链；配额型 429 被当限流重试；模型目录缓存过期机制整体失效。
- **门禁与 CI**：锁的非原子获取；负退出码逃逸；新文件默认落兜底档；CI 只跑 Linux 与 3.10 至 3.12；发布工作流无 tag 约束；scripts 下跟踪了三十多个一次性脚本。
- **前端**：后端已删端点的孤儿面使首页轮询 404；JWT 进 SSE 查询串；看门狗放弃后仍重连；消息加载失败只写控制台。

## 附录 B：已排除的误报

异步函数里的 `time.sleep`（有模式守卫）、`asyncio.run`（有运行循环检查）、todo 存储的类级字典（按会话隔离且有锁）、pydantic 模型的可变默认值、用户管理接口（均挂管理员依赖）、JWT 实现、注册接口（默认关闭）、路径白名单主体。

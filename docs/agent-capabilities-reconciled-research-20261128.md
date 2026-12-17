# AgentNodes、ZCode 与 Codex 能力调研（核验合并版）

> **日期**：2026-11-28  
> **性质**：静态证据核对与产品能力比较；不是实施承诺，也不代表端到端验收。  
> **目标**：合并并裁决[竞品能力调研](./agent-competitor-capabilities-research-20261128.md)与[AgentNodes × ZCode × Codex 对比](./comparison-agentnodes-zcode-codex-20261128.md)，以当前仓库源码及厂商一手资料为准。  
> **工作区约束**：只新增本文档；保留两份原文及其他已有改动。未读取、未重试、未绕过被沙箱策略拒绝的 ZCode `app.asar`。

## 1. 范围、版本与证据口径

- **AgentNodes**：本次本地 Git HEAD 为 `04309757`，与第一份报告标注的基线 `9d362b94` 不同。工作区已有未提交/未跟踪文件；因此以下代码事实以本次检查到的当前工作树为准，不把两份旧报告的快照直接当成当前代码。没有修改业务代码，也没有为本调研执行全链路验收。
- **ZCode**：使用 Z.ai 官方英文文档（本次访问日期 2026-11-28）。文档描述厂商当前公开的产品行为，但不总标明客户端版本；不能据此证明本机安装版本或逐项运行结果。两份原文对 ZCode 4.0 插件包、3.18.2 解包与 `app.asar` 的说法均不作为当前事实；本次不尝试检查本机包。
- **Codex**：使用 OpenAI 官方 Codex 桌面发布文章、Codex agent loop 工程文章、Codex sandbox 工程文章及官方公开仓库。桌面发布文章是 2026-02 的产品说明（附 2026-03 Windows 可用更新），不是 2026-11 全部客户端的逐项能力规格。OpenAI 开发者文档本次有页面返回 403；两份原文引用的第三方 Codex 指南、未获官方证据支持的版本/模型/功能细节不作为已证实结论。
- **证据分级**：**代码静态**＝当前工作树中可见实现、注册或路由；**官方文档声明**＝厂商公开说明，不等于本地实测；**端到端实测**＝从真实入口经运行时到模型/结果的测试。本次端到端实测为**未执行**。代码静态也不自动证明默认配置启用、生产环境生效、安全边界充分或结果成功。
- **状态词**：“有静态实现”不等于“端到端可用”；“未发现”限于本次检查到的范围，不等于证明整个产品绝对不存在。

## 2. 合并能力矩阵

| 能力维度 | AgentNodes：当前源码证据 | ZCode / Codex：一手资料可支持的比较 | 结论与不确定性 |
|---|---|---|---|
| 对话、会话与交互入口 | Web 聊天、异步发送、SSE、会话记录/搜索及 TUI 入口可见；会话侧栏、消息动作与 Composer 亦有前端实现（[chat API](../src/agentnodes/interfaces/api/routers/chat.py)、[会话路由](../src/agentnodes/interfaces/api/routers/web_session.py)、[Composer](../webui/frontend/src/components/chat/Composer.tsx)、[会话侧栏](../webui/frontend/src/components/chat/SessionSidebar.tsx)）。 | ZCode 官方说明任务/项目组织、会话引用和附件输入；Codex 桌面文章说明按项目组织线程、线程内 diff 审阅及手工接续。[ZCode Agent](https://zcode.z.ai/en/docs/agents) · [Codex app](https://openai.com/index/introducing-the-codex-app/) | AgentNodes 有基础聊天与会话体验；跨设备同步、线程分组/引用及当前不同入口的一致行为未做端到端核实。 |
| 模型、供应商与推理参数 | 有 provider adapter、模型目录/能力字段、模型配置 UI 和会话模型选择；目录标识视觉能力不等于请求链已传图，也不保证任意配置可用（[provider](../src/agentnodes/foundation/llm/provider/__init__.py)、[model catalog](../src/agentnodes/foundation/llm/model_catalog.py)、[LLM settings](../webui/frontend/src/components/settings/LLMSection.tsx)）。 | ZCode 官方说明模型与 reasoning effort 选择；Codex 官方来源描述多种 Codex 产品面/模型服务，但本次不据第三方指南确认模型名、可用计划或具体版本。[ZCode Agent](https://zcode.z.ai/en/docs/agents) · [Codex app](https://openai.com/index/introducing-the-codex-app/) | 配置项、fallback 和模型目录是静态能力，不等于端点、密钥、模型能力及错误处理都在目标部署通过测试。 |
| 文件与上下文输入 | Composer 有图片选择和斜杠命令；目前未从主聊天入口证实 ZCode 式 `@` 文件/目录/会话引用的完整权限与上下文装载链。[Composer](../webui/frontend/src/components/chat/Composer.tsx) | ZCode 文档列出 `+` 附件、`@` 文件/目录/插件/对话引用、`/` 命令和 `$` skill；其文档是厂商声明。[ZCode Agent](https://zcode.z.ai/en/docs/agents) | 图片上传 UI 不能代表模型收到图片，详见 §3；文件引用仍应按权限、路径和实际读取链验证。 |
| **Shell 入口默认** | 不是一个全局默认值：低层 `build_chat_agent_loop` 的 builder 参数默认 `allow_shell_tools=True`；产品策略 `ChatPolicy.for_send_async()` 默认 `False`，`for_builder()` 才是 `True`。聊天策略还以 `AGENTNODES_ALLOW_SHELL_TOOLS` 控制注册，默认空值不视为开启，Plan 模式始终关闭（[策略](../src/agentnodes/apps/chat/policy.py#L22-L84)、[工具注册](../src/agentnodes/kernel/agent/builtin_tools/__init__.py#L112-L137)、[Gateway shell gate](../src/agentnodes/kernel/gateway/singleton.py#L90-L110)）。 | ZCode 官方说明 Ask/Autonomous/Full access 等执行模式；Codex 官方文章说明默认权限/沙箱策略。两者不等于 AgentNodes 的 shell 默认，也不能单靠许可模式证明隔离。[ZCode 安全确认](https://zcode.z.ai/en/docs/safety-confirm) · [Codex sandbox](https://openai.com/index/inside-the-codex-sandbox/) | 第二份报告的“shell opt-in”适用于产品策略/默认聊天路径，不适用于所有低层 builder 调用；第一份的“依赖策略”较准确但过于笼统。部署配置和入口须分别核对。 |
| **队列、取消与 steer** | Mailbox 源码实现 FOLLOWUP、INTERRUPT、STEER、COLLECT（COLLECT 当前拒绝）；活跃 run 的 STEER 可进入待注入队列，在执行安全点 drain，溢出/未注入项可转普通队列（[queue mode 契约](../src/agentnodes/kernel/orchestration/contracts.py#L46-L112)、[Mailbox](../src/agentnodes/kernel/orchestration/mailbox.py)、[Gateway controller](../src/agentnodes/kernel/gateway/session_controller.py#L365-L390)）。但 WebUI `/chat/send_async` 明确以 `QueueMode.FOLLOWUP` 入队；Gateway API adapter 在未指定时的 API_CHAT 默认 STEER，CLI/MCP 默认 FOLLOWUP、Scheduler 默认 INTERRUPT。Mailbox 是内存队列，不能据静态实现推断重启后保留或消息必已注入。[Web send 路径](../src/agentnodes/interfaces/api/routers/chat.py#L166-L270) · [入口 adapter](../src/agentnodes/kernel/gateway/entry_adapters.py#L35-L120) | ZCode 官方 Edit History 文档说明运行时排队消息可编辑；Codex 桌面文章说明多线程并行，但本次未找到可支持两份报告中所有 Codex “instant interrupt/queued follow-ups”细节的官方页面。 | “AgentNodes 有 steer”在内核层成立；“Web 聊天当前使用 steer”不成立：该入口显式 FOLLOWUP。尚未端到端验证安全点注入、取消与并发 UI 行为。[ZCode Edit History](https://zcode.z.ai/en/docs/edit-history) |
| 文件读取、列表、编辑与代码搜索 | 默认工具包括 `read`、`list`、`write`；`list` 的 glob 是**路径/文件名筛选**，不是文件内容 grep；`write` 写入文件内容，没有发现内置 str-replace / patch 工具。注册表中也没有内置代码内容搜索工具（[默认注册表](../src/agentnodes/kernel/agent/builtin_tools/__init__.py#L70-L150)、[文件工具](../src/agentnodes/kernel/agent/builtin_tools/file_tools.py#L27-L35)、[list](../src/agentnodes/kernel/agent/builtin_tools/file_tools.py#L162-L245)、[write](../src/agentnodes/kernel/agent/builtin_tools/file_tools.py#L258-L325)）。Shell 受前项开关控制；web search 是网络检索，不是仓库代码搜索。 | ZCode Agent 文档列出工作区文件与命令能力；Codex 官方仓库/agent loop 文章说明工具驱动执行。此处不以第三方指南或未经核验的客户端细节断言具体搜索/编辑工具等价性。[ZCode Agent](https://zcode.z.ai/en/docs/agents) · [Codex agent loop](https://openai.com/index/unrolling-the-codex-agent-loop/) | 第二份报告关于“没有 grep/glob 类工具”需要修正：**无内置内容搜索**较有依据，但已有 `list` glob；不能把 glob 文件列表等同 grep。全量写工具的并发覆盖/恢复风险需单独验证。 |
| 背景任务、Web、文档及可视化工具 | 有条件注册的 Web 工具、后台命令工具、技能、Todo 和若干展示工具；`ReadDocumentTool` 有 PDF 读取路径。实际可用性受依赖、策略和入口影响（[默认注册表](../src/agentnodes/kernel/agent/builtin_tools/__init__.py)、[Web/document tools](../src/agentnodes/kernel/agent/builtin_tools/web_tools.py#L155-L215)）。 | ZCode 官方文档公开浏览器、插件、文档/应用插件和自动化能力；Codex app 文章公开技能、自动化与桌面工作流。[ZCode 插件](https://zcode.z.ai/en/docs/plugin) · [ZCode Browser](https://zcode.z.ai/en/docs/browser-use) · [Codex app](https://openai.com/index/introducing-the-codex-app/) | PDF 读取、HTML 预览、网页抓取或后台命令不等于办公文件四件套、交互式浏览器、完整 IDE 终端或可靠的云常驻任务。产品是否需要这些能力取决于目标场景。 |
| Skills、插件与 **MCP client/server** | 默认注册 `list_skills` / `load_skill`，并有组合工具/entry point 扩展。发现到的是独立研究型 MCP server（`serve_stdio`）；本次检查的 API app/默认工具注册未显示 AgentNodes 聊天 MCP client 或 MCP server HTTP 路由（[技能注册](../src/agentnodes/kernel/agent/builtin_tools/__init__.py#L20-L40)、[MCP server](../src/agentnodes/interfaces/mcp/server.py#L1-L12)、[server 类与 stdio](../src/agentnodes/interfaces/mcp/server.py#L145-L170)、[stdio 服务](../src/agentnodes/interfaces/mcp/server.py#L534-L570)、[API 挂载路由](../src/agentnodes/interfaces/api/app.py#L205-L225)）。 | ZCode 官方 MCP 文档明确支持本地 stdio 命令、远程 HTTP/SSE、workspace trust、OAuth 授权与新会话/`/reload` 生效；官方插件文档说明 plugin 可捆绑 skills、commands、subagents、MCP servers、hooks。[ZCode MCP](https://zcode.z.ai/en/docs/mcp-services) · [ZCode Plugin](https://zcode.z.ai/en/docs/plugin) | “有 MCP server”不等于“AgentNodes 是 MCP client”；第二份关于 ZCode/Codex 完整 OAuth/MCP feature set 的 Codex 断言未由本次可访问的一手页面核验，列为未证实，不作差距事实。 |
| 权限、Plan 与执行隔离 | 有审批/权限策略与 Plan 工具筛选；但前端模式标签或策略对象不证明所有底层调用都只读。隔离实现更应精确描述：`AGENTNODES_ISOLATION_EXECUTION` 默认关闭、allowlist 默认空；POSIX 明确不支持；Windows 有 Job Object/子进程适配实现，但这不是默认启用的文件系统/网络沙箱（[隔离开关及平台判断](../src/agentnodes/kernel/agent/loop/_isolated_exec.py#L1-L110)、[平台 adapter](../src/agentnodes/kernel/agent/tools/isolation.py#L1-L90)、[Windows adapter](../src/agentnodes/kernel/agent/tools/_isolation_win32.py#L1-L90)）。 | ZCode 官方说明 Plan 是先检查并提出方案、确认后再编辑，且权限模式包含逐次审批；Codex 官方 sandbox 文章说明 OS-specific 沙箱覆盖 macOS、Linux、Windows，并讨论文件系统/网络权限配置。[ZCode modes](https://zcode.z.ai/en/docs/agents) · [ZCode safety](https://zcode.z.ai/en/docs/safety-confirm) · [Codex sandbox](https://openai.com/index/inside-the-codex-sandbox/) | 第二份把 Windows Job Object 描述成已具备“OS 级沙箱”过于宽泛；当前可确认的是受开关/allowlist 约束的进程隔离接线和 Windows 实现，不是 Codex 式文件/网络访问控制。Linux/POSIX 不能宣称已沙箱隔离。 |
| 会话持久化、搜索、导出、fork 与恢复 | SQLite/session history、消息搜索 API 和编辑/重新发送 UI 可见；当前 API 有 `/session/{id}/export` 端点，但本次未确认主聊天 UI 有导出入口。注意：schema/旧报告提到 FTS5，当前 reader 注释说明 Web 搜索路径为 LIKE，不能无条件称“当前查询由 FTS5 驱动”。EventStore 有 fork 相关 schema/方法，但代码注释仍把多分支归入后续阶段；当前 WebUI 的可用 fork/turn rewind、可靠 turn-level file undo 均未证实（[Session API](../src/agentnodes/interfaces/api/routers/web_session.py)、[搜索实现](../src/agentnodes/kernel/session/reader.py#L143-L190)、[导出端点](../src/agentnodes/interfaces/api/routers/chat.py#L916-L940)、[fork state](../src/agentnodes/kernel/session/state/event_store.py#L434-L502)、[消息动作](../webui/frontend/src/components/chat/MessageActions.tsx)）。 | ZCode 官方文档明确末条用户消息编辑重跑、队列编辑、有限恢复文件和每轮文件 Undo；终端命令造成的更改不在 Undo 范围。Codex app 文章公开线程内变更审阅与 worktree。[ZCode Edit History](https://zcode.z.ai/en/docs/edit-history) · [Codex app](https://openai.com/index/introducing-the-codex-app/) | 第二份的 `branch_id`/fork schema 结论属于源码层待激活能力，不能据此承诺可用分叉。变更审核/撤销应限定在有可信基线的文件改动，不包括 shell/外部副作用。 |
| Git、工作区与并行任务 | 项目有 `git_diff` 等工具、工作流及多 Agent 组件；未核实默认聊天具备 Git worktree 隔离/合并流程。 | Codex 官方桌面文章明确内建 worktrees 与每个 agent 独立副本；ZCode Agent 官方文档说明 fork 可选共享当前文件夹或新 worktree，且包含未提交修改。[Codex app](https://openai.com/index/introducing-the-codex-app/) · [ZCode Agent](https://zcode.z.ai/en/docs/agents) | Worktree 是独立产品能力，不能从会话 fork、DAG 并行或 Git diff 推断已有。适合何时立项取决于需求和清理/合并授权。 |
| Plan、Goal、子代理与 Workflow | AgentNodes 有 Plan/Build 入口、Goal、Workflow API/UI、SubAgentTool 及 Swarm/DAG 组件；单轮子代理上限为 5，且禁止嵌套。是否每条链都可在当前部署运行、结果是否完整回写，需实测（[Workflow router](../src/agentnodes/interfaces/api/routers/workflow.py)、[SubAgentTool](../src/agentnodes/kernel/agent/builtin_tools/subagent_tool.py#L1-L30)、[Workflow UI](../webui/frontend/src/components/workflow/DefinitionWorkflowPage.tsx)）。 | ZCode 官方文档公开 Goal 的多轮验证/暂停恢复、Subagents 与动态工作流；Plan 模式与 Goal 有独立约束。[ZCode Goal](https://zcode.z.ai/en/docs/goal) · [Subagents](https://zcode.z.ai/en/docs/subagents) · [Workflow](https://zcode.z.ai/en/docs/workflow) | 不能以 Plan 切换推断服务器强制只读，也不能把 Workflow 审批恢复推断为文件回滚。AgentNodes 现有编排是应核验、复用的基础，不足以证明与对手全功能等价。 |
| **调度结果与 Study/Run** | Schedule API/daemon 与 SQLite store 存在；`POST /run/{job_id}` 创建后台 task 后立即返回 `dispatched: true`，不是执行成功/结果。当前 API app 明确未挂 `/api/study`；executor 明确指出默认 `target='study'` 已不可用并抛错（[调度路由](../src/agentnodes/interfaces/api/routers/schedule.py#L195-L211)、[executor](../src/agentnodes/apps/scheduled_research/executor.py#L257-L286)、[app 路由](../src/agentnodes/interfaces/api/app.py#L90-L115)、[Study 路由状态](../src/agentnodes/interfaces/api/app.py#L215-L225)）。Study 前端组件/schema 存在不能推翻这项后端事实。 | ZCode 官方 Scheduled Tasks 文档描述结果保存在会话、运行历史和失败状态；Codex app 文章描述自动化完成后进入 review queue。它们是各自产品的文档行为声明。[ZCode Scheduled Tasks](https://zcode.z.ai/en/docs/automations) · [Codex app](https://openai.com/index/introducing-the-codex-app/) | 第一份报告已正确指出 Study 页面不等于后端接通；第二份较概括的“cron 定时任务”容易误读为目标可成功执行。必须分别呈现已受理、已派发、已完成、失败与结果。当前目标 `study` 失败是静态代码明确事实；具体请求的 UI 错误呈现未端到端验证。 |
| 可观测性、用量、上下文管理 | 有 Trace、SSE、上下文用量/压缩和管理路由相关组件；数据准确性、权限、计量口径与跨任务关联未逐项验证。 | ZCode 官方公开 usage stats 与任务/Workflow 状态；Codex 官方资料公开 CLI/app 运行与任务视图，但本文不作精度/性能对比。[ZCode Usage Stats](https://zcode.z.ai/en/docs/usage-stats) · [Codex agent loop](https://openai.com/index/unrolling-the-codex-agent-loop/) | 区分估算 token、模型返回 usage、计费与运营指标；Trace/页面存在不等于来源正确或可观察真实失败。 |
| 记忆、AGENTS 指令、评测与研究 | 仓库有 skills、memory/eval/goal/量化研究相关模块或数据；AGENTS.md 是否由每条 Agent 运行链自动加载、各评测/RSI 的生产可用性均需分别证明。 | ZCode 官方说明 workspace 根 AGENTS.md 与可选 Project Memory；Codex 的官方桌面文章强调 skills。未据此推断第三方未公开功能不存在。[ZCode Agent](https://zcode.z.ai/en/docs/agents) · [Codex app](https://openai.com/index/introducing-the-codex-app/) | RSI、事件溯源、Gateway/Ticket/Budget、评测和量化研究可视为 AgentNodes 的**候选差异化资产**，应保留并验收；“竞品没有”或“显著更强”缺乏同口径证据，不能作为结论。 |
| 产品形态、身份、部署与 UI | Python framework/CLI/TUI 和自托管 Web/API 可见；没有据本仓库推断已具备独立桌面 app、IDE 插件、手机/Bot 或正式 SDK。FastAPI/authz 与管理页面存在，但多用户数据隔离、全路由授权、实际部署兼容性仍需安全/运行验收。 | ZCode 官方公开桌面及 SSH/WSL/Docker remote development；Codex 官方资料区分本地 app/CLI/IDE 与云端产品面。平台与产品面不同，不宜横向混作单一客户端。[ZCode Remote Development](https://zcode.z.ai/en/docs/remote-development) · [Codex app](https://openai.com/index/introducing-the-codex-app/) | 不把 Web/API/JWT 文件存在等同于多租户安全验收，也不把本地后台等同托管 Cloud。原文记录的 375px/768px 与键盘可达性问题是先前观察，本文未复测；没有同场景性能基准。 |
| 语音、浏览器、Computer Use、i18n 与高级入口 | 未核实内置语音/交互式浏览器/computer use；网页读取工具和 HTML 预览并非这些能力。研究稿提及的 i18n/KaTeX/PR review/向量记忆等不等于当前项目已逐项复核不存在。 | ZCode 官方公开浏览器自动化、Computer Use、voice、plugins、remote 等文档；Codex 本次可核实的官方材料只支持特定 app/skills/worktree/automation/sandbox 说明。具体版本、账户和平台限制须按各官方页面确认。[ZCode Browser](https://zcode.z.ai/en/docs/browser-use) · [ZCode Agent](https://zcode.z.ai/en/docs/agents) · [ZCode Plugin](https://zcode.z.ai/en/docs/plugin) | 作为按场景决定的扩展，不构成全量追平清单；不得用二手文章或 bundle 字符串填补 Codex/ZCode 未确认能力。 |

## 3. 关键冲突裁决

1. **Shell 默认**：两份报告的冲突源于把低层 builder、聊天产品策略与部署环境合并成一个值。当前代码中 builder 的 `True` 只是低层默认；`send_async` 产品策略默认关闭，并由空值默认关闭的环境开关控制，Plan 模式强制关闭。裁决为：**Web/API 常用聊天默认不暴露 shell；直接 builder/自定义调用可能不同，须按入口与设置核查**。
2. **队列与 steer**：STEER 并非仅有枚举或占位；Mailbox 有待注入队列、注入/溢出/提升语义，Gateway controller 也有 steer inbox 接线。但 WebUI `/chat/send_async` 明确提交 FOLLOWUP，不能把内核支持说成此入口正在 steer。当前“支持什么”按入口分列，是否真实注入仍需运行验证。
3. **图片是否进模型**：UI 保存 data URL 并将 `images` 发到 `/chat/send_async`；Pydantic schema 有 `images` 字段。但该路由及 `SendTurnInput` 使用 `content` 而未传 `images`；OpenAI-compatible client 将收到的 `messages` 原样放入请求，没有图片专用转换。**静态证据支持“现有 Web send_async 图片链路未贯通”**，不是模型能力或 UI 上传能力缺失的证明；尚未通过真实模型请求复现，结论保留“静态推断/未端到端”标签。[Composer](../webui/frontend/src/components/chat/Composer.tsx#L127-L170) · [schema](../src/agentnodes/interfaces/api/schemas/chat.py#L16-L20) · [send turn 输入](../src/agentnodes/apps/chat/send_turn.py#L115-L140) · [LLM payload](../src/agentnodes/foundation/llm/openai_client.py#L142-L180)
4. **搜索与精确编辑**：原报告“缺少 grep/glob”混淆内容搜索与路径 glob。当前有 list + glob，但未发现内置仓库内容搜索；默认 write 是文件写入，未发现精确 patch/edit 工具。Shell 又默认关闭，因此代码导航/安全编辑存在合理的候选缺口；新增工具仍应先确定权限与竞态语义。
5. **MCP client/server**：AgentNodes 的 server 是对外协议端；本次源码中未找到 client。不能用“实现了 MCP server”反驳缺少 client，也不能把 ZCode 的一手 client 文档套用到 Codex。Codex MCP/OAuth 的具体产品能力因本次官方开发文档访问 403，标记未证实。
6. **Windows/Linux 沙箱**：源码可见 Windows Job Object adapter，POSIX 明确不支持；隔离执行开关默认关闭且工具 allowlist 为空。Job Object 的进程树/终止能力不等同文件系统与网络权限沙箱，也不是所有工具默认受隔离。故“AgentNodes 有 Windows 沙箱”若不说明默认关闭、范围和边界会误导；“Linux 无可用隔离”对本组件成立，但不据此评价全项目其他容器/部署层。
7. **调度、Study 与结果**：调度后台存在；HTTP `dispatched: true` 只表示已创建异步派发，不代表完成。当前默认 `study` target 会失败，`/api/study` 路由已移除。Study 页面、schema、旧报告或计划文档不能当成已接通的服务。需要验证失败是否通过 API/SSE/UI 清晰展示。

## 4. 原报告的遗漏、过度断言与保留项

- **应纠正的默认值遗漏**：没有分开 API Web `send_async`（FOLLOWUP）、Generic Gateway API_CHAT 默认（STEER）、CLI（FOLLOWUP）、Scheduler（INTERRUPT）等入口；也没有区分 shell builder 参数与产品 env gate。
- **应保留但降级证据的图片结论**：第二份报告正确把断链标为代码推断，但文字容易读成模型端实证。新结论增加了 schema → UI → send turn → LLM payload 的链路边界，并明确无真实模型测试。
- **应纠正的工具表述**：list 有 glob 文件名筛选；它不提供文件内容 grep。write 与 diff/history 工具不等于精确编辑、完整变更集或安全 undo。
- **应纠正的沙箱表述**：不能把 Windows Job Object 的进程生存期管理升级描述为默认 OS 安全沙箱；当前开关关闭/allowlist 为空、POSIX 不支持，隔离范围和威胁模型有限。
- **应纠正的调度表述**：API 的立即返回状态仅是“派发”；默认 Study 目标缺失会导致后台失败。schedule router/store/daemon 存在不等于业务结果可成功取得。
- **应降级的竞品断言**：ZCode 本机 app.asar/插件包观察和历史 3.18.2 源码不是当前官方产品行为证明；Codex 第三方指南、未核对的开发者文档内容、迅速变化的模型/版本号不是一手证据。此类具体声明不纳入事实矩阵。
- **应保留但不夸大的项目能力**：目标/Workflow/DAG/子代理、Gateway/Mailbox、Skills、事件存储、Trace、评测、量化研究和管理 UI 都是可指认的代码资产；“与竞品相比独有/更强”、跨入口接线正确、运行成功或安全闭环尚无同口径实测。
- **未被简单归为缺失的维度**：会话编辑/重发、状态恢复、导出 API、后台任务、MCP server、网页搜索/读取、上下文 usage、Goal、研究/Run 页面、i18n/KaTeX/PR review/worktree/记忆加载等，须按代码、API、UI、执行链逐项标注，而不是根据旧报告的 ✓/✗ 字符直接判定。

## 5. 与现有补齐计划的差异

[《AgentNodes 功能补齐与实施计划》](./design/agent-capability-gap-closure-plan-20261128.md)已把同样的冲突列为事实边界，并规划 B0 能力基线、B1 权限与执行边界、B2 生命周期、B3 Plan、B4 搜索/编辑、B5 变更审阅、B6 图片/上下文、B9 MCP、B10 调度、B12 工作区/远程等。本文是**证据裁决和调研合并**，不是改写计划，也不授予实施授权。

对照后的重点：

- 计划中的 **B0 必须保留**：本次补充了静态结论，但没有代替固定部署配置的 HTTP→工具→模型/结果运行验收。
- **B1/B2/B3 先于功能扩建**：默认 shell、身份/权限、沙箱真实边界、队列/steer 与执行结果先定清楚。计划提出“Plan 服务端强制边界”，不能被 UI 标记代替。
- **B4/B5 依赖 B1/B2**：grep/list、精确编辑与文件回退需要路径授权、写前基线、冲突检测、审批和恢复范围；不能简单把“增加 apply_patch”列为无条件 P0。
- **B6 图片有静态断链证据**：可先用 mock/provider 测试做低风险复现，但验收仍需证实支持视觉的模型确实收到图片；不支持的模型必须显式拒绝或提示。
- **B9 MCP 按需**：先验收现有 skills 和 server；如确需 client，再以受信任配置、进程生命周期、工具授权、超时/审计设计最小接入，不预先承诺 OAuth/市场。
- **B10 Study/调度需产品决策**：若 Study 目标已移除，先决定拒绝、替换还是恢复能力；API/UI 不得以 `dispatched` 冒充成功。
- **B12、i18n、语音、浏览器、Computer Use、PR/GitHub、向量记忆等**按真实场景立项；外部产品有该能力不自动构成 AgentNodes 的必做项。
- 原计划中的优先级标为“讨论稿”。本报告不将两份比较稿的 P0/P1/P2 排名升级为已批准 roadmap。

## 6. 建议优先级（供计划校准，不是实施批准）

| 优先级 | 建议 | 完成条件 |
|---|---|---|
| **P0：基线与安全事实** | 固定目标部署；按 Web/API/TUI/Workflow/Gateway 区分 shell、权限、队列、MCP、图片和沙箱策略。 | 输出入口×配置表；实测拒绝、取消、断线恢复及不同用户/会话隔离；未隔离平台明示限制。 |
| **P0：生命周期与结果真实性** | 修正或明确当前 Study schedule target 的支持状态；让“已受理/运行中/完成/失败/结果”可观察。核验 STEER 安全点、Web FOLLOWUP 和暂停/继续。 | 自动化任务的失败不冒充成功；执行日志/最终结果可取回；无实际模型/E2E 证据的行为明确标待验。 |
| **P1：关键输入/编码闭环** | 复现图片断链；定义有权限的文件/目录上下文；评估受控内容搜索与精确编辑；补变更 diff、冲突和有限回退。 | 视觉模型确认收到图片；无匹配/多匹配/竞态/越权/路径越界均 fail closed；shell 副作用不伪称文件 undo 可恢复。 |
| **P1：扩展与编排闭环** | 复用已存在 Skills/SubAgent/Workflow/Trace，核验模型、并发、预算、取消、审批和结果归并；确有需要再立 MCP client。 | 至少完成一个真实端到端 Workflow/扩展用例，失败和授权边界可见；不得默认信任项目携带的服务器配置。 |
| **P2：条件扩展** | worktree/fork、远程执行、云任务、浏览器/Computer Use、语音、i18n、PR/GitHub、数学/向量记忆等。 | 明确用户场景、威胁模型、资源成本及验收指标后再立项；以同版本、同条件数据比较性能/可访问性。 |

**可保留的候选差异化方向**：自托管 Web/API、Workflow/Goal、量化研究、事件与预算治理、自动评测。它们是项目代码/产品方向证据，不是“竞品无此能力”或相对优势的证明。

## 7. 来源与限制

### 本地报告和计划

- [原报告 A：AgentNodes、ZCode 与 Codex 功能对比](./agent-competitor-capabilities-research-20261128.md)
- [原报告 B：AgentNodes × ZCode × Codex 全功能对比](./comparison-agentnodes-zcode-codex-20261128.md)
- [现有功能补齐计划（讨论稿）](./design/agent-capability-gap-closure-plan-20261128.md)

### AgentNodes 源码（本次核验重点）

- [聊天策略与 shell 默认](../src/agentnodes/apps/chat/policy.py) · [Web send_async](../src/agentnodes/interfaces/api/routers/chat.py) · [send turn](../src/agentnodes/apps/chat/send_turn.py)
- [Mailbox 合约](../src/agentnodes/kernel/orchestration/contracts.py) · [Mailbox 实现](../src/agentnodes/kernel/orchestration/mailbox.py) · [入口 adapter](../src/agentnodes/kernel/gateway/entry_adapters.py)
- [Composer 图片上传](../webui/frontend/src/components/chat/Composer.tsx) · [Chat schema](../src/agentnodes/interfaces/api/schemas/chat.py) · [LLM request payload](../src/agentnodes/foundation/llm/openai_client.py)
- [内置文件工具](../src/agentnodes/kernel/agent/builtin_tools/file_tools.py) · [默认工具注册](../src/agentnodes/kernel/agent/builtin_tools/__init__.py)
- [MCP server](../src/agentnodes/interfaces/mcp/server.py) · [API app/router mounting](../src/agentnodes/interfaces/api/app.py)
- [隔离执行策略](../src/agentnodes/kernel/agent/loop/_isolated_exec.py) · [隔离 seam](../src/agentnodes/kernel/agent/tools/isolation.py) · [Windows Job Object adapter](../src/agentnodes/kernel/agent/tools/_isolation_win32.py)
- [Schedule API](../src/agentnodes/interfaces/api/routers/schedule.py) · [Schedule executor](../src/agentnodes/apps/scheduled_research/executor.py)

### 厂商一手资料

- Z.ai：[Agent](https://zcode.z.ai/en/docs/agents) · [Edit History](https://zcode.z.ai/en/docs/edit-history) · [Safety Confirmation](https://zcode.z.ai/en/docs/safety-confirm) · [MCP](https://zcode.z.ai/en/docs/mcp-services) · [Plugins](https://zcode.z.ai/en/docs/plugin)
- Z.ai：[Goal](https://zcode.z.ai/en/docs/goal) · [Subagents](https://zcode.z.ai/en/docs/subagents) · [Dynamic Workflows](https://zcode.z.ai/en/docs/workflow) · [Scheduled Tasks](https://zcode.z.ai/en/docs/automations) · [Remote Development](https://zcode.z.ai/en/docs/remote-development) · [Browser Automation](https://zcode.z.ai/en/docs/browser-use)
- OpenAI：[Introducing the Codex app](https://openai.com/index/introducing-the-codex-app/) · [Inside the Codex sandbox](https://openai.com/index/inside-the-codex-sandbox/) · [Unrolling the Codex agent loop](https://openai.com/index/unrolling-the-codex-agent-loop/) · [OpenAI Codex repository](https://github.com/openai/codex)

**尚未证实事项**：ZCode 当前安装包与本机运行行为；Codex 本次无法通过 403 页面核实的精细客户端/MCP 声明；AgentNodes 图片真实模型输入、steer 安全点 E2E、各平台隔离的部署效果、Study/调度失败在 UI 的呈现、工作区多用户隔离。除非补充一手证据或实测，不应将其标成已完成能力。

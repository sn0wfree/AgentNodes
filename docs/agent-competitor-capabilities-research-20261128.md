# AgentNodes、ZCode 与 Codex 功能对比

> **性质**：功能调研与差距分析，不是实施承诺。  
> **日期**：2026-11-28。  
> **AgentNodes 基线**：本地 HEAD `9d362b94` 及当时工作区的只读源码检查；工作区存在其他未提交改动，相关能力需要在实施前重新核对。

## 1. 对比口径

- **AgentNodes**：区分「源码实现 / API 挂载 / Web 接线 / 真实运行验证」。本次主要是静态检查，之前的 Chat 页面实测仅覆盖部分场景；没有逐功能执行端到端验收。
- **ZCode**：主要依据当前[官方功能文档](https://zcode.z.ai/en/docs/agents)，以桌面产品为主。先前 [3.18.2 源码研究](./ui-zcode-source-research-20261114.md)是历史资料，不能代表现版；此前本机 `app.asar` 读取被沙箱策略拒绝，本次未重试或绕过，也未实测其当前运行界面。
- **Codex**：将桌面、CLI、IDE 和 Cloud 分开；桌面功能部分依据 [2026-02 发布文章](https://openai.com/index/introducing-the-codex-app/)，不等于所有客户端或现版均有相同行为。[官方帮助](https://help.openai.com/en/articles/11369540-using-codex-with-your-chatgpt-plan)列出当前 CLI、Cloud 和部分治理能力；开发者文档部分访问返回 403，未逐项核实。
- 「部分」表示存在部分组件或接口，**不等于完整可用**；「待确认」表示本次没有足够证据，不等于项目完全没有该能力。外部产品能力为厂商声明，而非本次实测。
- 前端是产品能力的一层，权限、隔离、持久化、恢复及运行时必须分别验证；不能根据一个页面、模块名或 API 声称端到端可用。

## 2. 核心结论

AgentNodes 不是从零开始：已具备会话聊天、流式事件、工具调用呈现、模型/人设选择、审批界面、会话搜索、目标与工作流页面、Trace 和量化研究相关界面。其主要差距更可能在**产品闭环**：可信执行边界、真实文件变更的审阅与恢复、上下文引用、任务与工作区隔离、扩展管理及跨环境交付。

不建议把 ZCode/Codex 全量功能照搬。AgentNodes 的目标/工作流和量化研究方向可以形成差异化，但也要先确认路由真实接线，尤其不能把仍在前端的页面当成可运行后端。

## 3. 功能矩阵

| 维度 | ZCode / Codex 官方资料 | AgentNodes 证据与判断 | 差距或下一步 |
|---|---|---|---|
| 对话与会话 | ZCode 按项目组织任务，可引用过往对话；Codex 桌面按项目组织线程。[ZCode](https://zcode.z.ai/en/docs/agents) · [Codex](https://openai.com/index/introducing-the-codex-app/) | **部分具备**：会话创建、标题、标签、星标、归档、删除和标题筛选见 [SessionSidebar](../webui/frontend/src/components/chat/SessionSidebar.tsx)；后端有消息、state、搜索接口 [web_session](../src/agentnodes/interfaces/api/routers/web_session.py)。 | 核对跨项目组织、筛选规模、独立工作区与跨端恢复的实际需求和契约。 |
| 会话分叉和历史恢复 | ZCode 支持从消息 fork，可在当前目录或新 worktree；当前目录 fork 不回滚文件。[ZCode](https://zcode.z.ai/en/docs/agents) | **待确认**：已有会话历史及 workflow 审批恢复，但不足以证明从任意对话点 fork 或文件回滚。 | 设计会话分叉时单独定义历史、文件、未提交修改及外部副作用的边界。 |
| 消息编辑与重新生成 | ZCode 可编辑最后一条消息并选择保留文件或先恢复可恢复的文件。[ZCode](https://zcode.z.ai/en/docs/edit-history) | **部分具备**：[MessageActions](../webui/frontend/src/components/chat/MessageActions.tsx) 提供复制、重新发送和本地反馈；有消息编辑 UI。 | “重新发送”不等于按原参数完整重跑，也不等于文件回滚；需核对历史参数、附件及副作用。 |
| 输入与上下文引用 | ZCode `+` 添加截图、文档和文件，`@` 引用文件、目录、插件和会话；`/`、`$` 可调用命令或 skill。[ZCode](https://zcode.z.ai/en/docs/agents) | **部分具备**：[Composer](../webui/frontend/src/components/chat/Composer.tsx) 支持图片、草稿、斜杠命令、人设/模型和发送；[slashCommands](../webui/frontend/src/components/chat/slashCommands.tsx) 定义多种命令。 | 统一文件/目录/会话引用和附件体验未在主聊天入口证实；应先确定权限、数据和可追溯的引用契约。 |
| 上下文用量 / 压缩 | ZCode 提供上下文和用量体验；本次没有同条件验证当前用量算法。[ZCode](https://zcode.z.ai/en/docs/agents) | **部分具备**：用量小环、明细、状态条与压缩命令见 [Composer](../webui/frontend/src/components/chat/Composer.tsx)、[ContextUsageBar](../webui/frontend/src/components/chat/ContextUsageBar.tsx)；明细已接数据的历史核查见[专项](./design/frontend-p0-low-cost-high-value-20261127.md)。 | 补点击、键盘与触屏可访问性；明确估算/实测来源。保留用户确认的单色小环。 |
| 模型与供应商 | ZCode 官方说明模型与 effort 选择；Codex 不同产品面和账户可用性不同。[ZCode](https://zcode.z.ai/en/docs/agents) · [Codex](https://help.openai.com/en/articles/11369540-using-codex-with-your-chatgpt-plan) | **具备基础**：模型适配层见 [provider](../src/agentnodes/foundation/llm/provider/__init__.py)，前端支持供应商和模型配置 [LLMSection](../webui/frontend/src/components/settings/LLMSection.tsx) 与会话选择 [ComposerStatusBar](../webui/frontend/src/components/chat/ComposerStatusBar.tsx)。 | 配置存在不代表密钥、端点和全部模型已可用；核对切换、能力差异和错误反馈的真实链路。 |
| 工具执行 | ZCode 声明可搜索、编辑、命令、浏览器等；Codex 有本地工具和各表面扩展能力。[ZCode](https://zcode.z.ai/en/docs/agents) · [Codex](https://help.openai.com/en/articles/11369540-using-codex-with-your-chatgpt-plan) | **具备基础**：[chat_loop](../src/agentnodes/kernel/agent/factory/chat_loop.py) 使用[默认工具注册表](../src/agentnodes/kernel/agent/builtin_tools/__init__.py)，包含文件读写；Web 和 shell 注册受依赖及策略影响。[ToolCallBlock](../webui/frontend/src/components/chat/ToolCallBlock.tsx) 呈现状态、参数和结果。 | 核实目标部署中各工具的可用性、运行环境、超时/取消和出错恢复；注册不代表请求必然成功。 |
| 运行中控制与队列 | ZCode 文档有排队和编辑排队消息；Codex 多任务能力依客户端而异。[ZCode](https://zcode.z.ai/en/docs/edit-history) · [Codex](https://openai.com/index/introducing-the-codex-app/) | **部分具备**：发送与取消见 [Composer](../webui/frontend/src/components/chat/Composer.tsx)，[QueuePauseBanner](../webui/frontend/src/components/chat/QueuePauseBanner.tsx) 提供暂停后继续。 | 队列可见性、编辑/重排/撤回以及运行中引导不是已有证据；先确认服务端语义，不直接仿制按钮。 |
| Plan 与目标 | ZCode 有 Plan 模式及可暂停/恢复的 Goal 工作流。[ZCode Plan](https://zcode.z.ai/en/docs/safety-confirm) · [Goal](https://zcode.z.ai/en/docs/goal) | **部分具备**：界面有 Plan/Build 选择、目标和待办组件；workflow 有运行与审批接口 [workflow](../src/agentnodes/interfaces/api/routers/workflow.py)。 | 计划的可编辑审核、批准后执行、预算和完成证据需逐链验证；Plan 文案不能单独证明 OS 级只读隔离。 |
| 多 Agent 与工作流 | ZCode 子代理和动态工作流支持受限配置与阶段编排；Codex CLI / 桌面支持多 Agent 与任务视图。[ZCode](https://zcode.z.ai/en/docs/subagents) · [workflow](https://zcode.z.ai/en/docs/workflow) · [Codex](https://help.openai.com/en/articles/11369540-using-codex-with-your-chatgpt-plan) | **部分具备**：workflow API 已挂载；前端有 [DAG 编辑及运行页面](../webui/frontend/src/components/workflow/DefinitionWorkflowPage.tsx) 和目标展示。默认工具表注册 [SubAgentTool](../src/agentnodes/kernel/agent/builtin_tools/subagent_tool.py)，其实现规定单轮最多 5 个且禁止嵌套；不保证使用父请求同一模型配置。 | 与通用并行任务看板不是同一概念；验证角色、并发、结果归并、失败恢复及隔离后再设计统一体验。 |
| 文件变更审核 / 撤销 | ZCode Review 和单轮 Undo 有明确安全检查，终端修改不在撤销范围；Codex 桌面发布文章描述线程内 diff 和评论。[ZCode](https://zcode.z.ai/en/docs/edit-history) · [Codex](https://openai.com/index/introducing-the-codex-app/) | **部分具备**：[FileEditBlock](../webui/frontend/src/components/chat/FileEditBlock.tsx) 是简单逐行展示，不证明完整变更集或可安全撤销。 | 重点缺口候选：可信变更来源和基线、真实 diff、冲突检测、逐文件审核、回退及审计；明确不包含 shell/外部副作用。 |
| 工具审批和沙箱 | ZCode 支持单次/项目范围审批及权限模式；Codex 有受配置约束的审批/隔离能力。厂商许可模式本身不证明 OS 隔离。[ZCode](https://zcode.z.ai/en/docs/safety-confirm) · [Codex](https://openai.com/index/introducing-the-codex-app/) | **部分具备**：[审批对话框](../webui/frontend/src/components/chat/PermissionRequestDialog.tsx) 有允许/拒绝一次或持续及参数预览；[chat_loop](../src/agentnodes/kernel/agent/factory/chat_loop.py) 接入权限 evaluator/gateway。[sandbox 协议](../src/agentnodes/kernel/agent/sandbox/protocol.py) 不能证明全部工具已强隔离。 | 先厘清实际执行边界、不同工具权限和越界行为；逐路由鉴权及真实部署隔离需专项验证，禁止仅以“Plan”或审批弹窗宣称安全。 |
| Skills、插件、MCP | ZCode 插件可打包 skills、命令、子代理、MCP 和 hooks；Codex 插件可含 skills/apps，受产品面及管理策略约束。[ZCode](https://zcode.z.ai/en/docs/plugin) · [MCP](https://zcode.z.ai/en/docs/mcp-services) · [Codex](https://help.openai.com/en/articles/11369540-using-codex-with-your-chatgpt-plan) | **部分具备**：[SkillRegistry](../src/agentnodes/kernel/skills/registry.py) 存在，默认聊天工具表注册了 `list_skills` 和 `load_skill`，属按需加载；另有独立 [MCP stdio server](../src/agentnodes/interfaces/mcp/server.py)，聊天 HTTP app 的路由清单未见 MCP 挂载。 | MCP server 不等于聊天作为 MCP client 接入外部服务；信任、授权和管理 UI 须另行验证。 |
| 工作区 / 并行隔离 | ZCode 支持 fork 到 worktree；Codex 桌面文章描述按项目的 worktree 隔离。[ZCode](https://zcode.z.ai/en/docs/agents) · [Codex](https://openai.com/index/introducing-the-codex-app/) | **待确认**：项目有 workspace 配置与 workflow，不足以证明聊天多任务具备隔离 worktree、分支切换和并行合并。 | 如果目标包含编码 Agent，需定义隔离位置、未提交改动、产物归并和清理权限；不要把新页面当作隔离实现。 |
| 文件 / 终端 / 浏览器 | ZCode 桌面文档描述文件、终端、浏览器和 Review；Codex 桌面帮助描述浏览器及受审批控制的 CDP。[ZCode](https://zcode.z.ai/en/docs/ADE-tools) · [browser](https://zcode.z.ai/en/docs/browser-use) · [Codex](https://help.openai.com/en/articles/11369540-using-codex-with-your-chatgpt-plan) | **部分 / 待确认**：工具和文件变更组件存在；本次未确认产品提供可交互 IDE 级文件树、终端或受控浏览器工作台。 | 按用户任务决定是否需要；读取/抓网页不同于可交互浏览器，shell 工具也不同于完整终端。 |
| 定时与后台 | ZCode 定时任务管理和历史为本机执行；Codex 发布文章描述自动任务及审核队列，Cloud 使用托管环境。[ZCode](https://zcode.z.ai/en/docs/automations) · [Codex app](https://openai.com/index/introducing-the-codex-app/) · [Cloud](https://help.openai.com/en/articles/11369540-using-codex-with-your-chatgpt-plan) | **部分具备**：[schedule](../src/agentnodes/interfaces/api/routers/schedule.py) 的手动运行接口立即返回已派发，不代表执行成功；默认 `study` 目标随后会在[执行器](../src/agentnodes/apps/scheduled_research/executor.py)报错，另有 `autoresearch` 路径。 | 先验证调度触发、实际执行、持久化、结果通知和失败恢复；本地运行与机器离线仍继续的云任务应区分。 |
| 运行可观测性 | ZCode 文档描述工作流阶段、用量视图；Codex CLI 有 Agent view 和使用统计。[ZCode](https://zcode.z.ai/en/docs/usage-stats) · [Codex](https://help.openai.com/en/articles/11369540-using-codex-with-your-chatgpt-plan) | **具备基础**：[TraceViewer](../webui/frontend/src/components/chat/TraceViewer.tsx) 有事件时间线；[admin](../src/agentnodes/interfaces/api/routers/admin.py) 有 metrics、audit 等入口。 | 校验数据来源、权限、跨任务定位、延时及错误归因；估算 token 不等于计费用量。 |
| 登录 / 管理 | Codex 官方列出账户、组织策略及部分企业治理能力。[Codex](https://help.openai.com/en/articles/11369540-using-codex-with-your-chatgpt-plan) | **具备基础**：[app](../src/agentnodes/interfaces/api/app.py) 注册鉴权和路由；[authz](../src/agentnodes/interfaces/api/authz.py) 提供会话归属检查。 | 存在中间件或部分归属检查，不代表所有路由、角色权限及隔离已经完整审计。 |
| 平台与部署 | ZCode 官方描述 SSH、WSL、Docker 远程工作区；Codex 提供本地客户端和受资格约束的 Cloud。[ZCode](https://zcode.z.ai/en/docs/remote-development) · [Codex](https://help.openai.com/en/articles/11369540-using-codex-with-your-chatgpt-plan) | **部分 / 待确认**：AgentNodes 有 Web、CLI 服务和多层运行时，但不能据此认定具备跨设备任务迁移、托管云环境或远程工作区管理。 | 若实际目标是本地研究工具，不必为功能对齐直接建设云平台；优先确定安全边界和部署场景。 |
| 可访问性与响应式 | 本次主要依据官方能力说明，未对竞品进行键盘/触屏实测。 | **部分具备**：双主题与基础快捷键；前次实测有 375px 菜单遮挡、768px 三栏拥挤、Escape 和环明细可达性问题，见[前端对比](./ui-zcode-comparison-20261127.md)。 | 这些是已观察到的实际缺陷，优先于未验证的竞品功能清单。 |

## 4. AgentNodes 的差异化能力

- [右侧面板](../webui/frontend/src/components/layout/RightPanel.tsx)关联目标、上下文和量化表现/图表；不必把通用编码产品的界面照搬到量化研究场景。
- [工作流页面](../webui/frontend/src/components/workflow/DefinitionWorkflowPage.tsx)包含 DAG、执行状态、审批和历史视图相关实现；是否在目标部署中完整可用需逐项验收。
- Study、Run、因子和策略等前端页面存在，但页面路由不等于后端已挂载或实际可用。当前 [API 工厂](../src/agentnodes/interfaces/api/app.py)明确标注 `/api/study` 已移除；Study 页面不能算成已接通。Run 及其他页面的端到端状态仍需核查。

## 5. 建议优先级

1. **可信基础，先验证后补齐**：权限策略、实际工具执行边界、SSE/任务恢复、错误状态与审计；对现有能力做端到端验收。隔离缺口未确认前不要宣称“沙箱安全”。
2. **工作结果闭环**：真实变更清单、来源/基线、可阅读 diff、文件冲突检查与可恢复范围；先定义不可回滚的 shell 和外部副作用，再讨论 Undo。
3. **输入和过程体验**：修复已观察的窄屏与可访问性问题；明确上下文附件、模型/模式、运行状态、队列及失败信息。引用与 steer 等新增能力须先有后端语义。
4. **多 Agent 与扩展**：先验证现有 workflow、skill 和 MCP 的默认接线，再补统一状态、权限、可观测性和扩展管理；不要重复建设已存在的运行时。
5. **按目标选择平台能力**：工作区隔离、远程执行、调度、浏览器和云任务按真实场景分期，不把 Codex Cloud 或 ZCode 远程开发作为默认必做。

## 6. 需要补充的验证

1. 固定目标部署及配置，列出实际挂载路由、默认工具、模型和扩展；验证权限拒绝、断线恢复、取消以及跨会话隔离。
2. 在测试工作区分别执行文件读取、编辑、命令、审批、变更查看和失败恢复，记录真实可撤销边界，避免操作用户实际数据。
3. 验证 workflow、调度与 Study/Run 的实际启动、暂停、恢复和结果获取；确认前后端版本一致。
4. 在授权允许的情况下，同版本实测 ZCode 与 Codex 对应客户端的关键路径，补充视觉及可访问性证据。性能必须同硬件、场景和采样方法测量，本次不排名。

本次调研没有修改 AgentNodes 业务代码；现有未提交工作不属于本报告。

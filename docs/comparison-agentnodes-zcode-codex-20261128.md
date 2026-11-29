# AgentNodes × ZCode × Codex 全功能对比与差距分析

> **性质**：调研，不是实施方案或已批准的路线图。
> **日期**：2026-11-28。
> **问题**：以 ZCode（本机 4.0）与 OpenAI Codex 为参照，AgentNodes 还缺什么。

## 1. 结论（TL;DR）

AgentNodes 的**内核编排能力不弱反强**（Swarm/Workflow/Gateway/Ticket/RSI/评测闭环是两家都没有或没公开的），差距集中在**编码 agent 的日常使用面**。按优先级：

| 级别 | 缺口 | 一句话 |
|---|---|---|
| **P0** | MCP client | 只有 server 没有 client，接不进外部工具生态；ZCode/Codex 都是完整 client（OAuth/市场/异步启动） |
| **P0** | 精确编辑工具 | 只有 `write` 全量覆写，无 str_replace/apply_patch 类最小 diff 编辑 |
| **P0** | 图片输入断链 | WebUI 能上传图片（base64），但 LLM client 请求构造不支持图片消息——传了也吃不到（代码盘点推断，需实测确认） |
| **P0** | 跨平台沙箱 | 隔离执行只有 Windows Job Object（POSIX 显式禁用）；代码自认文本 hard-deny 拦不住 shell 重定向 |
| **P0** | 代码搜索工具 | 无 grep/glob 类工具；shell 又默认关，agent 找代码只能 read/list 硬翻 |
| **P1** | 会话 fork / 回合导航 / checkpoint | ~~事件层 `branch_id` schema 已备但恒为 "main"（Phase D），UI 无 rewind/undo/checkpoint~~ **已实施（2026-11-28）**：新会话分叉 + 三消息动作（重试本回合/编辑并分叉/从此分叉），见 [session-fork-turn-navigation-plan-20261128.md](./design/session-fork-turn-navigation-plan-20261128.md)；分支间 `< >` 切换仍留 Phase D |
| **P1** | Worktree 并行 | ZCode（v3.18+ fork 到 worktree）与 Codex（managed worktrees、/worktree）都有；AgentNodes 无 |
| **P1** | Plan 模式实质化 | WebUI 有 Plan/Build 切换，但后端无 update_plan 工具、无只读强制；ZCode 计划模式禁高风险操作，Codex 有 update_plan 工具 |
| **P1** | 导出/分享接线 | `/chat/session/{id}/export` 端点已存在，前端无入口 |
| **P2** | 多模态/浏览器/语音/computer use、PR review、GitHub 集成、i18n、数学公式、向量记忆、子代理独立模型、远程常驻会话 | 视产品定位选做 |

AgentNodes **独有且应保持**的差异化：RSI 提案-验证-回滚闭环（Tier0 冻结 + held-in/out 双集 + kill-switch）、SQLite 事件溯源会话（FTS5 + 投影器 + fork schema）、Ticket/Mailbox(三 lane)/BudgetGate/Gateway 准入体系、Swarm 37 preset + Workflow approval 断点续跑、golden 双集 + SWE-bench + nightly 基线、**多用户自托管 WebUI**（JWT + admin，两家桌面端都是单用户）。

## 2. 范围与证据分级

- **[A] 源码实测**：AgentNodes 本仓库代码（本次两轮盘点，路径见正文引用）；ZCode 3.18.2 解包研究（[ui-zcode-source-research-20261114.md](./ui-zcode-source-research-20261114.md)，**历史快照**）。
- **[B] 本机实证**：ZCode 4.0.0.10870 安装目录的 19 个插件包清单；官方 changelog（v3.15→4.0）；ZCode 运行环境暴露的会话/调度协议面（session/fork/cron/off-peak/plan-mode 等）。
- **[C] 文档声明**：Codex 依据第三方详细指南（v0.172.0，2026-11）+ 官方 README + 官网；官方 changelog 抓取被 403 拒绝，未经官方逐条核验。市场调研中 Cursor/Claude Code/Copilot 的结论见 [ui-agent-market-research-20261127.md](./ui-agent-market-research-20261127.md)。
- **[D] 推断/未验证**：静态代码推断运行行为（如图片断链）；bundle 字符串不等于功能可用。

边界：本次未对任何产品做同条件运行验收；ZCode 4.0 的 app.asar 读取仍受沙箱策略限制，4.0 结论以 [B] 类证据为准，不自动沿用 3.18.2 快照。

## 3. 三方定位概览

| | AgentNodes | ZCode 4.0 | Codex（2026-11） |
|---|---|---|---|
| 形态 | Python 框架 + 自托管 WebUI + TUI | Electron 桌面端 + Ink TUI 内核（共享 zcode.cjs） | 开源 CLI + 桌面 app + IDE 扩展 + Web 云 + SDK |
| 模型 | 7 provider adapter + fallback + profile 路由 | GLM-5.4 预置（1M ctx）+ Kimi/MiniMax/MiMo 可配 | GPT-6.2 系 + Bedrock/Vertex/OSS + model catalog |
| 用户模型 | **多用户自托管**（JWT/admin） | 单用户桌面 + 手机 Remote + 飞书/微信 Bot | 个人 + ChatGPT 套餐 + Enterprise |
| 强项 | 编排/治理/评测/RSI | 全能桌面工作台（浏览器/文档/多端） | 工程深度（沙箱/review/云并行/生态） |

## 4. 全功能矩阵

✓=有 · ◐=部分/有条件 · ✗=无 · （括号=证据级别与关键差异）

### A. 交互入口

| 功能 | AgentNodes | ZCode 4.0 | Codex |
|---|---|---|---|
| CLI/TUI | ✓ Textual TUI+REPL+20 子命令 [A] | ✓ Ink TUI 内核，桌面共享 [A/B] | ✓ 全屏 TUI、exec、queue、daemon [C] |
| 桌面 GUI | ✗（浏览器 WebUI 代替） | ✓ Electron 多进程 [A] | ✓ codex app（Windows 2026-03+）[C] |
| Web / 自托管 | ✓ FastAPI+React，多用户 JWT [A] | ◐ 远程会话（官方服务）[B] | ✓ chatgpt.com/codex cloud tasks [C] |
| IDE 插件 | ✗ | ✗ | ✓ VS Code/Cursor/Windsurf [C] |
| 手机/Bot | ✗ | ✓ 手机 Remote、飞书/微信 Bot、富文本续答 [B] | ✓ ChatGPT mobile、Slack [C] |
| MCP server（对外） | ✓ 14 工具，stdio+SSE [A] | ◐（主要作为 client） | ✓ app-server/remote-control [C] |
| 编程 SDK | ◐ Python 库可直接用，无正式 SDK 面 | ◐ ACP/CLI | ✓ TypeScript/Python SDK [C] |

### B. Agent 核心循环

| 功能 | AgentNodes | ZCode 4.0 | Codex |
|---|---|---|---|
| ReAct+工具循环 | ✓ + no-progress 检测/熔断 [A] | ✓ | ✓（agent loop 官方有博文）[C] |
| 流式输出 | ✓ 词边界平滑渐显 [A] | ✓ 逐词渐显 [B] | ✓ |
| Thinking/reasoning | ✓ reasoning_content+`<think>` 切分 [A] | ✓ | ✓ reasoning summary [C] |
| Plan 模式 | ◐ WebUI Plan/Build 切换+planner toolset；无 update_plan 工具/只读强制 [A] | ✓ 计划模式禁高风险 [B] | ✓ update_plan 工具+plan mode [C] |
| 子代理 | ✓ task 工具（≤5、禁嵌套、白名单）[A] | ✓ 后台默认、独立模型、看板 [A/B] | ✓ multi-agent v2、codex agents [C] |
| 上下文压缩 | ✓ 95% 阈值 LLM 摘要+自动触发 [A] | ✓ /compact、修复切模型丢上下文 [B] | ✓ /compact、auto_recap [C] |
| 排队/steer | ✓ Mailbox 三 lane（FOLLOWUP/INTERRUPT/STEER 合批注入）[A] | ✓ steerQueued/Drained 协议+排队消息可编辑 [A/B] | ✓ queued follow-ups、instant interrupt [C] |
| **checkpoint/rewind/undo** | ✗（仅 goal 崩溃 checkpoint；会话 fork schema 备而未用）[A] | ✓ checkpoint×30+TurnNavigator+forkToWorktree [A] | ✓ resume/fork/thread links [C] |
| 中断/取消 | ✓ cancel API+RunCancelled [A] | ✓ | ✓ |

### C. 工具生态

| 功能 | AgentNodes | ZCode 4.0 | Codex |
|---|---|---|---|
| 文件读/写 | ✓ read/list/write/git_diff/list_history [A] | ✓ | ✓ |
| **精确编辑（edit/patch）** | ✗ 仅 write 全量覆写 [A] | ✓ | ✓ apply_patch [C] |
| Shell | ◐ opt-in（env 开关）+run_bg_command [A] | ✓ 内置终端 xterm+node-pty、Git Bash 优先 [A/B] | ✓+codex sandbox 命令 [C] |
| 后台任务 | ✓ start/status/wait/log/kill+stall 看门狗 [A] | ✓ 子任务默认后台 [B] | ✓ cloud/daemon [C] |
| Web 搜索/抓取 | ✓ websearch/webfetch/read_document(PDF) [A] | ✓ +内置浏览器 | ✓ web search [C] |
| **代码搜索（grep/glob）** | ✗ [A] | ✓ 项目搜索 [B] | ◐ 经 shell |
| Todo | ✓ todowrite+浮动面板 [A] | ✓ | ✓ |
| Skills | ✓ SKILL.md+skills-lock 锁 GitHub 包 [A] | ✓ 50+ 内置、会话中增删生效、skill-creator [B] | ✓ skills 系统+catalog [C] |
| 插件机制 | ◐ combo yml+entry_points，无市场 [A] | ✓ 插件市场/商店/一键更新、MCP App UI 插件 [B] | ✓ Agent Plugins 市场远程安装 [C] |
| **MCP client** | ✗ [A] | ✓ 异步启动+OAuth+配置界面 [B] | ✓ add/login/OAuth/elicitation/tool search [C] |
| Gen-UI（工具可视化） | ◐ HtmlBlock 沙箱 iframe+JsonActionCard [A] | ✓ inline 片段+MCP Apps（ext-apps 2.0）[A] | ◐ Apps connectors [C] |
| 文档/办公（docx/xlsx/pptx/pdf 读写） | ◐ 只读 PDF | ✓ 四件套+内置 LibreOffice/Python/Poppler+design 生图 [B] | ✗（靠 skills） |

### D. 沙箱与权限

| 功能 | AgentNodes | ZCode 4.0 | Codex |
|---|---|---|---|
| 权限分级 | ✓ allow/ask/deny+L0-L4 模式+审批持久化 [A] | ✓ 授权时选模式、可记住完全访问 [B] | ✓ approval policies+permission profiles [C] |
| 硬保护 | ✓ 6 类 hard-deny（.ssh/.aws/.env/提权/metadata）+脱敏 [A] | ◐ 收紧校验、敏感提示过滤 [B] | ✓ credential masking、.aws 保护、DNS 预检 [C] |
| **OS 级沙箱** | ◐ Windows Job Object 已验证；**POSIX 禁用**、opt-in [A] | ◐ 自主模式确认+脚本沙箱（无 OS 级声明）[B] | ✓ Seatbelt/bubblewrap/seccomp/mxc 全平台 [C] |
| 企业管控 | ◐ JWT 多用户+admin | ◐ 团队套餐 | ✓ enterprise grants、admin controls [C] |

### E. 会话系统

| 功能 | AgentNodes | ZCode 4.0 | Codex |
|---|---|---|---|
| 持久化 | ✓ SQLite 事件溯源+FTS5+投影器 [A] | ✓ 本地 DB+远程同步 [A/B] | ✓ rollout 文件 [C] |
| 恢复/续跑 | ✓ queue/resume+TUI resume（CLI resume 标注 stub）[A] | ✓ 崩溃重启一键恢复 [B] | ✓ resume [C] |
| **fork 分叉** | ◐ 事件级 fork 实现，branch 恒 "main"（Phase D），无 UI [A] | ✓ forkSession+fork 到 worktree+自动编号 [A/B] | ✓ fork [C] |
| 归档/置顶/标签 | ✓ star/archive/tags/时间分组 [A] | ✓ 归档+永久删除+按项目归档 [B] | ◐ pinning/grouping [C] |
| 全文搜索 | ✓ FTS5+高亮+角色过滤 [A] | ✓ | ◐ |
| 导出/分享 | ◐ 端点在、UI 未接线 [A] | ✓ 分享有效期+管理页+导出 [B] | ✓ /export md、/import Claude Code/Cursor [C] |

### F. 多智能体编排（AgentNodes 强区）

| 功能 | AgentNodes | ZCode 4.0 | Codex |
|---|---|---|---|
| DAG 多智能体并行 | ✓ SwarmRuntime 分层并行+hooks+条件边，37 preset [A] | ✓ 工作流+运行中改并发 [B] | ◐ subagents+message board [C] |
| 工作流编译/断点续跑 | ✓ approval 节点切段+GraphInterrupt resume [A] | ✓ 保存复跑+配额暂停自动继续 [B] | ◐ cloud async |
| 画布可视化 | ✓ @xyflow DAGPage+OrchestratorChat 回写（导航入口已撤，URL 可达）[A] | ✓ 工作流侧栏 | ◐ TUI workspace |
| 预算治理 | ✓ BudgetGate+三维预算（token/成本/时长）[A] | ◐ 配额/套餐 | ◐ usage 统计 |

### G. 自动化与调度

| 功能 | AgentNodes | ZCode 4.0 | Codex |
|---|---|---|---|
| 定时任务 | ✓ cron/interval+HTTP 管理（进程内 JSON，重启惰性恢复；5 字段 cron）[A] | ✓ 自动化任务+审核队列 [B] | ✓ 后台定时任务 [C] |
| 错峰调度 | ✗ | ✓ off-peak 套餐+调度 [B] | ✗ |
| 远程常驻会话 | ✗ | ✓ 本地断连不影响远程 [B] | ✓ cloud tasks 异步 [C] |

### H. 多模态与设备

| 功能 | AgentNodes | ZCode 4.0 | Codex |
|---|---|---|---|
| 图片输入 | ◐ **WebUI 可上传，LLM client 未构造图片消息（疑断链，[D] 需实测）** | ✓ GLM-5.4 视觉+标注编辑 [B] | ✓ 附件+Kitty/Sixel 预览 [C] |
| 语音输入 | ✗ | ✓ 实时转文字+快捷键 [B] | ✓ /voice realtime WebRTC [C] |
| 内置浏览器 | ✗（仅 HtmlBlock 沙箱预览） | ✓ AutoGLM 操作+点选元素+权限管理+导出 [A/B] | ◐ 浏览器扩展+CDP flag [C] |
| Computer use | ✗ | ✓ zcode-cua+多会话光标 [B] | ◐ Terra 模型+Guardian 评分 [C] |
| 移动设备模拟 | ✗ | ✓ android/ios 模拟器插件 [B] | ✗ |

### I. Git / 代码协作

| 功能 | AgentNodes | ZCode 4.0 | Codex |
|---|---|---|---|
| Git 基础 | ✓ git_diff 工具+run 后自动 commit [A] | ✓ 状态卡+分支图 [B] | ✓ |
| Worktree 并行 | ✗ | ✓ | ✓ managed worktrees [C] |
| PR review | ✗ | ◐ | ✓ codex review+GitHub code review+auto_review [C] |
| CI/CD | ◐ GitHub Actions 仅自测 E2E | ✗ | ✓ GitHub Action [C] |

### J. 记忆 / i18n / 评测

| 功能 | AgentNodes | ZCode 4.0 | Codex |
|---|---|---|---|
| 跨会话记忆 | ✓ 文件式 MEMORY.md+frontmatter+打分检索 [A] | ✓ 每设备+项目记忆 [B] | ✓ memories_v2 [C] |
| 向量检索 | ✗（关键词+词元打分） | ？ | ？ |
| AGENTS.md 加载 | ？未盘点到加载机制（GLOSSARY/分层规约在仓库但接入未确认） | ✓ [B] | ✓ 首创推广 [C] |
| i18n | ✗ 中文硬编码 | ✓ 7 语言 | ◐ |
| 数学公式渲染 | ✗（无 katex） | ✓ KaTeX | ✓ TeX [C] |
| 评测/回归 | ✓✓ golden 双集+SWE-bench 适配+nightly 基线+scorecard [A] | ✗ 无公开机制 | ◐ 内部 |
| RSI 自进化 | ✓✓ 提案→双集验证→回滚/kill-switch+Tier0 冻结 [A] | ✗ | ✗ |

## 5. AgentNodes 缺口清单（建议优先级）

### P0——编码 agent 核心断链

1. **MCP client**（`interfaces/mcp/` 只有 server）。没有它，"工具生态"无从谈起：ZCode 有市场+OAuth+异步启动，Codex 有 elicitation+tool search。建议先做 stdio client+配置文件，再补 OAuth。
2. **精确编辑工具**：`write` 全量覆写在大文件/高频编辑场景又慢又危险（token 翻倍、误覆盖）。str_replace 类 edit 是 Claude Code/Codex/ZCode 的标配。permission 枚举里已有 EDIT 位，注册表没接。
3. **图片输入断链**：前端上传→后端 `openai_client.py` 请求构造不含 image content part。model_catalog 已有 `supports_vision` 能力位，只差 client 消息构造。**此条为代码盘点推断，实施前先实测复现。**
4. **跨平台沙箱**：`isolation.py` POSIX 显式 `supported()=False`；而 schema.py 自认文本 hard-deny 拦不住 shell 重定向。若定位是自托管多用户服务，Linux 无沙箱=租户隔离缺口。
5. **代码搜索工具**：加 grep/glob 两个只读工具（自动放行档），成本极低、体感提升最大；否则 agent 在无 shell 环境下只能 read/list 硬翻。

### P1——会话与并行

6. **fork/checkpoint/回合导航**：事件溯源 schema（branch_id/seq 唯一键）已就绪，是**别家要重构才能有的地基**，缺的只是激活（Phase D）+ UI。ZCode 的 checkpoint×30 证明这是高频刚需。
7. **Worktree 并行**：配合 fork，做"一个 goal 多个并行尝试"。
8. **导出/分享接线**：后端端点已在，纯前端工作。
9. **Plan 模式实质化**：把 WebUI 的 Plan/Build 切换接到后端（update_plan 工具+plan 档下 ASK 全部写操作）。

### P2——按定位选做

10. PR review / GitHub 集成（若保持自托管定位，可做 webhook+review bot）。
11. i18n（前端已 react-intl 缺位，中英抽取）、KaTeX、字号设置（已有 disabled 占位）、导出 UI。
12. 语音/浏览器/computer use/移动模拟——ZCode 的差异化区，除非产品要对打桌面端，否则不建议追。
13. 向量记忆、子代理独立模型、按任务模型路由、远程常驻会话、cron 持久 daemon。

## 6. 不该砍的独有优势

- **RSI 闭环 + golden 双集评测**：两家都没有可对照的公开物；这是"自我进化框架"定位的立身之本。
- **事件溯源会话 + 投影器**：fork/checkpoint/时间旅行调试的地基，激活成本远低于 ZCode/Codex 补同类能力的成本。
- **Gateway/Ticket/Mailbox/BudgetGate 治理面**：多租户自托管场景下是 ZCode/Codex（单用户桌面为主）没有的。
- **多用户 WebUI + admin**：差异化在于"团队自托管 agent 服务"，不必单用户桌面化。

## 7. 来源

- AgentNodes：本次两轮代码盘点（src/agentnodes、webui/frontend），关键路径已在矩阵标注。
- ZCode：本机 4.0.0.10870 安装目录（19 插件包）；[官方 changelog](https://zcode.z.ai/cn/changelog)；[ui-zcode-source-research-20261114.md](./ui-zcode-source-research-20261114.md)（3.18.2 快照）；运行环境协议面。
- Codex：[openai/codex](https://github.com/openai/codex)、[openai.com/codex](https://openai.com/codex)、[Codex CLI Guide 2026](https://blakecrosley.com/guides/codex)（第三方，v0.172.0）、[Inside the Codex sandbox](https://openai.com/index/inside-the-codex-sandbox)。
- 既有调研：[ui-zcode-comparison-20261127.md](./ui-zcode-comparison-20261127.md)、[ui-agent-market-research-20261127.md](./ui-agent-market-research-20261127.md)。

本次仅调研，未修改项目代码或业务数据。

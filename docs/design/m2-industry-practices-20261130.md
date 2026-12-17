# M2 业界对标：权限/隔离/队列/恢复/取消（2026-11-30）

> **性质**：业界实践调研（research 技能产出，一手来源优先，每条带 URL）。
> 服务对象：[m2-baseline-findings-20261130.md](./m2-baseline-findings-20261130.md)
> §4 待裁决事项 D1-D5。
> 无法确证之处标注「未证实」。

## 轴 1 · 权限/审批模型

**Claude Code**：规则分 allow/ask/deny，求值顺序 deny → ask → allow 首条命中生效；任何作用域 deny 压倒任何作用域 allow。规则作用于 Bash/PowerShell（前缀+通配）、Read/Edit（gitignore 风格路径）、WebFetch(domain:)、MCP。官方明确「**权限规则不是安全边界**」（文本匹配可绕过），OS 级强制需靠沙箱。审批持久化：Bash/WebFetch「don't ask again」写入 `.claude/settings.local.json`（仓库级）；文件编辑批准仅当次会话。配置层级 managed > user > project > local > CLI flag。来源：<https://code.claude.com/docs/en/permissions>

**Codex CLI**：`approval_policy` = untrusted / on-request / never（+granular），on-failure 已废弃；`sandbox_mode` = read-only / workspace-write / danger-full-access，默认 workspace-write + on-request。配置 `~/.codex/config.toml`（用户级）与项目级（需 trust）；rules 支持 allow/prompt/forbid 命令前缀。来源：<https://developers.openai.com/codex/concepts/sandboxing> 、<https://developers.openai.com/codex/config-reference>

**opencode**：per-tool ask/allow/deny，后匹配优先，默认 effect = ask。审批可回 once/always/reject；always 持久化为项目级 allow 规则且**永不覆盖显式 deny**。来源：<https://opencode.ai/docs/permissions/>

**共性**：审批决策固化为**配置文件中的文本规则**（仓库/项目/全局三级），非服务端 DB；approve-then-save 是三家共同形态。审批等待超时：三家均无文档化超时（交互式等待）——服务端场景超时策略**未证实**。

## 轴 2 · 命令执行隔离

**Codex**：macOS Seatbelt；Linux/WSL2 bubblewrap（非特权 userns）；原生 Windows 有 native sandbox（较新）；网络经本地代理域名 allow/deny，`network_access` 默认关。来源同上。

**Claude Code**：沙箱默认关；macOS Seatbelt，Linux/WSL2 bubblewrap + socat（独立 network namespace，出网全走本地代理 + allowedDomains 白名单）；**原生 Windows 不支持沙箱**（需 WSL2/容器）；`failIfUnavailable` 可强制无沙箱拒启。来源：<https://code.claude.com/docs/en/sandboxing>

**谱系**：OS 原语（Seatbelt/bwrap/landlock-seccomp/Windows 受限 token）→ 容器/VM → 无沙箱仅应用层审批。self-hosted Linux 最小可行路径 = bubblewrap + 网络命名空间/代理，与两大 CLI agent 同构。

## 轴 3 · 多用户隔离

三家均为**纯应用层 RBAC + 归属校验，无 OS 级隔离**：

- **LibreChat**：ADMIN/USER 内建角色（可扩展自定义角色/组），会话按 user 字段隔离于共享 MongoDB；单租户首注册账号即 admin。来源：<https://www.librechat.ai/docs/features/access_control> 、<https://www.librechat.ai/docs/configuration/authentication>
- **Open WebUI**：Admin / User / **Pending** 三角色（新用户默认待审批），细粒度权限经 group 管理。来源：<https://docs.openwebui.com/features/authentication-access/rbac/roles>
- **AnythingLLM**：single-user 与 multi-user 模式二选一（**切换不可逆**），Admin/Manager/Default，workspace 级 ACL。来源：<https://docs.useanything.com/features/security-and-access>

**共性**：威胁模型默认**可信自托管**——admin 可见全部资源；IDOR 防护靠查询层 owner 过滤（实现细节未证实）；无一家做容器/进程级 per-user 隔离。「多租户」是显式开关且代价高。

## 轴 4 · 任务队列与重启恢复

- **LangGraph**：checkpointer 线程级持久化（SqliteSaver 开发 / PostgresSaver 生产；InMemory 重启全丢），支持中断后恢复。来源：<https://docs.langchain.com/oss/python/langgraph/persistence>
- **Temporal**：durable execution 标杆——事件历史完整落盘，崩溃后**重放历史**重建状态，已完成 activity 不重跑。来源：<https://docs.temporal.io/durable-execution>
- **Celery**：默认即收即 ack，worker 崩溃=任务丢；`acks_late`+幂等才有重投递。来源：<https://docs.celeryq.dev/en/stable/userguide/tasks.html>
- **Agent SDK**：OpenAI Agents SDK 可插拔 Session（SQLite/Redis/Postgres）持久化对话（<https://openai.github.io/openai-agents-python/sessions>）；Claude Agent SDK transcript 文件 + session_id resume（<https://code.claude.com/docs/en/agent-sdk/sessions>）；Codex 用 SQLite 存 resumable runtime state（config-reference `sqlite_home`）。

**基准**：状态持久化是主流；**自动恢复执行**仅存在于 workflow 引擎（Temporal 重放 / LangGraph checkpointer）；聊天型平台重启语义普遍 =「**中断标记，用户手动 resume**」，未见自动续跑僵尸任务的主流产品。

## 轴 5 · 流式与会话恢复

SSE 标准自带恢复：事件带 `id:`，断线自动重连 + `Last-Event-ID` 头游标，服务端从此重放；`retry:` 控制间隔。来源：<https://developer.mozilla.org/en-US/docs/Web/API/Server-sent_events/Using_server-sent_events>。ChatGPT/Claude 网页实现无公开资料（未证实），社区观察多为断线后全量重拉。三策略：replay-from-cursor（事件溯源平台）/ 全量重拉（聊天 UI 主流）/ 客户端按 id 去重（辅助）。

## 轴 6 · 取消语义

- **Claude Code**：Esc 立即取消进行中 tool call；**排队消息在当前 turn 结束后投递，可在输入框编辑/撤销排队项**（排队项单独取消键来自社区文档，官方未证实）。来源：<https://code.claude.com/docs/en/how-claude-code-works>
- **LangGraph**：`interrupt()` 暂停并写 checkpointer，`Command(resume=...)` 跨进程恢复——**审批等待可跨重启存活**，取消/恢复是同构一等语义。来源：<https://docs.langchain.com/oss/javascript/concepts/human-in-the-loop>

**共性**：取消传播到审批等待 = 主流（框架层持久化 interrupt）；排队消息逐条取消 = CLI 交互层已有、服务端平台少见。

## 裁决映射（业界基准 → D1-D5）

| 裁决 | 业界基准 | 对 AgentNodes 的含义 |
|---|---|---|
| **D1 威胁模型** | self-hosted 默认 = 可信单租户/团队：应用层 RBAC + owner 过滤，无 OS 隔离；多租户是显式高代价开关 | **D1=a（可信自托管）与业界完全一致**。且 AgentNodes 跑 Windows——两大 CLI agent 在原生 Windows 上均无/弱沙箱，G4/G5 若要在本机落地只能走容器或受限 token（成本高），强化「另立项 + 文档披露」路线 |
| **D3 审批持久化** | 审批决策落盘为**文本规则**（approve-then-save），非服务端 DB；pending 交互式等待无超时 | AgentNodes **已有** permanent 规则落 `permissions.yaml`（= 业界 always 形态）；业界无 pending 落 DB 先例。**M2-C 缩编**：pending 不做完整持久化，改为「重启后 pending 按 interrupted 处理 + 审批历史落盘（审计）」；300s 超时保留（比业界保守，合理——web 多客户端场景） |
| **A3 重启恢复** | 「标记 interrupted/failed，用户手动 resume」是服务端平台基准；自动续跑需要 checkpointer/事件重放（L 级） | **M2-A 的僵尸行收敛正合基准**（启动时把 running/pending 标 failed/interrupted）；自动恢复（LangGraph/Temporal 路线）列另立项不进 M2 |
| **D5 批次** | — | M2-B 取消语义方向主流（取消传播到审批等待）；排队逐条取消是 CLI 特性，服务端可选——降为 M2-B 的 P2 子项 |
| **SSE** | replay-from-cursor = 事件溯源平台主流 + 客户端 id 去重辅助 | AgentNodes 现状（Last-Event-ID + replay.done 哨兵 + 前端 FIFO 去重）**已是主流形态**，无缺口 |
| **审批规则作用域** | 配置文件三级作用域（managed/user/project），deny 永不被 allow 覆盖 | AgentNodes `permissions.yaml` 全局单文件 ≈ 业界 user 级；deny 压倒 allow 已实现（evaluator hard_deny 独立表）。多用户共享规则集的问题业界同样存在（应用层 RBAC 无 per-user 规则）——不构成 M2 必修项 |

## 结论

1. **D1=a 获业界强支撑**：三大 self-hosted 平台默认形态就是 AgentNodes 现状（应用层 RBAC + owner 过滤），且 Windows 原生沙箱生态缺失进一步支持「文档披露 + 另立项」。
2. **M2-C 缩编**：审批持久化从「pending/历史落 DB」缩为「pending 重启标记 + 历史审计落盘」——业界无 pending 落盘先例。
3. **M2-A 方向确认**：僵尸行「标记中断 + 手动 resume」正是业界基准。
4. **沙箱另立项的技术路径已收敛**：Linux bubblewrap / macOS Seatbelt / Windows 容器或受限 token；核心原则「审批规则 ≠ 安全边界」应写入 AgentNodes 部署文档。

# AGENTS.md 业界加载机制调研

> **性质**：调研  
> **调研日期**：2026-12-05  
> **数据截点**：2026-11/12 的官方文档与社区资料  
> **关联问题**：AgentNodes 内无 AGENTS.md 注入点（docs/prompt-genome 记录为 F4）；AGENTS.md 由外部 ZCode harness 消费，不在 `src/` 链路内。

---

## 0. 摘要

业界普遍把 AGENTS.md 当成 **harness 启动期加载的项目指令文件**：由编码 Agent 的宿主在会话开始时自动发现、拼接并注入系统提示词，而不是由业务应用运行时自行读取。

格式标准极简，但实现分歧很大：

- **规范层**：普通 Markdown，无必填字段、无 schema；冲突时“离被编辑文件最近的 AGENTS.md 优先”；用户在对话中的显式指令覆盖一切文件指令。
- **实现层**：在“是否自动发现、与自家规则文件（CLAUDE.md / .cursor/rules）谁优先、嵌套文件如何合并、多大截断”上，各工具差异明显。
- **落地结论**：混用多工具时，应把 AGENTS.md 作为唯一事实来源（single source of truth），各家专属文件只做“指针 + 少量专属补充”。

---

## 1. 标准层：格式很薄，契约只有两条

AGENTS.md 已从 Codex 的一个机制演化为开放格式。2025-12 起由 Linux 基金会下的 **Agentic AI Foundation（AAIF）** 托管，与 MCP 同属一个体系。官网称已有 **60k+ 开源项目**使用，仓库采用 MIT 许可（[agents.md](https://agents.md/)）。

它被定位为“**README for agents**”：给 Agent 一个可预测的位置，放置 README 不愿承担、但 Agent 不知道就会做错的上下文。格式本身是普通 Markdown，没有必填字段。

规范层真正约束只有两条：

1. **冲突时离被编辑文件最近的 AGENTS.md 优先**；
2. **用户在对话中的显式指令覆盖一切文件指令**。

但“规范”不等于“实现”：是否自动发现、是否合并、与自家文件的优先级，由各工具自行决定。这是跨工具落地时最大的坑。

---

## 2. 主流工具加载机制对照

### 2.1 三种典型流派

| 流派 | 代表工具 | 特征 |
|---|---|---|
| 自动发现 + 目录树合并 | Codex、Cursor、Copilot、Windsurf、opencode | harness 启动时扫描目录树，按规则拼接或就近覆盖 |
| 自家文件优先 / 回退 | Claude Code | 默认 `CLAUDE.md` 优先，只有不存在自家项目文件时才回退到 AGENTS.md |
| 配置后启用 | Aider、Gemini CLI | 需在配置文件中显式声明读取 AGENTS.md，不是开箱自动 |

### 2.2 逐工具对照

| 工具 | 发现路径 | 合并 / 优先级 | 上限与特殊规则 |
|---|---|---|---|
| **OpenAI Codex** | `~/.codex/AGENTS.override.md` > `AGENTS.md`；再从 git 根到 CWD 逐目录找 `AGENTS.override.md` > `AGENTS.md` > fallback 名 | 根 → CWD **串接拼接**，越近越靠后=越强；每目录最多取一个，空文件跳过 | 默认 **32 KiB**（`project_doc_max_bytes`）封顶且**静默截断**；可用 `project_doc_fallback_filenames` 兼容 `TEAM_GUIDE.md` 等旧名（[OpenAI 文档](https://developers.openai.com/codex/guides/agents-md)） |
| **Claude Code** | v2.1.277+ 原生支持；默认仅当工作目录及所有祖先**没有** `CLAUDE.md` / `.claude/CLAUDE.md` / `CLAUDE.local.md` 时才读 AGENTS.md | 默认二选一，不自动合并；`/config → Project instructions` 可设 `claude-md-and-agents-md` 同读（每目录 CLAUDE 在前、AGENTS 在后，已加载不重复） | 不读 `AGENTS.local.md` / `AGENTS.override.md` / `.agents/`；用户级 `~/.claude/CLAUDE.md` 和组织托管文件不阻塞 AGENTS；子目录按需加载；单文件 >4 MiB 跳过；`@path` 导入会展开（[官方文档镜像](https://github.com/johnzfitch/claude-wiki/blob/master/02-Claude-Code-CLI/memory.md)） |
| **Cursor** | 根目录与子目录 `AGENTS.md` 自动发现；另有 `.cursor/rules/*.mdc`（普通 `.md` 被忽略） | 嵌套 AGENTS 与父级合并，更深者对其子树优先；`.mdc` 用 frontmatter 控制 `alwaysApply` / `globs` / `description` | 建议规则 <500 行；Team > Project > User；规则加到上下文起始位置；`@file` 是“让 Agent 需要时自己读”，不是内联（[Cursor Rules](https://cursor.com/cn/docs/rules)） |
| **GitHub Copilot** | `.github/copilot-instructions.md`、`.github/instructions/*.instructions.md`（`applyTo` glob）、仓库任意位置 AGENTS.md | 多层叠加；代码 Agent 取目录树中**最近的 AGENTS.md** | Surface 差异大：github.com Chat 只读 copilot-instructions；coding agent / review / VS Code 才读 AGENTS；code review 读的是 head 分支 |
| **Aider** | `.aider.conf.yml` 写 `read: AGENTS.md` | 配置后启用 | 不是开箱自动发现 |
| **Gemini CLI** | `.gemini/settings.json` 设 `context.fileName` | 配置后启用 | 不是开箱自动发现 |
| **opencode** | 根 + 嵌套 AGENTS.md | 合并但**不解决冲突** | 因此“嵌套只做增量、不与根矛盾”是跨工具安全写法 |
| **Windsurf** | 根 + 嵌套 AGENTS.md | 两者同时生效；嵌套在子目录内工作时生效 | 属于自动发现流派 |

---

## 3. 共性机制

1. **加载时机**：会话 / 运行启动时由 harness 重建指令链。修改文件后通常要重启或新开会话，没有热重载。
2. **目录策略**：全局文件（如 `~/.codex/AGENTS.md`）→ 仓库根 → 当前目录逐层；每个目录按固定顺序取一个文件。
3. **组合方式**：
   - 拼接型：Codex 靠“位置越靠后越强”表达优先级；
   - 就近型：Copilot 取目录树中最近的 AGENTS.md；
   - 合并型：Cursor 与父级合并；opencode 合并但不裁决冲突。
4. **优先级铁律**：规范层要求“用户显式指令 > 文件指令”；嵌套文件冲突时“近者胜”，但并非所有工具都实现了这点。
5. **预算意识**：根 AGENTS.md 每次会话都完整进 context，每行都是持续成本；越长越稀释关键约束，且存在 “lost in the middle” 效应。关键规则应放顶部或底部。
6. **可观测**：Codex 可用 `/status` 或直接问“列出已加载的指令来源”；Claude Code 用 `/memory`、`/context`；Cursor 看 Rules 面板。
7. **实测优于文档**：社区共识是注入可区分标记（如“本规则来自 root / 来自 packages/api”）并故意制造冲突，从不同目录启动 Agent 验证实际加载结果。

---

## 4. 内容编写与治理最佳实践

### 4.1 只写 Agent 推不出来的东西

判据：**不知道就会写出错误代码 → 写进 AGENTS.md；不知道只会写得不够好 → 写进详细文档，AGENTS.md 放链接。**

该写：

- 一句话项目概述 + 仅当影响代码写法的技术栈；
- 可复制的安装 / 构建 / 测试 / lint / typecheck 命令（含工作目录、前置条件）；
- 非常规工具链（如“本项目用 pnpm workspaces / uv，不用 npm/pip”）；
- 与最新版不一致的版本要求；
- “地雷”：看起来对但会出事的地方；
- 文件 / 模块作用域的专用命令、权限边界、需要人工审批的破坏性操作。

不该写：

- 目录结构罗列、可自行推断的技术栈；
- 泛泛风格口号（“写干净代码”）；
- README 已有内容；
- 密钥凭据；
- 能交给 lint / CI 机械检查的规则。

### 4.2 长度与结构

- 根文件建议 **50–200 行**；Codex 实测建议压到 10 KB 以内，给嵌套文件留预算。
- 研究口径：人工撰写、精炼的 AGENTS.md 可带来运行时间缩短与 token 降低；自动生成 / 臃肿的上下文文件反而降低成功率并抬高成本。
- 三层级联：全局（个人 / 组织不变准则）→ 仓库根（全仓约束）→ 子目录（仅当子包确实不同）。子层只做增量补充，绝不与根矛盾。
- 渐进式披露：根文件当“地图 / 路由”，细节推给 `docs/`、子目录 AGENTS.md 或 Skill。必须一次读全的内容才放主文件；`@path` 类引用是“指路”，不是内联注入。

### 4.3 规则写法与治理

- 写“**动作 + 对象 + 边界**”，附可运行校验命令；多条约束冲突时编号明确优先级。
- 避免散文段落、模糊叮咛（“小心一点”“尽可能优化”）、互相矛盾的优先级。
- **单一事实来源**：混用多工具时，让 `CLAUDE.md` 用 `@AGENTS.md` 导入、Cursor 用一条 alwaysApply 规则指向它，不要在多个文件里复制同一套规则。
- 版本控制 + PR 评审 + changelog；每条规则记录来源 / 适用条件 / 过期条件，定期审计删除过时条目。
- 真正不能破的规矩交给 **CI / hook / 权限卡**：规则文件只负责“让 Agent 知道”，不负责强制执行。

### 4.4 迁移与兼容

- 单数文件名迁移：`AGENTS.md` 为规范名；旧名可用 fallback 配置兼容（Codex 的 `project_doc_fallback_filenames`）。
- Claude Code 跨版本 / 跨平台最稳方案：在 `CLAUDE.md` 首行写 `@AGENTS.md`，不会重复加载。
- 符号链接可用，但 Windows 需管理员 / 开发者模式且需 `core.symlinks`；Claude 的 Edit / Write 拒绝透过链接写入。跨平台团队优先用导入而非软链。

---

## 5. 对本项目的启示

- AgentNodes 的缺口正是业界默认由 harness 承担的那层：**自动发现 + 拼接 + 预算上限 + 来源可观测**。此前把它视为“ZCode 的外部私事”，因此 `src/` 中没有任何消费者。
- 对齐业界做法时，应保持 AGENTS.md 为唯一事实来源；agentnodes 侧只做一次启动期读取，并带“来源 / 哈希 / 稳定标记”注入，不复制规则，也不把治理条款解析成可选择的基因片段。
- 必须显式处理两个业界常见坑：**静默截断**要有可见上限与告警；**重复注入**要有稳定标记去重。
- ZCode 侧的具体加载实现不在本轮公开资料覆盖内，以上以 Codex / Claude Code / Cursor / Copilot 等公开文档为准。

---

## 6. 不确定性与复核建议

- 各工具行为迭代很快（尤其 Claude Code 的 AGENTS.md 支持从 v2.1.277 起，并有版本 / 平台边界），升级后应重新实测。
- 部分第三方文章对“是否自动合并”的描述不一致（尤其 Cursor / Copilot 的嵌套合并），本文以官方文档口径为主并标注了边界条件。
- Google Antigravity 等新工具也有各自的规则上限（报道称 24 KB / 文件、20k token 总量），但未取得一手文档，仅作参考。
- 建议复核方式：在根与子模块写可区分标记并制造冲突，分别从仓库根、不同模块目录启动 Agent，询问“本次实际读到的规则来源和内容”，跨工具重复验证。

---

## 7. 来源

- [AGENTS.md 官网](https://agents.md/)
- [OpenAI Codex：使用 AGENTS.md 自定义指令](https://developers.openai.com/codex/guides/agents-md)
- [Claude Code：How Claude remembers your project（官方文档镜像）](https://github.com/johnzfitch/claude-wiki/blob/master/02-Claude-Code-CLI/memory.md)
- [Cursor：Rules](https://cursor.com/cn/docs/rules)
- [AGENTS.md vs CLAUDE.md: One Rules File for Every Coding Agent](https://muvon.io/blog/agents-md-vs-claude-md)
- [AGENTS.md Best Practices: What to Write, Who Reads It (Nov 2026)](https://wpnews.pro/news/agents-md-best-practices-what-to-write-who-reads-it-nov-2026)
- [Codex 的 AGENTS.md 加载链：全局、项目与 override 文件怎样核对](https://ai.nav.city/zh/agents/codex-agents-md-discovery-chain)
- [问代码仓库如何给 Agent 立规矩？（腾讯云开发者社区）](https://developer.cloud.tencent.com/ask/2213756/answer/2954883)

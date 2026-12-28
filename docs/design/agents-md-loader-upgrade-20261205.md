# AGENTS.md 加载升级设计（阶段 1：最小闭环）

> **性质**：实施设计（决策 / 实施）  
> **日期**：2026-12-05  
> **关联调研**：[`docs/agents-md-loading-industry-research-20261205.md`](../agents-md-loading-industry-research-20261205.md)  
> **关联问题**：AGENTS.md 由外部 ZCode harness 消费，`src/` 内无任何注入点（F4），agentnodes 运行时提示词看不到治理规则。  
> **范围**：只做“让 agentnodes 加载同一份 AGENTS.md 并进入 system prompt”的最小闭环；目录树自动发现留到阶段 2，不在本文实现范围。

---

## 1. 现状实测

以下均为 2026-12-05 对当前工作树的实测，而非推断。

### 1.1 配置层没有消费者

- `src/agentnodes/foundation/config/settings.py:155-333` 的 `_DECLARED` / `ENV_TABLE` 覆盖 paths / engine / cache / compact / log / api / orch / cli / llm 等域，**没有任何 AGENTS.md 路径或开关**。
- `src/agentnodes/foundation/config/config_loader.py:42-110` 只做 defaults → user YAML → workspace YAML → CLI overrides 的四层合并，不扫描 Markdown 指令文件。
- `src/agentnodes/kernel/orchestration/config_hub.py:21-63` 只有 `GatewayConfig` / `MailboxConfig` 两节，环境变量前缀 `QNODES_`，与治理文档无关。
- 对 `src/` 全文检索 `AGENTS.md`：**命中 0**（命中只在仓库根 `AGENTS.md`、`docs/` 研究文档与 `.zcode` 周边），说明没有代码读取它。

### 1.2 入口初始化不传递治理文档

- `src/agentnodes/kernel/gateway/gateway.py:28-32`、`src/agentnodes/kernel/gateway/singleton.py:159-164` 解析 `AGENTNODES_WORKSPACE` 或 cwd，作为 workspace 根传给 `Gateway` / `SessionController`（`gateway.py:136-160`）。
- `src/agentnodes/kernel/gateway/session_controller.py:786,942-980` 在构造引擎时经 `assemble_loop_parts()` 取 system prompt；无治理文档参数，也没有读取文件的分支。
- `src/agentnodes/interfaces/api/routers/chat.py:89-96`、`src/agentnodes/kernel/session/service_runner.py:103-117`、`src/agentnodes/apps/chat/send_turn.py:687` 会把显式 `system_prompt` / persona 作为 override 往下传。

### 1.3 提示词生成链有内容，但没有 AGENTS.md

- 共享装配核：`src/agentnodes/kernel/agent/loop/assembly.py:26-89`。有 `system_prompt_override` 时直接用 override；否则走 `PromptBuilderFactory.get_for_signature(role, task_signature)`。
- 两个工厂都经它：`role_factory.py:143`、`chat_loop.py:196`。
- 提示词构造器：`src/agentnodes/kernel/agent/prompt/builder.py:50-101` 只从 `templates/.prompts/` 与 `_common/principles.md` 取内容；`:332-458` 的工厂做角色分发与 RSI 覆盖。
- RSI harness 只追加 skill 正文：`src/agentnodes/kernel/agent/factory/harness_resolver.py:120-153`；数据源是 `kernel/evolution/skill_memory.py:127-175` 的 `tier1_active`，**不是文件系统治理文档**。
- 最终落点：`src/agentnodes/kernel/agent/loop/core.py:690-694` 把 prompt 交给 `ContextBuilder`；`src/agentnodes/kernel/agent/context/core.py:82-126` 只消费已有 prompt 或硬编码兜底头，且构造期冻结 memory snapshot。

### 1.4 必须覆盖的绕过路径

- 显式 override：`session/service_runner.py:103-117` → `chat_loop.py:196-204` 的 `system_prompt_override` 分支，跳过 prompt builder。
- 提前返回：`session_controller.py:955-958` 对 `_turn_system_prompt` / `_system` 直接 return，不进装配核。
- 插件直调：`kernel/agent/plugins/executor.py:367-375` 直接调 `PromptBuilderFactory.get(plugin.id).build_system_prompt(...)`。
- 纯 LLM 节点：`session_controller.py:959-960,910-919` 无 registry 时走 `make_llm_node(system=...)`，不进入 AgentLoop / ContextBuilder。

### 1.5 ZCode 侧不在本仓配置内

`.zcode/config.json:1-21` 只有 `Stop` hook 配置，**没有 AGENTS.md 加载项**。ZCode 的加载行为属于外部 harness，本仓无法、也不应从那里修复 agentnodes 的缺口。

---

## 2. 目标与非目标

### 2.1 目标

1. 配置一个路径后，agentnodes 所有 **AgentLoop 执行路径**的 system prompt 都包含同一份 AGENTS.md 内容。
2. 默认关闭：不配置时，现有 system prompt 逐字节不变。
3. 可验证、可观测：提示词中有稳定标记、源文件路径与 sha256；trace 可核对。
4. 不产生双份事实来源：ZCode 与 agentnodes 读同一个文件，不复制内容。

### 2.2 非目标（明确不做）

- 不解析 AGENTS.md 条款，不做按 `task_signature` 的规则选择；
- 不改 `_common/principles.md`（Tier 0 冻结）；
- 不改 ZCode / `.zcode/config.json`；
- 不做目录树自动发现、嵌套合并、就近覆盖（阶段 2）；
- 不做热重载；
- 不新增 ConfigHub 节；
- 不改 CLI / API / Gateway 构造函数签名。

---

## 3. 为什么这样改：备选方案与否决理由

| 方案 | 做法 | 否决 / 采纳理由 |
|---|---|---|
| A. 改 ZCode 配置 | 在 `.zcode/config.json` 里加注入 | 只能影响 ZCode harness，agentnodes 是独立运行时，链路不连通；且该文件当前只有 hook，无此契约。**否决** |
| B. 只改 `PromptBuilderFactory` | 在 `_compose` 的 future 槽追加 AGENTS.md | 漏掉 `system_prompt_override` 与 `session_controller` 提前返回；`plugins/executor.py` 虽覆盖，但不完整。**否决** |
| C. 只改 `assembly.py` | 在 `assemble_loop_parts` 追加 | 漏掉 `plugins/executor.py:367` 直调 builder 与提前返回路径。**否决** |
| D. `ContextBuilder` 注入 + `SessionController` 早退补齐 | 在所有 AgentLoop 的最下游注入，早退分支用同一函数补齐 | 覆盖全部主路径；不改入口签名；与已有“构造期冻结快照”语义一致。**采纳** |
| E. 直接做目录树发现 | 阶段 1 就实现根→子目录发现与合并 | 范围蔓延；本仓 workspace 可能是用户数据目录而非代码仓库，根定义未定；先解决“能不能加载”。**阶段 2 再做** |

业界调研结论支持“启动期加载 + 一次性进入 context + 来源可观测”，但本仓不应一步到位复制 Codex 的完整发现器：先把单一文件的注入闭环跑通。

---

## 4. 设计

### 4.1 配置

在 `settings.py::ENV_TABLE` 增加两条规范名：

| 键 | 类型 / 默认 | 语义 |
|---|---|---|
| `AGENTNODES_GOVERNANCE_AGENTS_PATH` | str / `""` | 指向 AGENTS.md。空串 = 关闭；绝对路径原样使用；相对路径按 `workspace` 解析，`workspace` 为空时按进程 cwd 解析 |
| `AGENTNODES_GOVERNANCE_MAX_BYTES` | int / `32768` | 单次注入的字节上限，量级对齐 Codex 的 32 KiB；超限显式标记，不静默截断 |

同步更新 `.env.example`。读取必须经 `settings.get_str()` / `settings.get_int()`；`check_env_access.py` 必须保持绿。

### 4.2 加载器

新增 `kernel/agent/prompt/governance.py`（或同目录等价模块），职责限定为：

1. 从 settings 读取路径与上限；
2. 解析路径、读取 UTF-8 文件正文；
3. 生成**带稳定标记**的治理块：标记 + 源文件路径 + 原始字节数 + sha256 + 是否截断 + 正文；
4. 幂等：若传入的 prompt 已含该稳定标记，则不再追加；
5. 失败降级：路径为空 / 文件不存在 / 不可读 / 超限时均不抛异常，记录一次告警；超限时注入截断前缀并在块内显式写 `TRUNCATED`，告警一次。

它不做：规则解析、条款筛选、与 RSI `task_signature` 交互、写文件。

### 4.3 注入点与职责变化

| 模块 | 职责变化 |
|---|---|
| `foundation/config/settings.py` | 增加两条声明；不负责读文件 |
| `kernel/agent/prompt/governance.py` | 新模块：读文件、算哈希、生成块、去重、降级 |
| `kernel/agent/context/core.py` | `ContextBuilder` 在占位符替换后、写缓存前追加治理块；职责从“冻结 memory snapshot”扩展为“同时冻结治理文档快照” |
| `kernel/gateway/session_controller.py` | 仅 `_resolve_system_prompt()` 的两个提前 return 分支调用同一注入函数；无 registry 且无 system 时仍返回 `None` |
| 其它入口 / 工厂 / Gateway | 不变 |
| ZCode / `.zcode/config.json` | 不变 |

注入顺序：原 prompt 逐字保留 → 治理块追加在末尾 → 写入 `_system_prompt_cache`。选末尾而非头部，是为了不打乱现有模板首行与 `@` 导入习惯；代价是治理规则处在“近因位置”，需在验收中检查与 `principles.md` / 角色模板的冲突。

### 4.4 覆盖范围与边界

- **覆盖**：role_factory、chat_loop、SessionService override、API 显式 prompt、persona、插件执行器（都经 `AgentLoop` → `ContextBuilder`）；以及 SessionController 早退分支。
- **不覆盖**：无 registry 的纯 `make_llm_node` 降级路径；该路径保持“不臆造 system”的既有契约，若后续要求覆盖需单独决策。
- **热更新**：无。文件变更需重建 loop / 重启进程，与 memory snapshot 语义一致。

### 4.5 阶段 2 预留

本阶段不实现，但接口命名保持可扩展：加载器未来可把“单文件”变成“路径列表”，按根→子目录拼接并统一上限；配置未来可加 `AGENTNODES_GOVERNANCE_DISCOVERY`（`off` / `file` / `tree`）。本阶段不得提前写入这些开关。

---

## 5. 验收标准（断言清单）

每条都要能在实现前为红、实现后为绿；回归项则从绿保持绿。

| 编号 | 断言 | 类型 | 预期 |
|---|---|---|---|
| N1 | `tests/test_settings.py` 新增两条声明断言；`unknown_env_vars()` 不含新键 | 红→绿 | 声明存在，无未登记告警 |
| N2 | 不设新 env 时，`tests/test_context_builder.py` 现有用例的 system prompt 与基线逐字节一致 | 绿保持绿 | 默认零行为变化 |
| N3 | 设 env 指向临时 AGENTS.md 后，`build_system_prompt()` 含稳定标记、文件全文、sha256、源路径 | 红→绿 | 一次命中，内容一致 |
| N4 | 调用方传入已含标记的 prompt 时，最终标记出现次数 == 1 | 红→绿 | 去重生效 |
| N5 | 指向不存在 / 不可读文件时，不抛异常、无治理块、产生一次告警 | 红→绿 | fail-soft |
| N6 | 文件大小超过上限时，块内显式有截断标记 + 原始字节数 + 告警 | 红→绿 | 不静默截断 |
| N7 | 相对路径按 workspace 解析；绝对路径原样使用 | 红→绿 | 路径可诊断 |
| N8 | `SessionController._resolve_system_prompt()` 的 `_system` / `_turn_system_prompt` 早退分支也含治理块 | 红→绿 | 漏口补齐 |
| N9 | `plugins/executor.py` 构造的 loop system prompt 含治理块 | 红→绿 | 插件路径覆盖 |
| N10 | `check_env_access.py` 对新键无违规 | 绿保持绿 | 无直读 env |

新增用例优先落在 `tests/test_context_builder.py`、`tests/test_session_controller.py`、`tests/test_agent_plugin.py`、`tests/test_settings.py`。

---

## 6. 批次与提交拆分

按 R-013「一批准一个 commit」，分两个 commit；本批无删除动作，不涉及 R-020。

1. **commit 1 — 配置与加载器**  
   改 `settings.py`、`.env.example`、新增 `governance.py`，落 N1 / N5 / N6 / N7 用例。  
   回滚：删除该 commit；因默认关闭，回退后行为与当前一致。
2. **commit 2 — 注入与覆盖**  
   改 `context/core.py`、`session_controller.py`，落 N2 / N3 / N4 / N8 / N9 用例。  
   回滚：回退该 commit；N2 保证原 prompt 不被污染。

---

## 7. 验证命令

内循环（改完一处就跑）：

- `python -m pytest tests/test_context_builder.py -q -p no:hypothesispytest -p no:hypothesis --testmon`
- `python -m pytest tests/test_session_controller.py tests/test_agent_plugin.py tests/test_settings.py -q -p no:hypothesispytest -p no:hypothesis`

提交前三件套（R-007）：

- 全量：`python -m pytest tests -q -p no:hypothesispytest -p no:hypothesis -n 12 --dist loadgroup`（内存不足按 `.rules/rules.md §2.1` 降档到 `-n 8` / `-n 4` / 串行）
- 门禁：`scripts\batch_gate.cmd`（ALL GREEN，尤其第 8 步 `check_env_access.py`）
- 架构图：`D:\tools\python312\python.exe scripts\arch\sync_architecture_diagram.py`（本批改了 `src/` 行数，必须一致）

运行时抽检：

- 起服务并设置新 env，发一条 chat，查 `llm_request` 的 `system_prompt`（大字段走 sidecar），确认标记与 sha256 和磁盘文件一致，且无 `system_prompt.render_failed` 事件。

---

## 8. 风险与回滚

### 8.1 潜在副作用

- **token / 成本**：AGENTS.md 约 6.8 KB，会抬高每请求 token；上限与告警用于兜底，但仍需观测 `system_prompt_len`。
- **规则冲突**：治理块在末尾，近因权重高；若与 `principles.md` / 角色模板冲突，应回退而非继续调提示词。
- **重复注入**：调用方若自行粘贴同类文本但无本方案的标记，仍可能重复；靠 N4 与运行时抽检。
- **静默失效**：fail-soft 意味着路径写错只告警不拒启；必须靠 N3 / N5 正向断言兜住。
- **无热更新**：进程内编辑文件不生效；需在文档与上线说明中写清。

### 8.2 回退条件

- 全量 pytest / batch_gate 转红；
- system prompt 哈希与磁盘文件不符；
- 标记出现多次或截断标记异常出现；
- token / 成本明显异常上升；
- 相对路径解析到错误 workspace。

### 8.3 恢复策略

- 立即把 `AGENTNODES_GOVERNANCE_AGENTS_PATH` 置空 → 关闭注入，零行为变化；
- 重启服务 / 重建 loop 以清掉已缓存的 system prompt；
- 必要时回退对应 commit；无数据迁移、无会话库变更；
- 若日后要删除整个加载器，按 R-020 作为独立末位工序、单独 commit，删除前保留标记与哈希断言。

---

## 9. 实测回填（实现完成后填写）

| 项 | 预计 | 实测 | 差异说明 |
|---|---|---|---|
| 新增 / 修改 `src/` 文件数 | 3（settings、context/core、session_controller）+ 1 新增 governance | 4（同上） | 与预计一致 |
| 新增测试数 | 约 8–10 | 12（governance 7 + settings 1 + context_builder 3 + session_controller 1） | 多出的 2 条用于插件执行器路径与去重 |
| 全量 pytest 耗时 | 参照近期 `-n 12` 约 80–100s | `-n 8` 152.75s，9304 passed / 185 skipped / 15 xfailed | `-n 12` 出现一次与本批无关的 `test_m3c_restore` 并发写 WinError 5（单跑与单文件并行均绿），按 R-007 降档 |
| AGENTS.md 注入字节数 | 约 6.8 KB（当前文件） | 6,862 字节（未截断） | 低于 32 KiB 上限 |

---

## 10. 证据索引

- 配置层实测：`settings.py:155-333`、`config_loader.py:42-110`、`config_hub.py:21-63`
- 入口与提示链实测：`gateway.py:28-32,136-160`、`singleton.py:159-164`、`session_controller.py:786,942-980`、`assembly.py:26-89`、`builder.py:50-101,332-458`、`harness_resolver.py:120-153`、`skill_memory.py:127-175`、`context/core.py:82-126`、`loop/core.py:690-694`
- 绕过路径实测：`session/service_runner.py:103-117`、`api/routers/chat.py:89-96`、`apps/chat/send_turn.py:687`、`plugins/executor.py:367-375`、`loop_events.py:266-282`
- ZCode 配置实测：`.zcode/config.json:1-21`
- 业界依据：`docs/agents-md-loading-industry-research-20261205.md`

---

## 11. 阶段 2 已落地（G9 治理分层，2026-12-15）

> 批②（`feat/stage6-governance-layers`）按阶段 6 设计方案 §5.3 落地；§2.2 的「目录树自动发现、嵌套合并、就近覆盖」非目标至此解除（冲突语义取「顺序拼接 + 一行 precedence 指令」，不做正文合并）。

### 11.1 新增配置（`settings.py`，paths 域）

| 键 | 类型 / 默认 | 语义 |
|---|---|---|
| `AGENTNODES_GOVERNANCE_LAYERS_ENABLED` | bool / `false` | 分层发现开关。**默认 false** ⇒ 走阶段 1 单文件分支，输出逐字节不变（无 `layer:` / `precedence:` 行） |
| `AGENTNODES_GOVERNANCE_MAX_DEPTH` | int / `3` | workspace 子目录发现深度上限（workspace 根为 0 层；隐藏目录与 node_modules/venv 跳过） |

根仍是 `AGENTNODES_GOVERNANCE_AGENTS_PATH`（空 = 关闭不变）；总字节上限复用 `AGENTNODES_GOVERNANCE_MAX_BYTES`。

### 11.2 分层与预算

- 开关开：`discover_layers` 先读根（含 `paths:` frontmatter 时归 scoped），再从 workspace 向下找同名 `AGENTS.md`，按「根 → 深度升序 → 路径」排序；同一文件按 realpath 只渲染一次。
- 块头在阶段 1 四行基础上加 `layer: root|nested|scoped`，根块另有一行 `precedence: 嵌套规则与上层冲突时，以更靠近该文件的层为准`；各块独立 `source` / `sha256`（哈希始终按原始文件字节）。
- 预算：所有进 system prompt 的块正文总字节不超过 `MAX_BYTES`；超限从最深层开始丢，被丢的块保留头并写 `status: DROPPED (budget)`；只剩首块仍超限时沿用阶段 1 截断口径（标 `TRUNCATED`）。

### 11.3 `paths:` 按文件范围加载（阶段 6 Q2 口径）

- 治理文件以 YAML frontmatter 声明 `paths: [glob, ...]`（支持行内列表与 `- item` 块列表）时判为 `layer: scoped`，**不进 system prompt**。
- 工具调用期（`loop/tools.py` 组装 tool message 时）对工具参数的 `path` / `file_path` / `target` 归一为 workspace 相对路径，按 glob（`**` / `*` / `?`）命中后把 scoped 块附到该次 `tool_result` 前缀；只改模型可见消息内容，不改工具原始 `output` / `tool_result` 事件体。开关关时不生效。
- 该注入会改变命中时的 tool 消息字节（设计 §3.4 已登记的代价），属开关开才有的行为。


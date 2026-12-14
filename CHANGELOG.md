# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## Added（2026-12-14 · 阶段 4 批次③：G7 变更集审阅与回退 · R-04 事件桥方法化）

分支 `feat/stage4-changeset-review`（隔离工作树 `.worktrees/stage4-r03`，从批次② tip
`3b397c0b` 切出）。**未推送、未并入主分支、未与另两条批次分支合并**。

- **逐文件审阅闸**：多文件 patch（≥2 文件且有审批网关）落盘前先等逐文件裁决；
  闸门接在 `BaseTool.apre_execute`（异步前钩子，只在 `ainvoke` 路径），复用
  `PermissionGateway` 的 future + SSE，网关键 `changeset:<set_id>`，超时即拒绝。
- **逐文件裁决**：`POST /api/chat/changeset/{set_id}/respond`，载荷
  `decisions: [{path, action}]`；被拒文件不落盘，其余作为一组原子落盘，任一写失败
  整体回滚到零落盘。
- **变更集回退**：`POST /api/chat/changeset/{set_id}/revert` 按 `backup_version_id`
  对齐版本链回退、`after_hash` 判冲突（除非 `force`）；逐文件独立；回退本身再登记
  一个 `source=restore` 的变更集。
- **事件与投影**：`change_set`（落盘前）/ `change_set_decided`（终态）投影成
  `message_part`，part id 即 `set_id`，就地更新 ⇒ 重放幂等。
- **前端**：`ChangeSetBlock`（待审阅时逐文件批准/拒绝 + 一次提交；终态只读 + 回退
  入口），接在 `AssistantMessage` 的 part 渲染链上。

### ⚠ 行为变更 1 · `restore_file` 进入 `coder` / `general` 两个 toolset

该工具早已注册却不在任何 toolset，角色化 agent 事实上不可达。加入后角色化 agent
的工具面变化（内置工具表仍是 21 个，不新增工具）。

### ⚠ 行为变更 2 · 多文件 patch 必须先过逐文件审阅

≥2 文件且存在审批网关时，patch 落盘前阻塞等待逐文件裁决；没有审阅通道的同步调用
（`execute` 直调）一律 fail-closed 报错，不再静默全量落盘。

### R-04 · 事件桥方法化

`apps/chat/send_turn.py` 的 10 个 `_bridge_*` 模块级函数收进 `_BridgeCtx` 实例方法；
`_event_bridge` 仍是模块级装配函数，签名不变。

## Fixed（2026-12-14 · 阶段 4 批次③ 复核返工）

复核方在 Python 3.13 口径下复跑不绿、且指出三处缺陷。逐项修法与取舍：

- **全量 pytest 不绿的根因在测试侧**：`tests/test_changeset_api.py` 的每个用例都
  `POST /api/chat/session`，而 conftest 的 session 级 autouse 把所有 `create_app()`
  指向同一个共享会话库 ⇒ 库里堆出十几条会话，同批其它用例（CLI TUI 探针）读到
  「有历史会话」就 push `ResumeOrNewModal` 并撞上其 Textual 8 导入缺陷。修法是给
  该模块的 fixture 钉 `AGENTNODES_SESSION_DB`（解析序优先于 workspace），把会话库
  隔离进 tmp —— 回归由本批新测试造数据引入，隔离是根因修复且零产品行为变更。
- **通用权限模态可绕过逐文件审阅**（安全）：`gate.approved_paths` 原把「无逐文件
  裁决 + ALLOW」折算成全批准，而任何 `permission_request` 都会弹通用对话框、它的
  「允许一次」不带逐文件裁决 ⇒ 点一下就批准整批。现改为无裁决即空集（fail-closed）
  零落盘，并让前端忽略 `changeset:` 前缀的审批事件（逐文件裁决只走 `ChangeSetBlock`）。
- **删除型变更集回退不了**：`revert` 对「文件缺失」一律判 `file_missing` 冲突，而
  `op="delete"` 落盘后文件本就该消失 ⇒ 非 `force` 回退恒被拒。现按操作语义区分：
  `delete` 型的缺失是期望态（回退 = 写回内容），`update` 型的缺失仍需 `force`；
  写回记录按「文件原不存在」记 `op="add"`（UI 不再把新建显示成 update）。
- 另外把 `tests/test_edit_patch_tool.py` 的 toolset 反向断言补上 `orchestrator`
  （此前 6 个非目标 toolset 只断言了 5 个）。

### ⚠ 行为变更 3 · 逐文件审阅只能从变更集 UI 作出

通用 `PermissionRequestDialog` 对 `changeset:` 键不再弹窗，其 ALLOW 也不再被折算成
逐文件批准——要批准必须走变更集 UI（`POST /api/chat/changeset/{id}/respond`）送逐文件
裁决。单文件 patch 仍只走既有权限闸，行为不变。

## Added（2026-12-13 · 阶段 3 四分支合流：MCP client · LLM 回退链 · ConfigHub facade · 缺陷收尾批）

本批把 4 条从 `e5154089` 切出的分支合到集成分支 `integration/20261213-stage3-merge`
（隔离工作树 `.worktrees/m3`）。**未推送、未并入主分支**——主分支仍停在 `e5154089`。
这条分支将成为后续工作树的基线，因此合流后行为同时满足四条分支各自的测试。

| 分支 | 提交数 | 带来了什么 |
|---|---:|---|
| `feat/auto-20261213-mcp-client` | 3 | 外部 MCP server 接入（client 侧）——见下方「外部 MCP server 接入」条目 |
| `feat/auto-20261213-fallback-chain` | 4 | LLM provider 失败回退链：`fallback_chain` 解析（上限 3）、失败自动换下一家、可观测 |
| `feat/auto-20261213-s6-config-hub` | 3 | 组合式 `ConfigHub` facade（三层配置体系 S6）：五域组合，llm / compact **不缓存** |
| `feat/auto-20261213-defect-tail` | 5 | 缺陷收尾批 4 项：调度 store 退出时显式关闭、isolation worker 非法 JSON 不退出、用户库规范名、llm timeout 小数不再截断 |

### ⚠ 行为变更 1 · llm.json 的 `timeout` 不再被截断为整数

桥接层原先用 `coerce_int` 读 `timeout`，`timeout: 0.5` 会被写成 `timeout_s = 0`（0 秒超时 = 立刻超时）。
现改走 `coerce_float`：**小数按原值保留**；非法 / 边界值（非数字、bool、≤0、NaN/inf）记 warning 后
**保留默认值**，不再静默截断。`max_retries` / `max_tokens` 等真整数字段仍走 `coerce_int`，语义不变。

### ⚠ 行为变更 2 · 回退链是**新能力**，默认路径逐字不变

`fallback_chain` 为空元组时，客户端走改造前的原路径，行为逐字不变；只有显式配置回退链才启用换家。

### 合流冲突与三处行为交汇

11 处内容冲突 + 4 处自动合并需核对，逐处清单（文件 / 两侧意图 / 合并取舍）见
[docs/design/release-notes-20261213-stage3-integration.md](docs/design/release-notes-20261213-stage3-integration.md)。
三处行为交汇——回退链解析 × timeout 小数保留、非法 JSON 不退出 × `include_mcp=False`、
MCP 配置域 × ConfigHub facade 并存且**两侧都不 re-export**——均有测试佐证。

## Added（2026-12-13 · 外部 MCP server 接入 —— AgentNodes 作为 MCP **client**）

AgentNodes 此前只能**被** MCP 调用（`agentnodes mcp serve`，server 侧）；任何外部能力
都得改写成内置工具或插件、每次都要动内核。现在 AgentNodes 也能作为 **MCP client**
连接外部 MCP server，把它们的工具在**运行期**接进 agent 的可用工具表。

| 能力 | 落点 | 说明 |
|---|---|---|
| MCP 协议与传输（client 侧） | `foundation/mcp/{protocol,transport,client}.py` | stdio（子进程管道，换行分隔 JSON-RPC）+ streamable HTTP（JSON 与 SSE 两种响应形态）；**零第三方依赖** |
| 外部 server 配置域 | `foundation/config/mcp.py` | `MCPConfig`：`~/.agentnodes/mcp.yaml`（用户级，默认生效）+ `<workspace>/.agentnodes/mcp.yaml`（工作区级，**默认不生效**——仓库不能替你启动进程） |
| 运行期动态注册桥 | `kernel/agent/tools/mcp_bridge.py` | 把远端工具包成 `BaseTool` 并注册进 `ToolRegistry`；同一 server 声明按指纹**进程级复用连接** |
| 自检命令 | `agentnodes mcp servers` | 列出已配置的外部 server 及其工具（输出名即注册名） |

外部工具的注册名是 **`<server>_<tool>`**，**直接进入既有权限层**（未新增权限机制）：
新接入的外部工具**默认需审批**（ASK）；用户可在 `~/.agentnodes/permissions.yaml` 里按
`demo_echo`（单工具）或 `demo_*`（整 server）放行 / 拒绝；**deny 命中时调用被拒，
且根本不会打到远端**。内置工具表与内置工具数量**不变**（内置工具是刻意收敛的），
外部工具是运行期动态追加。

⚠ **信任边界**：外部 MCP server 是**用户自己引入的可执行程序或远程服务**——框架**不做**
沙箱隔离、代码审计、来源判断，也不限制 server 内部行为；框架唯一提供的是「能不能调这个
工具」这一层判定。**安全责任在用户侧**。配置示例与完整说明见
[docs/guides/mcp-client.md](docs/guides/mcp-client.md) 与
[examples/mcp_servers.example.yaml](examples/mcp_servers.example.yaml)。

## Added（2026-12-13 · 四分支合流：缺陷修复 · 模型接入补齐 · Tier 0 真闸 · 审批不阻塞）

本批把 4 条已完成分支经集成分支 `integration/20261213-four-branch-merge` 快进并入主分支
`refactor/session-lifecycle-kernel`（主分支 tip `ca9005c4`，**未推送**）。逐条分支的贡献：

| 分支 | 提交数 | 带来了什么 |
|---|---|---|
| `feature/defect-sweep-integration` | 14 | 阶段 0 + 阶段 1 缺陷修复批：D-04 ~ D-09 调度器/存储/API 六项缺陷 + 4 项额外修复 + 1 项既有 flaky 修复 |
| `feat/auto-20261212-6b2a474c` | 8 | 模型接入补齐：Anthropic 原生 Messages API、本地 Ollama / LM Studio 免 key 端点、OpenRouter |
| `feat/auto-20261213-a797e4ed` | 3 | Tier 0 真闸：治理 locus 一律不可提案（提案入口 + 验证闸双道拦截） |
| `feat/auto-20261213-3657c0d9` | 3 | 审批等待不阻塞事件循环 |

合流拓扑、冲突解决、体量数字回写与验收结果见存档：
[docs/design/release-notes-20261213-four-branch-integration.md](docs/design/release-notes-20261213-four-branch-integration.md)。

### ⚠ 行为变更 1 · cron 星期字段改标准 cron 口径（0=周日）—— 旧配置必须迁移

`schedule` 的 5 字段 cron 表达式，第 5 字段（星期）此前按 `datetime.weekday()` 解读
（**0=周一 … 6=周日**），与标准 cron 正好相反——按标准 cron 写 `0 2 * * 0`（周日）实际会在**周一**跑。
现统一为**标准 cron 口径**（**0=周日 … 6=周六**，并接受 `7` 作为周日的别名）。

**迁移**：已创建的定时任务若第 5 字段写了具体数字，按 **新 = (旧 + 1) % 7** 换算后重写
（第 5 字段写 `*` 的不受影响）；区间同理——旧 `1-5`（周二至周六）→ 新 `2-6`、旧 `0`（周一）→ 新 `1`。
**注意旧 `1-5` 与新 `1-5` 数字相同但含义不同**（旧=周二至周六，新=周一至周五）——必须换算，不能照抄。

逐值换算表与改动位置、回归测试见下方条目
「Changed（2026-12-12 · 定时任务 cron 的星期字段改为标准 cron 口径）」（此处不重复记录）。

### ⚠ 行为变更 2 · 治理 locus 一律不可提案（提案入口 + 验证闸双道拦截）

仓库里有两套身份体系，此前**互不相通**：权限口径（`budget` / `stop_policy` / `state_machine` /
`methodology` / `prompt` / `skill` / `tool_set` / `compaction`）与身份口径（`L0-P01..L0-P10` +
`R-001..R-020` + 2 个结构块 `L0-S01` / `L0-S02`）。此前「locus 全属稳定层」只是一句纸面保证——
manifest 里的 `tier` 标签全仓只被当字符串传递、零决策消费，locus ID 也从来不是提案靶面。

现在**治理 locus 一律不是提案靶面**，提它们一律被拒：

| 道 | 位置 | 行为 |
|---|---|---|
| **第一道闸** | `GenomeProposal` 构造时（`genome_proposals.py`） | 违规在最靠近源头处暴露，抛 `TierViolation` |
| **第二道闸** | `validation_gate.py` | 野生对象（如从 DB 反序列化）也被拦住，与 Tier 0 二次拒绝同位 |

**判定源**是新增的 `src/agentnodes/kernel/evolution/locus_targets.py` 映射表（**32 条位点逐条有归属、
无孤儿**，**不读 manifest 的 `tier` 字段**——那是标签，不是真相）；当前 32 条**全部为 `frozen`**
（治理文本本身，其内容域与 Tier 1 四组件逐条对照无一条交集）。保留 Tier 1 组件名这个取值域，
是为了让「闸可开」成为**结构性质**而不是硬编码——映射表放行一条，提案就进 gate（反向注入用例钉住这条）。

详见 [docs/design/tier0-locus-gate-20261213.md](docs/design/tier0-locus-gate-20261213.md)。

### 新增能力

| 能力 | 落点 | 说明 |
|---|---|---|
| **Anthropic 原生 Messages API** | `provider/_anthropic_protocol.py` + `provider/anthropic.py` | `/v1/messages`、`x-api-key` + `anthropic-version`、顶层 `system`、`tools[].input_schema`、`content[]` blocks、事件型 SSE 五处均与 OpenAI 不同，框架内部统一归一化成 OpenAI 形状 |
| **本地 OpenAI 兼容端点（免 key）** | `provider/ollama.py`、`provider/lmstudio.py`、`provider/_local_openai.py` | 默认端点 `http://localhost:11434/v1`（Ollama）/ `http://localhost:1234/v1`（LM Studio）——**端点必须带 `/v1`** |
| **OpenRouter 注册** | `provider/openrouter.py` | 3 个 Anthropic 模型预设 + 1 个 LM Studio 模型预设 |
| **审批等待不阻塞事件循环** | `kernel/agent/loop/core.py` | `_check_no_progress` 改 `async def`；审批等待从 `threading.Event.wait`（默认 1800s **同步阻塞事件循环线程**）改为 asyncio 原语 + `call_soon_threadsafe` 跨线程唤醒，并以 `_approval_lock` 防丢信号 |

**审批不阻塞**的修复前 / 修复后：修复前，API 进程一旦触发 no-progress 审批，同进程其它请求全部停摆
最长 30 分钟（聊天、其它 session 的 loop、审批接口自身都在同一事件循环上）；修复后，等待期间事件循环
继续推进，**超时语义、`user_rejected` / `approval_timeout_rejected` 口径、事件序列均不变**。

**配套修正**：onboard 预设与实现不一致（anthropic / ollama / lmstudio）已对齐；`llm --list` 如实显示免 key
（本地端点不再被误报为缺 key）；用户文档 [docs/guides/llm-provider-setup.md](docs/guides/llm-provider-setup.md)
新增 §4.1（Anthropic）与 §4.2（本地端点）。

**回归测试**：`tests/test_cron_parser.py`、`tests/test_provider_anthropic.py`、
`tests/test_provider_local_endpoints.py`、`tests/test_onboard_provider_consistency.py`、
`tests/test_tier0_locus_gate.py`、`tests/test_loop_approval_nonblocking.py`。

### 已知限制

- **多模态图片块未接入**：Anthropic `content[]` 里的图片块目前被丢弃。
- **Anthropic `thinking` 参数未接入**：扩展思考相关参数暂不支持。

## Changed（2026-12-12 · 定时任务 cron 的星期字段改为标准 cron 口径）

**行为变更（需迁移既有配置）**：`schedule` 的 5 字段 cron 表达式，第 5 字段（星期）
此前按 `datetime.weekday()` 解读（**0=周一 … 6=周日**），与标准 cron 正好相反 ——
按标准 cron 写 `0 2 * * 0`（周日）实际会在**周一**跑。现在统一为标准 cron：
**0=周日 … 6=周六**，并接受 `7` 作为周日的别名。

**迁移**：已创建的定时任务若第 5 字段用了具体数字，请按 `新 = (旧 + 1) % 7` 换算后
重写（第 5 字段写 `*` 的不受影响）。

| 旧值（ISO：0=周一） | 对应星期 | 新值（标准：0=周日） |
|---|---|---|
| 0 | 周一 | 1 |
| 1 | 周二 | 2 |
| 2 | 周三 | 3 |
| 3 | 周四 | 4 |
| 4 | 周五 | 5 |
| 5 | 周六 | 6 |
| 6 | 周日 | 0 |

区间同理换算：旧 `1-5`（周二至周六）→ 新 `2-6`；旧 `0`（周一）→ 新 `1`。
注意旧 `1-5` 与新 `1-5` **数字相同但含义不同**（旧=周二至周六，新=周一至周五），
必须换算而不是照抄。

## Added（2026-11-28 · 会话分叉与回合导航）

**新会话分叉 + 三个消息级动作**——把事件溯源里预留但未启用的分叉能力接上产品面。
语义见 [GLOSSARY.md](GLOSSARY.md)「分叉 / 回合导航」，方案与实施修订见
[docs/design/session-fork-turn-navigation-plan-20261128.md](docs/design/session-fork-turn-navigation-plan-20261128.md)。

| 入口 | 行为 |
|---|---|
| **重试本回合**（助手消息） | 复制本回合用户消息之前的前缀到新会话，在新会话自动重发原内容 |
| **编辑并分叉**（用户消息） | 复制到该消息之前，新会话预填草稿（不自动发送） |
| **从此分叉**（任意消息） | 复制含该回合的前缀到新会话，打开即用 |
| `POST /api/chat/session/{id}/fork` | 边界定位（`at_message_id`+`boundary` / `at_seq`）；409 运行中、404 未知、400 非法边界 |
| `session fork <id>`（CLI） | `--at-message` / `--at-seq` / `--boundary` |

**内核**：`SessionService.fork_session` + `resolve_fork_boundary`（事件级边界解析）、
`EventStore.remap_compact_markers`（compact marker 的 `compacted_until_seq` 仿射重映射）、
`SessionStore.materialize_projection`（fork 后 messages 物化表重建）、
migration v7 `sessions.fork_meta_json`（血缘：`forked_from` / `forked_at_seq` / `boundary_message_id`）。
标题自动编号 `原标题 · 分叉N`；源会话保持完整不动，运行态（attempts/队列/SSE 订阅）不复制。

**WebUI**：`chat-ui-config.json` 新增 `fork` 配置段（`allowFork` 开关 + 文案，JSON 缺段自动回退代码内默认）、
`forkActions.ts`（分叉 API / 草稿预填 / 开新标签）、`fork.created` SSE 三处接线。

**验证**：后端全量 8317 通过、前端全量 1607 通过、新增 39 例（内核 16 + 契约 7 + CLI 6 + 前端 10）、
tsc 与 ruff 干净、分层门禁上行违规 0。

### ⚠ 留痕：后端实现的 commit 归属分散（非本次批量改动引起）

本次实施期间，仓库有**并行的 ruff 存量清理执行流**在同分支推进
（`8f8cb699` 方案 + `19607e4c` 批1 + `9a5c897b` 批2+3），其提交使用全量暂存，
把当时**尚未提交的本任务后端改动一并卷入**。因此后端内核代码**不在**本条目的
配套提交里，归属如下：

| 后端改动 | 所在 commit |
|---|---|
| `kernel/session/service.py`（`fork_session` + `resolve_fork_boundary`，199 行） | `9a5c897b` |
| `kernel/session/state/event_store.py`（`remap_compact_markers`） | `9a5c897b` |
| `kernel/session/store.py`（`materialize_projection`） | `9a5c897b` |
| `interfaces/api/routers/chat.py` + `schemas/chat.py`（fork 端点与契约） | `9a5c897b` |
| `interfaces/cli/__init__.py` + `commands/session.py`（`session fork` 子命令） | `9a5c897b` |
| `kernel/session/db.py`（migration v7 `fork_meta_json`） | `19607e4c` |
| `foundation/storage/platform_store.py`（`update_event_data` 原语） | `19607e4c` |

配套提交：`14115f67`（WebUI 三消息动作 + 配置段 + SSE 接线 + 39 例测试 + GLOSSARY 词条）、
`07593d14`（对比分析与实施规划文档）。

**未做历史改写**：并行执行流仍在同分支工作，改写他人提交的风险高于收益；
功能完整性由 `14115f67` 的 commit message 交叉指明。按维护者裁决，如需把后端部分
拆成独立提交，应在并行执行流结束后另行处理（交互式 rebase），本次不做。

## Deprecated（2026-11-19 公告 · 删除需另行审批）

旧聊天队列 API（`SessionService` 的 9 个出口）进入弃用期。src 生产调用已全 0；
Gateway 对应入口均已落地（`api_chat_request` / `cancel_session` /
`resume_session` / `wait_turn` / `chat_session_state` / `attempts_query`）。
`send_message` 按裁决 1 为兼容 API，弃用期内行为不变（含默认参数与 policy
注入面）。

**弃用出口**：`send_message` / `cancel` / `cancel_session` / `resume_queue` /
`wait_for_attempt` / `is_session_processing` / `mark_session_processing` /
`list_active_attempts` / `get_available_actions`，以及重导出链
`_CHAT_ATTEMPT_TIMEOUT`（`kernel.session` / `interfaces.api.session.service`）。

**期限**：至少一个完整正式版本周期（维护者裁决）；删除仍需**单独审批**，
本公告不构成删除授权。旧队列与 3a.4 DEPRECATED 面可协同但**独立提交**；
`seq_generator` 单独批次。

**迁移**：逐出口对照与代码示例见
[docs/guides/legacy-chat-api-migration.md](docs/guides/legacy-chat-api-migration.md)；
语义差异（wait_turn 代际语义 / STEER 单次通知 / 超时能力四级）与仓库外
消费者自查方法同见该指南。

## [0.8.0] — 2026-11-05

### 架构 — 全层上行违规归零

**本项目首次做到 `L2→L1 = 0 · L3→L1 = 0 · L3→L2 = 0 · L4→* = 0`。**

修掉三处 `L3→L1` 反向依赖，全部用**依赖倒置**（内层声明抽象、外层实现、
组合根装配），而不是靠 lazy import 掩盖：

| 原违规 | 修法 |
|---|---|
| `EventStore._get_projector()` 里 `from interfaces.api.session.projector import Projector` | kernel 新增 `projection_port.ProjectionSink`；EventStore 构造注入；container.py 构造一次 |
| `SQLiteStore._init_schema()` 里 `from interfaces.api.session.web_session_db import _ensure_schema` | foundation 新增 `schema_port`（端口 + 注册表）；`web_session_db` 在 import 时注册真实 DDL |
| `memory_manager` 813 行基建与会话 CRUD 混在一起 | 拆出 `foundation/storage/db_backend.py`（连接/健康/自愈）与 `session_paths.py`（路径解析） |

顺带消除两个真实缺陷：
- **两个 Projector 实例**（`event_store.py` 与 `store.py` 各 new 一个，
  增量缓存互不相通）→ 组合根构造一次、两处共用。
- **读模型策略写在写侧**（`EventStore._should_flush` 硬编码事件白名单）
  → 搬到 `Projector.FLUSH_ON`。业界依据：Marten 把 `ProjectionLifecycle`
  注册在组合根，Spring Modulith 的监听器住消费方模块——**订阅方决定关心什么**。

### 新增 — `apps/chat/`（L2 对话业务策略）

`routers/chat.py`（1,016 行）原先糅了 HTTP 适配 / 会话编排 / 业务策略三类
职责。按判据拆开：

| 层 | 内容 |
|---|---|
| L1 | `send_sync` / `chat_events` / SSE 生成（哑适配器） |
| **L2（新建）** | `personas.py` 角色展示元数据 · `policy.py` shell 工具开关 · `export.py` 导出格式 |
| L3 | `_send_via_gateway` / `_install_chat_event_bridge`（有状态编排，未动） |

刻意**不**下沉：`get_session_trace`（读 event_log + 回退 jsonl 是编排，
不是可替换的产品决策）。

### Breaking

- `EventStore(db_path, ..., projection_sink=<sink>)` —— 不再自建 Projector。
  未注入 sink 时事件仍写入 `event_log`，但 `messages` 表不会物化
  （`append` 后 `get` 返回空）。生产路径由 `container.py` 注入。
- `UnifiedMemoryManager(..., projection_sink=<sink>)` —— 同上。

---

## [0.7.0] — 2026-11-05

### Breaking — 包名与环境变量重命名（批次 9）

- **包名**：`strategy_research` → `agentnodes`（424 文件 git mv，755 文件 / 3,322 处引用改写）
- **CLI**：`quantnodes-research` / `quantnodes-strategy-research` → `agentnodes`
- **env 前缀**：`SR_*` → `AN_*`（64 变量 / 425 处）· `QUANTNODES_RESEARCH_*` → `AGENTNODES_*` ·
  `QUANTNODES__*` → `AGENTNODES__*`
- **数据目录**：`~/.quantnodes` → `~/.agentnodes`。
  **首次启动自动迁移**：`ensure_data_dir()` 把旧目录整树复制到新目录并写
  `.migrated-from-quantnodes` 标记，**旧目录保留作备份**（不自动删除）。
  可用 `AN_DATA_DIR` 覆盖目标路径。

> 老用户升级后：环境变量需改名（无兼容回退），数据由迁移逻辑自动搬运。

### Removed — 减法批次 6/7

| 批次 | 内容 | 规模 |
|---|---|---:|
| 6 | 6 个业务内置工具（factor/data/backtest/backtest_analysis/data_clean/goal）从 L3 `kernel/agent/builtin_tools/` 归位 L2 `apps/builtin_tools/`，经 `CapabilityRegistry` 注册成 6 个 `tool.*` kind | 3,673 行跨层 |
| 7 | 9 个纯业务角色提示词归档（market_scanner / regime_classifier / stress_tester / position_auditor / report_writer / benchmark_compare / concentration_check / icarus_review） | 9 文件 |

> 批次 7 首版**误归档**了框架能力（4 个工作流 JSON、26 个 skills、14 个
> role_factory 角色提示词），已在 `bd3f6009` 全部恢复——它们是 harness 的
> 技能注入源与多角色编排基础，与量化业务无关。

### Added

- `foundation/storage/sqlite.py::ensure_data_dir()` — 数据目录解析 + 一次性迁移 +
  进程内锁（`pytest -n 4` 并发安全）。
- 架构图新增「能力注册」与「业务工具归位」说明；层体量全部 AST 重测。

### Fixed

- `install.py` / `install.sh` 的 `agentnodes.cli.llm_config_check` 路径错误
  （`cli` 早已搬到 `interfaces/cli/`，原路径永远 ImportError 且被裸 except 吞掉）。
- `pyproject.toml` 的 `[project.scripts]` 同名定义两次。
- 3 条指向已删目录的 ruff `per-file-ignores`（alpha_zoo / data_source / study_archived）。

---

## [Unreleased]

### Changed — 项目重定位（2026-11-05）

本仓库从 QuantNodes 量化研究项目中剥离出 **agent 框架**部分独立开发。
业务侧（回测 / 因子 / 行情 / 研究流水线）按
[`docs/design/subtraction-roadmap-v2-20261105.md`](docs/design/subtraction-roadmap-v2-20261105.md)
分批移除，最终 `apps/` 只保留 `evolution`（RSI 闭环）与 `capabilities`（注册门面）。

已完成的减法批次（累计删除约 48,600 行，原 L2 的 75%）：

| 批次 | 内容 | 删除行数 |
|---|---|---:|
| 1 | `apps/alpha_zoo`（468 文件） | 27,263 |
| 2 | `goal` / `hypothesis` / `validation` / `portfolio` / `export` | 9,328 |
| 3 | `study` / `autoresearch`（Ticket 提取到 L3） | ~12,000 |
| 4 | 回测与验证域（进行中） | ~5,982 |

**结构性成果**：`L3→L2` 从 46 条清零（CapabilityRegistry 端口化），
`L2→L1` 清零，上行违规从 55 降到 2（均为 L3→L1 展示层引用）。

**文档重组**：`docs/` 分为 `guides/`（现行手册）· `design/`（仍生效的设计）·
`archive/`（历史记录）三层；新增 `docs/REFERENCE.md`（命令/工具/环境变量全表）；
根 `README.md` 从 840 行精简到约 260 行，只描述框架本体。

**包名重命名** `agentnodes` → `agentnodes` 是批次 9，**尚未执行**。

### Added
- Chat 智能体 `run_command`（bash/python）能力：`AN_ALLOW_SHELL_TOOLS=1`
  环境变量开启（支持 cwd `.env` 配置），plan mode 始终禁用；
  抽出 `chat._shell_tools_enabled()` 统一开关决策。
- `tests/test_chat_shell_tools.py` — shell 工具门控决策测试。

### Fixed
- `.env` 加载：`LLMConfig._try_load_dotenv` 显式加载进程 cwd 的 `.env`。
  原实现使用无参 `load_dotenv()`，其 `find_dotenv()` 从库文件位置向上
  搜索而非 cwd，导致 serve 进程永远读不到工作区 `.env`。
- `chat.md` 提示词：移除「不要执行 shell 命令」禁令，改为指引经
  `run_command` 在工作区内执行。
- `workspace_setup.smart_init_workspace_templates`：排除 `__pycache__`，
  不再把编译缓存 `.pyc` 复制进用户工作区。

### Tests
- 工具测试迁移 v2 调用（`execute(ctx=ToolContext(...), ...)`）：
  `test_tools_integration.py`（20）、`test_goal_e2e.py`（15）。
- `test_persona_threading.py` / `test_iteration_budget_wiring.py`：
  attempts 表补齐 `mode/model_override/thinking` 列、`_Body` 补齐
  `mode/model/thinking` 字段（web_session v5 迁移后同步）。
- `test_workspace_setup.py`：文件计数改为动态计算（模板目录实扫）。
- compact 测试同步新默认（`llm_summarize_ratio=0.80`）与 L4 触发条件
  （消息需超出 recent 保留预算、user/assistant 交替）。
- `test_common_prompts.py`：`study_collector`/`study_reviewer`/
  `workflow_orchestrator` 补 common 层引用。
- swarm worker / projector / run_backtest 测试同步 v2 行为
  （ctx 注入、compaction 标记保留原消息、结构化错误 envelope）。
- `auth.py`：注册端点恢复为可配置开关
  （`AN_ALLOW_REGISTRATION=1` 开启，默认仍禁用；E2E 测试启用）。
- `conftest_e2e.py`：前端构建检测 E2E hooks（`VITE_E2E=1`），缺失自动重建。
- `test_webui_e2e_playwright.py`：适配 Chat 路由 `/chat`（`/` 现为 Dashboard）、
  自动创建会话行为、发送按钮新选择器。

### Fixed（测试套件顺序污染——全套 391 失败归零）
- **浏览器测试默认跳过**（`AN_RUN_BROWSER_TESTS=1` 开启，e2e.yml 显式设置）：
  Playwright sync API 会在主线程保留运行中的 asyncio loop，导致后续所有
  async 测试报 ``Runner.run() cannot be called from a running event loop``
  （波及 300+ 测试）。
- **`sse_buffer.push`**：无当前 event loop 时（主线程被
  `asyncio.set_event_loop(None)` 分离）直接 `evt.set()`，不再因
  `get_event_loop()` 抛错而静默吞掉通知。
- **`test_event_log_schema`**：tearDown 还原 `AN_WORKSPACE_PATH`
  （泄漏后整套 session DB 被重定向到共享临时库 → 级联 `database is locked`）。
- **conftest 隔离**：每测试快照/还原 `AN_WORKSPACE_PATH`/`AN_SESSIONS_DB`/
  `HYPOTHESIS_USE_SQLITE`/`STATIC_DIR`；清理 SessionService 缓存 +
  MemoryManager 单例 + 主线程 SQLite 连接 + logging 级别 + asyncio loop 绑定。
- **`test_hypothesis_registry_sqlite` 后的日志污染**：`create_app()` 会把
  `agentnodes` 命名空间日志级别设为 INFO，过滤后续测试的 DEBUG
  断言（`assertLogs`）——conftest 测试后还原日志级别。
- **`test_chat_loop` 后的 AgentLoop mock 失效**：`chat_loop` 模块级绑定
  `AgentLoop`，patch `loop.AgentLoop` 对已 import 的 `chat_loop` 无效——
  `test_cli_llm_streaming` 改为 patch `chat_loop.AgentLoop`。
- **`test_cli_registry` 清空全局命令表**：`reset_registry()` 后未重注册核心
  命令，后续 `init` 等 CLI 分发全部失效——模块级 setup/teardown 重载
  core_commands。
- **`test_init_e2e`**：同时 patch `_auto_onboard.run_onboarding`（模块级
  绑定，patch `onboard.run_onboarding` 对其无效）。
- **`test_webui_visual`**：适配新版前端——聊天/DAG 路由（`/chat`、`/dag`）、
  整页截图替代失效的元素选择器、DAG 可视化类改为 skip（被
  `test_webui_catalog` 的 `catalog_dag-*` 覆盖）；视觉基线刷新。

## [0.6.0] - 2026-07-28

### Added
- **8 prompt templates** for workflow agents:
  `market_scanner`, `regime_classifier`, `report_writer`,
  `position_auditor`, `stress_tester`, `icarus_review`,
  `benchmark_compare`, `concentration_check`.
- `tests/test_goal_workflow_prompts.py` — 27 tests for prompt template
  loading, content validation, and PromptBuilder integration.

## [0.5.5] - 2026-07-28

### Added
- **ASCII DAG visual editor** (`dag_renderer.py`): renders workflow DAGs
  with status icons (✓ ⏳ ✗ ○), selection markers, and progress display.
- **`DAGView` TUI widget** (`dag_view.py`): Textual widget with j/k/h/l
  keyboard navigation, status updates, and close action.
- **`save_goal_workflow()`**: atomic YAML write with optional `.bak`
  backup and DAG validation.
- `tests/test_dag_renderer.py` — 22 tests for render_dag + save_goal_workflow.
- `tests/test_dag_view_widget.py` — 8 tests for DAGView rendering + navigation.

## [0.5.4] - 2026-07-28

### Added
- **4 new workflow presets**: `goal_market_analysis`, `goal_risk_assessment`,
  `goal_strategy_review`, `goal_portfolio_review`.
- **Cookbook** (`docs/archive/undated/goal-workflow-cookbook.md`): 5-minute tutorial for
  custom workflow creation.
- **Demo script** (`examples/goal_workflow_demo.py`): Python API usage example.
- `tests/test_goal_workflow_v054.py` — 43 tests for presets + cookbook + demo.

## [0.5.3] - 2026-07-28

### Fixed (P1 — 让自定义真正生效)
- **P1.1**: `_build_controller` now populates `AgentRegistry` from YAML agents.
- **P1.2**: `should_stop()` checks `runner._state.cancelled` so
  `pause(immediate=True)` actually interrupts DAG execution.
- **P1.3**: Checkpoint saves/restores real `layer_results` (not empty dict).
- **P1.4**: Expression DSL supports `and`/`or`/`not` boolean logic
  with correct precedence.
- **P1.5**: SwarmRuntime uses `PromptBuilder` for structured prompts.
- **P1.6**: Dead params (`agent_runner`, `runner_kwargs`) emit
  `DeprecationWarning` (to be removed in v0.6.0).
- **P1.7**: `workflow_id` persisted in goal row on `start()`.
- `tests/test_goal_workflow_v053.py` — 17 tests for all P1 fixes.

## [0.5.2] - 2026-07-28

### Added
- **`WorkflowWorker`**: async wrapper for `GoalWorkflowRunner.start()`
  with state transitions (idle → running → completed/failed).
- **Ctrl+G pause**: pressing Ctrl+G pauses active workflow before
  falling back to continuation toggle.
- **GoalPanel subscription**: `GoalPanelObserver` receives workflow events
  and updates the TUI goal panel in real-time.
- `tests/test_goal_workflow_v052.py` — 16 tests for worker + TUI integration.

## [0.5.1] - 2026-07-28

### Added
- **`/goal start <objective> --workflow <name>`**: loads YAML workflow preset.
- **`/goal workflows [list|show|path]`**: enumerate/display workflow presets.
- **`/goal checkpoint [save|list|resume|delete]`**: crash recovery for workflows.
- `tests/test_goal_workflow_v051.py` — 22 tests for CLI subcommands.

### Fixed (DAG framework)
- **Unified DAG convention** to `{node: [upstream_deps]}` across all modules.
- **`dag.py`**: `topological_layers` + `validate_dag` now use deps convention.
- **`dag_renderer.py`**: edge-drawing logic corrected for deps convention.
- **`SwarmRuntime._topological_layers` removed**: unified with `dag.py` version.
- **`find_downstream(adj, node)`**: BFS to find all nodes depending on a node.
- **`find_upstream(adj, node)`**: BFS to find all nodes a node depends on.
- **`ExpressionEvaluator`**: `not` operator now has correct precedence
  (higher than `and`/`or`).
- **`AgentLoop` tests**: fixed hang caused by `stream_mode=True` default
  without mocking `client.stream`.

## [0.5.0] - 2026-07-24

### Changed
- **`agentnodes init`** rewritten as a 5-step TTY credentials wizard
  (mirrors vibe-trading). Two init paths now share a single backend:
  - A. Explicit: `agentnodes init` → `cli.cmd_run_onboarding`
    (Rich prompt_toolkit wizard, `--force` flag)
  - B. Implicit: `agentnodes` bare TTY → `cli._auto_onboard.
    _maybe_run_onboarding` (auto-trigger when no `.env` candidate exists)
- Both paths write `~/.quantnodes/agentnodes/.env` with chmod 0600,
  atomic `.env.partial → os.replace`.

### Removed
- Workspace scaffold helpers from `cli/__init__.py`:
  `_load_template`, `_render_template`, `_create_strategy`,
  `_init_duckdb`, `_init_git`, `_run_baseline_backtest`.
  These are dead code as of v0.5.0 — `init` no longer creates config.yaml,
  .prompts/, .skills/, strategies/, DuckDB, or git repos.
- Test classes that tested the removed scaffold:
  `TestRenderTemplate`, `TestCmdInit`, `TestCmdInitNoBaseline`,
  `TestCmdInitConfigYAML`.

### Added
- `cli/_auto_onboard.py` — auto-trigger wizard on bare TTY launch.
- `tests/test_init_wizard.py` — 25 test cases covering wizard flow,
  migration, overwrite, auto-trigger, and cancel paths.
- `docs/archive/2026-11/research/v0.5.0-init-literature.md` — literature survey
  (Red Hat CLI UX guide, python-prompt_toolkit docs, dotenv README).
- `docs/archive/undated/PLAN-phase1-4.md §5` — init rewrite design doc.

### Fixed
- Legacy users with `~/.strategy-research/.env` are silently migrated to
  `~/.quantnodes/agentnodes/.env` on first wizard run (old file
  left intact).

## [0.4.0] - 2026-07-24

### Added (Textual TUI — full-screen multi-pane interface)
The ``agentnodes`` binary now launches a real Textual-based
full-screen terminal UI by default (TTY only). All 16 slash commands
plus the streaming LLM bridge live inside the same Textual app.

### Added (TUI startup capture tests — CI artifact upload)
``tests/test_cli_tui_startup_capture.py`` captures the TUI at 7 lifecycle
states (mount, tool event, LLM streaming, halt, full lifecycle, ASCII
fallback, responsive sizes) and saves SVG screenshots + transcript text
to ``tui-captures/``.  The GitHub Actions workflow uploads these as
build artifacts (30-day retention) for visual regression review.

### Added (Unicode ↔ ASCII fallback)
Components that emit a small set of Unicode glyphs (``●``, ``×``,
``…``, ``·``, ``→``) now auto-detect ASCII-only terminals and substitute
one-character ASCII lookalikes (``*``, ``x``, ``...``, ``-``, ``->``)
so non-UTF-8 environments (legacy ``vt100``, plain serial consoles,
``LANG=C`` locales) render readable output.

- **`cli.utils.ascii_compat`** — new module. ``is_ascii_mode()`` probes
  three signals in order: per-thread ``register_ascii_mode``
  override → ``STRATEGY_ASCII_MODE=1`` env → ``LANG/LC_ALL/LANGUAGE``
  starting with ``C`` or ``POSIX`` → ``sys.stdout.encoding``.
- `ELLIPSIS_*`, `MIDDOT_*`, `ARROW_*` symbol pairs exposed for direct
  lookup. ``status_marker(status)`` returns the matching glyph pair.
- ``ascii_fallback(text)`` substitutes Unicode glyphs in arbitrary
  strings (e.g. user-supplied log content).
- Consumers wired up:
  - ``cli.components.tool_event.render_tool_event`` picks the live
    marker glyph at call time so post-import mode changes are picked
    up; ``summarize_args`` uses the live ellipsis.
  - ``cli.components.hint_bar.render_hint_bar`` uses the live ellipsis
    when truncating the left side to fit width.

##- **`cli.tui.app.ResearchApp`** — top-level ``textual.App`` subclass
  composing Header + Horizontal(Sidebar / Transcript / Rail) +
  ChatInput + HintFooter. CSS at ``cli/tui/styles.tcss``.
- **`cli.tui.widgets`** — six thin Textual-native wrappers:
  - `Banner(Static)` — gradient logo Renderable at transcript top.
  - `TranscriptView(RichLog)` — scrolling chat log (write messages).
  - `ActivityRail(Log)` — right-panel ticker; ``write_event()`` formats
    via the existing `tool_event.beautify_tool_name` /
    `summarize_args` / `render_tool_event` helpers.
  - `CommandSidebar(ListView)` — clickable list of slash commands.
  - `ChatInput(Input)` — bottom prompt; submits via ``SynthesizeInput``.
  - `HintFooter(Footer)` — Textual standard footer with our brand.
- **`cli.tui.session.ChatSession`** — async turn dispatcher. Wraps
  ``cli.interactive.main.process_turn``; on ``rc == 2`` invokes
  ``app.exit()``; on ``ctx.pending_prompt`` (queued by ``/journal`` /
  ``/shadow``) re-dispatches automatically.
- **`cli.theme.captured_console(width=120)`** — contextvars-based
  context manager that installs a recording Console as the singleton
  override for one turn. ``ChatSession.dispatch`` uses it to capture
  handler output without disturbing the legacy REPL path.
- **`cli.llm_streaming.stream_chat_to_tui`** — async bridge that runs
  the configured ``OpenAICompatClient.stream`` from a worker thread
  (via ``asyncio.to_thread`` so the Textual event loop never blocks
  on the network), posts a "thinking" line + the final assistant
  reply to the TranscriptView, and appends the reply to ``ctx.history``
  for future-turn context.
- **`cli.tui.widgets.ResumeOrNewModal`** — Textual ``ModalScreen``
  mirroring the legacy ``(r)esume / (n)ew`` prompt. Pushes the most
  recent session title via the latest ``core/session/db.py``
  ``list_sessions(limit=1)``.
- **`cli/__main__.py`** — TTY-aware dispatcher:
  - TTY + bare argv → ``ResearchApp().run()`` (the TUI).
  - TTY + ``--repl`` / ``--banner`` → legacy prompt_toolkit REPL
    (escape hatch for terminals that don't support mouse / truecolor).
  - TTY + subcommand/``--help``/``--llm-list-profiles`` → argparse CLI.
  - Non-TTY (piped / CI) → argparse help (no hang).
  - All branches exit cleanly via ``SystemExit`` propagation; the
    ``sys.argv`` stub is restored in a ``finally``.
- New dependency in base ``dependencies``: ``textual>=0.50``.
- Test suite: 5 new files, +61 tests (``test_cli_tui_app``,
  ``test_cli_tui_session``, ``test_cli_tui_session_capture``,
  ``test_cli_captured_console``, ``test_cli_llm_streaming``) +
  rewrite of ``test_cli_entry_dispatch`` (29 tests, TTY-injection).
  All 25+ legacy handler tests in ``test_cli_chat_cmd``,
  ``test_cli_show_cmd``, ``test_cli_help``, ``test_cli_goal_cmd``,
  ``test_cli_memory_cmd``, ``test_cli_session_cmd`` continue to pass
  because the capture context is opt-in via the session dispatcher
  rather than baked into the handlers themselves.

### Added (Rich CLI / vibe-trading parity)
- **`cli.theme`** — Rich stylesheet + dark-mode detection (`is_dark()`, `force_dark()`).
- **`cli.utils.format`** — `format_duration(ms/s)`, `format_tokens(n)`, `abbreviate_num(n, currency=)`
  with banker's rounding + 3-decimal precision.
- **`cli.utils.thinking_verbs`** — verb pool + `pick_thinking_verb(seed=)` for seeded determinism.
- **`cli.components`** —
  - `WorkingIndicator` (`ThinkingSpinner`).
  - `tool_event.py` — `beautify_tool_name`, `summarize_args`, `render_tool_event(s)`.
  - `hint_bar.py` — left+right hint bar with overflow truncation.
  - `chat_log.py` — turn replay rendering.
- **`cli.ui`** —
  - `banner.py` — 8-line gradient logo + version line, `#258BFF→#A5CFFF` lerp.
  - `transcript.py` — markdown answer renderer (pipe-table upgrade, **bold**/*italic*/`code`/--- strip).
  - `rail.py` — `RailRunDashboard` event dispatcher (tool_call/text_delta/tool_progress/
    tool_heartbeat/tool_result/thinking_done/llm_usage/compact).
- **`cli.commands`** —
  - `slash_router.py` — 16-entry `SLASH_COMMANDS` registry, fuzzy matcher
    (prefix > substring > subsequence), `_ALIASES` (q/exit/:q → quit, ? → help),
    `match_commands` (bare `/` returns full list).
  - `help.py` — `render_help_table`: commands grid + shortcuts grid.
  - `show.py` — `/show`, `/pine`, `/skill` with `_locate_run`.
  - `slash_session.py` — `/history`, `/search`, `/export`.
  - `slash_memory.py` — `/memory list/show/search/forget` (refuses when `yes=False`).
  - `slash_goal.py` — `/goal status/start/evidence/complete/cancel/help`.
  - `slash_chat.py` — `/model`, `/clear(ctx)`, `/quit → 2`, `/debug(ctx)` toggle,
    `/journal`, `/shadow` (queues prompt on `ctx.pending_prompt`).
  - `slash_halt.py` — bare-word kill switch (`停/停手/stop/kill/halt`) + `/resume/continue/go`.
- **`cli.interactive`** —
  - `completer.py` — `SlashCompleter(max_suggestions=8)` for prompt_toolkit.
  - `main.py` — `InteractiveContext` dataclass, `_DISPATCH` table (16 handlers),
    `dispatch_slash()`, `process_turn()` (single-turn driver, halt/resume intercept,
    proposal pick intercept, plain text → `ctx.history`), `main(argv)` (`--banner` flag).
- **`cli.onboard`** — 5-step onboarding wizard (provider → model → key → timeout →
  optional tushare). `Provider` × 5, `BACK`/`CANCEL` sentinels, `run_onboarding(env_dir,
  inputs, skip_tushare)`, `is_onboarded(env_dir)`. Skips step 3 if `key_env is None`.
- **`cli.halt`** — thread-safe `HALT` sentinel + `trip_halt(reason=)`/`clear_halt()`/
  `is_halted()`/`require_not_halted(operation=)` + `HaltError`.
- **`cli.mandate`** — research-proposal intercept: `Proposal`, `make_proposal`,
  `is_pick(input, proposal)`, `capture_pick(input, proposal)` returning
  `{index, label, payload, context}` or `None`, `has_pending_proposal(ctx)`.
- **Entry dispatcher** — `cli/__main__.main()` picks Rich REPL when argv is empty or
  contains only `--banner`; otherwise delegates to argparse `cli.main()`. New
  console_script: `agentnodes` (v0.4.0).

### Fixed
- ``data_source_registry.get_loader_or_fallback``: unknown source names
  (e.g. ``data_fusion``) now raise ``DataSourceNotFoundError`` immediately
  instead of silently falling back to tushare.
- `cli.onboard.run_onboarding`: step 1 now consumes one input (not N), fixing the
  "provider loop reads too many lines" bug.
- `cli.slash_goal`: `append_evidence` switched from positional to keyword-only
  `session_id/goal_id/expected_goal_id/evidence` to match store API.
- TUI dispatch: ``app.post_message(WriteTranscript)`` does not reach
  nested widget children; the streaming bridge resolves the
  ``TranscriptView`` via ``app.query_one(...)`` and posts directly
  to the widget, mirroring the existing
  ``ResearchApp.write_transcript`` contract.
- ``cli.tui.widgets.rail.ActivityRail.write_event``: pass keyword args
  (``status=``, ``duration_ms=``, ``result_summary=``) matching the
  updated ``render_tool_event`` signature.

### Changed (code cleanup)
- Remove 9 unused imports (F401) across ``cli/`` modules.
- Remove 2 unused variables (F841): ``rc`` in ``action_show_help``,
  ``arg_sum`` in ``rail.py``.
- Extract 5 duplicate ``_reset_halt`` fixtures into ``tests/conftest.py``
  (autouse).
- Fix E501 long lines in ``banner.py`` and ``__init__.py``.
- Add ``tui-captures/`` to ``.gitignore``.

### Tests
- +629 new tests (`5683 → 6212`). All CLI modules now have dedicated
  suites including the full Textual TUI lifecycle
  (``run_test`` mount + handler dispatch + LLM stub integration),
  the Unicode ↔ ASCII auto-fallback layer (28 tests in
  ``test_cli_ascii_compat``), and 7 TUI startup capture tests
  (``test_cli_tui_startup_capture``) that save SVG artifacts for CI.
- **P3-B/C/D/E unit test coverage** — 117 new tests.
  - `tests/test_goal_p3b.py`: progress_percent, decompose_goal, sub/parent goals (13).
  - `tests/test_hypothesis_p3c.py`: VALID_TRANSITIONS, derive/link/contradicts (35).
  - `tests/test_hypothesis_store.py`: SQLite CRUD, FTS5 search, JSON migration (37).
  - `tests/test_hypothesis_validator.py`: validate_hypothesis auto-validation pipeline (20).
  - `tests/test_goal_hook_p3d.py`: _on_goal_complete hook, autoresearch CLI helpers (12).
- **HypothesisStore concurrency smoke tests** — 5 tests for parallel create/update/search.
  - `tests/test_hypothesis_store_concurrent.py`.
- **API router behavior tests** — 18 new tests in `tests/test_api.py`: goal
  list/evidence/complete, hypothesis create/list/search/update.

### Fixed
- ``data_source_registry.get_loader_or_fallback``: unknown source names
  (e.g. ``data_fusion``) now raise ``DataSourceNotFoundError`` immediately
  instead of silently falling back to tushare.
- `cli.onboard.run_onboarding`: step 1 now consumes one input (not N), fixing the
  "provider loop reads too many lines" bug.
- `cli.slash_goal`: `append_evidence` switched from positional to keyword-only
  `session_id/goal_id/expected_goal_id/evidence` to match store API.
- TUI dispatch: ``app.post_message(WriteTranscript)`` does not reach
  nested widget children; the streaming bridge resolves the
  ``TranscriptView`` via ``app.query_one(...)`` and posts directly
  to the widget, mirroring the existing
  ``ResearchApp.write_transcript`` contract.
- ``cli.tui.widgets.rail.ActivityRail.write_event``: pass keyword args
  (``status=``, ``duration_ms=``, ``result_summary=``) matching the
  updated ``render_tool_event`` signature.
- **HypothesisStore concurrency safety**: ``create()`` and ``update()``
  now hold ``self._lock`` across the entire method body (SELECT + write).
  Previously, releasing the lock between SELECT and BEGIN IMMEDIATE
  caused ``OperationalError`` under parallel writes.
- **API router error codes**:
  - ``hypothesis_update``: returns 404 for missing ID (was 500).
  - ``goal_complete``: returns 409 for stale goal (was 500), 400 for
    invalid state (was 500).
- **API router alignment with P3 stores**:
  - ``goal_list`` actually calls ``store.list_goals()`` (was hardcoded ``[]``).
  - ``goal_evidence`` uses ``EvidenceInput`` + ``append_evidence()`` (was
    deprecated ``add_evidence``).
  - ``goal_complete`` uses ``update_status()`` (was deprecated
    ``transition_status``).
  - ``hypothesis_create`` accepts ``universe``/``signal_definition`` (was
    legacy ``tags``/``metadata``).
  - Hypothesis serialization uses ``to_dict()`` (was ``__dict__``, which
    broke datetime JSON serialization).

### Changed
- ``GoalStore._on_goal_complete``: added missing ``logger`` import.
- ``HypothesisStore._migrate_from_json``: JSON fallback path now derives
  from ``db_path.parent`` (was hardcoded ``~/.agentnodes/``),
  enabling test isolation via ``tmp_path``.
- Remove 9 unused imports (F401) across ``cli/`` modules.
- Remove 2 unused variables (F841): ``rc`` in ``action_show_help``,
  ``arg_sum`` in ``rail.py``.
- Extract 5 duplicate ``_reset_halt`` fixtures into ``tests/conftest.py``
  (autouse).
- Fix E501 long lines in ``banner.py`` and ``__init__.py``.
- Add ``tui-captures/`` to ``.gitignore``.

### Tests
- +629 new tests (`5683 → 6212`). All CLI modules now have dedicated
  suites including the full Textual TUI lifecycle
  (``run_test`` mount + handler dispatch + LLM stub integration),
  the Unicode ↔ ASCII auto-fallback layer (28 tests in
  ``test_cli_ascii_compat``), and 7 TUI startup capture tests
  (``test_cli_tui_startup_capture``) that save SVG artifacts for CI.
- P3-B/C/D/E unit test coverage: goal progress/decompose, hypothesis
  transitions/derive/link, SQLite CRUD/FTS5, auto-validation pipeline,
  goal hook, concurrency smoke, API router behavior (140 new tests).

## [0.3.0] - 2026-07-22

### Added

#### P3-a: Goal subsystem (research-only ledger)
- `core/goal/`: GoalStatus (12 lifecycle values), RiskTier (4 values
  including LIVE_TRADING_OR_EXECUTION which is rejected at create),
  GoalRecord + GoalClaim + GoalCriterion + EvidenceInput/Record + AuditRow
  + StaleGoalError — all frozen dataclasses.
- `core/goal/policy.py`: normalize_required_text + reject_live_execution_objective
  (rejects English + Chinese live-trading phrases).
- `core/goal/store.py`: SQLite-backed GoalStore at
  `~/.agentnodes/goals.db` with WAL + busy_timeout + foreign keys.
- `core/goal/context.py`: format_goal_context + format_goal_continuation_prompt.
- `core/goal/cli.py`: 7 subcommands (start / status / evidence / audit /
  complete / list / cancel).
- `agentnodes goal ...` CLI surface.

#### P3-b: Hypothesis subsystem
- `core/hypothesis/registry.py`: File-backed JSON registry at
  `~/.agentnodes/hypotheses.json` (atomic write, malformed
  raises ValueError).
- `core/hypothesis/auto_create.py`: HypothesisAutoCreator — idempotent
  helper that creates an `exploring` hypothesis on first AgentLoop call
  per (strategy, market).
- 5 statuses: exploring / testing / validated / rejected / monitoring.
- SHA-256-derived `hyp_<12hex>` IDs with collision suffix.
- Token-overlap search across all serialized fields + recency tiebreak.
- `core/hypothesis/cli.py`: 6 subcommands (create / list / show / update
  / search / link).
- `agentnodes hypothesis ...` CLI surface.

#### P3-c: Validation toolkit
- `core/validation/market.py`: MarketType enum (7 values) +
  bars_per_year + warn_if_unsupported_market (UserWarning for
  non-supported markets).
- `core/validation/trade_input.py`: Lightweight TradeInput dataclass.
- `core/validation/monte_carlo.py`: Monte Carlo permutation test.
- `core/validation/bootstrap.py`: Bootstrap Sharpe CI.
- `core/validation/walk_forward.py`: Walk-Forward analysis.
- `core/validation/runner.py`: Orchestrator with multi-market support.
- `core/validation/utils.py`: `_json_safe` (NaN/inf → None), `_sharpe`.
- `core/validation/cli.py`: `validate-run <run_dir>` command.
- `agentnodes validate-run ...` CLI surface.

#### P3-d: Integration
- AgentLoop gained `session_id`, `strategy_name`,
  `enable_goal_injection`, `enable_hypothesis_auto_create` parameters
  (all optional, backward-compatible).
- AgentLoop.run() now auto-creates an exploring hypothesis on first
  call per (strategy, market) and injects the current
  `<current-research-goal>` block into the user message.
- Workflow layer integration pending (Week 14).

#### Documentation
- `docs/archive/undated/goal-design.md` — comprehensive design doc for the Goal
  subsystem (10 sections, including data model + CLI + limitations).
- `docs/archive/undated/validation-design.md` — multi-market roadmap + current
  support matrix.

### Changed
- AgentLoop __init__ signature now includes 4 new optional params.
- CLI surface gained 14 new subcommands (7 goal + 6 hypothesis + 1 validate-run).

### Tests
- Total tests: 3,770 → 4,053 (+283 new tests).
- New test files: test_goal_* (6), test_hypothesis*.py (2),
  test_validation_*.py (6), test_p3_*.py (3).

## [0.2.0] - 2026-07-22

### Added
- Hook system (P2-a): UnifiedHook (16 events) + AgentHook (13 events).
- Memory FTS5 (P2-c): global index + recency boost + write dedup.
- Session management (P2-d): SQLite + FTS5 + triggers + rate limiter.
- CLI integration (P2-e): session stats / list subcommands.

## [0.1.0] - 2026-07-22

### Added
- Initial release: workspace init, baseline backtest, AgentLoop, 6 tools.

[0.4.0]: https://github.com/sn0wfree/agentnodes/releases/tag/v0.4.0
[0.3.0]: https://github.com/sn0wfree/agentnodes/releases/tag/v0.3.0
[0.2.0]: https://github.com/sn0wfree/agentnodes/releases/tag/v0.2.0
[0.1.0]: https://github.com/sn0wfree/agentnodes/releases/tag/v0.1.0
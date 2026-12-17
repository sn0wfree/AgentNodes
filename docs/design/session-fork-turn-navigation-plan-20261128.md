# 会话分叉与回合导航 实施规划

> **性质**：实施方案（**已确认，2026-11-28**；D1-D8 默认决策全部生效；**B1-B3 已实施**，实施修订见 §8）。对应 [全功能对比](../comparison-agentnodes-zcode-codex-20261128.md) §5-P1 第 6 项。
> **日期**：2026-11-28。
> **目标**：激活事件溯源已预留的分叉能力，交付「从此分叉 / 重试本回合 / 编辑并分叉」三个消息级动作；同会话多分支（Phase D）不在本次范围。

## 1. 现状核实（本次实读，file:line 为当前工作区）

**已就绪、直接复用：**

| 能力 | 位置 | 说明 |
|---|---|---|
| `EventStore.fork()` | `src/agentnodes/kernel/session/state/event_store.py:557` | 复制 `[0, at_seq]` 到新会话（新 seq 空间 1..N、branch="main"、锁内快照经 `PlatformStore.copy_prefix`）；InMemoryStore 显式拒绝（RuntimeError） |
| branch schema | `src/agentnodes/kernel/session/db.py:281-291`（migration v6） | event_log UNIQUE 已升级为 `(aggregate_id, branch_id, seq)` |
| branch 读过滤 | `event_store.py:528-551`（`replay(branch_id=)`） | 本次用不上，Phase D 用 |
| messages.seq 列 | `db.py:121`（UNIQUE INDEX `uq_messages_session_seq`） | **message→seq 解析是现成的** |
| seq 分配 | `event_store.py:579`（`latest_seq+1`，按 aggregate） | 新会话语义下无需改动 |
| 消息分页（seq 排序） | `src/agentnodes/interfaces/api/routers/web_session.py:337-409` | `before` 游标内部已映射为 seq |
| 会话 CRUD + 归属校验 | `web_session.py:197-286` + `enforce_session_owned` | fork 端点挂这里，鉴权模式照抄 |
| 前端开标签 | `webui/frontend/src/stores/session.ts:330-338`（`openSession(id)`） | 分叉成功后直接复用 |
| 消息操作菜单 | `webui/frontend/src/components/chat/MessageActions.tsx:57-86` | 现有"重新生成"是**追加式**重发，不截断不分叉 |

**缺口（本次要补的）：**

1. fork 无 HTTP 端点、无前端入口、无 CLI 子命令——纯内核能力，产品面为零。
2. `fork()` 只收 `at_seq`，不收 `at_message_id`；无会话行创建、无血缘记录、无标题编号。
3. compact 事件重映射：`compact` marker 携带 `compacted_until_seq`（源会话 seq 空间），前缀复制重排 seq 后语义失真——**fork 用例必须做仿射重映射**（前缀复制保序，`new_seq = old_seq − offset`，offset 恒定，重映射是平凡的）。
4. sessions 表无血缘字段（`db.py:74-84`：无 config/JSON 列）。

## 2. 语义定义（先定规范，随实现落 GLOSSARY）

- **分叉（fork）**：从会话 S 复制事件前缀到**新会话 S′**。S 的**原有消息与事件不被改写**（仅追加一条 `fork.created` 审计事件，见 §2.1）；S′ 拥有独立 seq 空间、独立标题（`原标题 · 分叉N`）、血缘元数据。运行态（attempts、队列、SSE 订阅）不复制。
- **回合导航（本次交付的形态）**：消息级三动作，全部经"分叉"实现——
  - **重试本回合**（助手消息菜单）：复制到该助手回合的**用户消息之前**，并在 S′ 自动发送原用户消息内容（**仅文本重发**，不复制原模型/模式/附件/思考档——见 §2.2）；
  - **编辑并分叉**（用户消息）：复制到该用户消息之前，在 S′ **预填草稿不自动发送**（用户改完再发）；草稿持久化失败时必须给出可见提示，不得提示"已分叉"成功；
  - **从此分叉**（助手消息）：复制到该消息**及其整个回合结束**，S′ 打开即用，不自动发送；
  - **从此分叉**（用户消息）：复制到该用户消息**之前**（回到这次提问之前），S′ 打开即用，不自动发送。

### 2.1 「源会话不变」的准确含义

分叉**不改写**源会话的任何既有消息或事件；唯一写入是源会话末尾追加的
`fork.created` 审计事件（`kernel/session/service.py`）。因此：

- ✅「源会话的原有消息与事件不被改写」「源会话是完整快照，可随时回到原点」
- ❌「源会话逐字节不变」——追加审计事件后它已不是逐字节相同。

### 2.2 「重试本回合」的准确含义

重试 = 在新会话上**重新发送同样文本**，请求体只有 `session_id` + `content`。
**不**复制原请求的模型、模式、思考档与附件；历史分页未载入的前置消息也不在
回溯范围内。用户可见文案必须明说这一点，不得暗示完整回合重放。
- **检查点（checkpoint）**：分叉点即隐式检查点——源会话天然是完整快照，不需要显式 checkpoint 存储。文件级快照不做（见 §6 不做清单）。
- **Phase D（不在本次）**：同会话多分支（branch-aware 投影 + `messages.branch_id` 列 + `sessions.active_branch` + 分支间 `< >` 切换 UI）。schema v6 已备，投影器读侧未接（`projector.py:197-214` 的 `load_events` 不按 branch 过滤），需要独立设计评审。

## 3. 关键设计决策（默认值可议，实施前请过目）

| # | 决策 | 默认方案 | 理由 |
|---|---|---|---|
| D1 | 分叉目标 | **新会话**（激活现有 `fork()`），不做同会话截断 | `fork()` 已实现且有锁内快照；同会话分支要动投影器/物化表/SSE 三层，留 Phase D |
| D2 | 边界解析 | API 收 `at_message_id` + `boundary: "before"\|"after"`，服务端经 `messages.seq` 解析为 `at_seq` | 消息 id→seq 是现成查询；前端无需感知 seq |
| D3 | 源会话正在运行时 | **409 拒绝**（`gateway.is_session_processing`，提示先停止） | 运行中分叉会撕裂"前缀快照"语义；与 Mailbox 安全点语义一致 |
| D4 | compact 重映射 | fork 用例内按 `new = old − offset` 重写 marker 的 `compacted_until_seq`；`copy_prefix` 返回映射所需信息 | 丢 marker 会让分叉后上下文暴增，不能省 |
| D5 | 血缘存储 | migration v7：`_add_column(sessions, "fork_meta_json", "TEXT")`，存 `{forked_from, forked_at_seq, boundary_message_id, created_at}` | tags_json 是用户数据不宜混用；migration 机制现成（照 v4/v5 幂等模式） |
| D6 | 现有"重新生成/编辑重发" | **保持追加式不动**，分叉作为新增菜单项，受 `chat-ui-config` visibility 开关控制 | Surgical——不改变既有用户行为，配置驱动是仓库既有模式 |
| D7 | 标题编号 | `原标题 · 分叉N`，N = 同源分叉序号（按 `fork_meta_json` LIKE 计数，对齐 ZCode v3.19.1 的自动编号） | 侧栏可辨识，无 UI 改造 |
| D8 | 权限 | 沿用 `enforce_session_owned`：S 的 owner = S′ 的 owner；InMemory 后端 → 409 | 无新模式 |

## 4. 分批实施（每批独立可验，批间不依赖未完成前置）

### B1 后端：fork 端点 + 用例（核心批）

改动点：

1. **migration v7**（`db.py` `_run_schema_migrations`）：`fork_meta_json` 列；`_row_to_session` 透出。
2. **kernel**（`kernel/session/service.py`）：`fork_session(session_id, at_message_id, boundary, actor_user_id) -> ForkResult`——
   - 消息→seq 单点解析（`SELECT seq FROM messages WHERE session_id=? AND id=?`；404 语义）；
   - busy 检查（D3）；
   - 调 `EventStore.fork()`；compact 重映射（D4，扫描新会话前缀内 compact 类事件重写 data）；
   - 会话行创建（`user_id` 继承、标题 D7、fork_meta D5）；
   - emit `fork.created`（源会话，data 含 `new_session_id/at_seq/boundary`，供源会话 UI 提示）。
3. **apps/chat**：`auto_send` 用例——复用 `send_async` 同款路径（Attempt 创建 + Gateway FOLLOWUP + `message_received`），只是跑在新 session_id 上；不复制 attempts。
4. **接口**（`web_session.py`）：`POST /api/chat/session/{session_id}/fork`，body `{at_message_id, boundary, auto_send?: {content}}`，response `{new_session_id, copied_events, at_seq}`；错误映射：InMemory→409、越界/消息不存在→404、busy→409。

Verify（B1 完成标准）：

- 单测：前缀复制数正确、新 seq 空间从 1、源会话逐字节不变、compact marker 重映射后投影语义不变（`_hidden_until_seq` 用新 seq 验证）、user_id 归属、标题编号、InMemory/busy/越界/消息不存在四类错误；
- API 契约测试：401/403/404/409；
- 分叉后再 `send_async` 一轮完整回合（e2e 级：事件落 S′、投影正确、SSE 可订阅）。

### B2 前端：三个消息动作 + 开标签

改动点：

1. `chat-ui-config`：新增 `allowFork` visibility（配置驱动，模式照抄现有 MessageBubble/ToolCallBlock 接线）。
2. `MessageActions.tsx`：加「从此分叉」「重试本回合」按钮（图标 + title，样式沿用现有 `btn` 类）；成功 → `sessionStore.openSession(new_session_id)`（`session.ts:330`）+ toast + 侧栏刷新。
3. `MessageBubble.tsx`：编辑区加「编辑并分叉」提交项（草稿预填路径，不自动发送）。
4. 源会话 UI：订阅 `fork.created`（`hooks/sse/` 增 handler），toast「已分叉到 <标题>」。

Verify：vitest——config 开关 on/off 渲染、三动作 payload（`at_message_id`/`boundary`/`auto_send`）、openSession 调用、`fork.created` handler；`tsc` 干净。

### B3 CLI：`session fork`

改动点：`interfaces/cli/commands/core_commands.py`（session 组内）加 `session fork <id> --at-message <id> | --at-seq <n> [--send "<content>"] [--to <new_id>]`；输出 `(new_session_id, copied)`。顺手把 `resume` stub（`cli/__main__.py:12`）**不动**——精准修改，另行立项。

Verify：CLI 单测（argparse 分发 + 正常路径 + 错误路径）；`--at-seq` 直通内核（跳过消息解析）。

### B4 收尾

- GLOSSARY.md 增加 分叉/回合导航 词条（§2 文案平移）；
- 对比文档 §5-P1 第 6 项标记已实施；
- 全量回归：pytest 全量 + 前端 vitest 全量 + tsc + gate。

## 5. 验收标准（Definition of Done）

1. 助手消息上点「重试本回合」：新标签打开，含分叉点之前的全部消息 + 一轮新回答；源会话原样。
2. 用户消息「编辑并分叉」：新标签草稿预填原内容，改后发送走正常链路。
3. 长会话（含 compact）分叉后：上下文构建（`load_history`）与源会话等价性成立（重映射正确）。
4. 运行中会话分叉得到明确 409 提示；InMemory（测试态）分叉得到明确 409。
5. 三入口（Web/CLI/内核）行为一致；全量测试绿。

**验收状态（2026-11-28 实施后）**：5 项全部达成——

| # | 状态 | 证据 |
|---|---|---|
| 1 | ✅ | `test_session_fork_service.py`（before/after 边界解析 + 源会话不变）、`forkTurnNavigation.test.tsx`（retryTurn → fork(before) → openSession → send_async 原内容） |
| 2 | ✅ | `forkTurnNavigation.test.tsx`（editAndFork → fork(before) → prefillDraft → openSession，**不** send_async） |
| 3 | ✅ | `test_session_fork_service.py::TestCompactRemap`（真缺口 offset≠0 → `compacted_until_seq` 3→2 重映射；无缺口 offset=0 → 原值不变） |
| 4 | ✅ | `test_chat_fork_contract.py`（409 busy / 409 degraded / 404 / 400 四类） |
| 5 | ✅ | 内核 16 + 契约 7 + CLI 6 + 前端 10 = 39 例新增；后端全量 8315+ 全绿、前端 1607 全绿、tsc 干净、lint 干净、分层门禁 0 上行违规 |

### 遗留项（本次不做，另行立项）

- **CLI 侧「重试本回合」**：CLI 只有 `session fork`（纯分叉），未接自动重发（CLI 发送链路与 Web 的 `/chat/send_async` 不同面）。
- **同会话分支切换**：Phase D（schema v6 已备，投影器读侧未接 branch）。
- **worktree 分叉**：AgentNodes 无 worktree 体系。

## 6. 不做清单（YAGNI，防 scope 蔓延）

- 同会话多分支 / 分支间 `< >` 切换 / checkpointRestored 式时间旅行（Phase D，另立设计评审）；
- fork 到 worktree（AgentNodes 无 worktree 体系，先有 fork 语义）；
- 文件级 checkpoint / 文件回滚（loop 已有 run 后 git commit，够用）；
- 跨用户分享式 fork、fork 合并（merge）、分叉树可视化；
- 改动现有追加式"重新生成/编辑重发"的默认行为（D6）。

## 7. 风险

| 风险 | 缓解 |
|---|---|
| compact marker 重映射遗漏（只重写 `compacted_until_seq` 但漏了 `messages` 替换列表内的 seq 引用） | **已排除**：`_on_compact` 对 `messages` 列表只做 (role, content) 匹配不读 seq（projection_handlers.py:638-677 实读确认），重映射目标唯一；单测覆盖 gap/无 gap 两分支 |
| 长会话 fork 性能 | `copy_prefix` 已是锁内单 SQL 批复制；补一条千级事件基准断言（<1s 量级即可，不做优化） |
| `fork.created` 事件被既有 SSE 去重/回放逻辑误处理 | 前端 handler 按事件 type 白名单接入（types.ts 联合 + EVENT_TYPES + HANDLERS 三处同步，契约测试钉住）；后端保持帧结构不变 |
| 标题编号并发冲突 | 编号计数与写入同事务；冲突时退化为时间戳后缀 |

## 8. 实施修订（2026-11-28，实施中发现并落地）

| # | 偏差 | 原因（实读证据） |
|---|---|---|
| R1 | **auto_send 移出 API 面**：fork 端点不触发 LLM；重试本回合 = 前端编排 fork → `openSession` → 正常 `/chat/send_async`；编辑并分叉 = fork → 草稿预填（`sr-draft-{id}` localStorage 约定）→ `openSession` | 保持 fork 端点纯净，单一发送路径（send_async 单点），不把 fork 与 Gateway/Attempt 耦合 |
| R2 | **messages 物化缺口**（计划遗漏）：fork 只复制 event_log，新会话 messages 物化表为空，直读路径（`GET /session/{id}/messages`）返回 0 条 → 新增 `SessionStore.materialize_projection()`（project + flush 一次，幂等），fork_session 内**先建会话行后物化**（messages FK → sessions 的顺序前提，测试反向验证） | web_session.py:337 直读 messages 表 |
| R3 | **边界解析走事件层**（D2 实现路径修正）：`messages.seq` 是投影局部计数（`len(state.messages)+1`，projection_handlers.py:105），不是事件 seq → `resolve_fork_boundary` 经 `EventStore.replay(types=["message_received","assistant_message"])` 按消息 id / attempt_id 回溯解析 | messages.seq ≠ event seq；`--at-seq` 保留为 CLI 直通路径 |

落地文件清单：`kernel/session/db.py`（migration v7）、`kernel/session/service.py`（resolve_fork_boundary + fork_session）、`kernel/session/store.py`（materialize_projection）、`kernel/session/state/event_store.py`（remap_compact_markers）、`foundation/storage/platform_store.py`（update_event_data 原语）、`interfaces/api/routers/chat.py` + `schemas/chat.py`（端点）、`interfaces/cli/commands/session.py` + `cli/__init__.py`（`session fork`）、WebUI（chatUiConfig fork 段 / forkActions.ts / MessageActions / MessageBubble / SSE 三处接线）、测试 ×4（service 16 + 契约 7 + CLI 6 + 前端 10）。

## 9. 提交留痕（2026-11-28 · commit 归属分散）

### 9.1 事实

本任务实施期间，仓库有**并行的 ruff 存量清理执行流**在同分支
（`refactor/session-lifecycle-kernel`）推进，产出 3 个 commit：

| commit | 主题 | 与本任务的关系 |
|---|---|---|
| `8f8cb699` | docs(cleanup)：ruff 存量清理批次方案 | 无关 |
| `19607e4c` | style(cleanup)：ruff 批1（I001 自动修复 113 处） | **卷入本任务 2 个文件** |
| `9a5c897b` | style(cleanup)：ruff 批2+3（F401/F841/I001 归零） | **卷入本任务 7 个文件** |

两次清理提交均以**全量暂存**方式提交，把当时工作区尚未提交的本任务后端改动
一并带入。**成因**：本任务按规约「不覆盖/回退/清理他人改动」执行，工作区自然
并存双方改动，而清理批次未做路径排除。

### 9.2 后端改动的实际归属

| 文件 | 改动 | 所在 commit |
|---|---|---|
| `kernel/session/service.py` | `resolve_fork_boundary` + `fork_session`（199 行） | `9a5c897b` |
| `kernel/session/state/event_store.py` | `remap_compact_markers`（48 行） | `9a5c897b` |
| `kernel/session/store.py` | `materialize_projection`（13 行） | `9a5c897b` |
| `interfaces/api/routers/chat.py` | `POST /chat/session/{id}/fork`（52 行） | `9a5c897b` |
| `interfaces/api/schemas/chat.py` | `ForkSessionRequest/Response`（22 行） | `9a5c897b` |
| `interfaces/cli/__init__.py` | `session fork` 注册与分发（11 行） | `9a5c897b` |
| `interfaces/cli/commands/session.py` | `cmd_session_fork`（54 行） | `9a5c897b` |
| `kernel/session/db.py` | migration v7 `fork_meta_json` + `_row_to_session` 透出 | `19607e4c` |
| `foundation/storage/platform_store.py` | `update_event_data` 写入原语（18 行） | `19607e4c` |

本任务自身的配套提交：

| commit | 内容 |
|---|---|
| `07593d14` | docs(research)：三方功能对比分析 + 本实施规划 |
| `14115f67` | feat(session)：WebUI 三消息动作 + fork 配置段 + `fork.created` SSE 三处接线 + 39 例新增测试 + GLOSSARY 词条 + README 数字同步 |

### 9.3 处置决策与理由

- **不改写他人 commit**：并行执行流仍在同分支工作，rebase 会重写他人提交
  （规约：Git First —— 不覆盖/回退他人改动），风险高于收益。
- **以 commit message + 本节 + CHANGELOG 三处交叉指明**：`14115f67` 的 message
  写明后端代码所在 commit；本节给出逐文件对照表；
  [CHANGELOG.md](../../CHANGELOG.md) 顶部条目给出用户视角的说明。
- **功能完整性未受影响**：全量回归在后端代码已进入仓库的状态下通过
  （后端 8317 / 前端 1607），无孤儿改动、无悬空引用。

### 9.4 遗留处置选项（需维护者裁决）

| 选项 | 代价 | 适用 |
|---|---|---|
| A. 保持现状（本次采用） | 后端实现混在清理批次 commit 里，历史可读性下降 | 并行执行流仍在工作 |
| B. 交互式 rebase 拆分后端部分 | 需并行执行流停止；重写他人 commit | 执行流结束后，由维护者执行 |
| C. 追加一个「说明性」commit 指向关系 | 不改历史，但增加噪声 | 已用 commit message + 文档替代 |

**建议**：待并行执行流结束后，由维护者决定是否执行 B；在此之前以本文档为准。

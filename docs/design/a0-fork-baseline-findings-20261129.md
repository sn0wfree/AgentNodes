# A0 取证记录：会话分叉基线（2026-11-29）

> **性质**：只读取证记录，**不构成代码变更授权**。基线 commit `07ca012b`（工作区另有并行 session 的未提交文件，已按 git first 避让）。
> **对应**：[能力补齐计划（复审版）](./agent-capability-gap-closure-plan-20261129.md) §2 F1–F8、§5 A0 步骤 1–3。
> **方法**：源码实读 + 隔离环境定向测试（临时 DB，`tmp_path`），全部只读/只测，未改产品代码。

## 1. A0 步骤 3：测试反馈循环（此前「超时」不可复现）

| 场景 | 命令 | 结果 |
|---|---|---|
| fork 契约测试单独跑 | `pytest tests/test_chat_fork_contract.py --timeout=60` | **7 passed / 5.86s** |
| 三个 fork 文件合跑 | `pytest tests/test_chat_fork_contract.py tests/test_session_fork_service.py tests/test_cli_session_fork.py --timeout=60` | **28 passed / 7.92s** |
| 后端全量并行 | `pytest tests -n 8 --dist loadgroup` | **8324 passed / 103.49s**（0 failed） |

**结论**：计划 §1.1 记录的「API 契约测试与其他后端测试合跑超过 120 秒仍未结束」**当前不可复现**——fork 相关测试单独与合跑均在 10 秒内完成，全量并行 103 秒完成（与我 2026-11-27 的全量基线 8289→8324 用例同量级）。

**不能据此断言**：当时的超时根因已被排除。可能原因（无证据，仅列可能性）：当时的**工作区状态**（并行 session 正在改 `chat.py` / `session.py`，可能造成导入期不一致）、当时的**用例集合**（8324 vs 当时的更少用例）、或当时的**机器内存**（本机曾出现 `PagesPersec>3000` 的换页风暴，导致 xdist worker 启动失败——`no tests ran` + 双重 "bringing up nodes"）。

**反馈循环已建立**：用 `tmp/probe/run_*.cmd` 脚本封装（避免 cmd.exe 把 `;` 拆进 pytest 参数——本轮实测踩到过），定向文件均带 `--timeout=60` 上限。

## 2. F1–F4 逐条核实（可直接观察的差异）

### F1 「从此分叉」边界语义 —— **已证实差异，且方向相反**

| 来源 | 证据 | 语义 |
|---|---|---|
| 原方案 | `session-fork-turn-navigation-plan-20261128.md:36` | 「**复制到该消息之前**」，S′ 打开即用 |
| 后端实现 | `kernel/session/service_fork.py:115-127` | `after` = 复制前缀**含**该消息**及其整个回合**（下一回合起点前；已是末回合则到 `last_seq`） |
| 前端实现 | `components/chat/MessageActions.tsx:124` | `forkFromHere` 传 `'after'` |

即：方案要「之前」，实现给「含本回合」。**这不是实现 bug，是方案与实现的语义分叉**，必须由用户裁决（见 §7 第一项）。

补充事实：`before` 与 `after` 在 `resolve_fork_boundary` 里都按 **event_log 事件序号**解析（`service.py:213-218` 注释明示 `messages.seq` 是投影局部计数、不可用于边界）。

### F2 动作覆盖 —— **已证实**

- 助手消息：`AssistantMessage` → `MessageActions` → 有「重试本回合」+「从此分叉」。
- 用户消息：`MessageBubble` → 编辑态才有「编辑并分叉」（`MessageBubble.tsx:150`），**没有独立的「从此分叉」**。
- 与计划 §2 F2 描述一致（用户消息入口是「编辑并分叉」，非同一能力）。

### F3 重试参数 —— **已证实（仅文本重发）**

`MessageActions.tsx:110-113` 的重试请求体只有 `{ session_id, content }`：

- 不携带原**模型**、**模式**、**思考档**；
- 不携带**附件**（图片）；
- 前置用户消息靠 `findPrecedingUserContent`（`MessageActions.tsx:36-53`）在**已加载**消息里按 `created_at` 排序回溯 —— 分页未载入的历史不在其中。

→ 「重试本回合」当前语义是**在新会话上重发同样文本**，不是完整回合重放。

### F4 草稿预填失败无可见反馈 —— **已证实**

`forkActions.ts:37-43` 的 `prefillDraft` 在 localStorage 抛错时 catch 后**静默 return**；调用方 `MessageBubble.tsx:105-108` 仍照常提示「已分叉」成功。→ 用户可能以为草稿已预填，实际新会话打开后为空。

## 3. F5–F8 风险项（源码可确认的部分）

### F6 忙碌检查存在竞态窗口 —— **已证实（代码结构层面）**

`interfaces/api/routers/chat.py`：

1. `:388` 查 `query_live_attempts` → 有 running/queued 则 409；
2. `:401` 才调用 `service.fork_session`。

两步之间**无锁、无事务、无二次校验**。`fork_session` 内部（`service_fork.py:203`）的 `event_bus.fork` 是锁内快照，但「会话是否在运行」这个判断与复制动作不原子。

### F7 源会话并非逐字节不变 —— **已证实**

`service_fork.py:257` 在**源会话**追加 `fork.created` 审计事件（含 `new_session_id` / `at_seq` / `copied_events`）。另 `service_fork.py:213-220` 在源 seq 空间有缺口时会对**新会话**做 compact marker 重映射（源会话不改写）。

→ 「源会话原有消息/事件不被改写」成立；「源会话逐字节不变」**不成立**（多了一条审计事件）。这是审计需求与「不变」表述的差异，需在用户可见契约中区分。

### F5 原子性 —— **部分证实（代码结构）**

`fork_session`（`service_fork.py:129-275`）的操作序列：查源会话行 → `event_bus.fork`（锁内快照）→ 可能的 marker 重映射 → **独立** `INSERT sessions` + commit → `materialize_projection` → **再次** `UPDATE message_count` + commit → 追加源会话审计事件。

**至少三次独立提交**，不在单一事务内。→ 中途失败可留下：新会话行已建但投影未物化、或投影已物化但 message_count 未回填、或新会话已建但审计事件未发。这与计划「原方案称编号和写入在同一事务」的描述不符。

### F8 验收口径 —— **已证实（测试性质）**

- `tests/test_chat_fork_contract.py`：真件 `SessionService` + 真 `EventStore` + 真 SQLite（`tmp_path` 隔离），走真 `create_app()` + `TestClient` → 属**真实 API 层**，但**不含真实模型回合**。
- 前端 fork 测试（`forkTurnNavigation.test.tsx`、`messageActionsFork.test.tsx`）：mock 掉 `api.post` / `forkAt` → 属**前端契约**层。

→ 缺的是「真实浏览器 → 真实后端 → 真实模型」的跨层验收。

## 4. 本轮新增事实（计划未列）

| 编号 | 事实 | 证据 |
|---|---|---|
| N1 | `resolve_fork_boundary` 对助手消息的 `before` 依赖 `attempt_id` 回溯回合起点；**legacy 会话（无 attempt_id）退化为「就近前一个 message_received」** | `service.py:244-261` |
| N2 | 对**首条**用户消息做 `before` 会抛 `ValueError("nothing to fork before the first user message")` → 路由映射 **400**（不是 404） | `service.py:267-268` |
| N3 | `before` 锚点是 `anchor.seq - 1`，即**不含**该用户消息本身（与契约测试 `copied_events == 1` 一致） | `service.py:266` |
| N4 | fork 标题编号 `分叉N` 由 `fork_meta_json LIKE '%"forked_from": "src"%'` **字符串匹配**计数得出——标题含特殊字符或同前缀 id 可能误计 | `service.py:323-327` |
| N5 | 前端 `retryTurn` 依赖 `openForkedSession` 成功后才 `send_async`；若打开失败则**不重发**（错误 toast「重试失败」） | `MessageActions.tsx:108-113` |
| N6 | 我 2026-11-29 新增的前端测试**锁定了当前 `after` 语义**（`messageActionsFork.test.tsx` 断言 `forkFromHere → fork('sess-1','a1','after')`）——若裁决改语义，该测试需同步更新 | `src/test/messageActionsFork.test.tsx` |

## 5. 待用户裁决（本轮证据支持，但不由我决定）

### 5.1 已裁决（2026-11-29）

| 事项 | 裁决 | 落地位置 |
|---|---|---|
| **「从此分叉」边界** | **助手消息 = `after`（含本回合）**；**用户消息 = `before`（回到该提问之前）** | `session-fork-turn-navigation-plan-20261128.md` §2 + GLOSSARY「回合导航」已同步；前端 `MessageActions.forkFromHere` 保持 `after`，新增 `MessageBubble.forkFromHere` 用 `before` |
| **用户消息独立「从此分叉」** | **需要**（与「编辑并分叉」并存：边界同为 `before`，但前者开空会话、后者预填草稿） | `MessageBubble.tsx` 新增独立按钮 + `forkConfig.labels.forkFromHere` |
| **重试参数语义** | **保持「仅文本重发」，并在文案明说** | `chat-ui-config.json` `fork.labels.retryTurn` = 「重试本回合（仅重发文本）」；`DEFAULT_FORK_CONFIG` 同步；`MessageActions.retryTurn` 注释补充边界 |
| **草稿保存失败反馈** | **直接修**：保存失败要有可见提示，且不得提示「已分叉」成功 | `prefillDraft` 改为返回 `boolean`；`MessageBubble.submitEditAsFork` 按结果提示 success / `draftSaveFailed` |
| **源会话「不变」表述** | **改为**「原有消息/事件不被改写，仅追加 `fork.created` 审计事件」 | 方案文档新增 §2.1；GLOSSARY「分叉」条目已改写 |
| **分叉原子性方案** | **后续单独讨论**（本批不动） | — |

### 5.2 裁决依据的实证案例

用真 `SessionService` + 隔离临时 DB 实跑（3 个回合，在第 2 个助手消息处分叉）：

```
源会话 S
  seq2 用户：第一个问题      seq3 助手：第一个回答
  seq4 用户：第二个问题      seq5 助手：第二个回答   ← 在这条点「从此分叉」
  seq6 用户：第三个问题      seq7 助手：第三个回答

after  → at_seq=5 copied=5：新会话含 seq1..5（含被点的整回合）
before → at_seq=3 copied=3：新会话含 seq1..3（不含被点的那条）
```

「从此分叉」= 「从这条开始」→ 含被点消息与整回合 → `after`；
「重试本回合」= 「回到本回合起点」→ `before`。两者语义互补，不重复。

### 5.3 仍未裁决

| 事项 | 说明 |
|---|---|
| 分叉原子性（单事务 vs 分步 + 可恢复状态） | 用户决定后续讨论；本批未动后端 |
| 隔离威胁模型 / Study·Run 定位 / MCP·worktree·Cloud | 属 A2/A4/A9/A11 批次前置，不在 A1 收口范围 |


## 6. 本轮未做（明确边界）

- 未改任何产品代码、测试或文档（除本记录）。
- 未启动/停止服务、未改用户数据、未删任何会话或事件。
- 未裁决 §7 的任何一项——只提供证据与影响面。
- 未做真实模型回合的跨层验收（F8 缺口），需在 A1 裁决后进行。

## 7. 建议的下一步（供讨论）

1. ~~先裁决 §5 前两项~~ **已裁决（§5.1）**，已在本批落地：
   - 助手消息「从此分叉」保持 `after`；用户消息新增独立「从此分叉」（`before`）；
   - 重试文案明说「仅重发文本」；
   - 草稿保存失败改为可见提示（`prefillDraft` 返回 bool）；
   - 源会话「不变」表述在方案文档 §2.1 与 GLOSSARY 改写。
2. ~~分叉原子性方案~~ **已落地（方案 B，2026-11-29）**，见 [fork-atomicity-plan-b-20261129.md](./fork-atomicity-plan-b-20261129.md)。
3. ~~真实跨层验收（F8）~~ **已完成（2026-11-29，见 §8）**。

## 8. F8 真实跨层验收结果（2026-11-29 · A1 收口）

对源会话 `748e50ba`（历史 429 错误会话，10 消息 / 326 事件）做真实
浏览器 → 真实后端 → 真实模型（MiniMax）的跨层验收：

### 8.1 API 联测（8/8 PASS）

| 断言 | 结果 |
|---|---|
| 助手消息 `after` 分叉：内容与源前缀逐字一致、id 与源零交集、message_count 一致 | PASS |
| 首条用户消息 `before`（N1 边界）：空会话 200 | PASS |
| 编辑并分叉服务端部分（`before` + 草稿预填前端侧） | PASS |
| 源会话消息/内容未被改写（10 msgs 前后一致） | PASS |
| 源仅追加 `fork.created` 审计（事件 +3 / fork 行 +3） | PASS |
| 分叉事件数据零源身份（DB 级 blob 扫描） | PASS |
| 源与分叉 fork_meta 均无 `stage` 残留（Plan B 成功点） | PASS |

### 8.2 前端真机（浏览器实测）

- 助手消息「从此分叉」→ 自动打开新会话、消息计数正确、零错误 toast；
- 用户消息「从此分叉」→ 4 条边界正确；
- 「编辑并分叉」→ 编辑态 [重发/编辑并分叉/取消] 三键，分叉后新会话
  composer 预填原文（F4 修复验收 ✓）；
- 「重试本回合（仅重发文本）」→ 分叉 + 自动重发 + 真实模型回合完成
  （额度耗尽期间 LLM 客户端内部退避约 3 分钟，额度恢复后成功返回，
  **无报错是正确结果而非掩盖**——live 429 会照常弹 toast，回放期门控
  仅作用于 `replay.done` 哨兵之前，fa896315 契约不变）。

### 8.3 验收揪出的两个新缺陷（已修复 + 回归测试）

| 编号 | 缺陷 | 修复 |
|---|---|---|
| **N7** | 失败回合的助手消息（如 429 中途失败）只有流式事件、无
`assistant_message` 边界事件 → 对它分叉 404。但它在投影里是一等消息行，
UI 照样提供分叉入口 | `resolve_fork_boundary` 回退：取全事件流中最后一个
携带该 `message_id` 的事件充当隐式助手边界（真机 85dfb024 复现 → 修复后
200） |
| **N8** | 真实会话 `message_received` **双发**（queued + processing 均带
attempt_id），助手消息 `before` 回溯用 `reversed` 扫描取到 processing 副本
当回合锚点 → `at_seq` 落在本回合用户消息之后 → 重试分叉把用户消息复制进去
（fork17 实测「收到」×2） | 锚点改为按 attempt_id 匹配后取 min seq（回合
真正起点）；legacy 回退同样取最近回合首次 emission。修复后 fork18
`at_seq=262`、用户消息恰好 1 条 |

另：F8 API 联测首轮即揪出 **P0**（分叉物化把源会话投影行改属到分叉名下，
真机源消息 10→6→2）——根因与修复见
[fork-atomicity-plan-b-20261129.md §6](./fork-atomicity-plan-b-20261129.md)。

### 8.4 遗留观察（不阻塞 M1）

- 会话 `S`（CLI 测试遗留）及其分叉行的 `updated_at` 为 0/4（修复脚本
  误写后已纠正为 created_at）；
- 429 取证：fork17 事件流中唯一 429 为**复制的历史事件**（源 11-24
  turn-2 失败，`attempt_id` 不在身份键内、原样保留），live 路径无 429；
- 历史僵尸 attempt（11-09/11-10 的 10 条 running/pending 行）为存量数据，
  与本批无关，待 A3（任务生命周期）统一处置。


# #6 分叉原子性方案讨论（2026-11-29）

> **性质**：讨论稿。列出事实、三个可选方案与建议，**未改任何代码**，等你选定后再实施。
> **前置取证**：[A0 取证记录](./a0-fork-baseline-findings-20261129.md) §3 F5/F6。

## 1. 当前实现的精确事实（本轮实读）

`fork_session`（`kernel/session/service.py:280-386`）的操作序列与事务边界：

| 步骤 | 操作 | 写入目标 | 事务 |
|---|---|---|---|
| ① | 查源会话行（owner/标题）+ 数分叉序号 | 读 `sessions` 表 | 只读 |
| ② | `EventStore.fork` → `PlatformStore.copy_prefix` | **event_log**（`INSERT ... SELECT` + commit） | 独立事务① |
| ③ | compact marker 重映射（仅源 seq 有缺口时） | event_log（逐条 UPDATE + commit） | 独立事务② |
| ④ | `INSERT INTO sessions`（新会话行 + fork_meta） | **session DB**（`_get_db`，独立连接）+ commit | 独立事务③ |
| ⑤ | `materialize_projection`（Projector 整会话 project + flush） | session DB 的 messages/message_parts | 幂等 UPSERT |
| ⑥ | `UPDATE message_count` | session DB + commit | 独立事务④ |
| ⑦ | 源会话 emit `fork.created` | event_log | 独立事务⑤ |

### 关键存储拓扑（决定方案可行性）

- **API/db_path 模式**（生产 web 路径，`container.py:97-138`）：`EventStore` 用
  `PlatformStore(db_path=...)` → **event_log 与 sessions/messages 在同一个
  SQLite 文件**（`platform_store.py:127,167`：`_single_path` = session db 路径）。
  但 **event_log 与 sessions 用的是两个不同的连接对象**（`PlatformStore` 的
  thread-local 连接 vs `kernel/session/db.py` 的 thread-local 连接），且
  `PlatformStore` 另有自己的全局锁（`platform_store.py:142`）。
- **per-session 模式**（`gateway.py:174`，事件按会话分文件）：event_log 在
  `sessions_dir/{sid}.sqlite`，sessions 表在中央库——**跨文件**，SQLite 无法
  跨库事务。

### 已确认的失败窗口（任一步崩溃后的残留形态）

| 崩溃点 | 残留状态 | 用户可见症状 |
|---|---|---|
| ②后 | event_log 有前缀副本，**无 sessions 行** | messages FK 指向不存在的 session；新会话不可见（孤儿事件） |
| ④后⑤前 | 会话行已建（列表可见），点开 **0 条消息** | 「分叉成功的空会话」 |
| ⑤后⑥前 | 消息已物化，`message_count` 过期 | 列表显示 0 条，点开有消息（轻） |
| ⑥后⑦前 | 全部完成，只缺审计事件 | 无症状（仅源会话时间线少一条 fork.created） |

并发侧（F6）：忙碌检查（`chat.py:388`）与 `fork_session` 之间无锁；`copy_prefix`
锁内快照只保证**事件快照**一致，不保证「检查后源会话又开始了新回合」时新会话
内容与用户点击时看到的一致（多复制或少复制一个回合尾部事件）。

## 2. 三个可选方案

### 方案 A：单事务包裹（强原子）

把 ②③④⑥⑦ 全部收进**一个事务**（API 模式下两套连接指向同一文件，理论可用
`BEGIN IMMEDIATE` 统一）。

- ✅ 崩溃即整体回滚，无任何中间态；并发下语义最强。
- ❌ **per-session 模式物理不可行**（event_log 与 sessions 跨文件，SQLite 无跨库
  事务）→ 必须为该模式另写降级路径，两套语义。
- ❌ 要打通 `PlatformStore` 的锁与 `kernel/session/db.py` 的连接：两套线程本地
  连接池 + 两把锁要合并或嵌套，动的是**存储层不变量**（不变量 7「写入者唯一 +
  锁内原子」的既有设计），影响面远超 fork 一个用例。
- ❌ `materialize_projection` 是 Python 层整会话重放 + flush，包不进 SQL 事务，
  只能留在事务外或改为事务后补偿。
- 工作量：大（估计动 platform_store + db.py + service 三层）；风险：中高（存储
  不变量）。

### 方案 B：保持分步 + 失败补偿/清理（建议）

不加事务，改为**两段式**：

1. **步骤重排**——先做「无副作用」的准备，再一次性提交不可回滚的写：
   - ④ 先建会话行，但加 `status='fork_pending'`（或复用 `archived` 位 +
     `fork_meta.stage`）标记；
   - ②③⑤⑥ 顺序执行；
   - 全部成功后把标记翻正 + ⑦ 审计事件。
2. **惰性清理**——fork 入口（和/或 `_list_sessions`）遇到
   `fork_pending` 且 `updated_at` 超过阈值的行：重跑 ⑤（物化是幂等的，docstring
   已写明「UPSERT + 全量对账，重复调用结果一致」），成功即翻正；event_log 有
   前缀但 sessions 行缺失的孤儿，按 `fork_meta` 反查删除或补建。
3. **忙碌检查收窄竞态**——把 `query_live_attempts` 检查挪进 `fork_session`
   内部、紧贴 ② 之前，并在 `copy_prefix` 的锁内对源会话做最后一次
   `last_seq` 对齐校验（窗口从「HTTP 两步」缩到「锁内一步」）。

- ✅ 不动存储层不变量；幂等物化天然支持重试；per-session 模式同样适用。
- ✅ 现有失败窗口每一格都有明确恢复动作；不会出现「删了用户数据」类风险
  （计划 §7 红线）。
- ❌ 仍有极小窗口（进程在「翻正标记」前死）→ 残留 `fork_pending` 行，靠惰性
  清理兜底，**不是**严格单事务。
- 工作量：中（主要在 service 层 + 一个清理函数 + 测试）；风险：低。

### 方案 C：只补并发校验，不做残留清理（最小）

只做 B 的第 3 点（检查进 service + 锁内复核），接受既有失败窗口，把「孤儿会话
/ 空会话」作为已知限制写进文档。

- ✅ 最小改动（~20 行）。
- ❌ 崩溃残留依旧，用户可能看到「分叉成功的空会话」。
- 工作量：小；风险：极低。

## 3. 建议

**方案 B**。理由：

1. 计划红线明确「不预设删除残留即安全」「不自动清理用户数据」——B 的惰性清理
   只针对 `fork_pending` 标记行（系统自产状态），不触碰用户真实会话；
2. `materialize_projection` 幂等（store.py:213 已注明）是现成的重试基石，B 几乎
   是顺着既有设计走；
3. A 方案要合并两套连接/锁，违反「surgical changes」且 per-session 模式下根本
   不可行；C 留下的「空会话」症状恰是 A0 取证 F5 最担心的一种。

B 的实施切分（若你选它）：

| 子批 | 内容 | 验证 |
|---|---|---|
| B1 | `fork_session` 内收拢忙碌检查 + 锁内 last_seq 复核 | 并发注入测试（检查后启动新回合 → fork 仍一致/明确失败） |
| B2 | `fork_pending` 两段式 + 成功翻正 | 故障注入：每一步后杀进程 → 重跑 fork 能自愈 |
| B3 | 惰性清理（入口 + 列表） | 孤儿/空会话残留 → 下次操作自动修复，用户数据零删除 |

## 4. 待你确认

1. 选 A / B / C（建议 B）。
2. 若选 B：B1/B2/B3 是否一次做完，还是先 B1+B2（清理可以后补）。
3. `fork_pending` 状态放哪：`sessions` 表新列 vs 复用 `fork_meta_json` 里的
   `stage` 字段（建议后者——不新增列、migration v7 已有该 JSON 字段）。

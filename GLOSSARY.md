# AgentNodes 领域词汇表

> 架构评审与深化讨论的统一命名。新增概念或澄清模糊术语时**当场更新本文件**。
> 架构术语（module / interface / implementation / depth / seam / adapter /
> leverage / locality）见 codebase-design skill，不在本表重复。

## 执行与隔离

### IsolatedToolExecutor

一次隔离工具调用的执行器（L3 深模块）。单一 interface 接收一个工具调用请求，
内部完成：隔离决策（生产开关 / 平台 / 能力 / 准入 / allowlist）→ 剩余 deadline
预算 → 父进程规则闸 → 在隔离 worker 内执行 → E5 实际状态记录与终态重注入 →
结构化结果返回。调用方只看到一次调用与结果，不感知内部编排。

- **不是** `IsolationWorker`（那是进程载体 / adapter，负责 spawn/kill/确认）。
- **不是** `should_isolate`（那是 executor 内部的一个决策步骤，Q10 后不再是独立公开接口）。
- 名字来源：2026-11-20 架构深化复审候选 1+2 的 grilling 决策 Q6。

### IsolationResult / IsolatedOutcome

- `IsolationResult`：隔离 seam（worker 通道）的**传输结果**，字段含 status /
  actual_state / call_id / discarded_rows 等。
- `IsolatedOutcome`：IsolatedToolExecutor 的**结果语义**，含派生的
  `result_rejected`（执行器据此禁止重试）。二者分层不同，不做 alias。

### IsolationAdmission

工具"超时能力声明 → 有效能力"的判定点（L3 深模块）。单一公开面
`check_isolation_admission`（能否声明 isolatable）与 `effective_capability`
（读声明 + 非法值回落 + 准入回落后的实际有效能力）。四级能力常量
（`TIMEOUT_CAPABILITY_*`）是本模块的公共词汇，由 core.py re-export 给
loop 消费者，保持 import 面稳定。

- 不是 `IsolatedToolExecutor`（那是执行器，这里是准入判定）。
- 名字来源：2026-11-20 第二轮复审候选 1+2 的 grilling 决策 Q7。

## 会话与分叉

### 分叉（Fork）

从会话 S 复制事件前缀 `[0, at_seq]` 到**新会话 S′** 的操作。S′ 拥有独立
seq 空间（1..N 重新编号）、独立标题（`原标题 · 分叉N`）、血缘元数据
（`fork_meta_json`：forked_from / forked_at_seq / boundary_message_id）。
S 的**原有消息与事件不被改写**——唯一写入是源会话末尾追加的一条
`fork.created` 审计事件（因此**不是**"逐字节不变"）。运行态（attempts、
队列、SSE 订阅）不复制。分叉点即隐式检查点，没有独立的 checkpoint 存储。
compact marker 随前缀复制时 `compacted_until_seq` 必须做仿射重映射
（前缀复制保序，`new = old − offset`）。

- **不是** 同会话分支（Phase D：branch-aware 投影 + `messages.branch_id` +
  `sessions.active_branch`，schema v6 已备、读侧未接，需独立设计评审）。
- **不是** worktree 分叉（AgentNodes 无 worktree 体系）。
- 内核实现：`EventStore.fork()`（`kernel/session/state/event_store.py`）。

### 回合导航（Turn Navigation）

消息级动作的统称，本期全部经分叉实现：

- **重试本回合**（助手消息）：分叉到该回合的用户消息之前，S′ 内自动发送
  原内容（auto_send）。**仅文本重发**——不复制原模型/模式/附件/思考档。
- **编辑并分叉**（用户消息）：分叉到该消息之前，S′ 内预填草稿不自动发送；
  草稿保存失败须可见提示。
- **从此分叉**（助手消息）：分叉到该消息**及其整个回合结束**，S′ 打开即用。
- **从此分叉**（用户消息）：分叉到该用户消息**之前**，S′ 打开即用。

现有"重新生成 / 编辑重发"是**追加式**（新消息追加在尾部），不是回合导航。

- **不是** 追加式重发（不复制前缀、不建新会话）。
- **不是** 分支间切换（Phase D）。
- 名字来源：2026-11-28 会话分叉实施规划（对照 ZCode checkpoint/TurnNavigator
  与 Codex fork）。


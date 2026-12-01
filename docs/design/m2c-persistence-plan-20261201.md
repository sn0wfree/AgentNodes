# M2-C 审批完整持久化实施方案（2026-12-01）

> **性质**：实施方案（doc first，待批准）。D3=a 完整版（用户裁决）。
> **取证**：迁移机制（`kernel/session/db.py:254-298`，version<8 标准
> 路径）；审批 history（内存 list）**全仓零消费**（白记着）；respond
> 端点（permission.py:31-79）无历史查询 API。

## 0. 「跨重启恢复审批」的诚实技术边界（必读）

D3=a 的期望是「pending/历史落 SQLite，支持跨重启恢复审批」。**技术现实**：
审批 future 活在进程内事件循环，**执行上下文无法跨进程存活**——重启后
run 已死（attempts 已被 M2-A 收敛为 failed）。「恢复」的诚实语义只能是：

| 交付 | 含义 | 状态 |
|---|---|---|
| **审批全历史落 DB** | 每次 ASK（pending→终态）一行：谁、何时、批/拒/超时/取消、原因 | 本批实现 |
| **pending 跨重启可见且诚实** | 遗留 pending 不消失——启动 sweep 标 `interrupted`（与 M2-A attempts 收敛同型） | 本批实现 |
| **历史可查询 API** | `GET /permission/history?session_id=` 供 UI/审计 | 本批实现 |
| **SSE 审批帧重放** | 事件溯源天然已有（permission_request/result 落 event_log） | 已有 |
| **恢复执行**（重启后用户批 → 工具续跑） | 需要 durable execution 引擎（业界 Temporal/LangGraph checkpointer 路线，L 级另立项）；且审批语义上「批的是当时上下文」，盲目重放不安全 | **另立项，本批不做** |

本批交付的是「完整落 DB + 诚实恢复语义」；执行级恢复单独立项。

## 1. 设计

### 1.1 迁移 v8：`permission_requests` 表

```sql
CREATE TABLE IF NOT EXISTS permission_requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tool_call_id TEXT NOT NULL UNIQUE,
    session_id TEXT NOT NULL,
    tool_name TEXT NOT NULL,
    target TEXT,
    pattern TEXT,
    args_json TEXT,              -- _safe_args 脱敏后
    status TEXT NOT NULL,        -- pending | resolved | interrupted
    action TEXT,                 -- allow | deny（resolved 时）
    reason TEXT,
    permanent INTEGER,           -- 0/1
    source TEXT,                 -- user | timeout | cancelled
    created_at TEXT,
    resolved_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_perm_req_session
    ON permission_requests(session_id, created_at);
```

迁移加在 `_run_schema_migrations` 的 `if version < 8:` 块（标准路径）。

### 1.2 kernel 侧：可选 persister 端口（与 on_request/on_result 同型）

`PermissionGateway` 增 `persister: PermissionPersister | None`（Protocol，
kernel/permission 内定义）：

```python
class PermissionPersister(Protocol):
    def on_created(self, entry: dict) -> None: ...      # ASK 挂起时 INSERT
    def on_resolved(self, tool_call_id: str, *, action: str,
                    reason: str, permanent: bool, source: str) -> None: ...
    def recover_pending(self) -> int: ...               # pending → interrupted
```

- 触发点：`request()` 创建 pending → `on_created`；
  `await_request` 收尾（唯一终态出口，M2-B 教训）→ `on_resolved`
  （source 判定：respond→user、超时→timeout、cancel 收敛→cancelled）；
- **全部 best-effort**（异常吞掉记 warning——持久化失败不能打断审批流程）；
- gateway 不感知 DB 实现（composition 注入），测试可传 fake。

### 1.3 composition 侧实现：SQLite persister（自管短连接）

`interfaces/api/composition.py` 提供 `_SqlitePermissionPersister`
（实现三方法）；连接策略沿用 M2-A 教训——**每次调用自管短连接、用完即关**
（gateway 跑在 consumer daemon 线程，thread-local 长连接会跨线程撞锁）。

### 1.4 启动 sweep：遗留 pending → interrupted

app lifespan（与 attempts 收敛并排）调 `persister.recover_pending()`：
`UPDATE permission_requests SET status='interrupted', resolved_at=...
WHERE status='pending'`。日志记行数。

### 1.5 API：`GET /api/chat/permission/history`

- 参数：`session_id`（必填）、`limit`（默认 50）、`status`（可选过滤）；
- 归属校验：`enforce_session_owned`（与 respond 同款）；
- 返回该会话审批史（时间倒序）。

## 2. 测试计划

| 类别 | 用例 |
|---|---|
| 迁移 | v8 建表 + 索引；旧库（v7）升级后表存在；新库直建 |
| persister | request 挂起 → pending 行；respond → resolved/allow/user；超时 → resolved/deny/timeout；cancel → resolved/deny/cancelled；args 脱敏 |
| sweep | 遗留 pending → interrupted；resolved 不动 |
| API | history 归属校验（他人 403/404）、limit、status 过滤 |
| 降级 | persister 缺省 None（CLI/测试）零影响；persister 抛异常审批照常 |
| 既有 | gateway 28 项 + M2-B 13 例零破坏 |

## 3. 真机验证

1. ask 挂起 → DB pending 行 + `/history` 可见；
2. respond → 行变 resolved/allow/user；
3. cancel → resolved/deny/cancelled；
4. 模拟重启（重跑 create_app lifespan）→ 遗留 pending → interrupted；
5. `/history` 全程可查。

## 4. 不做（裁决边界）

- **执行级恢复**（durable execution）另立项；
- 前端对话框撤除/审批历史 UI 接线（另批，本批保证事件 + API 可达）；
- `permissions.yaml` 规则文件不动（那是规则，不是审批事件）；
- legacy 路径不动（D2=b 清理批）。

## 5. 验证与提交

定向测试 → 串行全量 → batch_gate → 架构数字同步 →
路径限定中文 commit、不 push。

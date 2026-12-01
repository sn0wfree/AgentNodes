# M2-B 取消语义实施方案（2026-12-01）

> **性质**：实施方案（doc first，待批准）。
> **范围**（D5 裁决批次表）：取消传播到审批等待 + `_pending` 清理 +
> 审批 future×consumer 线程真机验证。排队消息逐条取消为 P2（业界属 CLI
> 交互层特性，本批不做）。
> **取证**（基线 m2-baseline-findings §2.3 + 本轮实读）：
> - `gateway.cancel_session`（gateway.py:362-382）只 pause mailbox + 置
>   cancel_scope（节点边界才检查），**不触碰审批等待**；
> - 审批等待 = `await gateway.request(...)` → `asyncio.wait_for(future, 300s)`
>   （approvals.py:169-179），run 被取消后 future 仍挂着：用户迟到 respond
>   仍 set 成功但无效果，`_pending` 条目滞留至超时；
> - `PERMISSION_RESULT` 事件**已注册、全仓零 emit**（event_v2.py:116）——
>   前端收不到审批结果，无法可靠撤对话框。

## 1. 设计（三步，全在既有形态内）

### 1.1 `PermissionGateway.cancel_pending(session_id, reason) -> int`

遍历 `_pending`，对 `owner_session_id` 匹配的条目：
`future.set_result(PermissionResponse(DENY, permanent=False, reason=...))`
并 pop——`await_request` 立即返回 DENY，工具抛 `PermissionDeniedError`
（既有失败路径），run 在节点边界干净收尾。返回清理条数。幂等（无匹配
返回 0）；单事件循环内无锁竞争。

### 1.2 `on_result` hook + `PERMISSION_RESULT` 补全 emit

- `PermissionGateway` 增可选 `on_result: ResultHook`（与 `on_request` 同形：
  `(tool_call_id, action: str, reason: str, owner_session_id: str)`）；
- 三个终态点触发：**respond()** 成功 set 时、**超时**自动 DENY 时、
  **cancel_pending** 清理时；
- composition.py 注入：`_push_event(owner_session_id, PERMISSION_RESULT,
  {tool_call_id, action, reason})`——前端据此撤对话框（前端消费属可选
  接线，本批只保证事件可达；`sse.ts`/`chat.ts` 接线另批）。

### 1.3 L1 `/cancel` 端点接线

`chat.py` cancel 端点（:324-353）在 `gateway.cancel_session` 之前调
`get_permission_gateway(request).cancel_pending(session_id)`——L1 组合两个
kernel 服务，层向合规（kernel 不互相 import）。interrupt 路径
（`on_interrupt` 钩子，输入框 STEER 语义）不动。

## 2. 真机验证（审批 × consumer 线程桥接——基线「未验证」项）

### 2.1 实施修订（真机验证揪出两个真实缺陷）

1. **跨 loop set_result 不唤醒等待者**（基线「未验证」项落地为缺陷）：
   审批 future 活在**工具执行所在的 event loop**（gateway consumer
   daemon 线程），而 `/cancel` 端点与前端 `respond` 跑在 **uvicorn 主
   loop**——直接 `future.set_result()` 跨 loop 不会唤醒等待者（await 挂到
   300s 超时）。**修复**：`_resolve_future_threadsafe()` 按 loop 归属分派
   （同 loop 直接 set，跨 loop 走 `call_soon_threadsafe`，loop 已关闭时
   降级直接 set）。`respond()` 同样受益（此前也有此缺陷）。
2. **终态通知重复 emit**：cancel_pending 直接 emit + await_request 出口
   emit → 每次取消前端收到**两条** `permission_result`（真机实测 seq
   2+5）。**修复**：终态通知的**唯一出口**是 `await_request` 收尾（它拿到
   权威 response），`cancel_pending` 只负责 resolve future。

### 2.2 验证步骤

1. 配一个 ask 规则（或用默认 preset 对写工具 ask），发一条触发审批的消息；
2. 观察 SSE `permission_request` 帧 → 对话框出现；
3. 在对话框挂起时 **POST /cancel** → 预期：`permission_result{deny,
   cancelled}` 帧、对话框可撤、run 收尾无 300s 挂起、`_pending` 清空；
4. 再发一条，正常 respond → 预期：`permission_result{allow/deny}` 帧、
   工具继续/拒绝、无跨线程死锁（consumer daemon 线程 × 主 loop 桥接）。

## 3. 测试计划

| 类别 | 用例 |
|---|---|
| cancel_pending | owner 匹配的 future 收到 DENY(reason=cancelled) 且被 pop；不匹配的 owner 不动；无 pending 返回 0（幂等） |
| on_result | respond 成功 → hook 收 (id, action, reason)；超时 → hook 收 (id, deny, timeout)；cancel_pending → hook 收 (id, deny, cancelled) |
| /cancel 接线 | 端点触发后 pending 清空（TestClient + monkeypatch gateway） |
| 既有契约 | 28 项 permission/审批既有测试零破坏；`await_request` 正常路径行为不变 |

## 4. 验证与提交

定向测试 → 串行全量（-n8 在本机有 worker 死锁前科，用串行）→
batch_gate → 架构数字同步 → 路径限定中文 commit、不 push。
失败回滚：单 commit 可 revert。

## 5. 不做（裁决边界）

- 排队消息逐条取消（P2，CLI 特性）；
- 审批持久化（M2-C 单独批：pending/历史落 SQLite）；
- 前端 `permission_result` 消费接线（另批，本批保证事件可达）；
- legacy `send_message` 路径的取消（D2=b 将删）。

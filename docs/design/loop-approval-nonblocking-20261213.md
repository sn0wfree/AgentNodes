# 审批等待不再阻塞事件循环（阶段 2 · P0 欠账 S3）

> 2026-12-13 · 分支 `feat/auto-20261213-3657c0d9`
> 上游记录：`docs/design/agent-loop-intrusion-map-20261203.md` §S3
> （"no-progress 审批（同步阻塞在事件循环线程）"，外移方向 = pause/resume 原语）

## 1. 问题

`kernel/agent/loop/progress.py::_check_no_progress` 的审批闸用
`threading.Event.wait(timeout=approval_timeout)` **同步阻塞调用线程**：

```python
approved = self._approval_event.wait(timeout=self._approval_timeout)
```

`approval_timeout` 默认 **1800 秒**（`loop/spec.py::LoopBudget`）。该等待
发生在**统一引擎的事件循环线程内**——调用链：

```
LoopEngine.run_stream
  └─ _run_gate("after_act")            ← 引擎闸位（async）
      └─ NoProgressDecider.handle       ← policy/deciders.py
          └─ policy/modes.py::_make_approval_gate 闭包
              └─ loop._check_no_progress           ← 同步阻塞点
```

后果：API 进程里一旦触发 no-progress 审批，**同进程其它请求全部停摆**
最长 30 分钟（聊天、其它 session 的 loop、审批接口自身都在同一事件循环上）。

## 2. 目标与不变量

| # | 目标 | 验收方式 |
|---|------|---------|
| G1 | 审批等待期间不阻塞事件循环 | 同 loop 并发跑一个心跳协程，等待期间心跳必须继续推进 |
| G2 | 超时语义不变：默认仍是 1800s | `approval_timeout` 默认值不动；超时仍按 `approval_on_timeout` 收尾 |
| G3 | 发信号侧并发安全，不丢信号 | 「决策早到」与「决策晚到」两种时序都有确定性测试 |
| G4 | 审批结果契约 /「失败即停」契约不变 | `user_rejected` / `approval_timeout_rejected` 口径与事件序列不变 |
| G5 | 事件序列不变 | `tests/test_no_progress_event_sequence.py` 保持绿 |

## 3. 方案

### 3.1 等待侧：`threading.Event.wait` → asyncio 原语

`_check_no_progress` 改为 `async def`，审批等待拆成 `_await_approval()`：

- 等待器是**每次调用新建**的 `asyncio.Event`（不跨事件循环复用——避免
  `Event` 绑定到已关闭 loop 的问题）；
- 超时用 `asyncio.wait_for(..., timeout=self._approval_timeout)`，**超时值
  不变**（默认 1800s）；
- 返回 `True` = 收到决策，`False` = 超时 → 调用方按
  `approval_on_timeout` 收尾，逻辑与原实现逐字一致。

### 3.2 发信号侧：`approve_loop` 跨线程唤醒

`approve_loop(decision)` 由 `POST /api/study/{id}/agents/approve`
转发而来，可能在 **HTTP 请求线程**里调用，而等待方在**事件循环线程**。
故：

```python
self._approval_response = decision          # 决策本体（线程无关）
loop.call_soon_threadsafe(waiter.set)       # 唤醒信号投递回事件循环
```

### 3.3 防丢信号：三步序 + 互斥锁

沿用既有「clear → 查 response → wait」三步序的**语义**（提前到达的决策
不能被丢弃），把它落到「注册等待器 → 查 response → wait」：

| 时序 | 谁先拿 `_approval_lock` | 结果 |
|------|--------------------------|------|
| 决策**早**到 | 投递方先写 `_approval_response` | 等待方注册后读到 → 直接消费，不等待 |
| 决策**晚**到 | 等待方先注册等待器 | 投递方读到等待器 → 投递唤醒信号 |

注册与投递共用一把 `threading.Lock` ⇒ 两种时序都不会出现
「决策已置但没人等」的空洞。原实现的 `threading.Event` 是**持久**标志，
每轮闸要 `clear()` 复位；新实现每次新建等待器，天然无残留。

### 3.4 调用链的 async 化（最小面）

- `policy/modes.py::_make_approval_gate` 的闭包 `_gate` 改 `async def`，
  用 `maybe_await` 兼容同步闸（duck-typed loop）。
- `policy/deciders.py::NoProgressDecider`：`handle` 允许返回 awaitable
  ——引擎 `_run_gate_once` 本来就支持双栖（`r = decider.handle(...)；
  if not isinstance(r, StepResult): r = await r`）。**无闸时仍同步返回
  `StepResult`**（既有调用方与测试形状不变）。

## 4. 为什么不走 pause/resume 原语

`docs/design/agent-loop-intrusion-map-20261203.md` §S3 记的方向是
pause/resume 原语。但引擎的挂起语义是「恢复后**重跑该闸位**」——
而审批闸的重跑会二次触发 `agent_approval_requested` 事件与
`circuit_breaker.record_no_progress()`（熔断计数翻倍），与 G4/G5 冲突。
本轮选择「原地 async 等待」，事件序列零漂移；pause/resume 留作循环级
HITL 的通用机制另批处理。

## 5. 改动清单

| 文件 | 改动 |
|------|------|
| `kernel/agent/loop/progress.py` | `_check_no_progress` → async；新增 `_await_approval` / `_release_waiter`；`approve_loop` 改跨线程唤醒；删除 `_approval_event` |
| `kernel/agent/loop/core.py` | 审批等待态字段：`_approval_lock` / `_approval_waiter` / `_approval_loop`（替 `threading.Event`） |
| `kernel/agent/policy/modes.py` | 审批闸闭包 → async |
| `kernel/agent/policy/deciders.py` | `NoProgressDecider.handle` 支持 awaitable 闸 |
| `tests/test_loop_approval_nonblocking.py` | 新增：等待期不阻塞 / 超时收尾 / 发信号侧并发安全 |

## 6. 边界

- **不碰** `kernel/evolution/` 与提案入口（另一条并行任务）。
- **不碰** 主目录 `D:\Github\AgentNodes`（有他人 71 条在途改动）。
- **不改** `approval_timeout` 默认值（1800s）、`approval_on_timeout` 语义、
  `approve_loop(decision)` 外部契约。

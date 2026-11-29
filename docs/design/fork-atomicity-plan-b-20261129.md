# #6 分叉原子性：方案 B 实施方案（2026-11-29）

> **性质**：实施方案（doc first）。用户已裁决采用方案 B（两段式 + 惰性清理）。
> **讨论依据**：[fork-atomicity-discussion-20261129.md](./fork-atomicity-discussion-20261129.md)。
> **两个子决策**（有明确技术依据，随本方案一并定，实施中如有意外回报）：
> 1. `fork_pending` 存 `fork_meta_json.stage` 字段（migration v7 已有该 JSON 列，**不新增列**）；
> 2. B1→B2→B3 一次做完（B3 惰性清理依赖 B2 的标记语义，拆开会有无守卫的中间态）。

## 1. 现状（实读确认，讨论稿 §1 的浓缩）

`fork_session`（`kernel/session/service.py:280-386`）7 步、≥5 次独立 commit：

```
①读源会话行 → ②copy_prefix(事件,独立事务) → ③compact重映射(逐条)
→ ④INSERT会话行 → ⑤物化投影(幂等) → ⑥回填message_count → ⑦源会话emit审计
```

忙碌检查（`chat.py:388`）在 service 之外、与 ② 之间无锁。

## 2. 设计

### 2.1 fork_meta stage 状态机

```
fork_meta_json.stage:
  (缺省)   = 完成态（兼容既有 fork_meta_json——migration v7 既有数据无 stage 字段）
  "pending" = 会话行已建、投影未物化/计数未回填/审计未发
```

- 会话行创建（④）时写入 `"stage": "pending"`；
- 全部成功后（⑥ 后）回写 `stage` 移除（`UPDATE sessions SET fork_meta_json = json_remove(...)` 或直接重写 JSON 不含 stage）；
- 读侧兼容：`_row_to_session` 已容错解析 JSON，无 stage 的旧数据零影响。

### 2.2 B1 · 忙碌检查收拢 + 锁内复核

- **实施修订**：忙碌检查以 **callable 注入**（`busy_check: Callable[[], None]`），
  不传 gateway 对象——初稿设想 service 收 `gateway` 并内部 import apps 的
  `query_live_attempts`，实读发现那是 **L3→L2 上行违规**（被
  `test_layer_matrix.py` 拦下）。改为 L1（router）构造闭包：
  `busy_check = lambda: query_live_attempts(...) 抛 RuntimeError`，kernel 只调
  callable，层向由调用方保证。
- `busy_check=None`（缺省）= 不检查，CLI 与既有测试路径行为不变；
- `fork_session` 内在边界解析之后、`EventStore.fork` 之前调用；
- router 把 `_get_gateway()` / service.store 组装进闭包并删除原自查点。

> 原「锁内 last_seq 复核」简化说明：`copy_prefix` 的
> `INSERT..SELECT WHERE seq <= at_seq` 本身就只复制 ≤at_seq 的事件，锁内复核
> 的增量价值仅在「提示用户快照过期」，与 B1 的忙碌窗口收益重叠，为控制改动
> 面本批不实现（若后续需要可独立加）。

### 2.3 B2 · 两段式

`fork_session` 改为：

```
① 读源会话行
   [B1] gateway 忙碌检查（若传入 gateway）
② EventStore.fork（锁内快照）
③ compact 重映射
④ INSERT 会话行（fork_meta 含 "stage":"pending"）     ← 仍独立事务
⑤ materialize_projection（幂等）
⑥ 回填 message_count + 移除 stage（同一事务：UPDATE fork_meta_json 与 message_count 一条 SQL）  ← 成功点
⑦ 源会话 emit fork.created
```

成功点之后 ⑦ 若失败：新会话已完整可用，仅缺审计事件（既有行为，不额外处理）。

### 2.4 B3 · 惰性清理

`SessionService` 新增方法 `recover_stale_forks(max_age_s: float = 600)`：

1. 扫 `sessions WHERE fork_meta_json LIKE '%"stage": "pending"%'` 且 `updated_at` 距今 > max_age_s；
2. 对每个：若 event_log 有该 sid 前缀 → 重跑 ⑤（幂等）+ ⑥（回填 + 移除 stage）；
   若 event_log 无该 sid（④ 前崩溃的孤儿）→ 删除该 sessions 行（**仅删 `stage=pending` 的系统行**，绝不触碰正常会话）；
3. 调用点：`fork_session` 入口先调一次（每次分叉前顺手自愈）；不挂后台任务、不改启动流程。

### 2.5 错误映射（router，不变）

`ValueError`→400、`LookupError`→404、`RuntimeError`→409；新增：锁内复核失败也是 `ValueError`（→400，消息明示「源会话已前进」）——比 409 更准确，因为它不是「忙」而是「快照过期」。

## 3. 测试计划

| 类别 | 用例 |
|---|---|
| B1 | 检查收拢后 router 不再自查（mock 断言）；gateway 传 running → 409；锁内复核：copy 前注入 emit 使 last_seq > at_seq → ValueError 消息含「已前进」 |
| B2 | happy path 后 fork_meta_json **无** stage；④ 后抛异常（patch materialize 抛错）→ 行留在 pending；对 pending 行重跑 `recover_stale_forks` → 物化补齐 + stage 移除 |
| B3 | event_log 无副本的孤儿 pending 行 → 被删；正常会话（无 stage）绝不被触碰；max_age_s 未到的行不动 |
| 兼容 | migration v7 旧数据（无 stage 字段）读写不受影响；既有 fork 契约测试（28 项）全绿 |

## 4. 验证与提交

- 每子批：定向测试 → 全量 `pytest -n 8`（内存降档路径）→ `batch_gate`；
- 架构图同步（service/store 行数会变）；
- 路径限定中文 commit、不 push；
- 失败回滚：每子批独立 commit 可单独 revert。

## 5. 不做

- 不合并 `PlatformStore` 与 `kernel/session/db.py` 两套连接/锁（存储层不变量）；
- 不加后台定时任务（惰性清理只在 fork 入口触发）；
- 不删任何非 `stage=pending` 的数据。

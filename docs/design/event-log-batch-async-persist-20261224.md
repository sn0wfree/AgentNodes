# 事件日志批量异步持久化（2026-12-24）

> 性质：实施设计（性能 P0，承接 hotspot-module-splits-20261224 后的结构评估报告 §1.1）。

## 1. 现状实测

- 写路径：`EventStore.emit()` → `_create_and_persist()`（先 `_next_seq` 读一次 `PlatformStore.latest_seq`）
  → `_persist()` → `PlatformStore.append_event_row()`（`_lock` + `write_transaction`（BEGIN IMMEDIATE→commit）
  + `_append_event_row_locked` 内再 `SELECT COALESCE(MAX(seq),0)` + INSERT）。
- 上游：`kernel/session/loop_events.py:69` `_LoopEventForwarder.__call__` 把所有事件（含 `text_delta` / `thinking_delta`）
  无过滤转发给 `event_bus.emit`；流式回答每个 token 一次同步 SQLite 事务，且在 asyncio 事件循环任务线程里执行。
- 微基准（本机，300 次 `emit('sess-bench', 'text_delta', {...})`）：**855.8 ms ≈ 2.85 ms/事件（~350 事件/秒）**；
  100 次 20 KB `tool_result` ≈ 3.1–3.4 ms/事件。有无 SSE sink 差异可忽略（瓶颈在写库）。
- 现有契约：`emit` 同步落库后才 dispatch（cache → SSE → live → fanout → projector）；
  读接口（`replay` / `count` / `last_seq` / `fork` / `emit_limited`）直接查库；
  `emit_limited` 要求跨进程原子限额；`Projector` 只在 FLUSH_ON 边界事件后用独立连接读 `event_log` 增量投影。

## 2. 方案取舍

| 方案 | 结论 |
|---|---|
| A. 仅把 `PlatformStore._lock` 改 per-session / 合并 MAX 查询 | 不做主方案：仍逐事件 commit、仍同步阻塞调用线程 |
| B. 进程外队列 / 消息中间件 | 不做：新增依赖与运维面，超出当前体量 |
| **C. EventStore 内后台写线程 + 批量事务 + 写屏障** | 采纳 |
| D. delta 不入事件日志、只在边界合成 | 本批不做：改变事实源与回放语义，需单独评审 |

### 2.1 设计（方案 C）

- `_pending: list[(event, row, enqueue_ts)]` + `threading.Condition` + 单个 daemon 写线程；
  触发批量提交条件：攒满 `persist_batch_size`（默认 256）或首条入队超过 `persist_flush_interval_s`（默认 0.02s）。
- `emit` 流程改为：注入 trace → 组装 EventV2（**在 `_seq_lock` 内完成 seq 预览分配 + 入队**，保证队列顺序 = seq 顺序）
  → 立即 dispatch（cache / SSE / live / fanout）→ `_flush_projector`（仅当 sink 关心该事件类型时先 `flush(session_id)` 再投影）。
- seq 预览：`_seq_preview[(aggregate_id, branch_id)]` 首次从 DB `latest_seq_branch` 播种，后续内存递增；
  真实 seq 仍由 DB 在批量事务内分配（`PlatformStore.append_event_rows`，批内按 (aggregate, branch) 缓存 MAX 避免逐行查询）。
  单写者（正常）预览 == 落库值；跨进程并发写同一分支时以库为准回写 `event.seq`（沿用原「预览可能偏大」口径）。
- `PlatformStore.append_event_rows(rows)`：按 `aggregate_id` 分组，每组一个 `write_transaction`（一次 commit）；
  `_append_event_row_locked` 增加可选 `seq_cache`（同批同分支只查一次 MAX）。
- **写屏障**（同步 `flush(session_id=None)`，阻塞到队列清空且已提交）：
  `replay`（`_replay` 入口）、`last_seq`、`count`、`fork`、`remap_*`、`emit_limited`（入口）、
  `_flush_projector`（sink 感兴趣时）、`close()`（先 flush 再停线程/关连接）。
- `emit_limited` 保持同步原子路径（跨进程限额/前置事件/异常回滚语义不动）；入口先 flush 待写事件，成功后同步 bump seq 预览。
- `publish()` 持久化段改为入队（仍保留其原有的「失败只记录不抛」包裹）；InMemoryStore 降级路径保持同步 `_persist` 不变。
- 失败可见性：写线程捕获异常 → 记日志 + `_persist_failures` 计数 + `_last_persist_error`；
  `health_report()` 的 event_store 字段增加 `persist_pending` / `persist_batches` / `persist_events` / `persist_failures` / `last_persist_error`；
  `flush()` 在调用方线程直接写遇到后端错误时向上抛（`replay` 等读路径沿用原「记录并返回空」读失败契约）。

### 2.2 行为变化与取舍

- `emit` 不再同步抛持久化异常（写已转后台）；`emit_limited` 仍同步抛。
- 读接口 / 投影边界 / close 均经屏障，**读写一致性与投影语义不变**；SSE 仍即时推送（且通常早于落库）。
- 崩溃窗口：未 flush 的队列最多留存 `persist_flush_interval_s`（默认 20 ms）即被后台提交；
  边界事件（`message_received` / `assistant_message` / `compact` / `compact.ended` / `iter_start`）在启用 projector 时立即 flush。
  不启用 projector 的 EventStore（如部分 CLI 用法）最长延迟 20 ms 或到下次读/关。

### 2.3 明确不做

- 不改 `emit_limited` 的原子限额实现；不改 `Projector.FLUSH_ON` 白名单；
- 不让 delta 事件脱离 event_log（方案 D 另开）；
- 不改 `_LoopEventForwarder` / `SessionService` 的调用方式。

## 3. 验证

- 新增 `tests/test_event_store_batch_persist.py`：批量合批、读屏障、投影边界屏障、close 落盘、定时冲刷、失败可见性、
  分支 seq 预览、`emit_limited` 与待写队列顺序、InMemory 路径不变，外加相对基准断言（批量 vs 逐事件 flush）。
- 新增 `scripts/dev/bench_event_store_persist.py`：手动复测逐条 flush 基线 vs 批量异步的 ms/事件与 events/s。
- 定向回归：event_store / event_store_comprehensive / b3_b4 / event_fanout / projector* / s1_event_protocol /
  replay_version_guard / fork / session_service 系列；ruff、pyright baseline（219，不新增）、架构门禁与体量回填。

## 4. 实测结果（回填，2026-12-24）

### 4.1 实施内容

- `EventStore`（`kernel/session/state/event_store.py` 932 → 1,161 行）：`_pending` 队列 +
  `threading.Condition` + 单 daemon 写线程；`persist_batch_size=256` /
  `persist_flush_interval_s=0.02`（keyword-only 可选参数，默认启用）；`emit` 在 `_seq_lock` 内
  分配 seq 预览并入队（队列序 = seq 序）后立即 dispatch；`_persist_batch` 批量落库；
  `flush(session_id=None)` 写屏障；`health_report` 增加 `persist_pending` / `persist_batches` /
  `persist_events` / `persist_failures` / `last_persist_error`。
- `PlatformStore`（`foundation/storage/platform_store.py` 605 → 659 行）：`append_event_rows`
  （按 aggregate 分组，每组一次 `write_transaction`；`_append_event_row_locked` 可选 `seq_cache`，
  批内每分支只查一次 MAX）；`latest_seq_branch` 播种分支 seq 预览（`latest_seq` 跨分支语义保留）。
- 屏障接线：`_replay`（`replay` / `subscribe`）、`last_seq`、`count`、`remap_compact_markers`、
  `remap_message_identity`、`emit_limited`（入口 flush，保持同步原子，成功后 bump seq 预览）、
  `_flush_projector`（sink 感兴趣时）、`close()`；`publish` 持久化段改入队；
  InMemoryStore 降级路径保持同步 `_persist`。
- 失败可见性：`_persist_batch` 失败计数 + `last_persist_error` + 日志；写线程吞掉并继续；
  `flush()` 在调用方线程直写失败时向上抛（`replay` 沿用读失败降级契约）。
- 行为变化：`emit` 不再同步抛持久化异常（转后台写）；崩溃窗口为未 flush 队列
  （默认 ≤ 20ms；启用 projector 时 FLUSH_ON 边界即 flush；`close()` 必 flush）。

### 4.2 基准实测（`scripts/dev/bench_event_store_persist.py`，本机临时库）

| 负载 | 逐事件 flush 基线 | 批量异步（含提交） | 只算 emit 循环（入队） | 加速比（ms/事件） |
|---|---:|---:|---:|---:|
| `text_delta` N=300 | 1,012.9 ms / 3.376 ms/事件 / 296 事件/秒 | 26.1 ms / 0.087 ms/事件 / 11,498 事件/秒 | 19.3 ms / 0.064 ms/事件 | **38.8×** |
| `tool_result` 20KB N=60 | 220.0 ms / 3.666 ms/事件 / 273 事件/秒 | 28.6 ms / 0.476 ms/事件 / 2,101 事件/秒 | 17.2 ms / 0.287 ms/事件 | **7.7×** |

口径：基线 = 每 `emit` 后立即 `flush()`（逐事件事务）；开工前旧代码微基准 2.85 ms/事件
（`emit` 微基准）同量级，基线含队列/flush 调度略高。批量档 N ≤ `persist_batch_size` ⇒ 单批
（`batches=1`）。20KB 档收益低于 delta：单批仍要 JSON 序列化 + 写入 ~1.2MB 数据。

### 4.3 验证（本地）

- 新增 `tests/test_event_store_batch_persist.py`（10 passed）：40 条合 1 批/1 事务、读屏障、
  FLUSH_ON 投影边界先 flush、close 落盘、0.02s 定时冲刷、后台失败计数+写线程恢复、
  分支 seq 预览、`emit_limited` 顺序与预览、InMemory 同步路径、相对基准断言（3× 阈值）。
- 适配新契约（非放宽，7 个测试文件）：`test_event_store.py`（直查库前 flush；persist 失败改为
  `flush()` 抛错 + `persist_failures` 计数断言）、`test_replay_version_guard.py`（5 处直改库前 flush）、
  `test_event_store_comprehensive.py`（emit_limited 历史版本用例前 flush）、
  `test_session_fork_service.py`（种子 helper 末尾 flush）、`test_cli_session_fork.py`（种子 flush）、
  `test_fork_identity_isolation.py`（种子与重试 emit 后、独立 Projector 物化前 flush）。
- 广域回归（含 `EventStore` / `event_store` / `materialize_projection` / `Projector` / `event_bus` 的 87 个文件）：
  **1,228 passed, 3 skipped**（xdist -n 8 loadgroup）。
- 门禁：ruff 干净；pyright errors=219（基线 219，Δ0）；collect 锚 11,062 → **11,072**（+10 新测试）；
  其余架构门禁与体量回填见 docs 提交。

### 4.4 回滚与后续

- 回滚：单个 src 特性 commit 可整体 `git revert`（新增参数/方法对旧调用方无破坏，回退即回
  逐事件同步）。
- 后续（本批明确不做）：delta 脱离 event_log（方案 D，需回放等价评审）；`PlatformStore._lock`
  全局锁拆 per-session；写线程失败事件的重试/落盘旁路（当前失败即丢并计数）。

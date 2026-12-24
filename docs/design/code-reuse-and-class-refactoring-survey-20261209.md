# 代码复用与 class 化梳理（2026-12-09）

> **性质**：**现状**测绘（as-is）+ 改造判据，不是施工方案。
> 每条断言带 `file:line` 可复核；所有数字来自本次 AST 探针实测（方法见 §7）。
> **基线**：commit `6a4b8718` 的**干净提交树**（`git worktree add <路径> 6a4b8718 --detach` 检出后测量）—— 这样数字**可复现**，不受并行会话提交推进的影响。
> 本轮**只读扫描，未修改任何 `src/` 文件**。范围：`src/agentnodes/` 482 个 Python 文件。**未扫** `tests/`、`webui/frontend/`、`reference/`、`scripts/`。

---

## 0. 一句话结论

**当前的主要矛盾不是「function 没改成 class」，而是三类具体重复 + 一处类族样板。**

- **真重复很少**：能抽出公共件的实现只有 **3 类**（时间戳 helper / SQLite store 生命周期 / LLM 配置读取），其中 1 类已有一半收敛（见 §3）。
- **class 化的真实收益点在少数几处**，不在「把 function 包进 class」——本仓已有 **1 个类族 8 个子类**在重复同一段样板（`bind_agent_loop`），这类才是真收益（§4.1）。
- **最大的一块其实是已经做完的**：[config-domain-classification-20261208.md](./config-domain-classification-20261208.md) 已在做配置域 class 化（批次 1–3 已完成，批次 4/5 与 facade 待施工）。本次梳理**不重复该批**，只补它覆盖不到的域。
- 与 [code-quality-audit-20261204.md](./code-quality-audit-20261204.md) 的既有结论**不冲突**：那份说「值得先动的不是增加复用，而是补门禁、删死代码、拆巨型函数」——本次实测**支持**这个排序，见 §6。

---

## 1. 体量基线（实测，基线 commit 6a4b8718）

| 口径 | 文件 | 行数 | 说明 |
|---|---:|---:|---|
| **官方（`layer_matrix` / 架构图同算法）** | **480** | **107,565** | 与 `sync_architecture_diagram.py`、`check_framework_numbers.py` 同算法 |
| 本次探针（裸 AST 扫 `src/agentnodes/**`） | 482 | 107,681 | 官方口径 + 2 个**不计入层体量**的文件（下方对账） |

**两套口径完全对账得上**：探针多的 2 个文件是 `src/agentnodes/__init__.py`（12 行）与 `src/agentnodes/scripts/backfill_agent_id.py`（104 行），共 116 行 —— `layer_matrix` 对「agentnodes」「agentnodes.scripts」两个顶层前缀**没有登记层归属**，故被官方体量排除（107,565 + 116 = 107,681）。

官方层分布：

| 层 | 目录 | 文件 | 行数 |
|---|---|---:|---:|
| L1 | `interfaces/` | 122 | 23,666 |
| L2 | `apps/` | 51 | 11,980 |
| L3 | `kernel/` | 240 | 58,696 |
| L4 | `foundation/` | 67 | 13,223 |

函数规模：**3,978 个函数**（含方法），其中非平凡 3,849、单行壳 129。
重复组（≥2 份）：**exact 61 组 / skeleton 76 组**（skeleton = 常量归一化后）。

> ⚠️ **为什么钉在 commit 而不是工作树**：本次梳理期间有并行会话持续提交 `src/` 改动，官方体量数字在 107,340 → 107,565 → 107,601 之间漂移。用固定 commit 的干净树测量，数字才可复现 —— 这是本文选择写「基线 commit」而非「当前工作树」的原因。

---

## 2. 重复度：先把伪重复剔掉

AST 骨架哈希跑出的重复组里，**绝大多数是「协议形状相同」，不是逻辑重复**。下表逐组核对了**函数体的实际 AST 形态**（不是按名字猜）：

| 重复组 | 份数 | 实测函数体 | 该不该动 |
|---|---:|---|---|
| 抽象/协议占位 | 87 | `Expr(Constant(Ellipsis))` —— Protocol/ABC 的 `...` 空实现 | ❌ 协议形状 |
| hook 默认空实现 | 21 | `Pass()` | ❌ 协议形状 |
| 默认返回 False | 8 | `Return(Constant(False))`（`wants_streaming` / `should_stop` / `is_no_progress`…） | ❌ 协议形状 |
| property getter 返回字面量 | 65（skeleton） | `Return(Constant(...))` —— `name`×33 / `default_base_url`×8 / `default_model`×8 / `quota_error_message`×3 | ❌ 各返回**不同**的值 |
| `__enter__` 返回 self | 6 | `Return(Name(self))` | ❌ 协议形状 |
| **`__init__` + `self._loop: Any = None`** | **8** | 真样板重复 | ✅ 已收敛（基线 8 → 现 1） |
| **`bind_agent_loop`** | **8** | 真样板重复 | ✅ 已收敛（基线 8 → 现 1） |
| `__init__(self, loop)` | 7 | `engine_adapters.py` 适配器族 | ⚠️ 形态讨论（§4.2） |
| `_now_iso` 系 | 10 | **3 种不同语义**（见 §3.1） | ⚠️ 只能部分合 |

> **判据**：协议形状重复（空实现 / 默认返回值 / 上下文管理器）**不是**复用问题。把 87 个 `...` 占位抽成一个基类，只会换来一个更难读的继承链。真正值得看的是**同一段逻辑被抄了两遍** —— 实测只有 8 份 `bind_agent_loop` 与 8 份 `__init__` 够得上。

---

## 3. 三类真重复（可抽公共件）

### 3.1 时间戳 helper：10 处，**3 种语义** —— 只能合其中一种

| 语义 | 实现 | 位置 |
|---|---|---|
| **A. tz-aware ISO（微秒）** | `datetime.now(timezone.utc).isoformat()` | `foundation/storage/sqlite.py:120` `now_iso`、`kernel/session/models.py:20` `_utc_now_iso`、`kernel/session/store.py:375` `_utc_now_iso`、`kernel/workflow/store.py:93` `_now`（**基线位置，已删**）、`foundation/llm/model_catalog.py:409` `_now_iso`（**基线位置，已删**） |
| **B. 秒级 + Z 后缀** | `.replace(microsecond=0).isoformat().replace("+00:00","Z")` | `kernel/evolution/genome_proposals.py:300`、`kernel/evolution/proposal_service.py:37`、`kernel/orchestration/genome_version.py:29`、`kernel/orchestration/ticket.py:349` |
| **C. naive（无 tzinfo）** | `datetime.now(timezone.utc).replace(tzinfo=None).isoformat()` | `kernel/session/service.py:1903` |

**关键约束（不能盲目合并）**：

- **B 类是事件 schema 的一部分** —— `kernel/orchestration/ticket.py:349` 的 docstring 明写「matches event schema」。改成 A 类会**改变已落库的事件时间戳格式** ⇒ 这是**数据迁移问题**，不是重构问题。
- **C 类是「与旧实现逐字节相同」的刻意保留** —— `kernel/session/service.py:1903` 的 docstring 记录了 2026-12-02 的修复背景（`datetime.utcnow()` 弃用 → 改 `replace(tzinfo=None)`，要求输出与旧实现逐字节相同）。合并会破坏这条不变量。

**可执行结论**：**A 类 5 处 → 收敛到 `foundation/storage/sqlite.py` 的 `now_iso`**（该函数已存在且已是公共件）。B 类 4 处**暂不动**（受 schema 约束）。C 类 1 处**保持原样**（有逐字节兼容约束）。

> ✅ **A 类已于 2026-12-09 落地**（§8 顺位 2）：5 处实现 → 1 处公共件，其余改为引用；
> 方案与实测见 [timestamp-helper-consolidation-20261209.md](./timestamp-helper-consolidation-20261209.md)。

> 层方向检查：A 类中的 `kernel/session/models.py`、`kernel/session/store.py`、`kernel/workflow/store.py` 都在 L3，`foundation/storage/sqlite.py` 在 L4 —— **L3→L4 是合法方向**（R-001 四层单向依赖 L1→L2→L3→L4）。`foundation/llm/model_catalog.py` 与 `sqlite.py` 同在 L4，属同层引用，需按模块边界确认（**已确认合规** ✅，见落地文档 §2.4）。

### 3.2 SQLite store 生命周期：4 处近乎相同，**但语义有别**

| 位置 | 锁 | 幂等 | close 后 conn |
|---|---|---|---|
| `apps/goal/store.py:85` `close()` | `RLock` | ✅ 有 `_closed` | 保留 |
| `kernel/orchestration/ticket_store.py:138` `close()` | `RLock` | ✅ 有 `_closed` | 保留 |
| `foundation/observability/hanging_events.py:114` `close()` | `RLock` | ✅ 有 `_closed` | **置 `None`，且该类没有 `_get_conn`** —— 见下 |
| `apps/scheduled_research/store.py:55` `close()` | `Lock` | ❌ **无幂等标记** | 保留 |

**两处需要先定语义，不能顺手并表**：

1. **`hanging_events.py` 的注释与实现不符**：`close()` 里的注释写「_get_conn 在 _conn 为 None 时会重开」，但**该类根本没有 `_get_conn` 方法**（实测 `hasattr(store, "_get_conn")` 为 False）。后果是 close 之后调 `report()` / `list_recent()` / `count_since()` 会抛 `AttributeError: NoneType has no attribute execute` —— 而这三个方法的兜底只写了 `except sqlite3.Error`，**接不住 AttributeError**。**当前生产不可达**（三个调用方 `interfaces/cli/__init__.py:655`、`interfaces/api/routers/admin.py:267`、`record_event` 都用 `with` 块且在 close 之前读完），但**契约缺口是真的**。
2. **`scheduled_research/store.py` 用的是 `Lock`（不可重入）**，另三家是 `RLock`。它现在没死锁，是因为被 `@synchronized` 装饰的方法之间没有嵌套调用；一旦有人写「一个 synchronized 方法调另一个 synchronized 方法」就会自锁。

（AST 还报出另外 2 份 `__enter__`/`__exit__` 同形：`kernel/agent/tools/isolation.py:271` 的 `IsolationWorker` 与 `kernel/session/state/event_store.py:1128` 的 `_noop_cm` —— **它们不是 SQLite store**，不进这个簇。）

**已存在的公共件**：`foundation/storage/sqlite.py` 已经是「共享 SQLite 基础设施」（`connect` / `synchronized` / `write_transaction` / `resolve_db_path` / `now_iso` / `new_id` / `json_dumps`），**goal/store.py` 与 `ticket_store.py` 已经 import 了它**（`apps/goal/store.py:25`、`kernel/orchestration/ticket_store.py:36`）。

**结论**：真正的重复是 **「conn + lock + closed 三件套 + `__enter__`/`__exit__`」这段样板**（每家 15–20 行）。可在 `foundation/storage/sqlite.py` 加一个 `SqliteStoreBase`（或 mixin）承载，**但先把上面两条语义定下来**（`_get_conn` 是补实现还是删注释？`scheduled_research` 是补幂等还是明确「非幂等」是契约？）。

> ⚠️ **层方向**：`foundation/observability/hanging_events.py`（L4）若要继承同一个 base，base 必须也在 L4 —— 现状满足。`apps/`（L2）与 `kernel/`（L3）向 L4 继承是合法下行依赖。

### 3.3 LLM 配置读取：2 处独立实现

- `foundation/llm/config_audit.py:99` `_read_llm_json(path)`
- `interfaces/cli/onboard.py:257` `_read_llm_json(path)`

**两份实现完全相同**（3 条语句：不存在返回 `{}`、`json.loads` 失败返回 `{}`、非 dict 返回 `{}`）。前者 L4、后者 L1 —— **L1 → L4 是合法方向**，onboard 应直接 import foundation 的版本。

同族还有一对**已经收敛的**（作为「已做对」的样板）：
- `foundation/llm/config_audit.py:112` `_read_env` 与 `interfaces/cli/commands/llm.py:122` `_read_dotenv` —— **两份都只是转调** `foundation/utils/io_utils.read_dotenv`，实现唯一。**这说明「读 .env」这条路已经走通了，「读 llm.json」还没跟上。**

**同族第三对（已收敛，勿再动）**：
- `interfaces/api/dependencies.py:38` `_resolve_db_path()` 与 `kernel/session/db.py:34` `_get_db_path()` —— **两者都转调** `resolve_session_db_path()`。函数名不同但实现唯一，**不是重复**，只是命名不统一。

---

## 4. class 化：什么值得改，什么不值得

### 4.1 ✅ 值得：Step 族的 `bind_agent_loop` 样板（基线 8 份）—— **2026-12-09 已落地**

**基线实测**：8 个 Step 类**各自**写了一遍完全相同的两件事：

```python
def __init__(self) -> None:
    self._loop: Any = None

def bind_agent_loop(self, agent_loop: Any) -> None:
    self._loop = agent_loop
```

> **落地状态（2026-12-09）**：本批已实施 —— 8 处样板收敛为
> `kernel/agent/_core_types.py::AgentLoopBound` **一份**（6 个执行型经 `StepHandler` 间接继承，
> 2 个判定型 `DefaultProgressStep` / `DefaultResilienceStep` 直接继承 mixin），**运行时行为不变**。
> 方案与验收标准见 [step-bind-agent-loop-base-class-20261209.md](./step-bind-agent-loop-base-class-20261209.md)。

出现位置（每份两行，共 8 份）：
`kernel/agent/strategy/steps/compaction.py:28`、`finalization.py:29`、`llm_call.py:33`、`pre_run.py:34`、`progress.py:21`、`resilience.py:16`、`tool_execution.py:39`，以及 `kernel/agent/strategy/custom_steps.py` 里的 `NoOpCompactionStep`（该文件正被并行会话并发编辑 ⇒ 此处用符号级锚点而非行号，避免对方改动落地后行号失效）。

> **行号口径**：以上是**各类的定义行**（`class XxxStep`）——样板收敛后类体首行即样板所在位置。
> 收敛前的基线行号（`__init__` 所在行）已随样板删除而失效，不再作为引用。

**为什么这是真收益**：
- **6 个类已继承同一个基类** `StepHandler`（`kernel/agent/_core_types.py:69`，ABC，只声明 `handle`）：`DefaultCompactionStep`（类在 `steps/compaction.py:28`）、`DefaultFinalizationStep`（29）、`DefaultLLMCallStep`（33）、`DefaultPreRunStep`（34）、`DefaultToolExecutionStep`（39）、`NoOpCompactionStep`（`custom_steps.py`）。
- `bind_agent_loop` **不在** `StepHandler` 上（实测 `StepHandler` 只有 `handle` 一个方法），所以每个子类被迫重复实现。
- **一次改动，6 处受益**；且这是**加**能力到基类（消除样板），不是把 function 包成 class。

**基线时 2 个例外**：基线 commit 上 `steps/progress.py:21` 的 `DefaultProgressStep` 与 `steps/resilience.py:16` 的 `DefaultResilienceStep` **没有基类**（鸭子类型，实测 bases 为空）。给 `StepHandler` 加默认实现只能覆盖 6 个；这 2 个要么补继承、要么各自留一份 —— **口径已定：两者直接继承 `AgentLoopBound` mixin**（绑定协议与 step 形状正交，见 §4.1 落地状态）。

**建议**：给 `StepHandler` 加 `_loop` 字段 + `bind_agent_loop` 默认实现，6 个子类各自删掉这两段。**这与「class 化」方向一致** —— 是把样板**收进已有的基类**，不是在无类的地方硬造类。

### 4.2 ⚠️ 形态待议：`engine_adapters.py` 的 7 个 `__init__(self, loop)`

`kernel/agent/loop/engine_adapters.py` 里 `LoopReasoner` / `LoopActor` / `LoopPrepare` / `LoopIterationStart` / `LoopHooks` / `LoopFinalize`（+ `kernel/agent/loop/tools.py:45` 的 `_ExecHost`，其 `__init__` 在 54 行）**各自**写 `def __init__(self, loop): self._loop = loop`。

**但这与 §4.1 不同**：这 7 个类是**并列的适配器**，不是同一族协议的子类。抽基类要判断它们是否真的共享行为 —— 若只共享 `self._loop = loop` 这一行，收益小于 §4.1。**本次不下结论，标为待评估**。

### 4.3 ✅ 值得：`edit_backups.py` —— 0 个类，20 个函数共享 `workspace` 首参

> **2026-12-14 已落地（R-01）**：本节的 `EditBackupStore` 已在阶段 4 批①实现，模块级函数保留为一行委托的兼容门面（R-015：删除排在最后）。下文行号与「442 行 / 25 个模块级函数 / 0 个类」是 2026-12-09 基线取证，保留作历史；锁归属按本节建议取「随装饰器保留」，类内方法不加锁。

**实测**：`kernel/agent/builtin_tools/edit_backups.py` —— **442 行、25 个模块级函数、0 个类**，且其中 **20 个函数的第一个参数都是 `workspace`**：

`backup_root:63`、`_index_path:89`、`_files_dir:93`、`_read_index:97`、`_write_index:115`、`_meta_path:121`、`_content_path:130`、`_legacy_candidates:138`、`record_backup:165`、`stage_backup:185`、`confirm_version:249`、`discard_staged:269`、`_read_meta:275`、`_legacy_versions:293`、`list_versions:325`、`read_version_content:343`、`prune:374`、`_prune:428`、`backup_store_path:435`、`clear_all:440`。

**这是「该改 class」的教科书形态**：
- **每个函数都拿同一个 `workspace` 当第一参数** —— 这正是「共享上下文被当成参数反复传递」的信号；
- 每个函数都在算**同一组派生路径**（`backup_root` → `_files_dir` / `_index_path` / `_meta_path` / `_content_path`），而这些路径**只依赖 `workspace`**；
- 有一份**共享的可变状态**（index：`relpath → [version_id, ...]`）需要 `read-modify-write`（`_read_index:97` / `_write_index:115`）。

**并发控制已经存在，但位置要说清**：`kernel/agent/builtin_tools/edit_backups.py:72` 的 `workspace_locked` 装饰器用 SQLite `BEGIN IMMEDIATE` 做 **workspace 级串行**，但它挂在**工具调用边界**上（`kernel/agent/builtin_tools/file_tools.py:460`、`file_tools.py:598`、`restore_tools.py:116`），**不在模块函数内部**。class 化时要把这层归属讲清（锁随装饰器保留，还是收进类），**不要重复加一把锁**。

**建议形态**：`class EditBackupStore` 持有 `workspace`，派生路径成为**属性/方法**而非每次重算，`read-modify-write` 收进一个方法。

> 调用面检查：`record_backup` 等是**内置工具**的实现，被 `kernel/agent/builtin_tools/` 消费。改签名前需按 R-015 先确认完整测试 + 审计能力（R-012 §3.4 提到本仓有「删任何接线对象前必须满足四项」的既有纪律）。

### 4.4 ⚠️ 部分值得：`send_turn.py` 的 `_bridge_*` 簇

`apps/chat/send_turn.py` 里 **11 个 `_bridge_*` 函数共享 `(ctx, kind, data)` 参数形状**：

`_bridge_close:262`、`_bridge_update_attempt:275`、`_bridge_attempt_lifecycle:311`、`_bridge_seed_assistant:325`、`_bridge_summarized:343`、`_bridge_persist_terminal:352`、`_bridge_body:379`、`_bridge_maybe_close:390`、`_bridge_publish:404`、`_bridge_dispatch:428`、`_event_bridge:450`。

**同文件已有 17 个类**（实测），说明这个文件**已经在走 class 路线** —— 这簇函数是同一条路线上的**未完成部分**。但 `(ctx, kind, data)` 里 `ctx` 大概率是**循环/调用上下文**（每次调用都不同），**不是**「共享的可绑定状态」 ⇒ 与 §4.3 不同类。**标为待评估**。

### 4.5 ❌ 不该改：`projection_handlers.py` 的 21 个函数

`kernel/session/projection_handlers.py`（808 行、22 个模块级函数、0 个类）看起来很像 class 化候选，但**实测它的 `HANDLERS` 分派表（`projection_handlers.py:766`）有 20 个条目，值全是模块级函数名**（`_on_message_received`、`_on_text_delta`…）。

这 20 个函数**是被注册表按事件类型分派的** —— 它们**必须**是模块级函数才能进表。强行改成类方法，会把「注册表 + 函数」变成「注册表 + bound method」，**没有收益只有噪音**。

**这类（分派表驱动的 handler）应保持 function 形态。**

### 4.6 ❌ 不该改：router 层的 24 个装饰器函数

`interfaces/api/routers/workflow.py` 有 35 个模块级函数，其中 **24 个带装饰器**（FastAPI 路由）。**改 class 会动 OpenAPI 契约** —— 实测 `scripts/export_openapi.py --check` 当前报 `OK: openapi snapshot is in sync (76 paths)`，说明契约现在是一致的，任何 router 结构调整都要重跑这个门禁。

**结论：router 层保持 function 形态**（这也是 L1「哑适配器」的定位要求，见 `.rules/rules.md` R-001 层职责表）。

---

## 5. 模块级可变状态清单（class 化能顺带治的）

以下模块用**模块级全局**承载状态 —— 这正是「本该是 class 实例状态」的信号：

| 位置 | 全局量 | 类型 |
|---|---|---|
| `kernel/agent/loop/core.py:100` | `_goal_store_cache` | `dict[Path, Any]` |
| `kernel/agent/compact/core.py:113` | `_compaction_metrics` | `dict[str, int]` |
| `kernel/agent/compact/core.py:144` | `_compact_locks` | `_CompactLockMap()` |
| `kernel/agent/capability/registry.py:315` | `_populators` | `list[Any]` |
| `kernel/agent/capability/registry.py:322` | `_skip_sinks` | `list[Any]` |
| `kernel/agent/builtin_tools/display_tools.py:454` | `_METRIC_LABELS` | `dict[str, str]` |
| `kernel/agent/builtin_tools/display_tools.py:457` | `_REGISTERED_METRIC_LABELS` | `dict[str, str]` |
| `interfaces/api/routers/agents.py:28` | `_schema_cache` | `dict[str, dict[str, Any]]` |
| `interfaces/api/routers/agents.py:29` | `_schema_mtimes` | `dict[str, float]` |

**注意**：这类全局**多数是有意的进程级单例**（缓存 / 注册表 / 指标），改 class 会引入「该全局有几个实例」的语义问题。**不建议为 class 而 class**；只有当它们需要**按 workspace / 按实例隔离**时（如 `_goal_store_cache` 按 db path 分槽）才值得改成实例状态。

> 参考：[foundation-param-layers-20261207.md](./foundation-param-layers-20261207.md) 已确立 foundation 参数三层体系；本次梳理**不触碰**该体系。

---

## 6. 与既有审计的结论关系（不打架）

| 既有文档 | 其结论 | 本次实测是否支持 |
|---|---|---|
| [code-quality-audit-20261204.md](./code-quality-audit-20261204.md) | 「值得先动的不是增加复用，而是补门禁、删已标记死代码、拆核心巨型函数」 | ✅ **支持**。本次找到的真重复只有 3 类、且 2 类受语义约束 —— 量级远小于巨型函数拆解（`kernel/session/service.py` 1,977 行 / `kernel/agent/loop/core.py` 1,793 行） |
| [config-domain-classification-20261208.md](./config-domain-classification-20261208.md) | 配置域（settings / paths / llm config / compact）改值对象 class，**旧模块级函数彻底替换不留转发** | ✅ **已覆盖，本文不重复**。本批只补它管不到的域（store 生命周期 / Step 族 / edit_backups） |
| [code-quality-audit-20261204.md](./code-quality-audit-20261204.md) P1-4 | `AgentLoop.__init__` 44 参数 → 3 个 deps dataclass（129 个构造点） | ⚠️ 本次**未重复测**（未扫 tests/），但**参数对象正是 §4.3/§4.4 提到的同一类问题**，可合并成一批 |

**判定依据**：`config-domain-classification-20261208.md` §3.1 实测否决了「facade 直接继承」（dataclass 字段静默丢失、`__post_init__` 互相遮蔽），改用组合式 `ConfigHub`。**本文的 §4.3 建议同样遵守这条** —— `EditBackupStore` 是**单一职责的实例**，不做多域 facade 继承。

---

## 7. 复现方式与未验证项

**测量方法**（可复现）：检出基线 commit 后，对 `src/agentnodes/**.py` 做 AST 遍历 ——

1. **层体量**：对每个 `.py` 用 `layer_matrix.resolve_layer` 判层（与 `sync_architecture_diagram.py` 同算法），累加文件数与 `splitlines()` 行数；无层归属的顶层前缀单列。
2. **重复组**：取每个函数的函数体（剥掉 docstring）做 `ast.dump`，①保留常量 = exact，②把常量归一化为占位 = skeleton；再按「非平凡」（排除 `pass` / `...` / `return None` / `raise`）过滤。
3. **class 化候选**：模块级函数中，①在本文件外**不被任何名字加载**（含 `module.func()` 属性访问）②**不是注册表成员**（不出现在任何 dict 的 value 里）③**不带装饰器**（router/plugin 注册）—— 三者都排除后剩下的才算候选。

**已知口径缺陷（已修正，勿再用旧数）**：
- 首版探针报「单文件内函数 2,142 个」**虚高** —— 它只数 `ast.Name` 加载，**看不见 `module.func()` 属性调用**。修正为属性感知后：本地单文件函数 **1,807**（其中模块级 **1,050**）。
- 再剔除注册表成员与装饰器函数后：**934** 个才是「教科书式 class 化候选」（kernel 418 / interfaces 278 / foundation 110 / apps 97 / other 31）。**这个数是上限**，§4.3 / §4.4 是从中筛出的**少数几个真形态**。

**未验证 / 本轮不覆盖**：
- `tests/`（619 文件）**未扫** —— 改签名的影响面只能估，不能给准确数字；
- `webui/frontend/` **未扫**；
- **未运行** pytest / batch_gate（**本轮零源码改动**，按 R-007 无需提交前门禁）；
- `reference/llmwikify/` 是**外部参考副本**，不计入本仓复用分析；
- **复现入口已入库**：`scripts/dev/reuse_probe.py` —— 它接受**仓库根路径入参**，输出本文 §1/§2/§4/§7 的全部数字（层体量 / 重复组份数 / class 化候选数 / 引用核对）。在固定 commit 的干净树上跑（`git worktree add <路径> <commit> --detach` → `python scripts/dev/reuse_probe.py <路径>`）可复现出与本文一致的数字；本文的行号基线即由此产出。

---

## 8. 建议的下一步（**待拍板，未开工**）

按「收益 / 风险」排序，**每项独立可回滚**，符合 R-020（删除排末位）：

| 顺位 | 动作 | 改动面 | 风险 | 前置 |
|---|---|---|---|---|
| 1 | ~~**Step 族 `bind_agent_loop` 收进 `StepHandler`**（§4.1）~~ | 6 子类删 2 段样板 | 低 | ✅ **已完成 2026-12-09**，见 [step-bind-agent-loop-base-class-20261209.md](./step-bind-agent-loop-base-class-20261209.md) |
| 2 | ~~**A 类时间戳 5 处收敛到 `now_iso`**（§3.1）~~ | 4 文件 + 1 调用点 | 低 | ✅ **已完成 2026-12-09**，见 [timestamp-helper-consolidation-20261209.md](./timestamp-helper-consolidation-20261209.md) |
| 3 | **`onboard.py` 复用 foundation 的 `_read_llm_json`**（§3.3） | 1 文件 | 低 | 无 |
| 4 | **`edit_backups.py` → `EditBackupStore`**（§4.3） | 1 文件 + 内置工具调用点 | **中** | 需先出方案（R-014）+ 全量测试 + 审计能力；锁的归属要定 |
| 5 | **SQLite store 生命周期基类**（§3.2） | 3–4 家继承 | **中** | 先定 `_get_conn` 与 `scheduled_research` 幂等语义 |
| 6 | `engine_adapters` / `_bridge_*` 形态评估（§4.2 / §4.4） | — | — | 需读码后再判 |

**明确不做**：router 层 class 化（动 OpenAPI 契约）、分派表 handler class 化（`projection_handlers`）、B/C 类时间戳合并（动已落库数据格式与逐字节兼容不变量）、协议形状重复（87 个 `...` 占位、21 个 `pass` 钩子）。

# 代码工厂 / 注册表维度复用梳理（2026-12-10）

> **性质**：**现状测绘 + 判据**（承接 [code-reuse-and-class-refactoring-survey-20261209.md](./code-reuse-and-class-refactoring-survey-20261209.md)）。
> **基线**：commit `6b384931`（并行会话已落地，`src/` 干净）。
> **范围**：上一轮 survey 未覆盖的**第三个维度**——工厂（Factory）/ 注册表（Registry）/ 派发链 / 构造点。
> **方法**：AST 实测（`scripts/dev/reuse_probe.py` 同款口径）+ 逐字实现体比对。
> **行为不变**：本批只做实现收敛，**不改任何运行时语义**。

---

## 1. 当前基线

| 项 | 数值 |
|---|---|
| 层体量 | **480 文件 / 107,665 行**（L1 122/23,730 · L2 51/11,980 · L3 240/58,705 · L4 67/13,250） |
| 函数总数 | 3,965（其中 3,836 非平凡） |
| 工厂 / 注册表类 | **20** 个（类名以 `Factory` / `Registry` 结尾） |
| module 级 `register_*` 函数 | **41** 个 |
| 字符串派发链（≥3 分支） | **14** 条 |

> 口径与上一轮 survey 的差异来自**基线前移**（并行会话落地了若干 commit），不是本批改动。

## 2. 逐维判定

### 2.1 字符串派发链：**零重复** ✅

抽取所有「`if name == "x" / elif ...` → return 某类」的链（≥3 分支），把 **key→目标** 的映射表规范化后比对：

| 指标 | 结果 |
|---|---|
| 派发链总数（≥3 分支） | 14 |
| **映射表完全相同的组** | **0** |

⇒ 这一维度**没有复用缺口**。上一轮 survey 对「派发表 handler」判定「明确不做」（动 OpenAPI 契约），本轮补充证据：即使不看契约，映射表本身也不重复。

### 2.2 通用基类 `Registry[T]`：**存在但生产代码零消费者** ⚠️

`foundation/utils/registry.py` 提供了一个泛型注册表基类，公开方法 13 个（`register/get/remove/all_items/keys/items/filter/restricted` + 4 个 dunder）。它的 docstring 声称：

> "DSH-inspired: replaces 8+ ad-hoc `dict[str, T]` registries with a single generic base class"

**实测与该声称不符**：

| 项 | 实测 |
|---|---|
| `src/` 内继承 `Registry` 的类 | **0** |
| 引用 `foundation.utils.registry` 的文件 | 仅 `registry.py` 自身 |
| 引用它的测试文件 | 4（`test_registry_base*.py` ×3 + `test_dsh_comprehensive.py`） |
| 手搓「dict 存储 + 注册表语义」的类 | **12** |

⇒ **它是一个建好但从未被采用的公共件**。这解释了为什么「8+ ad-hoc registries」没被替换。

**为什么不强行合并那 12 个**：逐个核对后，它们要的**不是同一件事**——

| 类 | 位置 | 与通用基类的差异（合并会丢什么） |
|---|---|---|
| `DataStoreRegistry` | `apps/data_store_registry.py:41` | **进程级实例缓存** `_INSTANCES`（注册时需失效缓存）；"只有一个 provider 时免名取用"的歧义判定 |
| `SkillRegistry` | `kernel/skills/registry.py:36` | **二级索引** `_by_category` + 目录装载语义（bundled/workspace 覆盖顺序） |
| `CapabilityRegistry` | `kernel/agent/capability/registry.py:73` | 4 张表 + **requires 依赖拓扑**与 pending/skipped 状态机 |
| `AgentPluginRegistry` | `kernel/agent/plugins/registry.py:23` | **依赖闭包** `complete_dependencies`（拓扑序）+ 分类筛选 |
| `StrategyFactory` | `kernel/agent/strategy/factory.py:45` | 存的是**工厂可调用对象**而非实例 + 免名默认 `"react"` |
| `AgentRegistry` / `WorkflowRunRegistry` / `MCPServer` 等 | — | 只有 register/get，**确实接近通用基类**，但基数小、语义单一 |

⇒ 结论：**通用基类本身没坏**（见 §2.5 有个真缺陷），但「把它推给 12 个注册表」会把**领域状态机**塞进通用容器，**收益为负**。本批**只修基类自身的缺陷 + 订正它的 docstring 事实**，不迁移任何注册表。

### 2.3 两个**逐字真重复**：锁映射与 JSON 读取

这两处不是「形状相似」，是**实现体逐字相同**——正是上一轮 survey 定的「真重复」判据。

**（a）per-session 锁映射**（3 个方法逐字一致）：

| 位置 | 类 |
|---|---|
| `kernel/agent/compact/core.py:126` | `_CompactLockMap` |
| `kernel/session/state/cache.py:377` | `SessionLockMap` |

**（b）llm.json 读取**（3 条语句逐字一致）：

| 位置 | 函数 |
|---|---|
| `foundation/llm/config_audit.py:98` | `_read_llm_json` |
| `interfaces/cli/onboard.py:246` | `_read_llm_json` |
| `interfaces/cli/llm_config_check.py:80` | `_read_llm_json`（**survey 漏记的第 3 份**） |

（b）正是上一轮 survey §3.3 的**顺位 3**，一直没做。注意它与**已经收敛**的「读 .env」是同一族：

> `config_audit.py:112` `_read_env` 与 `interfaces/cli/commands/llm.py:108` `_read_dotenv` —— **两份都只是转调** `foundation/utils/io_utils.read_dotenv`，实现唯一。

⇒ **「读 .env」这条路已经走通了，「读 llm.json」还没跟上。** 本批补上。

### 2.4 5 个策略工厂：4 薄 1 厚

| 工厂 | `create` 体 |
|---|---|
| `ReActStrategyFactory` | 542 字符 —— 装配 9 个 step（真逻辑） |
| `MinimalStrategyFactory` / `ExplorerStrategyFactory` / `BareStrategyFactory` / `ValidatorStrategyFactory` | 归一化类名后**逐字相同**（`return XStrategy(config=config)`） |

4 份薄工厂是纯间接层。但**不改**：它们是 `kernel/agent/strategy/__init__.py` 的**公开导出**（`__all__` 含 4 个类名），测试也直接引用（`test_loop_strategy_three_presets.py` 等）。删掉会破公开 API，收益仅 8 行 ⇒ **记录不动**。

### 2.5 通用基类自身的两个真缺陷

**（a）`restricted()` 丢子类类型**——实测：

```
class Sub(Registry[int]): pass
s = Sub(); s.register("a", 1)
r = s.restricted(deny=set())
type(r).__name__ -> 'Registry'    # 不是 'Sub'
isinstance(r, Sub) -> False      # 子类自定义方法丢失
````

⇒ `restricted()` 硬编码 `Registry()` 而不是 `type(self)()`，子类化后**自定义方法与子类状态全部丢失**。

**（b）docstring 与事实不符**——「replaces 8+ ad-hoc registries」实际替换了 **0** 个（§2.2）。

### 2.6 构造点分布：**同参 ≠ 重复**

| 对象 | 构造点数 | 判定 |
|---|---|---|
| `AgentLoop(...)` | 6 | kwargs **全不同**（chat 路径已被 `kernel/agent/factory/chat_loop.py` 统一；其余 3 处参数面各异）⇒ **不重复** |
| `Projector(...)` | 5 | kwargs 全同（空参）—— 但**每个装配点都需要各自实例**，是**实例化**不是**实现重复** ⇒ **不动** |
| `ToolRegistry(...)` | 3 | 同上 ⇒ **不动** |
| `SessionService(...)` | 3 | 其中 2 处 kwargs 同（`event_bus`, `store`）—— 一个是 API 依赖注入、一个是 CLI 命令，**生命周期不同** ⇒ **不动** |

⇒ 与上一轮 survey 的判据一致：**协议形状重复 / 实例化重复 ≠ 复用缺口**。

---

## 3. 本批实施（3 项，均为真重复）

| # | 项 | 改动面 | 行为 |
|---|---|---|---|
| 1 | llm.json 读取归一 | 新增 `foundation/utils/io_utils.py::read_json_dict`；**3 处** `_read_llm_json`（`config_audit` / `onboard` / `llm_config_check`）改为转调 | **1 处行为修复**：`llm_config_check` 原实现**缺 `isinstance(dict)` 判定**——llm.json 若是合法 JSON 但非对象（如 `[1,2]`）旧实现原样返回该 list，消费方 `data.get("llm")` 会抛 `AttributeError`；现统一返回 `{}`。另 2 处行为不变 |
| 2 | per-session 锁映射归一 | 新增 `foundation/utils/locks.py::KeyedLockMap`（L4 通用技术件）；`SessionLockMap` 改为继承、`_CompactLockMap` 删除 | 不变（同属性名 `_locks`/`_meta_lock`、同 get/clear 语义） |
| 3 | 通用基类自身修 | `Registry.restricted()` 改用 `copy.copy(self)` 保留子类类型，并**逐个拷贝容器属性**（`dict/list/set`）避免副本与原对象共享可变状态；docstring 订正为实测事实 | 新增：子类化后 `restricted()` 返回**子类**（此前返回基类）；副本的容器属性与原对象**不共享**（此前硬编码 `Registry()` 时虽不共享，但也丢了子类属性） |

**为什么锁映射落 L4**：`kernel/agent/compact/core.py` 依赖 `kernel/session/state/cache.py` 会**成环**——`agent.compact.core` → `kernel.session`(包 `__init__`) → `session.service` → `kernel.agent.compact.core`（`service.py:1653` 正 import `_compact_locks`）⇒ **模块级 import 环**，会被 `check_kernel_scc.py` 硬拦。放 L4（`foundation/utils/`）两侧均合法下行依赖，无环。

**L4 放 `SessionId` 类名词有先例**：`foundation/utils/ids.py` 已定义 `SessionId`/`AttemptId`，L4 并非禁止领域词。

## 4. 明确不做（附理由，避免以后重复讨论）

| 项 | 理由 |
|---|---|
| 把 12 个手搓注册表迁到通用 `Registry[T]` | 各家要的**不是同一件事**（实例缓存 / 二级索引 / 依赖拓扑 / 工厂可调用对象）⇒ 迁移会把领域状态机塞进通用容器，收益为负（§2.2） |
| 删 4 个薄策略工厂 | 公开导出 + 测试直接引用，收益仅 8 行 ⇒ 破 API 不划算（§2.4） |
| 合并 `Projector` / `ToolRegistry` / `SessionService` 的同参构造点 | **实例化**不是**实现重复**（§2.6） |
| 合并 14 条字符串派发链 | 映射表**零重复**（§2.1） |
| 迁移 `SessionLockMap` 到 `kernel/agent/compact` | 会成环（§3） |

## 5. 验收标准

| # | 断言 |
|---|---|
| A1 | 「读 llm.json 成 dict」的**实现体全仓唯一**（在 `foundation/utils/io_utils.py`） |
| A2 | **3 处** `_read_llm_json` 都是**薄委托**（函数体仅一行转调） |
| A3 | 三个消费点行为一致：缺文件 / 坏 JSON / 非 dict → 均返回 `{}`（`llm_config_check` 原缺 `isinstance` 判定 ⇒ 本批**修复**，非 dict 不再抛 `AttributeError`） |
| A4 | per-session 锁映射**实现体全仓唯一**（在 `foundation/utils/locks.py`） |
| A5 | `SessionLockMap` 仍是 `kernel.session.state.cache` 的公开导出，`isinstance` 判定不受影响 |
| A6 | `_compact_locks` 模块级名字保留（`compact/loop_compaction.py`、`session/service.py` 两处 import 不动） |
| A7 | `Registry.restricted()` 对子类返回**子类**（类型不丢），且副本的**容器属性与原对象不共享**（实测：改副本的 `_cache` 不影响原对象） |
| A8 | `Registry` 的 docstring 不再声称替换了未替换的注册表 |
| A9 | 全量 pytest 0 failed；`ruff check src` 干净；arch 门禁与 `check_doc_code_refs` 无新增漂移 |

## 6. 遗留

- **通用基类零消费者**：本批只修它自身缺陷，未迁移任何注册表。若将来要推它进生产代码，需先决定「哪些注册表真的只要 register/get」（§2.2 表末行），而不是全量推。
- **4 个薄策略工厂**：保留为公开 API 间接层。
- **`apps/scheduled_research/store.py` 用 `Lock` 而非 `RLock`**（上一轮 survey §3.2 已记）：当前不嵌套调用所以不锁死，一旦 `@synchronized` 方法互相调用即自锁 —— 与本批无关，另行处置。

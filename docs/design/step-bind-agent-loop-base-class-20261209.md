# Step 族 `bind_agent_loop` 样板收敛（2026-12-09）

> **性质**：**实施设计**（方案先行，R-014）。来源：[code-reuse-and-class-refactoring-survey-20261209.md](./code-reuse-and-class-refactoring-survey-20261209.md) §4.1 的顺位 1。
> **基线**：commit `6a4b8718`（survey §1 的体量基线）。
> **行为不变**：本批只把同一段样板从 8 个类收进 1 个 mixin，**不改任何运行时语义**。

---

## 1. 改什么

**基线实测**：8 个 step 类**逐字**写着同一段样板 ——

```python
def __init__(self) -> None:
    self._loop: Any = None

def bind_agent_loop(self, agent_loop: Any) -> None:
    self._loop = agent_loop
```

| # | 类 | 文件 | 基线继承 |
|---|---|---|---|
| 1 | `DefaultCompactionStep` | `kernel/agent/strategy/steps/compaction.py` | `StepHandler` |
| 2 | `DefaultFinalizationStep` | `kernel/agent/strategy/steps/finalization.py` | `StepHandler` |
| 3 | `DefaultLLMCallStep` | `kernel/agent/strategy/steps/llm_call.py` | `StepHandler` |
| 4 | `DefaultPreRunStep` | `kernel/agent/strategy/steps/pre_run.py` | `StepHandler` |
| 5 | `DefaultToolExecutionStep` | `kernel/agent/strategy/steps/tool_execution.py` | `StepHandler` |
| 6 | `NoOpCompactionStep` | `kernel/agent/strategy/custom_steps.py` | `StepHandler` |
| 7 | `DefaultProgressStep` | `kernel/agent/strategy/steps/progress.py` | **无基类**（鸭子类型） |
| 8 | `DefaultResilienceStep` | `kernel/agent/strategy/steps/resilience.py` | **无基类**（鸭子类型） |

**做法**：新增 mixin `AgentLoopBound`（放 `kernel/agent/_core_types.py`，与 `StepHandler` 同居）——

```python
class AgentLoopBound:
    _loop: Any = None

    def bind_agent_loop(self, agent_loop: Any) -> None:
        self._loop = agent_loop
```

- `StepHandler` 继承它 → 6 个执行型子类**只删样板**，类声明不动；
- 7 / 8 两个鸭子类型类**改为继承 mixin**（类声明改一行）→ 判定型也拿到同一份实现。

**为什么 mixin 独立于 `StepHandler`**：绑定协议与 step 的**形状**正交 —— 执行型（`handle(input, ctx)`）与判定型（`evaluate` / `record_hash` / `is_open`）两族都要绑定，但两族基类不同。只放 `StepHandler` 上只能覆盖执行型，判定型仍要各抄一份。

## 2. 为什么这么做

- **同一段逻辑被抄了 8 遍**（survey §2 实测：`__init__` + `bind_agent_loop` 各 8 份逐字相同）——这是本仓唯一够得上「真重复」的样板类。
- **加**能力到基类而非在无类处硬造类：`AgentLoopBound` 是**协议载体**，不是业务基类，不引入继承耦合。
- 与既有裁决一致：`config-domain-classification-20261208.md` §3.1 已实测否决「facade 直接继承」（dataclass 字段静默丢失、`__post_init__` 互相遮蔽）⇒ 本批**不做多继承 facade**，只加一层 mixin。

## 3. 影响面

| 面 | 变化 |
|---|---|
| **绑定语义** | 不变：`_loop` 默认 `None`；`bind_agent_loop(loop)` 覆盖式、可重复调用 |
| **绑定调用方** | 不变：`loop/core.py::_inject_agent_loop` 走 9 槽位、`policy/modes.py` 走 4 槽位，都是 `getattr(step, "bind_agent_loop", None)` + `callable()` 鸭子判定 |
| **`_loop` 读取方** | 不变：8 个类的 `handle` / `record_hash` / `is_open` 读 `self._loop`，语义逐字保留 |
| **可绑定面（有意扩大）** | `StepHandler` 的所有子类现在**都**可绑定 —— 含 `ClaimValidationFinalizationStep` / `NoOpToolExecutionStep`（validator / minimal 策略槽位）。二者**不读 `_loop`** ⇒ 绑定只是多写一个属性，**无功能影响**；换来的是「执行型 step 统一可绑定」的一致性 |
| **判定型 4 槽** | `stop` = `BudgetStopStep`（用 `_agent_loop` 而非 `_loop`，**不在本批范围**）、`continuation` = `DefaultContinuationStep`（无绑定方法，**不受影响**） |
| **`_core_types.py::Pipeline`** | 继承 `StepHandler` ⇒ 同样获得 `_loop` 默认值与 `bind_agent_loop`；它不读 `_loop`，且不 `super().__init__()` ⇒ 类属性默认值保证 `_loop` 一定可读 |
| **层方向** | 不变：mixin 与 8 个类**全在 L3 `kernel/`**，无跨层引用 |

## 4. 验收标准

| # | 断言 | 从 | 到 |
|---|---|---|---|
| A1 | `tests/test_agent_loop_strategy_wiring.py` | 绿 | **绿**（绑定往返不变） |
| A2 | `tests/test_loop_strategy_abstraction.py` 的 9 对 Protocol 判定 | 绿 | **绿**（`isinstance` 按方法存在性判定，加基类不影响） |
| A3 | `tests/test_deciders.py::test_deciders_for_binds_progress_window`（断言 `np._step._loop is loop`） | 绿 | **绿** |
| A4 | `tests/test_core_types.py` | 绿 | **绿** |
| A5 | **新增**：`AgentLoopBound` 提供 `bind_agent_loop`，8 个类**不再各自定义**（AST 断言「样板本体只剩 1 份」） | 无 | **绿** |
| A6 | **新增**：8 个类绑定后可读写 `_loop`，未绑定时为 `None`；重复绑定覆盖；实例互不共享 | 无 | **绿** |
| A7 | 全量 pytest | 0 failed | **见 §7.1**（2 failed 为**既存**，已隔离归因） |
| A8 | `ruff check src` | 0 | **0** |
| A9 | 架构图 / 框架数字同步 | 一致 | **见 §7.3**（被脏树护栏拦住，按仓内顺序在提交后回写） |

## 5. 回滚方式

单文件级可逆：

1. 回滚 `kernel/agent/_core_types.py`（mixin + `StepHandler` 继承）⇒ 立即回到迁移前形态；
2. 或 `git revert` 本批单个 commit。

**没有删除任何东西**（R-020：删除排末位）——本批只把重复实现**上移**到基类，8 个类的对外行为与属性名一字未改。

## 6. 明确不做

- **不改** `BudgetStopStep`（`steps/stop.py`）：它的 `bind_agent_loop` 存的是 `_agent_loop`（另一个名字），且 `_resolve` 读 `_strategy.config` —— **语义不同**，不是同一段样板。
- **不改** `DefaultContinuationStep`：无绑定方法，判定型 no-op。
- **不改** `engine_adapters.py` 的 7 个 `__init__(self, loop)`：survey §4.2 标为「形态待议」，**不是同一段样板**（构造期注入 vs 后置绑定），不在本批。
- **不碰** `bare.py` 的 4 个 no-op 判定型 step：它们连 `_loop` 都没有。
- **不合并** `StepHandler` 与判定型 Protocol（`strategy/protocol.py`）：两族形状不同，合并是另一件事。

## 7. 实测回填（2026-12-09 实施后）

> R-012 §4.3：批次完成后回填实测数字，与预计并列。

### 7.1 验收结果

| # | 断言 | 实测 |
|---|---|---|
| A1 | `tests/test_agent_loop_strategy_wiring.py` | ✅ **8 passed** |
| A2 | `tests/test_loop_strategy_abstraction.py`（含 9 对 Protocol 判定） | ✅ **21 passed** |
| A3 | `tests/test_deciders.py`（含 `test_deciders_for_binds_progress_window`） | ✅ **24 passed** |
| A4 | `tests/test_core_types.py` | ✅ **17 passed** |
| A5 | **新增** `tests/test_step_bind_agent_loop.py` —— 样板本体全仓唯一 | ✅ **passed** |
| A6 | **新增** —— 8 个类绑定后可读写、未绑定为 `None`、重复绑定覆盖、实例互不共享 | ✅ **passed** |
| A7 | 全量 pytest（`-n 12 --dist loadgroup`） | ⚠️ **9,916 passed / 185 skipped / 14 xfailed / 2 failed**（127s）；2 failed 见 §7.3 |
| A8 | `ruff check src` | ✅ **All checks passed** |
| A9 | 架构图 / 框架数字同步 | ⚠️ **被脏树护栏拦住**，见 §7.3 |

### 7.2 改动面（实测）

| 项 | 实测 |
|---|---|
| 新增 mixin | `kernel/agent/_core_types.py::AgentLoopBound`（`_loop` 类属性 + `bind_agent_loop`） |
| 样板实现份数 | **8 → 1**（AST 断言锁死，见 `tests/test_step_bind_agent_loop.py`） |
| 删除样板 | 6 个执行型子类各删 5 行；2 个判定型各删 5 行且类声明改为继承 mixin |
| 新增测试 | `tests/test_step_bind_agent_loop.py` —— **31 用例**（样板唯一性 4 + 绑定行为 25 + 未波及槽位 2） |
| 层方向 | 全部在 L3 `kernel/`，无跨层引用 |
| 运行时行为 | **不变** —— `_loop` 默认 `None`；`bind_agent_loop` 覆盖式、可重复调用 |

### 7.3 架构图 / 框架数字：漂移归属与为何本批不回写

改了 `src/` 行数 ⇒ 架构图与框架文档上的体量数字随之漂移。当前**三个**门禁红，逐个归因（隔离方法：在 `git worktree` 检出的 **HEAD 干净树**上单独跑同一门禁 —— HEAD 不含本批改动）：

| 门禁 | 在 HEAD 干净树 | 现在 | 归因 |
|---|---|---|---|
| `tests/test_scripts_arch.py::test_framework_numbers_real_repo_consistent` | ❌ **红** | ❌ 红 | **既存**：并行会话此前提交的 `src/` 改动造成，**非本批引入** |
| `tests/test_scripts_arch.py::test_architecture_diagram_matches_code` | ❌ **红** | ❌ 红 | **既存**：同上（HEAD 干净树实测总计 107,584 行 vs 图上 107,605） |
| `scripts/arch/check_cluster_counts.py`（batch_gate 第 16 步） | ✅ **绿** | ❌ **红** | **本批引入**：我在 `agent/strategy/` 删了样板行（`agent/loop+strategy` 子框 6,852 → 6,801 行）、在 `agent/_core_types.py` 加了 mixin（`agent` 其余子框 17,997 → 18,027 行） |

**本批不回写的理由**：回写脚本（`scripts/arch/sync_architecture_diagram.py --write`、`check_framework_numbers.py --write`）**按设计拒绝在 `src/` 脏时写入**（「写入的数字会包含这些**未提交**的改动，与提交树口径不一致」）。当前 `src/` 脏文件除本批 9 个外，还有**并行会话的在途改动**（`interfaces/api/authz.py`、`routers/admin_users.py`、`routers/auth.py`、`routers/web_session.py`）——此时回写会把**别人未提交的行数**也烙进图里，正是那道护栏要防的事。

**正确顺序**（`.rules/rules.md` §2.4 提交前清单）：

1. 先提交本批 `src/` + 测试改动；
2. 待并行会话的 `src/` 改动落地、`src/` 干净后，跑 `sync_architecture_diagram.py --write` 与 `check_framework_numbers.py --write`；
3. 重跑 `check_cluster_counts.py` 与 `tests/test_scripts_arch.py`，三项转绿后再提交架构图与框架文档。

**未做**：提交（按仓内纪律 commit 需用户确认，且当前 `src/` 混有他人未提交改动，贸然提交会把别人的在途改动一起带上）。


**本批不回写的理由**：回写脚本（`scripts/arch/sync_architecture_diagram.py --write`、`check_framework_numbers.py --write`）**按设计拒绝在 `src/` 脏时写入**（「写入的数字会包含这些**未提交**的改动，与提交树口径不一致」）。当前 `src/` 脏文件除本批 9 个外，还有**并行会话的在途改动**（`interfaces/api/authz.py`、`routers/admin_users.py`、`routers/auth.py`、`routers/web_session.py`）。

**正确顺序**（`.rules/rules.md` §2.4）：

1. 先提交本批 `src/` + 测试改动；
2. 待并行会话的 `src/` 改动落地、`src/` 干净后，跑 `sync_architecture_diagram.py --write` 与 `check_framework_numbers.py --write`；
3. 再提交架构图与框架文档。

**未做**：提交（按仓内纪律 commit 需用户确认，且当前 `src/` 混有他人未提交改动）。

### 7.4 一处被实测证伪的初稿断言（已修正）

survey 初稿写「`hanging_events` 的 conn 置 `None` 后**可重开**」—— **错**。实测 `hasattr(store, "_get_conn")` 为 **False**：该类**根本没有 `_get_conn` 方法**，注释在撒谎。close 之后调 `report()` / `list_recent()` / `count_since()` 会抛 `AttributeError: 'NoneType' object has no attribute 'execute'`，而这三个方法的兜底只写了 `except sqlite3.Error`，**接不住 AttributeError**。

已在本仓另一份文档 [code-reuse-and-class-refactoring-survey-20261209.md](./code-reuse-and-class-refactoring-survey-20261209.md) §3.2 记录该契约缺口（本批**未修**——它属于 §3.2 的 store 生命周期基类议题，不是本批范围）。

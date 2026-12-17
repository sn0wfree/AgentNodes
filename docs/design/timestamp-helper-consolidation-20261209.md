# A 类时间戳 helper 收敛到 `now_iso`（2026-12-09）

> **性质**：**实施设计**（方案先行，R-014）。来源：[code-reuse-and-class-refactoring-survey-20261209.md](./code-reuse-and-class-refactoring-survey-20261209.md) §3.1 的顺位 2。
> **基线**：commit `6a4b8718`（survey §1 的体量基线）。
> **行为不变**：本批只把**同一份实现**从 4 个模块收进 1 个公共件，**不改变任何时间戳的输出格式**。

---

## 1. 改什么

survey §3.1 把仓内 10 处时间戳 helper 切成**三种语义**，只有 A 类可以合：

| 语义 | 实现 | 处置 |
|---|---|---|
| **A. tz-aware ISO（微秒）** | `datetime.now(timezone.utc).isoformat()` | ✅ **本批收敛**：5 处 → 1 处公共件 |
| **B. 秒级 + Z 后缀** | `.replace(microsecond=0).isoformat().replace("+00:00","Z")` | ❌ 不动（事件 schema 的一部分） |
| **C. naive（无 tzinfo）** | `datetime.now(timezone.utc).replace(tzinfo=None).isoformat()` | ❌ 不动（与旧实现逐字节兼容的不变量） |

**A 类 5 处的现状与改法**：

| # | 位置 | 现状 | 改后 |
|---|---|---|---|
| 1 | `foundation/storage/sqlite.py` `now_iso` | **已是公共件**（`apps/goal/store.py` 已在 import 它，11 处调用） | **定义不动**，仅补 docstring 说明公共身份 |
| 2 | `kernel/session/models.py` `_utc_now_iso` | 本地实现 + 7 处调用 | 调用点改用 `now_iso`；**保留 `def` 委托**（见 §2.1） |
| 3 | `kernel/session/store.py` `_utc_now_iso` | 本地实现 + 1 处调用 | 同上 |
| 4 | `kernel/workflow/store.py` `_now` | 本地实现 + 5 处调用 | **删定义**，5 处调用改用 `now_iso` |
| 5 | `foundation/llm/model_catalog.py` `_now_iso` | 本地实现 + 2 处调用 | **删定义**，2 处调用改用 `now_iso` |

改后 A 类的**实现体在全仓只剩 1 份**（`foundation/storage/sqlite.py` 的 `now_iso`），其余 4 处都变成**引用**而不是**复制**。

## 2. 为什么是这么改（关键约束）

### 2.1 契约测试钉死了名字与归属 —— 不能简单删掉改名

`tests/test_session_kernel_migration.py` 对会话内核迁移有三条**同源契约**断言：

| 断言 | 内容 | 对本批的约束 |
|---|---|---|
| `test_shim_reexports_same_objects` | `kernel.session.models._utc_now_iso` 与 `interfaces.api.session.models._utc_now_iso` **必须是同一个对象** | 垫片 `interfaces/api/session/models.py` 必须继续从 kernel 侧转出这个名字 |
| `test_symbols_belong_to_kernel_module` | 可调用符号的 `__module__` **必须以 `agentnodes.kernel.session` 开头** | ⚠️ **不能**把 `_utc_now_iso` 直接别名成 `foundation.storage.sqlite.now_iso` —— 那样 `__module__` 会变成 `agentnodes.foundation.storage.sqlite`，**测试变红** |
| `test_every_top_level_name_is_reexported` | kernel 模块**自己定义的每个顶层名字**（含私有名）垫片都必须转出 | `models.py` / `store.py` 里的 `_utc_now_iso` 必须继续是 **`def` 定义的顶层函数** |

⇒ **做法**：在 `kernel/session/models.py` 与 `kernel/session/store.py` 保留 `_utc_now_iso` 这个 **`def` 委托**（函数体 `return now_iso()`），而不是别名、不是删除。

`__module__` 仍是 `agentnodes.kernel.session.models` ✅，与垫片仍是同一对象 ✅，而**实现**已收敛到公共件 ✅。这与本仓既有的「垫片 = re-export 同源对象」惯例一致（见 `docs/design/session-lifecycle-kernel-migration-20261116.md`）。

### 2.2 `interfaces/api/session/service.py` 那份是 **naive 版**，不能碰

三个垫片里各有一份 `_utc_now_iso`，语义**不同**：

| 垫片 | 指向 | 语义 |
|---|---|---|
| `interfaces/api/session/models.py` | `kernel/session/models.py` | tz-aware（A 类） |
| `interfaces/api/session/store.py` | `kernel/session/store.py` | tz-aware（A 类） |
| `interfaces/api/session/service.py` | `kernel/session/service.py` | **naive（C 类）** —— 与旧实现逐字节兼容的不变量 |

⇒ 本批**只动前两个**，**`kernel/session/service.py` 的 naive 实现原样保留**，它的垫片指向也不动。

### 2.3 B 类 4 处不动

`kernel/evolution/genome_proposals.py`、`kernel/evolution/proposal_service.py`、`kernel/orchestration/genome_version.py`、`kernel/orchestration/ticket.py` 的 `_now_iso` 输出**秒级 + `Z` 后缀**，其中 `ticket.py` 的 docstring 明写「matches event schema」——改成 A 类会**改变已落库数据的时间戳格式**，那是数据迁移问题，不是重构问题。

### 2.4 层方向

| 引用方 | 被引方 | 方向 |
|---|---|---|
| `kernel/session/models.py`、`kernel/session/store.py`、`kernel/workflow/store.py`（L3） | `foundation/storage/sqlite.py`（L4） | ✅ 合法向下 |
| `foundation/llm/model_catalog.py`（L4） | `foundation/storage/sqlite.py`（L4） | ✅ 同层引用，不构成上行违规；仓内已有先例（`foundation/observability/hanging_events.py`、`foundation/observability/logging_setup.py` 均 import `foundation.storage.sqlite`） |

### 2.5 pandas 拖入：**修根因**，而不是搬家或接受副作用

**发现**：本批让 4 个模块开始 `from agentnodes.foundation.storage.sqlite import now_iso`。而 `foundation.storage` 包的 `__init__.py` 会 re-export `data_store`，后者**顶层 `import pandas as pd`** ⇒ pandas 被拖进导入链。

**实测（HEAD 干净树 → 改后）**：

| 模块 | HEAD | 改后（未修根因） | 修根因后 |
|---|---|---|---|
| `foundation.llm.model_catalog` | 0.410s / **不拖** | 0.649s / **拖** | **0.311s / 不拖** ✅ |
| `kernel.workflow.store` | 0.085s / **不拖** | 0.467s / **拖** | **0.066s / 不拖** ✅ |
| `kernel.session.models` | 1.081s / 拖 | 0.655s / 拖 | **0.337s / 不拖** ✅ |
| `foundation.storage.sqlite` | 0.577s / 拖 | — | **0.055s / 不拖** ✅ |

**根因不是「时间戳 helper 住错了模块」，而是 `data_store.py` 的 pandas 只用于类型注解却顶层导入**——该文件有 `from __future__ import annotations`（注解运行期不求值），pandas **运行期根本不需要**。

**做法**：把 `data_store.py` 的 `import pandas as pd` 移进 `if TYPE_CHECKING:` 块。**不新增模块、不搬家公共件、不改任何运行时行为**。

**为什么不动公共件位置**：survey §3.1 已裁决公共件位置，且 `apps/goal/store.py` 已在 import `now_iso`（11 处调用，零改动）；搬到 `foundation/utils/` 会凭空多一层「新公共件 + 再导出」，且**解决不了根因**（pandas 是被 `data_store` 拖进来的，与 `now_iso` 住哪无关）。修根因后 4 个模块**全部不拖 pandas**，比 HEAD 基线还快。

**副作用（如实记录）**：`DataStore` Protocol 的 `pd.DataFrame` 注解在运行期是字符串，**`typing.get_type_hints(DataStore.<方法>)` 从此会抛 `NameError`**（`pd` 只在类型检查期存在）。

已 grep **全仓**（含 `tests/`、`apps/`、`testcase/`）确认无任何代码对 `DataStore` 求值注解：命中 `get_type_hints` 的只有 `kernel/agent/tools/core.py`（对 `tool.execute`）与 `tests/test_undefined_name_regression.py`（对 `_isolation_worker`），**都与本 Protocol 无关**。`isinstance` 判定也不受影响——`runtime_checkable` Protocol 只检查方法是否存在，不求值注解（`tests/test_tools_capability.py::test_data_store_is_protocol_compatible` 实证通过）。

## 3. 影响面

| 面 | 变化 |
|---|---|
| **时间戳输出格式** | **完全不变**：A 类全部仍是 `datetime.now(timezone.utc).isoformat()`（tz-aware、微秒精度、`+00:00` 后缀） |
| **B / C 类** | **不变**：B 类 4 处、C 类 1 处实现体与调用点全部不动 |
| **`kernel/session/models.py`** | 新增 `from agentnodes.foundation.storage.sqlite import now_iso`；删 `from datetime import datetime, timezone`（该文件除 helper 外无其它 datetime 用法）；7 处调用改用 `now_iso`；保留 `_utc_now_iso` 委托 |
| **`kernel/session/store.py`** | 同上；1 处调用改用 `now_iso` |
| **`kernel/workflow/store.py`** | 删 `_now` 定义与 `datetime` import；5 处调用改用 `now_iso` |
| **`foundation/llm/model_catalog.py`** | 删 `_now_iso` 定义；2 处调用改用 `now_iso`；**`datetime` import 保留**（同文件另有两处 `datetime.fromisoformat` / `datetime.now(timezone.utc)` 在用） |
| **`foundation/storage/data_store.py`** | `import pandas as pd` 移进 `if TYPE_CHECKING:` 块（pandas 仅用于类型注解，运行期不需要）——**消除本批引入的 pandas 拖入**（见 §2.5） |
| **4 个垫片** | **不动**：`kernel/session/__init__.py`、`interfaces/api/session/{models,store,service}.py` 的 `_utc_now_iso` 名字、`__all__`、指向对象全部原样 |
| **公共件消费方** | `apps/goal/store.py` 已 import `now_iso`（11 处调用），**零改动**（`kernel/orchestration/ticket_store.py` import 的是同模块的其它 helper，**不含** `now_iso`） |
| **层方向** | 不变（见 §2.4） |

## 4. 验收标准

| # | 断言 | 手段 |
|---|---|---|
| A1 | A 类实现体在全仓**只剩 1 份** | 新增 `tests/test_timestamp_helper_consolidation.py` 的 AST 断言 |
| A2 | B 类 4 处**仍在原地**且仍是秒级 + `Z` | 同上（按文件断言，不做全局计数） |
| A3 | C 类 1 处**仍在原地**且仍是 naive | 同上 |
| A4 | 4 个垫片的 `_utc_now_iso` 仍在 `__all__` 且与 kernel 侧同一对象 | 契约测试 + 新测试 |
| A5 | `_utc_now_iso.__module__` 仍以 `agentnodes.kernel.session` 开头 | 契约测试（既有）+ 新测试 |
| A6 | naive 版与 tz-aware 版**仍可区分**（`service.py` 那份不带 `+00:00`） | 新测试 |
| A7 | 4 个模块引用的 `now_iso` **是同一对象**（引用而非复制） | 新测试 |
| A8 | `now_iso()` 输出可被 `datetime.fromisoformat` 解析且 tzinfo 为 UTC | 新测试 |
| A9 | 既有契约测试 `tests/test_session_kernel_migration.py` 全绿 | pytest |
| A10 | 全量 pytest 0 failed；`ruff check src` 干净 | R-007 三件套 |

## 5. 回滚

本批**不删任何文件**、不改任何公共 API 名字，回滚 = `git checkout` 这 4 个 `src/` 文件 + 删新增测试文件。无需数据迁移、无需兼容期。

## 6. 实测回填

> 全部数字在改动落地后实测取得（`pytest` / `ruff` / 导入链计时脚本 / `git worktree` 隔离基线）。

### 6.1 收敛效果

| 项 | 改前 | 改后 |
|---|---|---|
| **A 类实现体份数**（全仓 AST 扫描） | **5** | **1**（`foundation/storage/sqlite.py::now_iso`） |
| **A 类调用方** | 各持一份本地实现 | 4 个模块**引用同一对象**（实测 `is` 恒等） |
| **B 类 / C 类** | 4 处 / 1 处 | **4 处 / 1 处，零改动** |
| **引用公共件 `now_iso` 的代码点**（排除 import、docstring、定义本身） | **11 处**（全部在 `apps/goal/store.py` 的 `now_iso()` 调用） | **28 处** = 24 处 `now_iso()` 调用（goal store 11 / session models 4 / session store 2 / workflow store 5 / model catalog 2）+ 4 处 `field(default_factory=now_iso)`（session models 的字段默认工厂） |

### 6.2 测试

| 项 | 实测值 |
|---|---|
| 新增测试文件 | `tests/test_timestamp_helper_consolidation.py`（**17 用例**） |
| 新增用例覆盖 | A 类唯一性 / 4 个消费方无本地副本 / 4 方同一对象 / B 类 4 处仍在原地 / B 类未混入公共件 / C 类仍 naive / 三份 `_utc_now_iso` 语义未压平 / 4 垫片仍在 `__all__` / kernel 归属未被压平 / 输出格式不变 |
| 既有契约测试 | `tests/test_session_kernel_migration.py` **50 passed**（未改动即绿） |
| 定向测试（本批 + 相关模块） | **174 passed** / 4 skipped |
| **全量 pytest**（最终复跑） | **9,933 passed** / 185 skipped / 14 xfailed / **2 failed**（2 项逐个归因见 §6.4） |
| `ruff check src` | **All checks passed** |
| `check_doc_links.py` | 1,009 链接可达（579 份 md） |
| `check_dangling_imports.py` | 0 悬空 |
| `test_layer_matrix.py` | 2 passed（层棘轮未退） |
| `gene_locus_inventory.py --check` | locus 集合未变 |

### 6.3 导入链（pandas 拖入 —— 见 §2.5）

| 模块 | HEAD 干净树 | 本批落地后 |
|---|---|---|
| `foundation.llm.model_catalog` | 0.410s / **不拖 pandas** | **0.311s / 不拖** ✅ |
| `kernel.workflow.store` | 0.085s / **不拖 pandas** | **0.066s / 不拖** ✅ |
| `kernel.session.models` | 1.081s / 拖 pandas | **0.337s / 不拖** ✅ |
| `foundation.storage.sqlite` | 0.577s / 拖 pandas | **0.055s / 不拖** ✅ |

修 `data_store.py` 的 `TYPE_CHECKING` 导入后，**4 个模块全部不再拖 pandas**，比 HEAD 基线还快。

### 6.4 门禁失败逐项归因（`git worktree` 隔离基线）

**方法**：`git worktree add <路径> HEAD --detach` 检出 HEAD 干净树，在该树上单独跑同一门禁 —— HEAD 就红 = **既存**，HEAD 绿、现在红 = **本批引入**。

> ⚠️ **隔离方法学警告（本批实测踩到，务必照做）**：本仓 `agentnodes` 是 **editable 安装**（`pip show agentnodes` → 0.7.0），因此在 worktree 里直接跑 `pytest`，被测代码 **import 的是主仓的 `src/`**，不是 worktree 自己的 —— 实测 `agentnodes.__file__` 指向 `D:\Github\AgentNodes\src\agentnodes\__init__.py`。
> - **脚本类门禁**（`check_framework_numbers.py` / `check_cluster_counts.py` / `sync_architecture_diagram.py`）的 `ROOT = Path(__file__).resolve().parents[2]`，**按脚本自身位置解析** ⇒ 在 worktree 里跑就是真隔离（本文的层体量/簇计数数字由此得出，**有效**）。
> - **包级测试**（import `agentnodes` 的用例）必须加 `$env:PYTHONPATH='<worktree>\src'` 才是真隔离 ⇒ 下表的 `claim_validation` 归因就是这样才查准的。

| 门禁 | HEAD 干净树 | 当前工作树 | 归因 |
|---|---|---|---|
| `test_framework_numbers_real_repo_consistent` | ❌ 红（L1 23,656 vs 23,666；合计 107,555 vs 107,565） | ❌ 红（L3 -7、L4 +9） | **既存**（HEAD 已红）。本批净影响：L3 **+14 行**、L4 **+9 行**（在 HEAD 干净树叠加本批 6 文件实测） |
| `test_architecture_diagram_matches_code` | ❌ 红 | ❌ 红 | **既存**（HEAD 已红） |
| `check_cluster_counts.py` | ✅ 绿 | ❌ 红 4 处 | **本批 2 处 + 非本批 2 处**。**隔离测量**（HEAD 干净树叠加本批 6 文件）：只红 `session` 9,062→9,079（**+17**）与 `workflow` 3,311→3,308（**-3**）⇒ 这 2 处**属本批**；`agent/loop+strategy` 6,852→**6,800**、`agent 其余` 17,997→18,027 在只叠加本批文件时**不红** ⇒ 属**上一批**（Step 族）＋并行会话在途改动（`custom_steps.py` 的 numstat 在本次会话期间从 `0/6` 变为 `13/20` ⇒ 该子框数字在会话中途从 6,801 变为 6,800） |
| `check_doc_code_refs.py` | ✅ 绿 | ❌ 红 1 处 | **非本批**：`docs/design/minimax-bunny-ai-butler-pattern-research-20261209.md:179` 引用 `swarm/types.py:88`，该符号实际在第 85 行 —— 属**并行会话**在途新文档的引用错误，`kernel/swarm/types.py` 本批未动 |
| `test_loop_strategy_three_presets.py::test_claim_validation_step_marks_metadata` | ✅ 绿（真隔离后 **2 passed**） | ⚠️ **中途一度红，最终复跑未复现** | **非本批**：并行会话在本次会话期间把 `custom_steps.py` 的 `ClaimValidationFinalizationStep.handle` 改成 `async def`，而该测试仍**同步**调用 `step.handle(...)` ⇒ 拿到 coroutine；随后该会话又把它改回同步 ⇒ 最终复跑通过。**决定性验证**：在 HEAD 干净树上**只**叠加我上一批的 Step 族改动（删 `NoOpCompactionStep` 的 `__init__`+`bind_agent_loop` 样板）后该用例**通过** ⇒ 与我的改动无关 |
| `test_scripts_arch.py::test_sync_check_mode_still_reports_when_src_dirty` | ❌ 红（**间歇**：3 轮里 run1 红、run2/run3 绿） | ❌ 红 | **非本批（既存 flaky）**：同文件 `test_architecture_diagram_write_is_idempotent` 只 monkeypatch 了 `_dirty_src_files` 却**写真实的 `docs/architecture-diagram.html`**（`finally` 才还原）⇒ xdist 另一 worker 可能在写入窗口内读到「已刷新」的图，`main()` 与随后的 `check()` 得到相反结论（`rc=1 期望 0`）。在 HEAD 干净树（真隔离）重复 3 轮复现同样的间歇性 ⇒ **既存**，非本批引入 |

> **`batch_gate.cmd` 19 步的判定**：16 步 OK、**3 步红** —— 第 9 步（框架数字）、第 16 步（簇内计数）、第 17 步（文档引用），逐项归因见上表。三步均**非本批代码缺陷**：第 9/16 步的根因是「架构图数字未回写」，第 17 步是**他人**在途文档的引用错误（已另提卡）。
> 注：第 17 步在本批修复了 survey 自身的行号漂移后，**只剩他人那 1 处**。

> **架构图 / 框架数字本批未回写**：`sync_architecture_diagram.py --write` 与 `check_framework_numbers.py --write` 按设计**在 `src/` 有未提交改动时拒绝写入**（实测口径取自当前工作树，写入会把并行会话的在途改动一并固化）。`src/` 现含本批 + 上一批 + 并行会话三方改动 ⇒ **需等并行会话落地、`src/` 干净后再统一回写**。

## 7. 遗留与后续

- **B 类 4 处**仍是各自一份实现。若将来要统一，属于**已落库数据的时间戳格式迁移**（需数据迁移方案 + 兼容期），不在复用重构范畴。
- **C 类 1 处**（`kernel/session/service.py`）受「与旧实现逐字节相同」的不变量约束，解锁该不变量需要单独决策。
- **5 处内联 `datetime.now(timezone.utc).isoformat()`**（`apps/goal/workflow.py`、`apps/goal/cli.py`、`interfaces/api/composition.py`、`kernel/session/db.py`）是**内联调用**而非 helper 定义，不在本批「5 处 helper」范围内；后续可统一改引公共件。
- **架构图 / 框架数字回写**：待 `src/` 干净后统一执行（见 §6.4）。

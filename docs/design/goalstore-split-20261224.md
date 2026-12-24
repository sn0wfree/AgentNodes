# GoalStore 拆分（2026-12-24）

> 性质：实施设计（先文档后代码，R-012）。承接结构/性能/认知负担评估报告的「低优先级候选 GoalStore」，
> 以及 `hotspot-module-splits-20261224.md` §6 的「未动」清单（该文 :119）。

## 1. 现状实测

报告口径：`GoalStore` 53 方法 / 1,742 行（评估报告当时的快照）；`hotspot-module-splits-20261224.md:119`
记为 53 方法 / 1,809 行。开工前 AST 实测（基线 `481e90ee`，树与远端 main `d0c955bc` 一致）：

- `src/agentnodes/apps/goal/store.py`：**1,809 行**，单类 `GoalStore`，**54 个方法体**
  （含 `__init__` / `close` / `__enter__` / `__exit__`；与报告 53 的 1 个差值是计数口径，**以 AST 为准**）。
- 按职责分组（方法数 / 行数，行数为方法定义跨度之和）：

| 职责 | 方法数 | 行数 | 代表方法（行数） |
|---|---|---|---|
| schema / 迁移 | 5 | 244 | `_init_db` 153 · `_migrate_user_id` 29 · `_migrate_p3b` 27 · `_resolve_session_owners` 23 · `_migrate_claims` 12 |
| 目标 CRUD / 入口 | 10 | 324 | `replace_goal` 146 · `update_goal` 63 · `list_goals` 36 · `delete_session_goals` 25 · `get_current_goal` 15 · `close` 15 · `__init__` 13 · `get_goal` 7 · `__enter__` 2 · `__exit__` 2 |
| 证据 / 快照 / 进度 | 15 | 306 | `append_evidence` 101 · `_compute_progress` 41 · `list_evidence` 28 · `get_current_snapshot_by_id` 22 · `list_criteria` 17 |
| 状态机 / 完成 / 用量 | 6 | 330 | `complete_lite` 95 · `update_status` 75 · `account_usage` 53 · `_on_goal_complete` 51 · `_validate_completion_audit` 32 · `_require_mutable_goal` 24 |
| AEGIS journal | 10 | 282 | `build_journal_context` 63 · `append_journal_entry` 53 · `fill_journal_attribution` 33 · `check_novelty` 30 |
| 行映射 | 5 | 102 | `_evidence_from_row` 31 · `_goal_from_row` 26 · `_journal_from_row` 21 |
| 子目标层级 | 3 | 82 | `decompose_goal` 51 · `list_parent_goals` 24 · `list_sub_goals` 7 |

**问题**：1,809 行里叠了 7 类职责——改状态机要越过 150 行 DDL、改 journal 要先翻 1,400 行；
schema 迁移、证据校验、完成审计、journal 上下文四套 SQL 风格互相干扰，读一处的上下文成本远高于单方法体量。

## 2. 方案取舍

- **A（采用）：`GoalStore` 仍是唯一公开门面，mixin + 纯函数模块按职责拆到同包 `apps/goal/`。**
  外部 `from agentnodes.apps.goal.store import GoalStore`、构造签名、公共与私有方法名/签名/行为/返回形状全部不变；
  调用点零改动。先例：PR #8 的 `CostGateMixin` / `LoopBudgetMixin`（mixin 顶部声明 host-surface 属性，跨类方法以 `Any` 标注）。
- **B（不采用）：组合式**（`self._journal = JournalRepo(conn)` 等）。会改内部调用链，并把
  `tests/test_goal_tail_defensive_paths.py` 的 3 处实例 monkeypatch 契约（`append_evidence` / `_get_evidence` / `get_goal`）
  变成隐式透传；收益只是形式上的依赖注入。
- **C（不采用）：只把 DDL 提成常量、其余留在类里。** 只减约 150 行（1,809→约 1,650），职责仍混在一个文件。

## 3. 目标模块划分（同包 `apps/goal/`，均 L2）

| 模块 | 内容 | 行数（预估） |
|---|---|---|
| `store.py`（保留） | `GoalStore(GoalEvidenceMixin, GoalLifecycleMixin, GoalJournalMixin)`：`__init__` / `close` / 上下文、目标 CRUD（`replace_goal` / `update_goal` / `get_goal` / `get_current_goal` / `list_goals` / `delete_session_goals`）、子目标（`decompose_goal` / `list_sub_goals` / `list_parent_goals`）、写守卫（`_require_mutable_goal` / `_validate_completion_audit`）、常量 `_CURRENT_STATUSES` / `_COMPLETION_RESULTS`、schema 与行映射的薄委托 | ≈ 540 |
| `store_schema.py`（新） | `SCHEMA_SQL` 建表 DDL + `init_schema(conn)` / `migrate_claims(conn)` / `migrate_p3b(conn)` / `migrate_user_id(conn)` / `resolve_session_owners()`；`GoalStore._init_db` / `_migrate_*` / `_resolve_session_owners` 保留薄委托 | ≈ 280 |
| `store_rows.py`（新） | 5 个行→模型纯函数 `goal_from_row` / `criterion_from_row` / `claim_from_row` / `evidence_from_row` / `journal_from_row`；`GoalStore._*_from_row` 保留同名静态方法转调 | ≈ 130 |
| `store_evidence.py`（新） | `GoalEvidenceMixin`：`list_criteria` / `list_claims` / `list_evidence` / `count_evidence` / `append_evidence` / `get_current_snapshot` / `get_goal_snapshot` / `get_current_snapshot_by_id` / `_verification_status` / `_artifact_hash_matches` / `_require_criterion` / `_require_claim` / `_get_evidence` / `_compute_progress` / `_update_progress` | ≈ 390 |
| `store_lifecycle.py`（新） | `GoalLifecycleMixin`：`update_status` / `complete_lite` / `_on_goal_complete` / `account_usage` | ≈ 350 |
| `store_journal.py`（新） | `GoalJournalMixin`：`append_journal_entry` / `fill_journal_attribution` / `fill_journal_prediction_outcome` / `list_journal_entries` / `get_latest_journal_entry` / `check_novelty` / `check_regression` / `archive_rejected_edit` / `build_journal_context` / `_journal_from_row` | ≈ 360 |

职责边界：
- **schema 只有 SQL 与迁移**，不持有状态；函数接收 `conn`，顺序 `init_schema` → `migrate_p3b` → `migrate_user_id` → `migrate_claims` 不变。
- **evidence**：条件/主张/证据读写、快照、证据校验（verification）与进度计算——「证据面」的内聚簇。
- **lifecycle**：状态迁移、完成（含 lite）、完成钩子、用量记账——「目标状态机」的内聚簇。
- **journal**：AEGIS 实验日志 CRUD、新颖性/回归检查、上下文构建——完全独立的一张表。
- **store.py**：构造/关闭、目标建档与查询、子目标层级、写守卫与完成审计（`_require_mutable_goal` 被 lifecycle 与 `update_goal` 共用，`_validate_completion_audit` 只服务 `update_status`）。

## 4. 必须保持的契约（为什么拆而不改行为）

1. **实例 monkeypatch 契约**（`tests/test_goal_tail_defensive_paths.py`）：
   - `monkeypatch.setattr(store, "append_evidence", ...)` 由 workflow_hook 外部调用，不变；
   - `monkeypatch.setattr(store, "_get_evidence", ...)` 后 `append_evidence` 必须经 `self._get_evidence(...)` 收尾；
   - `monkeypatch.setattr(store, "get_goal", flaky)` 时 `update_status` / `complete_lite` 的 `get_goal` 调用次数恰为 2
     （`_require_mutable_goal` 1 次 + 事务提交后重载 1 次），**不得新增 `self.get_goal` 调用**。
2. **类属性 / 类方法**：`GoalStore._artifact_hash_matches(path, hash)` 仍可静态调用（经 MRO 继承自 evidence mixin）；
   `GoalStore._verification_status` 内部改为 `GoalEvidenceMixin._artifact_hash_matches(...)`，不反向 import `store`；
   `store._conn`、`store._lock`、`store._update_progress(goal_id)` 保持可用（`@synchronized` 读 `self._lock`）。
3. **装饰器**：原有 `@synchronized` 全部保留（含 `list_goals` 内显式 `with self._lock`）；
   `update_status` / `complete_lite` 原本没有 `@synchronized`，保持不加。
4. **依赖方向**：新模块只依赖 `models` / `policy` / `store_utils` / `store_rows` / `foundation.storage.sqlite`，
   不 import `store.py`（无环）；`apps.hypothesis`、`apps.study.method.claims`、`kernel.session.state.memory_manager`
   的懒导入原位保留（`dangling-import: ok` 注释随行）。
5. **DDL 与迁移**：`SCHEMA_SQL` 字符串原样搬移；索引/列/表名一字不改；`user_version` 逻辑不变。
6. **异常口径**：`_resolve_session_owners` 与 `_on_goal_complete` 的 `except Exception` 原样保留
   （broad-except 锚 101 不变，`noqa: BLE001` 与理由随行搬迁）。
7. **文档行号**：结构搬移后 `docs/design/broad-except-classification-20261210.md` 等处的
   `apps/goal/store.py:NNN` 引用会漂移；以 `check_doc_code_refs.py` 输出为准手工重锚。
8. **不改的东西**：`testcase/golden/apps/goal/store.py`（归档快照）、`models.py`、`store_utils.py` 不动。

## 5. 验证

- 定向测试（本地）：`tests/test_goal_store.py`、`test_goal_store_workflow_contracts.py`、`test_goal_p3b.py`、
  `test_goal_tail_defensive_paths.py`、`test_goal_store_utils.py`、`test_goal_account_usage.py`、
  `test_goal_v2_session_decouple.py`、`test_goal_workflow*.py`、`test_goal_*.py` 全量 goal 域；全量 pytest 交 CI。
- 门禁：ruff（src + scripts/arch）、pyright errorCount ≤ 219、`check_complexity_baseline`（0）、
  `check_broad_except`（101）、`check_dangling_imports --layers`、`check_kernel_scc`、
  `check_semantics_placement`、`check_collect_anchor`（11,083，不新增测试则不变）、
  `check_doc_code_refs`、`check_doc_links`。
- 体量回填：先 src commit，再 `check_framework_numbers.py --write` / `sync_architecture_diagram.py --write` /
  `check_cluster_counts.py --write`，最后单独 docs commit（R-013）。
- 测试策略：纯搬移重构，不新增测试文件——现有 ~37 个 goal 域测试文件即行为契约；另用脚本核对
  `GoalStore` 方法集合拆前/拆后一致、`from agentnodes.apps.goal.store import GoalStore` 可导入。

## 6. 回滚

单笔 src commit（`refactor(goal): ...`），`git revert <sha>` 即回退；无 schema 变更、无数据迁移、无调用点改动。

## 7. 实测结果（回填）

（实施后回填：各模块行数与方法数、拆分前后 GoalStore 方法集合核对、定向测试数、门禁读数。）

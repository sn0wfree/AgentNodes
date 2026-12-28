# SessionService 主题拆分（2026-12-24）

> 性质：实施设计（先文档后代码，R-012）。承接结构/性能/认知负担评估报告 P1 剩余项「SessionService 主题拆分」，
> 以及 `hotspot-module-splits-20261224.md` §6（PR #8 只做了 `_run_attempt` 阶段化，未做主题拆分）。

## 1. 现状实测

基线 `47cc0e87`（树与远端 main `f31cf802` 一致），AST 实测：

- `src/agentnodes/kernel/session/service.py`：**2,075 行**；单类 `SessionService`（L104–1975，**1,872 行 / 34 个方法**）；
  模块级 4 个函数（`available_actions` 31 · `_utc_now_iso` 8 · `auto_title_session` 38 · `_friendly_error_text` 22，共 99 行）
  + 常量（`MAX_HISTORY_CHARS` / `_QUEUE_LIMIT` / `_CHAT_ATTEMPT_TIMEOUT`）+ W-split re-export。
- 按主题分组（方法数 / 方法体行数）：

| 主题 | 方法数 | 行数 | 代表方法（行数） |
|---|---|---|---|
| 会话建档与标题 | 2 | 65 | `create_session` 32 · `auto_title_and_emit` 33 |
| 分叉（fork） | 3 | 318 | `fork_session` 147 · `resolve_fork_boundary` 101 · `recover_stale_forks` 70 |
| 队列与处理态 | 8 | 374 | `send_message` 172 · `_process_session_queue` 108 · `cancel_session` 23 · `mark_session_processing` 18 · `is_session_processing` 16 · `get_available_actions` 15 · `cancel` 12 · `resume_queue` 10 |
| Attempt 执行与观测 | 11 | 418 | `_persist_attempt_result` 111 · `_run_attempt` 84 · `_emit_attempt_terminal` 34 · `_fail_attempt` 29 · `_load_attempt_history` 21 · `_resolve_plan_review` 10 · `_signal_attempt_done` 6 · `_plan_gateway` 6 · `list_active_attempts` 57 · `wait_for_attempt` 31 · `update_attempt_status` 29 |
| AgentLoop 装配与运行 | 3 | 240 | `_run_with_agent` 115 · `_run_test_script` 64 · `_run_with_guard` 61 |
| 历史与压缩 | 5 | 306 | `compact_history` 113 · `_convert_messages_to_history` 77 · `_build_fallback_summary` 63 · `_extract_summary` 39 · `load_history` 14 |
| 构造 | 1 | 22 | `__init__` 22 |
| 模块级函数 | 4 | 99 | `auto_title_session` 38 · `available_actions` 31 · `_friendly_error_text` 22 · `_utc_now_iso` 8 |

（方法体合计 1,805 行 + 模块级函数 99 行 + 导入/常量/re-export/类文档 171 行 = 2,075 行。）

**问题**：2,075 行单文件叠了 7 类职责；`SessionService` 34 方法 / 1,872 行仍是全仓最大类（按行数）。
PR #8 已把 `_run_attempt` 从 322 行降到 84 行，但**主题边界**仍挤在同一文件：改分叉要越过 500 行队列代码，
改压缩要翻 1,700 行；`_run_attempt` 阶段方法、队列消费者、分叉、历史压缩、AgentLoop 装配互相穿插。

## 2. 方案取舍

- **A（采用）：`SessionService` 仍是唯一公开门面，按主题拆 mixin 到同包新模块。**
  外部 `from agentnodes.kernel.session.service import SessionService`、`interfaces/api/session/service.py` 垫片、
  全部方法名/签名/装饰器/行为/返回形状不变；调用点零改动。先例：PR #8（AgentLoop mixin）、PR #12（GoalStore mixin）。
- **B（不采用）：组合式**（`self._fork = ForkOps(...)` 等）。会改内部调用链，并破坏大量实例 monkeypatch 契约
  （`svc._run_with_agent = ...`、`svc._run_attempt = ...`、`svc._convert_messages_to_history = ...`、
  `svc._process_session_queue = ...`，见 §4.2）。
- **C（不采用）：只拆模块级函数/常量。** 只减约 100 行，34 方法仍挤在一个类里。

## 3. 目标模块划分（同包 `kernel/session/`，均 L3）

| 模块 | 内容 | 行数（实测） |
|---|---|---|
| `service.py`（保留门面） | `SessionService(SessionForkMixin, SessionQueueMixin, SessionAttemptMixin, SessionRunnerMixin, SessionHistoryMixin)`：`__init__`、`create_session`、`auto_title_and_emit`、`_run_attempt_agent`、`compact_history`；模块级 `available_actions` / `_utc_now_iso` / `auto_title_session` / `_friendly_error_text`、常量、`compact_messages` 导入、既有 W-split re-export、`__all__` | 472（5 方法） |
| `service_fork.py`（新） | `SessionForkMixin`：`_FORK_BOUNDARY_TYPES`、`resolve_fork_boundary`、`fork_session`、`recover_stale_forks` | 346（3 方法） |
| `service_queue.py`（新） | `SessionQueueMixin`：`send_message`、`cancel`、`cancel_session`、`resume_queue`、`is_session_processing`、`get_available_actions`、`mark_session_processing`、`_process_session_queue` | 417（8 方法） |
| `service_attempt.py`（新） | `SessionAttemptMixin`：`_run_attempt`、`_fail_attempt`、`_load_attempt_history`、`_persist_attempt_result`、`_emit_attempt_terminal`、`_signal_attempt_done`、`_plan_gateway`、`_resolve_plan_review`、`list_active_attempts`、`wait_for_attempt`、`update_attempt_status` | 472（11 方法） |
| `service_runner.py`（新） | `SessionRunnerMixin`：`_run_with_agent`、`_run_with_guard`、`_run_test_script` | 278（3 方法） |
| `service_history.py`（新） | `SessionHistoryMixin`：`load_history`、`_extract_summary`、`_build_fallback_summary`、`_convert_messages_to_history` | 229（4 方法） |

职责边界：
- **fork**：事件级分叉边界解析、前缀复制、两段式 pending 残留自愈——独立于队列/执行。
- **queue**：消息入队、队列消费者、取消/恢复、处理态与可用动作——「会话级并发控制」。
- **attempt**：Attempt 生命周期（启动→失败/终态→等待者信号）、plan 审批闭环、Attempt 查询与状态推进。
- **runner**：AgentLoop 装配与运行（含 `AGENTNODES_TEST_CHAT` 测试脚本短路与 continuation guard）。
- **history**：历史读取/转换/摘要（不含 `compact_history` 本体，见 §4.1）。
- **service.py**：构造、会话建档与自动标题、两个被模块级契约钉死的方法（`_run_attempt_agent` / `compact_history`）、
  模块级纯函数与常量、W-split re-export。

明确不做：
- 不拆 `_run_attempt` 等方法体（PR #8 已阶段化，本批只做主题边界）。
- 不搬 `compact_history` 与 `_run_attempt_agent`（模块级契约钉死，见 §4.1）。
- 不动 `interfaces/api/session/*` 14 个垫片（另批退场）。

## 4. 必须保持的契约（为什么拆而不改行为）

### 4.1 模块级契约（测试钉死，决定哪些方法必须留在 `service.py`）

1. **`compact_messages` 打桩**：`tests/test_session_service_llm.py:179,209` 执行
   `monkeypatch.setattr(svc_mod, "compact_messages", fake)` 后调 `svc.compact_history(...)`。
   → `compact_history` 留在 `service.py`，继续解析本模块全局 `compact_messages`。
2. **`_CHAT_ATTEMPT_TIMEOUT` reload**：`tests/test_chat_timeout.py:49-55` 对 `agentnodes.kernel.session.service`
   做 `importlib.reload` 后断言 `svc_mod._CHAT_ATTEMPT_TIMEOUT == 0`（随后 reload 回 600）。
   → 常量定义留在 `service.py` 顶层；`_run_attempt_agent` 也留在 `service.py`，reload 后新值立即生效。
3. **`_utc_now_iso` 定义位置**：`tests/test_timestamp_helper_consolidation.py` 的
   `C_CLASS_MODULE = "agentnodes.kernel.session.service"` 用 AST 的 `_module_top_names` 断言
   `_utc_now_iso` 是 `service.py` **自己定义**的顶层名字（FunctionDef/Assign，不含 import），且输出 naive ISO。
   → 保持 `def _utc_now_iso()` 在 `service.py`，不得改成 import 别名。
4. **垫片同源与全量转出**：`tests/test_session_kernel_migration.py`：
   - `SUNK_MODULES["service"]` 的 13 个符号（`SessionService`、`_QUEUE_LIMIT`、`_CHAT_ATTEMPT_TIMEOUT`、
     `_friendly_error_text`、`_utc_now_iso`、`MAX_HISTORY_CHARS`、`_bootstrap_workspace`、`_build_attempt_metrics`、
     `_LoopEventForwarder`、`_plan_mode_allowed_tools`、`_resolve_loop_prompt`、`_thinking_instructions`、`_accumulate_part`）
     必须仍可从 `kernel.session.service` 取到，且可调用对象的 `__module__` 以 `agentnodes.kernel.session` 开头；
   - `test_every_top_level_name_is_reexported` 按 AST 取 `service.py` **自己定义**的顶层名字（排除 import），
     要求 `interfaces/api/session/service.py` 垫片逐一同对象转出。→ 本批 `service.py` 只新增 import（mixin 类），
     不新增顶层 def/assign，垫片无需改动；若后续要加，必须同步垫片。
5. **冷启动预算**：`tests/test_import_cold_start.py` 要求 `import agentnodes.kernel.session.service` 不加载
   `httpx/rich/yaml/textual/click/pygments` 且 <350ms。→ 新模块只 import 现有轻量依赖
   （stdlib + `models` / `events.event_v2` / `loop_events` / `plan` / `history_convert` / `part_accumulate` /
   `compact_config` / `EnvConfig` / `compact.core`），不新增第三方或重模块。

### 4.2 实例 monkeypatch 契约（跨方法调用必须保持 `self.<method>(...)`）

| 测试 | 打桩 | 要求 |
|---|---|---|
| `test_session_service_exec.py`、`test_error_messages.py` | `svc._run_with_agent = fake` | `_run_attempt_agent` 经 `self._run_with_agent` 调用 |
| `test_session_service_queue.py` | `svc._run_attempt = fake` | `_process_session_queue` 经 `self._run_attempt` 调用 |
| `test_compact_keep_all_override.py` | `svc._convert_messages_to_history = fake` | `_load_attempt_history` / `compact_history` 经 `self._convert_messages_to_history` |
| `test_session_service_units.py`、`test_plan_loop.py` | `svc._process_session_queue = idle` | `send_message` 经 `self._process_session_queue` 调用 |
| `test_chat_policy_legacy_wiring.py:65` | `mock.patch("...SessionService._run_attempt")` | 继承自 mixin 的类属性可被 patch（`getattr(SessionService, "_run_attempt")` 可见） |

另：`test_compact_keep_all_override.py` 用 `SessionService.__new__(SessionService)` 只设
`store/event_bus/permission_gateway/_attempt_events/_attempt_results` 后直接调 `_run_attempt` / `compact_history`；
`test_error_messages.py` 用 `inspect.signature(SessionService._run_with_agent)` 校验签名；
`test_iteration_budget_wiring.py` 直接 `await svc._run_with_agent(...)`；`SessionService._convert_messages_to_history`
/ `_build_fallback_summary` / `_extract_summary` 被大量测试按类方法直接调用（staticmethod 继承后仍可用）。

### 4.3 跨模块符号引用（避免顶层循环 import）

mixin 需要 `service.py` 顶层符号的 4 处（`send_message` 同时需要 `_QUEUE_LIMIT` 与 `_utc_now_iso`），在方法内 lazy import `from agentnodes.kernel.session.service import ...`
（模块已加载，运行时安全；reload 后取到新对象）：

- `service_queue.py::send_message` → `_QUEUE_LIMIT` / `_utc_now_iso`（原 L609 / L631）；
- `service_queue.py::get_available_actions` → `available_actions`（原 L787）；
- `service_attempt.py::_persist_attempt_result` → `_friendly_error_text`（原 L1269）。

其余跨 mixin 调用全部走 `self.<method>`（`_run_attempt` → `_load_attempt_history` / `_run_attempt_agent` /
`_persist_attempt_result` / `_fail_attempt`；`_run_attempt_agent` → `_run_with_agent`；`_run_with_agent` →
`_run_with_guard` / `_run_test_script`；`fork_session` → `resolve_fork_boundary` / `recover_stale_forks`；
`send_message` → `auto_title_and_emit` / `_process_session_queue`；`compact_history` → `_convert_messages_to_history` /
`_extract_summary` / `_build_fallback_summary`）。

### 4.4 其他不变量

- **日志通道名**：新 mixin 模块显式 `logging.getLogger("agentnodes.kernel.session.service")`（保持原 logger 名；
  当前测试未钉 caplog 到该 logger，但保持日志过滤/运维口径兼容，同 GoalStore 拆分先例）。
- **装饰器/签名**：`@staticmethod`（`_extract_summary` / `_build_fallback_summary` / `_convert_messages_to_history`）
  保持 staticmethod；`_FORK_BOUNDARY_TYPES` 类属性随 fork mixin；`__init__` 字段与 `__all__` 不变。
- **依赖方向**：新模块不 import `interfaces`（`test_kernel_session_has_no_routers_import` 的 K1 断言：
  kernel/session 对 routers 的 import 必须为 0）；不新增 fastapi 导入（`test_kernel_and_foundation_never_import_fastapi`）。
- **不改的东西**：`interfaces/api/session/service.py` 垫片、`kernel/session/__init__.py`、`models.py`、`store.py`、
  `plan.py`、`loop_events.py`、`history_convert.py`、`part_accumulate.py`、`testcase/golden/...`。

## 5. 验证

- 定向测试（本地）：`tests/test_session_service_*.py`（units/queue/exec/llm）、`test_chat_timeout.py`、
  `test_chat_policy_legacy_wiring.py`、`test_compact_keep_all_override.py`、`test_compact_opencode_retention.py`、
  `test_convert_messages_to_history_order.py`、`test_history_compaction_filter.py`、`test_error_messages.py`、
  `test_friendly_error_text_minimax.py`、`test_available_actions.py`、`test_session_fork_service.py`、
  `test_fork_atomicity.py`、`test_fork_identity_isolation.py`、`test_session_kernel_migration.py`、
  `test_session_kernel_integration.py`、`test_session_kernel_direct.py`、`test_session_reload_recovery.py`、
  `test_plan_loop.py`、`test_plan_build_mode.py`、`test_import_cold_start.py`、
  `test_timestamp_helper_consolidation.py`、`test_env_coercion_resilience.py`、`test_iteration_budget_wiring.py`、
  `test_m3d_image_guard.py`、`test_old_sessions_compat.py`、`test_admin_kill_switch.py`、`test_goal_events.py`、
  `test_trace_projection.py`、`test_typed_ids.py`、`test_session_queue.py` 等；全量 pytest 交 CI。
- 门禁：ruff（src + scripts/arch）、pyright errorCount ≤ 219、`check_complexity_baseline`（0）、
  `check_broad_except`（101）、`check_dangling_imports --layers`（上行 0）、`check_kernel_scc`、
  `check_semantics_placement`、`check_collect_anchor`（11,083，不新增测试则不变）、`check_doc_code_refs`（重锚漂移）、
  `check_doc_links`。
- 体量回填：先 src commit，再 `check_framework_numbers.py --write` / `sync_architecture_diagram.py --write` /
  `check_cluster_counts.py --write`，最后单独 docs commit（R-013）。
- 方法集合核对：脚本对比拆前/拆后 `SessionService` 方法名、签名、装饰器集合一致（missing 0 / extra 0 / diff 0）；
  另核对 `SUNK_MODULES["service"]` 13 个符号与 `interfaces/api/session/service.py` 垫片同源。

## 6. 回滚

单笔 src commit（`refactor(session): ...`），`git revert <sha>` 即回退；纯搬移，无 schema/数据/调用点改动。

## 7. 实测结果（回填，2026-12-28）

| 项 | 实施前 | 实施后 |
|---|---|---|
| `kernel/session/service.py` | 2,075 行 / 34 方法 | 472 行 / 5 方法 |
| 新增模块 | — | `service_fork.py` 346（3 方法）· `service_queue.py` 417（8 方法）· `service_attempt.py` 472（11 方法）· `service_runner.py` 278（3 方法）· `service_history.py` 229（4 方法） |
| 拆分后总行数 | 2,075 行（单文件） | 2,214 行（6 文件，+139 行来自新文件头/import/host-surface/lazy import） |
| 方法集合核对（AST） | 34 方法 | 34 方法：missing 0 / extra 0 / 签名与装饰器 diff 0 |
| 最长方法 | `send_message` 172 行 | `send_message` 172 行（移入 `service_queue.py:33-206`，函数体未改） |

验证（本地实测）：
- 定向测试（设计文档 §5 的 36 个文件）：**549 passed**（54.17s）。
- ruff（`src/agentnodes/kernel/session`）：干净。
- pyright：errors=**216**（基线 219，Δ−3）、warnings=15、files=540（+5）；mixin host-surface 注解后类型债未增反降。
- 门禁：C901 0/0、broad-except 101/101、`check_dangling_imports --layers` 上行违规 0 / 悬空 0、`check_kernel_scc` 无环、`check_semantics_placement` 20/20、`check_collect_anchor` 11,551（anchor min 11,083，不变，未新增测试）、`check_doc_links` 1,063、`check_doc_code_refs` 2,352（27 处 NEW 漂移 + 相关引用已重锚）。
- 体量回填：src **538 文件 / 122,153 行**（+5 文件 / +139 行；L3 kernel 262→267 文件 / 66,652→66,791 行，L1/L2/L4 不变）；`check_framework_numbers --strict` 与 `test_guardrail_anchors.py` + `test_scripts_arch.py` 全绿。
- 实施中补充的真实契约：`send_message` 除 `_utc_now_iso` 外还需 `_QUEUE_LIMIT`（同在方法内 lazy import，见 §4.3）；`_run_with_agent` 的 `cfg: LLMConfig` 注解在 `service_runner.py` 用 `TYPE_CHECKING` 导入保留。

回滚：src commit `cb8bf056` 单笔可 `git revert`；设计文档与重锚/回填单独一笔。

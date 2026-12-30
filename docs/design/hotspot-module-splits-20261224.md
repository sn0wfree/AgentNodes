# 三个热点模块的拆分（2026-12-24）

> 性质：实施设计。承接奥卡姆「方向 C：拆分超长函数 / 大文件」。

## 1. 现状实测（origin/main = `3d868bfd`，AST 统计）

| 文件 | 行数 | 主类 / 方法数 | 最长函数 |
|---|---|---|---|
| `src/agentnodes/kernel/session/service.py` | 2,049 | `SessionService` / 29 | `_run_attempt` L1012–1333（322） |
| `src/agentnodes/kernel/agent/loop/core.py` | 1,929 | `AgentLoop` / 58 | `__init__` L429–573（145） |
| `src/agentnodes/kernel/evolution/validation_gate.py` | 1,182 | `ValidationGate` / 17 | `_check_heldout` L798–979（182） |

全仓最长函数 top5（`ast` 遍历 `src/**/*.py`）：

| 行数 | 函数 | 位置 |
|---|---|---|
| 322 | `_run_attempt` | `kernel/session/service_attempt.py:133` |
| 285 | `create_app` | `interfaces/api/app.py:129` |
| 255 | `_build_parser` | `interfaces/cli/__init__.py:391` |
| 205 | `_ensure_schema` | `kernel/session/db.py:47` |
| 188 | `build_chat_agent_loop` | `kernel/agent/factory/chat_loop.py:81` |

说明：请求里引用的 1,848 / 1,512 / 933 行是较早快照；方法数（29 / 58 / 17）与最长函数
（`_run_attempt` 322、`_check_heldout` 182、`_check_cost` 150）与本次实测一致。以本次实测为准。

## 2. 方案取舍

共通约束：现有 `from ... import X` 路径全部保持可用；不改公共行为、事件名与返回形状；
每项一个独立 commit（可单独 `git revert`）。

### 2.1 SessionService：`_run_attempt` 阶段化

实测：四个失败出口（cfg 缺失 / 超时 / `CancelledError` / `Exception`）各重复一遍
「`mark_failed` → `update_attempt` → emit `attempt.failed` → emit `agent_done` → `_signal_attempt_done`」；
超时与非超时两条路径重复 12 个 kwarg 的 `_run_with_agent` 调用；历史加载、落库、plan 闭环全挤在一个函数。

改法（同模块私有方法）：

- `_fail_attempt(session_id, attempt, *, error, status="error", include_error_in_done=False)`：唯一失败出口。
  载荷统一为超集：`attempt.failed` 总带 `status` + `error`；`agent_done` 的 `error` 仅异常路径带（保持原样）。
- `_load_attempt_history(session_id, cfg)`：取消息 → 转换 → 日志。
- `_run_attempt_agent(...)`：超时包装；超时返回 `None`（已由 `_fail_attempt` 发事件 + 记 hanging_events）。
- `_persist_attempt_result(session_id, attempt, result_dict, accumulated_parts, mode)`：落库、assistant_message、plan 闭环、终态事件、信号。
- `_run_attempt` 只留编排（trace 上下文 → cfg 校验 → attempt.started → try 三段 → 两个 except 走 `_fail_attempt`）。

不做：不把方法搬去别的模块——`tests/test_session_service_llm.py` 以 `monkeypatch.setattr(svc_mod, "compact_messages", ...)` 打桩、
`tests/test_chat_timeout.py` 以 `importlib.reload(svc_mod)` 验证 `_CHAT_ATTEMPT_TIMEOUT`，契约钉在 `service.py` 模块级。

### 2.2 validation_gate.py：按检查器拆

- 新 `kernel/evolution/validation_types.py`：常量、`ReplayOutcome`、`ValidationResult`、`GenomeVersionStore`、`EventSink`、
  `_as_outcome`、`_sample_pair`、`_has_cost_samples`、`_two_sided_verdict`、`_min_heldout_tasks`。
- 新 `kernel/evolution/validation_cost_gate.py`：`CostGateMixin`（`_check_cost`、`_cost_result`、`_emit_cost_gate`）。
- 新 `kernel/evolution/validation_generalization_gate.py`：`HeldoutGateMixin`（`_check_heldout`、`_heldout_unavailable`、`_divergence_result`、`_emit_heldout_gate`、`_emit_divergence`）。
- `validation_gate.py`：显式 re-export 以上公共名；`class ValidationGate(CostGateMixin, HeldoutGateMixin)` 保留字段、
  `__post_init__`、`validate`、`_evaluate`、`_reject`、`_rollback`、`_validation_summary`、`_current_version_id` 与两个 property。

为什么需要 types 独立模块：mixin 要引用 `ValidationResult` / `_two_sided_verdict`；若从 `validation_gate` 反向导入会成环。
不做：不改阈值 / 判定 / 事件名 / 返回元组形状。

### 2.3 AgentLoop：协调方法按能力分 mixin

新增 3 个 mixin；`LoopResult` 移到 `loop/result.py`（mixin 会在运行期构造它，不能反向 import `core`），`core.py` re-export 保持 `from ...loop.core import LoopResult` 可用：

- `loop/engine_path.py` — `AgentLoopEnginePathMixin`：`_ensure_trace_context`、`_run_via_skeleton`、`run_stream`、
  `_run_stream_skeleton`、`_skeleton_result`、`_build_engine`、`_build_engine_spec`、`_make_event_bridge`。
- `loop/timeout_mixin.py` — `AgentLoopTimeoutMixin`：`_with_iteration_timeout`、`_with_iteration_timeout_sync`、
  `_begin_attempt_deadline`、`_record_timeout_outcome`、`_check_attempt_timeout`、`_handle_iteration_timeout`、`_handle_attempt_timeout`。
- `loop/budget.py` — `AgentLoopBudgetMixin`：`_record_budget_usage`、`_context_budget_values`、`_messages_for_llm`、
  `_note_llm_response`、`_check_budget`、`_emit_compaction`、`_emit_iter_start`、`_finalize_metrics`、
  `_run_claim_validation`、`_prepare_run`、`_effective_max_iterations`、`_is_final_iteration`、`_effective_tools`。

不做：`__init__` / `_init_*`（字段密集，另批）；`arun` / `run`（公共入口留 core）；`_git_commit` 留 core
（`tests/test_agent_loop_extensions.py` patch `loop.core.git_commit`）。

## 3. 回滚

每项一个独立 commit（src），`git revert <sha>` 可单批回退；docs 回填单独一笔。

## 4. 验证

- 定向测试：`scripts/dev/pytest_related.py --base origin/main`；CI 跑全量。
- 门禁：ruff（src + scripts/arch）、pyright errorCount ≤ 220、`check_complexity_baseline`（C901 锚 0）、
  `check_broad_except`（锚 101）、`check_dangling_imports --layers`、`check_kernel_scc`、`check_semantics_placement`、
  `check_doc_code_refs`（移动后重锚）、`check_doc_links`。

## 5. 实测结果（回填，2026-12-24）

| 项 | 实施前 | 实施后 |
|---|---|---|
| `kernel/session/service.py` | 2,049 行 / SessionService 29 方法 | 2,073 行 / 34 方法 |
| `_run_attempt` | 322 行（全仓最长） | 84 行（只留编排） |
| 新增阶段方法 | — | `_fail_attempt` 29 · `_load_attempt_history` 21 · `_run_attempt_agent` 62 · `_persist_attempt_result` 111 · `_emit_attempt_terminal` 34 |
| `kernel/evolution/validation_gate.py` | 1,182 行 / ValidationGate 17 方法 | 499 行 / 9 方法 |
| 新增 evolution 模块 | — | `validation_types.py` 217 · `validation_cost_gate.py` 222（3 方法）· `validation_generalization_gate.py` 335（5 方法） |
| `kernel/agent/loop/core.py` | 1,929 行 / AgentLoop 58 方法 | 1,352 行 / 30 方法 |
| 新增 loop 模块 | — | `result.py` 30 · `engine_path.py` 201（8 方法）· `timeout.py` 194（7 方法）· `budget.py` 230（13 方法） |
| src 体量（门禁口径） | 520 文件 / 120,502 行 | 527 文件 / 120,695 行（L3 255→262 文件 / 66,047→66,240 行） |

拆分后全仓最长函数 top5（AST 实测）：285 `create_app`（`interfaces/api/app.py:105`）· 255 `_build_parser`（`interfaces/cli/__init__.py:391`）· 209 `execute`（`kernel/agent/builtin_tools/subagent_tool.py:268`）· 205 `_ensure_schema`（`kernel/session/db.py:47`）· 188 `build_chat_agent_loop`（`kernel/agent/factory/chat_loop.py:81`）——`_run_attempt`（84）退出第一。
`_check_heldout`（182）与 `_check_cost`（150）按「按检查器拆模块」原样搬进 mixin，**未再细分函数体**（见 §6）。

验证（本地实测）：
- `scripts/dev/pytest_related.py --base origin/main`：176 passed, 2 xfailed（12 个测试文件）。
- 三个热点定向：session 5 文件 60 passed；evolution 9 文件 236 passed；loop/engine 44 文件 648 passed / 8 skipped。
- `tests/test_guardrail_anchors.py` + `tests/test_scripts_arch.py`：全部通过（体量回填后）。
- ruff（改动文件 + loop/evolution 包）：干净。
- pyright：errors=219（基线 220，Δ-1）、warnings=15、files=529；mixin 补 host-surface 属性注解后新文件 0 新增类型债。
- 门禁：`check_doc_code_refs` OK（8 处行号漂移重锚）、`check_doc_links` OK（1053 links）、
  `check_framework_numbers --write` / `check_cluster_counts --write` 已回填、`check_complexity_baseline` 0/0、
  `check_broad_except` 101/101、`check_dangling_imports --layers` 上行违规 0、`check_kernel_scc` 模块级无环、
  `check_semantics_placement` 20/20 全绿。
- import 兼容：全仓 `from ...loop.core import` / `from ...validation_gate import` / `from ...session.service import` 具名导入全部可解析（脚本核对 0 missing）。

## 6. 明确没做（留给后续）

- `_check_heldout`（182）/ `_check_cost`（150）仍超长：本批只拆「模块边界」，函数体内部分段留给下一批。
- `AgentLoop.__init__`（145）+ `_init_*` 未动：字段密集，单独一批再做。
- 低优先级候选 `GoalStore`（53 方法 / 1,809 行）与 `file_tools.py`（1,572 行 / 4 个工具类）未动。

回滚：三个 src commit 独立（`6ab23c2b` / `b7958613` / `7326f25c`），`git revert <sha>` 可单批回退；docs 回填单独一笔。

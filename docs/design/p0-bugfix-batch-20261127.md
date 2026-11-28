# P0 缺陷修复批次（后端 · 2026-11-27）

> 依据：`docs/design/frontend-p0-low-cost-high-value-20261127.md` 同批扫描发现的 P0 缺陷。
> 范围：只修**已取证的真缺陷**，不改设计语义、不做清理。每批独立提交、不 push。

## 1. 缺陷清单（含取证）

| 编号 | 缺陷 | 证据 | 类型 |
|---|---|---|---|
| BUG-1 | `workflow_start` 用到未定义的 `user_id` → `POST /api/goal/workflow/start` 必然 `NameError` | `src/agentnodes/interfaces/api/routers/workflow.py:114`；同文件其余 9 处端点均在函数内先取 `user_id = getattr(request.state, "user_id", None) or "anonymous"`（:69/:134/:153/:167/:185/:319/:475/:496/:516/:625）；ruff F821 | 真 bug（运行时必崩） |
| BUG-2 | `kernel/agent/telemetry/trace.py` 直接 `os.getenv(name)` 读两个 `AGENTNODES_TRACE_*` 变量，且两者均**未登记** `ENV_TABLE` → 违反 R-002，且同时穿透 `check_env_access.py` 与 `test_settings.py` 两道门禁（扫描器只认字面量） | `trace.py:20-47`；`settings.py` 无 `AGENTNODES_TRACE_*` 登记；`check_env_access.py:49-67` 的 `READ_PAT` + `CONST_PAT` 只能解常量形态 | 规则违规 + 门禁盲区 |
| BUG-3 | `kernel/agent/loop/{progress,stream,tools}.py` 各自重复 `from typing import Any`（先 `Any` 后 `TYPE_CHECKING, Any`） | ruff F811 ×3（`progress.py:4+8`、`stream.py:4+9`、`tools.py:4+11`） | lint 缺陷（无行为差异） |
| BUG-4 | `kernel/agent/tools/_isolation_worker.py` 使用 `Any` 但**从不导入** → `from __future__ import annotations` 让它只在运行时注解求值处炸 | ruff F821 ×2（`_isolation_worker.py:84,104`）；文件无 `from typing import Any` | 真 bug（注解求值时 NameError） |

## 2. 修复设计

### 批 1 · BUG-1（`workflow.py`）
- 在 `workflow_start` 内补一行与同文件其余端点**逐字一致**的取法：
  `user_id = getattr(request.state, "user_id", None) or "anonymous"`。
- 不改 `_runner_visible` 等既有鉴权逻辑，不改响应结构。
- 回归测试：新增 `tests/test_workflow_start_owner.py`——用 `httpx.ASGITransport` 打 `/api/goal/workflow/start`，桩掉 `GoalWorkflowRunner`/`load_goal_workflow`，
  断言 **200 且返回 goal_id**（修复前必然 500 / NameError），并断言 `_active_runners` 条目 `owner` 等于调用者 user_id。

### 批 2 · BUG-4 + BUG-3（`_isolation_worker.py` + 三个 loop 模块）
- `_isolation_worker.py`：补 `from typing import Any`。
- 三个 loop 模块：删掉多余的第一行 `from typing import Any`，保留 `from typing import TYPE_CHECKING, Any`（后者已含 `Any`）。
  - 需确认各文件对 `Any` 的引用都在注解位置（`from __future__ import annotations` 生效），删第一行不改变任何运行时行为。
- 回归测试：`ruff check src/agentnodes --select F821,F811` 归零（作为脚本断言写入新测试文件，避免只靠人工跑）。

### 批 3 · BUG-2（`trace.py` 环境变量登记）
- `settings.py`：在 `log`/`observability` 段登记三个变量（与源码当前默认值逐字一致）：
  `AGENTNODES_TRACE_TOOL_RESULT_INLINE_LIMIT`（int，50000）、
  `AGENTNODES_TRACE_TEXT_INLINE_LIMIT`（int，50000）、
  `AGENTNODES_TRACE_PREVIEW_CHARS`（int，500）。
- `trace.py`：改为 `_settings.get_int("AGENTNODES_TRACE_...")`，保留「非正数回落默认」的语义（`get_int` 不会回落负数/0，需显式兜底）。
- **注意**：这三个常量是**模块导入时求值**的，改为 settings 后仍需在导入期取值（保持既有语义，不引入惰性读取的行为变化）。
- 回归测试：`test_settings.py` 的既有三道门禁（未登记裸读 / 死声明 / getter 兼容）必须继续绿；另加一条断言——三个变量在 `ENV_TABLE` 中且默认值与源码一致。

## 3. 不在本批次范围

- `compact_config.py` 6 个「DEPRECATED 但仍被消费」字段（`evolution/default_policy.py:110` 仍按 `collapse_keep_recent` 提案）：
  **该处涉及 RSI 提案语义（进化器在调一个不生效的旋钮），修法有两种**（恢复字段语义 vs 改提案指向 `tail_turns`），
  属设计裁决而非缺陷修复，另立批次并先出方案。
- `minimax_search.py` 三个密钥变量的登记方式（`secret=True` 还是进 `EXTERNAL_ENV_VARS`）同样是策略选择，另议。
- `_send_via_gateway` / `_install_chat_event_bridge` 的 DEPRECATED 注释不实 → 属注释与事实对齐，另议。
- ruff 的 I001（115 处未排序 import）/ F401（101 处未用 import）→ 纯格式/清理，单独批次一次性处理。

## 4. 验证（每批固定）

1. 受影响测试 → 全量 `pytest tests -q -p no:hypothesispytest -p no:hypothesis -n 12 --dist loadgroup`
2. `python -m ruff check src/agentnodes --select F821,F811`（批 2 后应归零）
3. `scripts\batch_gate.cmd` ALL GREEN
4. 架构图同步（本次改 `src/` 行数 → 需 `sync_architecture_diagram.py --write`）

## 5. 回滚

每批独立提交，失败单独 revert。BUG-2 涉及 settings 声明表，回滚时连同该批的测试一起 revert。

# ruff 存量清理批次（2026-11-28）

> 前置：P0 缺陷修复批次（`p0-bugfix-batch-20261127.md`）后 ruff 剩余 233 项。
> 范围：可安全清理的 I001 / F401 / F841 三类；C901 定性为复杂度债、**本批不修**。
> 每批独立提交、不 push；每批提交前跑 `sync_architecture_diagram.py --write`（行数会变）。

## 1. 现状（实测）

| 类别 | 数量 | 性质 | 处理 |
|---|---|---|---|
| I001 unsorted-imports | 113 | 纯格式（import 排序） | `--fix` 自动修，零行为变化 |
| F401 unused-import | 101 | 死导入（含 `__init__.py` re-export 风险点） | `--fix` 自动修 + **逐文件审 diff**，全量测试兜底 |
| F841 unused-variable | 5 | 未用局部变量（标记 unsafe，可能有副作用） | **逐个人工审**，不用自动修 |
| C901 complex-structure | 14 | 核心运行时函数复杂度 17–43（max 15） | **本批不修**，见 §3 |

## 2. 批次

### 批 1 · I001（113）
`ruff check --select I001 --fix`。只动 import 顺序/合并，零行为变化。验证：受影响快速测试 + pytest collect 锚。

### 批 2 · F401（101）
`ruff check --select F401 --fix`。**风险点**：`__init__.py` 里的 import 可能是包级 re-export
（本仓惯例是显式 `__all__`；不在 `__all__` 的才被 ruff 判死）。逐文件审 diff：
- `__init__.py` 的删除必须是「既不在 `__all__` 也无消费」才放行；
- 其余文件直接删。
验证：全量 pytest（-n 8，按内存降档路径）。

### 批 3 · F841（5，人工）
| 位置 | 变量 | 审点 |
|---|---|---|
| `interfaces/api/routers/web_session.py:254` | `conn` | 是否依赖 connect() 副作用（建库/建表） |
| `interfaces/api/routers/web_session.py:431` | `conn` | 同上 |
| `interfaces/cli/tui/session.py:240` | `messages` | 表达式是否有副作用 |
| `kernel/agent/telemetry/legacy_audit.py:365` | `stripped` | 同上 |
| `kernel/evolution/evolution_agent.py:183` | `missing` | 同上 |

原则：保留有副作用的调用、只去掉无用绑定；无法确定副作用就保守处理并注释。

### 批 4 · C901（14）——定性，不修
复杂度实测：`_install_chat_event_bridge` 43、`_event_bridge` 35、`run_stream` 31、
`estimate_context_breakdown` 23、`_scan_file` 24、`_execute`/`_run_fanout_t2` 21、
`recover`/`_code_lines_in_templates` 19/20、`send_turn` 18、`_bridge_body`/`build_fanout_preset` 20、
`_coerce`/`_execute_tool_call_core` 17。

**决策**：
1. 其中两个最高复杂度的正是扫描发现的「DEPRECATED 但仍被生产调用」的事件桥
   （`chat.py` `_install_chat_event_bridge` / `_event_bridge`，见
   `p0-...-20261127.md` §高危 4）——它们整体待删，重构是浪费；删除批次随迁移一起做。
2. 其余 12 个是核心路径（engine / gateway / session_controller / graph_engine /
   breakdown / config_hub / fanout / send_turn / tools / legacy_audit），
   拆函数属设计级重构，另立批次走「方案先行」。
3. **不加 per-file-ignore 屏蔽**——屏蔽会让这些最需要看住复杂度的文件失去检查。

因此本批后 `ruff check` 退出码仍非 0（C901 14 项保留），批次成功判据为：
**I001/F401/F841 = 0 且 C901 数量不变（14）**。后续若要让 ruff 进 batch_gate，
需先消化 C901 或把 C901 拆成独立门禁档位——另议。

## 3. 验证

1. 每批：受影响测试；批 2/3 后全量 `pytest -n 8 --dist loadgroup`（内存降档路径，实测 8.9GB 可用）
2. 每批提交前：`sync_architecture_diagram.py --write` + `check_framework_numbers.py`（md/html 手工对齐实测值）
3. 最终：`scripts\batch_gate.cmd` ALL GREEN；`ruff check --select I001,F401,F841,F811,F821` = 0

## 4. 回滚

每批独立提交可单独 revert；F401 若引发运行时缺名，优先回滚该批并用 `--fix` 的
单文件模式重新逐个处理。

# R-014 架构收敛族总览（2026-11-20 / 11-21 / 11-24 · 22 份归档）

> **本文件是 r014 族的唯一入口。** 原始 22 份已全量归档至 `docs/archive/2026-11/r014/`。
> 本总览按「子问题 → 落点 → 状态」建立映射，说明族内重叠与先后关系，并登记搬迁导致的链接处理。
> 编制：2026-12-04 · 归档批次：G2 · 上游主线：`docs/design/architecture-refactor-execution-roadmap-20261119.md`

---

## 0. 这一族是什么

2026-11-20 / 11-21 / 11-24 三天里，围绕**同一轮架构收敛**工作产出了 22 份 R-014 方案与执行记录：
每份只解决**一个子问题**，各自给出落点（文件 / 函数）与验收证据。

| 项 | 值 |
|---|---|
| 家族规模 | 22 份（2026-11-20 19 份 · 11-21 2 份 · 11-24 1 份） |
| 归档位置 | `docs/archive/2026-11/r014/`（按月份归置） |
| 状态分布 | 21 份完成 · 1 份部分完成（`context-breakdown-ring`，不同题） |
| 覆盖范围 | 隔离执行链 · 隔离执行器 seam · goal/RSI 深化 · session 生命周期 · router seam · 前端用量域 |

**重要**：这 22 份**不是** 22 个并列议题，而是同一议题族的分批收敛。
只按文件名去重会丢掉「谁先谁后」的时间线证据（尤其是 admission 与 b25 的落位冲突，
以及隔离执行器 seam 三份的前置依赖）——所以下面 §2 必须保留。

---

## 1. 子问题 → 落点 → 状态

逐份一行，不合并、不删行。文件名链接指向归档后的实际位置。

| 原文件名 | 子问题 | 落点 | 状态 |
|---|---|---|---|
| [admission-module-extraction-r014-20261120.md](../archive/2026-11/r014/admission-module-extraction-r014-20261120.md) | 准入 policy 从 core.py 抽成独立深模块，删测试私有缓存锚 | kernel/agent/tools/isolation_admission.py + core.py re-export + GLOSSARY.md | 完成 |
| [channel-read-contract-r014-20261120.md](../archive/2026-11/r014/channel-read-contract-r014-20261120.md) | IsolationChannel.read() 返回契约收口，消除调用方对 _eof/_handle 私有穿透 | kernel/agent/tools/isolation.py（ReadResult + stderr_tail） | 完成 |
| [b25-tool-pilot-r014-20261120.md](../archive/2026-11/r014/b25-tool-pilot-r014-20261120.md) | 真实工具（write）试点 + 准入 C1–C3 复核闭环 | isolation_admission.py + tests/test_tool_isolation_admission.py + tests/test_isolation_pilot.py | 完成 |
| [b24-production-wiring-r014-20261120.md](../archive/2026-11/r014/b24-production-wiring-r014-20261120.md) | 隔离 seam 接到生产工具调用路径 + per-call id 时序 + deadline/lease | kernel/agent/loop/tools.py::_execute_tool_call_core + kernel/agent/loop/_isolated_exec.py + isolation.py + _isolation_worker.py | 完成 |
| [b23-context-crossing-r014-20261120.md](../archive/2026-11/r014/b23-context-crossing-r014-20261120.md) | 父/worker 必要上下文白名单 schema + 协议版本 + 单一 codec | kernel/agent/tools/_isolation_context.py（to_wire/from_wire/probe_ctx_echo） | 完成 |
| [available-actions-single-policy-r014-20261120.md](../archive/2026-11/r014/available-actions-single-policy-r014-20261120.md) | 动作矩阵（cancel/resume/send + lease 抑制）单一策略定义点 | kernel/session/service.py + routers/chat.py::chat_available_actions + apps/chat/policy.py | 完成（get_available_actions 本体按删除候选冻结保留） |
| [declared-capability-single-source-r014-20261120.md](../archive/2026-11/r014/declared-capability-single-source-r014-20261120.md) | E5 declared 能力单点解析，修裸 getattr/裸字面量偏差 | isolation_admission.py::declared_capability + _isolated_exec.py | 完成 |
| [ctx-parent-validation-r014-20261120.md](../archive/2026-11/r014/ctx-parent-validation-r014-20261120.md) | 父侧 ctx 校验收口，「坏 ctx 不出父进程」在公开 seam 成立 | _isolation_context.py::validate_wire + isolation.py::isolate_tool_call | 完成 |
| [context-breakdown-ring-r014-20261124.md](../archive/2026-11/r014/context-breakdown-ring-r014-20261124.md) | 7 段分段上下文用量 + 圆环呈现（H0 排障/H1 数据/H2 UI） | kernel/context/breakdown.py + event_v2.py + gateway/session_controller.py + apps/chat/events.py + 前端 components/chat/ContextRing.tsx / stores/chat.ts / hooks/sse/types.ts | **部分完成**（H1/H2 已完成；H0 实机 usage 解析未实机确认）——与前 21 份不同题（前端/用量域），单独成行 |
| [consumer-injection-port-r014-20261120.md](../archive/2026-11/r014/consumer-injection-port-r014-20261120.md) | 删 make_goal_settled_consumer(run_cycle=) 第二注入口，测试改 monkeypatch host | interfaces/goal_settled_consumer.py + tests/test_goal_settled_consumer.py + tests/test_rsi_host.py | 完成 |
| [isolated-executor-entry-convergence-r014-20261120.md](../archive/2026-11/r014/isolated-executor-entry-convergence-r014-20261120.md) | transient 编排复用 IsolationWorker，一处编排/毒化/确认 | isolation.py::isolate_tool_call（worker=None 分支改 with IsolationWorker） | 完成 |
| [isolated-executor-deepening-r014-20261120.md](../archive/2026-11/r014/isolated-executor-deepening-r014-20261120.md) | IsolatedToolExecutor 深模块（事件 schema 收口 + 编排下沉），兼收候选 3/5/6 | kernel/agent/loop/_isolated_exec.py + event_v2.py + GLOSSARY.md | 完成 |
| [goal-hook-runner-interface-r014-20261120.md](../archive/2026-11/r014/goal-hook-runner-interface-r014-20261120.md) | hook↔runner 窄公开面 + checkpoint 走 from_snapshot | apps/goal/workflow_hook.py + workflow.py + 3 份 goal 测试 | 完成 |
| [goal-coverage-unification-r014-20261120.md](../archive/2026-11/r014/goal-coverage-unification-r014-20261120.md) | 覆盖判定三口径统一 + AuditRow 行形收一 | apps/goal/audit.py::all_criteria_covered / rows_for | 完成 |
| [goal-completion-deep-operation-r014-20261120.md](../archive/2026-11/r014/goal-completion-deep-operation-r014-20261120.md) | CompletionStrategy.complete 6 参→CompletionContext 单参 + 单一完成深操作 | apps/goal/completion_strategy.py + workflow_hook.py + slash_goal.py + apps/goal/cli.py + goal_tools.py | 完成 |
| [executor-host-seam-r014-20261120.md](../archive/2026-11/r014/executor-host-seam-r014-20261120.md) | 执行器改经能力 adapter 读宿主，不再穿透 _attempt_deadline/_current_iter | _isolated_exec.py（_ExecHost）+ loop/tools.py | 完成 |
| [router-service-seam-r014-20261120.md](../archive/2026-11/r014/router-service-seam-r014-20261120.md) | router 服务取用/缓存单一化（删 chat.py 第二份缓存） | interfaces/api/composition.py + routers/chat.py 7 个 router | 完成 |
| [round4-c4-c8-r014-20261121.md](../archive/2026-11/r014/round4-c4-c8-r014-20261121.md) | 第四轮 C4–C8 五批收口（写回契约/类型/ensure_sink/session_keys/rollback_to/阈值） | kernel/orchestration/session_keys.py + apps/chat/send_turn.py + kernel/gateway/gateway.py + validation_gate.py + strategy/loop_context.py | 完成 |
| [round4-c1-c2-c3-r014-20261121.md](../archive/2026-11/r014/round4-c1-c2-c3-r014-20261121.md) | 第四轮 C1–C3（事件翻译活 interface / SendTurnDeps 窄 port / SessionService 构造归一） | apps/chat/send_turn.py + routers/chat.py + kernel/session/service.py + composition.py + permission.py | 完成 |
| [strong-candidates-g1-s1-r014-20261120.md](../archive/2026-11/r014/strong-candidates-g1-s1-r014-20261120.md) | G1 emit 显式化（删 _GwProxy）+ S1 归属校验公共 adapter 收口 | interfaces/rsi_wiring.py + apps/evolution/cycle_driver.py + interfaces/api/authz.py + tests/test_session_ownership.py | 完成 |
| [session-shim-test-surface-r014-20261120.md](../archive/2026-11/r014/session-shim-test-surface-r014-20261120.md) | kernel.session 深模块补公开面直测（14 垫片删除留下版） | tests/test_session_kernel_direct.py + interfaces/api/session/ 14 垫片 | 完成（只加测试零生产改动；垫片删除未做） |
| [session-deletion-lifecycle-r014-20261120.md](../archive/2026-11/r014/session-deletion-lifecycle-r014-20261120.md) | 删除会话生命周期单点（软删归档 + projector 缓存失效），Web/CLI 同路 | apps/chat/session_views.py + interfaces/api/composition.py + interfaces/cli/commands/session.py | 完成 |

---

## 2. 重叠与先后关系（合并前必须保留，否则等于丢信息）

### 2.1 隔离执行链 5 份相邻——有直接冲突，先后关系是「先漂移、后纠正」

顺序：**b24 → b25 → admission → declared → ctx-parent**。

**admission 与 b25 有直接冲突**：b25 设计明写「C4/C5 不塞进 core.py」，
但 b25 的 5a 执行记录把 C2/C3 准入常量也放进了 `core.py`——admission 文档 §1 自述这是**「落位漂移」**
（证据：`admission-module-extraction-r014-20261120.md:27-28`；b25 前置锚 `d758f7dc`）。

所以先后关系是：**b25 先落地并漂移 → admission 后落地并纠正漂移**（把准入 policy 从 `core.py` 抽成
独立深模块 `isolation_admission.py`，能力常量由 `core.py` re-export 保持消费者 import 面不变）。
两者不是重复：b25 解决「真实工具端到端试点」，admission 解决「准入 policy 的归属」。

### 2.2 隔离执行器 seam 3 份是同一条时间线，不是三份重复

**deepening → executor-host-seam → entry-convergence**。

| 份 | 前置锚（原文） | 收的面 |
|---|---|---|
| isolated-executor-deepening | B2.4 全阶段已验收 `17f1d76f` | 事件 schema 收口 + 编排下沉为 `IsolatedToolExecutor` |
| executor-host-seam | 隔离执行器深化已验收 `c3a2a417` | 执行器不再读宿主私有字段，改经薄适配器能力方法 |
| isolated-executor-entry-convergence | 隔离执行器深化两提交已验收 `2f1daada` / `c3a2a417` | 只收敛编排重复（transient 复用 IsolationWorker） |

后续两份的前置锚都指向 deepening 的验收提交，收的是**不同的面**（宿主穿透 vs 编排重复），
因此三者应按时间线串读，不能按「三份 seam 文档」重复计数。

### 2.3 goal 三件套是串联，不是重复

**coverage → completion → hook-runner**：

| 份 | 前置锚（原文） | 收的口径 |
|---|---|---|
| goal-coverage-unification | M5 已修 all_covered 幻影键，本项是那次修复的口径收尾（落地 `48f0b941`） | 覆盖判定三口径 + AuditRow 行形 |
| goal-completion-deep-operation | 前置：goal 覆盖单源已实施（`48f0b941`） | CompletionStrategy 6 参 → CompletionContext 单参 |
| goal-hook-runner-interface | 前置：goal coverage 单源 / G2 完成编排归一已实施 | hook↔runner 窄公开面 + checkpoint 走 from_snapshot |

前一份是后一份的**前置**，不是三选一的替代方案。

### 2.4 session 两份子问题不同，不重复

| 份 | 候选 | 子问题 | 边界 |
|---|---|---|---|
| session-shim-test-surface | 第二轮候选 5 | 可测性：给 `kernel.session` 深模块补公开面直测 | **只加测试、零生产改动**；14 垫片删除按裁决留下版独立批 |
| session-deletion-lifecycle | 第三轮候选 S2 | 生命周期单点：软删归档 + projector 缓存失效，Web/CLI 同路 | 前置 S1 已实施（`bc514065`） |

### 2.5 第四轮 C1–C3 与 C4–C8 是同一轮拆两个文件，宜合并为一行叙述

两份**共同非目标相同**（冻结删除批不动、不扩大范围），且 C4–C8 明确以前者为前置：
`round4-c4-c8` 前置写「C1/C2/C3 已落地（`d38aa515`/`8520e3b0`/`9caafac9`）」。
叙述时宜并为「第四轮 C1–C8 收口」，§1 仍保留两行以便逐份追溯。

### 2.6 context-breakdown-ring 与其余 21 份不同题

它是 2026-11-24 的**前端/用量域**方案（7 段分段上下文用量 + 圆环呈现），
不属于后端 seam 收敛，与其余 21 份**无依赖关系**，故 §1 单独成行、状态亦不同：
**部分完成**（H1 数据 / H2 UI 已完成；H0 实机 usage 解析未实机确认）。

---

## 3. 搬迁导致的链接处理

搬迁前 22 份都在 `docs/design/`；搬迁后全部在 `docs/archive/2026-11/r014/`（同深度、目录同级）。

| 链接类别 | 处理 | 证据 |
|---|---|---|
| 族内互链（admission→b25、declared→b24/deepening/executor-host-seam/admission、goal-completion→goal-coverage） | **无需改动**——它们是同目录兄弟文件的**裸文件名引用**（反引号形式，非 markdown 链接），同目录搬迁后仍然成立 | `admission-module-extraction-r014-20261120.md:27` · `declared-capability-single-source-r014-20261120.md:43-45` · `goal-completion-deep-operation-r014-20261120.md:32` |
| `docs/INDEX.md` → 本族 | 22 条 design 条目重指向 `archive/2026-11/r014/...`，另加本总览作为族入口（不产生孤儿） | `docs/INDEX.md` §2.9-A/B/C/D |
| `docs/design/architecture-refactor-execution-roadmap-20261119.md` → 本族 | 6 处相对链接改为 `../archive/2026-11/r014/...`（§1.3 五条 + §3 WP-3 一条） | 该文件 `:57-61` · `:144` |
| `docs/architecture-reviews/architecture-review-20261120-latest.html` → 本族 | 3 处 `href` 改为 `../archive/2026-11/r014/...`，HTML 结构与文案未动 | 该文件 `:93-95` |
| `src/` docstring → 本族 | **本批不改**（`src/` 不在本批所有权内，且行数会影响架构体量门禁）→ 登记于 §4 交回 | §4 |

---

## 4. 待改：`src/` 3 处 docstring 路径登记（本批不改）

以下 3 处 `src/` docstring 仍指向搬迁前的 `docs/design/<r014 文件名>`。
本批**未改**（`src/` 不在本批所有权范围内），请在同仓 src 改动中一并修正——
这 3 处的**行数**会影响架构体量门禁，故本批刻意不碰 `src/`。

| # | 文件:行号 | 现有原文 | 应改为 |
|---|---|---|---|
| 1 | `src/agentnodes/kernel/agent/tools/_isolation_context.py:13` | `设计：docs/design/b23-context-crossing-r014-20261120.md（R-014 已批准 3a）。` | `设计：docs/archive/2026-11/r014/b23-context-crossing-r014-20261120.md（R-014 已批准 3a）。` |
| 2 | `src/agentnodes/kernel/agent/tools/isolation_admission.py:10` | `设计：docs/design/admission-module-extraction-r014-20261120.md` | `设计：docs/archive/2026-11/r014/admission-module-extraction-r014-20261120.md` |
| 3 | `src/agentnodes/kernel/agent/loop/_isolated_exec.py:16` | `设计：docs/design/b24-production-wiring-r014-20261120.md（R-014 已批准 4a）。` | `设计：docs/archive/2026-11/r014/b24-production-wiring-r014-20261120.md（R-014 已批准 4a）。` |

---

## 5. 归档声明

**原始 22 份已全量归档至 `docs/archive/2026-11/r014/`。**

- 归档后每份**内容逐字节不变**（仅 G3 批次族的 3 份状态行按任务要求回填，与本族无关）；
- 本文件为 r014 族的**唯一入口**，映射表 22 行与原始 22 份一一对应。

# 补测第二轮执行计划（P0-A → P1 五项）· 2026-12-04

> **性质**：执行计划（**先定方案，不含测试代码**）。上位：[第二轮审计与下一轮规划](./test-coverage-audit-and-plan-20261203.md) §10–§13。
> 第一轮七批补测已收官（四档 A 93.0 / B 87.2 / C 91.2 / H 85.1 / 合计 88.4，方向性锚已重算）；本文是**下一轮**逐批的落地方案。
> 范围：P0-A + P1 五项。P2/P3 依赖前批夹具，本文只给概要（§8），细节待夹具落地后补。

## 1. P0-A · `test_bg_proc` 墙钟抗噪（第 0 批，半天）

### 1.1 失败机理（源码级）

`foundation/utils/bg_proc.py::wait_bg` 的判定模型（:278-310）：

- **启动宽限窗**：`grace_until = start + max(10.0, poll * 5)`——**硬编码下限 10s**；
- **stall 判定**：`now - log_mtime > stall_timeout`（宽限窗过后才开始判）；
- 命中 → `kill_bg` + 返回 `(False, "stalled after …")`。

现有用例 `test_log_progress_defers_stall_indefinitely`（`tests/test_bg_proc.py:92`）：
子进程 30 步 × `sleep(0.2)` = **6s 总时长**，`stall_timeout=0.6`，`poll=0.1`。

两个叠加缺陷：

1. **6s < 10s 宽限窗** → 正常情况下 stall 判定**从未参与**，用例实际测的是空语义；
2. 重载下（`-n 12` + coverage 插桩，实测全量 7:45 vs 平时 2:55）子进程冷启动变慢，总时长被顶过 10s → stall 检查开始生效，而此时写日志间隔也被调度拉长，一旦 > 0.6s → **假杀** → `assertTrue(ok)` 红。

余量分析：`stall_timeout / 写间隔 = 0.6 / 0.2 = 3×`——对「子进程被去调度」这种噪声来说太薄。同型事故已发生两次（`c_digest` 单点采样、本例），模式是**单点墙钟采样量到的是调度噪声**。

### 1.2 修法（改测试，不改产品）

约束：宽限窗下限 10s 是产品语义（不许为测试改 `bg_proc`），所以用例**必须有意跑过 10s** 才能真测到「日志前进推迟 stall」这个语义。

| 参数 | 现值 | 新值 | 理由 |
|---|---|---|---|
| 步数 × 间隔 | 30 × 0.2s（6s） | **120 × 0.1s（12s）** | 总时长 > 10s 宽限窗 → stall 检查真正参与（约 10 次判定机会），语义不再空转 |
| `stall_timeout` | 0.6s | **2.0s** | 余量 3× → **20×**；重载下写间隔被拉长 3-5× 也不会误杀 |
| `poll` | 0.1s | 0.2s | 判定频次仍足够（每窗 10 次），减少轮询开销 |

断言锚（不变的部分）：

- 本用例：`ok is True` + 输出含 `step 119`（语义：「持续写日志的进程永不因墙钟被杀」）；
- **对侧锚不许动**：`test_stalled_process_is_killed`（静默写手，`stall_timeout=1`）必须保持「宽限窗后 → 杀 + 报 stalled」——抗噪不得放松真正的卡死检测。

docstring 记录事故（日期、7:45 跑批、机理、余量计算），与 `c_digest` 用例同一格式。

### 1.3 验证

单独跑（15 passed）→ 串行全量 → 覆盖跑批（`cov_gate --run`，插桩 + 满载是最恶劣环境）。

## 2. P1-1 · `loop/engine_adapters.py` 接线契约（第 1 批）

**为什么第一个做**：这是阶段 2 骨架瘦身的**装配面**——6 个 adapter 是 `AgentLoop` 能力进入 `LoopEngine` 的唯一通道，阶段 2 的每个 P0/P1 改动（退役 legacy、收编注入器、预算 Hook）都会碰它。当前 80.4%（33/180 未覆盖）。补它的收益是「改之前知道边界在哪」。

新文件 `tests/test_loop_engine_adapters.py`，用**最小假 loop**（duck-typing，不建真 `AgentLoop`）逐个驱动。按 adapter 列断言锚：

| Adapter | 钉住的语义（源码依据） |
|---|---|
| `LoopReasoner` | ①compaction 成功 → `ctx.messages` 被替换；失败 → 保持原值继续 LLM 调用（失败吞没）②**messages 回写**（`:98` 的 V2 修——`_make_strategy_ctx` 是浅拷贝，不回写 = assistant 轮丢失 → MiniMax 400 事故类，这条必须钉死）③llm_call 失败 → `ctx.should_stop` + `stop_reason="step_llm_call"`；output None → `should_stop` + `"llm_no_response"` ④预算记账在 after_reason 闸**之前**同步进 `ctx.tokens_used`（批次 13 翻默认后预算失效的根因）⑤per-iteration 注入器只调 `order==0`；post-response 只在**无 tool_calls** 时调 `order>=100`，返回 True → `ctx.metadata["injector_continued"]=True` ⑥注入器抛异常被吞（不阻断循环） |
| `LoopActor` | ①messages 回写（同 400 事故线）②step 失败 → `should_stop` + `"step_tool_execution"` ③output 为空 → 兜底形状 `{"tool_hashes": [], "tool_result_msgs": []}`（引擎 after_act 闸读这个键）④`_check_attempt_timeout` 被调用 |
| `LoopPrepare` | ①委托 `strategy.pre_run.handle`（custom strategy 的 pre_run 真的跑）②pre_run 失败 → **raise**（不走 `_call_step` 的降级，`try` 块外无 result 可兜）③images 注入后与 messages 不一致 → raise ④subagent 计数每 run 重置 ⑤`attach_pause` 装上 ⑥`metadata["raw_task"]` 保留原文 ⑦`loop._skeleton_ctx` 挂上（approval gate 闭包依赖） |
| `LoopIterationStart` | ①attempt 超时检查点被调 ②`wrap_up_nudge` 只在 `iteration == max(1, max_iter × ratio)` 时注入 `WRAP_UP_NUDGE_TEXT`（与 legacy 同源文案）③开关关闭 → 零操作 |
| `LoopHooks` | ①`before_run` 取 `ctx.hook_ctx`（缺失则现建）+ guardrail 扫描只 emit 不改消息路径 ②`before_iteration` **必须为空**（llm_call step 内部已发，适配器再发 = 重复）③`after_run` **幂等**（`_after_run_fired` 标记；finalization step 与引擎末尾两处都会到）④`on_error` 只记 warning |
| `LoopFinalize` | ①`max_iter` 且无终答 → 补 `"Reached max_iterations=N without a final answer."`（`LoopResult.success` 依赖它）②三件套幂等（`_ending_emitted` 见标记跳过但仍跑 finalization + git + trace close）③`finished_reason=="budget"` → 补发 `budget_exhausted`（legacy 有、skeleton 曾零信号）④`assistant_message`/`iter_end`/`loop_end` 事件形状 ⑤`_after_run_fired` 打标记 ⑥trace writer 关闭 + `trace_path` 回填 |

**夹具成本**（这是本批主要工作量）：假 loop 需要 `_call_step` / `_make_strategy_ctx` / `_strategy`（compaction/llm_call/tool_execution/pre_run/finalization 五槽）/ `_record_budget_usage` / `_afire_hooks` / `_trace_and_emit` / `_emit` / `_git_commit` / `_trace_writer` / `_effective_max_iterations` 等最小成员——全部 duck-typing 桩，不碰真 `AgentLoop` 构造。

**预期收益**：C 档 +~33 语句；更重要的是给阶段 2 铺「改动前先知道每根线通向哪」。

## 3. P1-2 · `options_tools.py` 解析性质（第 2 批）

C 档**当前最差**（28.6%，24/36 未覆盖）且从未被补。`OptionsPricingTool` 是 Black-Scholes 定价（纯数学），断言用**解析性质**而非硬编码数值（不随 scipy 版本漂移）：

- **put-call parity**：`C − P ≈ S − K·e^{−rT}`（同参数 call 与 put 各算一次，容差 1e-6 相对）；
- **delta 界**：call delta ∈ (0, 1)；put delta ∈ (−1, 0)；
- **gamma / vega > 0**（两个方向都正）；theta 的符号不assert（依赖参数，容易踩错）；
- **单调性**（可选）：spot 越大 call 价越高；
- **非法入参**：`option_type` 非 call/put、`vol≤0`、`T≤0`、`spot≤0`、`strike≤0` → 结构化错误（含 tool 名与可操作提示，走 `err_actionable`）；
- 实施时先核 `err_actionable` 的确切形状再写断言（Context First）。

依赖：scipy 已在依赖里（生产代码 `from scipy.stats import norm`）；`ToolContext` 用最小假件。预期 C 档 +~20 语句。

## 4. P1-3 · `interfaces/cli/__init__.py` 命令面（第 3 批）

**单文件最大缺口**（38.7%，202/378 未覆盖）。argparse 纯逻辑，无需真进程：

- `_build_parser()`：命令集快照（session/hangs/skills/swarm/mcp/schedule/api/webui/compact/serve 等子命令都在）+ 各子命令的必需参数；
- `_platform_arg`：canonical 与 alias 落到**同一 dest**（归一语义）；
- `main()`：无参数 → 帮助 + 非 0 退出码（以实测为准）；未知命令 → 非 0；不打印栈；
- `_dispatch_*`（session/hangs/skills/swarm/mcp/schedule/api/webui/compact/serve 十个）：monkeypatch 各命令实现为记录器，断言「派给了谁、带了什么 args」；
- `cmd_status` / `cmd_run_onboarding` / `cmd_reproduce` / `_wipe_existing_env`：读侧逻辑按可桩程度决定深度，至少覆盖分支骨架。

预期 H 档 +~90 语句（H 档最大单批收益）。

## 5. P1-4 + P1-5 · `loop/tools.py` + `context/injector.py`（第 4 批，共用夹具）

- **`loop/tools.py`**（79.0%，42/228）——工具编排：批量执行的失败语义（单个失败是否中断后续）、并行执行结果顺序稳定、重试次数与「不可重试错误」的区分、`_execute_tool_call_core` 的 kwargs 组装路径。用假 registry + 假工具（复用 `test_composite_tool.py` 的 `_FakeTool` 模式）。
- **`context/injector.py`**（81.8%，36/200）——阶段 2 S4「注入器收编 ContextHub」落点：注入去重（同段只注一次）、多注入器顺序、超长上下文截断策略、开关关闭不注入。

预期 C 档 +~65 语句。实施前按 Context First 先读两文件全文再定断言清单（本计划只锁方向）。

## 6. 每批固定验证清单

1. `git status` 碰撞检查（不碰并行会话文件）；
2. 新文件 `python -m ruff check tests/ --select I001,F401,F811,F821,F841`（lint 门禁是**测试**，会红）；
3. 新文件定向跑 + 受影响既有文件定向跑；
4. `cov_gate --run` 全量判定（**跑批期间不动任何文件**——§7.8 跑批纪律）；
5. 对覆盖目标模块做**逐文件 diff**（复用 `tmp/probe/cov_diff.py` 口径），确认「只增不减」；
6. `scripts\batch_gate.cmd` ALL GREEN。

## 7. 提交计划

每批一个路径限定中文提交（`test(<scope>): …`），只 add 本批文件：

| 批 | 提交内容 |
|---|---|
| 0 | `tests/test_bg_proc.py` |
| 1 | `tests/test_loop_engine_adapters.py` |
| 2 | `tests/test_options_pricing.py` |
| 3 | `tests/test_cli_command_surface.py` |
| 4 | `tests/test_loop_tools_orchestration.py` + `tests/test_context_injector.py` |
| 收官 | 审计文档回填执行记录 + 锚值重算（如有涨） |

不 push；提交/部署/清理由用户单独决定。

## 8. P2 / P3 概要（本文不展开）

- **P2-1** goal `store.py`/`workflow.py`（B 档剩余 204 行主力）：状态机合法转移 / 非法转移被拒 / 追加证据不丢。依赖 conftest `fresh_db` 夹具——**待 P0-P1 批落地后**先写夹具探针再定断言。
- **P2-2** goal `workflow_config`/`checkpoint_store`/`workflow_hook` + **P4** `holdout_replay.py`（唯一零覆盖模块，29 语句，评测信号链）：配置默认值与坏类型报错口径、checkpoint 读写往返、hook 触发顺序。
- **P3** 装配层（`gateway_wiring`/`rsi_wiring`，降级不抛）→ CLI 命令族（`rsi`/`slash_session`/`server`/`halt`，退出码契约）→ `backfill_event_log.py`（回填幂等，需旧库样本）。
- **P0-B 分支覆盖**：单独立项，不在本轮——`cov_gate` 加 `--cov-branch` + **独立锚**，先量基线再谈门槛；否则四档行覆盖口径整体位移，作废现有锚。

## 9. 风险与回退

| 风险 | 对策 |
|---|---|
| P1-1 假 loop 桩不到位（漏成员 → AttributeError） | 先写一个「假 loop 最小成员清单」探针跑通再铺断言；逐 adapter 提交可独立回退 |
| P1-2 scipy 版本差异导致数值漂移 | 只用解析性质与 1e-6 相对容差，不硬编码期望值 |
| P1-3 CLI 命令集随阶段 2 演进快照过时 | 快照断言只锁「存在性 + dest 归一」，不锁 help 文案 |
| 抗噪用例总时长变长（12s vs 6s） | 接受：换取真语义 + 20× 余量；若嫌慢可在 `.shard-timings` 分层 |
| 覆盖跑批期间并行干活（上轮踩过：报告互覆盖 + 7h45m） | §6-4 写死「跑批期间只等不动」 |

## 10. 退出条件

- P0-A：覆盖跑批（最恶劣环境）下 `test_bg_proc` 连续两轮绿；对侧卡死检测用例不动仍绿；
- P1 各批：定向 + 全量绿、lint 0、`cov_gate` 无回归、目标模块逐文件 diff 只增不减；
- 收官：四档全线上行（至少不跌）、方向性锚重算、审计文档 §7 风格回填执行记录与踩坑。

## 11. 诚实边界

- 覆盖收益是**估算**（按模块未覆盖行数上界），实际以逐文件 diff 为准；
- P1-4 / P1-5 的断言清单是**方向级**（未逐行读源码前不锁细节）；
- 本轮仍只做**行覆盖**；分支覆盖单独立项（P0-B）；
- 不含真 LLM / 真浏览器 / 真网络路径（opt-in 开关之外）；
- 墙钟类用例的抗噪是**降低概率**不是消除——机器真正过载时任何墙钟断言都可能红，判据是「连续两轮全量 + 单独跑都绿」。

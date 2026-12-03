# 测试覆盖审计与补测规划（2026-12-03）

> **性质**：审计 + 规划（**不含测试代码**）。数据来源：
> `tmp/probe/test_census.py`（测试目录分类）、`tmp/probe/cov_low_modules.py`（覆盖率解析）、
> 一次全量覆盖运行（`tmp/probe/cov_full.log`，8558 用例 + `--cov=agentnodes`）、
> `scripts/cov_gate.py`（分档门禁）。
> 上位：[长期路线](./agent-spine-roadmap-20261202.md)、[阶段 1 计划](./agent-stage1-bare-loop-plan-20261202.md)、
> [真机完整性矩阵](./bare-live-completeness-matrix-20261203.md)。

## 1. 测试体系现状

### 1.1 规模与配置

| 项 | 实测 |
|---|---|
| 测试文件 | **596** 个 `test_*.py` · **135,994** 行（另有 `tests/attic/` 冻结档 32 文件，已从 lint 排除） |
| 用例数 | **8,558**（185 skipped / 2 xfailed / 14 warnings） |
| 辅助设施 | `conftest.py`（553 行，含 home 沙箱 + lane 标记）、`conftest_e2e.py`(219)、`llm_client_mock.py`(149)、`visual_diff.py`(137) |
| 配置 | `pyproject.toml [tool.pytest.ini_options]`：`asyncio_mode=auto` · `asyncio_default_fixture_loop_scope=function` · `xfail_strict=true` · `timeout=180`（全局兜底）· markers：`llm/e2e/slow/live_llm` |
| 并行 | `-n 12 --dist loadgroup`（`xdist_group` 标记同组同 worker，避免并行污染） |
| 覆盖门禁 | `scripts/cov_gate.py`：四档（**A 平台内核 / B 研究域 / C 能力层 / H 兜底**），默认门槛 **90%**；显式排除外部重型域（`apps/data_source/`、`backtest_engine/`、`alpha_zoo/`、`portfolio/`、`export/`、`validation/`） |
| 分片 | `scripts/pytest_shard.py` + `scripts/run_test_matrix.py`（按 `.shard-timings.json` 时间感知均衡） |

### 1.2 类别分布（按被测主题归类，596 文件）

| 类别 | 文件 | 行数 | 备注 |
|---|---|---|---|
| 其他/杂项 | 227 | 44,093 | 分类器落点集中于此（多为一词主题，如 `test_init_wizard`/`test_ticket_assignment`） |
| session / 事件溯源 | 84 | 22,005 | 含 `test_event_sourcing_edge_cases_v2..v6`（各 ~760–960 行的重复家族） |
| gateway / 入口 | 47 | 11,632 | `test_chat_control_contract.py` 1,171 行（全仓最大测试文件） |
| **loop / engine 骨架** | **42** | **10,926** | `test_agent_loop.py` 642 / `test_agent_loop_node.py` 467 / `test_engine_parity.py` 422 |
| 记忆 / 上下文 | 41 | 9,951 | compaction 家族占大头 |
| LLM / 适配器 | 32 | 8,981 | |
| 工具 / 工具集 | 39 | 8,358 | |
| 评估 / 进化 | 32 | 8,189 | |
| 权限 / 隔离 | 19 | 4,374 | |
| 接口 / 前端契约 | 18 | 4,379 | |
| 协议 / 数据完整性 | 10 | 2,042 | |
| 脚本 / 架构门禁 | 5 | 1,064 | 含 `test_lint_hygiene_guard.py`（本轮扩展了 tests 侧零断言） |

**结构性观察**：测试量与被测对象**不成比例**的两处——
`event_sourcing_edge_cases_v2..v6` 五个近千行文件（≈4,400 行）疑似**同族重复**，
而 `kernel/agent/loop/engine.py`（319 语句、阶段 2 的主战场）只有 42 个相关测试文件覆盖。

### 1.3 覆盖率实测（`--cov=agentnodes`，全量）

| 档位 | 语句 | 未覆盖 | 覆盖率 | 90% 门禁 |
|---|---|---|---|---|
| A 平台内核 | 6,671 | 473 | **92.9%** | ✅ 达标 |
| B 研究域 | 2,327 | 325 | **86.0%** | ❌ 未达标 |
| C 能力层 | 11,233 | 1,226 | **89.1%** | ❌ 未达标 |
| H 兜底 | 17,822 | 2,731 | **84.7%** | ❌ 未达标 |
| 合计 | 38,053 | 4,755 | **87.5%** | — |

**四档里只有 A 达标**。缺口集中在 **H 兜底（2,731 行）** 与 **C 能力层（1,226 行）**。

## 2. 关键未覆盖路径（按模块实测）

### 2.1 C 能力层（缺口 1,226 行）—— 与我们的核心任务区高度重合

| 覆盖率 | 缺口 | 模块 | 为什么重要 |
|---|---|---|---|
| **11.9%** | 86/102 | `kernel/agent/tools/_isolation_worker.py` | 隔离执行 worker —— 子进程侧的**真实执行**几乎没测（只测了宿主侧接线） |
| 28.6% | 24/36 | `kernel/agent/builtin_tools/options_tools.py` | 内置工具 |
| 50.8% | 18/47 | `kernel/agent/runtime/tool_exec.py` | **工具错误信封**（我们刚在真机 m12 用到它） |
| 55.4% | 53/138 | `kernel/agent/plugins/combo.py` | 组合工具（工作流节点依赖它） |
| 63.9% | 36/106 | `kernel/agent/loop/stream.py` | **流式协议**（text/thinking delta）—— 流式是 Web 首屏体验的命脉 |
| 76.7% | 68/319 | `kernel/agent/loop/engine.py` | **阶段 2 的主战场**（骨架引擎） |
| 79.0% | 42/228 | `kernel/agent/loop/tools.py` | 工具编排（批量/并行/重试） |
| 78.9% | 23/125 | `kernel/agent/telemetry/agent_telemetry.py` | trace/metrics 出口 |
| 79.8% | 13/81 | `kernel/agent/signals/pause.py` | **HITL 挂起原语**（阶段 2 S3 的落点） |
| 79.4% | 5/30 | `kernel/agent/runtime/sync_bridge.py` | 同步桥（legacy 路径依赖） |

### 2.2 H 兜底（缺口 2,731 行）

| 覆盖率 | 缺口 | 模块 | 判断 |
|---|---|---|---|
| 23.4% | 28/39 | `interfaces/cli/commands/rsi.py` | CLI 薄壳 |
| 38.7% | 202/378 | `interfaces/cli/__init__.py` | **CLI 入口层**，用户直接接触 |
| 40.7% | 48/88 | `evals/run_evals_llm.py` | **评测执行器** —— eval 是我们所有「成功率」结论的来源 |
| 56.6% | 44/112 | `kernel/session/backfill_event_log.py` | 事件回填（历史数据迁移路径） |
| 59.2% | 56/150 | `interfaces/rsi_wiring.py` | RSI 装配 |
| 60.8% | 64/183 | `evals/golden_sets.py` | **金标准集**（held-in/held-out 拆分逻辑） |
| 63.6% | 36/109 | `interfaces/gateway_wiring.py` | 网关装配 |
| 66.2% | 41/129 | `interfaces/cli/halt.py` | 外部终止信号 |

### 2.3 B 研究域（缺口 325 行）

| 覆盖率 | 缺口 | 模块 |
|---|---|---|
| **54.1%** | 13/33 | `apps/goal/validator_registry.py` |
| **55.4%** | 16/40 | `apps/goal/store_utils.py` |
| 75.9% | 116/554 | `apps/goal/store.py` |
| 75.9% | 88/422 | `apps/goal/workflow.py` |
| 77.7% | 22/125 | `apps/goal/workflow_config.py` |

### 2.4 A 平台内核（缺口 473 行，唯一达标档）

`foundation/storage/sqlite.py` 69.6%（28/114）· `kernel/runtimes/nodes/llm.py` 77.8% ·
`foundation/storage/db_backend.py` 77.9% · `kernel/runtimes/executor_bridge.py` 79.4%（**且其测试本身有时序不稳定**，见 §4）·
`foundation/llm/provider/channel_spec.py` 79.9% · `kernel/gateway/singleton.py` 82.6% ·
`foundation/llm/vision.py` 83.0%（**我们 M3-D 新增的模块**）· `foundation/llm/model_catalog.py` 83.3%。

### 2.5 零覆盖与命名盲区

- **零覆盖模块（100% 未覆盖，≥20 语句）**：`kernel/evolution/holdout_replay.py`（29 语句）——唯一的一个。
- **未被任何测试文件名/文本直接提及的模块 32 个 / 4,382 行**，集中在：
  `kernel/agent/loop/_isolated_exec.py`(389) · `interfaces/gateway/_wiring.py`(253) ·
  `interfaces/cli/__main__.py`(237) · `kernel/evolution/evolution_io/agent.py`(232) ·
  `foundation/llm/provider/dsml/_patterns.py`(226) · `kernel/agent/builtin_tools/web_tools.py`(223) ·
  `kernel/agent/tools/_isolation_worker.py`(213) · `foundation/llm/provider/channel_spec.py`(211) ·
  `kernel/agent/tools/isolation_worker/context.py`(195) · `evals/run_evals/_llm.py`(191) ·
  `apps/workspace/setup.py`(168) · `foundation/storage/db/_backend.py`(162) · …

## 3. 高风险模块（按「改动的破坏半径 × 当前覆盖」排序）

| # | 模块 | 风险来源 | 现状 |
|---|---|---|---|
| R1 | `kernel/agent/loop/engine.py` | 阶段 2 主战场；**两块石头之一**；pre_act/precheck 闸位语义 | 76.7%，且我们刚改过（缺口 A/B 裁决） |
| R2 | `kernel/agent/loop/core.py` | 1,824 行混合体；legacy 与 skeleton 共存 | 覆盖中等，但 parity 测试只对 5 个场景 |
| R3 | `kernel/agent/loop/stream.py` | 流式协议 —— SSE 逐字渲染的命脉 | **63.9%** |
| R4 | `kernel/agent/tools/_isolation_worker.py` | 子进程真实执行；安全边界 | **11.9%**（几乎裸奔） |
| R5 | `kernel/agent/signals/pause.py` | HITL 挂起原语（阶段 2 S3 落点） | 79.8% |
| R6 | `foundation/llm/vision.py` | **M3-D 新增**，本次才进主干；能力 gating 的 fail-closed 语义 | 83.0%，但**无 loop 级 e2e** |
| R7 | `evals/run_evals_llm.py` + `evals/golden_sets.py` | **所有「成功率」结论的来源**；eval 本身出错会让我们误判 | 40.7% / 60.8% |
| R8 | `kernel/runtimes/executor_bridge.py` | 进程池；**其测试已出现时序不稳定**（§4） | 79.4% |
| R9 | `apps/goal/store.py` + `workflow.py` | goal 是唯一大业务域，缺口 204 行 | 75.9% |
| R10 | `kernel/agent/plugins/combo.py` | 工作流节点依赖组合工具 | 55.4% |

## 4. 测试基建自身的两个缺陷（先于补测修，否则补测不可信）

1. **假超时**：`tests/test_executor_bridge.py::test_cancel_with_no_in_flight_keeps_pool_alive`
   在覆盖模式下失败（`collect timeout 10.0s`，12 worker + 插桩放慢 spawn 冷启动），
   单独跑通过。该文件 docstring **已记录过同类历史**（曾把 timeout 从 3s 提到 10s）。
   → 症状是**测试时间预算不足**，不是产品缺陷；但它让「覆盖率门禁跑批」不可信。
2. **覆盖率门禁从未在 CI 跑**：`scripts/cov_gate.py` 需要人工先跑 `--cov` 再解析日志，
   没有一键入口 → **四档全部未达标（B/C/H）这件事没人被自动告知**。

## 5. 补测规划（按投入产出比排序）

> 原则：**最小改动、显著提升覆盖率与回归保护**。优先补「当前 0 覆盖 / 低覆盖但高风险」
> 的路径，而不是给已覆盖良好的模块加厚用例。

### P0 · 修基建（不补业务测试，先让后续补测可信）

| 目标 | 场景 | 预期验证点 | 依赖 | 产出 |
|---|---|---|---|---|
| P0-1 `test_executor_bridge.py` | 假超时：用例级 timeout 提到 30s（或按 `.shard-timings` 给 spawn 类用例单独预算），并在 docstring 记录「插桩下 spawn 冷启动」实测 | 覆盖模式 + 满载下不再假失败 | 无 | 1 文件改动 |
| P0-2 覆盖率一键入口 | `scripts/cov_gate.py` 支持直接读 `.coverage`（`coverage json`）或加一个 `--run` 模式 | 覆盖率门禁可进 CI，缺口被自动暴露 | 依赖 P0-3 的基线文件 | 1 脚本 + CI 接线 |
| P0-3 覆盖率基线快照 | 记录四档当前值（A 92.9 / B 86.0 / C 89.1 / H 84.7 / 总 87.5）作为「只许涨」的方向性锚（类比 `collect_anchor.json`） | 补测能被度量：新增覆盖必须让锚涨 | 无 | 1 个 JSON + 门禁接线 |

### P1 · 高风险低覆盖（回归保护收益最高）

> **执行状态（2026-12-03）**：P1-1 ~ P1-6 **全部完成**，实施记录见 §7.2（P1-1/P1-2）、§7.3（P1-3/P1-5/P1-6）、§7.4（P1-4，含定性修正）。

| 序 | 目标模块 / 场景 | 预期验证点 | 覆盖收益（估算） | 依赖 |
|---|---|---|---|---|
| **P1-1** | `kernel/agent/loop/engine.py`：**pre_act 闸位**（我们刚改的缺口 A 修复所在）——熔断打开时工具**不执行** + breaker 错误回灌 + 跳 ACT | 闸位语义被门禁钉住，防止回退到「熔断无效」 | C 档 +~40 语句 | 需一个可控熔断器 fake（`strategy.resilience` 槽可覆盖） |
| **P1-2** | `kernel/agent/loop/engine.py`：**attempt 超时分类**（缺口 B 修复所在）——`finished_reason=timeout` 不被降级成 error；`error` 文本保留 | 超时与真错误可区分 | C 档 +~25 | 无 |
| **P1-3** | `kernel/agent/loop/stream.py`（63.9%）：**流式协议序列**——`text.started`→`text_delta`→`text.ended` 顺序、`thinking_delta` 与 text 的先后、tool_call delta 跨 chunk 拼接 | 流式渲染不乱序（SSE 首屏体验的命脉） | C 档 +~30 | 已有 `StreamChunk` 假件 |
| **P1-4** | `kernel/agent/tools/_isolation_worker.py`（**11.9%**）：子进程 worker 的**真实执行**（跑一个真函数、返回结果、异常路径） | 隔离执行不是空壳；安全边界可信 | C 档 +~60（覆盖率跃升最大） | 需要 spawn 环境（已有 `test_isolation_channel.py` 可复用） |
| **P1-5** | `kernel/agent/runtime/tool_exec.py`（50.8%）：错误信封的**分类与截断**（`classify_tool_output` / `render_history_output` / 30k 截断 / 大结果头尾切） | 与我们真机 m5 观察到的行为一致 | C 档 +~18 | 无 |
| **P1-6** | `foundation/llm/vision.py`（83.0%）：`model_supports_images` 的 **fail-closed** 分支（config=None / 未在 catalog / override=True） | 能力 gating 的三条边界（M3-D 的核心语义） | A 档 +~4（语句少但**语义权重高**） | 无 |

### P2 · 评测链（决定我们所有「成功率」结论的可信度）

| 序 | 目标 | 预期验证点 | 覆盖收益 | 依赖 |
|---|---|---|---|---|
| P2-1 | `evals/golden_sets.py`（60.8%）：**held-in/held-out 拆分确定性**（sha256(task_id) 规则）、`seed` 注入、held-out **不在仓库内** | 评测集不被泄漏/漂移；拆分可复现 | H 档 +~40 | 无 |
| P2-2 | `evals/run_evals_llm.py`（40.7%）：**评分口径**（`expected_tools`/`forbidden_tools`/`must_contain` 的判定与阈值） | 「成功率」这个数字本身可信 | H 档 +~40 | 无 |
| P2-3 | `evals/run_evals/_llm.py`（未提及）：评测 LLM 调用路径 | 评测链路可跑 | H 档 +~30 | P2-2 |

### P3 · 业务域与装配层

| 序 | 目标 | 预期验证点 | 覆盖收益 | 依赖 |
|---|---|---|---|---|
| P3-1 | `apps/goal/validator_registry.py`（54.1%）+ `store_utils.py`（55.4%） | 校验注册与存储工具的边界行为 | B 档 +~29 | 无 |
| P3-2 | `apps/goal/store.py` / `workflow.py`（各 ~76%） | goal 主干路径 | B 档 +~204 | P3-1 |
| P3-3 | `interfaces/gateway_wiring.py`（63.6%）、`interfaces/rsi_wiring.py`（59.2%） | 装配层（错一处 = 整条链不通） | H 档 +~92 | 无 |
| P3-4 | `interfaces/cli/__init__.py`（38.7%，202 行缺口） | CLI 入口的用户可见行为 | H 档 +~202 | 无 |
| P3-5 | `kernel/session/backfill_event_log.py`（56.6%） | 历史数据回填（升级路径） | H 档 +~44 | 需构造旧库样本 |
| P3-6 | `kernel/agent/plugins/combo.py`（55.4%） | 组合工具（工作流节点依赖） | C 档 +~53 | 无 |
| P3-7 | `kernel/agent/signals/pause.py`（79.8%） | HITL 挂起/恢复（阶段 2 S3 落点） | C 档 +~13 | P1 组的引擎夹具 |

### P4 · 观察项（记录，暂不排期）

- `kernel/evolution/holdout_replay.py`（**零覆盖**）：29 语句，是唯一的零覆盖模块。
  若它属于「评估信号源」链，应与 P2 同批补；否则记录为已知空白。
- `foundation/storage/sqlite.py`（69.6%）：A 档唯一明显低覆盖的存储件。

## 6. 推荐生成顺序（依赖已排）

```
第 0 批  P0-1 假超时修（1 文件）
              ↓ 让覆盖跑批可信
第 1 批  P0-2 + P0-3 覆盖率一键入口 + 只许涨的基线锚（2 文件 + CI）
              ↓ 让补测可度量
第 2 批  P1-1 + P1-2  引擎闸位与超时分类（我们刚改的两处，先钉住）
              ↓ 夹具可复用
第 3 批  P1-3 + P1-5 + P1-6  流式协议 / 错误信封 / vision fail-closed
              ↓
第 4 批  P1-4  隔离 worker 真实执行（覆盖率跃升最大，但需 spawn 环境）
              ↓
第 5 批  P2-1 → P2-2 → P2-3  评测链：拆分 → 评分 → 调用
              ↓
第 6 批  P3-1 → P3-2  goal 域（低覆盖先行，再主干）
              ↓
第 7 批  P3-3 ~ P3-7  装配层 / CLI / 回填 / combo / pause
```

**排序理由**：
1. **P0 先行**——覆盖跑批现在不可信（假超时），先修再补，否则每次补测都在跟噪声搏斗；
2. **P1-1/P1-2 最优先**——它们是**本轮刚改动的两处语义**（缺口 A/B 裁决），回归保护价值最高、测试成本最低（都是引擎级、无需 spawn/网络）；
3. **P1-3/P1-5/P1-6 次之**——纯函数/协议类，夹具现成，改动小；
4. **P1-4 单独放**——覆盖率收益最大（+60 且从 11.9% 起跳），但需要 spawn 环境与更长的运行时间，风险与耗时都更高，不宜与前面混批；
5. **P2 评测链单独成链**——它不是「补覆盖率」，是**校验我们所有结论的可信度**（顺序上应在任何以「成功率」为依据的决策之前）；
6. **P3 按域从低到高**——`goal` 域缺口 325 行集中在 4 个文件，先补 validator_registry/store_utils 再补 store/workflow。

## 7. 补测执行记录（实施侧回填）

> 审计只给规划；本节记录**实际执行**的批次与实测结果，与 §5 的规划表对照。

### 7.1 批 0 · P0 修基建（已完成，提交 `62df5035`）

| 项 | 交付 | 实测 |
|---|---|---|
| P0-1 | `tests/test_executor_bridge.py` 夹具改**模块级共享池** + 预热 job + `drain_events()`；该用例 job timeout 10→30s | 本文件 26.07s→7.65s（无覆盖）/ 28.97s→8.44s（有覆盖），10 passed |
| P0-2 | `scripts/cov_gate.py` 新增 `--run`（自跑 pytest 再判定）/ `--strict` / `--update-baseline` / `--baseline` | `--run` 一键跑通 |
| P0-3 | `tests/baselines/coverage_baseline.json`（四档 + 合计方向性锚，只许涨不许跌） | 回归检测实测有效：临时把 H 锚抬到 95.0 → 判「❌ 回归」退出码 1，随后还原 |
| 接线 | `scripts/batch_gate.cmd` 新增 `[cov]` 步骤（读最近一次覆盖日志判定，**不重跑全量**；完整跑批用 `cov_gate.py --run`） | batch_gate ALL GREEN |

**踩坑（已写进 `batch_gate.cmd` 文件内注记）**：该文件头明写「纯 ASCII by purpose——GBK 控制台，非 GBK 字符会 abort」，第一版加中文注释导致 GBK 解码 UTF-8 吞换行，整个文件解析被破坏（出现 `'.'` / `'cho'` / `'FAILED'` 等命令片段报错）。已全部改回纯 ASCII。

### 7.2 批 2 · P1-1 / P1-2 引擎闸位门禁（已完成）

**新增**：`tests/test_loop_engine_gates.py`（23 例，引擎级单元测试，**零外部依赖**：不需模型 / 网络 / spawn）。

选择引擎级而非 `AgentLoop` 装配级的理由：缺口集中在**闸位分派分支**（阶段 2 骨架瘦身的改造面），而装配层接线正确性已由 `tests/test_loop_engine_equivalence.py` 与 `tests/test_loop_gap_adjudication.py` 覆盖。

| 组 | 覆盖的未覆盖分支 | 断言要点 |
|---|---|---|
| pre_act | STOP 跳过 ACT / CONTINUE + 熔断标记 | 工具**不执行** + breaker 错误以 tool 消息**双线回灌**（`state.messages` 与 `result.messages` 同序列）+ 标记被消费 |
| after_act | EXIT / STOP / hashes 喂窗 | EXIT → `finished_reason="exit"` + `_ending_emitted`；EXIT **不覆盖**已写好的 `finished_reason`；hashes 同时走 payload 与 `record` 两条路径 |
| after_observe | EXIT / STOP | 第四闸分派语义（默认零 decider，运行时零变化） |
| 失败分类 | REASON 失败 / ACT 失败 / 引擎级异常 | error 事件 + `result.error` + `state.stop_reason="error"` + `on_error` 钩子 |
| budget 映射 | `_apply_budget_finished` 两条分支 | `budget*` → `finished_reason="budget"`；`decider_*` 前缀**不**映射（崩溃 ≠ 超支） |
| 协议 | 异步 decider / 异步 handler | `handle` 返回 coroutine 时被 await（否则 coroutine 会被当成 output） |
| HITL | pause → resume → 闸位重跑 | pause 事件被 yield + 恢复值进 `ctx.resume_value` + 闸位重跑 + 单次挂起不变量 |

**顺带记录的观察项（未修，留阶段 2）**：引擎的三条失败分支只写 `state.stop_reason`，**不写** `result.stop_reason`（其余分支都写）→ 调用方从 result 读终止原因拿不到 `"error"`（done 事件里的 `stop_reason` 是对的）。用例断言的是 `state.stop_reason`（当前契约），**未**对 result 侧做断言，以免将来统一时被误判为回归。

**实测覆盖率变化**（全量 `cov_gate --run`，逐文件 diff 确认只此一个文件变动）：

| 对象 | 补测前 | 补测后 |
|---|---|---|
| `kernel/agent/loop/engine.py` | 76.7%（68/319 未覆盖） | **89.0%（35/319 未覆盖）** |
| C 能力层（引擎所在档） | 89.09% | **89.38%** |
| 合计 | 87.49% | **87.58%** |

未覆盖行逐条 diff（`+33 covered / -0 covered`）确认：**只增不减**，无「测出新分支反而掉覆盖」的副作用。

**取整缺陷（P0-3 自带，本批发现并修）**：锚值写入用 `round(v, 1)`、判定显示用 `:.1f`，两者在 92.85 这种值上不一致（前者 92.9、后者 92.8）→ 显示上出现「92.8% vs 锚 92.9%」这种**看着像掉的假象**（A 档实际两次数完全相同：477 未覆盖）。已把锚值写入改成**向下取整**（保守：实测值必须跨过下一个十分位才算涨），并重算锚值。

### 7.3 批 3 · P1-3 / P1-5 / P1-6 协议与能力层（已完成）

三个新文件，**纯函数 / 假件级**，零外部依赖（不需模型 / 网络 / spawn）：

| 文件 | 目标 | 覆盖前 | 覆盖后 |
|---|---|---|---|
| `tests/test_loop_stream_protocol.py`（12 例） | `kernel/agent/loop/stream.py` 同步路径 `_stream_chat` | 63.9%（36/106 未覆盖） | 见下（同步路径**从零覆盖**） |
| `tests/test_tool_exec_envelope.py`（16 例） | `kernel/agent/runtime/tool_exec.py` | 50.8%（18/47 未覆盖） | **100%** |
| `tests/test_vision_fail_closed.py`（14 例） | `foundation/llm/vision.py` | 83.0%（4/31 未覆盖） | **100%** |

**P1-3 的关键发现**：未覆盖的 36 行**正好是整个同步路径**（第 40–124 行 `_stream_chat`）——异步路径 `_astream_chat` 有测试覆盖，**同步路径全仓没有任何测试真正执行过它**（`tests/test_streaming_chat_path.py` 只把它 stub 掉）。流式协议是 SSE 首屏体验的命脉，事件顺序错 = 前端渲染错位。本批钉住的协议：

- **事件顺序**：`thinking_start` → `text.started` → `thinking_delta` → `thinking_done` → `text_delta` → `thinking_end` → `text.ended`；thinking 块必须先建（前端按事件序持久化 parts）；
- **id 纪律**：同轮 `text_id` / `think_id` 各自一致且互不相同（前端按 id 路由 delta 到正确的 part）；
- **tool_call delta 跨 chunk 拼接**（OpenAI SSE 的 arguments 分片）+ index 跳号补位（无 name 的空位在组装响应时被过滤）；
- **usage 只在末尾发一次**（per-chunk 发会淹没 `text_delta` 并双计输入 token）；
- **异常路径**：流中断先补发 `thinking_end` / `text.ended` 再抛（前端不留悬挂块）。

**P1-5 的关键语义**：`build_tool_kwargs` 注入 `workspace` / `session_id` / `ctx` / `extra` 时**不覆盖工具自己声明的同名参数**（改错 = 工具拿到宿主路径而不是它要的路径，跨项目读写风险）；`render_history_output` 在主渲染器异常时降级成「头尾切 + 截断标记」（真机 m5 场景：大结果截断到 30k 内仍能看到结果两端）。

**P1-6 的关键语义**：`split_image_message_content` 对非法 part / 非法 URL / 不支持类型**必须抛 ValueError**（静默丢图 = 模型以为看到了图）；`model_supports_images` 在 `config=None` / 无 provider-model / catalog 只给 fallback 条目时一律 **fail-closed**（不支持就是不支持），显式 override 优先于 catalog。

### 7.4 批 4 · P1-4 隔离 worker 协议门禁（已完成，改写了该补测项的定性）

**新增**：`tests/test_isolation_worker_protocol.py`（23 例，进程内驱动，1.3s）。

**审计里的定性需要改**：`kernel/agent/tools/_isolation_worker.py` 被记成「11.9%，几乎裸奔」——但那是**测量假象**：worker 是**独立子进程**执行的（`python -m ..._isolation_worker --worker`），coverage 只统计父进程，子进程的代码行**永远进不了报告**。事实上 `tests/test_isolation_channel.py` 已经真 spawn 端到端跑过它（真审批往返、真工具执行）。

所以这个补测项的价值**不是**「补覆盖率」，而是：

1. 把 worker **在进程内驱动一遍**（stdin 喂任务行 / stdout 收协议帧）→ 它的行从此在报告里**可见**，后续改动掉行会立刻显形；
2. 把**协议契约**钉死（安全边界的行为错误不会在父进程里显形，父进程只看到「结果行缺失」）。

实测：`_isolation_worker.py` **11.9% → 100%**（102 语句 / 0 未覆盖 / 0 半分支）。

钉住的协议：任务信封版本不兼容 → 结构化错误行且 worker 不毒化 · 缺 call_id → 拒绝 · `op=permission_response` 行不是任务（跳过）· 白名单外 ctx 键 → 拒绝（回调暗道不跨界）· `ctx_v` 不兼容 → 拒绝 · 解码器抛非预期异常 → 结构化错误行 · 未知工具 → 结构化错误 · 工具本体抛异常 → 结构化错误 · 真实工具（write）在 worker 内执行且写根保护生效 · 审批往返 allow/deny · 审批无响应 → 退出不挂死 · stdout guard 幂等（协议通道不被二次改写）。

**不替代**真 spawn 的端到端验证（那部分仍由 `test_isolation_channel.py` 负责，win32 gate）——本文件验证 worker 内部的协议与分支，进程隔离本身由那份用例负责。




## 8. 本次审计的诚实边界

- 覆盖率是**行覆盖**（term 报告），**未开分支覆盖**（`--cov-branch`）→ 分支密集处（`engine.py` 的闸位判定、`deciders.py`）真实风险被低估；
- 分档口径复用了 `cov_gate.py` 的规则（A/B/C/H + 外部重型域排除），与门禁一致，但**该门禁未接 CI**（§4-2）→ 当前数值是**人工快照**，下一次补测后需重测更新基线；
- 「未被测试提及的 32 个模块」是**命名启发式**结果（模块名 token 未出现在测试文本/文件名中），不等于零覆盖——`evals/run_evals_llm.py` 实际有 40.7% 覆盖；
- 分类器把 227 个文件（38%）归入「其他/杂项」，类别归属偏粗；
- 一次覆盖全量里出现 1 个失败（§4-1），因此**本审计的覆盖率数字取自该次运行的报告**，但用例结果以无覆盖模式的干净全量（8,558 passed）为准。

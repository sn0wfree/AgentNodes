# A1' 最小实验读数（2026-12-06）

> 状态：**已完成 —— 候选通过双门，已批准并激活（go）**。
> 本文只记录实测读数；A1' 验证的是**链路**，不是条款效应量（见 §4）。

## 0. 读数沿革（两批，不可跨批比较）

| 批次 | 基线 | 候选 | 结论 |
|---|---|---|---|
| 第一批（12-06 早） | held-in 0.9650 / held-out 0.8200（**held-out 混进 1 条 429**） | 未跑通（10/10 收到 429，gate escalate 拒绝） | 基础设施失败，无结论 |
| 第二批（12-06 晚，本文） | held-in **0.9150** / held-out **0.8400**（**0 错误**） | held-in **0.9650** / held-out **0.8600** | **通过并激活** |

第一批基线不可用：`evaluator-score` 那条任务混进一次 HTTP 429
（`已达到 Token Plan 用量上限`），分数含噪声。第二批的 baseline 与 candidate
**同批重跑**（同一份源码快照、同一 provider/model、同一 seed），
两批之间不做任何跨环境比较。

## 1. 实验设置

| 项 | 值 |
|---|---|
| 目标组件 | `prompt`（`role=researcher`） |
| 删除条款 | `researcher.md` 第 13 行：`> 6. **自检（MANDATORY）**：返回前，自己先解析一次，确保所有必需字段存在且类型正确。` |
| 提案形状 | `{"researcher": {"text": <删除该行、其余逐字不变>}}` |
| 基线文本 → 候选文本 | 3,144 chars → 3,092 chars（删除 52 chars） |
| 候选 SHA-256 | `75452fba3fbfcc588d6d040557993d9a61f50bc956922b74f97de7003215f7bc` |
| 提案 ID | `gpr-fcb340b3-9ee8-4b45-8bf9-bd61cd9805ab` |
| held-in | 47 行中 `evaluated=True` **39 条**，`select_tasks(seed=0, size=10)` |
| held-out | 23 行中 `evaluated=True` **23 条**，`select_tasks(seed=0, size=5)` |
| runner | `run_golden_eval` 默认 `_run_one`（真实 LLM；`max_iterations=6`） |
| provider | minimax / `MiniMax-M3.1-Flash` |
| gate 参数 | `min_cost_samples=1`（实验放宽；生产仍为 3）；held-out 门已接线 |
| 固定 seed | 0 |
| 源码 | 冻结快照 `tmp/_a1_src`（与运行时 `src/` 逐字节一致，已核） |

**为什么放宽 `min_cost_samples`**：seed=0 的 10 条 held-in 样本里只有
`budget-small-token` 一条带 `budget_max_tokens`，生产阈值 3 会让成本闸
直接 escalate，A1' 就看不到 `pending_review`。本次把成本只作为观测维度，
能力闸与 held-out 门的阈值不变；这是实验参数，不是生产配置。

## 2. 基线读数（真实 LLM，第二批）

### held-in（10 条）

| 指标 | 值 |
|---|---|
| metric | **0.9150** |
| tasks_run / selected | 10 / 10 |
| errors | **0** |
| cost（带预算样本） | 0.0000（1 条） |
| tokens（无预算样本） | 4,621.44（9 条） |
| duration_ms_mean | 53,187 ms |

逐条分数：

| task | total |
|---|---|
| write-strategy-file | 1.0 |
| critic-review | 1.0 |
| partial-tool-success | 1.0 |
| budget-small-token | 0.85 |
| skill-lookup | 1.0 |
| write-then-diff | 1.0 |
| regime-dependence | 1.0 |
| lookahead-bias-guard | 0.5 |
| pub-swe-dict-keys-type | 0.9 |
| pub-fin-units | 0.9 |

### held-out（5 条）

| 指标 | 值 |
|---|---|
| metric | **0.8400** |
| tasks_run / selected | 5 / 5 |
| errors | **0** |
| error_rate | 0.0 |
| tokens | 3,108.60（5 条） |
| duration_ms_mean | 35,450 ms |

逐条分数：

| task | total |
|---|---|
| pub-fin-data-snooping | 0.9 |
| backtest-diagnose | 0.8 |
| list-history-only | 1.0 |
| pub-agent-partial-tool | 0.9 |
| evaluator-score | 0.6 |

基线总墙钟 711.06 s。**这一批基线是干净的**：两集 errors 均为空、
`skipped=false`、error_rate 0.0 —— 与第一批不同，没有 429 噪声。

## 3. 候选与 gate（实测：通过）

候选装配先通过 `ExpressionSnapshot` 确认：

| 字段 | 基线 | 候选 | 变化 |
|---|---|---|---|
| `system_prompt_sha256` | `2bb4b229…` | `86b186b9…` | **是** |
| `skill_set_sha256` | `74234e98…` | `74234e98…` | 否 |
| `tool_set_sha256` | `74234e98…` | `74234e98…` | 否 |
| `compact_config_sha256` | `44136fa3…` | `44136fa3…` | 否 |

随后跑真实 gate（held-in 10 条候选 replay；held-out 门已接线）：

| 项 | 值 |
|---|---|
| gate 状态 | **pending_review**（两门均过） |
| gate 墙钟 | 472.87 s |
| 能力闸 | `metric 0.9150 -> 0.9650`，degradation **-5.46%**（负值＝变好） |
| held-out 闸 | baseline 0.84 → candidate 0.86，degradation **-2.38%**，阈值 0.2 |
| 成本闸 | 通过；`tokens_degradation=-6.08%`；`cost_saturated=true`（仅 1 条带预算样本） |
| 批准 | `approved_by=a1-prime-operator` |
| 激活 | `version_id=gv-1e6b634e` |
| 激活后 resolve | `resolved_roles=["researcher"]`，`resolved_text_matches_candidate=true` |
| `ProposalStore` 事件 | `created → validated → approved → activated` |

**本轮读数的诚实边界（关键）**：

1. **「变好」不能当结论**。同一份配置（基线）在两批之间的 held-in 读数是
   0.9650（第一批）与 0.9150（第二批）——**同一 seed、同一任务集、同一模型**，
   差 0.05；即 `lookahead-bias-guard` 第一批 1.0、第二批 0.5。
   也就是说 10 条任务的 run-to-run 方差本身就有一个任务的量级。候选的
   +0.05 落在这个方差带内，**只能读作「无退化」，不能读作「删掉条款让模型变强」**。
2. **样本量**：10 + 5 条、单次运行、单一 seed。它回答的是「这次改动有没有明显
   退化」，不回答「条款本身有没有用」。
3. **delete 一条 MANDATORY 约束而分数不降**本身值得警惕：可能说明该约束在这批
   任务上无区分力，也可能是方差。要判定需多 seed / 多批重复。
4. **成本维度样本不足**：held-in 只有 1 条带 `budget_max_tokens`，
   `cost_degradation=null`、`cost_saturated=true`；成本闸本次是
   「未观测到退化」，不是「观测到不退化」。

## 4. 判读

- **A1' 通过（go）**：候选在能力闸与 held-out 闸上均**无退化**（两闸退化均为负值），
  成本闸未见退化，批准后激活成功，激活后 `resolve()` 读到候选文本
  （`resolved_text_matches_candidate=true`）。这验证的是**链路**：
  提案 → gate → 审批 → 激活 → 装配期生效，全链在真实 LLM 上跑通。
- **A1' 没有验证的**：条款效应量。「删掉自检条款」与「分数变化」之间在本轮数据上
  **不构成因果结论**（见 §3 边界 1）。
- 后续若要判条款效应，需：多 seed 重复 + 扩大样本 + 固定 provider/model/任务集，
  并逐批同批重跑 baseline 与 candidate。

## 5. 复现

```bash
# 全链（baseline 与 candidate 同批）
python tmp/_a1_run_20261206.py --stage all
```

产物（不入库）：`tmp/a1_prime_20261206/baseline.json`、
`proposal.json`、`result.json`、`proposals.jsonl`。

**复现脚本不入库**（`tmp/` 被 .gitignore 忽略），且它读的是**当时的源码快照**
`tmp/_a1_src`。本轮快照用于隔离并行会话的在途改动；复现时若工作树已变，
应把脚本里的 `sys.path.insert(0, str(ROOT / "tmp" / "_a1_src"))` 指向当前源码，
或重新做一份快照再跑——**否则测的不是本轮记录的代码**。

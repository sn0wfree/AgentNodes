# A1' 最小实验读数（2026-12-06）

> 状态：**基线已完成；候选/gate 因 HTTP 429 未能验证（未完成）**。
> 本文只记录实测读数，不把单次 A1' 读数当成条款效应量；最终判读以 §4 为准。

## 1. 实验设置

| 项 | 值 |
|---|---|
| 目标组件 | `prompt`（`role=researcher`） |
| 删除条款 | `researcher.md` 第 13 行：`> 6. **自检（MANDATORY）**：返回前，自己先解析一次，确保所有必需字段存在且类型正确。` |
| 提案形状 | `{"researcher": {"text": <删除该行、其余逐字不变>}}` |
| 基线文本 | 3,144 chars → 候选 3,092 chars（删除 52 chars） |
| 候选 SHA-256 | `75452fba3fbfcc588d6d040557993d9a61f50bc956922b74f97de7003215f7bc` |
| held-in | 39 条 `evaluated=True` 任务，`select_tasks(seed=0, size=10)` |
| held-out | 23 条 `evaluated=True` 任务，`select_tasks(seed=0, size=5)` |
| runner | `run_golden_eval` 默认 `_run_one`（真实 LLM；`max_iterations=6`；每条任务独立临时 workspace） |
| provider | minimax / `MiniMax-M3.1-Flash` |
| gate 参数 | `min_cost_samples=1`（实验放宽；生产仍为 3）；held-out 门已接线 |
| 固定 seed | 0 |

**为什么放宽 `min_cost_samples`**：seed=0 的 10 条 held-in 样本里只有
`budget-small-token` 一条带 `budget_max_tokens`，生产阈值 3 会让成本闸
直接 escalate，A1' 就看不到 `pending_review`。本次把成本只作为观测维度，
能力闸与 held-out 门的阈值不变；这是实验参数，不是生产配置。

## 2. 基线读数（真实 LLM）

### held-in（10 条）

| 指标 | 值 |
|---|---|
| metric | **0.9650** |
| tasks_run / selected | 10 / 10 |
| errors | 0 |
| cost（带预算样本） | 0.0000（1 条） |
| tokens（无预算样本） | 4,566.67（9 条） |
| duration_ms_mean | 28,785 |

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
| lookahead-bias-guard | 1.0 |
| pub-swe-dict-keys-type | 0.9 |
| pub-fin-units | 0.9 |

### held-out（5 条）

| 指标 | 值 |
|---|---|
| metric | **0.8200** |
| tasks_run / selected | 5 / 5 |
| errors | 1（`evaluator-score` 收到 429） |
| error_rate | 0.20（恰好等于上限，未触发 skipped） |
| tokens | 2,700.20（5 条） |
| duration_ms_mean | 76,988 |

逐条分数：

| task | total |
|---|---|
| pub-fin-data-snooping | 0.9 |
| backtest-diagnose | 0.8 |
| list-history-only | 1.0 |
| pub-agent-partial-tool | 0.9 |
| evaluator-score | 0.5 |

**基线 caveat**：`evaluator-score` 的 0.5 伴随一次 HTTP 429
（`已达到 Token Plan 用量上限`）。它仍被计入基线，因为
`MAX_ERROR_RATE=0.20` 的判断是严格大于；但 0.5 里可能混有基础设施噪声，
不能把 held-out 0.82 当成干净的能力上限。基线总墙钟 673.44 s，其中相当
一部分是 429 退避。

## 3. 候选与 gate（实测：基础设施失败）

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
| gate 状态 | **rejected** |
| gate 墙钟 | 2,314.45 s（主要是 429 退避） |
| 候选 metric | **无**（replay 未产出有效样本） |
| 拒绝原因 | `replay slot unavailable: golden eval skipped: error rate 10/10 exceeds 20% — escalated` |
| 批准/激活 | 未发生 |
| `ProposalStore` | `created` + `validated(status=rejected)` 两条事件 |
| 提案 ID | `gpr-918b4a68-1bb1-407a-ba46-56aa2c719a29` |

**原因**：候选择取的 10 条 held-in 任务全部收到 HTTP 429
（`已达到 Token Plan 用量上限`）。`make_golden_replay` 因此抛
`SlotUnavailable`，gate 走 escalate 分支并拒绝；这不是条款导致的退化。
held-out 候选 replay 没有执行到。

## 4. 判读与边界

- **A1' 未完成**：基线读数可用，候选读数因 provider 配额耗尽而无法取得；
  当前不能给 go/no-go，也不能说“删掉自检条款没用”。
- 单次 A1' 的 10 条样本只能回答“这次改动有没有明显退化”，不能证明条款
  本身有用/无用；null 不等于无用。
- 基线的 held-out 0.82 里有一处 429（`evaluator-score`），所以它也不是
  干净上限；候选阶段连一条有效样本都没有。
- 不得把 held-in 47 / held-out 23 的分数差直接当条款效应量；本实验只用了
  seed=0 的 10 + 5 条。
- **恢复条件**：provider 配额恢复后，重跑 `--stage candidate` 即可复用
  `baseline.json`；若基线已过期或 provider/model 变化，必须 baseline 与
  candidate 同批重跑，不能跨环境比较。

## 5. 复现

```bash
python tmp/a1_prime_run.py --stage baseline
python tmp/a1_prime_run.py --stage candidate
```

产物（不入库）：`tmp/a1_prime/baseline.json`、`tmp/a1_prime/proposal.json`、
`tmp/a1_prime/result.json`、`tmp/a1_prime/proposals.jsonl`。

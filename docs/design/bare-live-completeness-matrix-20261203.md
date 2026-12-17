# Bare 形态真机完整性矩阵（2026-12-03 · 第二轮补测）

> **性质**：真机验收记录（第一阶段退出条件 §6 的扩展举证）。
> 起因：用户判定「两次真机场景不足以收官，需要更多完整性测试」。
> 环境：`provider=minimax` · `model=MiniMax-M3.1-Flash` ·
> `base_url=https://api.minimaxi.com/v1` · context 1,000,000 · max_output 128,000。
> **安全**：脚手架只读宿主 `llm.json` + `.env`，不打印 api_key，只输出
> provider / model / 耗时 / 结果字段 / 工具名 / 摘要片段。

## 0. 总览

| 轮次 | 脚手架 | 用例 | 结果 |
|---|---|---|---|
| 首轮 | `tmp/probe/bare_live_probe.py` | 2（纯文本 / 工具轮） | PASS 2/2 |
| 第一轮补测 | `tmp/probe/bare_live_matrix.py` | 10（流式×2 / 多轮 / 上限 / 工具异常 / 生产对照 / 并发 / 长上下文 / 权限 / 取消） | PASS 10/10 |
| 第二轮补测 | `tmp/probe/bare_live_matrix2.py` | 10（真机不变量 / 事件序列 / 大输出截断 / 重复调用 / 超时 / 预算记账 / 多语言 / 重复稳定性 / 取消后再起 / 异常返回） | PASS 10/10 |

**合计 22 个真机场景全 PASS**（2 + 10 + 10）。

## 1. 第一轮补测（`bare_live_matrix.py`）

| 用例 | 关键证据 |
|---|---|
| `c1_stream_text` | `stream_mode=True`：event kinds 含 `text.started`→`text.ended`、`loop_start`/`loop_end` 各一次、`text_delta` 存在；answer 正确 |
| `c1_stream_tool` | 流式 + 工具轮：4 iterations / 3 tool_calls + 文本终答 |
| `c2_multi_turn` | **显式传 history**（loop 是无状态执行器——会话态归 SessionService/event_log，见 `run(history=)` docstring）：第二轮用第一轮 `7×8=56` 事实正确回答 |
| `c3_max_iter` | `max_iterations=1` + 强工具倾向 → `finished_reason=max_iter`、1 iteration、2 tool_calls（上限生效） |
| `c4_tool_error` | 工具抛 `RuntimeError("intentional explosion")` → 错误以 tool 消息回灌（模型在终答中明确复述），I3 成立 |
| `c5_prod_comparison` | 同任务 bare vs 生产（react+全外围）：`finished_reason` / `success` / 至少一次工具调用三者一致 |
| `c6_concurrent` | 3 个 bare loop 并行：各拿自己的数字、无串扰、1.8s 完成 |
| `c7_long_context` | ~23.9k 字符提示中的 `ZEBRA42` 被正确提取（模型未调工具、1 iteration） |
| `c8_permission_deny` | bare **不关权限**：L0 只读模式下 shell 被拒（tool 消息含 denied），安全底线成立 |
| `c9_cancel_scope` | CancelScope 触发后循环正常收口，6+ 种终态之一，未挂死 |

### 过程中的两个失败（已修测试设计，非代码缺陷）

1. **首跑 C2 失败**：`loop.run()` 不自动累积 history —— 查 `run()` docstring 确认
   **设计如此**（loop 是无状态执行器），测试改为显式传 `history=` 后通过。
   *这不是缺陷，是真机帮我们确认了职责边界。*
2. **首跑 C7 失败**：提示词引导模型调工具 → 撞 `max_iter` 而非回答；改提示为
   「不要调用任何工具」后通过。

> 顺带实锤 **S10 文案缺陷**：`max_iterations=1` 时兜底文案仍显示
> "Reached max_iterations=**10** without a final answer."（`endings.py:91`
> 读构造参数而非 effective 值）。控制流正确（1 iteration），只有文案数字错。
> 已列在侵入点清单 S10，留待阶段 2 P0 修。

## 2. 第二轮补测（`bare_live_matrix2.py`）

| 用例 | 关键证据 |
|---|---|
| `m1_invariants` | 包装真实 client 记录每次请求：I1 前缀稳定 `True`、I2 工具配对 `True`、I5 `iterations(3)==llm_requests(3)`、I6 `requests(3)==tool_rounds(2)+1` **全部在真实 MiniMax 行为下成立** |
| `m4_stream_events` | `loop_start`/`loop_end` 各一次；`text.started` 先于 `text.ended`；`text_delta` 存在 |
| `m5_large_output` | 工具返回 ~10 万字符 → tool 消息被截断到 30k 以内（有截断标记）→ 模型仍正常终答 |
| `m6_repeated_tool` | 模型反复调同一工具 → 撞上限收口，未挂死（bare 没有 no-progress 保护是**预期行为**——这是阶段 2 S3 的工作） |
| `m7_timeout` | 慢工具 + 0.3s attempt 超时 → `finished_reason=timeout`、`error="attempt timed out after 0.3s"`、0.35s 收口（缺口 B 修复在真机上验证） |
| `m8_budget` | 生产 `budget_tokens=3389`（真 usage 入账） vs bare `budget_tokens=0`（旁路位生效）——同一提示同模型，差异来源清晰 |
| `m9_multilingual` | 中文 + emoji（🚀）+ markdown code（`print(1)`）混排正确返回 |
| `m10_repeat` | 同任务两次独立运行答案一致 |
| `m11_cancel_resume` | 取消一个 loop 后新建 loop 仍能正常终答（无跨实例状态泄漏） |
| `m12_weird_returns` | 工具返回 `""` / `None` / 非法 JSON 三种异常形状 → loop 均不崩、都有文本终答 |

## 3. 新观察项（不扩域，记录）

1. **m7 的 `stop_reason=llm_none`**：`finished_reason` 已正确归位 `timeout`，
   但 `stop_reason` 显示 `llm_none` 而非 `timeout`。初次判定为超时先触发
   assistant 回灌失败 → step 输出 None → `llm_none`。**控制流与终态字段
   （finished/error）正确**，只有 `stop_reason` 措辞不够精确。与阶段 2
   S2（预算/超时归位）相关，留待该批处理。
2. **S10 文案数字**：见 §1 注。两处都不影响控制流，故本批不改代码。

## 4. 诚实边界

- 22 个场景均为**真机 MiniMax** 但**未覆盖**：真实多轮会话（走 SessionService
  / event_log 的完整投影链）、Provider 故障切换、超长运行（>10 分钟）、
  流式中断、多用户并发归属 —— 这些属 M3-D D3 与阶段 2/6 的验收范围；
- m1 的 I1/I2/I5/I6 是针对**单次 run 内的请求序列**，不是跨 session 的
  历史语义（后者归 SessionService）；
- 所有用例以 `stream_mode` 显式区分，bare 的 `minimal` 旁路位在两种模式下
  均已验证（I1–I8 门禁是假件、本节是真机）。

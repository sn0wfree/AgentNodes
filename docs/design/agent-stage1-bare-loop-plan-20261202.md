# 阶段 1 实施计划：把最朴素的 Agent 做对（2026-12-02 · 修订版）

> **性质**：实施方案（doc first，待批准）。上位：
> [长期路线 §3](./agent-spine-roadmap-20261202.md)、
> [Loop 终态规范](./loop-final-design-20261112.md)。
> 本批只做「语义锚 + 差分 + 不变量」，**不动生产 loop 的结构**（那是阶段 2）。
>
> **修订记录**：初版（4c0d878c）称「bare = 注册表里第 5 个 strategy，零新代码路径」。
> 2026-12-02 的实现测绘（loop 全量 file:line）**推翻该结论**：strategy 的四个
> 判定型槽位只是 decider 家族的**降级适配面**，而**注入、事件分发、trace/指标、
> 预算记账都不在槽位里**（在 loop 核心与 engine adapter 里）——只覆盖槽位关不掉
> 它们，做出来的「bare」会名不副实。本修订版据实更正，并补入测绘确认的两个
> **真实语义缺口**（§5），它们把阶段 1 从「预防性基建」变成「已证实的必要项」。

## 0. 目标（一句话）

给「模型 + 工具调用 + 一个循环」这条最朴素的路径装一把**尺子**：一份可执行的
语义说明书 + 一个不依赖任何外围系统的参照实现 + 一组把两者钉死的测试与不变量。

**不做**：不做新功能、不改策略协议语义、不动 UI/权限/模型配置。

## 1. 现状取证（实现测绘，2026-12-02）

| 事实 | 证据 | 含义 |
|---|---|---|
| **默认引擎是 skeleton**；legacy 是遗留网（U6 待删） | `loop/core.py:1077-1095`（引擎选择）、`core.py:1294-1563`（legacy 循环体 270 行）vs `loop/engine.py:330-525`（skeleton 195 行） | 同一语义**两份实现**，靠 parity 测试对齐 |
| **两套并行判定系统** | `strategy/protocol.py` 的判定型 4 槽 vs `policy/deciders.py` 的 10 个 decider；槽位只是**降级适配面**（`policy/deciders.py:1-26`） | 「改槽位」≠「改判定」；bare 不能只动槽位 |
| **已有 parity 测试，但没有第三方尺子** | `tests/test_loop_engine_equivalence.py`（双引擎等价 5 场景）、`tests/test_engine_parity.py`（批次 13 能力对等）、`tests/test_loop_exit_net.py`（7 出口 × 6 项收尾） | 这些保证「**两套实现一致**」，**不保证「它们对**」——一致地错也是一致 |
| **终止/裁决词汇已存在** | `policy/deciders.py:51-58` 的 `Decision`（PROCEED/CONTINUE/STOP/EXIT）+ 闸位 `precheck/after_reason/after_act/after_observe` | 语义契约可以**直接用现成词汇**写，不必另造 |
| **模式注册表有 API 无消费** | `policy/modes.py:46-59`（`register_mode`/`get_mode_config`）vs `deciders_for`（`modes.py:98-179`）**硬编码默认 deciders**，不读注册表 | 想用「mode」表达 bare，先要决定**是否消费注册表**（这是一个真决策，不是加个条目） |
| **loop 状态全在内存，崩溃不可恢复** | `strategy/loop_context.py:18-91`、`core.py:569`（hash 窗口）、`core.py:746-749`（预算）、`core.py:525`（inbox）、`core.py:577-579`（审批）；`session/service.py:1396-1456` 的重试是**整轮重来** | 文章 §5「状态外部化」尚未落实 → 归属阶段 2/6，不是阶段 1 |
| **注入/事件/trace/预算不在槽位里** | 注入 `core.py:513-523`+`core.py:725-734`；事件 `core.py:1657-1681`、`loop/stream.py:62-101`；trace `telemetry/agent_telemetry.py:245-369`；预算 `core.py:759-777`+`engine_adapters.py:107-116` | **bare 必须有显式开关**，否则关不掉这些 |
| 现有 eval 能测「成功率」 | `src/agentnodes/evals/`：70 条 golden（held-in 47 / held-out 23，held-out 在仓库外），`run_evals.py`/`run_evals_llm.py`/`scorecard.py` | 阶段 3/5 的「成功率不下降」有现成量尺 |

## 2. 语义契约（八条不变量）

> 这是「最朴素的 agent」的规范正文。**与实现冲突时以它为准**（冲突即缺陷：
> 要么改实现，要么改契约并留下裁决记录）。

| # | 不变量 | 断言形式 |
|---|---|---|
| I1 | 每轮发出的消息数组 = 初始消息 + 完整 assistant/tool 配对历史 | 断言消息数组前缀稳定 |
| I2 | 工具结果**必须**紧跟其对应的 assistant 工具调用消息 | 断言 tool 消息 `tool_call_id` 与前一条 assistant 配对（已有 `tests/test_loop_message_ordering.py` 同源断言可复用） |
| I3 | 工具失败必须以**错误结果**回灌给模型，不得静默丢弃或吞成空结果 | 断言失败后存在 role=tool 且含错误内容的消息（现状：`loop/tools.py:277-284` 已是 error JSON 回灌 ✓） |
| I4 | 终止原因唯一且可观测；**终止后不再有任何工具执行** | 断言终止后 `tool_calls_made` 不再增长 |
| I5 | 迭代计数单调递增，且与模型请求次数一致 | 断言 `iterations == llm_calls` |
| I6 | 模型请求次数 = 工具轮数 + 1（最后一轮拿文本） | 断言 `llm_calls == tool_rounds + 1` |
| I7 | 上下文裁剪**不得**裁掉「尚未回灌结果的工具调用」 | 断言裁剪后仍有配对的 tool 消息 |
| I8 | 同一输入两次运行（确定性假模型）得到同一消息序列 | 断言两次 `messages` 相等 |

**终止原因词汇**（沿用 `Decision` 四值，不另造）：`no_tool_calls` /
`max_iterations` / `explicit_stop` / `budget` / `error`；bare 模式只允许前三个。

## 3. 交付物与批次

### B1 · bare 形态（把「最朴素的形态」变成可运行的东西）

**两类杠杆，缺一不可**（这是初版的更正）：

1. **槽位覆盖**（能关掉的）：
   - `stop` → no-op（`BudgetDecider` 包装它 → 预算判定失效）
   - `continuation` → no-op（`GoalContinuationDecider` 包装它 → 无 goal 续跑）
   - `resilience` → no-op（`CircuitBreakerDecider` 包装它 → 无熔断）
   - `progress` → no-op（`NoProgressDecider` 包装它 → 无 no-progress 审批）
   - `compaction` → no-op（执行型槽位）
   - `llm_call` / `tool_execution` / `finalization` / `pre_run` → **沿用默认**
2. **显式开关**（槽位关不掉的，必须显式）：**注入**（ContextHub/goal/memory）、
   **事件分发**、**trace/指标**、**预算记账**四类都在 loop 核心与 engine adapter
   里（§1 证据）。bare 需要一个**显式的「最小形态」开关**（`LoopSpec` 字段或
   构造参数），把这四类短路掉——**不是**新代码路径，是给既有机制加一个旁路位。

实现形态：`kernel/agent/strategy/bare.py`（`BareStrategy` = `CustomStrategy`
覆盖槽位）+ `LoopSpec`/构造参数上的 `minimal=True` 旁路位 + 补齐
`custom_steps.py` 缺的 no-op 槽。**权限闸不关**（安全底线，不属于可关闭的外围机制）。

用例：bare 跑通「一轮工具 → 再一轮拿文本」；工具失败按 I3 回灌；达到
`max_iterations` 按 I4/I5 终止；**四类外围机制确实没发生**（无注入、无事件、无
trace、无预算记账）——最后一条是 bare 成立的判据。

### B2 · 参照实现 + 三侧差分

- 新增 `tests/_fixtures/reference_loop.py`（先放测试侧；是否提升为 kernel 资产
  按路线 §5 待裁决）：约百行、**零外部依赖**（假模型 + 假工具 + 纯内存），
  输入场景 → 输出「消息序列 + 工具调用序列 + 终止原因」。
  它是**语义的唯一可执行说明书**：文档与它不一致时以它为准。
- 新增 `tests/test_bare_loop_differential.py`：**三侧对照**
  ——参照实现 / bare / 生产默认路径（skeleton），断言三者一致；
  复用既有 parity 测试的替身与场景构造（`test_loop_engine_equivalence.py`），
  **不另造世界**。
- **登记差异机制**：`ALLOWED_DIFFS`（白名单 + 每条带「哪个阶段必须消化」的过期
  条件）。未登记的差异 = 失败。
- 场景矩阵（首批 8 个）：单答 / 一轮工具 / 多轮工具 / 工具抛错 / 工具返回垃圾 /
  模型返回空内容 / 达到迭代上限 / 显式停止。

### B3 · 不变量门禁 + 侵入点清单

- `tests/test_agent_loop_invariants.py`：对**生产路径**断言 I1–I8（不需模型/
  网络/DB），进常规全量；
- **侵入点清单**（阶段 2 排期输入）：测绘已给出 8 类骨架（事件流/SSE、gateway/
  权限/审批、trace/指标、注入器/上下文、隔离执行、两套并行循环体、两套并行判定
  系统、两套消息副本契约 + 闸位语义不一致 + 构造器 76 参数 + 引擎死代码），
  本批只需**逐条判定归属**（环境 / 拐杖 / 已有归属）并成文。

> **B3 完成（2026-12-03）**：
> - 门禁：`tests/test_agent_loop_invariants.py` **12 例全绿**
>   （I1 前缀单调 / I2 tool 紧跟 assistant + 同轮多工具顺序 / I3 未知工具与
>   异常都回灌错误 tool 消息 / I4 文本终答后零工具执行 + 终止原因唯一 /
>   I5 iterations==llm_requests / I6 requests==tool_rounds+1 + 纯文本 1 请求 /
>   I7 history 裁剪按整组丢弃不留孤儿 / I8 两次运行消息序列一致）。
> - 清单：[agent-loop-intrusion-map-20261203.md](./agent-loop-intrusion-map-20261203.md)。
>   核心取证：**`engine.py`（骨架）里注入/权限/steer/git/hypothesis 全为 0 调用点**
>   ——skeleton 已把它们移出骨架；真正残留是事件（2）/预算（3）/审批（1）/hook（11），
>   外加 `core.py`（1,824 行）作为 legacy 体+构造器+装配的混合体。判定出
>   **10 项拐杖**（S1 事件分发 / S2 预算记账 / S3 阻塞式审批 / S4 注入器 /
>   S5 两套判定系统 / S6 两套循环体 / S7 消息副本 / S8 构造器与薄壳 /
>   S9 死代码 / S10 max_iter 文案）并给出 P0–P4 排期建议。

## 4. 验证与门禁

1. 定向：`tests/test_bare_loop*.py`、`tests/test_agent_loop_invariants.py`、
   既有 `tests/test_agent_loop*.py`（零回归）；
2. 全量：`python -m pytest tests -q -p no:hypothesispytest -p no:hypothesis -n 12 --dist loadgroup`；
3. 门禁：`scripts\batch_gate.cmd` ALL GREEN；`ruff check src` 的 C901 数量**不得
   增长**（基线 14，`tests/test_lint_hygiene_guard.py` 盯着）；
4. 前端：本批不动前端；
5. 架构数字同步（若 src 行数变化）；
6. 路径限定中文 commit，不 push。

## 5. 测绘确认的两个语义缺口（阶段 1 的第一个动作就是裁决它们）

> **裁决结果（2026-12-03）**：两处均**改实现**（契约与 legacy 同向，
> skeleton 是丢失方）。实施与验证见 §9.3。

这两个不是推测，是有 file:line 的**默认路径语义丢失/错位**：

**缺口 A：熔断在默认路径上不阻止工具执行**
- `policy/deciders.py:301-319`：`CircuitBreakerDecider` 的文档写明
  「**检查点 = pre_act**（工具执行前）」，开 → 应追加错误工具结果、跳过本轮 ACT；
- `policy/modes.py:149-158`：它却被注册在 **precheck**；
- `loop/engine.py:346-361`：precheck **只处理 `Decision.STOP`**，`CONTINUE`
  被忽略 → 熔断打开时**仍然执行工具**；
- `loop/engine.py:406-411`：`pre_act` 闸存在但 `deciders_for` **不返回该键**
  → 空闸；
- legacy 路径本来有这层语义（`core.py:1466-1472`：熔断打开 → 注入 breaker 错误
  消息、跳过工具执行）→ **skeleton 把它丢了**；
- 覆盖缺口：`tests/test_circuit_breaker*.py` 只测熔断器本体，**无 loop 级 e2e**。

**缺口 B：工具内的 attempt 超时被吞成普通错误**
- `engine_adapters.py:149` → `core.py:697-708`：`_call_step` 捕获 `Exception`
  （含 `AttemptTimeoutError`）→ 转成 `StepResult.fail`；
- `engine_adapters.py:150-152` 再抛一次 → 逃到 `engine.py:499-504` 的引擎兜底
  → `stop_reason="error"`，而**不是** `"timeout"`。

**为什么阶段 1 先做**：这两个缺口正是「没有可执行语义定义」的后果——现有 parity
测试只保证两套实现**一致地**错（熔断在 legacy 与 skeleton 就不一致，但没人拿
第三方尺子裁过）。**参照实现就是裁它们的裁判**：先写清「熔断打开时工具执行必须
被跳过」「attempt 超时的终止原因必须是 timeout 而非 error」，再用差分测试把两处
钉死。裁决方式二选一：**改实现**（让 skeleton 对齐 legacy + 契约）或
**改契约**（明确新语义并留下裁决记录）——**不得为了让测试变绿而弱化不变量**。

## 6. 退出条件（阶段 1 完成）

- [x] bare 可运行，且 B1 用例全绿（含「四类外围机制确实没发生」）；
- [x] 参照实现与 bare、生产默认路径在 8 个场景上一致（或差异全部登记且带过期条件）；
- [x] 缺口 A / 缺口 B 各有裁决与对应测试；
- [x] I1–I8 门禁进入常规全量且稳定；
- [x] 侵入点清单成文，阶段 2 排期可据此开工；
- [x] **一次真机**：用宿主已配置的 agent 通道跑一遍 bare（记 provider/模型，不记录
      密钥与用户数据），证明它不只是夹具 —— **2026-12-03 PASS**，见 §11。

**阶段 1 完成（2026-12-03）**：B1 `41048bd2` · B2 `2295fd7b` ·
缺口裁决 `a39fc293` · B3 `a776ebb4` · 真机记录（见 §11）。

## 7. 风险与预案（承路线 §3.4）

| 风险 | 预案 |
|---|---|
| 参照实现变成维护负担 | 只做语义说明，不追完备；生产路径对齐后**降级为 golden 夹具** |
| 差分长期挂登记差异 | 每条登记差异必须带**过期条件**；阶段 2 目标之一是清空 |
| bare 分叉出独立代码路径 | bare = **既有 strategy 的槽位覆盖 + 既有机制的显式旁路位**，不新建 loop 路径 |
| 参照实现与 legacy 冲突 | 以**契约 + 参照实现**为准裁；legacy 是遗留网（U6 待删），不作为权威 |
| 缺口裁决引发行为变更 | 每次裁决单独一批、带前后行为对照；属行为变更的走隔离工作区 + 真机验证 |

## 8. 待裁决（承路线 §5）

1. 参照实现放 `tests/_fixtures/` 还是 `kernel/agent/loop/reference.py`
   （建议先 tests 侧，阶段 2 再定是否提升为 kernel 资产）；
2. bare 是否要用户可见入口（建议**先不暴露**，只作测试/调试形态）；
3. 阶段 1 是否含真机（建议含**一次**）；
4. **模式注册表要不要真正被消费**（`policy/modes.py:46-59` 现在有 API 无消费）：
   若要，bare 可以是「一个 mode」而不是「一个 strategy」——但这是**架构级决策**，
   建议**不在阶段 1 做**（阶段 1 用 strategy + 旁路位即可；注册表的消费归阶段 2
   与「两套判定系统是否合并」一并裁决）。

## 10. 缺口 A / B 裁决与落地（2026-12-03）→ 已修，待门禁

**裁决：改实现**（契约与 legacy 同向；skeleton 是丢失方）。

### 10.1 缺口 A · 熔断在默认路径不阻止工具执行

- **修法**：`CircuitBreakerDecider` 从 `precheck` 迁回其自述检查点
  **`pre_act`**（`policy/modes.py`）；`deciders_for` 现返回 **5 闸**
  （`precheck` / `after_reason` / `pre_act` / `after_act` / `after_observe`），
  `pre_act` 从"空位预留"变为实装闸。
- **注入语义**（引擎侧，模块级 `_breaker_feedback`）：
  `CircuitBreakerDecider.decide` 判定打开时写
  `ctx.metadata["circuit_breaker_open"]`（判定输出，不是副作用）；
  engine 的 `pre_act` CONTINUE 分支消费该标记，用生产既有
  `guard_denied_payload` 为**每个**被跳过的 tool_call 生成错误 tool 消息，
  双线累积（`state.messages` 模型可见 + `result.messages` 对外观察面）。
- **与 legacy 的一致性**：legacy `core.py:1466-1472` 的
  `_breaker_open_messages` + `_append_tool_results` 是同一语义。

### 10.2 缺口 B · 工具内 attempt 超时被吞成普通错误

- **A**：`_call_step` 对 `AttemptTimeoutError` **放行**（不再转
  `StepResult.fail`）——契约："attempt 超时是整轮终止信号"。
- **B**：engine 兜底新增 `except AttemptTimeoutError` →
  `_classify_attempt_timeout`（`stop_reason="timeout"`；`finished_reason`
  已在抛出点写好则**不覆盖**；`error` 为空时从异常补
  "attempt timed out after …" 文本——既有断言契约）。
- **C**（legacy 兼容）：`_run_loop_core` 的 tool_execution 调用点本地捕获
  ATE → 以 `finalize=True` 重入 `_check_attempt_timeout` 写终态 → break
  （与既有 `:1509` 收尾同路）。**这一条是回归测试逼出来的**：只做 A+B 时
  legacy 的 5 个 timeout 用例红（ATE 提前穿出，绕过其自身收尾）；加上 C
  后 49 passed。
- **C901**：新增分支把 `run_stream` 从 31 推到 37 → 抽 7 个模块级 helper
  （`_consume_breaker_flag` / `_breaker_feedback` /
  `_classify_attempt_timeout` / `_apply_budget_finished` /
  `_finalize_text_stop` / `_handle_after_act_decision` /
  `_record_hashes_to_deciders`）→ 回落到 **24**（低于修改前的 31），
  C901 总数仍为 **14**（只保留既有项）。

### 10.3 测试

`tests/test_loop_gap_adjudication.py` 4 例：熔断打开→工具不执行+错误回灌+
文本终答；熔断关闭→工具照常执行（防误伤守卫）；工具超时→
`stop_reason`/`finished_reason` 均 `timeout` + `success=False` + 工具确实
执行过；单元级→`_call_step` 对 ATE 冒泡。

`tests/test_deciders.py::test_deciders_for_assembles_five_gates` 更新为五闸
断言（`pre_act == ["circuit_breaker"]`、`circuit_breaker` 不再在 `precheck`）。

### 10.4 验证

定向 103 passed（timeout 面 49 + 差分 8 + deciders 24）→ `ruff`
tests=0 / src C901 **14**（基线不变）→ `batch_gate` ALL GREEN →
solo 全量 **8546 passed / 0 failed**（185 skipped / 2 xfailed）→
架构数字同步 **473 文件 / 101,419 行**（L3 235 / 54,316，概数标签 54.3k）。

## 11. 真机验收（2026-12-03）→ **PASS**

**这是阶段 1 退出条件的最后一项**（§6「一次真机：用宿主已配置的 agent 通道
跑一遍 bare」）。脚手架 `tmp/probe/bare_live_probe.py`：
读宿主 `~/.agentnodes/llm.json` + `.env` 手工构造 `LLMConfig`（**不经
`LLMConfig.load()`**——conftest 沙箱与 import 期常量会把配置固化成默认值），
不打印 api_key，只输出 provider / model / 耗时 / 结果字段 / 工具名。

**环境**：`provider=minimax` · `model=MiniMax-M3.1-Flash` ·
`base_url=https://api.minimaxi.com/v1` · `context=1,000,000` · `max_output=128,000`。

### 11.1 场景 1 · 纯文本（max_iterations=1）

| 字段 | 值 |
|---|---|
| answer | `bare 真机通过`（9 字符，符合"只回复六个字"） |
| finished_reason / stop_reason | `stop` / `final_text` |
| iterations / tool_calls_made | 1 / 0 |
| **budget_tokens** | **0**（bare 关预算记账，真机确认） |
| **trace_path** | **None**（bare 关 trace，真机确认） |
| **injectors** | **0**（bare 关注入，真机确认） |
| 耗时 | **2.11 s** |

### 11.2 场景 2 · 工具轮（max_iterations=4）

模型自主调用了**两个真实工具**（`list_history` → `list`），拿到空工作区
结果后给出文本终答：

| 字段 | 值 |
|---|---|
| answer | 「目前没有任何历史回测记录——`results.tsv` 不存在，工作区目录也是空的，因此 `list_history` 返回 "no results.tsv found"。」 |
| finished_reason | `stop` |
| iterations / tool_calls_made | **3 / 2** |
| tool_names | `list_history` → `list` |
| tool_msgs | 2（每个 tool_call 一条结果，I2 配对成立） |
| **budget_tokens / trace_path / injectors** | **0 / None / 0**（同样成立） |
| 耗时 | **5.08 s** |

### 11.3 结论

- **bare 在真实 provider 上可运行**，纯文本与工具轮都拿到正确终答；
- **「四类外围机制确实没发生」在真机上同样成立**（预算 0 / trace None /
  注入 0）——这不再是假件里的自证；
- 真机还额外印证了 **I2（tool 消息配对）与 I6（3 次请求 = 2 工具轮 + 1）**
  在真实模型行为下成立（模型自发调用两个工具，不是脚本安排）；
- **未验证**：流式（本次 `stream_mode=False`）、真实多轮会话、权限闸。
  这三项属阶段 2 与 M3-D D3 的范围，本批不宣称。

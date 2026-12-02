# 阶段 1 实施计划：把最朴素的 Agent 做对（2026-12-02）

> **性质**：实施方案（doc first，待批准）。上位：
> [长期路线 §3](./agent-spine-roadmap-20261202.md#3-阶段-1-详解把最朴素的-agent-做好)、
> [Loop 终态规范](./loop-final-design-20261112.md)。
> 本批只做「语义锚 + 差分 + 不变量」，**不动生产 loop 的结构**（那是阶段 2）。

## 0. 目标（一句话）

给「模型 + 工具调用 + 一个循环」这条最朴素的路径装一把**尺子**：一份可执行的
语义说明书 + 一个不依赖任何外围系统的参照实现 + 一组把两者钉死的测试与不变量。

**不做**：不做新功能、不改策略协议语义、不动 UI/权限/模型配置。

## 1. 现状取证（决定了第一步该做什么）

| 事实 | 证据 | 含义 |
|---|---|---|
| loop 体量已很大 | `kernel/agent/loop/core.py` 1587 行 / `engine.py` 490 行 / `tools.py` 450 行 | 骨架与外围混居，改动回归成本高 |
| 策略机制已成型 | `LoopStrategy` 9 槽位 + `LoopConfig`（`strategy/loop_strategy.py:50-80`）；`CustomStrategy` 逐槽覆盖（`strategy/factory.py:120-149`）；注册表 `register_strategy`（`strategy/__init__.py:103`，已有 `react`/`minimal`） | **bare 可以是第 5 个 strategy，零新代码路径** |
| 已有「无工具」形态 | `minimal` = one-shot、工具执行替换为 `NoOpToolExecutionStep`（`strategy/minimal.py:27-40`） | 缺的是「**有工具、会循环、不带外围**」这一形态 |
| 终态规范只写目标态 | `loop-final-design-20261112.md:3`「本文档只描述目标态，不含迁移步骤」 | 缺的是**可执行的语义定义**，不是缺设计 |
| 现有 eval 能测「成功率」 | `src/agentnodes/evals/`：70 条 golden（held-in 47 / held-out 23，held-out 在仓库外），`run_evals.py` / `run_evals_llm.py` / `scorecard.py` | 阶段 3/5 的「成功率不下降」有现成量尺 |
| 差分测试的替身设施已有 | 项目已有 LLM 替身与 in-memory 存储约定（`.rules/rules.md` §3.2 async 走 subprocess；`tests/_fixtures/`） | 差分**复用**既有设施，不另造世界 |

## 2. 语义契约（八条不变量）

> 这是「最朴素的 agent」的规范正文。**任何与它冲突的实现或文档，以它为准**
> （冲突即缺陷，要么改实现，要么改契约并留下裁决记录）。

| # | 不变量 | 断言形式（对生产路径） |
|---|---|---|
| I1 | 每轮发出的消息数组 = 初始消息 + 完整 assistant/tool 配对历史 | 断言消息数组前缀稳定 |
| I2 | 工具结果**必须**紧跟其对应的 assistant 工具调用消息 | 断言 tool 消息的 `tool_call_id` 与前一条 assistant 的 id 配对 |
| I3 | 工具失败必须以**错误结果**回灌给模型，不得静默丢弃或吞成空结果 | 断言失败后存在 role=tool 且含错误内容的消息 |
| I4 | 终止原因唯一且可观测；**终止后不再有任何工具执行** | 断言终止后 tools_used 长度不变 |
| I5 | 迭代计数单调递增，且与模型请求次数一致 | 断言 `iterations == llm_calls` |
| I6 | 模型请求次数 = 工具轮数 + 1（最后一轮拿文本） | 断言 `llm_calls == tool_rounds + 1` |
| I7 | 上下文裁剪**不得**裁掉「尚未回灌结果的工具调用」 | 断言裁剪后仍有配对的 tool 消息 |
| I8 | 同一输入两次运行（确定性假模型）得到同一消息序列 | 断言两次 `messages` 相等 |

补充（非不变量，但要有定义）：**终止原因集合**固定为
`no_tool_calls` / `max_iterations` / `explicit_stop` / `budget` / `error`；
bare 模式下只允许前三个（无预算、无审批）。

## 3. 交付物与批次

### B1 · bare strategy（把「最朴素的形态」变成可运行的东西）

- 新增 `kernel/agent/strategy/bare.py`：`BareStrategy` = `CustomStrategy`
  覆盖槽位——`compaction`=no-op、`continuation`=no-op、`progress`=no-op、
  `resilience`=no-op（只保留 max_iterations 语义）、`pre_run`=最小（不注入
  goal/memory/skills）、`stop`=无工具调用即停、`llm_call`/`tool_execution`/
  `finalization`=**沿用 ReAct 默认**（不重写）；
- 补齐 `custom_steps.py` 缺的 no-op 槽（`NoOpCompactionStep` 等）；
- 注册：`register_strategy("bare", BareStrategyFactory.create)`；
- **权限闸不关**（安全底线，不属于可关闭的「外围机制」）；
- 用例：bare 跑通「一轮工具 → 再一轮拿文本」；工具失败按 I3 回灌错误；
  达到 `max_iterations` 按 I4/I5 终止。

### B2 · 参照实现 + 差分测试

- 新增 `tests/_fixtures/reference_loop.py`（先放测试侧；是否提升为 kernel 资产
  按路线 §5 待裁决）：约百行、**零外部依赖**（假模型 + 假工具 + 纯内存），
  输入场景 → 输出「消息序列 + 工具调用序列 + 终止原因」；
- 新增 `tests/test_bare_loop_differential.py`：场景矩阵 × {参照实现, bare,
  生产 ReAct}，断言三者一致；
- **登记差异机制**：`ALLOWED_DIFFS`（显式白名单 + 每条带「哪个阶段必须消化」的
  过期条件）。未登记的差异 = 测试失败。
- 场景矩阵（首批 8 个）：
  1. 单答（模型直接给文本）
  2. 一轮工具后拿文本
  3. 多轮工具（≥2 轮）
  4. 工具抛错 → 错误回灌 → 继续
  5. 工具返回非 JSON/垃圾 → 仍回灌为结果
  6. 模型返回空内容
  7. 达到迭代上限
  8. 显式停止信号

### B3 · 不变量门禁 + 侵入点清单

- `tests/test_agent_loop_invariants.py`：对**生产路径**断言 I1–I8（不需模型/
  网络/DB），进常规全量；
- `docs/design/agent-loop-intrusion-map-2026120X.md`：loop 体内每处「为外围
  系统而存在」的代码逐条判定——**环境**（该留）/ **拐杖**（该外移）/ **已有
  归属**（已在外围，loop 里只是接线）；产出阶段 2 的排期输入。

## 4. 验证与门禁

1. 定向：`tests/test_bare_loop*.py`、`tests/test_agent_loop_invariants.py`、
   既有 `tests/test_agent_loop*.py`（零回归）；
2. 全量：`python -m pytest tests -q -p no:hypothesispytest -p no:hypothesis -n 12 --dist loadgroup`；
3. 门禁：`scripts\batch_gate.cmd` ALL GREEN；`ruff check src` 的 C901 数量**不得
   增长**（基线 14，`tests/test_lint_hygiene_guard.py` 盯着）；
4. 前端：本批不动前端，不跑；
5. 架构数字同步（若 src 行数变化）；
6. 路径限定中文 commit，不 push。

## 5. 退出条件（阶段 1 完成）

- [ ] bare 可运行，且 B1 用例全绿；
- [ ] 参照实现与 bare、生产 ReAct 在 8 个场景上一致（或差异全部登记且带过期条件）；
- [ ] I1–I8 门禁进入常规全量且稳定；
- [ ] 侵入点清单成文，阶段 2 排期可据此开工；
- [ ] **一次真机**：用宿主已配置的 agent 通道跑一遍 bare（记 provider/模型，
      不记录密钥与用户数据），证明它不只是夹具。

## 6. 风险与预案（承路线 §3.4）

| 风险 | 预案 |
|---|---|
| 参照实现变成维护负担 | 只做语义说明，不追完备；生产路径对齐后**降级为 golden 夹具** |
| 差分长期挂登记差异 | 每条登记差异必须带**过期条件**（哪个阶段消化）；阶段 2 目标之一是清空 |
| bare 分叉出独立代码路径 | bare 必须是**注册表里的 strategy**，复用既有槽位，不新建 loop 路径 |
| I1–I8 现有实现已违反 | 这是**发现**而非阻塞：先记录违例，再决定「改实现」还是「改契约」并留裁决记录；不得为了让测试变绿而弱化不变量 |

## 7. 待裁决（承路线 §5）

1. 参照实现放 `tests/_fixtures/` 还是 `kernel/agent/loop/reference.py`
   （建议先 tests 侧，阶段 2 再定是否提升为 kernel 资产）；
2. bare 是否要用户可见入口（建议**先不暴露**，只作测试/调试形态）；
3. 阶段 1 是否含真机（建议含**一次**）。

# 阶段 1 · B1 实施方案：bare 形态（2026-12-02 · 终版）

> **性质**：实施方案（doc first，经用户确认后开工）。上位：
> [阶段 1 计划](./agent-stage1-bare-loop-plan-20261202.md)、
> [长期路线 §3](./agent-spine-roadmap-20261202.md)。
> 本方案含两节新内容：§6 业界先例调研（回应"是否有业界类似设计支持"）、
> §7 bare 的作用论证（回应"新建 bare 有什么作用"）。

## 1. bare 是什么、不是什么

**bare = 有工具、会循环、但不带任何外围机制的最小运行形态。**
与现有四个 strategy（react/explorer/validator/minimal）同族：注册表第 5 个成员
+ 一个默认关闭的旁路位。**不是**新引擎、不是新循环体、不是产品入口（不暴露
给用户，只作测试/调试形态与阶段 1 差分的一侧）。

| bare 有 | bare 没有 |
|---|---|
| 模型调用 + 工具执行 + 无工具调用即终止 + 迭代上限 | compaction、goal/injector 注入、预算记账、熔断、no-progress 审批、trace/指标、事件分发 |
| **权限闸（安全底线，永不关）** | —— |

对照 `minimal`（one-shot、无工具）：bare 是"会循环、有工具、零外围"。

## 2. 两类杠杆（缺一不可）

**杠杆一：槽位覆盖**（strategy 机制能关的）。4 个判定型槽位被 `deciders_for`
包装成 decider（`policy/modes.py:149-173`），槽位换 no-op 即判定失效：

| 槽位 | 换成 | 效果 |
|---|---|---|
| `stop` | no-op | BudgetDecider 包装它 → 预算判定恒"未超" |
| `continuation` | no-op | 无 goal 续跑 |
| `resilience` | no-op | 无熔断 |
| `progress` | no-op | 无 no-progress 审批闸 |
| `compaction` | no-op | 不折叠历史 |
| `pre_run` | 最小实现 | 不注入 goal/memory/skills 前缀 |
| `llm_call` / `tool_execution` / `finalization` | **沿用 ReAct 默认** | 不重写——bare 不是平行实现 |

`custom_steps.py` 现只有 `NoOpToolExecutionStep`，需补最小 no-op 类。
injector 续跑（`InjectorContinuationDecider` 读 `ctx.metadata["injector_continued"]`）
不经过槽位——bare 不装注入器 + 旁路位短路注入，metadata 恒空 → 该 decider 恒 PROCEED。

**杠杆二：显式旁路位**（槽位关不掉的——注入 `core.py:513-523,725-734`、
事件 `core.py:1657-1681`、trace `telemetry/agent_telemetry.py:245-369`、
预算 `core.py:759-777`+`engine_adapters.py:107-116` 都在 loop 核心与 adapter 里）。
`LoopSpec` 加**单一 `minimal: bool = False` 总开关**（默认 False = 生产零变化），
短路四类：注入、trace/指标、预算记账、事件外发。不加构造参数（76 个已够多）。

**权限闸不关**（`tools/core.py:658-773`，安全底线，不属于可关闭的外围机制）。

## 3. B1 用例判据（bare 成立的证据）

功能面（差分前置）：
1. bare 跑通「一轮工具 → 再一轮拿文本」；
2. 工具抛错 → 错误以 tool 消息回灌（I3）；
3. 达到 `max_iterations` → 终止原因 `max_iterations`（I4/I5）；
4. 同输入两次运行消息序列一致（I8）。

**"没发生"断言（bare 名副其实的证据）**：
- 无注入 → task/messages 无 ContextHub 前缀；
- 无 trace → `result.trace_path is None`、不产生 trace 文件；
- 无预算记账 → 运行后预算计数器为 0；
- 无事件分发 → 不装 forwarder/bridge 时无 event_log 写入。

## 4. 边界与风险

- 零行为变更：生产默认路径一字不动；四 strategy 行为不变；
- 不分叉代码路径：bare = 注册表成员 + 旁路位；
- C901 门禁：`test_lint_hygiene_guard` 盯着 src 14 项不涨；tests 侧零断言已就位；
- 已按默认推进的裁决：bare 不暴露给用户；参照实现放 `tests/_fixtures/`（B2）。

## 5. 在阶段 1 中的位置

```
B1 bare 形态（本批）──► B2 参照实现 + 三侧差分 ──► B3 不变量门禁 + 侵入点清单
```

bare 是差分的**中间侧**：比参照实现多真实 strategy/引擎机制，比生产路径少全部
外围。三侧一致 → 语义对；不一致 → 登记差异（带过期条件）或裁决缺陷。

## 6. 业界先例调研（2026-12-02，回应"是否有业界类似设计支持"）

bare 的四个侧面各有成熟先例；"bare mode"这个名字是我们的，机制是行业通行组合。

### 6.1 最小核心循环哲学 —— OpenAI Agents SDK / Anthropic

OpenAI Agents SDK（Swarm 后继）被评测者概括为 **"intentionally minimal —
closer to plain Python than most frameworks"**：四个原语（Agent/Runner/Handoff/
Guardrail），循环近乎裸露（[tinyagents 对比](https://tinyagents.dev/compare/openai-agents-sdk)、
[Botonomy 架构评述](https://www.botonomy.ai/blog/agentic-ai/open-ai-agents-sdk)）。
Anthropic《Building effective agents》：从最简模式起步、可组合优于全家桶。

### 6.2 特性即可选步骤 —— smolagents / 本仓库的 llmwikify 血统

HuggingFace **smolagents** `MultiStepAgent`：`planning_interval` 是**可选参数**，
不设就没有 planning step（[DeepWiki](https://deepwiki.com/huggingface/smolagents/9.2-planning-intervals-and-strategy)、
[HF 文档](https://huggingface.co/docs/smolagents/en/reference/agents)）——与 bare
的 no-op 槽位同一形状。更直接：本仓库 2026-11-11 的循环引擎业界调研
（`loop-engine-industry-survey-20261111.md`）采纳的 llmwikify `UnifiedAgentLoop`
本身就是 **deciders dict 三检查点可插拔 + Pipeline 组合**——bare 要插槽的
Decider/Step 机制本来就是业界移植来的，bare 只是把"可插拔"用到极致。

### 6.3 横切面旁路开关 —— Agents SDK 的 tracing / Pydantic AI

OpenAI Agents SDK **tracing 默认开、可整体关**：`set_tracing_disabled(True)` 或
单次 `RunConfig(tracing_disabled=True)`（[官方文档](https://openai.github.io/openai-agents-python)）
——bare 的 `minimal` 旁路位是业界同款："给遥测/横切面留明确的关闭开关，不焊死"。
Pydantic AI 同理：instrumentation（Logfire）opt-in，agent 本体保持最小。

### 6.4 参照实现 + 差分测试 —— 编译器/数据库领域几十年标准方法

bare 作为三侧差分的中间侧，对应 **differential testing / test oracle** 传统：
McKeeman 编译器差分测试、SQLancer（数据库）、PyPy 与 CPython 双实现互测——
"用独立实现的 oracle 对照被测实现，一致性问题可归因到具体一侧"。各家 cookbook
公开发布的几十行裸循环示例即业界通行的"参考循环"语义锚点（= 我们 B2 的参照实现）。

### 6.5 反向教训（业界踩过的坑，反向支持）

**LangChain AgentExecutor 的弃用**：全家桶式 executor（什么都有、什么都关不掉）
被官方弃用、推荐迁往 LangGraph 组装式原语——理由正是"单一 executor 无法按需
裁剪、难以推理"。这是本仓库"两块石头 + 全家桶 loop"路线的业界预演。

## 7. bare 的作用论证（回应"新建 bare 有什么作用"）

1. **差分测试的变量隔离（最核心）**：参照 vs bare 的差异 = 真实引擎机制与语义的
   偏差（缺口 A 这类"只活在真实引擎里"的闸位错误，假件复现不了）；bare vs 生产
   的差异 = 外围机制清单（每条必须可指名道姓，说不出来即发现未登记物）。没有
   bare，三侧塌成两侧，不一致无法归因。
2. **调试二分器（日常收益）**：同一场景 bare/生产各跑一遍，行为分叉点在哪一层
   一目了然——"问题在骨架还是在外围"的二分开关，之前不存在。
3. **阶段 2 瘦身的对照物（核心任务前置）**：bare 是"移干净之后的样子"的活标本。
   阶段 2 每移出一项横切关注点，对照 bare 回答"移完还等价吗"——没有它，大迁移
   只能靠 parity 测试保证"一致"，而一致≠对（已被缺口 A/B 证明）。
4. **成本几乎可忽略**：一个 `CustomStrategy` 子类 + 几个 no-op 槽 + 一个默认关闭
   的布尔位 + 十来个用例；生产路径零改动。
5. **反向论证**：不做 bare，B2 退化成两侧对照——变量隔离没了、调试二分器没了、
   阶段 2 没有等价对照物；省下约一天工作量，付出散布在阶段 1/2 的每次排查里。

## 8. 验证与门禁（与全仓约定一致）

定向用例 → solo 全量（`-n 12 --dist loadgroup`）→ `batch_gate` ALL GREEN →
`ruff` src C901 仍 14 / tests 0 → 架构数字同步（若 src 行数变化）→
路径限定中文 commit（不 push）。

## 9. 状态

2026-12-02 方案成文，业界先例与作用论证经用户确认，**开工**。

### 9.1 实施记录（2026-12-03）→ B1 完成，待全量门禁后提交

**落地物**（6 个 src 文件 + 1 个测试文件）：
- `strategy/bare.py`（新增）：`BareStrategy` + 判定型四槽 no-op
  （`NoOpStopStep`/`NoOpContinuationStep`/`NoOpProgressStep`/`NoOpResilienceStep`，
  Protocol 形状）；注册名 `"bare"`；
- `strategy/custom_steps.py`：补 `NoOpCompactionStep`（跳过压缩但**保留
  `loop._emit_iter_start` 调用**——它写 `loop._current_iter` 状态位，
  被 `loop/tools.py` 的 attempt 超时 seam 与工具事件消费，跳过会让迭代
  计数退化；该 emit 在 bare 下天然静默）；
- `loop/spec.py`：`LoopSpec.minimal: bool = False`（与 `on_event` 同级的
  横切字段）+ fold/to_legacy 支持；
- `loop/core.py`：四处消费——①注入链短路（`_injectors=[]` + ContextHub
  不注册 provider，hub 仍存在供 `_prepare_run` 无条件 build → 空 bundle
  零前缀）；②trace writer 强制不建（即使传了 trace_dir）；③事件外发
  强制置 None（`_on_event`/`_event_bus`——emit/trace 出口本就是"无订阅者
  即静默"形状）；④`_record_budget_usage` 早退（计数器恒 0）；
- `loop/core.py::_merge_spec`：补 `minimal` 合平行（与 `on_event` 同型——
  **初版遗漏**：显式 spec 的 minimal 会被 merge 丢弃，首跑测试即抓到）；
- `strategy/__init__.py`：注册 `"bare"` + 导出。

**构造入口**：不加旧式构造参数（方案承诺兑现）——bare 用
`AgentLoop(config, registry, spec=LoopSpec(minimal=True, context=ContextSpec(
strategy=BareStrategy(LoopConfig(...))), ...))`。实施中发现：显式 strategy 时
`_effective_max_iterations` 读 strategy.config，故 max_iterations 经
`BareStrategy(LoopConfig(...))` 传入（spec.budget 会被 strategy config 压过）。

**测试**：`tests/test_bare_loop.py` 10 例全绿——功能面 4（一轮工具→文本 /
I3 错误回灌 / 上限停机 / I8 两次运行一致）+ "没发生"4（注入器空+hub 空 /
trace_dir 给了也不落文件 / 预算计数器恒 0 / on_event 给了也零外发）+
wiring 断言（四槽确为 no-op、执行型三槽沿用默认）+ **默认守卫**
（不带 minimal 时注入器非空、事件正常外发——锁定"生产零变化"承诺）。

### 9.2 实施中的发现（记录，不扩域）

1. **max_iter 兜底文案读错来源（既有小缺陷）**：上限停机时 answer 文案
   "Reached max_iterations=**10** without a final answer."——数字读
   `loop.max_iterations`（构造参数）而非 effective 值（显式 strategy 时
   可能不同）。本测试场景 effective=1、文案=10。控制流无影响，属文案
   缺陷；留待阶段 1 后续小批或 B3 侵入点清单时一并处理。
2. **`_merge_spec` 盲区教训**：给 LoopSpec 加顶层横切字段时，merge 是
   逐组合并 + `on_event` 单点特判——新增顶层字段必须在 merge 里同步加
   合平行，否则显式 spec 的值被静默丢弃。首跑测试抓到（这正是 B1 用例
   作为"接线证据"的价值）。
3. 构造器是**显式签名**（无 `**kwargs`），旧参数手工逐项转发 fold——
   "走 spec 入口"不是妥协而是该构造器的现实形态。

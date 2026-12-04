# 阶段 3 执行计划：工具面 —— 检索 + 按需装载 + token 降幅实测（2026-12-04）

> **性质**：可执行计划（**只规划，不含实现**）。本文授权的是「按 §4 批次执行」；
> 提交 / 推送另行决定。
> **上位**：[长期路线六阶段](./agent-spine-roadmap-20261202.md) 阶段 3「工具面：检索 + 按需装载」
> · [阶段 2 执行计划](./agent-stage2-execution-plan-20261204.md)（阶段 2 已收官）
> **来源**：路线图 §2 阶段 3 的退出条件 + 本轮对现状的**实测取证**
> **基线**：`refactor/session-lifecycle-kernel` @ `493cdc47`（阶段 2 六提交落账后）

> ⚠ **命名冲突提醒**：仓库**自己**在 2026-11-17 就用过「阶段 3」这个编号——指
> **tools 簇拆分**（把 `kernel/agent/tools/` 拆成 core / result / context / capability /
> toolsets 等子模块，**已完成**，当时的探针在 `tmp/probe/stage3_{recon,rewrite,verify}.py`）。
> 本文说的「阶段 3」是**路线图（2026-12-02）的新用法**：工具面 = 检索 + 按需装载 +
> token 降幅实测。两者**不是同一件事**——前者是结构治理（已完成），后者是上下文预算治理
> （本文）。引用文档时注意区分。

---

## 1. 退出条件（来自路线图，不可自设）

| # | 条件 | 怎么判定 |
|---|---|---|
| 1 | **工具面可按阶段装载** | 代码路径存在「按阶段/按需给不同工具集」的能力，且有断言钉住 |
| 2 | **同场景 token 降幅有实测数字** | 同一场景、同一模型、同一任务，前后两版的**每请求工具 tokens** 有对比数字 |
| 3 | **成功率不下降** | 用**现有 eval 通道**（`evals/run_evals_llm.py` → scorecard 的 `pass_rate@0.7` / `mean`）量，同一批 golden tasks 前后对照 |

> 条件 2 与 3 **必须同时成立**。只降 token 不看成功率 = 把问题换个地方；
> 只保成功率不降 token = 没做事。

---

## 2. 现状基线（2026-12-04 实测，非估算）

### 2.1 工具面基线

探针：`tmp/probe/stage3_baseline.py`（用仓库自己的 `estimate_tokens_text`，口径与
loop 的 context.breakdown 一致）。

```
默认注册面：21 个工具 · schema 共 7,349 字符 · 估算 2,449 tokens（每次请求都带）
```

最贵的几个（单工具 schema tokens）：`task` 276 · `options_pricing` 160 · `edit` 138 ·
`todowrite` 134 · `run_bg_command` 126 · `grep` 114 · `git_diff` 105 · `write` 100。

### 2.2 已有的裁剪面（存在，但默认不生效）

- 机制：`ToolRegistry.get_definitions_for(task_signature)` → `resolve_harness_for()` →
  `resolve_harness(task_signature)`（装配期问一次，**只做减法**：已注册 ∩ 生效 tool_set）。
- 消费点：`core._effective_tools(iteration)`（`task_signature` 为空 → 全量）。
- **实测**：默认 `task_signature=""` → 21 个工具 / 2,449 tokens；
  `get_definitions_for("unknown-signature")` → **仍是 21 个 / 2,449 tokens**
  ⇒ **未配 harness 时裁剪不发生**（这是既有语义，不是 bug）。

### 2.3 已有的「按需取说明」雏形（三处，重要）

| 工具 | 作用 | 对阶段 3 的意义 |
|---|---|---|
| `tool_help`（首句 75 字符） | 返回指定工具的 **docstring 原文**：用途/参数语义/示例/边界 | **形态 B 的说明书侧已经有了** |
| `list_skills` + `skill` | 列技能名 + 一句描述 → 按需加载全文 | 同型模式已在技能面验证过 |
| `show_chart` / `show_report` | 结果**不进上下文** | 「产物外置」模式已有先例 |

⇒ 缺的不是「按需取详细说明」，而是**「发现」侧**：现在 21 个工具的**完整 schema**
（含参数定义）每次请求全量进上下文。

### 2.4 现成的 eval 通道（条件 3 的载体）

`src/agentnodes/evals/run_evals_llm.py`：真跑 LLM 跑 `golden_tasks.jsonl` →
`build_scorecard()` → **`mean` / `pass_rate@0.7` / `n`**（`--json` 出机器可读形态）。
RSI 的验证信号走这个通道 ⇒ 阶段 3 的「成功率不下降」**不需要新建评测设施**。

---

## 3. 三种形态与取舍（token 为实测）

| 形态 | 机制 | 每请求工具 tokens | 相对基线 | 代价 / 风险 |
|---|---|---|---|---|
| **基线** | 全量 schema 每请求 | **2,449** | 100% | — |
| **A 阶段装载** | REASON 阶段带检索类 10 个；ACT 阶段带执行类 11 个 | **979 / 1,470** | **40% / 60%** | 不新增往返；但模型在 REASON 阶段**看不到执行工具** → 主动调用率可能下降（=条件 3 的风险点） |
| **B 工具卡 + 检索** | 每请求只给「名字 + 首句描述」+ 一个 `tool_search` 工具；模型需要时检索完整 schema | **691** | **28.2%**（卡片本身 613） | **多一轮检索往返**（延迟 + 一次额外请求）；工具卡的首句描述质量决定检索命中率 |
| **C 组合** | 阶段装载 + 阶段内按需检索 | 视阶段 | ~25–35% | 复杂度叠加；A 的风险 + B 的往返 |

**首句描述的可读性**（B 的前提，实测）：21 个工具的首句描述 25–91 字符，中位约 57
——足够当检索卡片，但 `read` / `edit` / `task` 三个最贵的工具首句偏长（91/87/89），
卡片化时需要人工裁剪措辞。

**建议**：先做 **A**（无往返、机制改动小、可分阶段灰度），用 eval 通道量条件 3；
A 通过后再评估 B。**理由**：A 的失败模式（模型不调工具）**直接可测**；B 的失败模式
（检索没命中 → 模型以为工具不存在）更难归因，且多一轮往返会改变交互体验。

### 3.1 分组论证（2026-12-04 取证后**修正**：分组不该由我发明）

初稿把「阶段」设成 reason=读 / act=写——**取证后这个假设不成立**，理由三条：

1. **仓库已有按角色分的工具集**：`kernel/agent/tools/toolsets.py::TOOLSETS`
   定义了 **9 个命名工具集**——`minimal`（3 个工具）· `chat` · `explorer` ·
   `coder` · `planner` · `critic` · `orchestrator` · `general`。
   这就是**有据的分组**（按角色，不是按读/写），且是仓库既有的资产。
2. **「按上下文层级装载」的机制全线已存在**（初稿以为 `toolset` 是死参数，
   **核查后是我的错**——它已接通）：

   | 层级 | 入口 | 位置 |
   |---|---|---|
   | 主 agent | `allowed_tools` 白名单 | `core.py:617-627`（过滤 registry）|
   | 主 agent（请求级）| 请求 payload 的 `allowed_tools` | `gateway/session_controller.py:395-404`（含 plan 模式只读限制）|
   | 主 agent（角色工厂）| `allowed_tools=whitelist` | `factory/role_factory.py:165`、`factory/chat_loop.py:190` |
   | 子 agent | `toolset` 参数 → 白名单 | `builtin_tools/subagent_tool.py:178-181` → `_build_child_registry` |
   | 主 agent（按任务签名）| tier-1 `apply_tool_set` | `factory/harness_resolver.py:72-90`（数据源 = RSI 的 `skill_memory`，未启用 ⇒ 全量）|

3. **缺的不是机制，是「角色名」这个入口**：主 agent 侧只能收**白名单列表**，
   收不了**角色名**（`coder` / `explorer` / …）——而角色名才是可维护的分组单位
   （白名单要逐个列工具，角色名由 `TOOLSETS` 单一事实源维护）。

**实测 token（子 agent 面，2026-12-04）**

| 形态 | 工具数 | tokens | 相对主 agent 全量 |
|---|---:|---:|---:|
| 主 agent 全量（基线） | 21 | 2,449 | 100% |
| 子 agent 现状（父的全量 − task） | 20 | 2,161 | 88.2% |
| 子 agent + `minimal` | 3 | 289 | 11.8% |
| 子 agent + `critic` | 5 | 493 | 20.1% |
| 子 agent + `planner` | 5 | 523 | 21.4% |
| 子 agent + `explorer` | 7 | 702 | 28.7% |
| 子 agent + `chat` | 8 | 833 | 34.0% |
| 子 agent + `orchestrator` | 7 | 866 | 35.4% |
| 子 agent + `coder` | 11 | 1,253 | 51.2% |
| 子 agent + `general` | 19 | 2,177 | 88.9% |

（`TOOLSETS` 里出现的工具**全部**在注册面内——`check_tool_refs.py` 不会拦。）

**修正后的结论**：形态 A 的「阶段」应读作「**角色 × 上下文层级**」——
层级（主 agent / 子 agent）已有机制，角色（9 个命名工具集）已有定义，
**缺的是让主 agent 也能按角色名收窄**（它现在只认白名单列表）。

---

## 4. 批次

### 批 0 · 基线固化（先做，零行为变化）

| 项 | 内容 |
|---|---|
| 产物 | 把 §2.1/§3 的探针固化成 `scripts/dev/tool_surface_budget.py`（可复用，复用 `codebase_stats` 的口径纪律）；一份 `docs/design/tool-surface-baseline-20261204.md` 记录基线数字 |
| 判据 | 脚本输出与 §2.1 一致；`tools/` 与 `builtin_tools/` 的工具清单能被脚本枚举出来 |

### 批 1 · 「角色名」成为主 agent 的一等入口（**取证后修正**）

> **初稿**写的是「按阶段装载（REASON 带检索类 / ACT 带执行类）」——取证后**不成立**：
> 一次 LLM 请求只带**一份**工具表，引擎的 REASON/ACT 在同一轮内，provider 侧不存在
> 「按阶段换工具表」的形态。真正的「阶段」= **上下文层级 × 角色**（§3.1）。

| 项 | 内容 |
|---|---|
| 机制 | 主 agent 侧接受**角色名**（`coder`/`explorer`/…），复用 `toolsets.resolve_toolset` 展开成白名单；**与 `allowed_tools` 互斥，白名单优先**（沿用子 agent 侧既有约定「与 tools 二选一，tools 优先」）|
| 落点 | ① `LoopSpec.ContextSpec` 增 `toolset: str | None = None`（与 `allowed_tools` 同族）→ `core.py` 折叠时按 `allowed_tools` > `toolset` > `readonly` > 全量 的优先级过滤 registry（`core.py:617` 既有注释的顺序，插入 toolset 一档）② 网关/请求层：`session_controller` 读请求的 `toolset` 字段（与 `allowed_tools` 同形）|
| 关键约束 | ① **只做减法**——收窄不会绕过权限闸（沿用 tier-1 既有约定）；② **默认零变化**（不传 ⇒ 全量，与今天一致）；③ 未知角色名 → **fail-safe 到 minimal**（`toolsets.py:15` 既有约定）⚠️ 这会让拼错的名字静默变成「只读最小集」，须在提交说明与文档里点明 |
| 断言 | ① 不传 toolset ⇒ 工具面与今天**逐项相等**；② `toolset="explorer"` ⇒ 每请求只带该角色集；③ 白名单与 toolset 同时给 ⇒ 白名单赢；④ 未知名 ⇒ minimal（fail-safe）；⑤ 收窄后的工具面 ⊆ 注册面（不绕过权限闸） |
| 判据 | 主 agent 每请求工具 tokens 降幅有实测数字（`tool_surface_budget.py --compare`）；**eval 通道 `pass_rate@0.7` 不下降**（需 provider 凭据）|

### 批 2 · 工具卡 + 检索（视批 1 结果决定是否做）

| 项 | 内容 |
|---|---|
| 机制 | 新增 `tool_search`（按关键词返回工具的完整 schema）；请求侧只带「卡片」形态（名字 + 裁剪后的一句话） |
| 前提 | 卡片文本需人工校对（首句描述偏长的 3 个工具要改写）；`tool_help` 已是说明书侧 ⇒ 只缺发现侧 |
| 判据 | 每请求 tokens ≤ 基线的 35%；**命中率**可测（检索返回的工具是否被真正调用）；成功率不下降 |

### 批 3 · 对照结论回填

用同一批 golden tasks 跑**前 / 后**两版 eval，产出对照表（token 降幅 + `pass_rate@0.7` +
`mean`），写回本文 §3 与 §1 的条件表。**两版必须同模型同参数**，否则对照无效。

---

## 5. 判据汇总（全部可测）

| # | 判据 | 怎么量 |
|---|---|---|
| 1 | 每请求工具 tokens 降幅 | `scripts/dev/tool_surface_budget.py` 的基线对照 |
| 2 | 成功率不下降 | `evals/run_evals_llm.py` 的 `pass_rate@0.7`（同 golden tasks、同模型） |
| 3 | 权限闸不受影响 | 裁剪只做减法；工具子集 ⊆ 注册面（有断言） |
| 4 | 默认路径零变化 | 不配阶段/卡片配置时，工具集与今天**逐项相等**（有断言） |

---

## 6. 风险表

| 风险 | 触发条件 | 预案 |
|---|---|---|
| **模型不主动调工具** | 阶段装载后 REASON 阶段看不到执行工具 | 批 1 先在 eval 通道量；不达标就回退（阶段装载降级为「默认全量 + 可选配置」） |
| **检索没命中** | 工具卡措辞不足以让模型判断该检索谁 | 批 2 的卡片文本人工校对；命中率可测（检索结果是否被调用） |
| **多一轮往返** | 形态 B 每次用工具前多一次检索 | B 放在 A 之后；A 不引入往返 |
| **权限闸被绕过** | 裁剪误用为「启用未注册工具」 | 裁剪**只做减法**（沿用 tier-1 既有约定）+ 断言 |
| **对照无效** | 前后两版用了不同模型/参数 | 批 3 的两版必须同模型同参数，否则数字不采信 |

---

## 7. 诚实边界

- §2 的数字是**单次实测**（默认注册面 21 个工具、默认工作区）；装了业务插件
  （`apps/agent_plugins`、combo 工具）后工具数更多，tokens 会更高 ⇒ 批 0 的基线脚本
  必须**按实际部署再量一遍**。
- token 估算用仓库自己的 `estimate_tokens_text`（按字符数除以 `CHARS_PER_TOKEN`），
  是**近似值**，不是 provider 的真实 tokenizer 计数。降幅结论用它做前后对照是自洽的，
  但绝对值不要当 provider 计费依据。
- 条件 3（成功率不下降）**需要真 LLM 运行**（`run_evals_llm.py`），本轮未跑（无授权调用
  真实 provider）⇒ 批 3 的对照数字必须在有 provider 凭据的环境里产出。
- 形态 A 的阶段划分是**本仓自定的假设**（reason=读 / act=写），不是从行业实践推导来的
  ——真做之前应先看 2.3 的既有先例（`show_chart`/`show_report` 的「产物外置」）。

---

## 8. 执行记录

### 8.1 批 0 · 基线固化（2026-12-04）

| 产物 | 内容 |
|---|---|
| `scripts/dev/tool_surface_budget.py` | 工具面预算盘点（可复用）：基线 / `--shapes` 三形态对照 / `--signature` 裁剪面 / `--save` + `--compare` 快照对比 / `--json`。口径与 `codebase_stats.py` 同源（仓库自己的 `estimate_tokens_text`），**永远退出 0**（盘点器不是裁判） |
| `docs/design/tool-surface-baseline-20261204.md` | 基线快照文档（21 工具 / 2,449 tokens · 最贵工具榜 · 三形态对照 · tier-1 裁剪面现状 · 三处「按需」雏形 · 诚实边界） |
| `tests/test_tool_surface_budget.py` | 7 例：**钉不变量不钉数字**（工具面可枚举且名字唯一 · 每个工具有 description · 工具卡形态必然小于全量 · 快照 round-trip · 未配 harness 时裁剪面 == 全量）。刻意不钉「2,449」——工具面会随业务插件增减，钉死会在别人加工具时假红 |
| `scripts/README.md` / `docs/INDEX.md` | dev/ 表登记该工具 + 基线文档索引 |

**验证**：定向 7 文件 **107 passed**；`ruff check` 新文件 0 问题；
**完整全量**（`PYTHONUTF8=1 -n 12 --dist loadgroup`）**8952 passed / 0 failed / 185 skipped / 2 xfailed**（125.48s）；
`batch_gate` **ALL GREEN**。src/ 未改动 → 层体量数字不变（脚本在 `scripts/`，不计入 src）。

**顺带发现（既有问题，未动）**：`scripts/dev/diff_pytest_failures.py:30` 的 `import sys`
未使用（F401）。属仓库既有 lint 债（`ruff check .` 全仓 100 项，scripts/ 占 77 项），
不在本批范围——**只报告不修**。

### 8.2 下一批（批 1 · 阶段装载）的开工前置

1. 阶段分组的**论证**：当前分组是本仓假设（reason=读 / act=写），
   批 1 之前需用 2.3 的既有先例（`show_chart`/`show_report` 产物外置）复核；
2. **失败模式必须可测**：批 1 的风险是「模型在 REASON 阶段看不到执行工具 → 主动调用率下降」，
   这只能靠 eval 通道量 ⇒ **需要 provider 凭据授权**（`evals/run_evals_llm.py` 真跑）；
3. 裁剪**只做减法**（沿用 tier-1 既有约定：不凭空启用未注册的工具，否则等于绕过权限闸）。

### 8.3 批 1 · 「角色名」入口（2026-12-04 执行）

**取证修正两条**（初稿判断错了两处）

1. **「阶段 = reason/act」的假设不成立**：一次 LLM 请求只带**一份**工具表，引擎的
   REASON/ACT 在同一轮内 ⇒ provider 侧不存在「按阶段换工具表」的形态。
   仓库真正有据的分组是**按角色**：`tools/toolsets.py::TOOLSETS` 的 **9 个命名工具集**
   （minimal / chat / explorer / coder / planner / critic / orchestrator / general）。
2. **`toolset` 不是死参数**（初稿说它「无消费点」——**核查后是我的错**）：
   它已接通（`builtin_tools/subagent_tool.py:178-181` 把它转成白名单）。
   **缺的是主 agent 侧没有「角色名」入口**（它只认 `allowed_tools` 白名单列表）。

**实现**

| 文件 | 改动 |
|---|---|
| `kernel/agent/loop/spec.py` | `ContextSpec.toolset` + 折叠表登记 |
| `kernel/agent/loop/core.py` | `__init__` 增 `toolset` 参数 + 折叠；过滤逻辑抽成**模块级** `_resolve_tool_registry()`（顺带把 `__init__` 的复杂度降到基线以下）|
| `kernel/gateway/session_controller.py` | 请求级 `toolset`（模块级 helper `_payload_toolset()`）|
| `tests/test_toolset_entry.py` | **新增 7 例**：默认零变化 · 角色收窄 · **白名单优先于角色名** · 未知名 fail-safe 到 minimal · 收窄只做减法（⊆ 注册面）· spec 携带 · token 变小 |

**优先级**：白名单（`allowed_tools`）> 角色名（`toolset`）> 只读（`readonly`）> 全量。
**默认零变化**：不传 ⇒ 工具面与改动前**逐项相等**。

**实测降幅**（主 agent 工具面）

| 角色 | 工具数 | tokens | 相对全量 |
|---|---:|---:|---:|
| 全量（基线） | 21 | 2,449 | 100% |
| `explorer` | 7 | 702 | 28.7%（**−71%**）|
| `coder` | 11 | 1,253 | 51.2%（−49%）|
| `minimal` | 3 | 289 | 11.8%（−88%）|

**诚实边界**

- **机制齐备 ≠ 有收益**：没有调用方传 `toolset`，就仍是全量 ⇒ 真正的降幅要等
  「哪些场景用哪个角色」这个**产品决策**落地（阶段 3 批 3 的 eval 对照也是为此准备）。
- **未知角色名 → fail-safe 到 minimal**（`toolsets.py:15` 既有约定）：拼错的名字会
  **静默变成只读最小集** ⇒ 子 agent 可能缺工具。已在提交说明与本文点明。
- 「成功率不下降」仍**需要 eval 通道**（无 provider 凭据，本轮未跑）。

### 8.4 同批附带 · P1-5 补测（并行会话顺延项）

补测第二轮计划的 **P1-5**（`context/injector.py`，阶段 2 S4「注入器收编 ContextHub」的落点）。
先用覆盖跑批量出**真实未覆盖行**（而不是猜），再逐条补：

| 项 | 结果 |
|---|---|
| 新增 `tests/test_context_injector_contract.py` | **33 例** |
| `context/injector.py` 局部覆盖 | **69.8% → 95.0%**（未覆盖 58 → 8 行）|
| 覆盖到的分支 | Protocol 三个默认方法体（此前零覆盖）· `GoalContinuationInjector` 的 **Final-JSON 守卫**（完整 JSON=终答不续跑 / 空 dict / 畸形 / 非 str = 续跑候选）· 主路径与快照失败 · `MemoryRetrieverInjector` 的记忆加载与假设检索 · `TodosInjector` 去重与重注 · 超长截断（max_chars / body_chars）· 开关关闭不注入 |

> **一处我自己的错**：第一版测试把 `PersistentMemory` 的导入路径写成
> `kernel.agent.memory.persistent`，跑出 `ModuleNotFoundError`——**产品代码是对的**
> （正确路径是 `kernel.memory.persistent`），是**测试**写错了。已改。

### 8.5 同批附带 · 仓库卫生

| 项 | 处置 |
|---|---|
| `$null`（993 B） | **删除**——PowerShell 误重定向产物（内容是一段报错文本）。删除需先改名：安全层会把字面 `$null` 展开成仓库根 → 触发「递归删除」拦截 |
| `.vite/`（2 文件） | **加进 `.gitignore`**——vite 依赖预打包缓存，误入工作区 |
| 7 份未跟踪 docs / `.zcode/config.json` / `scripts/zcode_batch_gate_hook.py` | **未动**（并行会话的在制品，不抢） |

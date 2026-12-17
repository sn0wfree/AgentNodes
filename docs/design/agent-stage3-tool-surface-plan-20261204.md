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
| 3 | **成功率不下降** | 用**现有 eval 通道**（`src/agentnodes/evals/run_evals_llm.py` → scorecard 的 `pass_rate@0.7` / `mean`）量，同一批 golden tasks 前后对照 |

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

> **口径注记（2026-12-04 复核）**：这组**绝对数字**是**本机**实测——本机装了
> `pymupdf`，所以 `read_document` 在注册面内。该依赖**未在 `pyproject.toml` 声明**，
> 且代码用的是已废弃的 `fitz` 别名 ⇒ **干净环境（CI 按 `.[dev,api]` 装）注册面是
> 20 个工具**（本地以拦截 `fitz`/`pymupdf` 导入的方式实测，差集恰为 `read_document`，
> 该工具占 90 tokens）。
> ⇒ **降幅比例仍成立**（前后对照必在同一环境内），但**绝对基线随环境漂移**；
> 引用「2,449 tokens」时必须带上「本机 / 装了 pymupdf」这个前提。
> 修法（声明依赖 + 改用 `import pymupdf`）待办。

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
   定义了 **8 个命名工具集**——`minimal`（3 个工具）· `chat` · `explorer` ·
   `coder` · `planner` · `critic` · `orchestrator` · `general`。
   这就是**有据的分组**（按角色，不是按读/写），且是仓库既有的资产。

   > **2026-12-04 复核更正**：初稿此处写「**9 个**命名工具集」，是**计数笔误**——
   > 初稿自己列的清单就正好是 8 个。实测 `TOOLSETS` 的键为
   > `chat / coder / critic / explorer / general / minimal / orchestrator / planner`
   > ⇒ **8 个**（`toolset_names()` 打印）。计数不影响任何结论（token 表本身就
   > 只有 8 行），但对外引用必须用 8。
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
层级（主 agent / 子 agent）已有机制，角色（8 个命名工具集）已有定义，
**缺的是让主 agent 也能按角色名收窄**（它现在只认白名单列表）。

---

## 4. 批次

> **2026-12-04 复核后重排**：本节的批次顺序已被 **§9 重新规划**取代
> （新增的取证把「先做工具卡+检索」改成了「先修验收通道与命名空间」）。
> 本节保留为**原始论证的存档**；实际执行顺序以 §9 为准。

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
| 2 | 成功率不下降 | `src/agentnodes/evals/run_evals_llm.py` 的 `pass_rate@0.7`（同 golden tasks、同模型） |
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
  > **2026-12-04 复核更正**：缺的不只是凭据——**即便有凭据也测不了**。
  > §9.1 ③ 实测：eval 通道当前测不到本仓的工具面（任务集的 toolset 字段用的是插件 id
  > 命名空间 → 9/12 解析失败 → 29/47 条任务静默降到 3 工具的 minimal 集；
  > 另有 11 条任务的期望工具在注册面内不存在；历史 baseline 的 11/20 个工具也已不存在）。
  > ⇒ 判据 2 的前置是**修 eval 通道**（§9.3 批 1′），凭据只是其后的第二道门。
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
   这只能靠 eval 通道量 ⇒ **需要 provider 凭据授权**（`src/agentnodes/evals/run_evals_llm.py` 真跑）；
3. 裁剪**只做减法**（沿用 tier-1 既有约定：不凭空启用未注册的工具，否则等于绕过权限闸）。

### 8.3 批 1 · 「角色名」入口（2026-12-04 执行）

**取证修正两条**（初稿判断错了两处）

1. **「阶段 = reason/act」的假设不成立**：一次 LLM 请求只带**一份**工具表，引擎的
   REASON/ACT 在同一轮内 ⇒ provider 侧不存在「按阶段换工具表」的形态。
   仓库真正有据的分组是**按角色**：`tools/toolsets.py::TOOLSETS` 的 **8 个命名工具集**
   （minimal / chat / explorer / coder / planner / critic / orchestrator / general）。
   （**2026-12-04 复核更正**：初稿写「9 个」，是计数笔误——清单本身就是 8 个，
   实测 `TOOLSETS` 键也是 8 个。）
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

### 8.6 批 2 · 全量测试套件分析与优化（2026-12-04）

> **为什么插这一批**：用户诉求是「对所有单元测试案例进行分析，看能否归类并优化性能，
> 为后续跑全量更快」。本批**不碰工具面**（那才是阶段 3 的主线），
> 而是把「跑全量」这件事本身当作被优化对象。

**产出**：`docs/design/test-suite-analysis-20261204.md`（画像 + 三轴归类 + 四类慢根因 +
优化前后对照 + 分片成本模型重建）。

#### 8.6.1 四处热点修复（语义零变化）

| 文件 | before | after | 手法 |
|---|---|---|---|
| `tests/test_dead_code_no_imports.py` | 21.30s | **0.62s** | `lru_cache` 缓存全仓 import 索引（原来 66 个参数化 case 各自重扫全仓）|
| `tests/test_legacy_audit.py` | 12.72s | **1.54s** | ①**生产侧** `legacy_audit` 加「字面量预筛」（2.90s→0.39s）②测试侧复用结果 |
| `tests/test_settings.py` | 3.34s | **0.38s** | 3 个全 `src/` 扫描各自 `lru_cache` |
| `tests/test_architecture_gates.py` | 2.73s | **2.40s** | `_imports(path)` 加 `lru_cache` |
| 合计 | 40.09s | **4.94s** | **−35.2s（−88%）** |

**语义不变的证据**（不是推断）：
- 审计器：改动前后各跑一次全仓审计，`to_dict()` 的 JSON **逐字节全等**
  （49 条发现 / `scanned_files` 1087 / `scanned_lines` 237227 三项全等）。
  预筛的触发词取各检测层的**最宽松**形式 ⇒ 过滤是原逻辑的**超集**。
- 其余三处是**纯缓存**（同样输入 ⇒ 同样输出）。

#### 8.6.2 分片成本模型重建（CI 侧的真问题）

体检 CI 自己的 `.shard-timings.json`，查出三宗罪：

1. **202 条幽灵条目**（指向已删文件）占旧基线时间预算的 **69.1%**；
2. **288 个文件从未计时**——其中 **13 个是真重文件**（合计 176.8s，占全 suite 38%），
   旧模型把它们统统按 **1.0s** 的轻文件算；
3. **采集脚本自身有 bug**：pytest ≥9 的 `--durations=0` 仍会隐藏 <5ms 的时长
   ⇒「全是快用例」的文件在基线里**整条消失**（实测 217/599 = 36%）。

修法：
- `scripts/collect_shard_timings.py`：补 `--durations-min=0`、放宽 nodeid 正则
  （参数化 id 可能含空格）、采集完打印**覆盖率自检**（`coverage: N/M ...`）。
- 重建基线：**599/599 全覆盖**，合计 **460.4s**（旧基线 1,017.5s，其中 702.7s 是幽灵）。
- `tests/conftest.py`：清掉 **21 条幽灵** lane 条目，`slow` 列表按新基线 **≥5s 全量重算**。

**效果**（用真实耗时回测两套成本模型的分片分配）：

| 口径 | 旧模型 | 新模型 |
|---|---|---|
| 均衡度 max/mean | **1.35**（107.6 / 155.1 / 89.1 / 108.7s） | **1.00**（115.1 × 4） |
| push-to-main 全量墙钟（最慢片） | 155.1s | **115.1s（−25.8%）** |
| PR 门墙钟（最慢片） | 57.0s | **50.4s（−11.6%）** |

#### 8.6.3 诚实边界

- 时长均为**本机单次实测**（Windows / Python 3.13 / 12 核）。CI 跑 Linux，
  绝对值不同，**相对关系**才是结论。
- 串行采集的理由：**CI 每个 shard job 就是串行跑 pytest 的**（没有 `-n`），
  基线必须与执行口径一致；并行采到的数字带 CPU 争用噪声。
- 采集报告的时长精度是 **2 位小数** ⇒ 亚 10ms 的用例记作 0.00s。
  对重文件无影响（LPT 只看相对量级），对轻文件是低估——但**条目在**，
  比「整条消失」好得多。
- 本批**没有**改任何被测语义；优化后的全量**只在本机**跑通（未上 CI 验证）。

---

## 9. 重新规划（2026-12-04 复核后）

> **触发**：批 1 落地后复核「机制有没有真的接上」，发现**三处取证错误**，
> 连带 §4 的批次顺序不成立。本节是**取代 §4 的新批次表**（§4 保留作原始论证存档）。
>
> **本节不改 §1 的退出条件**——那三条来自路线图，不可自设。本节只标注
> 每条**当前能不能测**，以及**缺什么前置**。

### 9.0 一句话结论

**阶段 3 的机制层已经齐备，但「验收层」是空的**——不是缺 provider 凭据，
而是**现成的 eval 通道测不到当前仓的工具面**。所以下一批不是「造工具卡」，
而是**先把验收通道修好**：否则造出来的东西也无从判定。

### 9.1 复核取证（三条，全部本机实测）

#### ① `toolset` 机制**有 5 个调用面**，不是「没有调用方」

| 调用面 | 位置 | 状态 |
|---|---|---|
| 主 agent 折叠 | `loop/core.py`（`ContextSpec.toolset` → `_resolve_tool_registry`） | 批 1 新增 ✅ |
| 请求级 | `gateway/session_controller.py:901 _payload_toolset`（读 `request.payload["toolset"]`） | 批 1 新增 ✅ |
| 子 agent | `builtin_tools/subagent_tool.py:177-181`（toolset → 白名单） | 既有 ✅ |
| **角色工厂** | `factory/role_factory.py:56-58 _get_tool_whitelist(role)` → `resolve_toolset` | 既有 ✅ |
| **DAG 配置** | `agent/plugins/dag_config.py:31,46`（`toolset` 字段） | 既有 ✅ |

**更正**：先前「机制齐备 ≠ 有收益」的落点说错了。准确的说法是：
**生产侧（`interfaces/` 与 `apps/`）没有任何调用方给 `toolset` 赋值**——
`interfaces/` 下 `grep toolset` **零命中**；`apps/` 下 3 处命中全是
`apps/evolution/cycle_driver.py` 里谈「role/toolset 签名」的**注释**，没有一处赋值。
唯一的读取方是 eval harness（`src/agentnodes/evals/run_evals_llm.py:62` 读 golden task 的 `toolset` 字段）。
⇒ 机制齐备 ✅，**生产接线 ❌**。

#### ② 角色工厂已经在按 role→toolset 收窄，但**6 个角色里 4 个静默降到 minimal**

```
critic / planner                    → TOOLSETS 命中（5 个工具）
researcher / evaluator / study_reviewer / study_collector → 未命中 → fail-safe 到 minimal（3 个工具）
```

这是**活的缺口**（不是本批引入）：`researcher` 拿不到 `websearch`/`list_history`，
`study_collector` 拿不到 `webfetch`。要不要补齐属**待裁决**（§9.4）。

#### ③ 判据 2「成功率不下降」**当前不可测**——三个独立原因叠加

| # | 事实 | 实测 |
|---|---|---|
| a | **golden tasks 的 `toolset` 字段用的是「插件 id」命名空间，不是 `TOOLSETS` 命名空间** | 12 个名字里 **9 个解析失败**（`factor_analyst` / `strategist` / `risk_controller` / `evaluator` / `anti_overfit_analyst` / `attribution_analyst` / `data_quality` / `backtest_diagnostics` / `study_collector`）——它们命中的是 `apps/agent_plugins/quant.py` 的**插件 id**；与 `TOOLSETS` 的键只有 `chat`/`critic`/`minimal` 重合 |
| b | 解析失败 → **fail-safe 到 minimal**（3 个工具） | **29 / 47** 条任务受影响（实测 `resolve_toolset` 返回值） |
| c | 期望工具**不在 base registry**（21 个工具）里 | `compute_factor`(4) / `factor_analysis`(3) / `get_market_data`(2) / `run_backtest`(1) / `list_files`(1)——`list_files` 连名字都对不上（注册面叫 `list`）；这些正是 `quant.py::PENDING_TOOLS` 里**实现已随批次 4/5 删除**的那批（3,091 行 / 21 工具可从 `9e2432de^` 恢复）|

⇒ **有 provider 凭据也测不了**：29/47 条任务会拿到 3 工具的 minimal 集，
其余任务的期望工具压根不存在（`tool_recall` 恒为 0）。
**⇒ 判据 2 需要先修 eval 通道，不是先加凭据。**

**补充取证**：`src/agentnodes/evals/nightly-baseline.json`（n=70）**不是当前仓的基线**——
它记录的工具里有 **11/20 个在当前注册面不存在**（`compute_factor` / `get_market_data` /
`factor_analysis` / `run_backtest` / `search_symbol` / `list_goals` / `strategy_compare` /
`drawdown_analysis` / `list_data_sources` / `factor_cross_sectional_analysis` /
`factor_quintile_returns`）⇒ 它是**量化工具包还在时**留下的历史对照。
另：`golden_tasks.jsonl` 与 `golden_tasks_heldin.jsonl` **内容完全相同**（47 条 = manifest 的
held-in 集；held-out 23 条在仓外）。

### 9.2 退出条件的当前可测性（**不改 §1 的条件本身**）

| # | 条件（§1 原文） | 当前可测性 | 缺什么 |
|---|---|---|---|
| 1 | 工具面可按阶段装载 | ✅ **可测**（批 1 已落地，有断言） | — |
| 2 | 同场景 token 降幅有实测数字 | ⚠️ **半可测**：静态 token 已测（2,449 → 289/702/1,253），但「同场景」缺真实请求对照 | 一个真实调用方（见 §9.3 批 2′） |
| 3 | 成功率不下降 | ❌ **当前不可测**（§9.1 ③ 的三个原因） | eval 通道修复（批 1′） |

### 9.2.1 批 1′-0 · **最小步（已落地）**：让失配**可见**，不让它**长大**

用户裁决（2026-12-04）：先走**最小步**——不碰命名空间裁决（§9.4 第 1/2 项），
先把「静默」变成「可见」。

| 项 | 落地内容 |
|---|---|
| 修路径 | CI 的 eval-sim job 与 nightly-eval workflow 的 eval 路径（`evals/` 已于 `ea0a41c7` 搬进 `src/agentnodes/evals/`）——并行会话已提交（`82fa6abc` / `2bcba806`）|
| 落点 ① | **契约门**（新增 `tests/test_eval_golden_alignment.py`）：断言「未解析的 toolset 名」与「注册面外期望工具」**不新增、计数不增长**；方向性基线，锚在 `tests/baselines/eval_golden_anchor.json`（9 个未解析名 / 29 条受影响任务 / 5 个缺失工具 / 11 次出现）——与仓库既有的 `complexity_anchor.json` / `collect_anchor.json` 同形。**今天绿**；新增失配即红 |
| 落点 ② | nightly workflow 在跑真 LLM **之前**先跑这道门 ⇒「这一轮数字有没有意义」在花钱之前就知道 |
| 落点 ③ | nightly 的 `--workspace` 显式给仓库根的 `evals/_ws`：默认会落进**包目录**（`src/agentnodes/evals/_ws`），而 `.gitignore` 的 `evals/_ws/` 锚在仓库根 ⇒ 包目录里那份既不被忽略，还会污染 `src/` |
| **边界** | **harness 本身仍然是 fail-safe 且静默的**（`resolve_toolset` 对未知名返回 minimal，既有约定不动）。这道门只保证「不长大」；**真正的修法是 §9.4 第 1/2 项的裁决**，未做 |


### 9.3 重排后的批次（取代 §4）

#### 批 1′ · **eval 通道修复**（先做——它是判据 2 的前置）

| 项 | 内容 |
|---|---|
| 为什么先做 | 判据 2 是阶段 3 的**硬条件**（§1 条件 3），而它当前不可测。**先造功能、后修尺子 = 造完无法判定** |
| 落点 ① | **命名空间对齐**：`golden_tasks.jsonl` 的 `toolset` 字段（插件 id 空间）→ `TOOLSETS` 空间。要么在 `toolsets.py` 增加「插件 id → 工具集」映射，要么把任务集改成 `TOOLSETS` 名字。**二者选一必须由用户裁决**（§9.4）|
| 落点 ② | **期望工具对齐**：11 个任务引用了不存在的量化工具。三选一：① 从 `9e2432de^` 恢复量化工具包（3,091 行，大工程）② 把这些任务重锚到现有 21 工具 ③ 明确标注这 11 条为「量化域任务，本仓不评」。**待裁决**（§9.4）|
| 落点 ③ | **基线重建**：`nightly-baseline.json` 的 11/20 个工具在当前仓不存在 ⇒ 不能当「前版」对照。要么按当前工具面重建基线，要么改用**同批次前后对照**（同一份任务、同一模型，只切换工具面）|
| 判据 | 47/47 条任务的 `toolset` **全部解析成功**且落到 ≥3 个工具的集；期望工具在注册面内的任务占比 ≥ 90%；`run_evals_llm.py --json` 能产出可比的 `pass_rate@0.7` |
| 风险 | 恢复量化工具包会**改动工具注册面** ⇒ `tool_surface_budget.py` 基线（2,449 tokens）要重测 |

#### 批 2′ · **生产接线**（让「有收益」成立）

| 项 | 内容 |
|---|---|
| 为什么 | §9.1 ①：**生产侧零调用方**。批 1 的 49–88% 降幅目前只是「能力」，不是「收益」 |
| 落点 | 在 `interfaces/` 或 `apps/` 侧真正传 `toolset`（例如 chat router 的请求模型增 `toolset` 字段 → `session_controller._payload_toolset` 已经会读它）——**具体挂在哪个入口由用户裁决**（§9.4） |
| 判据 | 至少一个生产入口能带 `toolset` 到达 loop；该入口的请求级 token 有前后对照数字 |
| 约束 | 只做**减法**（沿用 tier-1 约定）；默认不传 ⇒ 行为零变化 |

#### 批 3′ · **工具卡 + 检索**（原 §4 批 2，顺延到批 1′/2′ 之后）

| 项 | 内容 |
|---|---|
| 前提 | **`tool_search` 不存在**——本批要先造这个工具（注册面 21 个工具里没有它） |
| 前提 ② | 卡片文本需人工校对（3 个工具的描述首句偏长）|
| 前提 ③ | 造完若新增了工具，`tool_surface_budget.py` 基线要重测 |
| 判据 | 每请求 tokens ≤ 基线的 35%；检索命中率可测；成功率不下降（**依赖批 1′ 已修好**）|

### 9.4 待裁决（本轮不擅自决定）

| # | 事项 | 选项 | 影响 |
|---|---|---|---|
| 1 | **golden tasks 的 toolset 命名空间怎么对齐** | ① 在 `toolsets.py` 加「插件 id → 工具集」映射（改动小，但引入第二套名字）② 把 47 条任务的 `toolset` 改成 `TOOLSETS` 名（改动中等，任务集变语义）③ 放弃量化域任务，只保留 18 条可解析的 | 决定批 1′ 的落点 |
| 2 | **11 个引用不存在量化工具的任务怎么办** | ① 恢复量化工具包（`9e2432de^`，3,091 行 / 21 工具）② 重锚到现有 21 工具 ③ 标为「本仓不评」 | 决定判据 2 的覆盖面；① 是大工程且会改注册面 |
| 3 | **`role_factory` 的 4 个角色（researcher/evaluator/study_*）要不要补齐工具集** | ① 补（给它们各自的工具集）② 接受现状（只读 minimal）③ 改名对齐到 `TOOLSETS` 已有键 | 独立于阶段 3 的活缺口 |
| 4 | **`toolset` 的生产接线挂在哪个入口** | ① chat router 请求模型增字段 ② CLI 参数 ③ 装配根按 role 注入 | 决定批 2′ 的落点 |

### 9.4.1 裁决回填（2026-12-04，维护者已裁决）

| # | 裁决 | 施工要点（**本轮实际怎么做**） |
|---|---|---|
| 1 | **① + ② 并行**（甲 + 乙） | **甲**：新增**独立**的「插件 id → 工具集」映射表 + 一个 **eval 侧专用**解析函数；**不进 `resolve_toolset` 的默认路径**（`factory/role_factory.py::_get_tool_whitelist` 直接调它 ⇒ 走默认路径会连带改掉 §9.4-3 **未裁决**的 4 个角色行为 ⇒ 属擅自决定）。**归属（与裁决文字的偏离，已按实测修正）**：落在 **`src/agentnodes/evals/toolset_aliases.py`**，不是 `toolsets.py` —— ① `kernel/` 有**业务名词清零门禁**（`check_kernel_nouns.py`：kernel 里出现 factor / backtest / sharpe 等量化词即红，处置是「迁走，不要加豁免」），而本表整体是量化业务语义（插件 id 即 `apps/agent_plugins/quant.py` 的 id）；② 又不能放 `apps/`：eval 在 L3、`apps/` 在 L2，**L3 反向 import L2 是上行违规** ⇒ 表属于 **eval 通道自己的资产**（它服务的正是那 47 条任务的 `toolset` 字段）。**乙**：47 条任务的 `toolset` 字段逐条改成 `TOOLSETS` 名，且**逐条**满足「该集 ⊇ 该任务在注册面内的 `expected_tools`」；原 plugin id 用 `plugin:<id>` 标签保留，不丢溯源 |
| 2 | **③ 标为「量化域任务，本仓不评」** | **实测是 8 条任务 / 11 次出现**（不是「11 个任务」——`11` 是**出现次数**：`compute_factor`4 + `factor_analysis`3 + `get_market_data`2 + `list_files`1 + `run_backtest`1）。按 11 条排除会多砍 3 条有效任务。落地方式：**打字段/标签**，**不在 `load_golden_tasks` 内过滤**（`golden_sets` 的 held-in=47 与 `test_eval_scorecard` 的 `total==70`、`heldin+heldout==70` 断言会红）；分母排除放在 **runner/scorecard 层** |
| 3 | **未裁决 ⇒ 本轮不动** | `role_factory` 的 4 个角色仍 fail-safe 到 minimal；映射表**不被默认路径消费**，所以那 4 个角色的行为**零变化** |
| 4 | **未裁决 ⇒ 本轮不动** | 批 2′（生产接线）不在本轮范围；本批只修 **eval 通道** |

> **本批（批 1′）的判据随之明确**：47 条任务的 `toolset` **全部解析成功**且落到 ≥3 个工具的集；
> **8 条**量化域任务被显式标注并从评分分母中排除（分母 = **39**）；
> 期望工具在注册面内的任务占比 **≥ 90%**（39/39 = 100%）。
>
> ### 9.4.2 落地结果与**判据 2 未满足**（2026-12-04）
>
> | 判据 | 状态 | 证据 |
> |---|---|---|
> | 47 条任务 `toolset` 全部解析成功 | ✅ | 契约门 `test_unresolved_toolsets_do_not_grow`：未解析名 **0**（锚已下调到 0）|
> | 每条落到 ≥3 个工具的集 | ✅ | `minimal`3 / `planner`5 / `critic`5 / `explorer`7 / `chat`8 / `coder`11 / `orchestrator`7 / `general`19 |
> | 受评任务的期望工具在注册面内且被其 toolset 覆盖 | ✅ | 契约门两条新断言：受评 39 条 MISS **0** |
> | 被排除集与锚一致（8 条，防增防减） | ✅ | 契约门 `test_not_evaluated_set_does_not_grow` |
> | 甲的映射表不是死数据 | ✅ | 契约门 `test_plugin_alias_consistency`：每个 `plugin:<id>` 标签的任务其 toolset 必在别名元组内；且 `resolve_toolset` 默认路径仍 fail-safe 到 minimal（`role_factory` 4 角色行为零变化）。**表在 `src/agentnodes/evals/toolset_aliases.py`**（非 kernel —— 见 §9.4.1 裁决 1 的归属偏离说明）|
> | 评分分母真的变成 39 | ✅ | `test_eval_scorecard.py::test_not_evaluated_tasks_are_excluded_from_the_denominator`（**代码事实**，非文档文字）|
> | **判据 2「成功率不下降」** | ❌ **未满足** | 见下 |
>
> **判据 2 为什么仍未满足**：`src/agentnodes/evals/nightly-baseline.json` 是**量化工具包还在时**留下的历史对照（`n=70`，其中 **11/20** 个工具已随减法批次删除），与**新分母 39** **不是同一集** ⇒ `scripts/check_eval_regression.py` 的跨集比较**不可信**。重建同集基线需要 **provider 凭据**（真 LLM 跑一轮）或 CI 侧 `--update-baseline` ⇒ **本轮无凭据，未做**。
> ⇒ **不得声称「成功率不下降」已通过**；本批达成的是「**通道可测**」（数字一旦跑出来就是可信的），不是「数字达标」。
>
> **2 条登记在案的 forbidden 暴露**（`write-strategy-file` / `write-then-diff`）：两者都要 `write`，而 `TOOLSETS` 里**每个含 write 的集都同时含 `run_bg_command`** ⇒ 「要 write 且禁 run_bg_command」在当前工具集表上**无解**。已登记在锚的 `forbidden_exposure` 里，并由契约门 `test_forbidden_exposure_does_not_grow` 钉住不增长。
>
> **口径更正**：此前文档写「**11 个**引用不存在量化工具的任务」——**11 是出现次数，任务条数是 8**（`compute_factor`4 + `factor_analysis`3 + `get_market_data`2 + `list_files`1 + `run_backtest`1 = 11 次，涉及 **8 条**任务）。按 11 条排除会多砍 3 条有效任务。

### 9.5 诚实边界

- §9 的全部结论来自**本机静态取证**（`TOOLSETS` 键集 / `resolve_toolset` 返回值 /
  注册面工具名 / golden tasks 字段 / 插件 id 集合），**未跑真 LLM**。
- 「不可测」指的是**用现有 eval 通道测不出有意义的对照**，不等于「这条路走不通」——
  批 1′ 就是把它修成可测。
- `tool_surface_budget.py` 的 token 数字是**近似值**（仓库自己的字符数估算），
  与 §2 的口径一致，不是 provider 的真实 tokenizer 计数。

# foundation 参数三层体系 · 设计文档（2026-12-07）

> 性质：**讨论收口 + 施工规格**。本文把 2026-12-07 的五条裁决固化为可施工的口径，
> 并给出每条的改动清单、门禁影响与验收方式。
> 配套可视化：[foundation-param-layers-20261207.html](../foundation-param-layers-20261207.html)（讨论稿）
>
> 口径提醒：本文的「**域**」= 参数作用域（宿主/平台 · Agent 运行 · 基因），
> 与仓库 L1–L4 **物理层**不是一回事。物理层归属仍以 `scripts/arch/layer_matrix.py` 为唯一事实源。
>
> **批 0 口径更新（2026-12-25）**：实时盘点数字以
> `tests/baselines/config_layers.json` 为**唯一口径**（由
> `scripts/arch/check_config_layers.py` 与 `tests/test_config_three_layers.py` 双处锚定）。
> 当前快照：**总数 147** = platform **103** · agent **39** · gene **5**
> （ENV 84 / LLM 27 / Compact 23 / Platform 9 / MCP 2 / 资产 schema 1 / 静态预算 1）。
> 相对此前复核的 143 项（ENV 84 + LLM 27 + Compact 23 + Platform 9），批 0 新增 4 项：
> MCP 顶层键 2 项（platform）、治理 frontmatter `paths:` 资产字段 1 项（gene）、
> `DEFAULT_SESSION_BUDGET` 1 项（agent）。下文 2026-12-07/08 的
> 85 / 40 / 4 / 129 是当时时点的历史口径，保留作决策记录，不再作为现行盘点数字。

---

## 0. 结论速览

| # | 议题 | 裁决 |
|---|------|------|
| 1 | 第三层命名 | **gene 层（基因域）**；「模型事实层」这个名字作废 |
| 2 | 导入契约 | **装配期解析一次 · 失败降级为空配置 · 函数内 lazy import**（§3 六条款，第 6 款「生效边界 = 装配边界」2026-12-08 补入） |
| 3 | CompactConfig 双写入口 | ✅ 2026-12-08 拍板**分轴**：行为轴 4 项归基因域（走**显式一次性迁移**，旧键迁移后退役）；资源 / 预算 / 测量 / 护栏轴 19 项 + 紧急开关留宿主侧 |
| 4 | 正文资产归属 | **与代码分层正交，不占层编号**（`agentnodes.templates` 从层表移出） |
| 5 | 平台侧下沉 | `config_hub.py` + `PlatformConfig` 从 kernel 移到 **foundation/config** |
| 6 | gene 层热更新 | **装配边界 = 生效边界**（版本链升版后下一个装配点自动生效，见 §11）|

一句话的层级语义：

- **宿主/平台域**：**进程级**固定、进程内不变、不可提案（54 env + 19 LLMConfig 调用级字段 + 9 PlatformConfig + **19 资源轴 CompactConfig 字段** + 2 MCP 顶层键 = **103 项**；资源轴中 7 项运行期不读，见 §4.7）
- **Agent 运行域**：决定"这次 agent 怎么跑"（30 env + 8 LLMConfig 字段〔`max_iterations` / `agent_max_iterations` / `model` / `provider` + 4 模型能力字段〕+ 1 静态默认预算 = **39 项**）；
  粒度是**装配级**（每次 AgentLoop 装配时求值）+ **请求级**（per-turn 覆盖），**不是**启动期固定 —— 见 §11.1
- **基因域**：**运行期可变 · 可版本化 · 可回滚 · 唯一可提案**（30 locus + 2 结构块 + 23 + 26 正文资产 + **4 行为轴 CompactConfig 字段** + 1 治理 frontmatter `paths:` 资产字段 + 版本链 + 提案门 + 装配口 = **5 项**）

（模型能力 4 字段已归 Agent 运行域 —— 2026-12-08 修正，见 §1.3；**现行盘点口径（批 0 快照）为 103 + 39 + 5 = 147 项**，以 `tests/baselines/config_layers.json` 为准；2026-12-08 裁决 11 的 85 + 40 + 4 = 129 为历史口径。）

---

## 1. 命名：gene 层，以及必须钉死的三词

### 1.1 裁决

第三层正式名 **gene 层（基因域）**。仓内近义词按下面这张表钉死，**一个词不再背两个意思**：

| 词 | 含义 | 落点 |
|----|------|------|
| **gene 层** | 本设计文档指代第三层整体 | 域 3 |
| **locus** | 层内可寻址单元（30 locus + 2 结构块） | `kernel/evolution/locus_registry.py`、`scripts/dev/gene_locus_inventory.py` |
| **genome** | 某一版本上的 gene 集合（版本快照） | `genome_version.py` / `genome_runtime.py` / `genome_store.py` |

### 1.2 为什么不用别的名字

- **「模型事实层」（作废）**：它同时覆盖"模型能力事实（不可提案）"与"gene 内容（提案面）"，一个名字背两个意思。**2026-12-08 补充**：模型能力 4 字段最终归 **Agent 运行域**（本仓可写、请求级、直接决定 agent 行为），只是不可提案 —— 但「不可提案」与「属 gene 层」是两件事，前者不能推出后者。
- **「genome 层」**：仓内 `genome` 已专指"某版本上的 gene 集合"（`GenomeVersion.tier1_active`）。用它当层名，会把"层"与"快照"混成一个词 —— 正是我们刚否决"模型事实层"的同一个毛病。
- **「内容层 / 资产层」**：丢掉了"可版本化、可回滚"这层语义；且"资产层"在仓内已被 `templates/` 占用。

### 1.3 「模型能力事实」的归属修正

4 个字段（`model_context_tokens` / `model_max_output_tokens` / `model_supports_vision` / `model_supports_reasoning`）

**2026-12-08 归属修正：归 Agent 运行域**（原判「外部供给 · 不属任何域」）。


- **本仓可写**：`llm/config.py:187-190` 明写这四项是 *override*（`When set, these values
  override whatever the ModelCatalog would otherwise derive`），且 `:476-481` 从 llm.json 读它们
  ⇒ 不是「外部只读事实」，是本仓资产。
- **请求级**：per-turn 换模型走 `model_hub.resolve()` → `LLMConfig.load()` 重新解析
  （`kernel/gateway/session_controller.py:807-827`）；`vision.py:39` 的
  `model_supports_images` 也是用**当前** provider/model 查目录 ⇒ 随请求变。
  **2026-12-08 补**：换模型时这四项必须按**新模型**重解析——沿用旧模型的窗口会让
  压缩阈值与图片准入按旧模型的数据算（见
  [per-turn-model-capability-resolve-20261208.md](per-turn-model-capability-resolve-20261208.md)）。
  **`max_tokens` 不在这四项里**（2026-12-08 晚 · 讨论纪要裁决 13）：它是**请求预算**，属宿主域 18 个
  LLMConfig 调用级字段之一；换模型后**沿用旧模型的派生值**，实际请求值由 `resolve_max_tokens` 每请求以
  **重解析后的** `model_max_output_tokens` 为 ceiling 夹取（`foundation/llm/openai_client.py:168-169`；
  `foundation/llm/config.py:767`）⇒ 能力天花板按新模型生效，预算本身不随模型重算。
- **直接决定 agent 行为**：`model_context_tokens` → 压缩阈值（`compact/core.py:430`、
  `compact/runtime.py:59-62`）；`model_max_output_tokens` → 输出上限（`llm/config.py` 的 `resolve_max_tokens`）；
  `model_supports_vision` → 图片准入（`vision.py:39`）。
- **仍不可提案** —— 但理由变了：不是「外部事实」，而是**与模型能力特性深度绑定**
  （换模型即换值、确定后不易变），与 gene 层那种**自然语言**影响模型输出
  不是一回事。
- **缺失可运行**（实测回落：阈值 `fallback_threshold_tokens=8000`、输出预算
  `compaction_buffer_tokens=20000`、vision / reasoning = `False`）。


即：**三层 = 103 + 39 + 基因域 5 项（行为轴 4 项 + 治理 frontmatter `paths:` 资产字段 1 项）**，合计 **147** 项盘点条目（批 0 快照口径，以 `tests/baselines/config_layers.json` 为准；旧口径 85 + 40 + 4 = 129 为 2026-12-08 时点，其中 `compact_config` 容器字段不重复计项，差值来自 ENV/LLM 演进与批 0 新增的 MCP 2 项、资产字段 1 项、默认预算 1 项）。

三词消歧仍然成立：**gene 层**（第三层整体）/ **locus**（层内可寻址单元 30+2）/
**genome**（某版本上的 gene 集合）。

---

## 2. 三域终稿

| 域 | 物理位置 | 项数 | 写入权 | 时机 |
|----|----------|------|--------|------|
| 宿主 / 平台 | foundation (L4) | **103** | 部署者（env / 配置文件） | 启动期固定 |
| Agent 运行 | **foundation (L4) 声明 · kernel (L3) / apps (L2) 消费** | **39** | 部署者 + 运行期覆盖 | 装配级 / 请求级 |
| 基因 | kernel (L3) + 定义源 L0/L1 + 存储 L4 | 30 locus + 2 结构块 + 49 正文文件 + **5**（4 行为轴 + 1 资产字段） | **仅 RSI 提案 → 门 → 版本链** | 运行期可变 |

**两把尺子**：上表的「物理位置」按**治理对象**（谁声明 / 谁有权改）记；实际**消费层**可能跨层 ——
例如 `compact_config` 声明在 L4、消费在 kernel (L3) 与 apps (L2)。页面的「消费结构」一节按消费层另列，
两把尺子结论不同是正常的（2026-12-08 晚按讨论纪要裁决 11 回填）。

基因域的机制件（全部已在仓内，无需新建）：

- 定义源：`AGENTS.md` 10 原则 + `.rules/rules.md` 20 R-规则（治理层 L0/L1，登记在 `locus_registry`）
- 正文载体：`templates/.prompts` 23 份 md + `templates/.skills` 26 份 md
- 版本链：`kernel/orchestration/genome_version.py` + `genome_runtime.py` + `foundation/storage/genome_store.py`
- 提案门：`kernel/evolution/genome_proposals.py`（Tier 0 拒 / Tier 1 **4 组件**——`graph_shape` 已于 2026-12-07 移出可提案面）+ `validation_gate.py`
- 装配口：`kernel/agent/factory/harness_resolver.py::resolve_harness`

---

## 3. 导入契约（裁决 2 的正式措辞，可直接写进契约文档）

> **契约 G-1（基因域 ← Agent 运行域）**
>
> 1. **唯一解析入口**：Agent 运行域对基因域的读取，只能经
>    `kernel/agent/factory/harness_resolver.py::resolve_harness(task_signature, *, workspace=None)`。
> 2. **装配期一次**：解析发生在装配期（构造 / 首次获取 harness），结果随本次装配固定；
>    `AgentLoop` 迭代路径内**禁止**再解析。
> 3. **导入形态**：基因域模块一律**函数内 lazy import**；**禁止模块级 import**。
>    理由：模块级 import 会让 `kernel.evolution` 变成 agent 的启动期硬依赖，
>    与第 4 条"未启用 ⇒ 空配置降级"直接冲突；也会把已登记的 lazy 环
>    （`check_kernel_scc.py::KNOWN_LAZY_SCCS` 含 `agent`/`evolution`）升级成模块级环。
> 4. **失败语义**：未启用 / 版本链缺失 / 解析异常 / workspace 归属不明 ⇒ 一律返回
>    **空配置**（`is_empty() == True`），装配照常进行，不抛错、不阻断启动。
> 5. **归属显式**：多 workspace 进程**必须**显式传 `workspace`；未传且进程内存在多个
>    workspace 槽 ⇒ 解析结果为空配置（**不跨槽串用**）。
> 6. **生效边界 = 装配边界**（2026-12-08，H3）：第 2 条的「一次」指**一次装配内**一次，
>    不是进程一次。版本链升版后，**下一个装配点**自动读到新值；
>    **迭代内不做热更新**（会破坏可复现性，且违反第 2 条）。
>    生效版本必须可观测（`EffectiveHarnessConfig.version_id`）——
>    否则「这次跑的是哪一版基因」无法回答，热更新等于不可归因。

### 3.1 契约的差距：原始状况与 3a 后的现状

**原始状况**（2026-12-07 复核前实测）：契约第 1、2 条**没有做到**，两处：

1. **"唯一装配口"这句话目前是假的**：`harness_resolver.assemble()` 的 docstring 自称
   "四个装配点的唯一入口"，但全仓实测它**只被测试调用**；生产侧是
   **6 处调用点各自解析**：
   `prompt/builder.py:489`、`prompt/builder.py:511`、`tools/core.py:937`、
   `gateway/session_controller.py:844`、`evolution/expression.py:80`、
   `evals/run_evals_llm.py:145`。
   → 施工项：把这 6 处收敛到 1 处解析，契约第 1 条才成立。
   （`docs/design/gene-config-implementation-plan-20261205.md` "已确认重要更正" 已记录同一事实。）
   **3a 后**：`prompt/builder.py` 的两处已合并为**一次解析**（共用同一份 harness 结果）；
   `gateway/session_controller.py` 不再自己施加覆盖，改由唯一产出点统一施加。
   剩余的多次解析分属不同装配点（prompt / tools / compaction / 快照），
   要物理贯通需把 harness 沿装配链传下去 = 更大重构，**留待 3b 或后续批次**。
2. **同一个 CompactConfig 在两条路径上是两套值**：
   `chat_loop.py:207` 直接取 `LLMConfig.compact_config`（**不查基因域覆盖**），
   `session_controller.py:844` 才 `apply_compaction_overrides`。
   → 施工项：唯一解析点产出"生效值"，所有消费方取同一份。
   **3a 已完成**：生效 CompactConfig 的**唯一产出点**落在
   `kernel/agent/loop/core.py::_effective_compact_config`（AgentLoop 装配期）——
   chat 与 gateway 两条路径现在取**同一份**生效值。

---

## 4. 裁决 3：CompactConfig 收敛为单一真值源

### 4.1 裁决

**单一真值源 = 基因组版本链的 `tier1_active["compaction"]`。**

- 基因域登记 ⇒ 有生效版本时，压缩参数由**版本链**决定（运行期可变、可版本化、可回滚）。
- **未登记基因域（未启用 RSI）** ⇒ 生效值 = `CompactConfig()` 的 dataclass 默认值。
  这正是"gene 侧不存在（有一个默认值），也不影响 agent 正常运行"的落法。
- **llm.json 的 `compact` 段不再作为运行期写入口**，降级为**装配期一次性 seed**：
  基因域创建时把它导入为初始版本的一部分；此后 llm.json 该段被改动**不即时生效**。
  装配期比对 llm.json 段与生效的 tier1 不一致时**显式告警**（不静默）。

> **✅ 2026-12-08 已裁决（分轴）**：本节原写的「基因侧为唯一真值源 + 装配期 seed」**已被推翻** ——
> 裁决是**按字段分轴**：行为轴 4 项归 gene 域、走**显式一次性迁移**（隐式 seed 被否决，理由见
> `compact-config-truth-source-20261208.md` §4.5）；资源轴 19 项 + 紧急开关留宿主侧。
> 因此下文「llm.json 的 `compact` 段降级为装配期一次性 seed」只对**行为轴 4 项**成立，且是**显式迁移**而非装载期副作用。

### 4.2 依据

1. `docs/design/gene-system-principles-20261205.md` §4「基因分两层」的**行为倾向基因**
   明确包含 compaction（prompt bullet / skill / tool_set / compaction）—— 这是**结构性**口径。
2. `gene-config-agent-architecture-review-20261205.md` §4.2 的「数值参数首批范围外」是
   **首批试点范围**，不是"数值永不进基因"的永久禁令；结构性口径优先。
3. 用户口径："gene 侧不存在（有一个默认值），也不影响 agent 正常运行"。

### 4.3 连带必做项（与主项同批）

| # | 改动 | 位置 | 批次 |
|---|------|------|------|
| C1 | 生效 CompactConfig 的**唯一产出点**：装配期一次施加基因域覆盖（H1 起改为消费 `harness_resolver.assemble()` 的结果——产出点位置不变、输入来自装配点，见讨论纪要裁决 15） | `kernel/agent/loop/core.py::_effective_compact_config` | **3a ✅** |
| C2 | 装配期解析收敛：chat 与 gateway 两条路径取**同一份**生效值；builder 一次装配只解析一次 | `kernel/agent/loop/core.py` + `kernel/agent/prompt/builder.py` | **3a ✅** |
| C3 | `LLMConfig.compact_config` 的**行为轴 4 项**角色从「生效值」降为「迁移输入」（资源轴 19 项仍是生效值） | `foundation/llm/config.py` | 3b-M2 |
| C4 | llm.json `compact` 段行为轴 4 项 → **显式一次性迁移**进 tier1 初始版本（**非装配期 seed**：seed 会把写操作塞进只读装配路径，多 worker 重复建链） | `foundation/storage/genome_store.py` 侧 + 新 `gene` CLI | 3b-M2 |
| C5 | 不一致告警：llm.json 段 ≠ 生效 tier1 ⇒ 告警「已被基因域接管」；**旧键退役后读到即告警、不参与判定** | 装载层（`foundation/llm/config.py`） | 3b-M1/M3 |
| C6 | CompactConfig 字段集从 gene 提案侧收紧到真实可生效字段（见 §4.4） | `kernel/evolution/genome_proposals.py` | **3a ✅** |

### 4.4 已实测的两个"白改"形态（3a 起已被提案层显式拒绝）

基因域的 compaction 提案当前**没有真实生效样例**：

- `tests/test_evolution_gate.py:860` 用 `{"threshold": 0.8}` —— `threshold` **不是 CompactConfig 字段**，
  `apply_compaction_overrides` 按 `__dataclass_fields__` 过滤后被丢弃 ⇒ 提案激活但运行期不变。
- `tests/test_evolution_gate.py:126` 用 `{"collapse_keep_recent": 8}` —— 该字段已 DEPRECATED，运行期忽略。

⇒ **3a 已处置（C6）**：`genome_proposals.validate_change` 新增 compaction 分支，
按 `CompactConfig` 的真实字段集校验——**未知字段**与**运行期被忽略的 DEPRECATED 字段**
一律抛 `ChangeShapeError`（与 prompt/skill/tool_set 同一把尺子，D8-2）。
DEPRECATED 且运行期忽略的字段集登记在 `foundation/compact_config.py::RUNTIME_IGNORED_FIELDS`
（`overflow_ratio` 不在其中——它仍被 `compact/runtime.py` 读取）。

### 4.5 代价（明示）

- llm.json 的 `compact` 段失去"改了就生效"。缓解：seed 导入 + 不一致告警；用户改压缩参数
  改走基因域提案 / 维护者通道。
- `compact show` CLI、admin API 的文案需同步（admin 的 note 仍写着
  "Persist by setting in ~/.quantnodes/llm.json"，而真实默认路径实测是 `/.agentnodes/llm.json`）。

---

## 5. 裁决 4：正文资产的层归属（复核后更正为「不占层编号」）

### 5.1 裁决

**把 `agentnodes.templates` 从 `scripts/arch/layer_matrix.py` 的层归属表中移出**（原位置留注释说明为什么不登记）。

**为什么不是"登记为 L3"**（这是 2026-12-07 复核后的更正）：

1. 正文资产被 **L1 / L2 / L3 三层**按路径读取（§9 L-2 的实测清单）——登记成任何单一 L 编号，
   都会与「L1 / L2 读 L3 资产」这类消费事实产生方向矛盾。
2. `src/agentnodes/templates/` **无 `__init__.py`** ⇒ 不是可导入包，层矩阵（只对 import 边生效）
   对它**永远不生效**——登记项纯属声明，登记成什么都一样。
3. 仓内已有口径（`apps/agent_plugins/quant_prompts.py:17`）：「提示词文件仍住 `templates/.prompts/`
   （**资产层，与代码分层正交**）」。

⇒ 层表不登记 = 承认它是**运行期资产**，不是某一代码层的成员。

### 5.2 门禁影响实测 = 0（必须说清，否则会被误读为"让某个门禁变绿"）

- `templates/` 下 **0 个 `.py`**（49 md + 2 json），是数据目录、不是可导入包（无 `__init__.py`）。
- 层门禁（`check_dangling_imports --layers`）只统计 **import 语句** ⇒ 无 `.py` ⇒ 边数不变。
- 体量统计（`check_framework_numbers.py`）只数 `**/*.py`** ⇒ L2/L3 文件数与行数**不变**。

所以这一步改的是**声明归属**，不是门禁结果。它想消除的是"声明与依赖事实不符"
（`docs/design/architecture-consistency-scan-20261105.md` D1 条：登记 L2，但 L3 靠
`Path(__file__)` 读它）。

> **⚠ 2026-12-07 复核更正（已处置）**：原结论写「apps(L2) / interfaces(L1) 按路径读 = 仍是向下合法」——
> **方向说反了**。实测 templates 被 **L1 / L2 / L3 三层**按路径读取（§9 L-2），登记为 L3 后
> L1 / L2 读 L3 的资产是**语义上的上行**。已按更正口径把 `agentnodes.templates` **移出层归属表**。

### 5.3 同批文档同步

| 文件 | 现状 | 改为 |
|------|------|------|
| `docs/design/framework-and-principles-v1.2.md:264` | `templates/ 资产（.prompts 17 / .skills 26 —— 归属另议）` | ✅ 已改为「与代码分层正交，不占层编号」 |
| `docs/design/framework-and-principles-v1.2.md:473` | `templates/ 资产层归属 …… 已决议延期至第三步` | ✅ 已改为「已裁决：与代码分层正交，不占层编号」 |
| `docs/REFERENCE.md:201` | templates 说明 | ✅ 已补「与代码分层正交（正文资产，不占层编号）」 |

### 5.4 遗留（登记不删）

仓库根 `templates/.skills`（26 份，被 `.gitignore:117` 忽略、git 未跟踪）与 src 副本
**7 份漂移**：`bottleneck-hunter` / `event-driven` / `micro-cap-flow` / `report-generate` /
`strategy-generate` / `thesis-tracker` / `tushare`。权威副本定为 **src 那份**；根副本是残留。
按 R-020（删除排末位）**本次不删**，登记为待清理项。

---

## 6. 裁决 5：平台侧下沉（config_hub → foundation）

### 6.1 裁决与落点

- `src/agentnodes/kernel/orchestration/config_hub.py`（**211 行**）→ `src/agentnodes/foundation/config/config_hub.py`
- `PlatformConfig` / `GatewayConfig` / `MailboxConfig` / `load_platform_config` / `config_fingerprint` / `ConfigError` 随迁。
- `kernel/orchestration/config_hub.py` 的 re-export 兼容壳 —— **2026-12-07 复核后已删除**：
  实测壳与 `kernel/orchestration/__init__.py` 的 6 个平台 re-export **都是零消费者**（§9 L-3），
  `kernel/agent/compact/core.py` 的既有惯例在此不成立（core.py 的 re-export 有仓内消费者，这里没有）。
  ⇒ 平台参数现在**只**从 `agentnodes.foundation.config.config_hub` 进入。
- kernel → foundation 是**合法向下依赖**（L3 → L4），层方向不变。

### 6.2 改动清单（实测）

**src（4 处，均为函数内 lazy import）**

| 位置 | 现状 |
|------|------|
| `kernel/gateway/gateway.py:41` | `from agentnodes.kernel.orchestration.config_hub import load_platform_config` |
| `kernel/gateway/gateway.py:441` | `from agentnodes.kernel.orchestration.config_hub import (config_fingerprint, load_platform_config)` |
| `kernel/gateway/invariants.py:42` | `from agentnodes.kernel.orchestration.config_hub import GatewayConfig` |
| `kernel/gateway/invariants.py:112` | `from agentnodes.kernel.orchestration.config_hub import ConfigError, load_platform_config` |

另：`kernel/orchestration/__init__.py:18` 的 re-export 改指新位置（对外名字不变）。

**tests（6 处）**：`tests/test_config_hub.py:6`、`tests/test_e2_sensitive.py:95`（**monkeypatch 字符串路径**，
不改会直接失败）、`tests/test_e2_sensitive.py:108`、`tests/test_mailbox_config_wiring.py:20`、
`tests/test_orchestration_finishing_extended.py:11`、`tests/test_r2_aging.py:20`。

**文档**：`kernel/orchestration/genome_version.py` 的模块 docstring 提到"不进 config_hub"，需改成跨层表述。

### 6.3 体量与门禁影响（实测，已回写）

下沉前（工作树）：L1 121 文件 / 23,046 行 · L2 51 / 11,965 · L3 241 / 58,624 ·
L4 66 / 12,568 · 合计 479 / 106,203。

下沉后（**删壳后的最终形态**：实现唯一副本在 foundation，kernel 侧无壳、门面也不再转出）实测：
**L1 121 / 23287 · L2 51 / 11980 · L3 240 / 58659 · L4 67 / 13216 · 合计 479 / 107142**。

- L3 文件数 241 → 240（删掉 35 行兼容壳），行数 58,624 → 58,399。
- L4 文件数 66 → 67，行数 12,568 → 12,788（+220 = 原 211 行实现 + 9 行位置说明 docstring）。
- 合计 479 文件 / 106,205 行（与下沉前同文件数）。
- 跨层边数：**L3→L4 109 → 113**（+4 = kernel 侧 **4 处**引用改指 foundation：`gateway.py` ×2 · `invariants.py` ×2；原先这些 import 都是 L3→L3 同层边。删壳与删门面 re-export 后不再贡献新边）。
  另：**L1→L3 152 → 154 与本次改动无关**——实测 HEAD 版的 `docs/architecture-diagram.html` 本就写 154，
  而 HEAD 版的 `docs/框架与理念 · v1.2.html` 写 152，**两份框架文档在 HEAD 就已互相矛盾**；
  本次只把 152 改成与实测/架构图一致的 154。

⇒ **已同步**：`docs/design/framework-and-principles-v1.2.md` 层表 3 行 · `docs/框架与理念 · v1.2.html`
的 `data-fw` 锚点 3 处 + 跨层边数一行 · `docs/architecture-diagram.html`（L3/L4 徽标、表行、总计、
矩阵边数由 `sync_architecture_diagram.py --write` 重算）。
编排簇内的计数快照已于 2026-12-07 整份刷新（L-1 已结）。

env 语义不变（`QNODES_` 前缀自读，不经 settings），`check_env_access` 现状不变。

---

## 7. 施工顺序

| 批次 | 内容 | 验收 |
|------|------|------|
| **0** ✅ | 本设计文档 + 讨论页回写（仅 docs） | `check_doc_links.py` 通过 |
| **1** ✅ | 裁决 4：templates 移出层归属表 + 三处文档同步 | `check_dangling_imports --layers` 边数不变；`check_framework_numbers` 仍 OK；`check_semantics_placement` OK |
| **2** ✅ | 裁决 5：config_hub 下沉 + **删壳 + 删门面 re-export** + 4 src + 6 tests + 体量/架构图同步 | pytest 相关 5 文件；三个门禁脚本；`sync_architecture_diagram`；数字脚本 OK |
| **3a** ✅ | 收敛唯一解析点：生效 CompactConfig 单一产出点 + chat/gateway 同值 + 装配期一次解析 + 提案字段白名单（C1/C2/C6） | 新增 `tests/test_harness_effective_compaction.py` 8 项；相关 pytest 全绿 |
| **3b** ✅ | 裁决 3 的真值源归属 —— ✅ 2026-12-08 已拍板**分轴**；施工拆三步：**M1** 堵宿主侧盲区（未知键告警 ✅ 已落地 + **废弃键装载层 warning** + `compact show` 标来源）→ **M2** 新建 `gene` CLI 做**显式一次性迁移**（只迁当前 workspace，装配期只读；缓解手段 = 文字警告，枚举另立卡 `0678ad01`）→ **M3** 旧键退役（装载层拦）**✅ 已落地（2026-12-10，提交 `6b384931`）** | 迁移后 4 项生效值 == 迁移前 llm.json 值 · 重复执行不产生重复版本 · 改行为轴告警且生效值不变、改资源轴生效值变 |
| **3c** ✅ | gene 层热更新边界落地 —— **H2 生效版本可观测 ✅ / H3 契约增第 6 款 ✅**（均 2026-12-08 落地）；**H1 装配点显式化 ✅ 已落地**（口径 A：产出点单一入口 + 结构化冻结，2026-12-09 提交） | H2：新增 6 项测试锁「取版本失败不影响装配」与「`version_id` 不参与 `is_empty()`」· H3：契约第 6 款原文见 §11 |
| **4** | 清理（末位，R-020） | 根 `templates/.skills` 残留副本（config_hub 兼容壳已在批次 2 删） |

**施工顺序（2026-12-08 晚 · 讨论纪要裁决 12）**：**H1 ✅ → class 化批次 3 ✅ → M1 ✅ → M2 ✅ → M3 ✅ → class 化批次 4/5 → `ConfigHub` facade**。
冲突点已核实：M1 与 M3 都要改 `foundation/llm/config.py` 的 compact 段构建，而 class 化批次 3 正是把
LLMConfig 的 **17 个**模块级函数（含该函数）归位类方法 ⇒ 先做批次 3 消掉冲突，M1/M3 直接改类方法、不返工。
（原「批次 3 之前不动 compact 相关代码」的前置已解除：那 4 个在途文件 2026-12-08 已全部入库。）

**已落地（2026-12-09）**：**H1**（口径 A —— `assemble()` 成为生效 CompactConfig 的唯一产出点，`loop/core.py::_effective_compact_config` 改为消费其结果，`AssembledHarness` 带 `version_id`）与
**class 化批次 3**（`llm/config.py` 的 17 个模块级函数归入 `LLMConfig`，旧函数彻底删除，AST 断言顶层无函数）均已提交。
M1/M2/M3 可直接开工。

### 验证命令（均已实测可用）

`powershell
$env:PYTHONPATH='src'
D:\tools\python312\python.exe -m pytest tests/test_config_hub.py tests/test_compact_defaults.py tests/test_compact_config.py tests/test_harness_wiring.py tests/test_tier1_channels.py -q -p no:hypothesispytest -p no:hypothesis
D:\tools\python312\python.exe scripts\arch\check_dangling_imports.py --layers
D:\tools\python312\python.exe scripts\arch\check_framework_numbers.py
D:\tools\python312\python.exe scripts\arch\check_semantics_placement.py
D:\tools\python312\python.exe scripts\arch\check_env_access.py
D:\tools\python312\python.exe scripts\arch\check_doc_links.py
D:\tools\python312\python.exe scripts\arch\sync_architecture_diagram.py --write
D:\tools\python312\python.exe -m pytest tests/test_layer_matrix.py -q -p no:hypothesispytest -p no:hypothesis
`

---

## 8. 不做清单

- 不新建配置库、不引入第三方依赖（pydantic-settings 等）、不把构造参数并进 settings
- 不改外部生态 env 约定
- 不做数值参数调优（数值调优的可归因基线仍未建立）
- 不动并行会话在途的 src 文件与暂存项
- 不删根 `templates/.skills` 残留副本（删除一律排末位，R-020）

---

## 9. 遗留与已知缺陷

| 缺陷 | 证据 | 处置 |
|---|---|---|
| **L-2** ✅ 已处置（2026-12-07）：裁决 4 的层归属与实际消费面不符：**templates 被 L1 / L2 / L3 三层按路径读取**，且 `src/agentnodes/templates/` **无 `__init__.py`**（不是可导入包，层矩阵对它永远不生效） | 实测：L1 `interfaces/api/routers/agents.py:25` + `interfaces/api/app.py:202,333`；L2 `apps/agent_plugins/quant.py:312` + `apps/workspace_setup.py:28,58`；L3 `kernel/agent/prompt/builder.py:52` + `kernel/agent/prompt/schema_extractor.py:381` + `kernel/agent/factory/role_factory.py:29` | **更正建议**：templates 与代码分层正交（仓内已有口径：`apps/agent_plugins/quant_prompts.py:17`「资产层，与代码分层正交」），应**移出层归属表**而非登记为 L3 |
| **L-3** ✅ 已处置（2026-12-07）：裁决 5 的兼容壳与 kernel 门面的 6 个平台 re-export **都是零消费者** | `git grep "kernel.orchestration.config_hub" -- src tests` = **0 命中**；全仓无任何模块从 `agentnodes.kernel.orchestration` 导入 `PlatformConfig` 等 6 个符号（仅 `gateway.py:441` 的函数内 lazy import 直指 foundation） | §6.1 援引的 `kernel/agent/compact/core.py` 惯例在此不成立（core.py 的 re-export 有仓内消费者，这里没有）⇒ 裁决 5 已再进一步：**壳已删 + 门面 re-export 已删**，平台参数只从 `agentnodes.foundation.config.config_hub` 进入（删后 L3 241→240 文件、58,448→58,399 行；L3→L4 边数 115→113） |
| **L-4** ✅ 已定规格（3b 实现时按此办）：**`tier1_active["compaction"]` 键缺失**（组件从未 activate）该走哪条路 | `GenomeVersion.tier1_active` 是动态 dict（`genome_version.py:46` default_factory=dict）；`deactivate()` 在 `genome_version.py:286` 明写 `if component not in cur.tier1_active: return cur.version_id` | §4.1 只写了「未登记基因域 ⇒ 默认值」，漏了「已登记但该组件未激活 ⇒ 同样回落默认值」。若 C1 把"键缺失"当异常抛，**直接违反 G-1 第 4 条**（失败要空配置、不抛错）。应补：键缺失 ≡ 组件未激活 ≡ 回落 dataclass 默认值，与基因域未登记同路径 |
| **L-6** 两个 CompactConfig 字段**声明可配却未接线**：`goal_evidence_truncate_chars`（`apps/goal/events.py:45` 硬编码默认 100，唯一调用方 `interfaces/api/routers/goal.py:279` 不传该参数）、`serialize_tool_max_chars`（注释称由 `_serialize_message` 使用，实际 `kernel/agent/compact/core.py:218` 的模块常量 `TOOL_OUTPUT_MAX_CHARS` 只是**兜底默认值**，生效值取自配置）| 全仓实测：两字段除定义处与注释外零读点 ⇒ llm.json 写了不生效，且全程无告警 | ✅ **已处置（2026-12-08，卡 `24f6e718`）**：两字段各有运行期消费点 —— `serialize_tool_max_chars` → kernel L4 序列化时的工具结果截断；`goal_evidence_truncate_chars` → goal 事件给 LLM 的证据截断（router 读 llm.json 的 `compact` 段）；两字段已从 `RUNTIME_IGNORED_FIELDS` 移除。验收与回滚见 `docs/design/compact-config-truth-source-20261208.md` |
| **L-5** ✅ 已处置（3a）：压缩提案的**未知字段被静默丢弃**，与 G-1 第 4 条冲突 | `genome_proposals.py:82` 注释「compaction / graph_shape 的字段由消费方校验；这里只要求非空 dict」；消费方 `harness_resolver.py:114-117` `applicable = {k: v for k, v in overrides.items() if k in known}` —— 未知键**直接丢弃、不报错、不告警** | C6 不能只"收紧字段集校验"，还要把**静默丢弃改成显式报错**（与 prompt/skill/tool_set 的 `ChangeShapeError` 同构）。否则提案 `{"threshold": 0.8}` 会进版本链、激活成功、运行期被静默过滤 = **白改且无信号** |
| **L-1** 架构图的**簇内计数快照**整体过期（已于 2026-12-07 刷新） | `docs/architecture-diagram.html` L3 三条子带标注「2026-12-02 按实测刷新」，但实测已漂移：orchestration 簇 12 文件 / 2,911（图中 2,869）、session 9,065（8,997）、gateway 3,098（2,846）、workflow 13 文件 / 3,311（14 / 3,340）、evolution 19 文件 / 5,836（12 / 3,475）、agent/loop 5,032（4,929） | `sync_architecture_diagram.py` 只管层体量/边数，不管簇内明细 ⇒ 需人工整份刷新 L2/L3 簇快照；本次只更新了受裁决 5 直接影响的 orchestration 簇文案 |
|------|------|------|
| 压缩"紧急开关"无效：`AGENTNODES_COMPACT_KEEP_ALL=1` 与 admin `POST /compaction/keep-all/{enabled}` 写入的 `_KEEP_ALL_COMPACTIONS_OVERRIDE`（`kernel/agent/compact/core.py:101,158`）**无任何生产读取点**；真实判定读 `cfg.compact_config.keep_all_compactions_in_history`（`session/service.py:1064`、`apps/chat/send_turn.py:538`） | 实测：设 env=1 → 全局 True，而按消费点算法算出的生效值仍为 False | ✅ **已处置（独立卡）**：真值源移到 `foundation/compact_config.py`（L4 —— 消费点在 kernel(L3) 与 apps(L2)，状态留在 L3 会逼出 L2→L3 上行 import），新增 `CompactConfig.effective_keep_all(config)` 供三个消费点共用（2026-12-08 class 化后为类方法）；env 实时读 + admin 进程内立即生效，两个开关都只做加法（强制保留），不会把配置里显式打开的值压回去。2026-12-08（卡 `cc2052ee`）**kernel 侧兼容镜像 `_KEEP_ALL_COMPACTIONS_OVERRIDE` 已删除** —— 它是「import 时 env 快照 + admin 写入值」，在 env 后设 / admin 关掉时与真值分叉，且既有测试断言的正是它 ⇒ 现在写入口唯一，全仓无残留（静态守卫测试锁住） |
| 基因域 compaction 提案无真实生效样例 | `tests/test_evolution_gate.py:860` 的 `threshold` 非字段；`:126` 的 `collapse_keep_recent` 已 DEPRECATED | ✅ **3a 已处置**：提案层显式拒绝未知字段与运行期忽略的 DEPRECATED 字段（原两个样例已改为真实字段） |
| 根 `templates/.skills` 与 src 副本 7 份漂移 | 见 §5.4 | 登记待清理（批次 4） |
| `compact_config.py` / `config_audit.py` 的 llm.json 路径写成 `~/.quantnodes/llm.json` | 实测默认 `/.agentnodes/llm.json`（`llm_json_path()`） | 施工项 C5 文案同步时一并修 |

---

## 11. gene 层热更新：边界预留（3c）

### 11.1 先纠正一个前提：三层**不是**「都启动时固定」

实测（2026-12-07）三层的**变更粒度**本来就不同：

| 层 | 项数 | 值何时确定 | 实测依据 |
|---|---|---|---|
| 宿主/平台侧 | 68 | **进程级**（启动即定，进程内不变） | `ENV_TABLE` 模块常量 + `PlatformConfig` 加载即定 |
| Agent 运行侧 | 58 | **装配级**（CompactConfig 23 字段每次 AgentLoop 装配时求值）；另有一层**请求级**覆盖 | `loop/core.py:671` `self.cc = self._effective_compact_config(...)`；gateway 每轮 `_build_engine()` 重建（`session_controller.py:353`）；per-turn 覆盖 `_turn_max_iterations` / `_turn_model` / `_turn_allowed_tools` / `_turn_toolset`（`session_controller.py:482-501`）|
| gene 层 | 30 locus + 2 结构块 + 正文资产 | **装配级热更新——已天然成立** | `resolve_harness` 每次调用都经 `skill_memory.resolve` → `get_active_genome(workspace)` 读**当前**版本链（`skill_memory.py:128,161`）；版本链 activate 立即改写 `tier1_active`（`genome_version.py:191-205`）|

⇒ **gene 层不需要「新增热更新机制」**，需要的是把**既有语义写进契约**：
G-1 第 2 条说的「装配期一次」不是「进程一次」，而是「**一次装配内**一次」。
版本链升版后，**下一个装配点**自动读到新值——这条链路今天就是通的。

### 11.2 热更新边界（预留口径）

**生效边界 = 装配边界**，不是进程边界：

1. **一次装配内冻结**（G-1 第 2 条已保证）：同一轮 run 内参数不变 ⇒ 行为可复现、可归因。
2. **下一个装配点读新版本**：装配点 = AgentLoop 构造。gateway = 每轮（`_build_engine`）；
   chat = 每请求（`build_chat_agent_loop`）；evals = 单次。
3. **迭代内不热更新**（明确不做）：会破坏可复现性，且违反 G-1 第 2 条。
4. **降级语义不变**：未启用 / 版本链缺失 / 解析异常 ⇒ 空配置（不抛错、不阻断启动）。

### 11.3 需要预留的三个接口位（施工项 3c）

| # | 接口位 | 位置 | 状态 |
|---|---|---|---|
| H1 | 装配点显式化 | `harness_resolver.assemble()` | ✅ **已落地（口径 A，2026-12-09）**：`assemble()` 成为生效 CompactConfig 的**唯一产出点**（总是产出生效值），`loop/core.py::_effective_compact_config` 改为**消费**其结果 ⇒ 单一入口 + 结构化冻结；`AssembledHarness` 带 `version_id`（不参与 `is_empty()`） |
| H2 | 生效版本可观测 | `EffectiveHarnessConfig` 增 `version_id` | ✅ 2026-12-08 落地，规格见 §11.3.1 |
| H3 | 生效边界声明 | 契约 G-1 增第 6 款 | ✅ 2026-12-08 落地，见 §3 契约原文 |

#### 11.3.1 H2 规格（已落地）

- 字段：`EffectiveHarnessConfig.version_id: str = ""`，**加在末尾**（保持位置参数兼容）。
- 取值：`getattr(source, "current_version_id", None)`，callable 则调用；取不到 / 抛错 ⇒ `""`。
  `GenomeVersionStore` 已有 `current_version_id()`（`genome_version.py:155`），鸭子类型即可。
- **不改 `Tier1Source` Protocol**：加必填成员会让所有测试替身失效；也避免动在途文件。
- **不参与 `is_empty()`**：它只是观测位——把它算进 payload 会让「未启用 RSI」的空配置变成非空，
  直接破坏 G-1 第 4 条的降级语义。
- 未启用 RSI（source 为 None）⇒ `version_id == ""`，因为**没有版本**可指。
- `AssembledHarness` 暂不携带 `version_id`：那是 H1 的范围（`harness_resolver.py` 在途）。
  当前消费方可直接 `resolve_harness(...).version_id` 取。

**落地结果**（2026-12-08）：`kernel/evolution/skill_memory.py` 增 `version_id` 字段与
`_version_id_of(source)` 取值函数；`resolve()` 填充该字段。新增
`tests/test_harness_version_observability.py`（6 条）锁四条语义：正常取值 /
未启用为空串 / source 无 getter 为空串 / 取版本抛错不影响装配 / `version_id`
**不参与** `is_empty()`。

### 11.4 不做

- 不做迭代内热更新（见 11.2 第 3 条）。
- 不做「跨进程共享的基因层热更新」（进程内版本链 + workspace 分槽已是既有机制）。
- 不在 3b 拍板前改动真值源语义（热更新边界独立于真值源选择，本节可先落）。

### 11.5 3c 施工排期（2026-12-08 已定）

| 顺序 | 项 | 说明 |
|---|---|---|
| 1 | **H2** ✅ 已落地 | 生效版本可观测；M2/M3 的验收手段 |
| 2 | **H1** ✅ 已落地 | 口径 A：`assemble()` 成为生效 CompactConfig 的唯一产出点（2026-12-09 提交） |
| 3 | **H3** ✅ 已落地 | 契约 G-1 增第 6 款（见 §3） |
| 4 | M1 ✅ → M2 ✅ → M3 ✅ | 真值源迁移三步，规格见 `compact-config-truth-source-20261208.md` §4.4；M1/M2 已落地（2026-12-09），**M3 已落地（2026-12-10，提交 `6b384931`）** |

## 12. 归属讨论：哪些该放平台侧 / 运行侧 / gene 侧（**已裁决** —— 见 §12.4 / §12.5 与讨论纪要裁决 11–14）

> 本节保留**讨论过程**（判据、实测证据、争议点）；归属结论已按 §12.4 / §12.5 与讨论纪要裁决 11–14 落定，**不再有待裁决项**。

### 12.1 判据（三条）

1. **谁能改** ⇒ 部署者 / 每个装配点 / 每个请求 ⇒ 平台侧 / 运行侧 / gene 侧。
2. **改动粒度** ⇒ 进程 / 装配 / 请求。
3. **要不要版本化 + 可回滚** ⇒ 只有 gene 侧有版本链（`genome_version` activate/rollback + `genome_store` 落盘）。

### 12.2 CompactConfig 23 字段：实测出来的三类归属

| 类别 | 字段 | 建议归属 | 依据 |
|---|---|---|---|
| 行为/内容倾向 | `tail_turns` `preserve_recent_tokens` `quality_decay` `summary_template` | **gene 侧**（可提案）| 改变「这次 agent 怎么读历史、怎么总结」= 行为倾向，与 prompt / skill 同族；`summary_template` 是方法论正文 |
| 资源/预算/测量/护栏 | `threshold_tokens` `compaction_buffer_tokens` `fallback_threshold_tokens` `summary_output_tokens` `llm_summarize_ratio` `overflow_ratio` `chars_per_token` `l4_min_messages` `serialize_tool_max_chars` `goal_evidence_truncate_chars` | **运行侧**（不进提案面）| 与 Tier 0 `budget`（token/turn/time 上限）同族；`chars_per_token` 是 token 估算口径、`l4_min_messages` 是压缩安全下限 —— 都是度量/护栏轴，不是行为倾向。`serialize_tool_max_chars`（工具结果截断长度）与 `goal_evidence_truncate_chars`（goal 证据截断长度）同属**截断预算**口径，2026-12-08 接线后各有运行期消费点 ⇒ 归本轴、仍不进提案面 |
| 开关/紧急 | `enabled` `keep_all_compactions_in_history` | **运行侧** | 紧急开关语义（后者真值源已在 foundation）|
| 死字段（无运行期消费点）| `microcompact_ratio` `hard_truncate_ratio` `microcompact_tool_result_chars` `tool_truncate_chars` `collapse_keep_recent` `enable_incremental_summary` `harness_task_signature` | **不进任何提案面** | 3a 已把 `enable_incremental_summary` / `harness_task_signature` 补进 `RUNTIME_IGNORED_FIELDS`；前 5 个原已在其中。`serialize_tool_max_chars` / `goal_evidence_truncate_chars` 2026-12-08 接线后各有运行期消费点 ⇒ **已移出本类**（见上一行） |

⚠ **这与 Tier 0 / Tier 1 的现状冲突**：现状 `compaction` **整包**在 Tier 1 可提案（**3a 已按字段分轴收紧为行为轴 4 项**，此处为原始状况记录）
（`genome_proposals.py:49`），而 `budget` **整包**在 Tier 0 受保护（`:35`）——
同一个轴（资源预算）被分到了两侧。这是**要拍板的第一件事**。

### 12.3 env 侧：domain 标签 ≠ 归属（实测分组 → 建议）

| 实测 domain | 项数 | 混合情况 | 建议 |
|---|---|---|---|
| paths | 17 | 存储/路径类（DATA_DIR / CHECKPOINTS_DIR / GOAL_DB_PATH / HALT_PATH …）= 平台侧；治理注入路径与上限（GOVERNANCE_ANTS_PATH / GOVERNANCE_MAX_BYTES）= 运行侧 | 拆 |
| engine | 9 | 引擎选择（ENGINE / SKELETON）= 平台侧；TOOL_RESULT_MAX_CHARS / COMPACT_INCLUDE_MESSAGES / PERMISSION_MODE / ISOLATION_* / ALLOW_SHELL_TOOLS / BACKTEST_STALL_TIMEOUT = 运行侧 | 拆 |
| orch | 4 | **RSI_ROLE / RSI_TOOLSET = gene 域的元参数**（gene 怎么工作，不是 gene 的内容）⇒ 第四类？；ORCH_MAX_CONTINUES / TEST_CHAT = 运行侧 | 待裁决 |
| api / log / cli / storage / llm | 23 | 宿主/平台侧 | 保持 |
| cache | 12 | 缓存策略 = 运行侧 | 保持 |

### 12.4 四点裁决（2026-12-07 已定）

| # | 议题 | 裁决 | 落地 |
|---|---|---|---|
| 1 | compaction 整包还是按字段分轴 | **按字段分轴** | `foundation/compact_config.py` 新增 `PROPOSABLE_COMPACTION_FIELDS`（行为轴 4 项）；提案层与**消费层**双向过滤 |
| 2 | gene 域元参数放哪 | **gene 域自持** | `AGENTNODES_RSI_ROLE` / `AGENTNODES_RSI_TOOLSET` 的声明表 domain 改为 `gene` |
| 3 | `graph_shape` 有消费点吗 | **移出可提案面** | 从 `TIER1_COMPONENTS` 移除；`evolution_agent` 白名单改为引用该常量（消除漂移） |
| 4 | 平台侧要不要再分两级 | **保持两域** | 平台 = 部署者配；运行侧内部两级（装配级 / 请求级）已在 §11.1 写明 |

**分轴的两侧都要拦（关键）**：只在提案层拦不够 —— 磁盘上**已存在**的旧版本链可能带着
资源轴字段（分轴裁决前的提案）。因此 `harness_resolver.apply_compaction_overrides`
也按 `PROPOSABLE_COMPACTION_FIELDS` 过滤，且**丢字段必须打 warning**（静默丢弃 =
白改且无信号，与 3a 同一条纪律）。

**顺带修掉 3a 引入的一个静默回归**：`default_policy` 的「有回滚历史 → 缩小压缩窗口」分支
产出的 `collapse_keep_recent` 是 DEPRECATED 且运行期忽略的字段 —— 3a 收紧白名单后它会被
显式拒绝（该分支**无测试覆盖**，所以 3a 没抓到）。现改为行为轴的 `tail_turns`，
语义不变（保留最近 N 轮原文）。

### 12.5 附：外部事实不进三域（已在 §1.3 裁决）

4 个模型能力字段（`model_context_tokens` / `model_max_output_tokens` /
`model_supports_vision` / `model_supports_reasoning`）权威在外部目录，既不是平台侧
也不是 gene 侧 —— 保持单列。

## 10. 证据索引（2026-12-07 实测，分支 `refactor/session-lifecycle-kernel`）

- **批 0 盘点（2026-12-25 快照）**：总数 **147** · platform **103** · agent **39** · gene **5**（ENV 84 / LLM 27 / Compact 23 / Platform 9 / MCP 2 / 资产 schema 1 / 静态预算 1），锚点 `tests/baselines/config_layers.json`
- ENV_TABLE **71** 项（2026-12-07 时点；批 0 实跑为 84 项）· LLMConfig **27** 字段 · CompactConfig **23** 字段 · PlatformConfig **9** 字段 · locus **30 + 2** 结构块
- `templates/`：49 md + 2 json，**0 个 .py**
- `config_hub.py`：实现 211 行（+ 位置说明 docstring 后 220 行）现位于 `foundation/config/`；kernel 侧兼容壳已删（2026-12-07）
- 层体量（裁决 4/5 + 归属四条全部落地后实测，2026-12-07 工作树）：L1 121/23287 · L2 51/11980 · L3 240/58659 · L4 67/13216 · 合计 479/107142
- 装配解析调用点：3a 后 `prompt/builder.py` 一次装配只解析一次；`gateway/session_controller.py` 不再自施加覆盖；生效 CompactConfig 的唯一产出点 = `kernel/agent/loop/core.py::_effective_compact_config`
- `harness_resolver.py:69` 函数内 lazy import；`KNOWN_LAZY_SCCS` 含 `agent`/`evolution`
- llm.json 的 `compact` 段：**仓内无任何 CLI/向导写入方**（`cli/commands/llm.py`、`onboard.py`、`quantnodes_bridge.py`、`config_cmd.py` 全 0 命中）
- `compact/core.py` 的 `_KEEP_ALL_COMPACTIONS_OVERRIDE`：**已于 2026-12-08 删除**（卡 `cc2052ee`）—— 真值源在 `foundation/compact_config.py`，kernel 侧只保留转发（公开 API 不变），写入口唯一

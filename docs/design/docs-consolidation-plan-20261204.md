# 文档归并与架构文件夹方案（2026-12-04）

> **性质**：决策 + 实施设计（只规划本轮结构动作，不含代码改动）
> **基线**：`refactor/session-lifecycle-kernel` @ `7ac92055`
> **前置**：[`docs-governance-plan-20261204.md`](docs-governance-plan-20261204.md)（G1–G5 治理批次；本轮是它的延续，做**族级归并**与**架构资产分层**两件事）
> **口径**：所有份数均为 `git ls-tree` + 磁盘实测，非文档转述

---

## §0 一句话

**`design/` 的 195 份不是"重复"，而是"缺族级入口"**——实测 193 份 design md 中**内容精确重复为 0 组**；
真正需要合并的是**同族散落**（7 个族共 26 份各自独立、互相只在正文里提及，读者要找全一族必须翻遍目录），
真正需要清理的是**根级 20 份既未被 INDEX 索引、也无代码引用**的文件。

---

## §1 实测基线

| 区域 | md | html | 其他 | 说明 |
|---|---:|---:|---:|---|
| `docs/` 根级 | 12 | 9 | 13 | 34 个文件，**20 个未被 INDEX 提及且无代码引用**（11 架构相关 + 9 其它） |
| `docs/design/` | 190 + `adr/` 3 | 2 | — | 顶层 190 + adr 3 + html 2 = 195（含本方案文件） |
| `docs/guides/` | 14 | — | — | 现行操作手册 |
| `docs/archive/` | 304 | — | — | 2026-08:3 / 2026-09:4 / 2026-10:100 / 2026-11:49 / undated:148 |
| `docs/prompt-genome/` | 15 | 4 | 1 | 专题文件夹先例（自带 INDEX） |
| `docs/architecture-reviews/` | — | 8 | — | **已有架构子目录先例，但无 INDEX** |

**孤儿实测**：`design/` 中既未被 `docs/INDEX.md` 索引、也无 `src/`·`tests/`·`scripts/` 引用的仅 **1 份**
（`code-quality-audit-20261204.md`，并行会话在制，未跟踪）——**design/ 的索引覆盖是完整的**。

---

## §2 核心判断：不是去重，是归并成族 + 建族入口

| 候选动作 | 实测依据 | 判定 |
|---|---|---|
| 删重复文档 | 193 份 design md 内容哈希**精确重复 0 组** | ❌ 无可删 |
| 合并"同一件事的多份" | 7 个族共 26 份，同族内正文互相引用但**无族级入口** | ✅ 归并成「1 份族总览 + 映射表」 |
| 归档已取代文档 | 逐份读首 30 行确认取代关系 | ✅ 少量，逐份列明 |
| 清理根级散落 | 20 份未索引 + 无代码引用 | ✅ 分三类处置 |

**归档 ≠ 合并**：族内子文档若**仍生效**（契约仍被代码执行），保留原地并在总览里建映射；
若**已被取代**，按 R-020（删除是末位工序）走归档，**保留原文不改写**。

---

## §3 合并候选：7 个族逐族核验

核验方法：逐份读头部状态块 + 提取正文里的互引关系（不靠文件名/关键词命中）。

### 3.1 M3 族（5 份）— 已有现成总览，只缺索引

| 文档 | 头部自述 | 关系 |
|---|---|---|
| `m3c-m3d-completion-plan-20261201.md` | 「收口计划」 | **就是总览** |
| `m3c-restore-plan-20261201.md` | 「续办顺序见收口计划」 | 子方案 |
| `m3d-image-input-plan-20261201.md` | 「续办顺序见收口计划」 | 子方案 |
| `m3d-wiring-plan-20261201.md` | 「前置：收口计划」 | 子方案 |
| `m3d-d3-acceptance-plan-20261202.md` | 「前置：收口计划 §7」 | 子方案 |

**动作**：总览补「子问题 → 落点 → 状态」映射表（照 `r014-architecture-convergence-overview-20261204.md` 的形状），
4 份子方案**保留原地**（M3-C 回退与 M3-D 图片**尚未验收**，是活跃契约），在 INDEX 建族入口。

### 3.2 composer 族（6 份）— 同一主题「输入框对标改造」，无一为总览

调研记录 `composer-layout-industry-benchmark` → 评估记录 `composer-toolbar-evaluation` →
方案 A/B `composer-layout-abcd` → 方案 C/D `composer-cd-subplan` →
修复方案 `composer-toolbar-p0p1-fix` → 总体改造 `composer-zcode-inspired-plan`。

**动作**：新建 `design/composer-ui-convergence-overview-20261204.md` 作族总览（串起调研→评估→方案→修复的链路），
6 份原地保留，INDEX 建族入口。**不动任何子文档内容**。

### 3.3 p5-1 族（3 份）— 谱系需按 git 历史判定（**不可按文档自述**）

三份的先后关系**与文档自述相反**，按 `git log --follow --diff-filter=A --date=iso`（取**真实创建提交**）+ 实现提交核实：
> ⚠ `8b6152eb`（docs 重组）是**移动**提交（stat 显示 0 改动），不是创建——不带 `--follow` 会把移动提交误当创建。

| 文档 | 创建 | 结局 |
|---|---|---|
| `p5-1-chat-gateway-parity-design-20261027.md` | `4031a938`（10-27 13:33） | **在实现提交 `af4cb235`（10-27 17:26）里被改到 v3**（头部「状态：有效（v3，2026-10-27 定稿）」、修订记录 v1→v2→v3、v3 为「用户拍板：照抄旧路径」） |
| `p5-1-v2-chat-persistence-design-20261027.md` | `07882da5`（10-27 17:11） | **在 parity 文档之后 15 分钟写下、随后被 v3 推翻**：它自称「作废前一版」并主张「单库现状重写」，但 v3 改为「照抄旧路径、不改选型」 |
| `p5-1b-streaming-tools-design-20261027.md` | `3c378793`（10-27 17:30，**创建提交**） | 前置补齐（流式 + 工具链）；正文「前置：P5-1（`af4cb235`）已补齐」与实现提交时间吻合 |

**判定依据（代码侧交叉验证）**：当前 `interfaces/api/routers/chat.py` 走 `service.event_bus.emit(...)` + `service.store.get_messages(...)`
——即 **v3 方案**，而 v2 文档主张的是 `persist_message` 直写；live 测试 `tests/test_p51_chat_persistence.py:3`
也写明「依据 `p5-1-chat-gateway-parity-design-20261027.md` §5（执行等价）」。
⇒ **现行有效契约是 parity 文档（v3），v2 那份是被推翻的死分支。**

> 教训：两份文档头部都自称「有效/作废」且方向相反时，**必须查 git 提交时间与实现提交**，
> 不能只读文档自述（治理方案 §2.2 的 6 份误判同源）。

**动作**：`p5-1-v2-chat-persistence-design-20261027.md` → `archive/2026-11/`（原文不改）；
parity 文档（v3）与 p5-1b 保留，总览补三行映射。

### 3.4 phase1 族（3 份）— 状态回填型重复

`phase1-closure-report-20261107.md` 头部写明「`phase1-definition-of-done-20261107.md` 的 D1/D2/D3 与 A1–A4 **实测状态**」
——它是验收标准的**状态回填**，不是独立设计；`phase1-completion-verification-plan-20261109.md` 是后续验证计划。

**动作**：三者建族入口；`definition-of-done`（验收标准本体）与 `completion-verification-plan`（后续）保留，
`closure-report` 作为**实施记录**迁 `archive/2026-11/`。

### 3.5 framework 族（3 份）— 谱系清晰，但有一份是显式决策

`framework-and-principles-20261105.md`（v1.1）已被 v1.2 取代，但 INDEX 明写「**历史版，保留对照**」——
**这是显式决策，本轮不动它**，只建族入口把三份串起来（v1.0 评审 → v1.1 → v1.2）。
`framework-review-20261106.md` 是 v1.0 的**三轮评审全文**，属一次性记录 → 归档候选。

### 3.6 unified 族（3 份）

`unified-agent-engine-design.md`（实施中）→ `unified-loop-adoption-20261107.md`（借鉴评估）→
`unified-loop-adoption-eval-20261107.md`（实施评估）。建族入口。

### 3.7 tui 族（3 份）

`tui-display-philosophy.md`（**活跃**：后续所有 TUI 显示层改动的评审基准）+
两份 2026-07-26 同日的 `tui-final-design` / `tui-redesign-plan`（均「设计完成，待实现」）。
后两份主题重叠，**需逐份比对后决定是否合并为一份**——本轮先建族入口，合并判定留待 §8 裁决点。

---

## §4 归档候选（逐份列明依据）

| 文档 | 依据 | 去向 |
|---|---|---|
| `p5-1-v2-chat-persistence-design-20261027.md` | 写于 parity 文档后 15 分钟、随后被其 v3「照抄旧路径、不改选型」推翻；当前代码与 live 测试均走 v3（见 §3.3） | `archive/2026-11/` |
| `phase1-closure-report-20261107.md` | 是验收标准的**状态回填**，非独立设计 | `archive/2026-11/` |
| `framework-review-20261106.md` | v1.0 三轮评审全文，一次性记录 | `archive/2026-11/` |

**注意**：治理方案 §2.2 已实证「**6 份自称已被取代**」全部是误判（关键词命中的是正文局部表述）。
因此本轮**只按上表 3 份**（逐份读过上下文确认取代关系，且**均已被 git 跟踪**），不做批量关键词归档。

**另有一对明显该归档的，但本轮不动**：`agent-capability-gap-closure-plan-20261128.md`（初版）
被 `20261129`（复审版）取代，后者正文写明「来源：**上一版计划**」——取代关系确凿。
但这两份**都未被 git 跟踪**，是并行会话在制品（见 §9），⇒ **不纳入本轮归档**；
待其提交后再作归档判定（可并入 G7）。

---

## §5 根级 20 份散落的处置

实测「未被 INDEX 提及 + 无代码引用」的根级文件分三类：

| 类别 | 文件 | 处置 |
|---|---|---|
| **竞品/调研**（5 份） | `agent-capabilities-reconciled-research-20261128.md`、`agent-competitor-capabilities-research-20261128.md`、`ui-agent-market-research-20261127.md`、`ui-zcode-comparison-20261127.md`（**均未跟踪**，并行会话在制）＋ `comparison-agentnodes-zcode-codex-20261128.md`（**已跟踪**） | 未跟踪的 4 份 ⇒ **本轮不动**，待其提交后入索引；已跟踪的那份可单独入索引 |
| **架构相关**（11 份） | `arch-1.jpg`、`architecture-deps-audit.svg`、`architecture-framework.svg`、`architecture-layered-l3-clusters.html`、`architecture-layers-20261008.svg`、`architecture-refactor-input.svg`、`architecture-v2-summary.svg`、`dsh-superagent-admission-gate.svg`、`dsh-superagent-engine-architecture.svg`、`GEP-RSI 架构说明图 · v1.1 校准版.html`、`structure.md` | 见 §6（其中 11 份属 §6.3 自由可迁子集） |
| **其它**（4 份） | `loop-stepification-design-20261202.html`、`prompt-genome-research.zip`、`ui_final_turn_001.md`（**均已跟踪**）＋ `提示词基因机制-实测修订-v2-20261118.md`（**未跟踪**） | 逐份判定 | `prompt-genome-research.zip` 是未入库快照（INDEX 已声明不列目）；未跟踪的那份本轮不动 |

---

## §6 架构文件夹方案

**结论：可以做。代价分四档，按「移动后会不会红」区分**（逐行分类实测所得）：

| 档 | 数量 | 内容 | 移动后 |
|---|---|---|---|
| **A1. 路径常量 + 在 CI 链路上** | **2 脚本 + 1 测试 = 3 处** | `scripts/arch/sync_architecture_diagram.py:36`（`DIAGRAM` 常量；`.github/workflows/tests.yml:156` 直接执行，`tests/test_scripts_arch.py` 亦加载）、`scripts/arch/check_framework_numbers.py:27`（`HTML` 常量；`tests.yml:159` 直接执行，`batch_gate.cmd` 第 9 步 + `tests/test_codebase_stats.py`）、`tests/test_arch_layered_html.py:21`（`HTML` 常量） | **不改就红**（架构图 / 体量数字门禁失效） |
| **A2. 路径常量 + 仅手动工具** | 3 脚本 | `scripts/check_diagram.py:5`、`scripts/check_html.py:4`、`scripts/export_svg.py:6,7`（`HTML`/`OUT` 常量）——三者**不被任何 workflow / 测试调用** | 手动跑会指向不存在的路径（**CI 不红**） |
| **B. 本地服务 URL（手动调试脚本）** | 3 脚本 | `scripts/debug_svg.py:8`、`scripts/debug_svg2.py:5`、`scripts/shot_diagram.py:10` —— 指向 `http://127.0.0.1:8765/architecture-diagram.html` | 手动跑指向 404（**CI 不红**） |
| **C. 仅注释 / docstring 提及** | 4 处 | `scripts/arch/layer_matrix.py:79`、`scripts/arch/check_framework_numbers.py:4`、`tests/test_scripts_arch.py:440`、`scripts/README.md:100` | 只是注释里的路径描述失效（**CI 不红**） |

⇒ **必须改的路径常量共 6 处（5 脚本 + 1 测试）**，其中**真正让 CI 变红的只有 A1 的 3 处**。
`框架与理念 · v1.1.html` 只落在 C 档（仅注释），**不构成钉死**；
`tests/test_scripts_arch.py:318` 是 `tmp_path` 临时文件、**不是 docs 路径常量**。

### 6.1 现状：架构资产散在根级 17 个文件 + 已有子目录 8 份

（根级 17 个架构文件 = §6.2 的 6 个被钉死 + §6.3 的 11 个自由可迁）

### 6.2 被代码硬编码路径钉死（**移动即断 CI**）

| 文件 | 钉死位置 |
|---|---|
| `docs/architecture-diagram.html` | `scripts/arch/sync_architecture_diagram.py:36`（`DIAGRAM = ROOT/"docs"/"architecture-diagram.html"`）、`scripts/check_diagram.py:5`、`scripts/export_svg.py:6`、`scripts/debug_svg.py:8`、`scripts/debug_svg2.py:5`、`scripts/shot_diagram.py:10`（后三者走本地服务 URL）、`tests/test_scripts_arch.py:267`（断言消息引用该路径） |
| `docs/architecture-diagram.svg` | `scripts/export_svg.py:7`（`OUT` 常量） |
| `docs/architecture-layered.html` | `tests/test_arch_layered_html.py:1`（docstring）+ `:21`（`HTML = ROOT / "docs" / "architecture-layered.html"`） |
| `docs/architecture-v2-summary.html` | `scripts/check_html.py:4` |
| `docs/框架与理念 · v1.2.html` | `scripts/arch/check_framework_numbers.py:27`（`HTML` 常量） |
| `docs/框架与理念 · v1.1.html` | **仅注释提及**，**不算钉死**：`scripts/arch/check_framework_numbers.py:4` 是模块 docstring、`tests/test_scripts_arch.py:440` 是 `#` 注释；两处代码读的都是 `mod.DIAGRAM` / `tmp_path`，**无 docs 路径常量** ⇒ 移动不需改代码，只是注释里的路径描述会失效 |

### 6.3 自由可迁（无代码硬编码，但有文档引用需同步）

`architecture-framework.svg`、`architecture-layers-20261008.svg`、`architecture-refactor-input.svg`、
`architecture-deps-audit.svg`、`dsh-superagent-engine-architecture.svg`、`dsh-superagent-admission-gate.svg`、
`GEP-RSI 架构说明图 · v1.1 校准版.html`、`openclaw-architecture.html`、`structure.md`、
`architecture-layered-l3-clusters.html`、`arch-1.jpg`

### 6.4 三个方案

| 方案 | 做法 | 代价 | 评价 |
|---|---|---|---|
| **A** | 建 `docs/architecture/`，**全量**迁入（17 根级 + 8 reviews），改 **5 脚本 + 1 测试**的路径常量（其中 **2 脚本 + 1 测试在 CI 链路上**）+ 3 个调试脚本的本地 URL + 4 处注释/docstring + README + 17 处文档引用 | 一次改完，无半迁移态 | ✅ **推荐** |
| **B** | 建 `docs/architecture/` 只放 §6.3 自由文件，被钉死的留根级 | 零代码改动 | ❌ 割裂：最核心的架构图仍散在根级，违背初衷 |
| **C** | 不建文件夹，只在 INDEX 加「架构文档入口表」 | 最小 | ⚠️ 可作 A 的前置，但解决不了"根级 34 文件"的观感问题 |

**推荐 A**。理由：仓内已有先例（`prompt-genome/` 专题文件夹自带 INDEX；`architecture-reviews/` 已是架构子目录），
且 A 一次性消除根级 34 文件的堆积。B 会留下"两个地方各一半架构图"的最坏形态。

### 6.5 A 方案的动作清单（**须维护者确认后执行**）

1. 建 `docs/architecture/`，把 `architecture-reviews/` 8 份并入并**给该文件夹建 INDEX**（先例：`prompt-genome/`）
2. 迁入 §6.2 的 6 个 + §6.3 的 11 个根级文件
3. 改 **5 个脚本 + 1 个测试**的路径常量（**纯路径替换，行为不变**）：`scripts/arch/sync_architecture_diagram.py:36`、`scripts/check_diagram.py:5`、`scripts/export_svg.py:6,7`、`scripts/check_html.py:4`、`scripts/arch/check_framework_numbers.py:27` + `tests/test_arch_layered_html.py:21`。其中 **A1 档 3 处（`sync_architecture_diagram.py`、`check_framework_numbers.py`、`test_arch_layered_html.py`）在 CI 链路上，改错即红**；A2 档 3 处（`check_diagram.py`、`check_html.py`、`export_svg.py`）只影响手动工具
4. 同步**不属 CI 的路径描述**（B 档 3 个调试脚本 + C 档 4 处注释/docstring）：`scripts/debug_svg.py:8`、`scripts/debug_svg2.py:5`、`scripts/shot_diagram.py:10`（本地服务 URL）、`scripts/README.md:100`、`scripts/arch/layer_matrix.py:79`、`scripts/arch/check_framework_numbers.py:4`、`tests/test_scripts_arch.py:440`
4. 同步 17 处文档引用（`README.md`、`docs/guides/code-map.md`、`docs/structure.md`、若干 `design/` 文档正文）
5. 更新 `docs/INDEX.md`：§5「根目录保留的文件」改为指向新目录；新增 `docs/architecture/INDEX.md` 入口
6. 验证：`batch_gate.cmd` ALL GREEN（其中新增第 14 步 `check_doc_links.py` 专门抓这次搬迁产生的死链）+ 全量 pytest 绿

---

## §7 执行批次与顺序（每批一个 commit，搬与改分离）

R-020 与治理方案纪律：**移动是末位工序**；**移动与 INDEX 改写分两个 commit**，便于回滚粒度分离。

| 批 | 内容 | 前置 |
|---|---|---|
| **G6** | 7 个族建总览/族入口（§3 的 7 族） | 无 |
| **G7** | 3 份归档（§4，已跟踪的那 3 份）+ 族入口补齐 | G6 |
| **G8** | 根级 20 份处置（§5） | 并行会话的在制文件先提交 |
| **G9** | 架构文件夹（§6.4 方案 A） | G6（先有族入口，迁移才有落点） |

---

## §8 未决裁决点（需维护者拍板）

1. **TUI 族**：`tui-final-design.md` 与 `tui-redesign-plan.md`（均 2026-07-26，同为「设计完成，待实现」）是否合并为一份？
2. **framework v1.1**：INDEX 现写「已被 v1.2 取代，**保留对照**」——是维持保留（本轮默认），还是改判为归档？
3. **架构文件夹**：采纳 §6.4 方案 A（全量迁 + 改代码路径），还是 B（只迁自由文件）？
4. **`docs/architecture-reviews/`**：8 份里 6 份是带时间戳的历史版（`…-103521` 等）+ 2 份 `-latest`——
   历史版是否只保留 `-latest`（6 份归档），还是全留？

---

## §9 明确不做的事

- 不删任何 `design/` 文档（除 §4 的 3 份，且是**迁移到 archive 不是删除**）
- 不改写 `archive/` 里的历史正文（路径失效是历史事实）
- 不动并行会话在制的未跟踪文件（§5 的竞品调研 5 份 + `code-quality-audit-20261204.md`）
- 不在本轮做 `design/` → `archive/` 的批量归档（**待文档补状态字段后再议**，见 §10）
- 不动 `src/` `tests/` 的任何行为代码（§6 的改动仅限路径常量）

---

## §10 一个待解决的元问题

**`design/` 里 193 份 md（190 顶层 + `adr/` 3）几乎都没有"状态"字段**——实测头部含「状态/Status:」的只有极少数，
含「已完成/已实施」类措辞的仅 **1 份**。这直接导致**归档时机无法机械判定**，
每次归档都得像本轮一样逐份读首 30 行人工核验（治理方案 §2.2 的 6 份误判就是这么来的）。

**建议**：后续在 `design/` 新文档的头部统一一个状态字段（`> 状态：草案 / 实施中 / 已实施 / 已被取代 → 指向`），
让"可归档"变成可查询属性而非人工阅读负担。本轮不引入（会改 193 份现有 md，超出本轮范围）。

---

## §11 验证

- `scripts/batch_gate.cmd` ALL GREEN（含新增第 14 步 `check_doc_links.py`——本次搬迁的死链由它兜底）
- 全量 pytest 绿（`python -m pytest tests -q -p no:hypothesispytest -p no:hypothesis -n 12 --dist loadgroup`）
- `scripts/arch/check_framework_numbers.py` 绿（层体量数字未被迁移改动）
- 每批移动后 `git diff --cached -M` 确认 rename 被识别（不产生"删一份增一份"的噪声）

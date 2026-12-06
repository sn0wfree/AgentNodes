# 文档治理方案（2026-12-04）

> **本文只规划，不动文件。** 诉求原文：「顺便梳理一下 doc 中的文档，现在已经有很多文档了
> 看看是否可以优化一下，合并一下或者精简一下」。
>
> **纪律**（承 `AGENTS.md` 与 `.rules/rules.md`）：
> ① 任何移动/删除都是**末位工序**（R-020），且需维护者确认；
> ② 归档 ≠ 删除——`docs/archive/` 已是本仓既定做法（304 份历史施工记录）；
> ③ 每条归档判定必须有**逐份人工核验**的依据，不能靠关键词命中。

---

## 1. 底数（本机实测，2026-12-04）

| 目录 | 实际份数 | INDEX 自述 | 差异 |
|---|---:|---:|---|
| `docs/design/` | **195 份**（190 顶层 md + `adr/` 3 md + 2 html）| 195 | ✅ 已同步（G2/G3 归档后 + 本轮新增归并方案 1 份）|
| `docs/guides/` | 14 md | 14 | ✅ |
| `docs/prompt-genome/` | 20 份（15 md + 4 html + 1 zip）| 8 | 自述少 12 |
| `docs/archive/` | 304 | 304 | ✅ |
| `docs/` 根级 | 21 份 | — | 见 §3.2 |

> **口径**：本表一律「该目录下的文件总数」；`design/` 含 `adr/` 子目录的 3 份与 2 份 html。
> 计数随新增文档漂移，**G1 执行时以当刻实测为准**。

**design/ + guides/ 合计 236 份，按文档性质**（文件名口径）：

| 性质 | 份数 |
|---|---:|
| 设计/契约 | 52 |
| 计划/执行计划 | 42 |
| 审计/扫描/复核 | 25 |
| 基线/快照 | 11 |
| 记录/报告 | 3 |
| 其它 | 103 |

**INDEX 覆盖**：design 的 **193 份 md 全部被索引**（190 顶层 + `adr/` 3），修正口径后 **孤儿 = 0**——
初扫曾报「57 份孤儿」，那是**扫描口径错**（没把 `docs/INDEX.md` 当引用源，INDEX 正是 design 的唯一索引入口）。
**html 另有 2 份**（合计 195 份文件）：规划可视化页 `agent-next-round-plan-20261204.html` 本轮已补索引行；
`composer-stage1-mockup.html` **仍未列入索引**（遗留 ⇒ 归 G4 处置）。

---

## 2. 三类可合并/可精简的对象（逐份核验后）

### 2.1 同轮收敛族：r014 · 22 份 → 合并成 1 份索引 + 21 份归档

**证据**：22 份文档全部带 `-r014-` 后缀，**同一轮（2026-11-20/21/24）**的架构收敛工作，
每份解决一个子问题（接缝/端口/契约/收口）。

```
admission-module-extraction-r014-20261120      available-actions-single-policy-r014-20261120
b23-context-crossing-r014-20261120             b24-production-wiring-r014-20261120
b25-tool-pilot-r014-20261120                    channel-read-contract-r014-20261120
consumer-injection-port-r014-20261120           context-breakdown-ring-r014-20261124
ctx-parent-validation-r014-20261120             declared-capability-single-source-r014-20261120
executor-host-seam-r014-20261120                goal-completion-deep-operation-r014-20261120
goal-coverage-unification-r014-20261120         goal-hook-runner-interface-r014-20261120
isolated-executor-deepening-r014-20261120       isolated-executor-entry-convergence-r014-20261120
round4-c1-c2-c3-r014-20261121                   round4-c4-c8-r014-20261121
router-service-seam-r014-20261120               session-deletion-lifecycle-r014-20261120
session-shim-test-surface-r014-20261120         strong-candidates-g1-s1-r014-20261120
```

**不能只删不留**：这 22 份是**仍生效的契约**（不是历史记录）。
⇒ 合并方案 = **1 份「R-014 收敛轮总览」**（含「子问题 → 落点文件 → 当前状态」的映射表）
+ 21 份原文**迁到 `docs/archive/2026-11/r014/`**。映射表是**归档的前置条件**（R-015 ④：
「审计/诊断能力可独立发现还有人在依赖它」——映射表就是那份发现能力）。

### 2.2 批次编号族：13 份 → 归档

`batch3/4/4d/5/6/7/9/10/11/12/13` + `p0-bugfix-batch` —— 全是**已完成的施工批次记录**
（减法路线图里的批次 4/5/6 证据就在其中：batch4-backtest-removal / batch5-data-domain-removal /
batch4d-kernel-noun-removal 等）。

⇒ 迁 `docs/archive/2026-11/`（batch3/4/5 是 11-05 ⇒ `docs/archive/2026-10/` 或 11，看既有归档惯例）。
**减法路线图 §0 的基线数字同步刷新**（16,284 行/75 文件 → **11,860 行/51 文件**，实测）。

### 2.3 根级 21 份 → 归位 10 份、保留 11 份

| 类别 | 份数 | 处置 |
|---|---:|---|
| 未跟踪（并行会话在制）| 8 | **只登记，不移动**（含 `框架与理念 · v1.1/v1.2.html`、`ui-zcode-comparison` 等）|
| 已跟踪 · 被引用 | 11 | **不可动**：`architecture-diagram.html`（README + INDEX + `scripts/check_diagram.py`）、`architecture-layered*.html`（README + `layer_matrix.py` + `tests/test_arch_layered_html.py`）、`框架与理念 · v1.2.html`（`check_framework_numbers.py`）、`INDEX.md`、`REFERENCE.md` 等 |
| 已跟踪 · 无引用 | 2 | `structure.md`、`loop-stepification-design-20261202.html` —— `structure.md` **已核零入边**（全仓 `grep "structure\.md"` 零命中）；处置仍需确认（补索引 or 归档）|

**注意**：`docs/structure.md` 无引用，但它被 `docs/architecture-layered-l3-clusters.html` 之外的
`scripts/` 引用面待查 ⇒ 归档前必须再核一次 `grep -rn "structure.md"`（含 `docs/` 根级）。

---

## 3. 不动的三类（取证结论，避免误伤）

| 看似可动 | 实际 | 证据 |
|---|---|---|
| 「6 份自称已被取代」| **5 份误判 + 1 份需按 git 谱系重判** | 逐份读首 30 行：命中的是正文局部表述（如 `logging-unified-hub-design` 的「§12 已被取代」指的是**文档内部某节**；`m2-industry-practices` 的「on-failure 已废弃」指的是**Codex CLI 的选项**）⇒ 误判。**但 `p5-1-v2-chat-persistence-design` 这条当时判为「0 份可归档」有误**——它不是「指另一篇文档」，而是**它自己被推翻了**：按 `git log --follow --diff-filter=A` 查得它写于 `07882da5`（10-27 17:11），15 分钟后 `af4cb235` 把 parity 文档改到 v3「照抄旧路径、不改选型」（当前代码与 live 测试均走 v3）⇒ **v2 是死分支，可归档**。谱系与证据见 [`docs-consolidation-plan-20261204.md`](docs-consolidation-plan-20261204.md) §3.3 |
| 「39 份自称已完成」| **关键词线索，不是判定** | 含本仓自己的 `agent-next-round-plan`（正文里出现「已完成」）；其中 `agent-stage3-tool-surface-plan` / `kernel-module-splitting-design` 含**前瞻内容**（未做/待裁决/后续批次）⇒ 仍生效，**不得归档** |
| 「INDEX 缺 3 条 adr 链接」| **不是死链** | `docs/design/adr/` 目录确实存在那 3 份文件，是**扫描口径漏了子目录** |

---

## 4. 执行批次（每批一个 commit，末位是删除）

| 批 | 内容 | 风险 | 前置 |
|---|---|---|---|
| **G1** | INDEX 份数自述刷新 —— **本轮已做**（design 217→**228 份**→（G2/G3 归档后）**194 份**，本轮新增归并方案后 **195 份**、prompt-genome 8→**20 份**，按「顶层 md + adr/ + html」口径）；本方案与「下一轮规划」的索引行也已补上。G1 的剩余部分：给归档后的**链接可达性**加门禁（见 G5）—— ✅ **门禁脚本已落地**（`scripts/arch/check_doc_links.py`） | 低 | 已完成 |
| **G2** | **r014 合并**：写 1 份总览（含映射表）+ 21 份迁 `docs/archive/2026-11/r014/` | 中（映射表不全就是丢信息）| ✅ **已做**（`3376de7c`）：总览 `docs/design/r014-architecture-convergence-overview-20261204.md`（22 行映射表 + 6 组重叠说明）；21 份迁 `docs/archive/2026-11/r014/` |
| **G3** | **批次编号族 13 份**迁 `docs/archive/2026-11/`；同步刷新减法路线图 §0 基线 | 低 | ✅ **已做**（`3376de7c`）：13 份迁 `docs/archive/2026-11/`（batch3/4/5 头部状态回填为「已实施」，历史正文数字保留）；减法路线图 §0 基线 16,284 行/75 文件 → **11,860 行/51 文件** |
| **G4** | 根级 2 份无引用文档处置（补索引或归档）| 低 | 逐份 `grep -rn` 复核引用面 |
| **G5** | **归档后的死链清理**：INDEX 与 `docs/**/*.md` 里的相对链接随搬迁失效 | 中 | ✅ **脚本已落地**（`scripts/arch/check_doc_links.py`，接入 `batch_gate.cmd` 第 14 步）：扫描 `docs/**/*.md` 的相对链接，剥离代码块后逐条判定目标是否存在，死链即红并定位行号。**剩余**：G2–G4 完成后统一跑一次链接检查 |

**每批的验证**：`scripts/batch_gate.cmd` ALL GREEN + 全量 pytest 绿 + **链接可达性检查**
（门禁已存在：`scripts/arch/check_doc_links.py`，作为 `batch_gate.cmd` 第 14 步，
死链即红并打印 `<文件>:<行号> -> <目标>`）。

**纪律**：G2–G4 全部是**移动**（`git mv`），不改内容；移动与 INDEX 改写分两个 commit，
便于回滚粒度分离（R-020）。

---

## 5. 与其它治理动作的分工

| 动作 | 归谁 | 说明 |
|---|---|---|
| 文档**合并/归档/精简** | 本文（G1–G5）| 只搬不改写 |
| 未跟踪文档的**登记** | 只登记不移动 | 并行会话在制品（8 份根级 + 3 份 design）|
| **内容质量**（过期数字、失效引用）| 各文档所属批次顺手修 | 本方案不接管 |
| 新文档的**产出** | 各自的计划文档 | 本轮新增：阶段 3 重新规划、下一轮规划、测试套件分析、本方案 |

---

## 6. 诚实边界

- 本文的份数是**实测**；「可合并/可归档」的判定基于**文件名模式 + 逐份首 30 行核验**，
  仍未逐份通读全文 ⇒ 每批动手前仍需人工确认（R-015 ①②③④ 四项）。
- 「自称已完成/已被取代」两组关键词命中**全部不能直接归档**（§3 已列反证）——本轮不产生
  任何基于关键词的归档建议。
- 本文**不含任何未跟踪文档的移动建议**（并行会话在制）。
- 归档动作需维护者确认后方可执行；本轮**零文件移动**。

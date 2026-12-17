# 基因系统三件仪表 · 设计（2026-12-06）

> 性质：**实施设计**（先文档后代码，R-012）。
> 上游：[基因系统单一基线](./gene-system-consolidated-20261206.md) §5–§7、
> [位点清单](./gene-locus-manifest-20261206.md)、
> [规则基因组 v2](../prompt-genome/rule-genome-design-20261117.md)、
> [M2 regex 锚点细则](../prompt-genome/M2 regex 锚点设计细则 · 20261121.md)。
> **本轮已实测的形态以本文为准**；上游设计稿里与实测冲突处，本文标注「实测纠偏」。

## 0. 现状实测（本轮，不是印象）

| 事实 | 实测结果 | 出处 |
|---|---|---|
| 三件仪表是否仍缺 | **仍缺**。`git grep -E "gene_id\|text_sha256\|rule_check\|genome_snapshot\|locus_id" -- src scripts` 退出码 1、零命中 | 本轮实测 |
| 位点清单 | 30 个原则级 locus + 2 个结构区块；指纹 `f2dba3f6639c` | `src/agentnodes/kernel/evolution/gene-locus-manifest-20261206.json`（随包分发；2026-12-08 从 `docs/design/` 搬入包内） |
| 清单漂移闸 | `--check` 已可用（逐条比对 30 条 locus + 2 个结构区块 + `counts` + `source` 两个源文件的 sha256/行数，不只信聚合指纹）；**已接入自动门禁**（batch_gate 第 15 步 + CI `architecture-gates` job），漂移即红 | `scripts/dev/gene_locus_inventory.py` |
| **trace 里有没有 tool_call** | **没有**。35 个真实 trace.jsonl 里 `tool_call` 条目数 = **0**；有的是 `tool_result`（11 条） | 本轮扫描全部 trace.jsonl |
| **trace 的迭代键叫什么** | **`iteration`**（`kernel/agent/loop/tools.py:349-355` 写的是 `iteration`），而 `TraceWriter.write_tool_result` 用 `iter`、且**无生产调用点**（仅测试） | 本轮实测 |
| **真实工具名** | `shell / edit / write / run_bg_command / read / grep / webfetch …`（21 个）；**不是** M2 草案里的 `Bash / Edit` | `build_default_registry()` 实测 |
| llm_request 条目里有啥 | `iteration / session_id / system_prompt_hash / tools_hash / ctx_hash_id`；**没有 messages、没有 tool_calls** | 本轮读真实 trace |

**实测纠偏（与上游设计稿冲突处）**：

1. M2 细则 §5 的三条试点锚点按 `tool: "Bash" / "Edit"` 写。
   本仓**没有这两个工具名**（真实名是 `shell` / `edit`），
   照抄草案会 0 命中——这正是「门禁绿 ≠ 无违规」的同类陷阱。
2. M2 细则与 v2 设计都假定 `rule_check.evidence.iter` 能与
   `tool_result.iter` 同迭代 join。实测生产 trace 的 `tool_result`
   用的是 `iteration`，且 trace 里**没有 tool_call 条目**——
   行为点的「请求侧」参数（tool + arguments）只在 event_log 与
   `_emit("tool_call", ...)` 的事件里，trace 侧只有「结果侧」。
3. 因此**归因 join 的主键不能只押在 trace 上**：必须能同时对
   trace（结果侧）与 event_log（请求侧）取数，否则「哪条规则在哪个行为点上
   起了作用」这个问题在 trace 单一来源下**答不出来**。

## 1. 三件仪表的职责边界

| 仪表 | 回答的问题 | 产出 | 不做 |
|---|---|---|---|
| ① locus 坐标系 | 「这条规则是哪个位点的哪一版？」 | `gene_id` + `text_sha256`（稳定、可 diff） | 不做运行时变异；不改 AGENTS.md / rules.md |
| ② 观测绑定 | 「这次会话里，这条规则在哪个行为点上被判定过？」 | `rule_check` 条目（`rule_id + iter + call_id + verdict`） | 不做阻断（regex 通道只记账） |
| ③ 归因 join | 「哪条规则起了作用？」 | 规则 → 行为点 → 分数 → 提案 的只读 join 报告 | 不做因果断言；多效性/上位性照实报 |

三者的依赖顺序即实现顺序：坐标系（①）是另两者的引用底座，
观测绑定（②）产出 join 的左半边，归因 join（③）把两边接上。

## 2. 仪表① · locus 坐标系

### 2.1 定位

**定义源**（AGENTS.md / .rules/rules.md）是**基因组的定义源**，
按裁决③「登记现状、只读可哈希」。因此坐标系是**索引层**：
不改物理位置、不回写源文件、只给每一段稳定身份。

### 2.2 数据形状

复用**已在库**的位点清单作为底稿（`src/agentnodes/kernel/evolution/gene-locus-manifest-20261206.json`），
不另造第二套编号：清单里的 `L0-P01…L0-P10` 与 `R-001…R-020`
**就是** `gene_id`；`content_sha256` 就是 **`text_sha256`**。
同一份事实、一个名字——这是「零平行账本」在坐标轴上的落法。

新增的只有**坐标**（能把 gene_id 变成可寻址、可校验的引用）：

```jsonc
{
  "gene_id": "R-002",
  "text_sha256": "f6e53199d66e…",     // 该 locus 段落的规范化文本哈希
  "source": ".rules/rules.md",
  "start_line": 33, "end_line": 59,
  "level": "MUST / 禁止直读",
  "status": "active",
  "version": 1
}
```

### 2.3 引用形态

`gene_id` 单独出现时**不足以定位版本**（目标变异后失配）。
因此坐标引用一律带哈希短前缀，即上游 v2 设计里已经写下的形态：

`rule:R-002@f6e53199`

**为什么不用内容快照**：快照造成双份真相，与 P5（单一中枢）冲突。
哈希短前缀既能在目标变异后立刻失配报警，又不复制正文。

### 2.4 层间引用（裁决点，明确记录）

共识文档 §7 第 2 项「层间引用用 ID 还是内容快照」尚未裁决。
本文按**上游 §7 的倾向**取 ID + 哈希短前缀（不是快照），
理由：§7 已写明「ID 会在目标变异后失配；快照造成双份真相，与 P5 冲突」，
两害相权下，带哈希的 ID 是唯一同时满足「可检测漂移」与「不复制正文」的形态。
**若用户裁决为快照，本模块只需换引用序列化那一层**，坐标本体不变。

### 2.5 落地形态

- **数据源**：位点清单 JSON（已入库，不改）。
- **代码**：新增 `src/agentnodes/kernel/evolution/locus_registry.py`
  （L3，与 `genome_version.py` 同带）——提供
  `resolve_gene_id(ref) / verify_text_sha256(gene_id, text) / list_loci()`。
- **只读**：本模块**不写任何文件**，只读清单 + 校验。

## 3. 仪表② · 观测绑定（rule_check）

### 3.1 落点：trace 与 event_log 各取一半

按上游「零平行账本」：会话内观测落 `trace.jsonl`，不新建存储。
但实测（上文纠偏 2/3）表明请求侧参数只在 event_log，
因此**同一个行为点必须两侧都能定位**：

| 半边 | 来源 | 有什么 | 缺什么 |
|---|---|---|---|
| 请求侧 | event_log（`tool_call` 事件） | tool + arguments + call_id + iter | — |
| 结果侧 | trace.jsonl（`tool_result`） | tool + call_id + `iteration` | arguments |

**join 主键**：`call_id`（两侧都有）。
**迭代键**：统一取 `iter`，由读取侧**归一化**
（trace 的 `iteration` → `iter`），不要求改生产写入点。
这条归一化是纯读侧适配，不动 loop 生命周期。

### 3.2 rule_check 条目形状

```jsonc
{
  "type": "rule_check",
  "rule_id": "R-002",
  "verdict": "complied",           // complied | violated | uncertain
  "channel": "regex",
  "recorded_by": "kernel/regex_hook",
  "evidence": {
    "iter": 7,                     // 归一化后的迭代号
    "call_id": "toolu_…",          // 与请求侧 join 的主键
    "span": "src/foo.py:12",
    "excerpt": "…"                 // ≤200 字符
  },
  "registry_sha256": "…"           // 坐标系集合指纹
}
```

### 3.3 锚点协议（采用 M2 细则，但按实测改写）

M2 细则的协议本身是对的（前件 + 后件、四态 verdict、未触发不落条），
**要改的是工具名与查表面**：

- 工具名改用真实名（`shell` / `edit` / `write`）。
- 查表面：请求侧事件带 `arguments`（Bash 命令在 arguments 里），
  结果侧 trace 只有 preview——**规则判定必须打在请求侧**，
  否则「commit message 是否中文」这类判定根本拿不到命令原文。
- 四态保留：`complied / violated / uncertain` +
  **「未触发不落 rule_check」**（把未触发记成 uncertain 会污染分母）。

### 3.4 校准（R-019 注入法）

每个锚点必须自带 positive / negative 样本，CI 重跑：
positive 必须报 `violated`，negative 必须不报。
**锚点未校准前，任何命中率数字不得引用**（M2 细则 §7 第 2 条）。

### 3.5 层与写入方

- 判定与写入在 **kernel 侧**（观测者 ≠ 被检方，理念七）；
  被检 agent 无写入口。
- 规则**只记账，不阻断**：regex 通道的结论用于表达谱统计；
  阻断仍由 script 门禁（batch_gate）负责。

## 4. 仪表③ · 归因 join

### 4.1 形态：纯只读 join，零新存储

`rule_check` × event_log × scorecard × `ProposalStore`
→ 按 `gene_id` 聚合的四段链路报告：

| 段 | join 键 | 数据源 |
|---|---|---|
| 规则 → 行为点 | `rule_id` + `call_id / iter` | rule_check ↔ event_log / trace |
| 行为点 → 分数 | `call_id` ↔ 评测运行的 trace 引用 | scorecard / eval run |
| 分数 → 提案 | `proposal_id` | `ProposalStore` 事件账本 |

### 4.2 报告必须区分三级置信（且 anchored 必须被核验过）

- **锚定到行为点**：`rule_check.evidence.call_id` **确实出现在已知行为点里**
  （event_log 的 `tool_call` / trace 的 `tool_result`）；
- **仅锚定到会话**：只有 `iter`，无 `call_id`；
- **未核验**：带了 `call_id`，但**查不到对应行为点**——单列，
  不计入 anchored。

报告里三者**分开计数**——混在一起就是「把粗粒度说成精确」。

**为什么必须有第三档（2026-12-06 修正）**：本设计初稿把「条目携带 call_id」
直接当作 anchored。实测该口径会把**不存在于任何事件**的 call_id 也算成精确归因
（构造一个 GHOST id 仍得 anchored=1）——那是「携带 ID」而非「证明已 join 到行为点」。
归因报告若据此宣称「这条规则在 X 点起了作用」，而 X 根本不存在，
报告就比没有更危险。**核验不上的必须单列。**

同口径还要核验**规则版本**：条目带的 `registry_sha256` 与当前坐标系指纹
不一致 → 记 `version_mismatch`（判定是在别的版本上做的）。

### 4.3 诚实边界（照抄上游，仍然有效）

1. 结论是**证据性**的，不是因果性的。
2. 一规则 → 多行为、多规则 → 一行为是常态（多效性 / 上位性），
   报告**不得写成单射**。
3. 表达 ≠ 遵守：`transcribed` 与 `enforced` 分开记。

## 5. 实施顺序与验收

| 步 | 交付 | 验收（机检） |
|---|---|---|
| A | locus_registry 模块 + 30 locus 只读登记 | 解析清单 30 条；`gene_id` 可解析；`text_sha256` 与清单逐条一致；**注入一条改哈希 → 校验必红** |
| B | rule_check 条目形状 + 归一化读取 | 用**真实 trace 样本**断言能读出 `call_id + iter`；请求侧与结果侧能 join 上；`hit_cap` 超限时告警而不记账 |
| C | 归因 join 报告 | 构造样本上跑通四段链路；三级置信分开计数；**GHOST call_id 必记 unverified 而非 anchored**；零表达规则能被列出 |

**A 步的「只读登记」**：把 30 个 locus 登记进坐标系，
**不修改** AGENTS.md / rules.md 一个字符（上游 §10 第 1 项已完成的盘点，
本步只是让它们**可寻址**）。清单漂移由既有 `--check` 负责。

## 6. 明确不做

- 不引入第三方配置库（§7）。
- 不把构造参数并进 settings（§7）。
- 不改外部 env 约定（§7）。
- 不重建 GraphEngine（§7）。
- 不做 knockout / Δeffect（M3 批次，本轮不做）。
- 不做 judge 通道（需 A4 校准）。
- 不把 regex 判定接进阻断路径。
- 不新增「规则」的第三套编号——沿用清单里的 `L0-Pxx / R-0xx`。

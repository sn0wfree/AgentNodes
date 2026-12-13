# Tier 0 真闸：让 30 个治理 locus 真正成为「不是提案靶面」（2026-12-13）

> **性质**：实施设计（施工方案）· **基线**：`refactor/session-lifecycle-kernel` @ `df65789c`
> **上游依据**：`docs/design/tier0-vs-30-loci-gap-20261210.md` §4（P0-1 映射表 / P0-2 真闸）
> **本轮范围**：只做上游 §4 的 P0-1 与 P0-2；P1-1 / P1-2 / P2-1 不在本轮。

---

## 1. 现状实测（本轮开工前逐条核对，不是印象）

| 事实 | 证据 |
|---|---|
| Tier 0 白名单只有 4 个组件名 | `src/agentnodes/kernel/evolution/genome_proposals.py:40`（`budget` / `stop_policy` / `state_machine` / `methodology`） |
| Tier 1 白名单只有 4 个组件名 | `genome_proposals.py:50`（`prompt` / `skill` / `tool_set` / `compaction`） |
| 提案入口按组件名判定，locus ID 不在白名单里 | `genome_proposals.py:213`（Tier 0 拒）、`genome_proposals.py:235`（非 Tier 1 一律拒） |
| 全仓唯一读 manifest `tier` 的地方只做数据传递 | `src/agentnodes/kernel/evolution/locus_registry.py:281`——`tier=str(raw.get("tier") or "")`，零判断 |
| 30 个 locus 全是 `tier="stable"`，2 个结构块是 `tier="meta"` | `src/agentnodes/kernel/evolution/gene-locus-manifest-20261206.json`（`counts.loci_total=30`） |
| 第二道闸只重复 Tier 0 判定 | `src/agentnodes/kernel/evolution/validation_gate.py:392` |

**结论**：`stable` 是**纯标签**。把 manifest 里某条 `tier` 从 `stable` 改成
`mutable`，系统行为零变化——因为没有任何代码对 `tier` 做判断。
「30 个 locus 全属稳定层」目前是**纸面保证**（与 R-011「门禁绿 ≠ 无违规」同型）。

---

## 2. 本轮改什么

### 2.1 P0-1 · locus ↔ target_component 映射表

**新模块**：`src/agentnodes/kernel/evolution/locus_targets.py`

- `LOCUS_TARGET_COMPONENT: dict[str, str]`——**判定源**，
  把清单里登记的每一个 locus 映射到它的提案靶面归属。
- 取值域：**`"frozen"`** 或**四个 Tier 1 组件名**（`prompt` / `skill` / `tool_set` / `compaction`）。
  - `"frozen"`＝该 locus 是治理文本本身（AGENTS.md 原则 / .rules 规则），
    **不是任何组件的提案靶面**。
  - Tier 1 组件名＝该 locus 归该组件管辖，其变更可经该组件的提案流程提出。
- **不新增第五个组件名**、**不把 locus ID 塞进 `target_component` 白名单**
  （上游 §5 明令）。

**为什么映射表放代码里、不进 manifest JSON**：

1. manifest 是 `scripts/dev/gene_locus_inventory.py` 从 AGENTS.md / rules.md **生成**的产物，
   往里塞人工分类字段＝在生成物里养一份手工账本；而该脚本的 `--check`
   只比对 `content_sha256` / `counts` / `source`，**不会**发现该字段被手改
   （R-011 同型盲区）。
2. 上游 §5 明写「不把 manifest 的 `tier` 字段当唯一真相——它是标签，
   真相应在提案入口的判定逻辑」。判定源必须是**提案入口读的那一份**。
3. 清单漂移已有专门闸（batch_gate 第 15 步 `gene_locus_inventory.py --check`）；
   映射表的漂移由**测试**兜（见 §4.3「无孤儿」用例），不需要再造一个生成器。

### 2.2 P0-2 · 让提案入口读映射，stable 一律以 TierViolation 拒绝

**改动点（两个，与 Tier 0 同构）**：

1. `GenomeProposal.new()`（`genome_proposals.py`）——**构造时**拒：
   `target_component` 命中映射表且归属为 `frozen` ⇒ 抛 `TierViolation`，
   错误信息明确说「该 locus 不是提案靶面」。
2. `ValidationGate.validate()`（`validation_gate.py`）——**野生对象**再拒一次
   （绕过 `new()` 的对象，例如从 DB 反序列化的旧数据），与现有 Tier 0 二次拒绝同位。

**判定读的是映射表，不是 manifest 的 `tier` 标签**——这是上游 §4 P0-2 给的
两个选项里能满足「注入测试」的那一个（原文：「或在 P0-1 的映射表里直接表达冻结，
不再依赖 manifest 的 `tier` 字段」）。

---

## 3. 逐条归类：30 条为什么全部是 `frozen`

上游 §4 P0-1 建议「`L0-P01..P10` + `L0-S02` → `frozen`；
`R-001..R-020` → 按内容归 `frozen` 或对应组件」。
**本轮实读了 20 条规则的全文**，逐条核对了两个内容域：

| 口径 | 实际内容域（证据） |
|---|---|
| Tier 1 四组件 | `prompt`＝角色提示词正文；`skill`＝技能包；`tool_set`＝工具白名单；`compaction`＝压缩配置四字段 |
| Tier 0 四组件 | `budget`＝BudgetLimits；`stop_policy`＝LoopConfig 停止字段；`state_machine`＝Ticket/Assignment 转移表；`methodology`＝`templates/.prompts/_common` 指纹 |
| 30 条 locus 的实际内容域 | 分层架构 / 配置读取入口 / 旧名降级 / 兼容层审计 / 目录名来源 / LLM 配置链 / 提交三件套 / LLM 替身入口 / 断言前提 / xfail / 门禁语义 / 文档纪律 / commit 纪律 / Loop 结构方案 / 接线对象退休 / fallback 出口网 / 并行隔离判定 / 安全断言形态 / 门禁注入法 / 死代码工序 |

**交集为空**：没有一条 locus 的内容落在 Tier 1 四组件的内容域里；
也没有一条落在 Tier 0 四类冻结值的载体里。
⇒ **30 条全部归 `frozen`**，另外 2 个结构块（L0-S01 / L0-S02）一并归 `frozen`
（上游点名了 L0-S02；L0-S01 同属 AGENTS.md 结构区块，一并覆盖）。

**与上游文档的差异（如实记录）**：上游写的是「`R-001..R-020` 按内容归
`frozen` 或对应组件」，本轮实读后**没有一条**能归到某个组件——
归类结果比上游建议更保守（全部 `frozen`）。这不是偷懒照抄：
判定依据是上面那张「内容域 vs 内容域」的对照表，每条规则都归了类。
结论与上游 §1.2「30 个 locus 语义上冻结（裁决③：定义源、登记现状）」一致。

**取值域保留 Tier 1 组件名**（今天 32 条全是 `frozen`）是有意的：
它让「闸可开」成为**结构性质**而不是硬编码——见 §4.2 的反向注入用例。

---

## 4. 验收（按上游 §4 P0-1 / P0-2 的验收原文）

### 4.1 提案入口拒绝（正向可观察）

对任一 stable locus 提提案 ⇒ `TierViolation`，错误信息包含
「该 locus 不是提案靶面」的明示（英文落法：`is not a proposal target`），
并带出 locus ID 与可提案组件清单。

### 4.2 注入法（R-019）：两条都要

1. **拒绝不靠标签**：把 manifest 里某条 locus 的 `tier` 改成 `mutable`
   （真实改文件、真加载、真断言标签确实变了），
   **提案该 locus 仍然被拒** ⇒ 拒绝不依赖 `tier` 标签。
2. **闸可开**：把映射表里某条 locus 的归属改成一个 Tier 1 组件，
   **提案该 locus 进入 gate**（不再是构造期拒绝）⇒ 闸是数据驱动的，不是写死的。

### 4.3 映射表无孤儿

- 映射表的键集合 **==** 清单登记的全部 locus ID（30 个 locus + 2 个结构块）：
  不多（无幽灵条目）、不少（无漏网条目）。
- 清单新增 locus 而映射表没跟上 ⇒ 该测试红（fail-closed：新 locus 仍会被拒，
  但测试会立刻报出来）。

### 4.4 既有行为不回归

- 非 Tier 1 的未知组件名仍然报 `unknown target_component`（既有断言不变）。
- Tier 1 组件提案仍然正常（正向前提，R-009）。

---

## 5. 明确不做

- 不新增第五个组件名；不把 30 个 locus 塞进 `TIER0_COMPONENTS`（上游 §5）。
- 不改 AGENTS.md / .rules/rules.md 任何字符（裁决③：登记现状）。
- 不改 manifest JSON、不改 `gene_locus_inventory.py`（理由见 §2.1）。
- 不做 P1-1（快照含治理文本）/ P1-2（Tier 0 值漂移闸）/ P2-1（三套口径归一）。
- **不留后门**：没有「绕过映射表的开关」，没有「按 manifest tier 放行」的分支。

---

## 6. 行为变更（发布说明要点）

本轮是**行为变更**：过去能落库的提案，如果 `target_component` 填的是 locus ID，
现在在构造期就会被拒。

- **受影响面**：`target_component` 取值必须是四个 Tier 1 组件名之一。
  仓库内所有提案构造点（`propose_genome_update` 工具 / `ProposalService.create` /
  `default_policy`）都经 `GenomeProposal.new()`，因此**统一**在入口被拒。
- **实测**：全仓 `target_component` 的取值来源里没有任何 locus ID
  ⇒ 无既有提案被此变更打断（证据见 §7 实测回填）。

---


## 7. 实测回填（施工后回填）

> 基线：主分支 `refactor/session-lifecycle-kernel` @ `df65789c`
> （本分支起点；工作树原基线落后 30 个提交，已 `git merge --ff-only` 对齐后再开工）。
> 环境：本机 Python 3.13（pytest）+ Python 3.12（arch 门禁），`-n 8 --dist loadgroup`。

| 项 | 实测 |
|---|---|
| 全量 pytest | **10180 passed / 190 skipped / 13 xfailed / 0 failed**（137.19s） |
| 基线同环境对照 | 10133 passed / 190 skipped / 13 xfailed / 0 failed（收集 10336）⇒ 本轮 **净增 47 条**（= 新增用例数），**0 失败** |
| batch_gate.cmd | **ALL GREEN**（19/19 步全绿） |
| ruff check src tests | All checks passed |
| 体量数字回写 | L3 241 文件 / 58,997 行；合计 485 文件 / 108,638 行（架构图 + 框架文档 md/HTML 已按实测回写） |
| doc 代码引用门禁 | 新增漂移 0（顺带订正 `gene-system-memory-20261205.md` 一处被本轮改动推走的行号引用） |

**与预计的差异**：无。映射表 32 条全 frozen、提案入口与 gate 两处拒绝、
两条注入（标签改 mutable 仍拒 / 映射放行则进 gate）、无孤儿判据，
均按上游 §4 P0-1 / P0-2 的验收原文落地。

**本轮未做（上游 §4 的其余项）**：P1-1 快照含治理文本、P1-2 Tier 0 值漂移闸、
P2-1 三套口径归一——均不在本轮范围。

### 7.1 验收期遇到的既有红项（非本轮引入）

全量跑批里出现过一次 `tests/test_gene_compaction_status.py::test_cli_accepts_old_alias_and_keeps_both` 失败，同一棵树重跑即绿（三次跑批：绿 / 红 / 绿）。**根因与本轮无关**：

- `interfaces/cli/__init__.py` 的 `_ALIAS_WARNED` 是**进程级「告警一次」集合**；
- `tests/test_gene_compaction_status.py` 断言 stderr 里出现 `[deprecated]`，
  但该文件**不清空**这个进程级集合；
- `tests/test_cli_command_surface.py::TestPlatformArg::test_alias_still_works`
  会先消费掉 `--workspace` 的告警名额（两个文件按字母序排在同一 worker 时）。

确定性复现（同一进程内先跑前者）：

```
pytest tests/test_cli_command_surface.py::TestPlatformArg::test_alias_still_works \
       tests/test_gene_compaction_status.py::test_cli_accepts_old_alias_and_keeps_both
→ 1 failed, 1 passed（assert '[deprecated]' in ''）
```

**归属**：CLI 别名告警那一条线的**跨文件测试隔离**问题（两文件都不在本轮改动面，
本轮 diff 只动 `kernel/evolution/` 与 docs）。**未修**——按「只动自己这条线」的要求
留给该线负责人；最小修法是给 `test_gene_compaction_status.py` 补一个与
`test_cli_an_prefix.py::_reset_alias_warnings` 同形的清空 fixture。

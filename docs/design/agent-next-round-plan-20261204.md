# 全项目梳理与下一轮规划（2026-12-04）

> **本文只规划，不施工**。诉求原文：「再次梳理本项目所有代码，跟以前的计划和规划进行对比，
> 看看还差什么需要进一步分析和规划，然后需要考虑优化并复用代码，删除不必要的代码，先规划」。
>
> **纪律**：所有数字是**本机实测**（Windows / Python 3.13 / 12 核 / `refactor/session-lifecycle-kernel`）；
> 每条「已完成」都给出**可复核的证据**；每条「还差什么」都指明**缺的是证据还是缺的是决定**。

---

## 1. 现状快照（门禁口径）

### 1.1 体量（`scripts/dev/codebase_stats.py`，与 `check_framework_numbers.py` 同口径）

| 层 | 目录 | 文件 | 行数 |
|---|---|---:|---:|
| L1 | `interfaces/` | 121 | 22,906 |
| L2 | `apps/` | 51 | 11,860 |
| L3 | `kernel/` | 233 | 54,270 |
| L4 | `foundation/` | 66 | 12,355 |
| — | **合计** | **471** | **101,391** |
| — | 层外 | 2 | 114 |

> 上表是**工作区**口径：含并行会话**未提交**的 `src/` 改动（实测比 HEAD 多 **+107 行**：
> L2 +6 / L3 +101）。HEAD 口径为 **471 文件 / 101,284 行**（L2 11,854 · L3 54,169）。
> `apps/` 的 11,860 = 7 个具名子目录 10,646 + 根下 5 个散文件 1,214
> （`goal_tools.py` 582 · `capabilities.py` 255 · `workspace_setup.py` 168 ·
> `data_store_registry.py` 99 · `__init__.py` 110）。

### 1.2 测试与工具面

| 项 | 实测 |
|---|---|
| 测试 | 600 文件 / 9,185 用例（`--collect-only` 实测，`455afd63` 口径；8,995 passed + 188 skipped + 2 xfailed）|
| 全量墙钟 | 串行 460.4s（重建后的基线）；本地 `-n 12` 约 120s |
| 工具面 | **21 个工具 / 2,449 tokens**（本机口径；干净环境 20 个 —— 见 §3.4）|

---

## 2. 旧计划 × 现状 对照表

按 `docs/INDEX.md` 的**计划族**归类（「收官 / 在途 / 未启动 / 被新证据取代」）。

| # | 计划族 | 代表文档 | 状态 | 证据 | 还差什么 |
|---|---|---|---|---|---|
| 1 | **六阶段路线图** | `agent-spine-roadmap-20261202.md` | 阶段 1 **收官** · 阶段 2 **收官** · 阶段 3 **在途** · 阶段 4/5/6 **未启动** | 阶段 1：`47f57b40` 真机验收 PASS；阶段 2：计划 §「阶段 2 全部完成」+ 批 0–4 提交 | **阶段 4/5/6 没有详细计划、也没有基线**（路线图只给了退出条件）——见 §3.1 |
| 2 | 阶段 2 执行计划 | `agent-stage2-execution-plan-20261204.md` | **收官** | 批 0–4 已提交（S6 退役 legacy 于 `ea0a41c7` 同日执行）| — |
| 3 | 阶段 3 工具面 | `agent-stage3-tool-surface-plan-20261204.md` | **在途**（§9 重排已取代 §4）| 批 0/1 已落地；批 1′-0（eval 契约门）已落地 | 批 1′ 主体（命名空间对齐）· 批 2′（生产接线）· 批 3′（工具卡+检索）——三项**都被 §4.2 的裁决卡住** |
| 4 | 减法路线图 v2 | `subtraction-roadmap-v2-20261105.md` | 批次 1–3 **收官**；4/5/6 **结构上已完成、逐批落地证据未定位**；7 **未做**；8/9 **已完成** | 4/5/6：`apps/` 已无 `backtest`/`data_source`/`builtin_tools`；8：`ea0a41c7` evolution 归位内核；9：`fd829bc6` 包名 `strategy_research → agentnodes` | ① 批次 4/5/6 的**提交级落地证据**没定位到（git log 关键词被其它「批次」编号淹没）② **批次 7 未做**：仓根 `templates/` 仍有 37 个文件（`.skills` 26 + `templates` 5 + `workflows` 4）③ 文档 §0 基线**过期**：写「L2 16,284 行 / 75 文件」，现为 **11,860 / 51** |
| 5 | 覆盖率两轮 | `test-coverage-audit-and-plan-20261203.md`、`test-round2-execution-plan-20261204.md` | **收官** | 第一轮 7 批 + 第二轮 8 批全部执行；四档 A 92.9 / B 87.1 / C 91.9 / H 86.1 / 合计 89.1 | B（研究域）· H（兜底）**未达 90% 目标线**（已知缺口，非回归）|
| 6 | 代码质量审计 | `code-quality-audit-20261204.md`（**并行会话，未跟踪在制**）| **在途** | 已执行：P1-1（ruff C901 入门禁，锚 14 只拦增长）· P1-5（单轮 LLMConfig 加载收敛到 1 次）· P1-4（`AgentLoop.__init__` 301→135 行）· P2-1/2/3 修补 · P1-3 的**测试锚迁移**（16 处） | ① **≈301 行 DEPRECATED 生产代码仍未删**（锚已迁完，只差确认）② **P1-2 shell 结构防御**未做（需独立绕过测试集）③ **44 参数 → 参数对象**未做（129 个构造点，需单独批次） |
| 7 | 测试套件分析 | `test-suite-analysis-20261204.md` | **收官** | 画像 + 三轴归类 + 4 处热点修复（−35.2s）+ 分片成本模型重建（599/599 全覆盖）| 该文档 §8 的 5 项待裁决 + §8.1 的工具面漂移与已知偶发项 |
| 8 | m2/m3 能力清单 | `m2-*.md`、`m3*.md` | **收官** | m2 四批（基线/快速修复/取消/持久化/令牌）· m3 四批（工具/文件编辑/复盘/图片输入）| m3-d（图片输入 D3）**待验收**；A8–A11 属阶段 6 |
| 9 | frontend 族 | `frontend-*.md`、`ui-*.md` | **在途**（多份未提交）| 已有 P0 落地记录 | 3 份未跟踪文档（`frontend-ui-optimization-proposal`、`ui-zcode-comparison`、`ui-agent-market-research`）**未进索引、未提交** |
| 10 | 能力补齐计划 | `agent-capability-gap-closure-plan-20261128/29.md` | **未跟踪在制** | 两版并存（11-29 为复审版）| 未进索引；与阶段 3 的 `toolset` 接线有交叉 |

### 2.1 一句话结论

**四个阶段的「做」已经做完了（阶段 1、2、覆盖率两轮、质量审计的执行部分），
剩下的全是三类东西：① 缺证据的收尾（减法批次 4/5/6 的落地证据、批次 7）、
② 卡在裁决上的（阶段 3 的 4 项、D1 ≈301 行删除的确认）、
③ 完全没开始的（阶段 4/5/6 的详细计划）。**

---

## 3. 需进一步分析清单（缺的是「证据」还是缺的是「决定」）

> 这一节直接回答「还差什么需要进一步分析和规划」。

### 3.1 阶段 4/5/6 —— 只有退出条件，没有计划，也没有基线（**缺证据**）

六阶段路线图给了可判定的退出条件（阶段 4：上下文三要素可测 / 记忆写入端 scope·时效·否定 /
召回有过滤与基线），但仓内**没有任何一份阶段 4 的现状盘点**：
`context-breakdown-ring-r014`、`context-usage-unify-plan`、`b23-context-crossing` 等 6 份
都是**局部机制**的设计，不构成「阶段 4 的差距 → 批次」这一步。

⇒ **要做的分析**：按阶段 4 的三条退出条件，逐条量当前达成度（哪些已有、哪些没量过），
产出与阶段 3 同形的「现状基线 → 批次表」。

### 3.2 参数对象化 —— 只覆盖了 `AgentLoop`（**缺分析**）

审计的 P1-4 只处理了 `AgentLoop.__init__`（拆成 5 个 `_init_*`，**签名仍是 45 参数**）。
本次扫描全仓 **≥10 参数的函数 12 个**：

| 参数数 | 位置 |
|---:|---|
| 45 | `kernel/agent/loop/core.py:423 __init__` |
| 23 | `kernel/gateway/session_controller.py:115 __init__` |
| 20 | `kernel/agent/factory/chat_loop.py:81 build_chat_agent_loop` |
| 19 | `kernel/gateway/gateway.py:49 __init__` |
| 18 | `kernel/agent/factory/role_factory.py:182 run_agent_via_llm` |
| 17 | `kernel/agent/factory/role_factory.py:86 build_agent_loop` |
| 16 | `interfaces/api/routers/chat.py:527 _send_via_gateway` |
| 15 | `apps/goal/store.py:358 replace_goal` · `kernel/gateway/entry_adapters.py:33 api_chat_request` · `kernel/agent/tools/context.py:16 build_tool_context` |
| 14 | `kernel/agent/strategy/factory.py:120 __init__` |
| 13 | `kernel/workflow/graph_compiler.py:70 __init__` |

审计给的第一步是「**先按职责分组统计真实共现率**（哪些参数总是一起传），不要凭直觉分组」——
**这一步从未做过**。⇒ 要做的分析：12 个函数的参数共现矩阵。

### 3.3 shell 提权绕过 —— 形态已列出，测试集未建（**缺证据**）

审计 P1-2 列了 5 类可绕过形态（`sudo  echo` 双空格 / `env sudo` / `bash -c 'sudo'` /
`$(printf sudo)` / `python -c "shutil.rmtree"`），但**没有对应的「注入违规 → 门禁红」测试集**
（仓库既有做法见 R-019：改一个测试文件 → 跑 → 恢复 → 确认 rc≠0）。
⇒ 要做的分析：把这 5 类形态写成**会失败的断言**，先让它们红，再改实现。

### 3.4 工具面基线随环境漂移（**缺决定**）

`pymupdf` 未在 `pyproject.toml` 声明 + 代码用已废弃的 `fitz` 别名
⇒ 干净环境（CI 按 `.[dev,api]` 装）注册面是 **20 个工具**（本地实测：拦截
`fitz`/`pymupdf` 导入后重建注册表，差集恰为 `read_document`，该工具占 90 tokens）。
⇒ **降幅比例仍成立**（前后对照必在同一环境），**绝对基线不成立**。
⇒ 要做的决定：声明依赖 + 改用 `import pymupdf`（已存为建议卡）。

### 3.5 阶段 3 的 4 项待裁决（**缺决定**，详见 `agent-stage3-tool-surface-plan` §9.4）

命名空间对齐 · 11 条引用不存在工具的任务怎么办 · `role_factory` 4 个角色是否补齐 ·
`toolset` 的生产入口挂哪儿。⇒ **这 4 项不裁决，阶段 3 的批 1′/2′/3′ 都不能开工。**

### 3.6 减法批次 4/5/6 的落地证据（**缺证据**）

结构上已完成（`apps/` 已无对应目录），但**提交级证据没定位到**。
⇒ 要做的分析：按文件路径反查提交历史（如 `git log --diff-filter=D -- 'src/agentnodes/apps/backtest'`），
拿到可复核的落地记录，并**更新路线图 v2 §0 的过期基线**（16,284 行 / 75 文件 → 11,860 / 51）。

---

## 4. 三线工作清单（优化 / 复用 / 删除）

> 每条都给出**证据**、**风险**、**与其它线的关系**。删除一律是**末位工序**（R-020）。

### 4.1 删除线

| # | 候选 | 规模 | 证据 | 状态 / 阻塞 |
|---|---|---|---|---|
| **D1** | `interfaces/api/routers/chat.py` 三处 DEPRECATED 区块 | **≈301 行**（`_install_answer_persister`+`_persist_answer` 49 行 + `_install_chat_event_bridge` 252 行）| `chat.py:493/552/648` 注释自述「生产零调用；**下一版本删除**」；测试锚已由并行会话迁到 `apps/chat/send_turn.py`（16 处）| ✅ **已做**（`e1271e89` 主体 → `f86d180a` 删除 → `abc5f593` 数字同步，R-020 两提交）。**实测**：删 301 行（`_install_answer_persister`+`_persist_answer` 49 行 + `_install_chat_event_bridge` 252 行），`chat.py` 1219 → **918** 行；C901 **14 → 12**（删掉的 `_install_chat_event_bridge` 43 正是原最高项，新最高 35 = `send_turn._event_bridge`）；nodeid 差分（`e1271e89` vs `f86d180a` 干净树实测）= **删除 0 / 新增 3**（R-015 第 4 项的审计用例）。⚠️ 第三处 `_send_via_gateway`（`:527`，16 参数）**仍被 `send_async`/`send_sync` 调用 ⇒ 不可删**——其 DEPRECATED 文案已改写为「不在 D1 范围内，待入口改走 `apps/chat.send_turn` 后再删」 |
| **D2** | `kernel/workflow/orchestrate_guard.py` | **30 行** | 纯兼容壳（实现已下沉 `kernel/agent/guards/text_guard.py`），注释自述「**本文件择期删除**（随 U6 之后的清理批，需满足 R-015 四项）」| ✅ **7 个零入边模块里唯一经核验的真候选**（**已做**：`65229a0d` 主体 + `077975bb` 删除，R-015 四项已核：规范已定 / 接线已完成（`service.py::_run_with_guard` 走新路径）/ 绝对值断言齐 / 审计可独立发现）。其余 6 个都**活着**：`run_evals.py`=CI eval-sim 入口 · `_isolation_worker.py`=spawn worker（`isolation.py:98`）· `admin_users.py`=函数内 import（`app.py:305`）· `quant_prompts.py`=动态 import（`agent_plugins/__init__.py:43`）· `swebench_to_golden.py`=独立脚本 · `rsi.py`=字符串注册（`cli/commands/registry.py:194`）|
| **D3** | 仓根 `templates/` | 37 文件（`.skills` 26 + `templates` 5 + `workflows` 4）| 减法路线图 v2 **批次 7 未做**（该族其余批次均已落地）| ⏸ 未启动；需先定「技能/模板的归属」|
| **D4** | 量化工具实现（3,091 行 / 21 工具）| 3,091 行 | `apps/agent_plugins/quant.py::PENDING_TOOLS` 显式清单 + 恢复锚 `9e2432de^`；当前它们**不在注册面内**（本地实测 21 个工具里没有）| ⏸ 与 §3.5 第 2 项裁决绑定（恢复 vs 重锚 vs 不评）|

### 4.2 复用线

| # | 候选 | 证据 | 风险 / 前提 |
|---|---|---|---|
| **R1** | 323 组跨文件重复块（≥6 行，出现在 ≥2 文件）| 本次 AST+MD5 扫描（473 个 .py）；其中 2 组出现在 4 个文件、14 组出现在 3 个文件 | ⛔ **只是线索，不是指标**。唯一被人工复核过的（deepseek ↔ siliconflow 36 处）**已被反证**：两者已配置驱动，Python 侧只剩装配 + 3 个常量，抽基类会重演 R-014 记录的「抽象空转」。⇒ 须先做**语义聚类 + 人工判定**，禁止按数量抽基类 |
| **R2** | 12 个 ≥10 参数函数 → 参数对象 | §3.2 表 | ⛔ 前置是**参数共现分析**（从未做过）。且「44 参数 → 参数对象」被审计明确列为**需单独批次**（129 个构造点，一次性迁移违反 R-011 逐文件复核纪律）|
| **R3** | 单轮 LLMConfig 重复加载 | 并行会话 P1-5 **已收敛到 1 次/轮**（`SendTurnDeps.llm_config` 透传 + 2 条计数回归测试）| ✅ 已完成 —— 本轮**不需要再做**，登记为已收口 |

### 4.3 优化线

| # | 候选 | 证据 | 风险 / 前提 |
|---|---|---|---|
| **O1** | C901 14 → 0 | 门禁已接（`check_complexity_baseline.py` + `complexity_anchor.json`，锚 14 **只拦增长**）；top3：`chat.py _install_chat_event_bridge` 43 · `send_turn.py _event_bridge` 35 · `loop/engine.py run_stream` 24 | ⚠️ O1 的头号目标 `_install_chat_event_bridge` **正是 D1 要删的 252 行** ⇒ **先做 D1，复杂度自然降 2 处**，不必手改 |
| **O2** | 大文件拆解 | `kernel/session/service.py` 1,980 行 · `apps/goal/store.py` 1,809 · `kernel/agent/loop/core.py` 1,745 · `interfaces/api/routers/chat.py` 1,219 · `kernel/evolution/validation_gate.py` 1,117 | ⚠️ `chat.py` 的 1,219 行里 301 行是 D1 的死代码 ⇒ 拆解前先做 D1 |
| **O3** | 每用例固定开销（11 个 autouse fixture）| 未量化 | ⛔ 本仓已知的顺序敏感性来源（`known-test-defects-20261104.md`）⇒ 先**量一次「空测试」的 fixture 成本**再决定动不动 |
| **O4** | 分片均衡 | 成本模型已重建（599/599 全覆盖，均衡度 max/mean **1.00**，旧模型 1.35）| ✅ 已完成 |

---

## 5. 建议的执行顺序（下一轮）

```
第 0 步  裁决三件事（不裁决则后面全停）
        ① 阶段 3 的 §3.5 四项 → 解锁批 1′/2′/3′
        ② D1 的 ≈301 行删除确认 → 解锁 O1/O2 的头号目标
        ③ 减法批次 4/5/6 的证据补齐 + 路线图 v2 §0 基线刷新（纯文档）
第 1 步  D1 删除（≈301 行，锚已迁完）→ 单独 commit → 全量 + 门禁 + 架构图同步
           ⚠️ **本轮暂缓**：提交树里 HEAD 版 5 个测试仍调 chat_router._install_*，
              迁移版在并行会话未跟踪的 tests/bridge_anchor.py ⇒ 等其落地再执行（主体→删除两提交）
第 2 步  D2 删除（30 行兼容壳）→ 单独 commit　　✅ **已做**（65229a0d / 077975bb）
第 3 步  O1 拆 top3 剩余复杂度（chat.py 删完后只剩 2 处）→ 逐个 commit
第 4 步  §3.1 阶段 4 的现状盘点 → 产出「阶段 4 批次表」（这是新的规划，不是施工）
第 5 步  §3.2 参数共现分析 → 再决定参数对象化的批次切分
第 6 步  §3.3 shell 绕过测试集 → 补齐 R-019 式的「注入即红」
```

### 5.1 每一步的可执行细节

> 每步统一形态：**改什么 → 跑什么 → 什么算做完 → 提交边界**。
> 「提交边界」是 R-020 的要求：涉及删除的步骤必须**主体与删除分两个 commit**。

#### 第 0 步 · 裁决（无代码改动）

> **✅ 已裁决（2026-12-04，维护者）**：① 阶段 3 命名空间对齐 = **甲 + 乙 并行**（映射表**不进** `resolve_toolset` 默认路径；47 条任务逐条改 `TOOLSETS` 名）；② 11 条量化工具任务 = **丙「本仓不评」**（**实测 8 条任务 / 11 次出现**）；③ 删除线 = **甲（D1 + D2 都做）**；④ 额外授权 = **G2 + G3 可做**（git first / doc first）。
> 书面裁决已回填 `agent-stage3-tool-surface-plan` §9.4.1（口径与施工要点逐条对应），落地结果见 **§9.4.2**（**判据 2「成功率不下降」仍未满足** —— 同集基线需 provider 凭据才能重建）。
>
> **本轮落地状态**：① 阶段 3 批 1′ = ✅ 已做（`6e8f622d`，映射表后迁至 `src/agentnodes/evals/toolset_aliases.py`，见 `99ef49ef`）· ② D2 = ✅ 已做（`65229a0d` / `077975bb`）· ③ D1 = ✅ **已做**（`e1271e89` 主体 → `f86d180a` 删除 → `abc5f593` 数字同步；-301 行，C901 14→12，nodeid 删除 0/新增 3）· ④ G2+G3 = ✅ 已做（`3376de7c`，35 份归档 + 22 行映射表总览，断链增量 0）· 分片基线补条 = ✅ 已做。
>
> **⚠️ 留给并行会话的必做项（体量数字会被覆盖）**：本轮派生的层体量数字是 **L1 121 文件/22,610 行 · L2 51 文件/11,854 行 · L3 233 文件/54,277 行 · 合计 471 文件/101,096 行**（D1 删 301 行后的当前 HEAD 口径，干净 worktree 实测 `check_framework_numbers` 全 [OK]）。
> 本轮已把并行会话**工作树**里那三份数字文件（`docs/design/framework-and-principles-v1.2.md`、`docs/框架与理念 · v1.2.html`、`docs/architecture-diagram.html`）的旧值（101,499 等）**就地校正**为当前正确值（只改数字，保留其在途的链接修正等编辑）⇒ 这三份现在是干净的。
> 但并行会话的 `src/` 在途改动（`kernel/session/service.py`、`kernel/agent/loop/core.py`、`evals/run_evals*.py`、`apps/goal/completion_strategy.py`）会让实际值继续漂移 ⇒
> **并行会话提交前必须重跑 `python scripts/arch/sync_architecture_diagram.py --write` 并同步 `framework-and-principles-v1.2.md` 与 `框架与理念 · v1.2.html` 的层体量表**，否则提交树会红在 `check_framework_numbers` 与 `test_framework_numbers_real_repo_consistent`。

| 项 | 内容 |
|---|---|
| 改什么 | 不改代码。产出两件东西：① §3.5 四项的**书面裁决**（回填 `agent-stage3-tool-surface-plan` §9.4 的表格）；② 减法批次 4/5/6 的**提交级落地证据**（`git log --diff-filter=D -- 'src/agentnodes/apps/<域>'` 等），回填 `subtraction-roadmap-v2` §0 的过期基线（16,284 行/75 文件 → 11,860/51）|
| 跑什么 | `git log --oneline --diff-filter=D -- 'src/agentnodes/apps/<域>'`；`scripts/dev/codebase_stats.py --json` |
| 什么算做完 | §3.5 的 4 行各有明确选项与理由；减法路线的 4 个批次各有可点开的提交号 |
| 提交边界 | 纯文档，1 个 commit（只动 `docs/design/` 下的规划文档）|

#### 第 1 步 · D1 删除 `chat.py` 三处 DEPRECATED（≈301 行）

| 项 | 内容 |
|---|---|
| 改什么 | 删 `interfaces/api/routers/chat.py` 的 `_install_answer_persister` + `_persist_answer`（:478-526）与 `_install_chat_event_bridge` 及其 4 个闭包（:625-876）。**⚠️ 不动 `_send_via_gateway`（:527）**——它仍被 `send_async`/`send_sync` 调用 |
| 跑什么 | 全量 `pytest tests -n 12 --dist loadgroup` → `scripts\batch_gate.cmd` → `python scripts/arch/sync_architecture_diagram.py --write` + `check_framework_numbers.py` |
| 什么算做完 | **collected nodeid 集合零增零减**（与 D1 前**同一 commit** 的基线做 nodeid 差分，不用绝对数——当日增删测试文件会让总数漂移，实测 9,179→9,185 全部来自新增文件/用例，零删除）；C901 少 2 处；`chat.py` 1219 → 约 918 行；门禁 ALL GREEN |
| **实测结果（2026-12-04）· 判据偏离已显式记录** | nodeid 差分（`e1271e89` vs `f86d180a`，干净树 `pytest --collect-only -q` 差分）= **删除 0 个 / 新增 3 个** ⇒ **「零删」成立**（无测试被删、覆盖率不减），但**「零增」不成立**：3 个新增 nodeid 全部是 R-015 第 4 项要求的 D1 审计用例（`tests/test_chat_deprecated_removed.py`：router 不再暴露被删属性 / 活接缝仍在 / AST 扫 `src/` 全树无残留引用）。唯一替代是删掉审计用例——那会牺牲 R-015 第 4 项，故**保留并在此记账**。C901 14 → 12 ✓；`chat.py` 1219 → 918 ✓；门禁 ALL GREEN ✓（`abc5f593` 后实测） |
| 提交边界 | **2 个 commit**：先迁剩余引用（若还有）+ 全量绿，再单独一个 commit 删主体。删除后**立即**重跑全量 + 门禁 |

#### 第 2 步 · D2 删除 `orchestrate_guard.py` 兼容壳（30 行）

| 项 | 内容 |
|---|---|
| 改什么 | 删 `kernel/workflow/orchestrate_guard.py`（纯 re-export，实现已在 `kernel/agent/guards/text_guard.py`）。**先过 R-015 四项**：① 规范已定（`text_guard.py` 是唯一定义源）② 接线已完成（`service.py::_run_with_guard` 走新路径）③ 有绝对值断言的完整测试 ④ 审计/诊断能独立发现「还有人在依赖它」（本文件自带 docstring 即是诊断面） |
| 跑什么 | 同第 1 步；另加 `grep -rn "orchestrate_guard" src tests scripts` 确认零入边（**含字符串引用**——`kernel/workflow/__init__.py` 与 `service.py:1419` 的注释里提到它）|
| 什么算做完 | 零入边（含注释级引用已清理或已标注）；全量绿；门禁 ALL GREEN |
| 提交边界 | 单独 1 个 commit（纯删除，30 行，风险低）|

#### 第 3 步 · O1 拆剩余圈复杂度

| 项 | 内容 |
|---|---|
| 改什么 | 第 1 步后 C901 应剩 2 处（`send_turn.py::_event_bridge` 35 · `loop/engine.py::run_stream` 24）。按「事件类型分派表」与「先拆 `_run_stream_iteration`」拆，**每个函数一个 commit** |
| 跑什么 | 每改一处：定向用例 → 全量 → 门禁。`ruff check src --statistics` 确认 C901 计数下降；`complexity_anchor.json` **下调**（门禁只拦增长，见 `check_complexity_baseline.py`）|
| 什么算做完 | C901 = 0；锚下调到 0；全量绿 |
| 提交边界 | 逐函数分 commit（无删除，风险中等）|

#### 第 4 步 · 阶段 4 现状盘点（**只出规划，不改代码**）

| 项 | 内容 |
|---|---|
| 改什么 | 新增 `docs/design/agent-stage4-plan-20261204.md`：① 按阶段 4 的三条退出条件（上下文三要素可测 / 记忆写入端 scope·时效·否定 / 召回有过滤与基线）逐条量当前达成度 ② 缺口 → 批次表 ③ 每批的退出条件 |
| 跑什么 | `scripts/dev/codebase_stats.py`；`pytest --cov=agentnodes` 看上下文/记忆相关模块的未覆盖行；`grep` 现状盘点 |
| 什么算做完 | 阶段 4 的**基线数字**与**批次表**都落纸；每条退出条件可判定 |
| 提交边界 | 纯文档，1 个 commit |

#### 第 5 步 · 参数共现分析（**只出数据，不改代码**）

| 项 | 内容 |
|---|---|
| 改什么 | 对 §3.2 的 12 个 ≥10 参数函数，跑**参数共现矩阵**（哪些参数总是一起传、哪些总是一起缺）→ 产出分组建议（不是直接改签名）|
| 跑什么 | AST 扫 129 个构造点（src 6 + tests 123）统计参数共现；结果写成矩阵表 |
| 什么算做完 | 12 个函数各有共现数据与「建议分组」；能据此判断哪些函数值得参数对象化、哪些不值得 |
| 提交边界 | 纯文档，1 个 commit（**不改任何签名**——签名迁移是另一批，需单独批次）|

#### 第 6 步 · shell 绕过测试集

| 项 | 内容 |
|---|---|
| 改什么 | 先在 `tests/test_permission_real_shapes.py`（已有 13 条真实形态）补 §3.3 的 5 类绕过用例，**先让它们红**；再改 `kernel/permission/schema.py` / `shell_tools.py`（归一化命令结构 + 补规则）|
| 跑什么 | 定向 `pytest tests/test_permission_real_shapes.py -q`；全量；门禁 |
| 什么算做完 | 5 类绕过形态**先红后绿**（R-019 的注入法验证）；无 OS 沙箱的边界在文档里说清 |
| 提交边界 | 2 个 commit：① 只加测试（红）② 改实现（绿）。**顺序不可颠倒** |

### 5.2 一页纸：谁在等谁

```
裁决(0) ──┬─→ D1(1) ──→ O1(3)
          ├─→ 阶段4盘点(4) ──→ 阶段4批次表（新的施工计划）
          ├─→ 参数共现(5) ──→ 参数对象化批次（新计划）
          └─→ shell绕过集(6)
D2(2) ──→ O1(3) 的剩余部分
```

**并行窗口**：本轮**零 `src/` 改动**。并行会话正在改 `kernel/agent/loop/core.py`、
`kernel/session/service.py`、`kernel/session/state/event_store.py`、
`apps/goal/completion_strategy.py`、`evals/run_evals*.py` + 6 个测试 + 2 份框架文档
+ `docs/architecture-diagram.html` + `.gitignore` ⇒ 本计划的所有**施工**步骤都排在其后。

---

## 6. 两张已启动的建议卡的现状（不再重复施工）

| 卡 | 状态 |
|---|---|
| CI eval-sim job 路径失效 | ✅ **已解决**（并行会话提交 `82fa6abc`：`evals/run_evals.py` → `src/agentnodes/evals/run_evals.py`；nightly 的 3 处路径由 `2bcba806` 一并修正）|
| eval 运行器 workspace 默认落进包目录 | ✅ **修法已在并行会话工作区**（`_repo_root()` 按目录结构定位 + `_default_workspace()`；实测默认值已是仓库根的 `evals/_ws`）。本计划不重复施工，等其提交 |

---

## 7. 诚实边界

- 体量与文件数取自**门禁口径**（`layer_matrix.resolve_layer` + `read_text().splitlines()`），
  与 `check_framework_numbers.py` 一致；含并行会话工作区未提交的 `src/` 改动。
- 「已完成」的判定依据是**提交与文档执行记录**，不是「代码看起来在」。
- 323 组重复块、12 个高参数函数、7 个零入边模块都是**扫描线索**；
  本文的删除候选**逐个经人工核验**（其余 6 个零入边模块已证活）。
- 本文**不含任何未经核验的删除建议**；D1 的 ≈301 行删除仍需维护者确认（锚已迁完）。
- 阶段 4/5/6 的差距**尚未量化**——本文只指出「这一步缺失」，不预设结论。

---

## 8. 第二轮（2026-12-05）：架构升级执行计划

> 本节是 §1-§7（2026-12-04 轮）之后的下一轮。§1-§7 保留原貌不回改；本节是**实施设计**（R-012 Doc First）：先落文档，再施工，每批完成后回填实测（§8.8）。
>
> **证据来源**：本轮派了 4 个**只读勘察子代理**（不写文件、不提交），结论逐条复核后写进本节；标「我复核」的段落是我本人一手核实的代码/实测。

### 8.1 现状实测（本轮起点）

| 项 | 实测值 | 出处 |
|---|---|---|
| C901 复杂度债 | **12 处**（D1 删死代码前 14） | `ruff check --select C901 --output-format concise src`（干净 worktree 实测） |
| 12 处的分布 | `send_turn._event_bridge` 35 · `send_turn` 18 · `loop/engine.run_stream` 24 · `loop/tools._execute_tool_call_core` 17 · `legacy_audit._code_lines_in_templates` 20 · `legacy_audit._scan_file` 25 · `breakdown.estimate_context_breakdown` 24 · `gateway.recover` 19 · `session_controller._execute` 21 · `config_hub._coerce` 17 · `graph_engine._run_fanout_t2` 21 · `fanout.build_fanout_preset` 20 | 同上（12 个文件/函数全在**并行会话在途范围之外**） |
| ≥10 参数的函数 | **src/ 24 个**（含 tests/testcase 共 34 个）——§3.2 的「12 个」是**被截断的清单** | 子代理 AST 扫 HEAD 全部 1,120 个 .py |
| `AgentLoop` 参数对象 | **已存在**：`kernel/agent/loop/spec.py` 的 `LoopSpec`（6 组 + `spec=` 入口），但 136 个调用点里只有 **2 个**用 `spec=` | 同上（`tests/test_bare_loop.py:89,144`） |
| shell 提权绕过 | 审计列的 5 类里：**① 实际已被拦**（`fnmatchcase('sudo  echo pwned','sudo *')=True`，`*` 跨连续空白）；**②③④ 真能绕过**（L2/L3 的 shell 预设是 ALLOW，hard_deny 是唯一拦截点） | 子代理实测 + **我复核** `schema.py:110-117` 的 `DEFAULT_HARD_DENY` 只有前缀式 `sudo`/`sudo *`/`su`/`su *`/`doas*`/`pkexec*`；`evaluator.py:366-378` 的 `_glob_match` 用 `fnmatchcase`（**大小写敏感** ⇒ `SUDO` 逃逸） |
| 阶段 4/5/6 退出条件 | 4-① 部分达成 · 4-②/4-③ **纯空白** · 5-①/5-② 空白 · 6-① 部分达成（多 agent 路径丢用量）· 6-② 未量过 | 子代理逐条 file:line 判定（权威路线图 = `docs/design/agent-spine-roadmap-20261202.md:46-55`） |

### 8.2 为什么本轮只做这两件（被否掉的替代方案）

| 候选 | 决 | 理由（带证据） |
|---|---|---|
| **S1 shell 提权绕过（②③④ + 大写）** | ✅ **做** | 唯一一处「**能真执行提权**」的缺口：生产默认预设 L2/L3 的 shell 规则是 ALLOW（`schema.py:245-296` 的 MODE_PRESETS），hard_deny 是唯一拦截点，而它只做**首词前缀**匹配 → `env sudo` / `bash -c 'sudo'` / `$(printf sudo)` 落到 ALLOW 直接执行 |
| **O1 复杂度债 12 → 0** | ✅ **做** | 纯结构重构、行为不变、可逐函数验收；门禁已有方向性锚（`complexity_anchor.json`，只拦增长） |
| 阶段 4 批 B（记忆写入端 scope/时效/否定） | ❌ 不做（推到下一轮） | 批 B 是**加功能 + 定语义**（scope 怎么定义、否定条目怎么消解），属产品裁决不是纯工程；且批 A（阶段 4 覆盖面基线）尚未落地，顺序上应先基线后施工 |
| 参数对象化 | ❌ 不做（推到下一轮） | 实测发现 `LoopSpec` **早已存在并分好组** ⇒ 这是**迁移任务**（136 调用点 / 121 个重型点 / 16 处 `**kwargs` 使真实参数集不可见），按 R-011 逐文件复核纪律必须分批，**不适合并行子代理同批做** |
| O2 大文件拆解 | ❌ 不做 | `kernel/session/service.py`(1,981) 与 `kernel/agent/loop/core.py`(1,746) **正在并行会话改**；`apps/goal/store.py`(1,810) 的拆解是接口面变更，风险远高于复杂度拆分 |
| 形态 ⑤ `python -c "shutil.rmtree"` 的 payload 黑名单 | ❌ 不做（**登记为独立缺口**） | 它不是「提权」而是「任意代码执行」：黑名单必然不完整（可穷举性为零）⇒ 按 R-014 判为不可施工。真问题是 **shell 执行面无沙箱**，需单独裁决（命令白名单 / 沙箱 / 拒绝解释器 `-c` 载荷三选一） |

### 8.3 本轮批次表（文件互斥 ⇒ 可并行子代理）

> **子代理纪律**：每批只碰自己那几条路径；**不提交**（共享 index 不能并发提交）—— 由我逐批验证、逐批提交（R-013 一批准一个 commit）。
>
> **执行实况**：原表列 5 批，实际执行 **9 个 commit** —— O1 拆成 8 批（a/b/c/d + e/f/g/h 四个追加批，覆盖勘察点名的全部 12 处）；追加依据是 §8.9 的实测表：剩余几处 C901（`gateway.recover` / `loop.engine.run_stream` / `loop.tools._execute_tool_call_core` / `session_controller._execute`）经勘察确认风险可控且文件互斥，故按批次纪律各起一个 worker。S1 按「先红后绿」拆 2 个 commit。

| 批 | 目标 | 独占路径 | 验收 |
|---|---|---|---|
| **O1-a** | `legacy_audit` 两个函数（20 / 25） | `src/agentnodes/kernel/agent/telemetry/legacy_audit.py` | 两函数 C901 ≤15；覆盖测试零改动即绿 |
| **O1-b** | `config_hub._coerce`(17) + `breakdown.estimate_context_breakdown`(24) | `src/agentnodes/kernel/orchestration/config_hub.py`、`src/agentnodes/kernel/context/breakdown.py` | 同上 |
| **O1-c** | `fanout.build_fanout_preset`(20) + `graph_engine._run_fanout_t2`(21)（**耦合对，同一 worker**） | `src/agentnodes/kernel/runtimes/presets/fanout.py`、`src/agentnodes/kernel/runtimes/graph_engine.py` | 同上；fanout 的 usage/成本聚合口径逐字不变 |
| **O1-d** | `send_turn._event_bridge`(35) + `send_turn`(18) | `src/agentnodes/apps/chat/send_turn.py` | 同上 + **SSE wire 绝对值不变**（事件名、顺序、收尾语义） |
| **S1** | shell 提权绕过（②③④ + 大写） | `src/agentnodes/kernel/permission/schema.py`、`evaluator.py`、`tests/test_permission_*.py` | ②③④ + `SUDO` 全部 hard deny；① 不回归；**先红后绿**两个 commit（R-019 注入违规验证） |

### 8.4 S1 的判定规格（**加严**，方向 = fail-closed）

**改哪一层**：`evaluator.py` 的 hard_deny 判定（`_match_hard_deny` 之前），**不动** `MODE_PRESETS`（生产默认预设不变）。

**新增一条规则形态**：提权词出现在**命令词位置**即拒 —— 判定前先把 target 做**命令词切分**：

1. 按 shell 分隔符切分：空白、`;`、`&&`、`||`、`|`、`&`、`$()`、反引号、`(`、`)`；
2. 每个候选 token 去掉引号后，**逐段**再看（`bash -c 'sudo rm'` ⇒ 内层 `sudo rm` 也要看）；
3. token 与提权词集合 {`sudo`,`su`,`doas`,`pkexec`} **精确相等**（**大小写不敏感**）⇒ hard deny；
4. **不做**裸子串匹配 ⇒ `echo "sudo"`、`ls /usr/sudoers` 这类不误伤（子串方案会误伤，属抽象空转）。

**为什么不加 payload 黑名单**：见 §8.2 末行 —— 形态 ⑤ 的真问题是沙箱边界，黑名单不可穷举。

**必测形态（先红后绿）**：`sudo  echo`（① 回归：仍拒）· `env sudo x` · `bash -c 'sudo x'` · `$(printf sudo) x` · `SUDO x`（大写）· `sudo`（裸词，已被拦）· **反例**：`echo sudo` / `ls /usr/sudoers` / `echo "sudo is not installed"` **不得**被拦（防过度拦截）。

### 8.5 O1 的验收口径

- 每个目标函数 `ruff check --select C901 --output-format concise src` 报 **≤15**（当前阈值 `--max-complexity 15`）；
- **行为零变化**：覆盖该函数的测试**零修改**即通过；若必须改测试，只允许把 `A == B` 改成对 A 的**绝对值断言**（R-009 / §3.3），**禁止**降低断言强度；
- 新 helper：绝对导入（禁相对导入门禁）、kernel 内**不得出现业务名词**（`check_kernel_nouns.py`）、不引入新依赖、不改公开签名；
- 每批一个 commit；提交前全量 pytest（`-n 12 --dist loadgroup`）+ `scripts\batch_gate.cmd` ALL GREEN + 架构图数字同步。

### 8.6 下一轮候选（本轮只登记，不施工）

1. **阶段 4 批 A**：把 breakdown 11 段 × ContextHub item kind 对齐成「每段 × 用途/来源/预算」表，逐格标有/无/豁免/未量（验收：每段都能回答三问，豁免段写明理由与归属裁决）。
2. **阶段 4 批 B**：`MemoryEntry` + `add()` 的 frontmatter 加 `scope`/`expires_at`/`negation` 并定义读取语义（4-② 纯空白）。
3. **阶段 4 批 C**：`find_relevant` 上加过滤链（作用域 → 时效 → 否定优先 → 冲突消解）+ 关键词召回 precision@k 基线（4-③ 纯空白）。
4. **参数对象迁移**：`LoopSpec` 已有 ⇒ 只做**迁移**（136 → 0 个散点调用），分批逐文件复核；完整清单是 24 个（不是 12 个）。
5. **shell 执行面沙箱边界**：形态 ⑤ 的真问题，需要裁决三选一（命令白名单 / 进程沙箱 / 拒绝解释器 `-c` 载荷）。
6. **多 agent 路径成本记账**：`kernel/agent/plugins/executor.py` 的 metrics 只记 3 项、无 token/成本（已存独立建议卡）。

### 8.7 明确不做（防范围蔓延）

- 不做 O2 大文件拆解；不动 `kernel/session/service.py`、`kernel/agent/loop/core.py`、`kernel/session/state/event_store.py`、`apps/goal/completion_strategy.py`、`evals/run_evals*.py`（**并行会话在途**）与 `tests/test_event_store.py`、`tests/test_workspace_git_tools.py`；
- 不改生产默认预设（MODE_PRESETS），不扩到非 shell 工具；
- 不做 payload 黑名单、不做 shell 沙箱（§8.2/§8.4 已说明理由，另立批次）；
- 不动 `docs/INDEX.md`（并行会话已暂存其归并改动）⇒ 本节随本文件走，**不新增 INDEX 登记行**，登记随其 docs 归并批次一起做；
- 不做「整体重构」，不动公开 API 签名。

### 8.8 回滚方式

- 每批一个 commit ⇒ 单批回滚 = `git revert <commit>`（不改历史、不 force push）；
- S1 是**加严**规则：若发现误伤，回滚 S1 的**规则 commit**即可（测试 commit 可保留或一并 revert）；
- O1 是纯结构重构：回滚后代码回到原形状，行为不变，无需数据迁移。

### 8.9 实测回填（施工完成后填，未填前不得声称达成）

| 批 | 预计 | 实测 | 结论 |
|---|---|---|---|
| O1-a legacy_audit | 两函数 ≤15 | _code_lines_in_templates 20→6、_scan_file 25→4；冻结语料审计输出逐字节相同 | 已做 55aefb82 |
| O1-b config_hub+breakdown | 两函数 ≤15 | _coerce 17→5、estimate_context_breakdown 24→2；4,587 例差分等价 0 mismatch；11 段协议逐字不变 | 已做 330dabdc |
| O1-c fanout+graph_engine | 两函数 ≤15 | build_fanout_preset 20→2、_run_fanout_t2 21→9；成本聚合口径逐字未变 | 已做 01816d84 |
| O1-d send_turn | 两函数 ≤15 + wire 不变 | _event_bridge 35→3、send_turn 18→11；W3 源码结构保持；SSE 事件名/顺序/收尾时机逐字未变 | 已做 85c74127 |
| O1-e gateway.recover | 两函数 ≤15 | recover 19→6（本轮新增批，非 §8.3 原表） | 已做 4231b551 |
| O1-f loop/engine.run_stream | 两函数 ≤15 | run_stream 24→10（新增批；for 循环体拆两段 async 生成器 + _Directive 哨兵；except 留在迭代层、max_iter 兜底未变） | 已做 757fd7a7 |
| O1-g loop/tools | 两函数 ≤15 | _execute_tool_call_core 17→7（新增批；for...else 整块搬运，81 行归一化比对 0 差异） | 已做 590077ab |
| O1-h session_controller._execute | 两函数 ≤15 | _execute 21→5（新增批；self._turn_* 隐式契约写入时机未变；16 场景逐事件对拍逐字节相同） | 已做 45a771f7 |
| S1 shell 提权绕过 | ②③④+大写全拒、① 不回归 | 18 种必拒形态全拒（含 env/bash -c/-lc/$(printf sudo)/SUDO//usr/bin/sudo/sudoedit/&& 后置/env FOO=1/command/nohup/timeout 5/nice -n 5）+ 10 条反例全放行 + bg 路径同拒；我方独立探针 31/31 全绿 | 已做 26ffc9c1 + b9cf6fa8 |
| S1-2 载荷型包装器 | 4 类载荷包装器全拒、反例全放行 | eval / find -exec / ssh / watch 四类 × 2 工具 × L1/L2 两预设全部 DENY+hard+reason；既有 18 种必拒 + 7 条反例不回退，新增 3 条反例（echo eval / ssh host echo hi / watch -n 1 'echo hi'）全放行；我方独立探针 **76/76 全绿** | 已做 f49ee9a7（阶段一）+ c45db642（阶段二） |

**全局实测**：

- **src/ 的 C901 复杂度债 14 → 0**（本轮清零）⇒ `tests/test_lint_hygiene_guard.py` 的基线断言同步改为 0（`e9546059`），从「不超 12 就放过」变成**真正的硬门禁**；`check_complexity_baseline.py` 的锚仍是并行会话的未跟踪文件（14），请其提交时下调到 0。
- 层体量（干净提交树实测）：L1 121/22,610 · L2 51/11,949 · L3 233/55,338 · L4 66/12,355 · 合计 471/102,252 行（拆分新增 helper ⇒ 行数上升，文件数不变）⇒ `edd7e490` 同步三份数字文件。
- 门禁：干净 worktree 全量 pytest **9094 passed / 188 skipped / 2 xfailed**（S1-2 后；旧值 9064 含 D1 审计用例）；`scripts\batch_gate.cmd` **ALL GREEN**；`check_framework_numbers` 全 [OK]；`check_kernel_nouns` clean；`ruff`（含 C901）全绿。
- **剩余失败全部先前已存在**：SSE e2e 4 项（子进程拿不到确定 admin 凭据 → 登录 401）**已由并行会话的 `1b2d5201` 修复（落在本轮提交之间），本轮实测已不再出现**；剩下 `test_m3c_restore` 2 项（并行会话自己的提交）⇒ **本轮零回归**。
- **S1 的两处行为变更已记账**：① 提权词位扫描独立于 hard_deny 规则表 ⇒ 任何配置都关不掉（去掉了「受控环境可关」的逃生口）；② 包装器统一跳选项 ⇒ `command -v sudo` 也会被拒（fail-closed 代价）。
- **S1 已知残留（需另立批次）**：`eval 'sudo x'`、`find . -exec sudo {} ;`、`ssh host sudo x`、`watch -n 1 sudo x` 仍放行 ⇒ 需加「载荷型包装器」清单。
- **提而不删**：`legacy_audit.py::_is_comment_or_docstring_line`(L315) 全仓零调用＝死代码，按纪律只报告不擅自删。
### 8.10 第三批（S1-2）：载荷型包装器的提权拦截加严

**为什么现在做**：S1 阶段二把「提权词位扫描」建起来了，覆盖 env / bash -c / 命令替换 / 大写四类；但**载荷型包装器**不在扫描集合内 —— 实测这四类仍是 allow（§8.9 已登记为残留，本轮接上）。

**判定口径**（在阶段二的扫描层上**扩展**，不新建第二套机制）：

1. `eval <payload>`：payload 去掉外层引号后，按现有命令串规则**递归判定**（与 `-c` 载荷同款）；
2. `find ... -exec <cmd> ... ;` / `-execdir`：`-exec` 之后的命令按命令串规则递归判定（`{}` 占位符不是提权词，忽略即可）；
3. `ssh <host> <cmd>`：**主机名之后**的远端命令按命令串规则递归判定（主机名本身不是命令词，不参与判定）；
4. `watch [opts] <cmd>`：跳过选项与间隔参数后，被监控命令按命令串规则递归判定；
5. 大小写不敏感 + basename 判定的口径不变（沿用阶段二）。

**口径与代价（实现为准，2026-12-05 阶段二实测后更正）**：载荷内沿用**命令词位**口径（与阶段二已发布的 `-c` 载荷同款）⇒ `ssh host echo sudo` / `watch -n 1 'echo sudo'` / `eval 'echo sudo'` 仍**放行**（原写「会被拒」是错的，已更正）。统一到命令词位口径而不是「载荷内全 token 扫」，是因为后者会让 ssh/watch 比等价的 `bash -c` **更严** ⇒ 同一类包装器两套口径、自相矛盾；命令词位口径既无误伤，也与既有 18 种必拒 / 7 条反例的判定口径一致。

**必测形态**：4 类 × 2 工具（shell / run_bg_command）× L2/L1 两预设。

**反例（必须仍放行）**：既有 7 条（`echo sudo` / `ls /usr/sudoers` / `echo "sudo is not installed"` / `grep sudo /var/log/x` / `env FOO=1 echo hello` / `echo done && echo ok` / `echo $(echo hello)`）+ 新增 `echo eval`、`ssh host echo hi`、`watch -n 1 'echo hi'`（不含提权词的载荷不得被拦）。

**验收**：探针 4 类必拒全拒；既有 18 种必拒形态**不回退**；既有 7 条 + 新增 3 条反例全放行；`tests/test_permission_bypass_forms.py` 的 xfail 归零；全量 pytest + `scripts\\batch_gate.cmd` 绿。

**提交纪律**：阶段一（只加测试，`strict xfail` 钉住目标状态、套件保持绿）一个 commit；阶段二（实现 + 摘 marker）一个 commit。两个 commit 之间由我复核阶段一的红证据。
### 9. 第三轮（2026-12-05 续）：阶段 4 记忆侧落地（4-② / 4-③）

**为什么是这条线**：权威路线图 `docs/design/agent-spine-roadmap-20261202.md:53` 的阶段 4 退出条件是「上下文每段有『用途/来源/预算』三要素且可测；**记忆写入端具备 scope/时效/否定**；**召回有过滤与基线**」。前一轮盘点（A1 勘察）判定：4-① 部分达成（实现与 42 例测试都在），**4-② 与 4-③ 是纯空白**（`kernel/memory/persistent.py` 的 `MemoryEntry` 只有 `memory_type` 一个标签；`find_relevant` 只打分排序，无作用域/时效/否定过滤；全仓无召回质量基线）。

**本轮不做的**：4-① 的补齐（每一段的『用途』字段缺位 + breakdown 估算非实测）属**语义定义**，留到 4-②/4-③ 落地后再统一处理；`LoopSpec` 迁移**不在本轮**（并行会话正在改 `kernel/agent/loop/core.py` 走 `_fold_spec`，同一处改造不并行）。

#### 9.1 批 A · 写入端三标签（scope / 时效 / 否定）

**语义决策（本次由我拍板并写死，研究文档只给了字段名没给语义）**：

| 字段 | 语义 | 缺省 | 边界 |
|---|---|---|---|
| `scope` | 条目的适用范围，**自由字符串**；空串 = 全局（任何查询可见） | 空串 | 召回过滤规则：**查询携带的 scope 集合必须包含条目 scope**（空串条目对任何 scope 都可见）——不引入 scope 分类学（会话/用户/项目/全局 的枚举是**语义定义**，本轮不做） |
| `expires_at` | 过期时刻，**epoch 秒**（浮点）或 ISO-8601 字符串；空 = 永不过期 | 空 | 过期条目**不参与召回**；已过期的条目不删除、不改写（数据层只读不改） |
| `negation` | 是否为**否定约束**（「不要这样做」这类条目） | `false` | 本轮只做**标记与透传**（写入、读取、渲染可见）；召回侧的「否定优先」属批 C |

**改动面**：`kernel/memory/frontmatter.py`（解析器已支持 bool/字符串，加字段成本低）+ `kernel/memory/persistent.py`（`MemoryEntry` 增三字段 + `add()` 写入 + `_scan_entries` 读取）。

**验收**：三字段可写可解析、旧条目（无三字段）**完全兼容**（缺省值即旧行为）、解析器对 ISO-8601 与 epoch 两种时效写法都接受、每条都有**绝对值断言**测试（构造已知 frontmatter → 断言读回的三个字段值逐字相等）。

#### 9.2 批 B · 关键词召回基线（先量，再改）

研究文档明确要求「**先量关键词召回基线**」（`agent-design-arch-not-prompt-research-20261202.md:84`），否则无法判断后续加过滤/加语义召回有没有用。

**产出**：一个**可复核**的基线测量脚本 + 一份基线数字（precision@1 / precision@3 / recall@3），跑在**带标注的合成语料**上。

**已落地（批 B，`cb9ef295`）**：**基线锚定提交 = `30a81c0a`**（数字在该提交的 detached worktree 里测得，并已独立复现同一组数字）。

- 总体 **precision@1 = 0.625 · precision@3 = 0.292 (7/24) · recall@3 = 0.625**；仅正例 p@1 0.800 / p@3 0.267 (4/15) / r@3 0.800；仅负例**误召回率 2/3**。
- 语料：12 条目（user 3 / feedback 2 / project 4 / reference 3）+ 8 查询（5 正例 / 3 负例）；期望命中集**人工标注写在语料里**（每条带 note，跑前一次写定，未按结果回调）；判定规则 = 条目相关 ⟕ 其**标题/描述声明的主题**与查询主题一致，只在正文顺带提到的**不算**相关。
- 测量路径：直接调 `PersistentMemory._find_keyword`（不打分逻辑副本）；**不用 `find_relevant()`**（它优先试语义路径，装了 sentence-transformers 会联网下模型，离线不可复现）。
- 可重复性：同环境连跑两次，报告与 JSON **字节一致**；条目 mtime 固定为 1_700_000_000 ⇒ recency boost 对所有条目一致，排序只由 token 分决定。
- **批 C 的输入（按查询形态分组）**：`meta_overlap_cjk` n=4（p@1 1.000 / p@3 0.333 / r@3 1.000）、`negative_body_mention` n=2（**p@1 0.000**，正文顺带提到被误召回）、`negative_clean` n=1（全 1.000）、`paraphrase_no_overlap` n=1（**p@1 0.000**，改述查询无词面重叠召回不到）。
- 新增：`scripts/eval_memory_recall_baseline.py`（支持 `--json`）+ `tests/test_memory_recall_baseline.py`（38 例，全绝对值断言）。

**诚实边界（必须写进文档）**：语料是本轮构造的**合成集**（条目 + 查询 + 期望命中的标注），用于**检测后续改动前后的回归**，**不是**生产分布的统计；真实分布需要线上查询日志（仓内没有）。

**验收**：脚本可重复运行并输出同一组数字；每条查询的期望命中集写在语料里（不是事后凑的）；基线数字回填进 §9.3。

#### 9.3 批 C · 召回过滤链（下一轮，依赖 A + B）（**批 A 已落地，批 B 已落地）**

过滤顺序（研究文档 §3.3）：**作用域 → 时效 → 否定优先 → 冲突消解**。验收 = 批 B 的基线数字在过滤前后**逐条对照**（允许下降，但每条下降都要能归因到具体过滤规则）。

#### 9.4 提交纪律

- 批 A：1 个 commit（写入端三字段 + 解析 + 测试）。
- 批 B：1 个 commit（基线脚本 + 语料 + 测试 + 基线数字回填）。
- 批 C：1 个 commit（过滤链 + 前后对照）。
- 每批一个路径限定提交；全量 pytest + `scripts\\batch_gate.cmd` 绿；改了 `src/` 就同步层体量数字。

## 10. 第四轮（2026-12-05）：护栏复位（W0）

> **性质**：护栏复位（零行为变更）。上一轮全局勘察发现的三条护栏失效与两处口径脱节，
> 本轮把它们修到「会红」为止，并落一条**把门禁自身钉死**的回归测试。
>
> **前置**：8 个在途 `src/` 文件属并行会话，未收口 ⇒ 本轮**不改其所在文件**，
> **不以含在途改动的树跑出的数字作为基线**（实测证实：在途树 total 89.4 = 现有锚，
> 而干净 HEAD 只有 89.3 ⇒ 现锚是在途树的快照）。

### 10.1 三条失效与两处脱节（实测）

| 项 | 实测 | 后果 |
|---|---|---|
| **collect 锚失真** | 锚 `min_collected=7178`，实测收集 **9,469**（干净 HEAD + 本批改动，Python 3.12/3.13 一致） | 允许**静默删掉 2,291 个用例**而不报警 |
| **cov_gate 路径归一只认 Windows** | 旧实现只剥离 `src\\agentnodes\\`；Linux 的 `src/agentnodes/...` 剥不掉 | Linux 上 A/B/C 三档恒为 0，全部落进 H 档 ⇒ **覆盖率判定在 CI 上等于不存在** |
| **`.coveragerc` 包名陈旧** | `source = strategy_research`（改名前的包名） | 裸 `pytest --cov` 报 `Module strategy_research was never imported` + `No data was collected` |
| 分档前缀陈旧 | `apps/study/`、`apps/hypothesis` 已随减法路线删除 | 口径与现状脱节（**数值中性**：实测清理前后四档逐位相同） |
| `EXTERNAL_HEAVY` 陈旧 | 6 个目录全部不存在 | 排除表已空转 |

### 10.2 本轮改动

| 改动 | 文件 | 性质 |
|---|---|---|
| collect 锚抬到实测基线 | `tests/baselines/collect_anchor.json` | 数值：7,178 → **9,469** |
| cov_gate 路径归一跨平台 | `scripts/cov_gate.py` | 新增 `_normalize_path()`（反斜杠归一 + 取最后一个 `src/agentnodes/` 之后的片段） |
| 分档前缀与外部排除表对齐现状 | `scripts/cov_gate.py` | 数值中性（已实测） |
| 回归容差显式化为常量 | `scripts/cov_gate.py` | `REGRESSION_TOLERANCE = 0.3`，**暂不收紧到 0**（见 §10.3） |
| `.coveragerc` 包名更正 | `.coveragerc` | `source = agentnodes` |
| 锚元数据口径更正 | `scripts/cov_gate.py` | `captured_at` 用真实日期；note 写明口径=**分支覆盖**（旧注记写「行覆盖」与实现不符） |
| **门禁自检** | `tests/test_guardrail_anchors.py`（新） | 10 项断言，见 §10.4 |

### 10.3 容差为何暂不收紧到 0（登记触发条件）

`cov_gate` 的回归判定是 `pct < anchor - 容差`。容差收到 0 会让**本轮要提交的树**立刻变红：

| 树 | A | B | C | H | total |
|---|---:|---:|---:|---:|---:|
| 干净 HEAD（实测） | 93.1 | 88.6 | **92.5** | **85.9** | **89.3** |
| 现有锚（HEAD 里的值） | 93.0 | 88.5 | **92.7** | **86.0** | **89.4** |
| 含在途 `src/` 改动（实测） | 93.0 | 88.6 | 92.8 | 86.0 | 89.4 |

⇒ 现锚是**在途树**的快照，比干净 HEAD 高 0.1~0.3pp。容差收到 0 ⇒ C/H/total 三档在
干净 HEAD 上判红。这是「用未提交的树去卡已提交的树」，属**放宽前的错配**。

**触发条件**（写死，避免下次重新推导）：① 并行会话的 8 个在途 `src/` 文件提交落地；
② 在落地后的树上重跑一次 `cov_gate --run --update-baseline`；③ 此时把
`REGRESSION_TOLERANCE` 改为 `0.0`。三步必须同批完成，否则会出现「锚已重算但容差仍宽」
的中间态。

### 10.4 门禁自检（把「门禁有效」变成会红的断言）

`tests/test_guardrail_anchors.py` 覆盖 10 项：collect 锚不失真、锚值与 note 实测值自洽、
cov_gate 路径归一跨平台一致、非本仓路径不被误剥、分档前缀全部指向真实目录、
`EXTERNAL_HEAVY` 无陈旧条目、覆盖率锚档名与 `cov_gate.BANDS` 逐项一致（含 `total`）、
CI 的 ruff `select` 含 `C90`（复杂度真被拦）、复杂度锚若接线则必须为 0、
`.coveragerc` 的 `source` 等于现包名。

**注入验证（R-019，5/5 通过）**：锚退回 7,178 → 红；覆盖率锚档名漂移 → 红；
cov_gate 退回只认 Windows 路径 → 红；`.coveragerc` 退回旧包名 → 红；
未接线状态 → 绿。

### 10.5 对上一轮报告的一处更正

上一轮称「C901 门禁完全未接线、门禁有效性为零」——**不准确**。
`pyproject.toml` 的 ruff `select` 含 `"C90"` 且 `max-complexity = 15`，
而 CI 的 lint job 跑 `ruff check src` ⇒ **CI 一直在拦复杂度超限的函数**；
`tests/test_lint_hygiene_guard.py` 另有断言「`src` 内 C901 命中数必须为 0」。
真正的问题是仓库里存在一份**未跟踪**的 `complexity_anchor.json`（值 14）与
`check_complexity_baseline.py`：它一旦被接线，会引入**比现行口径更宽松**的第二道门
（允许 14 个违规，而 pytest lint 守卫要求 0）。
**红线：不得把锚 14 接线。** 本轮按 L0 原则 3「无关未跟踪文件 → 不动」不删不改它们，
改用 §10.4 的断言把这条红线钉成会红的测试。

### 10.6 提交边界

- 1 个 commit：门禁复位（脚本 + 锚 + 测试 + 本节规格）。
- 不动：并行会话在途的 8 个 `src/` 文件与其暂存项；未跟踪的 `complexity_anchor.json`
  与 `check_complexity_baseline.py`（他人产出，归属待维护者裁决）。
- 验证：`pytest tests/test_guardrail_anchors.py`（10 passed）+ 全量 pytest +
  `scripts\\batch_gate.cmd` ALL GREEN + `ruff check src`（0 C901）。

---

## 11. 第五轮（2026-12-16）：全项目梳理——旧计划对照、缺口与下一轮顺序

> **性质**：**梳理 + 规划**（只规划，不施工）。诉求原文：「再次梳理一下」。立意沿用 §1–§7（2026-12-04 轮）：
> 对照旧计划、找还差什么、排优化 / 复用 / 删除。
> **基线**：commit `ba18235c` 的干净树。梳理期间并行会话又提交了 1 个发布路径修复（只动 `.github` /
> docs / scripts / tests，`src/` 零变化；该提交在梳理期间被反复 amend，哈希未定），故本节数字仍有效。
> 环境：Windows / Python 3.13 / 12 逻辑核。
> **取证方式**：§11.1 的全部数字与 §11.4 两条 P0 的复现是本轮一手实测；逐条状态由五路只读核验
> （读完整调用链 + git 历史）完成，其中 16 项经独立抽检（15 项吻合，1 项偏差已改用一手实测值，见 §11.9）。
> 本轮**未修改任何 `src/` 与 `tests/` 文件**。

### 11.1 现状快照（门禁口径）

| 项 | 12-04（§1.1） | 现在（`ba18235c`） | 取数 |
|---|---|---|---|
| 体量 | 471 文件 / 101,391 行 | **520 文件 / 120,442 行**（+49 文件 / +19,051 行，+18.8%） | `scripts/dev/codebase_stats.py` |
| 层分布 | L1 121/22,906 · L2 51/11,860 · L3 233/54,270 · L4 66/12,355 | L1 124/24,514 · L2 51/12,089 · L3 255/66,019 · L4 90/17,820 | 同上 |
| 测试 | 600 文件 / 9,185 用例 | live 710 文件 / 166,268 行；收集 **11,066** | `codebase_stats` + `batch_gate` 第 1 步 |
| 全量 pytest | 9,185（8,995 passed） | **10868 passed / 185 skipped / 13 xfailed / 0 failed**，194s（`-n 8 --dist loadgroup`） | 本轮实测 |
| `batch_gate` | — | 20 个编号步骤全 OK；附加 `[cov]` 判定 **FAIL**（§11.4） | 本轮实测（两次） |
| 覆盖率（分支口径） | 89.1% | **89.7%**（45,077 语句）：A 92.6↓ · B 91.6＝ · C 91.7↓ · H 87.2↑ | 全量 `--cov=agentnodes` 实测 |
| 工具面 | 21 个 / 2,449 tokens | **22 个 / 2,621 tokens**（新增 budget 工具） | `scripts/dev/tool_surface_budget.py` |
| C901 复杂度债 | 0（§8.9 清零） | 0 | `ruff check --select C901 src` |
| ≥10 参数的函数 | 12（截断清单，§8.1 订正为 24） | **22**（`src/`，含 kw-only，不含 self / cls） | AST 探针 |
| 提交 | — | 自 12-04 起 **345**（含 32 个 merge）；自 12-13 起 103（非 merge 74） | `git rev-list --count` |
| CI | — | GitHub Actions 运行记录 **0 条**；4 个 workflow 全是 ubuntu / Python 3.10–3.12，无覆盖率判定步 | `gh api` 查 actions/runs + 读 `.github/workflows` |
| 版本 | — | `pyproject` 0.7.0 · `CHANGELOG` `[0.8.0]` · 最后 tag `v0.5.0`，三处不一致 | `git tag` + 读文件 |

### 11.2 一句话结论

**「做的」跑得很快，「证明做对了的」没跟上。** 三本账在往回走：

1. **安全**：[12-13 的代码逻辑与架构审查](./code-logic-architecture-review-20261213.md)列出 40 条编号问题
   （P0×2 + P1×23 + P2×15）。HEAD 上已修 4 条、部分修 2 条、未修 34 条；已修的 4 条全部来自审查入库**之前**
   的并行工作——**审查入库之后，清单内零修复**，两条 P0 仍开着（§11.4）。
2. **覆盖率**：12-12 → 现在，新增 4,558 条语句、新增未覆盖 553 条，**增量覆盖率约 87.9%**，低于项目自定的
   90% 线；A、C 两档跌破方向性锚。门禁此前显示 ALL GREEN，只因它读的是 12-12 的旧日志（§11.4）。
3. **账目**：驱动阶段 0–6 施工的主计划与 G / D / R 编号清单**不在仓库里**；阶段 4–6 的 10 项落地内容没有
   CHANGELOG 条目，设计文档与用户文档基本缺失（§11.3 末段）。

### 11.3 旧计划 × 现状 对照表

| # | 计划族 | 代表文档 | 状态 | 证据 | 还差什么 |
|---|---|---|---|---|---|
| 1 | 六阶段路线图 | [agent-spine-roadmap-20261202.md](./agent-spine-roadmap-20261202.md) | 阶段 1、2 收官 · 3 / 4 / 6 部分 · 5 未开始 | 阶段 3 批 1′ `6e8f622d`；阶段 4 批 B `cb9ef295`；批 C 7 条 strict xfail 在岗（`tests/test_memory_recall_filter_chain.py`） | 阶段 3：批 2′ 生产接线（`interfaces` / `apps` 零 `toolset` 赋值）与批 3′ 工具卡 + 检索（`src/` 无 `tool_search`）未做，「成功率不下降」无实测；阶段 4：召回过滤链未落地、上下文每段的「用途」字段缺；阶段 5 Harness 账本零进展 |
| 2 | 架构审查修复计划 | [code-logic-architecture-review-20261213.md](./code-logic-architecture-review-20261213.md) §8 | 40 条：修 4 · 部分修 2 · 未修 34 | §11.4 | 阶段 0 的钉子未写；两条 P0 未动；保障体系五项无一完整落地；D1–D7 无裁决记录 |
| 3 | 三层参数体系 | [foundation-param-remaining-work-plan-20261210.md](./foundation-param-remaining-work-plan-20261210.md) | S0–S6 全部落地 | 该文档头部回填表 + `6b384931` / `fb0c9ebd` / `62df940f` / `e6221f5d` / `b5ac3a6c` / `5fa00c9f` | 文档头部 S5 / S6 仍写「未并入主分支、未推送」，需回填 |
| 4 | 代码复用与 class 化 | [code-reuse-and-class-refactoring-survey-20261209.md](./code-reuse-and-class-refactoring-survey-20261209.md) §8 | 6 个顺位完成 3 个 | 该文档 §3.1 / §4.1 / §4.3 的落地标注 | 顺位 3：读 llm.json 的函数仍有 3 份；顺位 5：SQLite store 生命周期基类未做；顺位 6：未评估；R-01 的兼容门面未删 |
| 5 | 参数对象迁移 | §8.6 第 4 项 | 未开始 | `kernel/agent/loop/core.py:429` 仍是 45 参数；`spec=` 入口在 146 个构造点里只用了 2 个 | 参数共现分析 → 分批迁移 |
| 6 | 测试侧梳理 | [global-review-20261205.md](./global-review-20261205.md) §10–§11 | B 档达标 | `tests/baselines/coverage_baseline.json`（12-12） | H 档是唯一未达标档；交互层补测未开始 |
| 7 | 能力清单 A0–A11 | [agent-capability-gap-closure-plan-20261129.md](./agent-capability-gap-closure-plan-20261129.md) | A0 / A5 / A6 / A7 / A9 完成；A1 / A3 大部分；A2 / A4 / A8 / A11 部分；A10 未启动 | 12-13 起各批提交 | 同集评测基线未重建；系统级验收未宣称 |
| 8 | 减法路线图 v2 | [subtraction-roadmap-v2-20261105.md](./subtraction-roadmap-v2-20261105.md) | 批次 1–9 结构完成 | 根目录模板已在 `9140f6c3` 清空，`bd3f6009` 回滚了批次 7 的过度归档 | §0 基线又过时（L2 现为 12,089 行 / 51 文件）；「apps/ 只保留 evolution 与 capabilities」的终态与现实不符（§11.5 的 D-b） |
| 9 | 阶段 0–6 新计划（12-13 起） | **无在库文档** | 已落地 D-04~D-09、阶段 3（四分支合流）、阶段 4（3 批）、阶段 5（3 批）、阶段 6（5 批） | 各批提交信息 | 计划本体不在库；G1 / G2 / G4 / G5 / G6 / G11 / G12 无提交证据、内容未知；阶段 2 无任何提交提及 |

**阶段 4–6 的落地内容在文档层面未闭环**（逐项静态核验，HEAD 口径）：

- **CHANGELOG** 停在「2026-12-14 · 阶段 4 批次③」。R-01、G3、阶段 5 三批、阶段 6 五批共 10 项没有条目；
  其中 5 处属行为变更、按项目惯例应单列警示：子 agent 工具面改为「父集减 task」、归并一律过审阅闸、
  技能包改为 `<name>/SKILL.md` 目录布局、内置工具表 21→22（budget 工具进全部 8 个 toolset）、plan 批准后自动转 build。
- **设计文档**：只有 G14、G15 两份单批文档在库
  （[skills-standard-conformance-20261214.md](./skills-standard-conformance-20261214.md)、
  [llm-fallback-chain-20261213.md](./llm-fallback-chain-20261213.md)），且均未进 `docs/INDEX.md`；其余批次没有设计文档
  （提交信息引用的「设计 §x」在仓内不存在）。R-012（先文档后代码）在这一段没有被满足。
- **用户文档**：「代码里有、文档里没有」——14 个环境变量（`AGENTNODES_WORKTREE_*` ×3、`AGENTNODES_SKILLS_STRICT_FORMAT`、
  `AGENTNODES_GOVERNANCE_*` ×4、`AGENTNODES_OTEL_*` ×3、`AGENTNODES_CONTEXT_BUDGET_*` ×2、`AGENTNODES_CHANGESET_TTL_DAYS`）、
  `edit` 的 `patch` 参数、`task` 的 `isolation` / `label` 参数、`/api/chat/changeset` 四条路由、CLI `agentnodes mcp servers`。

### 11.4 安全与保障体系：两条 P0 已在 HEAD 上复核

**P0-2 · grep 能读凭据文件（端到端复现）**。复现步骤（仓库外的临时工作区，假密钥）：

1. 生产 evaluator（`build_default_permission_evaluator()`）判定：`read {"path": ".env"}` → deny · hard（对照，机器在岗）；
   `grep {"pattern": "KEY", "glob": ".env"}` → **allow**；`list {"path": "C:/Windows/System32"}` → **allow**。
2. 同一输入下直接执行工具：`GrepTool().execute(ctx, pattern="API_KEY", glob=".env")` →
   `{"status": "ok", …, "text": "API_KEY=FAKE-SECRET-FOR-PROBE"}`。

根因两处：`kernel/permission/evaluator.py:107-118` 把 grep 放进「纯读自动放行」集合（目标提取不认识 grep，
路径类 hard_deny 因此看不到它的目标）；`kernel/agent/builtin_tools/grep_tools.py:82` 直接按 workspace 拼接解析根目录
（绝对路径可越出工作区），`kernel/agent/builtin_tools/grep_tools.py:123-134` 的扫描循环不排除凭据文件名。
这等于 2026-11-11 修掉的「read .env」换了同义工具即可绕回。

**P0-1 · 子 agent 完全绕过权限判定（读码确认）**。`kernel/agent/plugins/executor.py:439-449` 构造子 loop 时只透传
`kernel/agent/plugins/executor.py:30-36` 列出的键（不含任何权限对象）；`kernel/agent/loop/core.py:817-819` 默认取 None；
`kernel/agent/loop/core.py:802-816` 的注释自述「evaluator 是 None ⇒ 工具裸执行」。阶段 5 批②（`4e277945`）把子 agent
的工具面修通之后，这个缺口从「没有工具可用」变成「能走通」。

**同根未修**：`read .ENV`（大小写）与 `read ".env "`（尾空格）在 HEAD 上均为 allow（P1-04 部分修复：`.env.` 已能拦）。

**审查清单的修复进度**（HEAD 口径）：已修 4 条——P1-02、P1-14、P2-05、P2-11；部分修 2 条——P1-04、P1-22；未修 34 条。
已修的 4 条全部来自审查入库之前的并行工作（核验归因：P1-14 = `89f16b04`、P2-11 = `97bffa48`，均为 12-12 的缺陷修复批；
P1-02 与 P2-05 的归因提交 `d569b7ff`、`73df5f91` 更早，归因待复核）。**审查入库之后，清单内零修复**；D1–D7 七项裁决在
`docs/`、`.rules/` 与 12-13 之后的提交信息里均无记录。除两条 P0 外，仍开着的条目里风险最高的是 P1-10
（三处把「提前停止 / 失败」落成终态 completed，直接产生错误结果）。

**保障体系：门禁绿 ≠ 真的绿**（本轮实测到的现行实例）：

| 现象 | 实测 |
|---|---|
| 覆盖率日志陈旧不拦 | `scripts/cov_gate.py:202` 固定读 `tmp/coverage_run.log`，只查存在性。刷新前 `batch_gate` 报 ALL GREEN（读 12-12 日志）；刷新后同一棵树的 `[cov]` 判定为 FAIL |
| 覆盖率回归 | A 92.6% < 锚 93.2%；C 91.7% < 锚 92.7%。回到锚约需 A +48 行、C +134 行。缺口集中的新模块：`foundation/mcp/transport.py` 67%、`foundation/observability/otel.py` 70%、`kernel/agent/changeset/gate.py` 74%、`kernel/agent/changeset/revert.py` 76%、`kernel/agent/tools/mcp_bridge.py` 77%、`kernel/agent/worktree/coordinator.py` 83%、`kernel/agent/prompt/governance.py` 85% |
| collect 锚失真 | `tests/baselines/collect_anchor.json` 的 `min_collected` 为 9,469（12-05 设），实际收集 11,066——静默删 1,597 条用例不会报警（§10.1 修过一次的同类漂移） |
| 脚本缺失即跳过 | `scripts/batch_gate.cmd:259-491` 一段里，第 4–14 步仍是「脚本不存在即 [SKIP]」；负退出码逃逸（全部 `if errorlevel 1`） |
| Stop hook | `scripts/zcode_batch_gate_hook.py` 自 12-04 未变：锁不查进程存活、非原子建锁、git 失败放行、触发面只认 `src` 与 `tests`（审查 P2-06） |
| 层级门禁 | `scripts/arch/layer_matrix.py` 对未登记文件静默跳过（审查 3-3 未做） |
| CI 从未运行 | 4 个 workflow 全是 ubuntu / Python 3.10–3.12；本机口径是 Windows / 3.13。两边互不验证 |
| 并行会话共用工作树 | 本轮梳理期间同一提交被 amend 两次；多份设计文档记录过「体量数字被并行会话覆盖」 |

### 11.5 需进一步分析清单（缺的是「证据」还是「决定」）

**缺证据（要量）**

| # | 项 | 现状 | 要做的分析 |
|---|---|---|---|
| E1 | 阶段 3 判据 2「成功率不下降」 | 同集基线停在 `ea0a41c7`，未重建 | 需 provider 凭据；重建后与 toolset 接线前对照 |
| E2 | 「写了没接线」的真实规模 | 人工介入挂起 `signals/pause.py` 194 行（装配与引擎已通，生产 decider 零调用）；TUI 事件路由 `cli/ui/rail.py` + `cli/ui/transcript.py` 共 373 行零调用；前端调用已删端点约 5,700 行 / 30 文件 | 逐项给出「接线 or 删除」的结论；「56 个零引用顶层函数」的原清单在 gitignore 的 `tmp/` 里，口径不可复现，需按更严口径重取 |
| E3 | 减法批次 4 / 5 / 6 的提交级证据 | 仍未定位；§4.1 的 D3「仓根 templates 37 文件」与本分支历史矛盾（根目录在 `9140f6c3` 已清空，`bd3f6009` 回滚了过度归档） | 按文件路径反查 `git log --diff-filter=D`，并订正 §4.1 的 D3 与 §2 第 4 行 |
| E4 | 跨平台可运行性 | CI 运行记录 0 条；本机只有 Windows / 3.13 | 至少手动触发一次 CI，拿到 Linux / Python 3.10–3.12 的结果 |
| E5 | 覆盖率回归的归因 | 缺口集中在 §11.4 表列出的新模块 | 逐模块补测，A +48 行、C +134 行回到锚 |

**缺决定（要拍板）**

| # | 事项 | 为什么卡住 |
|---|---|---|
| D-a | 审查的 D1–D7（部署定位、AgentLoop 默认是否 fail-closed、R-005 口径、子 agent 权限模型、网络边界、两套判定系统合并、前端孤儿面） | 无裁决记录；审查 §8 的 1-5、3-3、4-1、4-3、5-1 均标注取决于裁决 |
| D-b | **定位边界：通用 agent 框架 vs 量化业务残留** | 仓库自述已剥离为 agent 框架（`CHANGELOG.md` 的「项目重定位」段），但包内仍有：26 个内置技能（几乎全是量化研究域）、37 个量化 swarm preset（部分引用已不存在的 `run_backtest`）、kernel 里的期权定价工具 `kernel/agent/builtin_tools/options_tools.py:56`（每次请求 160 tokens，工具面第二贵）、`apps/goal` 6,267 行。12-15 还为这 26 个技能做了目录布局迁移与三轮文档订正 |
| D-c | **发版与主干口径** | 版本三处不一致；11-19 的弃用公告以「至少一个完整正式版本周期」为期限，`apps/goal/workflow.py:275-292` 的三个参数写着「v0.6.0 删除」。不发版，这些删除永远到期不了。主干口径同样失配：`.rules/rules.md` R-013 写 `platform-kernel` / `main`，实际主干是 `refactor/session-lifecycle-kernel`，`main` 停在 11-16（领先 784 / 落后 0） |
| D-d | shell 执行面沙箱（命令白名单 / 进程沙箱 / 拒绝解释器 `-c` 载荷，三选一） | §8.2 已判「黑名单不可施工」；2 条 strict xfail 在岗 |
| D-e | `complexity_anchor.json`（锚 14）已入库但未接线 | §10.5 的红线是「不得接线」；要么删除、要么明确永久闲置 |

### 11.6 三线工作清单（优化 / 复用 / 删除）

删除一律是**末位工序**（R-020）；本节只列候选与证据，**不含任何已执行的删除**。

**优化线**

| # | 候选 | 证据 | 状态 / 阻塞 |
|---|---|---|---|
| O1 | C901 复杂度债 | 仍为 0 | ✅ 保持 |
| O2 | 三大单体继续膨胀 | `kernel/session/service.py` 1,977 → 2,049；`kernel/agent/loop/core.py` 1,793 → 1,929；`interfaces/api/routers/chat.py` 918 → 1,040（D1 删掉的 301 行回涨 122）；12-04 后新增 ≥500 行的文件有 `kernel/agent/worktree/merge.py` 819、`kernel/agent/prompt/governance.py` 566 | ⏸ 审查 §10 的顺序约束仍在：P0 / P1 修复之前不拆 |
| O3 | 覆盖率回到锚 | A 92.6 < 93.2、C 91.7 < 92.7；需 A +48 行、C +134 行 | 待做（§11.7 第 3 步） |
| O4 | 覆盖率门禁自身 | `REGRESSION_TOLERANCE` 仍为 0.3（`scripts/cov_gate.py:53`，§10.3 的三步触发未走完）；日志无新鲜度判定 | 待做（§11.7 第 1 步） |
| O5 | 并行会话共用工作树 | 本轮梳理期间同一提交被 amend 两次；既有文档多处记录「体量数字被并行会话覆盖」 | 建议并行会话一律用 worktree（纪律项，非代码） |

**复用线**

| # | 候选 | 证据 | 风险 / 前提 |
|---|---|---|---|
| R1 | 读 llm.json 的函数三份合一份 | `foundation/llm/config_audit.py:98`、`interfaces/cli/llm_config_check.py:80`、`interfaces/cli/onboard.py:257` | 低；`2b4ffbee` 的口径是「各留一份」，与本项冲突，需先确认 |
| R2 | SQLite store 生命周期基类 | `SqliteStoreBase` 全仓零命中；`scheduled_research` 的 `close()` 仍无幂等标记；`hanging_events.py` 的注释仍称 `_get_conn` 会重开而类内无该方法 | 先定这两条语义（复用勘察 §3.2） |
| R3 | 时间戳 helper | A 类已唯一；B 类（事件 schema 约束）由 4 处增至 5 处 | 暂不动，登记 |
| R4 | `engine_adapters` 的 7 份同形构造函数 | 数量未变 | 未评估（复用勘察 §4.2） |
| R5 | 参数对象迁移 | `kernel/agent/loop/core.py:429` 仍是 45 参数；`spec=` 入口在 146 个构造点里只用了 2 个 | 前置是参数共现分析；必须分批（R-011） |
| R6 | 重复度线索 | `scripts/dev/reuse_probe.py`：exact 59 / skeleton 77 / class 化候选 1,060（12-09 为 61 / 76 / 934） | ⛔ 只是线索，不是指标（复用勘察 §6 的反证仍成立） |

**删除线（只报告）**

| # | 候选 | 规模与证据 | 状态 / 阻塞 |
|---|---|---|---|
| X1 | `edit_backups` 的兼容门面 | 9 个一行委托门面；`src` 里仍有 10 处调用、测试里 107 处引用 | ⏸ 删除前提未满足（R-015）；先迁调用点 |
| X2 | 逾期弃用 | `apps/goal/workflow.py:275-292` 三个参数（写明 v0.6.0 删除）；`interfaces/api/routers/chat.py:610` 的 wrapper；旧聊天队列 API 的 9 个出口（11-19 公告，需单独审批）；DEPRECATED 标记约 57 处 / 17 文件 | ⏸ 取决于发版裁决（D-c） |
| X3 | 量化业务残留 | 期权定价工具、37 个 swarm preset、26 个内置技能、`PENDING_TOOLS` 清单 18 项（实现已不在树内） | ⏸ 取决于定位裁决（D-b） |
| X4 | 前端孤儿面 | 约 5,700 行 / 30 文件；`webui/frontend/src/App.tsx` 仍挂 `/study`、`/run`、`/strategies`、`/monitor`，后端路由已移除（`interfaces/api/app.py:340-341`） | ⏸ 裁决 D7 |
| X5 | 零调用的已写机制 | 人工介入挂起 194 行、TUI 事件路由 373 行、零入边模块线索 5 个（`interfaces/api/session/` 下 4 个 re-export 垫片共 106 行 + `evals/adapters/swebench_to_golden.py` 73 行） | ⏸ 接线或删除二选一（裁决 D6） |
| X6 | 重复的零消费常量 | `kernel/agent/loop/core.py:83-84` 两个重试常量（审查 P2-13） | 低风险，随 P2 批次处理 |
| X7 | 测试与脚本存量 | `tests/attic` 29 文件 / 10,685 行（不收集、无退役日期）；`scripts/` 下被跟踪脚本 119 个，其中一次性探针嫌疑 `*probe*` 21 个、`triage_*` 6 个、`fix_*` 5 个 | ⏸ 需逐个确认归属 |
| X8 | 分支与目录残留 | 已合并的本地分支 5 个（`integration/20261213-four-branch-merge`、`main`、`platform-kernel`、`refactor/v6-gateway`、`ui-workbench`）；未注册为 worktree 的 `.worktrees/zz-baseline-defect-tail` 目录；未跟踪的 `_tmp_msgs.txt` | ⏸ 不动，待维护者裁决 |
| X9 | 过时文档 | `docs/guides/xfail-tests.md` 整篇（讲的 alpha_zoo 已无 xfail）；`docs/guides/agent-tools-reference.md` 写「32 个内置工具」并引用已删路径；`README.md` 写「8,100+ tests」；`docs/INDEX.md` 漏收 3 份设计文档；本文 §1–§10 的若干陈述（见下） | 可提前做（审查 5-5） |

**本文 §1–§10 里已过时、应订正的陈述**（只登记，本轮不改——历史快照保留原貌）：

1. §2 第 4 行与 §4.1 的 D3「仓根 templates 37 文件、批次 7 未做」→ 根目录已清空，批次 7 于 11-05 执行且部分回滚。
2. §10.5 称 `complexity_anchor.json`「未跟踪」→ 现已入库（`tests/baselines/`），锚值仍 14，仍未接线。
3. §3.2「12 个」与 §8.1「24 个」≥10 参数函数 → 现 22 个。
4. §8.6「LoopSpec 136 调用点」→ 现 146 个构造点，`spec=` 仍只有 2 个。
5. [global-review-20261205.md](./global-review-20261205.md) §11 的 H 档 86.9% → 现 87.2%（仍未达标）。

### 11.7 建议的执行顺序（下一轮）

```
第 0 步  裁决（不改代码）：D-a … D-e + 阶段 0–6 主计划入库
第 1 步  护栏复位（只动 scripts 与 CI）
第 2 步  安全：先写钉子，再修 P0-1、P0-2、P1-04、P1-03      ← 可与第 3、4 步并行
第 3 步  覆盖率回补到锚并重算锚
第 4 步  补账：CHANGELOG、用户文档、INDEX、设计文档回填
第 5 步  直接产生错误结果的 P1：失败记成功（P1-10）、长会话取最旧历史（P1-01）
第 6 步  其余 P1 / P2 按审查 §8 的批次推进
第 7 步  复用收敛 → 参数对象迁移 → 大文件拆解
第 8 步  删除（末位、单独提交）
```

第 1 步排在最前，是因为在它完成之前，后面每一批的「门禁绿」都不能当作验证通过。
第 2 步排在拆解之前，是审查 §10 的既定约束：不在 P0 与 P1 修复之前启动三大单体的拆解。

#### 第 0 步 · 裁决（无代码改动）

| 项 | 内容 |
|---|---|
| 改什么 | 不改代码。产出两件东西：① D-a … D-e 的书面裁决（回填审查 §9 与本节）；② 12-13 起驱动施工的阶段 0–6 主计划（含 G / D / R 编号清单）入库为 `docs/design/` 文档 |
| 什么算做完 | 每项裁决有明确选项与理由；每个 G 编号都能在库内查到定义与状态 |
| 提交边界 | 纯文档，1 个 commit |

#### 第 1 步 · 护栏复位（对应审查 3-1 / 3-2 / 3-3 与 §10.3 遗留）

| 项 | 内容 |
|---|---|
| 改什么 | ① 覆盖率日志加新鲜度判定（陈旧即红，而不是读旧日志放行）；② `REGRESSION_TOLERANCE` 0.3 → 0（前提是锚已在干净树上重算）；③ collect 锚抬到实测；④ `batch_gate` 缺失脚本改失败、负退出码判失败；⑤ hook 加 pid 存活检查、原子建锁、git 失败 fail-closed；⑥ 层级门禁对未登记文件报错 |
| 跑什么 | 每项按 R-019 注入违规：删一个门禁脚本、把日志 mtime 改旧、把锚调高、加一个未登记文件 → 各自必须红；恢复后绿 |
| 什么算做完 | 6 项注入全部会红；`batch_gate` 20 步 + `[cov]` 在干净树上全绿（覆盖率回补之后） |
| 提交边界 | 纯 scripts / CI，1–2 个 commit；不动 `src/` |

#### 第 2 步 · 安全（对应审查阶段 0 + 阶段 1 的 P0 部分）

| 项 | 内容 |
|---|---|
| 改什么 | 先写钉子：P0-1、P0-2、P1-04、P1-03 各一条 strict xfail（`raises=AssertionError`），用**真实调用形态**（registry 里的工具名、裸相对路径、大小写与尾空格变体——R-018）；再改实现：子 agent 继承父 loop 的 evaluator 与 gateway、工厂层缺 evaluator 时报错；读类工具统一走路径作用域校验并拒绝凭据文件名；hard_deny 匹配做大小写与首尾空白归一 |
| 跑什么 | 定向跑权限类测试 → 全量 → `batch_gate` |
| 什么算做完 | 钉子先红后绿；修完 XPASS 即摘标；§11.4 的两条复现步骤在 HEAD 上不再成立 |
| 提交边界 | 2 个 commit：① 只加测试（strict xfail，套件保持绿）② 实现 + 摘标记。顺序不可颠倒 |

### 11.8 回滚方式

- 本节为纯文档：单 commit，回滚 = `git revert` 该提交（不改历史、不 force push）。
- 本轮零 `src/` 与 `tests/` 改动，无数据迁移、无行为变化。

### 11.9 诚实边界

- **一手实测**：§11.1 全部数字、§11.4 的两条 P0 复现与门禁现象、版本 / 标签 / CI 运行记录。
- **核验取数**：审查条目的逐条状态、三线清单里的规模数字，由五路只读核验给出。其中 16 项经独立抽检，15 项吻合；
  1 项偏差（≥10 参数函数，两路核验值 22 与 26 不一致）已改用一手实测值 22。审查清单的 40 条**没有逐条亲自复核**，
  P1 / P2 的「未修复」结论以核验为准。
- 覆盖率「增量约 87.9%」是总量差推算（新增语句 4,558、新增未覆盖 553），假定了 12-12 之前的代码覆盖率未变。
- 阶段 0–6 的 G1 / G2 / G4 / G5 / G6 / G11 / G12 内容无从得知（仓内无定义、无提交证据）；阶段 2 无任何提交提及。
- **本轮的一个副作用**：为取实测数刷新了 `tmp/coverage_run.log`（gitignore 的本地文件，`batch_gate` 的 `[cov]` 段读它）。
  旧日志（12-12）已被覆盖；此后本机 `batch_gate` 会显示 FAIL，原因是 A、C 两档回归——这是真实状态，不是本轮引入的回归。
- 梳理期间并行会话提交了 1 个发布路径修复，且该提交被反复 amend（哈希两次变化，故正文不引其哈希）；`src/` 零变化。
- 上一轮梳理的会话上下文已清空，本轮按 §1–§7 的先例立意；若诉求另有所指，以维护者口径为准。

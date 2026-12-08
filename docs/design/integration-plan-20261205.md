# 重构规划整合（2026-12-05）

> 性质：**规划，不施工**。输入为外部勘察报告《AgentNodes 现状评估与重构方案（2026-12-05）》，
> 与本仓三份在行规划对齐后给出可执行波次。
> 关联：[三轮路线](./agent-next-round-plan-20261204.md) ·
> [测试套件分析](./test-suite-analysis-20261204.md) ·
> [全局梳理与重规划](./global-review-20261205.md) ·
> [六阶段路线图](./agent-spine-roadmap-20261202.md)。
>
> 本文不替代上述任何一份；它只回答「勘察发现的 15 项问题，按什么顺序、在哪份规划的空隙里落地」。

## 1. 核对结果

勘察报告的关键断言已在本机逐条复算，结论如下。

| 断言 | 核对 | 证据 |
|---|---|---|
| HEAD `cad72224`、领先 origin 9 提交、9 提交 `src/` 零改动 | ✅ 属实 | `git log @{u}..HEAD -- src/` 为空；9 提交只动测试/基线/文档 |
| 工作树 8 个 `src/` 文件在途 | ✅ 属实 | `goal/completion_strategy.py`、`evals/run_evals*.py`、`loop/core.py`、`plugins/executor.py`、`memory/persistent.py`、`session/service.py`、`session/state/event_store.py` |
| collect 锚 `min_collected=7178`，实测 9,482 | ✅ 属实 | `tests/baselines/collect_anchor.json`；`--collect-only` 9,482 |
| 复杂度锚文件未跟踪，锚值 14，未接线 | ✅ 属实 | `git ls-files` 为空；`complexity_anchor.json = {"max_violations": 14}`；`batch_gate.cmd` 与 CI 均无 C901/complexity 引用 |
| 覆盖率 0.3pp 容差、CI 零调用 | ✅ 属实 | `cov_gate.py:230/246` 为 `pct < anchor - 0.3`；四个 workflow 均无 `cov_gate` |
| 分档定义陈旧 | ✅ 属实 | `cov_gate.py:51` B 档仍含 `apps/study/`、`apps/goal/`、`apps/hypothesis`，前两者已不存在；`EXTERNAL_HEAVY` 列 6 目录已删 |
| kernel 品牌字面量 | ✅ 属实 | `prompt/builder.py:174`、`compact/core.py:594` |
| kernel→apps 运行时耦合 | ✅ 属实，且**比报告更多** | 除 `resolve("goal.store")`/`resolve("hypothesis.auto_creator")` 外，还有 `context/injector.py:120/228` 的 `goal.context`、`:355` 的 `hypothesis.registry` |
| schema 双份 | ✅ 属实 | `foundation/storage/schema_port.py:69-113` 四表；`kernel/session/db.py:75-195` 同四表 + `:305` `permission_requests` |
| `layer_matrix.py:55` 陈旧条目 | ✅ 属实 | `agentnodes.kernel.scheduled_research` → L3，实际代码在 `apps/scheduled_research`（L2） |
| `interfaces/api/session/` 再导出门面 | ✅ 大体属实 | 14 个 `.py`（报告说 13，差额为 `__init__.py`） |
| batch_gate 步骤分母 | ✅ 已修复（勘察时属实） | 15 个编号步骤的 echo 分母已统一为 `/15`（`[1/15]`…`[15/15]`）；`[opt] graphify` 与 `[cov] coverage` 保留在编号之外 |

### 1.1 三处必须修正（否则规划会踩到项目纪律）

1. **不能删未跟踪的复杂度锚文件。** 报告建议「删掉未跟踪文件，确立 C901=0 唯一口径」；但该文件属于并行会话在制工作，L0 原则 3 与操作清单第 3 条要求「未请求 → 不动」。当前有效门禁本来就是 0，未接线文件不构成护栏放宽；真正的红线是**不要把锚 14 接线**。⇒ 改为：确认归属后由维护者决定，二选一（保持未跟踪 / 提交但锚改 0 且接线），本规划不代做。
2. **波次命名不能叫「阶段 4/5/6」。** 本仓已有六阶段路线图的阶段 1–6，且阶段 4 已落地记忆三标签与召回断言集。报告用它指「体量/参数/路线收口」会造成文档歧义。⇒ 本文改用 **W0–W5（wave）**。
3. **CI 接入 cov_gate 不是加一行。** `cov_gate.py` 只判定日志，CI 需先跑 `pytest --cov` 生成日志；直接塞进 PR gate 会显著拉长 CI。⇒ 建议先进 `nightly-eval.yml`，PR gate 只保留「日志存在时必须判定」的条件步。

## 2. 前置条件：在途收口（W0 之前）

这是勘察报告列为风险、却没有放进阶段计划的一项，也是全部护栏工作的可信基线。

| 项 | 动作 |
|---|---|
| 9 个未推送提交 | 确认后 push（`git status` + `git log` 已核对，无 force、无越界）|
| 8 个在途 `src/` 文件 | 由所属会话提交或明确转交；未收口前**不改其所在文件**、不以当前树跑出的门禁数字作为基线 |
| 覆盖率锚 | 当前 A 93.0 / B 88.5 / C 92.7 / H 86.0 / total 89.4 已在 HEAD `cad72224` 抬回；在途提交落地后需复算一次 |
| 既有 strict xfail | 阶段 4 批 C 的 7 条、shell 绕过 2 条、M3-C 2 条均为**目标态钉子**，不得当作当前态绿灯统计 |

**放行判据**：工作树 `src/` 无在途改动，全量 pytest 0 failed，batch_gate ALL GREEN。

## 3. 波次总览

| 波次 | 内容 | 对应勘察项 | 前置 |
|---|---|---|---|
| W0 | 护栏复位 | I1 / I2 / I3 / I13 | §2 在途收口 |
| W1 | 边界收口 | I4 / I5 / I6 | W0 |
| W2 | 真相归一 | I7 / I8 / 重复窗口 | W1（避免与边界改动争用同文件）|
| W3 | 运行效率 | I10 六项 | W0；与 W1/W2 可并行，但须独占 `stream.py` / `projector.py` |
| W4 | 体量与参数收敛 | I9 / LoopSpec 迁移 | W1（**必须先做完边界，否则拆完还要再拆**）|
| W5 | 六阶段路线收口 | 批 C 转绿 / 4-① / 5-① / 6-① | 各专项独立 |

W3 与 W1/W2 是两条独立轨道，但共享 `loop/core.py` 与 `session/service.py`，须错开提交。

## 4. 各波次可执行细节

统一形态：**改什么 → 跑什么 → 什么算做完 → 提交边界**。删除一律末位工序、主体与删除分两个 commit（R-020）。

### W0 · 护栏复位（零行为变更）

- **改什么**：① collect 锚抬到实测并留小余量，判定改为相对上次快照跌幅超阈值即红；② 覆盖率容差收到 0、分档按现行目录重建（B 档只剩 `apps/goal/`）、`EXTERNAL_HEAVY` 清理；③ `cov_gate` 进 nightly，PR gate 保留条件判定；④ batch_gate 步骤分母统一（✅ 已完成）；⑤ 复杂度锚归属裁决（§1.1 第 1 条）。
- **跑什么**：`pytest tests --collect-only -q -p no:hypothesispytest -p no:hypothesis`；`scripts/cov_gate.py tmp/coverage_run.log`；`scripts/batch_gate.cmd`。
- **什么算做完**：四条注入验证通过——删 1 个测试文件 → collect 红；某档降 0.4pp → cov 红；注入 C901=16 → ruff 与 lint 守卫红；batch_gate ALL GREEN。注入验证脚本放 `tmp/`，**验完即删，不留在仓库**。
- **提交边界**：锚文件、脚本改动、文档各 1 commit。

### W1 · 边界收口（架构主目标）

- **改什么**：① `prompt/builder.py:174` 与 `compact/core.py:594` 的品牌/领域字面量下沉 L2 或配置；② `check_kernel_nouns.py` 补 `goal`/`hypothesis`/`cron` 词表，**先按 ADR 定死「通用概念」白名单**避免误伤 `LoopStrategy`；③ 盘点全部 `resolve()` 调用点（本次实测至少 6 处），把 kernel→apps 运行时耦合改为「L2 注册实现 + kernel 只认 Protocol」；④ `interfaces/api/session/` 收敛为单 façade。
- **跑什么**：`grep` 字面量与 `resolve()` 全量；`check_dangling_imports.py --layers`；`check_kernel_scc.py`；全量 pytest；batch_gate。
- **什么算做完**：kernel 内品牌/领域字面量 0；静态与运行时 L3→L2 直接依赖均 0；session 门面文件 ≤3；上行违规仍 0、SCC 仍 0、全量绿。
- **提交边界**：每个子项 1 commit；façade 收敛的删除部分单独 1 commit。

### W2 · 真相归一（schema 与重复）

- **改什么**：① 以 `schema_port.py` 为唯一 DDL 源，`db.py` 引用之（`permission_requests` 需明确保留在 db 还是上移）；② `run_evals.py` / `run_evals_llm.py` 的 `_repo_root()` 抽共享模块；③ `file_tools`/`restore_tools` 14 窗口重复收敛；④ 跨文件重复窗口总数写入基线断言（防回升）。provider 36 窗口按既有「配置驱动」结论保留并登记。
- **什么算做完**：会话表 DDL 全仓唯一；两个 eval 文件 import 同一 helper；重复窗口降到绝对值目标且基线断言存在；全量绿。
- **提交边界**：schema 1 commit（风险最高）、helper 1 commit、重复收敛 1 commit。

### W3 · 运行效率

- **改什么**：I10 六项——text_delta 批量/延迟落库、emit 走 `to_thread`；Projector 连接复用；工具注册表进程级缓存；`LLMConfig` 进程级 memo；memory 按 mtime 缓存 + `PersistentMemory` 单例。
- **跑什么**：先写绝对值断言（每 500-token 消息的 event_log 行数/事务数、单次 emit 延迟上限、`find_relevant` N=100 延迟上限），用 R-010 钉目标态；再逐项改实现。
- **什么算做完**：三项延迟/行数断言达标；**SSE wire 事件名、顺序、收尾语义逐字不变**；全量零回归。
- **提交边界**：每项 1 commit，测试先行与实现分 commit。

### W4 · 体量与参数收敛

- **改什么**：拆 `session/service.py`（1,980）、`apps/goal/store.py`（1,809）、`loop/core.py`（1,745）三个单体，按职责切模块、**不改公开 API**；≥80 行函数降到 ≤60；LoopSpec 迁移（136 调用点中 134 个散点 → `spec=` 入口）。
- **什么算做完**：≥1000 行文件 7 → ≤2；≥80 行函数 106 → ≤60；`spec=` 调用点 ≥90%；每批全量 + batch_gate + 架构图数字同步。
- **提交边界**：一轮一 commit；文件名/模块边界变更需先更新 `code-map.md`。

### W5 · 六阶段路线收口

- **批 C**：7 条 strict xfail 转绿后摘 marker，XPASS 变红是机制自证；依赖用户已启动的卡 `ddd5103c`（语义召回弱正相关），本规划不重复。
- **4-①**：上下文每段能回答用途/来源/预算三问，豁免段写明归属裁决。
- **5-①/5-②**：harness 台账逐条判定。
- **6-①**：成本核算贯通 scorecard 与持久化（在途 `executor.py` 已补 4 个预算键）。
- **提交边界**：各专项独立，删除末位。

## 5. 明确不做

- 不删未跟踪的复杂度锚文件（§1.1 第 1 条）；不把锚 14 接线。
- 不动并行会话在途的 8 个 `src/` 文件和其暂存项。
- 不引入第三方配置库；不把构造参数并进 settings；不改外部 env 约定。
- 不重建 GraphEngine；不做 payload 黑名单与 shell 沙箱（形态⑤ 另立裁决）。
- 不重复已启动卡 `ddd5103c` 的语义召回工作，也不重复 shell 绕过测试集的在制工作。

## 6. 诚实边界

- 勘察报告的性能时延数字为单方提供，本规划未复算；W3 的绝对值断言先量现状再定目标。
- 本次核对采于 HEAD `cad72224` 与 44 项未提交的工作树；在途收口后所有数字需重测。
- 「重复窗口 224 组」仅为扫描线索，除已人工核验的 14 组外不得按数量直接抽基类（R-014 抽象空转教训）。
- 本文件只规划，未修改任何源码、测试或门禁配置。

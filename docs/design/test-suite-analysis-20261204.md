# 全量测试套件：分析与优化（2026-12-04）

> 阶段 3 批 2 的产出。诉求原文：「能否对所有单元测试案例进行分析一下，看看能否讲测试归类
> 并且优化一下，看看能否优化性能，维度以及其他方面，为后续跑全量案例的时候可以更加迅速」。
>
> **本文的纪律**：所有数字都是**本机实测**（2026-12-04，Windows / Python 3.13 / 12 核），
> 不是估算；口径写在每张表旁边。优化前后都用**同一条命令**复测。

---

## 1. 结论速览

| # | 结论 | 证据 |
|---|---|---|
| 1 | 套件是**长尾型**：文件数多、单文件很轻、少数文件极重 | **600 文件 / 9,185 case**（`--collect-only` 实测，见 §2.1）；时长中位 0.1s vs 均值 0.77s；**21 个文件占 57.1% 的时间**（最长单文件 30.6s；旧基线里曾是 418s） |
| 2 | 慢的根因高度集中：**全仓扫描**（4 类文件）+ **参数化放大** + **重复调用** | 见 §4：7 个测试文件做全仓 `rglob`+AST 扫描；`test_dead_code_no_imports.py` 一个文件做了约 5.3 万次文件读取 |
| 3 | 已修 4 处热点，合计省下约 **35s 串行**（40.1s → 4.9s，−88%） | `test_dead_code_no_imports.py` 21.30s → 0.62s（34×）；`test_legacy_audit.py` 12.72s → 1.54s（8.3×，且**生产侧**审计器同步 2.90s → 0.39s） |
| 4 | CI 的分片成本模型**已严重失真**：202 条幽灵条目占旧基线 **69.1%** 的时间预算，另有 288 个文件**从未计时** | §6.1（用 CI 自己的 `.shard-timings.json` 体检得出） |
| 5 | **采集脚本本身有 bug**：pytest ≥9 的 `--durations=0` 仍会隐藏 <5ms 的时长 ⇒「全是快用例」的文件在基线里**整条消失**（实测 **217/599 = 36%**） | §6.2.1；已修 `scripts/collect_shard_timings.py`（补 `--durations-min=0` + 覆盖率自检） |
| 6 | 三份 lane 白名单里有 **21 个幽灵条目**（文件已删、条目还在） | `tests/conftest.py`：e2e 16 项中 7 项已删、slow 21 项中 14 项已删 |
| 7 | 重建后 **CI 分片均衡度从 max/mean 1.35 回到 1.00**；PR 门墙钟 **57.0s → 50.4s**，主干全量 **155.1s → 115.1s** | §6.3（用真实耗时回测两套成本模型） |
| 8 | 本地并行加速依赖 `pytest-xdist` **已声明（已解）** | 落地提交 `4f5c0c8e`：`pyproject.toml` 的 dev extra 现含 `"pytest-xdist>=3.0"`（构建出的 wheel METADATA 已确认 `Requires-Dist: pytest-xdist>=3.0; extra == "dev"`）；`docs/guides/test-marker-lanes-design.md` §9 的「xdist 已卸载」已改为带「更正（2026-12-04）」标注的过期结论 ⇒ 三方口径已一致（见 §8 已结案项） |

---

## 2. 套件画像

### 2.1 规模

| 项 | 实测 | 口径 |
|---|---|---|
| 测试文件 | **600** | `tests/` 顶层 `test_*.py`（`tests/attic/` 由 `collect_ignore_glob` 排除，另有 **29** 份历史件） |
| 收集到的 case | **9,185** | `pytest --collect-only -q` 实测（**2026-12-04 19:47 的 `455afd63` 口径**；同树两次收集逐条相同，差 0）|
| 每文件 case 数 | 中位 **12** / 均值 **15.3** / 最大 **83**（`test_cli_command_surface.py`） | 按 600 文件的收集 nodeid 计 |
| case 数分档 | 1–5：98 文件 · 6–20：359 · 21–60：136 · >60：7 | 同上 |
| 车道用例数 | llm **41** · e2e **118** · slow **287** · PR 门 **8,743**（442 被反选） | `pytest --collect-only -m "<lane>"` 实测（同一次隔离收集）|

**两个口径必须分开看，不要互换**：

| 口径 | 数字 | 含义 |
|---|---|---|
| **pytest 收集**（本表） | **600 文件 / 9,185 case** | 「现在跑 pytest 会跑多少」——用例数、车道数、每文件分布都按它算 |
| **分片成本基线**（§6） | **599 文件** | `.shard-timings.json` 的**文件级耗时条目**——采集于 13:07，`a5de916e` 新增的 `tests/test_eval_golden_alignment.py`（3 用例）**不在其中**，LPT 按默认 1.0s 兜底 |

> **「9,179 → 9,185」的归因（已用 nodeid 差分钉死，不是估算）**：
> 文档基线 commit `0f989a64`（13:07）收集 **9,182**，`455afd63`（19:47）收集 **9,185**，
> 差分结果：**新增 3 条、删除 0 条，全部来自 `tests/test_eval_golden_alignment.py`**（`a5de916e` 新增文件）。
> 再往前 9,179 → 9,182 的 +3 来自 `ef378527` 在 `tests/test_legacy_audit.py` 新增的 3 条预筛契约测试。
> ⇒ **两次漂移都是「当日新增测试文件/用例」，零删除**，不是收集不确定性。
>
> **passed/skipped 拆分随环境变**（同一 commit、同一收集集）：
> 隔离 worktree **8,995 passed + 188 skipped + 2 xfailed**；主工作区（19:54 脏树实测）**8,998 + 185 + 2**。
> 两边总数同为 **9,185**；相差的 3 条 skip 已逐条核对为 **webui 静态资源相关用例**——
> `webui/static/` 被 `.gitignore` 忽略（不随 worktree 检出），隔离树里没有该目录 ⇒ 相关用例转 skip。
> **写「主工作区带构建产物」是本机事实，不是仓内保证**（CI 与干净检出都不含该目录）。
>
> **口径提醒**：`.pytest_cache/v/cache/nodeids` 里是累积值（含历史上被删/被改名用例的 nodeid），
> 会高于实际收集数。**以 `--collect-only` 的 9,185 为准**，不要用缓存里的数字对外引用。

### 2.2 时长分布（串行口径）

旧基线（`.shard-timings.json`，2026-10-08 实测）给出的形状：

| 指标 | 数值 |
|---|---|
| 覆盖文件 | 313 条（含 202 条幽灵） |
| 合计 | 1,017.5s |
| 中位 / 均值 | 0.27s / 1.98s |
| 前 5 个文件占比 | **54.5%** |
| 前 50 个文件占比 | **80.5%** |

**重建后的基线**（2026-12-04 串行实测，599/599 全覆盖）：

| 指标 | 数值 |
|---|---|
| 覆盖文件 | **599 / 599**（完整） |
| 合计 | **460.4s** |
| 中位 / 最长 | 0.1s / 30.6s |
| ≥5s 的文件 | **21 个，合计 263.1s = 总额 57.1%** |
| ≥30s 的文件 | 1 个（`test_m2c_persistence.py` 30.6s） |

**形状判读**：旧基线里均值是中位的 7.3 倍，是典型长尾；
新基线更极端——**57% 的时间在 21 个文件上**。
**优化策略因此不是「全面提速」，而是「打掉头部几个 + 让成本模型跟上现实」**。

### 2.3 用例级 vs 文件级

慢点几乎全在**文件级**而非用例级：单文件耗时 = 该文件所有 case 的**共享前置**
（全仓扫描、子进程启动、模块级 import）摊到每个 case 上。
例：`test_dead_code_no_imports.py` 的 66 个参数化 case 各自重扫全仓——
**参数化把「一次扫描」变成了 66 次**（§4.1）。

---

## 3. 归类：三轴

用户要「把测试归类」。本仓已有一套 lane（llm/e2e/slow），但它是**单轴**的
（按「要不要进 PR 门」分），**不能回答「为什么慢」「能不能并行」**。
本节提出**三轴**分类——每一轴都对应一个可执行的处置动作。

### 3.1 轴一 · 开销档位（回答「谁慢」）

| 档位 | 判定（串行实测秒数） | 处置 |
|---|---|---|
| **fast** | < 0.5s | 进 PR 门，随分片跑 |
| **mid** | 0.5–5s | 进 PR 门（不必特殊处理） |
| **heavy** | 5–30s | 进 PR 门，但**必须**登记进 `slow` 白名单（成本模型要看见它） |
| **monster** | > 30s | 单独考虑：优先**优化**（拆文件/缓存/预筛），优化无果再考虑移出 PR 门 |

> 判定阈值沿用 `pyproject.toml` 里 `slow` marker 的既有定义（">~5s wall time"），
> 不是我新发明的口径。

### 3.2 轴二 · 外部依赖（回答「能不能并行 / 会不会互相污染」）

| 类别 | 特征 | 并行安全性 | 处置 |
|---|---|---|---|
| **纯内存** | 无文件/网络/DB | 安全 | 默认 |
| **全仓扫描** | `rglob` + AST/tokenize 扫 `src/`+`tests/` | 安全但**吃 CPU**（并行时互相抢核） | 优化首要目标（§4.1/§4.2） |
| **子进程** | `subprocess` 拉 uvicorn / node / git | 有端口/文件竞争 | 归 e2e 车道，**不与其它 lane 混跑** |
| **真实外网 / LLM** | 真 provider、真 DDGS | 依赖凭据 | 归 llm 车道 |
| **真实用户目录写入** | 绕过 home 沙箱 | 会污染宿主 | 金丝雀 fixture 兜底（`tests/conftest.py::_guard_real_config`） |

> 轴二是 `docs/guides/test-marker-lanes-design.md` §9 那条血的教训
> （「lane 白名单不是分类标签，是**进程隔离契约**」）的推广。

### 3.3 轴三 · 语义车道（回答「进不进 PR 门」）

沿用仓库既有三车道（`llm` / `e2e` / `slow`），本批只做**清理与刷新**（§7），
不新造车道——理由见 §8 待裁决项 3。

---

## 4. 慢的根因：四类

### 4.1 全仓扫描 × 参数化放大

`tests/test_dead_code_no_imports.py`：33 个已删模块 → 66 个参数化 case，
**每个 case 都重新遍历全仓 + AST 解析 473 个 .py + 336 个 .ts**
⇒ 约 **5.3 万次文件读取**。

### 4.2 全仓扫描 × 重复调用

`tests/test_settings.py`：3 个各自独立的全 `src/` 扫描（`_scan_settings_reads` /
`_scan_reads` / `test_settings_call_sites_use_the_declared_getter` 里的内联扫描），
每个 case 各调一次 ⇒ 同一棵树被读 5–6 遍。

`tests/test_legacy_audit.py`：3 次全仓审计（1087 个 .py，每个都要 AST parse +
两遍 tokenize）⇒ 单次审计 2.90s。

`tests/test_architecture_gates.py`：`_imports()` 把同一个文件反复 AST 解析
（平台层 / context hub / 图形引擎多条门禁各来一遍）。

### 4.3 子进程 / 真实 IO

`test_no_dangling_imports` 拉起 `scripts/arch/check_dangling_imports.py` 子进程
（1.86s）——这类**不能靠缓存优化**（子进程有自己的世界），只能靠「少跑」或「跑得更快」。

### 4.4 每用例的固定开销

`tests/conftest.py` 有 11 个 autouse fixture（halt 重置、LLM 环境清洗、
工作区隔离、日志状态恢复、会话服务释放、gate flag 快照……），**每个 case 都要过一遍**。
单看每个都很轻，但 ×9,800 个 case 就是可观的一块底噪。
**本批没有动它**——动它风险高（顺序敏感性是本仓已知的 flake 源），
只在 §8 记为「后续可量」。

---

## 5. 已落地的优化（before / after）

复测口径：`pytest <file> -q -p no:hypothesispytest -p no:hypothesis --durations=0`，
按文件聚合 setup+call+teardown 三段（before 列是改动前同口径实测）。

| 文件 | before | after | 手法 | 语义是否变化 |
|---|---|---|---|---|
| `tests/test_dead_code_no_imports.py` | 21.30s | **0.62s**（34×） | `functools.lru_cache` 缓存全仓 import 索引（每文件只解析一次） | 否（判定逻辑逐字保留：仍是「import 名含该模块名」的子串判定） |
| `tests/test_legacy_audit.py` | 12.72s | **1.54s**（8.3×） | ①**生产侧**加字面量预筛（审计器 2.90s → 0.39s）②测试侧其余用例复用同一结果 | 否（改动前后全仓审计发现 **49 条逐条全等**，`to_dict()` JSON 完全一致） |
| `tests/test_settings.py` | 3.34s | **0.38s**（8.8×） | 3 个全 `src/` 扫描各自 `lru_cache` | 否（扫描是纯函数，输入只有仓库源码） |
| `tests/test_architecture_gates.py` | 2.73s | **2.40s** | `_imports(path)` 加 `lru_cache`（每个文件只 AST 解析一次）；剩下 1.86s 是**子进程**跑 `check_dangling_imports.py`，缓存不了 | 否 |
| **合计** | **40.09s** | **4.94s** | | **−35.2s（−88%）** |


### 5.1 本地并行墙钟**没有**变——这很正常

| 口径 | 改动前 | 改动后 |
|---|---|---|
| 本地全量 `-n 12 --dist loadgroup` | 113.61s | **112.62s**（用例数完全一致：8,992 passed / 185 skipped / 2 xfailed） |

**为什么没降**：并行墙钟由**最慢的那个 worker**决定，而不是总工作量。
被优化的 4 个文件原先合计 40s 串行，但它们与其它文件**并行**跑，
从来不是瓶颈（最长的单文件 30.6s）。⇒ 省下的 35s 串行工作量在并行下被摊平了。

**收益落在别处**（这才是 CI 真正吃的地方）：

| 受益方 | 机制 | 收益 |
|---|---|---|
| **CI 的每个 shard job** | 每个 shard **串行**跑 pytest | 串行工作量 −35s（全 suite 460.4s 里） |
| **CI 的分片均衡度** | 成本模型从「1.35」回到「1.00」 | PR 门 57.0s → **50.4s**；主干全量 155.1s → **115.1s** |
| **PR 门的覆盖面** | 两个优化过的文件退出 `slow` 车道 | 回到 PR 门跑（原先被反选） |

### 5.2 生产侧预筛：为什么是**可证明安全**的

`legacy_audit` 的审计器只产出四类发现，而每一类都以**字面量**出现在源码里：

1. `_run_loop_core`（定义 / 真调用 / 文档提及）
2. `engine=`（关键字参数：`engine="legacy"` / `engine=engine`）
3. `AGENTNODES_ENGINE` / `AGENTNODES_SKELETON`（开关名读点 / 提及）

⇒ **不含任一触发词的文件必然零发现**，可以整文件跳过 AST + 两遍 tokenize。
触发词取各检测层的**最宽松**形式（`engine\s*=` 不带 `\b`，与文本层正则同形），
保证过滤是原逻辑的**超集**——宁可多扫也不漏扫。

**验证方式**：改动前后各跑一次全仓审计，比对 `to_dict()` 的 JSON ⇒ **完全一致**
（49 条发现、`scanned_files` 1087、`scanned_lines` 237227 三项全等）。
这是「优化不改变行为」的**数据证据**，不是推断。

---

## 6. 分片基线：体检与重建

> **口径指针**：本节的 **599** 是 **13:07 分片基线采集时点**的**文件级耗时条目数**（`.shard-timings.json`），
> 与 §2.1 当前的 **600 文件 / 9,185 case**（pytest 收集口径）**不同源、不可互换**：
> 差的那 1 个文件是 `a5de916e` 新增的 `tests/test_eval_golden_alignment.py`（3 用例），
> 它不在分片基线里 ⇒ LPT 按默认 1.0s 计（`pytest_shard.py::_cost`）。

### 6.1 旧基线的三宗罪（用 CI 自己的 `.shard-timings.json` 体检）

| 症状 | 实测 | 后果 |
|---|---|---|
| **幽灵条目** | 313 条里 **202 条**指向**已删除**的文件 | 旧基线合计 1,017.5s 中有 **702.7s（69.1%）** 是「已经不存在的文件的耗时」 |
| **从未计时** | 存活的 599 个文件里只有 311 个有条目 ⇒ **288 个新文件从未计时** | 这些文件在 LPT 装箱里按默认 1.0s 计（`pytest_shard.py::_cost`），真实的重文件被当成轻文件 |
| **巨兽残留** | `test_alpha_zoo.py`（**418.3s**，旧基线里最重）早已随 alpha_zoo 移除 | LPT 会为它单独开一个桶 → 4 个 shard 里有一个的成本模型完全失真 |

⇒ CI 的 `--mode time-aware` 分片（LPT 装箱）拿的是一份**70% 是废纸**的成本模型。

### 6.2 重建口径

| 项 | 取值 | 理由 |
|---|---|---|
| 采集方式 | `scripts/collect_shard_timings.py`（仓库自带） | 聚合 `pytest --durations=0` → 每文件秒数 |
| **串行**跑 | 是 | **CI 的每个 shard job 就是串行跑 pytest 的**（`.github/workflows/tests.yml` 的 `unit` job 没有 `-n`）⇒ 基线必须与执行口径一致 |
| 过滤 | 不带 `-m`（全量，含 llm/e2e/slow） | 与 push-to-main 的全量 lane 对齐 |
| 排除 | `--ignore=tests/test_session_triggers.py`（脚本内置） | 该文件已随 legacy 退役，实际不存在 |

### 6.2.1 采集脚本自身的 bug（pytest ≥ 9）

第一次重建跑完，只得到 **382 / 599** 个文件的条目——**217 个文件（36%）在基线里消失**。
查下去发现不是环境问题，是**脚本的假设过期了**：

```
$ pytest tests/test_agent_budget.py --durations=0 -q
0.18s teardown tests/test_agent_budget.py::TestUsageFromResponse::test_total_preferred
0.01s setup    tests/test_agent_budget.py::TestUsageFromResponse::test_total_preferred
(57 durations < 0.005s hidden.  Use -vv to show these durations.)
```

**pytest ≥ 9 的 `--durations=0` 只表示「不截断条数」，仍会隐藏 < 5ms 的时长。**
于是「一个文件里所有用例都快」⇒ **一条时长行都没有** ⇒ 该文件在基线里**整条消失**
⇒ LPT 装箱时按默认 **1.0s** 计（把轻文件当重文件）。

修法（已落到 `scripts/collect_shard_timings.py`）：

| 改动 | 作用 |
|---|---|
| 加 `--durations-min=0` | 把隐藏下限降到 0 ⇒ 全量条目可见（实测同一文件 3 行 → 60 行）|
| 放宽 `DURATION_RE` 的 nodeid 捕获 | 参数化 id 里**可能含空格**（`test_x[case one]`）⇒ 原来的 `\S+::\S+` 会把整行丢掉 |
| 采集完打印**覆盖率自检** | `coverage: N/M test files have timing data`（缺失时列出样例）——让「基线不完整」这件事**每次重建都看得见**，而不是像这次一样静默 |

> **教训**：`--durations=0` 这个名字很有误导性。它在 pytest 9 之前等价于「全量」，
> 之后只等价于「不截断条数」。**成本模型的采集脚本必须自证覆盖率**——
> 这条已经写进脚本的输出里。


### 6.3 重建前后：分片均衡度对比

**重建结果**：**599 / 599 个文件全覆盖**（覆盖率自检输出 `coverage: 599/599 test files have timing data (complete)`），
合计 **460.4s**，最长 30.6s，中位 0.1s。

用**新基线的真实耗时**去回测两套成本模型的**分片分配结果**（4 shard，LPT 装箱）：

| 口径 | 旧成本模型 | 新成本模型 |
|---|---|---|
| 模型预估负载 | 150.7 × 4 | 115.1 × 4 |
| **实际**负载（用真值回测） | 107.6 / **155.1** / 89.1 / 108.7 → max/mean **1.35** | 115.1 / 115.1 / 115.1 / 115.1 → max/mean **1.00** |
| 无基线兜底（按 1.0s 计）的文件 | **288** | **0** |
| ⇒ push-to-main 全量 lane 墙钟（最慢片） | **155.1s** | **115.1s（−25.8%）** |
| ⇒ PR lane 墙钟（最慢片） | **57.0s**（max/mean 1.17） | **50.4s（−11.6%）**（max/mean 1.03） |

> PR lane 的口径：**先按全量装箱**（成本模型不知道 `-m` 过滤），**再**反选
> llm/e2e/slow 车道文件——这才是 CI 现在的实际行为。

**最要命的一条**：旧基线里 **288 个文件从未计时**，其中 **13 个是真重文件**（合计 **176.8s**，
占全 suite 38%）——旧模型把它们统统按 **1.0s** 的轻文件算：

| 文件 | 真实耗时 | 旧模型认为 |
|---|---|---|
| `test_m2c_persistence.py` | 30.6s | 1.0s |
| `test_graph_engine_fanout_t2.py` | 28.2s | 1.0s |
| `test_sse_e2e.py` | 25.7s | 1.0s |
| `test_gateway_timeout_and_strict_history.py` | 15.4s | 1.0s |
| `test_scripts_arch.py` | 11.8s | 1.0s |
| `test_isolation_pilot.py` | 11.4s | 1.0s |
| `test_dead_params.py` | 10.1s | 1.0s |
| `test_bare_loop_differential.py` | 10.0s | 1.0s |
| 其余 5 个 | 合计 33.9s | 各 1.0s |

⇒ 这 13 个文件被**均匀摊到 4 个片**上，每个片凭空多背 ~44s，而真正的重文件
（幽灵条目占的 702.7s）**一个都不存在**。均衡度是假的。

### 6.4 重建后慢文件分布（新基线）

| 档位 | 文件数 |
|---|---|
| ≥ 30s | 1 |
| 5–30s | 20 |
| 1–5s | 65 |
| 0.5–1s | 54 |
| 0–0.5s | 251 |
| ≈0s（全部阶段都 < 5ms） | 208 |

**21 个 ≥5s 的文件合计 263.1s = 全 suite 的 57.1%** ⇒
「快文件再多也没用」：一半以上的时间集中在 21 个文件上。


---

## 7. 车道白名单刷新

`tests/conftest.py` 的三个白名单是「**按文件名**」的集中打标表
（`pytest_collection_modifyitems`）。本批做了两件事：

1. **清幽灵**：删掉 21 条指向已删文件的条目
   （e2e 7 条：`test_goal_e2e` / `test_study_e2e_api` / `test_study_e2e_integration` /
   `test_integration` / `test_p3_integration` / `test_e2e_full_flow` / `test_webui_e2e_playwright`；
   slow 14 条）。
   *幽灵条目不产生任何标记——它们唯一的实际效果是让白名单失真：
   「这个文件为什么没进 e2e 车道」再也查不出答案（文件已经不存在了）。*
2. **按新基线刷新 `slow`**：判据仍是「串行实测 ≥ 5s」（沿用 `pyproject.toml`
   里 `slow` marker 的既有定义），但阈值以下的是**新数据**。

| 白名单 | 清理前 | 清理后 |
|---|---|---|
| `llm` | 6（无幽灵） | 6（不变） |
| `e2e` | 16（**7 幽灵**） | **9**（幽灵 0） |
| `slow` | 21（**14 幽灵**） | **21**（幽灵 0，按新基线 ≥5s **全量重算**） |

**slow 车道换血**：旧列表（按 2026-10-08 的旧基线）里 **14 项是幽灵**，
同时**漏掉了 13 个真正 ≥5s 的重文件**（最重的 `test_m2c_persistence.py` 30.6s 压根没进列表）。
新列表是按 2026-12-04 重建的基线**全量重算**的 21 项。

**两个文件因为本批优化而「退出」slow 车道**（这就是优化的直接收益）：

| 文件 | 旧实测 | 新实测 |
|---|---|---|
| `test_dead_code_no_imports.py` | 75.2s | **0.62s** ⇒ 回到 PR 门 |
| `test_legacy_audit.py` | 12.7s | **1.54s** ⇒ 回到 PR 门 |

PR lane 因此少了 2 个重文件（合计约 15.6s），且新增排除 19 个真重文件
（合计约 247.5s）——PR 门只跑 **564 个文件 / 195.5s**（4 片各约 48.9s）。


---

## 8. 建议与未做（待裁决）

> **已结案（原第 1 项）**：`pytest-xdist` 的依赖口径——`pyproject.toml` 的 dev extra 现含
> `"pytest-xdist>=3.0"`（构建出的 wheel METADATA 已确认 `Requires-Dist: pytest-xdist>=3.0; extra == "dev"`），
> 本地默认全量命令依赖它；`docs/guides/test-marker-lanes-design.md` §9 的「xdist 已卸载」也在同一提交中
> 改为带「更正（2026-12-04）」标注的过期结论。**依赖声明 + 文档更正一并结案，该项不再待裁决**。
> 落地提交：`4f5c0c8e`——*fix(deps): dev extra 声明 pytest-xdist（默认全量命令依赖）+ 修正文档过期结论*。

| # | 项 | 建议 | 为什么没在本批做 |
|---|---|---|---|
| 2 | conftest 的 **11 个 autouse fixture** 是每 case 的固定底噪 | 量一次「空测试」的 fixture 成本，再决定是否合并/降级 | 本仓已知的顺序敏感性来源（`known-test-defects-20261104.md`），动它风险高于收益 |
| 3 | 「按开销档位」这条轴目前只在**文档**里 | 考虑把 heavy/monster 做成机器可读清单（类似 `slow` 但更细） | 新造一套机制会和既有 lane 重复；先看 §7 刷新后的车道够不够用 |
| 4 | CI 的 PR lane 用**同一份 shard 列表**跑全量与过滤版（成本模型不知道 `-m` 过滤） | PR lane 应在装箱前就排除车道文件（`pytest_shard.py` 已有 `--exclude`，但 CI 没用） | **优先级已下降**：新基线把 PR lane 的均衡度做到 max/mean **1.03**（旧模型 1.17），收益不大；而改 CI 矩阵属于工作流变更，需要单独批次 + 验证 |
| 5 | **xdist 多 worker 共享同一份 user sqlite** ⇒ 本地并行全量偶发 `database is locked` | 见 §8.1：**①（每 worker 独立 user DB）+ ②（裸连接补并发保护）均已落地并通过隔离验证**（`conftest.py` monkeypatch + `_home_sandbox.worker_user_db_dir()`，零 `src/` 改动；隔离树三轮全量 sqlite lock 族归零）| 属**既有缺陷**，非本批改动引入；两条修法已补齐并按「同一命令 ≥3 轮」复测 ⇒ **该偶发项已修** |

### 8.1 已知偶发项：xdist 多 worker 共享同一份 user sqlite（2026-12-04 复核时实测到，非本批引入）· **① + ② 均已落地并隔离验证 ⇒ 已修**

**现象**：本地 `pytest tests -n 12 --dist loadgroup` 偶发红，全在
`tests/test_security_hardening.py::TestSessionIDOR`，根异常
`sqlite3.OperationalError: database is locked`。

**机制**：

- `tests/_home_sandbox.py:50` 的 `SANDBOX_HOME` 是**仓内一份**目录（不是每 worker 一份）；
- `get_user_db()` 落到 `Path.home() / ".agentnodes"` ⇒ 12 个 worker 共写同一个 sqlite 文件；
- `UserDB._lock` 是**进程内** `threading.Lock`（跨 worker 无效），且连接按进程缓存；
- `tests/test_security_hardening.py:170` 另开裸 `sqlite3.connect(db._db_path)`，
  **绕过** `UserDB._lock`，且未设 `busy_timeout`、无重试。

**归属已排除**（干净 worktree 复跑，`PYTHONPATH` 指向该 worktree 的 src）：

| 场景 | 结果 |
|---|---|
| 提交树 `a5de916e`，D 盘 worktree 连跑 2 次 | **1 红 1 绿**（红即上述 7 项 sqlite lock）|
| 同上，但 worktree 放在 `%TEMP%`（真实主目录内） | 红 9 项——其中 `test_sandbox_home_is_outside_real_home` 是**沙箱位置**导致的无效红，另 8 项与上同源 |
| 父提交 `87581d08` | **绿**（8992 passed）|
| 父提交 + **仅**本批新增的测试文件 | **绿**（8995 passed）|
| 本批新增测试是否触碰该库 | **否**（实测 `build_default_registry()` 在全新 home 下不创建任何文件；`get_user_db()` 只由 API 层调用）|

⇒ **不是本批改动引入**，但它会让「本地并行全量偶发红」这一事实持续存在。

**两条修法的现状（① + ② 均已落地并隔离验证 ⇒ 该偶发项已修）**：

| # | 修法 | 状态 | 说明 |
|---|---|---|---|
| ① | **每 worker 独立 user DB 路径** | ✅ **已做 + 已隔离验证** | `tests/_home_sandbox.py` 新增 `worker_user_db_dir()`（按 `PYTEST_XDIST_WORKER` 分目录，与 halt 文件同手法）+ `tests/conftest.py` 在 xdist 下 monkeypatch `get_user_db()`，默认位置改落 worker 专属目录 + `tests/test_security_hardening.py` 新增 `TestUserDbWorkerIsolation` 用例。**零 `src/` 改动** ⇒ 不必登记 env 变量、不必回填框架数字。隔离复测见下方「① 的隔离验证」 |
| ② | **给裸连接补并发保护** | ✅ **已做 + 已隔离验证** | `tests/test_security_hardening.py`：裸 `sqlite3.connect` 加 `timeout=30.0`（等锁而非立刻失败）+ 只对消息含 `locked` 的 `OperationalError` 有限重试（其它错误立即抛，不白等）。**零 `src/` 改动**。边界见下方「② 的隔离验证」 |

**② 的隔离验证与**它的边界**（2026-12-04 实测，结论有反复）**：

在 `D:\Github\_wt455`（**真实 home 之外**）建 `455afd63` 的 detached worktree，
连跑两轮全量：**8,995 passed + 188 skipped + 2 xfailed**，**零 `database is locked`、零 `NameError`**。
另（在**主工作区脏树**，非隔离）：定向 `tests/test_security_hardening.py` 连跑 3 轮 = 14 passed ×3。

**⚠️ 但「② 已根治」不成立**（2026-12-04 20:3x 在**干净提交树**复测）：

| 轮次 | 口径 | 结果 |
|---|---|---|
| 第 1 轮 | 干净提交树 `99ef49ef`（不含并行会话在途的 worker 隔离改动），全量 `-n 12` | **8 failed / 8,993 passed** —— 失败项**全部**是 `tests/test_security_hardening.py` 的 `sqlite3.OperationalError: database is locked`（`TestSessionIDOR` 7 项 + `TestTokenForgery` 1 项，该文件 8/8 同时命中）|
| 第 2 轮 | 同一提交树、同一命令，全量 `-n 12` | **9001 passed / 188 skipped / 2 xfailed（绿）**，墙钟 117.56s |
| 单跑 | 同一提交树，单独跑 `tests/test_security_hardening.py`（`-n 12`） | **14 passed / 1 skipped（绿）**，墙钟 6.81s |

⇒ **定性（两个方向都不夸大）**：
- ②（`busy_timeout=30` + 有限重试）**明显降低了失败概率**（第 2 轮与单跑都绿）；
- 但它**没有消除**该失败（第 1 轮 8 项全红，且**单跑同一文件是绿的** ⇒ 触发条件是**全量并发**下的跨 worker 锁争用，不是该文件自身的问题）；
- ⇒ 结论是「**概率性未消除**」，不是「必然复现」，也不是「已根治」。

⇒ **真正根治的是 ①（每 worker 独立 user DB）**——**现已落地并按同款口径隔离复测，锁失败归零**（见下表）。

**① 的隔离验证（2026-12-04 21:0x 实测 · 口径见下方「隔离成立的前提」）**：

隔离树 `D:\Github\AgentNodes_wt_db`（**真实 home 之外**）+ `PYTHONPATH` 指向该树的 `src`；
每轮都是**全量** `pytest tests -n 12 --dist loadgroup`。

| 轮次 | 树内内容 | 全量结果 |
|---|---|---|
| 基线 第 1–3 轮 | HEAD，**不含 ① patch** | 每轮 **5 failed + 8,974 passed + 22 errors** |
| 带 patch 第 1–3 轮 | ① patch（+ ②） | 每轮 **2 failed + 8,997 passed + 188 skipped + 2 xfailed + 3 errors** |

⇒ **sqlite lock 族全归零**：8 项 `TestSessionIDOR` + 11 项 `test_system_api`/`test_system_llm_api`
+ 401 认证级联，带 patch 的三轮里**一项未再出现**。
残留的 **2 failed**（`test_sse_e2e.py::test_concurrent_sse_sessions`、
`test_workspace_git_tools.py::test_git_commit_rich_message_format`）与 **3 errors**（`test_sse_e2e.py`）
在**基线同样存在** ⇒ **非本次改动引入**。墙钟：基线 ~107–110s，带 patch ~107–132s。

**定向复测**：`tests/test_security_hardening.py` 在 `-n 12` 下 = **15 passed / 1 skipped**（连跑 3 轮同结果），
串行单跑同结果；相关用户库套件（`test_user_db.py` `test_auth_api.py` `test_user_admin.py`
`test_m2d_token_epoch.py` `test_api_middleware.py`）`-n 12` = **86 passed**。

**方法论教训（比结论更重要）**：
「在某个 worktree 里连跑 2 轮全量都绿」**不足以证明**并发类缺陷已修复 ——
本节该结论随后被**同一提交树的第 3 轮**推翻。并发/竞态类缺陷的验证必须
**在目标并发度下多轮复现并记录每轮结果**；「单次绿」只能当作「本轮未复现」，不是「已修复」。

> **隔离成立的前提（两条，缺一条就白跑）**：
> 1. **editable 安装把 `agentnodes` 指向主工作区 `src/`**（`pip show agentnodes` → `Location: D:\Github\AgentNodes\src`）⇒
>    只 `cd` 到 worktree **不算隔离**：实测第一轮 worktree 全量 **239 failed / 44 errors**，
>    报错是 `NameError: name '_BUSY_TIMEOUT_S' is not defined`（来自**主工作区**在途的 `user_db.py`）+ 403 认证级联。
>    ⇒ 必须设 `PYTHONPATH=<worktree>\src` 覆盖（实测 `agentnodes.__file__` 随即指向 worktree）。
> 2. **worktree 必须落在真实 home 之外**：放 `%TEMP%`（`C:\Users\1\...`）会多红
>    `test_sandbox_home_is_outside_real_home`（沙箱 home 落在真实 home 内）——**位置假红，不是回归**。
>
> **隔离树用的是 HEAD 的「共享沙箱」变体**（`tests/_home_sandbox.py` 无按 worker 隔离）⇒ 这正是 ② 要修的那个前提。
>
> **① 已落地（零 `src/` 改动）+ 已隔离验证**——落地形态：
> `tests/conftest.py`（xdist 下 monkeypatch `get_user_db`，默认位置改落 worker 专属目录）+ 
> `tests/_home_sandbox.py`（新增 `worker_user_db_dir()`）+ 
> `tests/test_security_hardening.py`（新增 `TestUserDbWorkerIsolation::test_user_db_path_is_worker_scoped`）。
> **零 `src/` 改动**（不需要 `get_user_db()` 加 env 覆盖，也就不必登记新变量、不必回填框架数字）。
> 隔离复测见上方「① 的隔离验证」表：sqlite lock 族**三轮全归零**。
>
> 本批自己那版「整个沙箱 home 按 worker 分目录」（**只改 `tests/_home_sandbox.py`**）实测 **6 failed + 3 errors**（见「① 的落法与被否证的更宽方案」），已回退；
> 最终落地那一版**只隔离 user DB、home 仍共享**，正是本条经验指向的收窄方向。

**① 的落法与被否证的更宽方案（附实测）**：
先试了**改面更大但不动 `src/`** 的方案——把整个沙箱 home 改成每 worker 一份
（`tests/_home_sandbox.py`：按 `PYTEST_XDIST_WORKER` 分目录，与 halt 文件同手法）。
**被全量实测否证**：改动后全量 **6 failed + 3 errors**（`test_isolation_channel` ·
`test_graph_engine_fanout_t2` · `test_cli_tui_startup_capture` 的 halt 断言 ·
`test_sse_e2e`）；**只回退这一处**、同批 47 个用例即 **全绿** ⇒ 失败确由该改动引起
（它让各 worker 的 home 互不可见，而有用例依赖跨 worker 共享 home）。该方案已回退。

**① 的现状（2026-12-04 21:0x 实测）**：① 已按上述「收窄后」形态**落地并通过隔离验证**——
`tests/_home_sandbox.py` 的 `worker_user_db_dir()` + `tests/conftest.py` 的 monkeypatch +
`tests/test_security_hardening.py` 的 `TestUserDbWorkerIsolation` 用例，**零 `src/` 改动**。
隔离口径与三轮实测数字见上方「① 的隔离验证」：**sqlite lock 族归零**；残留的 2 failed + 3 errors
在基线同样存在（非本次改动引入）。

**CI 不受影响**：CI 的 `unit` job **每 job 串行**跑 pytest（workflow 无 `-n`），
且每个 job 是独立 checkout ⇒ 各 job 的沙箱互不共享 ⇒ 不会触发这个跨 worker 争用。


---

## 9. 诚实边界

- 本文所有时长都是**本机单次实测**（Windows / Python 3.13 / 12 核）。
  CI 跑在 Linux 上，绝对值会不同；**相对关系**（谁是重文件）才是本文的结论。
- 用例数取自 `pytest --collect-only -q` 实测（**9,185**，见 §2.1），**不是** `.pytest_cache/v/cache/nodeids`
  （后者是累积值，含历史上被删/被改名用例的 nodeid，会偏高）。
- 「串行」指**单进程单 worker**。并行跑的墙钟受 CPU 争用影响，
  本文用串行数据做成本模型，是因为 **CI 每个 shard job 就是串行的**。
- 本批**没有**改任何被测语义：审计器的改动经过了「改动前后全仓发现逐条全等」的
  字节级比对，其余都是**纯缓存**（同样的输入 ⇒ 同样的输出）。
- 优化后的全量**没有**跑在 CI 上验证——只在本机跑通了全量 + `batch_gate`。
- 分片基线采集于**新增 3 条预筛契约测试之前**：`tests/test_legacy_audit.py`
  的实测值从 1.54s 变为约 1.6s——**远低于 5s 阈值**，对分片装箱无影响
  （下一次重建基线会自动带上）。没有为此重跑 8 分钟的采集。
- 分片均衡度的结论是**基于模型**的：用新基线的真实耗时去回测两套模型的分配结果。
  CI 机器（Linux）的绝对耗时必然不同，**相对关系**（哪套模型更准）才是结论。

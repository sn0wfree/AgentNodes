# AgentNodes L1 项目规则

> **层级**：L1（本项目规则）。上位：`../AGENTS.md`（L0 通用原则）。
> **审查**：2026-11-11 · 下次 2027-02-11
> 只写「换仓库就不成立」的内容：路径、命令、框架专名、本仓教训。

---

## 1. 权威路径与分层

### 1.1 四层单向依赖（L1→L2→L3→L4）

**R-001. 四层单向依赖** · MUST

- **触发**：新增/搬动 `src/agentnodes/` 下的任何文件。
- **做法**：唯一层级口径为 `interfaces`（L1）→ `apps`（L2）→ `kernel`（L3）→ `foundation`（L4）。层间只允许从小编号依赖大编号；同层依赖由模块边界约束。在 `scripts/arch/layer_matrix.py::LAYER_MEMBERSHIP` 登记新文件的层级。
- **失败**：门禁 `check_dangling_imports.py --layers` 报上行违规；未登记的文件判不出层级归属。
- **来源**：L2 2026-11-11（架构图同步）；设计 `layered-skeleton-design-20261103.md`。

`src/agentnodes/` 按四层组织：

| 层 | 目录 | 职责 |
|---|---|---|
| **L1** | `interfaces/` | 交付界面（cli / api / webui）|
| **L2** | `apps/` | 业务能力（goal / agent_plugins）|
| **L3** | `kernel/` | 框架内核（agent loop / gateway / session / workflow / runtimes）|
| **L4** | `foundation/` | 零业务依赖的基础设施（config 域：settings / paths / llm 客户端 / 存储）|

**合法依赖**：`L1→L2`（interfaces 消费 apps）是正常的向下依赖，不是例外。上行依赖（`L2→L1`、`L3→L1/L2`、`L4→L1/L2/L3`）必须为 0。

### 1.2 配置读取唯一入口

**R-002. 环境变量只经 settings 读** · MUST / 禁止直读

- **触发**：任何需要读环境变量的代码。
- **做法**：① 在 `foundation/config/settings.py` 的 `ENV_TABLE` 声明（`_s`/`_i`/`_f`/`_b`/`_flag`）；② 经 `settings.get_str()`/`get_int()`/`get_float()`/`get_bool()` 读取。
- **失败**：`check_env_access.py`（batch_gate 第 8 步）报错。
- **来源**：L2 2026-11-09（批 A/B'）；设计 `param-naming-unification-20261109.md`。

**禁止**在 `src/` 里直接 `os.environ.get("AGENTNODES_...")`。

门禁判定规则：
- 已登记的变量被直接读 → 报错（应走 settings）；
- 未登记但带项目前缀（`AN_` / `AGENTNODES_` / `QNODES_` / `QUANTNODES_` / `SR_`）→ 报错；
- 生态变量（`OPENAI_API_KEY` / `NO_COLOR` / `HOME` / `LANGCHAIN_*`）在 `EXTERNAL_ENV_VARS` 里，放行。

> **门禁只认三种形态**（字面量直读 / 常量间接 / 常量经函数参数流转）。以下**逃过扫描**：映射参数化（`f(env={"AN_X": "1"})`）、跨模块参数传递。**门禁绿 ≠ 无直读**——详见 §3.6。

### 1.3 环境变量命名与旧名

**R-003. 旧名降级为诊断事实，不做读取回退** · MUST

- **触发**：改名 / 删除兼容层 / 新增开关。
- **做法**：规范名进 `ENV_TABLE`；旧名进 `_LEGACY_NAMES`（→ `_LEGACY_CATALOG`，**诊断层**）。仍生效的历史名登记 `LEGACY_LIVE_ENVS`，由各模块经 `settings.get_legacy()` 显式直读（传未登记的名字会 `KeyError`）。
- **失败**：旧名静默回落默认值（设了不生效）。**删兼容层前必须先有只读审计命令**——见 R-004。
- **来源**：L2 2026-11-09（E-1/E-2）、2026-11-11（V4-3）。

- **规范名**：`AGENTNODES_<DOMAIN>_<PARAM>`。
- **旧名不进读取层**：`_resolve()` 只认规范名。
- **审计**：`agentnodes config audit-legacy` 只读，零副作用。
- 新增旧名时同步更新 `legacy_risk()` 的风险档和 `_LEGACY_REMEDY`（**取值需要翻译的必须给精确改法**，如 `SKELETON=0` → `ENGINE=legacy` 而不是 `ENGINE=0`）。

**R-004. 删兼容层前先建只读审计** · MUST

- **触发**：要删除任何兼容层 / 回退路径。
- **做法**：先落地只读的审计/诊断能力，并确认它**不依赖被删的那一侧**；再删。
- **失败**：删完之后出问题没有观测手段——「删掉 X」与「删掉能发现 X 的机制」是两件事。
- **来源**：L2 2026-11-09（批 E-1 的设计依据）。

### 1.4 数据目录

**R-005. 目录名只从 PROFILES 取** · 禁止硬编码

- **触发**：任何需要拼 `.agentnodes` / `.quantnodes` 之类目录的地方。
- **做法**：从 `foundation/config/paths.py::PROFILES` 取 `home_dir_name`。
- **失败**：`check_path_literals.py`（batch_gate 第 3 步）拦下；profile 改名时链不跟随。
- **来源**：L2 2026-11-09（批 D 初版被门禁拦下）；设计 `data-dir-unification-20261109.md`。

### 1.5 LLM 配置读取链

**R-006. LLM 配置三路径链，坏文件不跳过** · MUST

- **触发**：读写 LLM 配置。
- **做法**：按下列顺序，**第一个存在的赢**，不做字段深合并。
- **失败**：跨文件合并会让"值从哪来"不可诊断；坏文件被跳过会看起来像"没配"。
- **来源**：L2 2026-11-11（批 D：`~/.quantnodes/llm.json` 曾完全读不到）。

```
AGENTNODES_LLM_CONFIG（单文件覆盖，命中即不建链）
  ↓ 否则
~/.agentnodes/config.yaml      ← 新格式，优先
~/.agentnodes/llm.json         ← agentnodes 老位置（写入目标）
~/.quantnodes/llm.json         ← quantnodes 契约
```

文件存在但解析失败 → 返回 `{}` + warn，**不跳过**。

`api_key` 在配置文件里只写 `env:VAR` 引用，**永不内联明文**。

---

## 2. 验证命令（改完必须跑）

**R-007. 提交前三件套：全量 pytest + batch_gate + 架构图** · MUST

- **触发**：任何 `src/` 或 `tests/` 改动，提交前。
- **做法**：见 §2.1–§2.3；顺序是先全量（慢但全），再 batch_gate（快但只查结构），最后架构图。
- **失败**：`tests/test_scripts_arch.py::test_architecture_diagram_matches_code` 会在全量里红；门禁违规会让 CI 红。**全量本身失败时先判环境态**：`no tests ran` / `node down` + 挂死 = worker 数与空闲内存不匹配，按 §2.1 的降档路径处理，别改实现。
- **来源**：L2 2026-11-11（每批都因架构图漂移红过一次）；2026-11-13 补 worker 数判定。

### 2.1 单文件→全量

```bat
:: 受影响文件（改完一处就跑）
C:\Users\1\AppData\Local\Programs\Python\Python313\python.exe -m pytest tests\test_xxx.py -q -p no:hypothesispytest -p no:hypothesis

:: 全量（**默认并行**，12 worker）
C:\Users\1\AppData\Local\Programs\Python\Python313\python.exe -m pytest tests -q -p no:hypothesispytest -p no:hypothesis -n 12 --dist loadgroup

:: 全量串行（只在需要精确判断隔离问题时用）
C:\Users\1\AppData\Local\Programs\Python\Python313\python.exe -m pytest tests -q -p no:hypothesispytest -p no:hypothesis
```

**`-p no:hypothesispytest -p no:hypothesis` 不是可选的**：本机 Application Control 策略拦 hypothesis 的原生 DLL（`_native`），不加这两个参数 pytest 在插件加载阶段就死，**不打印任何 summary**。

**`-n 12 --dist loadgroup` 是本仓默认**（2026-11-11 实测，本机 12 逻辑核）：

| 方式 | 耗时 | 结果 |
|---|---|---|
| 串行 | **651.5s（10m51s）** | 7154 passed / 114 skipped / 0 failed |
| `-n 8 --dist loadgroup` | **96.9s（1m37s）** | 7154 passed / 114 skipped / 0 failed |
| `-n 12 --dist loadgroup` | **77.8s（1m18s）** | 7154 passed / 114 skipped / 0 failed |

加速 **8.4×**，结果**逐项一致**（passed/skipped 与串行完全相同）。`--dist loadgroup` 是必需的——没有它，同组测试会被拆到不同 worker（见 §3.7 的 `xdist_group` 用法）。

> `-n 12` 此前在 `test_executor_bridge.py` 上稳定失败；给该文件打 `xdist_group("executor_bridge")` 后转绿（见 §3.7）。**不要超过 12**——超过逻辑核数后 spawn 进程池的 IPC 延迟会盖过并行收益。

#### `-n` 选取：按**可用内存**定，不写死（2026-11-13，判据同日修正）

**默认仍是 `-n 12`**；但 `-n` 是**环境相关**的，不能把它写死成常量
——下面三个信号一出现，先查可用内存、再按表降档，**不要当成代码回归去改实现**：

| 信号 | 实测根因 |
|---|---|
| `no tests ran`（exit 5）+ `bringing up nodes...` 出现两次 | worker 启动期就死（内存不足，import 重依赖即崩）|
| `[gwx] node down: Not properly terminated` 后 master **长期无输出**（挂死，不出 summary）| worker 中途崩，master 卡在回收/重派发 |
| 单文件 `-n N` 正常、全量 `-n N` 失败 | 排除 xdist 本身——就是全量并行导入的**累积内存压力** |

**降档路径**（每档都要出 summary 才算判定完成）：
`-n 12` → `-n 8` → `-n 4` → 串行。**`-n 4` 是实测底线**：2026-11-13 实测
全量 7266 passed / 0 failed / 3m10s；同日 `-n 12` 启动失败 ×2、`-n 8` 在 99%
处 worker 崩溃并挂死。

**查哪个指标（2026-11-13 修正，重要）**：用 **`AvailableMBytes`**，
**不要用 `FreePhysicalMemory`**。

```powershell
# 正确：AvailableMBytes 含可回收缓存（Standby），PagesPerSec=0 表示无换页压力
powershell -NoProfile -Command "$m=Get-CimInstance Win32_PerfFormattedData_PerfOS_Memory; Write-Output ('available_MB=' + $m.AvailableMBytes + ' pagesPerSec=' + $m.PagesPersec)"
```

| 指标 | 语义 | 能否当判据 |
|---|---|---|
| `FreePhysicalMemory` | **完全空闲**的物理页 | ❌ **实测踩坑**：同一台机器在 4.4GB ↔ 9GB 之间剧烈波动（Windows 把空闲页拿去做文件缓存），会给出自相矛盾的判断 |
| `AvailableMBytes` | 空闲 + **可随时回收的缓存** | ✅ 反映真实可用 |
| `StandbyCacheNormalPriorityBytes` | 文件缓存（可回收）| 仅诊断用——它的存在正是 `FreePhysicalMemory` 虚低的原因 |
| `PagesPersec` | 换页速率 | ✅ **持续 > 0 才说明真吃紧**；实测 0 = 无压力 |

实测对照（同一时点，2026-11-13）：`FreePhysicalMemory=4450MB` 但
`AvailableMBytes=7830MB`、`StandbyCache=4377MB`、`PagesPersec=0`
——**真实可用 7.8GB、零换页压力**，判据应按 7.8GB 算。

**经验参考**（非硬阈值，以实际试跑为准）：本机 32GB 总量，`-n 12` 需要
**`AvailableMBytes` ≳ 12GB**——12 个 worker 同时 import
numpy/pymupdf/playwright 的峰值远超单 worker 内存。

**挂死时的处置**：按 PID 精确终止（`taskkill /PID <master> /T /F`，
先 `Stop-Process` 查 master 再杀子进程），**禁 `pkill -f`/模糊匹配**；
杀完确认 python 进程数归零再重跑——残留 worker 会与新跑抢文件锁。

**不许**的做法：把规则里的 `-n` 永久改小当"修复"。worker 数是环境参数，
写死小值等于用慢档位掩盖环境问题（同 R-017 的反例）。

#### 内循环加速：pytest-testmon（2026-12-04 落地）

```bat
:: 内循环（改完一处就跑）：只执行受影响用例；-p 双禁参数同样不可省
C:\Users\1\AppData\Local\Programs\Python\Python313\python.exe -m pytest tests\test_xxx.py -q -p no:hypothesispytest -p no:hypothesis --testmon
```

- **testmon 与 xdist 不叠加**：内循环串行 `--testmon`；提交前仍按上面全量 `-n 12 --dist loadgroup`，两者不混用。
- **baseline 先建**：首次/大重构后串行全量 `--testmon` 跑一次（≈11 分钟）；`.testmondata*` 已 gitignore。
- **testmon 绿 ≠ 提交许可**：提交前三件套（R-007）不变，testmon 只做内循环反馈提速。

### 2.2 batch_gate（提交前）

```bat
scripts\batch_gate.cmd
```

22 个编号步骤（全部必跑）+ 2 个附加判定（graphify 可选 / coverage 锚点）：

| 步 | 检查 | 失败含义 |
|---|---|---|
| 1 | pytest collect 锚点 | 收集数跌破 `tests/baselines/collect_anchor.json` 的 `min_collected`，或 errors 数变了 |
| 2 | `check_dangling_imports.py --layers` | 跨层 import 方向违规 |
| 3 | `check_path_literals.py` | 硬编码品牌目录 |
| 4 | `check_capability_requires.py` | capability 契约不一致 |
| 5 | `check_semantics_placement.py` | 语义放错层 |
| 6 | `check_tool_refs.py` | 工具名引用了不存在的工具 |
| 7 | `check_kernel_nouns.py` | kernel 层出现业务名词 |
| 8 | `check_env_access.py` | 环境变量绕过 settings |
| 9 | `check_framework_numbers.py` | 框架文档里的体量数字与代码漂移 |
| 10 | `check_logging_assembly.py` | observability 包外出现日志装配调用或裸 `getLogger()` |
| 11 | `check_no_relative_imports.py` | `src/agentnodes` 里出现相对 import |
| 12 | `check_kernel_scc.py` | kernel 子包存在模块级 import 环；懒环未在 `KNOWN_LAZY_SCCS` 登记同样算违规 |
| 13 | `check_token_hygiene.py` | 前端 token 违规数超出基线（裸 hex / 离标字号 / 坏渐变）|
| 14 | `check_doc_links.py` | `docs/` 里的相对链接出现死链 |
| 15 | `gene_locus_inventory.py --check` | 位点清单漂移：`AGENTS.md` / `.rules/rules.md` 与 manifest 登记不符 |
| 16 | `check_cluster_counts.py` | 架构图簇计数与代码漂移（L3 条带 / L4 分桶）|
| 17 | `check_doc_code_refs.py` | `docs/` 里**新增**的 `file:line` 引用漂移（文件不存在 / 行号越界 / 符号漂移）；既存漂移记在 `tests/baselines/doc_code_refs.json`，只拦新增 |
| 18 | `scripts/export_openapi.py --check` | 提交的 `webui/frontend/openapi.json` 与实时路由漂移（契约不同步）；CI 的 `architecture-gates` 同口径 |
| 19 | `ruff check src scripts/arch` | `src/` 或 `scripts/arch/` 有 lint 违规（未用 import / import 顺序 / 复杂度超限等）；范围与 CI 的 lint job 一致，本地是快速反馈、CI 为准 |
| 20 | `check_broad_except.py` | `noqa: BLE001` 没有理由、或理由短于 12 字符的宽捕获，总数超过 `tests/baselines/broad_except_anchor.json` 的 `max_violations`（方向性：只减不增，补完一批手工下调）|
| 21 | `check_config_layers.py` | 三层配置盘点漂移：`Setting.layer` 缺失/非法、配置域字段未登记/层归属变化、资产 schema 或静态登记项与快照 `tests/baselines/config_layers.json` 不一致 |
| 22 | `check_tool_path_params.py` | `BaseTool` 子类的路径类 `execute` 参数未用 `path_params` 声明（含传递子类；P1-04 门禁） |

表里的步号按 `scripts/batch_gate.cmd` 的实际执行顺序；`.cmd` 里 22 个编号步骤的 echo 分母统一为 `/22`，`[opt]` graphify 与 `[cov]` coverage 两段在编号之外、不参与计数。

**可选步（`--graph`）**：`graph_layer_audit.py` —— 符号级层级泄漏；不带 `--graph` 时该步 SKIP。

**coverage 锚点判定**：读最近一次 coverage 日志与基线比对。**未达 90% 目标是已知缺口，不判失败**；跌破基线 = 回归，硬失败。无日志时 SKIP，需要重跑用 `scripts\cov_gate.py --run`（约 3–5 分钟）。

**双解释器**：`PYTEST_PI` = Python 3.13（跑 pytest），`PROBE_PI` = `D:\tools\python312\python.exe`（跑 arch 门禁，3.13 缺 parser 依赖）。

**锚点更新**：`scripts\batch_gate.cmd --update-anchor`。只在**有意**增减测试数时用；锚点是"收集数只许涨不许跌"的方向性闸。

### 2.3 架构图同步

```bat
D:\tools\python312\python.exe scripts\arch\sync_architecture_diagram.py          :: 检查
D:\tools\python312\python.exe scripts\arch\sync_architecture_diagram.py --write  :: 修
```

**任何改变 `src/` 行数或文件数的改动都要跑**。`tests/test_scripts_arch.py::test_architecture_diagram_matches_code` 会拦漂移。

### 2.4 提交前清单

1. `git status` / `git log --oneline -5` —— 确认不覆盖他人改动；
2. 全量 pytest 0 failed（**带 `-n 12 --dist loadgroup`**）；
3. `scripts\batch_gate.cmd` ALL GREEN；
4. 架构图一致（若动了 `src/`）；
5. 相关设计文档同步更新（见 §4）。
6. `ruff check src scripts/arch` 零违规（batch_gate 第 19 步已含；与 CI 的 lint job 同范围，本地快速反馈、CI 为准）。

---

## 3. 测试约定

### 3.1 测试替身必须挂满所有入口

**R-008. LLM 替身要挂满全部 4 个入口** · MUST

- **触发**：任何给 `AgentLoop` 挂 LLM 测试替身的测试。
- **做法**：用 `tests/llm_client_mock.py::patch_llm_client(loop, mock.chat)`（**默认挂满 4 个入口**）；自定义 client 对象用 `patch_client_achat(client, mock.chat)`；要断言 chunk 级行为用 `patch_llm_client_full(loop, chat_impl=…, stream_impl=…)`。异步替身必须 `await asyncio.sleep(...)` 而不是 `time.sleep(...)`。
- **失败**：未挂的入口**打到真实 HTTP**（带重试）——症状是"答案变空"或整条用例挂住，不是干脆的失败。
- **来源**：L2 2026-11-11（V4-2：14 个文件 / 57 处挂载点全中招）· L2 2026-11-12（U5：16 文件 / 175 处 `run()` 调用全中招，**第三次**修正这条规则）。

`AgentLoop` 的 LLM 客户端有 **4 个入口**（`openai_client.py:321/343/365/470`）：

```
chat      sync  非流式      achat     async 非流式
stream    sync  流式        astream   async 流式   ← stream_mode=True（默认）走这个
```

只挂 `chat` 会让 **async 路径走真客户端**——2026-11-12 U5 实测：切统一引擎后
16 个测试文件全部命中，症状是 `ConnectError` 与耗时暴涨 100 倍。

**异步替身要真异步**：`achat` 里用 `time.sleep` 会阻塞事件循环，取消信号送不进去，`asyncio.wait_for` 就不抛 `TimeoutError`——超时用例测不到东西。

**流式 chunk 必须是 `StreamChunk` 对象**（不是 dict）——消费侧按属性访问
（`chunk.delta_content`），用 dict 会走 error 路径，症状是「事件序列不对」
而非「mock 挂了」，极难定位。

### 3.2 引擎是 async-first，pytest 里要 subprocess

`ReActSkeleton` 是 async 引擎；pytest 的事件循环管理与 `asyncio.run()` 冲突（实测挂起）。需要跑真实引擎的测试用 **subprocess 模式**（参考 `tests/test_kernel_standalone.py`、`tests/test_agent_loop_async.py` 的 subprocess 写法）。

### 3.3 禁止空集合通过

**R-009. 断言必须有正向前提，且不许靠对照物** · MUST

- **触发**：写"某行为发生"的测试；要删除被对照的那一侧之前。
- **做法**：① 先断言场景**真的触发**了目标行为（否则是空集合）；② 删对照物**之前**把 `A == B` 改成对 A 的**绝对值**断言（含事件序列，不只是结果字段）。
- **失败**：两边同时错成一样的值也过；删掉 B 后 `assert X == X` 恒真。
- **来源**：L2 2026-11-09（批次 13：skeleton 丢 6 项能力全量仍绿）、2026-11-11（V4-1：只比 LoopResult 漏掉 3 条事件差异）、2026-11-11（V4-4a：删 legacy 前必须先转断言）。

两条硬规则：

- **断言必须有正向前提**。例：测"预算耗尽"必须先在别处断言预算真的生效了。`assert legacy == skeleton` 在两边都是 `0` 时也会过。
- **反对偶**：删掉对照物之前，把 `A == B` 改成对 A 的**绝对值**断言。否则删掉 B 之后测试变成"自己跟自己比"。
- **比事件序列，不只比结果字段**：`LoopResult` 是结果摘要，事件序列是过程记录。摘要对齐不代表过程对齐——V4-1 实测三条引擎差异**全是**只在事件层可见的。

### 3.4 已知差异要显式登记 + 反向断言

允许的差异写成清单，并**双向**钉：

- 清单外的差异出现 → 红；
- 清单内的差异被悄悄修掉 → 也红（否则清单变成"悄悄放过真实差异"的漏洞）。

参考实现：`tests/test_engine_parity.py`（双引擎逐字段对拍，带已知差异清单的写法）。**清单本身也要跟着被删的那一侧退休**——审计/差异清单不能只建不退。

### 3.5 目标状态用 `xfail(strict=True, raises=AssertionError)`

**R-010. 不提交红测试，用 strict xfail 钉目标状态** · MUST

- **触发**：需要钉"这还没实现/还没落地"的状态。
- **做法**：`@pytest.mark.xfail(strict=True, raises=AssertionError, reason="...")`；落地后 XPASS → 判失败 → 强制摘标记。
- **失败**：直接提交红测试（违反"不提交红色状态"）；或 `raises` 缺省时把"harness 坏了"（subprocess 崩溃 / `pytest.fail`）吞成 xfail。
- **来源**：L2 2026-11-11（V4-1 → V4-2 的落地流程）。

### 3.6 门禁类测试扫描的是"读的形状"，不是"读的事实"

**R-011. 门禁绿 ≠ 无违规，改名/批量替换后必须做 diff 上下文复核** · MUST

- **触发**：批量改名、机械替换、删名。
- **做法**：替换后做**确定性上下文比对**（改前 vs 改后逐文件的非预期变更），不靠 grep 找残留。
- **失败**：grep 匹配的是**文本**，替换改的是**语义位置**。当同一字符串既是环境变量名又是局部变量名时，文本层面无法区分——批 E-2 实测把 `STATIC_DIR` 误改成 `AGENTNODES_STATIC_DIR`，而那段是死代码路径，**测试全绿**。
- **来源**：L2 2026-11-11（E-2 扫尾）。

**机械替换测试代码的加强（2026-11-12 U5 实测，代价 3 类错）**：

- **别用脚本批量改测试**——本仓的测试代码形态高度不统一（多行表达式、
  subprocess 模板、自定义 client 对象）。U5 批 73 处替换出了 3 类错，
  其中 2 类的症状是**假绿**（不是假红）：
  - subprocess 模板（`_INNER = r'''...'''`）里的代码**属于子进程**，
    `sys.path` 只有 `src` → 改了会 `ImportError`（形态像环境问题）；
  - 多行表达式 `loop.client.chat = MockLLM([...]).chat` 被单行正则
    破坏 → **SyntaxError，整个文件不被收集**（「测试通过」是假的）；
  - helper 的参数对象错位（`loop` vs `loop.client`）→ **静默不生效**。
- **替换后必须做的 3 件事**：① 逐文件 `git diff` 看非预期变更；
  ② `python -m pytest --collect-only -q` 确认**收集数没有意外下降**
  （本仓有 collect 锚点，但锚点只查下限，语法错误会体现为 error）；
  ③ 跑该文件**看耗时**——命中真网络时耗时会暴涨 10 倍以上。


`check_env_access.py` 只认三种形态：字面量直读、常量间接、常量经函数参数流转。以下会**逃过扫描**：

| 逃逸形态 | 例子 |
|---|---|
| 映射参数化 | `LLMConfig.load(env={"AN_XXX": "1"})` |
| 函数参数流转（跨模块）| `def f(environ): environ.get(NAME)` |
| 常量间接（2026-11 已补）| `os.environ.get(_CONST)` |

**结论**：门禁绿 ≠ 没有直读。

### 3.7 并行不安全的测试用 `xdist_group` 钉住

**R-017. 并行下失败的测试先判「隔离」还是「真实缺陷」** · MUST

- **触发**：`-n 12` 下出现串行不失败的测试。
- **做法**：① 先单跑该文件（若通过 → 隔离问题）；② 再单文件 `-n 12 --dist loadgroup` 跑；③ 若确认是共享资源/进程池/IPC 时序 → 给该文件打 `pytestmark = pytest.mark.xdist_group("<name>")`，**并在注释里写清为什么**（实测条件和失败症状）；④ 若是实现真的有问题 → 走 R-014 出方案，别用 marker 掩盖。
- **失败**：不加 marker 就降 worker 数，等于用一个慢档位掩盖隔离缺陷；或者反过来，用 marker 掩盖真实竞态。
- **来源**：L2 2026-11-11（`test_executor_bridge.py` 在 `-n 12` 下稳定失败，根因是 spawn 子进程池的跨进程 Event 可见性延迟）。

现有 `xdist_group`（同组测试落在同一 worker，组外仍并行）：

| 组名 | 文件 | 原因 |
|---|---|---|
| `workflow` | `test_workflow_{compiler_branches,graph_shadow,resume_from_store,segment_loop}.py` | workflow 模块的 import 路径 + JSON 模板读取（tech-debt ⑥）|
| `chat_real_llm` | `test_chat_real_llm.py` | 真 uvicorn 子进程 + 真 LLM，抢端口/临时 HOME |
| `executor_bridge` | `test_executor_bridge.py` | 自建 spawn 进程池，`-n 12` 满载下 IPC 时序不稳 |

---

### 3.8 安全测试必须用**真实调用形态**

**R-018. 安全断言要覆盖真实入口形态，不能只测"构造出来的漂亮输入"** · MUST

- **触发**：写权限 / 鉴权 / 沙箱 / 路径校验类测试。
- **做法**：① 测试输入必须来自**真实调用链**（工具名取 registry 里的名字，路径取模型最可能
  写出的形态，包括裸相对路径、`.` 开头、绝对路径）；② 断言前先确认**规则真的能匹配上**这个
  输入（打印 `_glob_match`/匹配结果，别假设）；③ 覆盖"枚举名 vs 实际名"的差异。
- **失败**：2026-11-11 实测——`kernel/permission/` 的 64 条测试全绿，但存在 3 个可达绕过：
  - `hard_deny` 规则 `**/.env` 对**裸相对路径 `.env`** 不匹配（`_glob_match` 返回 False）→
    `read .env` 直接读出密钥；
  - `Permission.WEB_FETCH.value` 是 `"web_fetch"`，但 registry 里的真实工具名是 `"webfetch"`
    → 云 metadata 的 hard_deny 对真实工具名不生效；
  - `run_bg_command` **不在 `Permission` 枚举里** → `_extract_target` 拿不到命令串，
    `sudo` 规则完全失效。
  - 测试为什么没抓到：断言用的 target 全是 `/abs/path/.env` 或 `config/.env`，
    **没有一条测裸 `.env`**；也没有一条用 registry 里的真实工具名。
- **来源**：L2 2026-11-11（`docs/design/asset-value-review-20261111.md` §1）。
- **修复记录**（2026-11-11）：三个绕过当日已修（`_glob_match` 裸形态回退 +
  `_TOOL_ALIASES` 归一 + `RUN_BG_COMMAND` 入枚举并镜像 H2 规则），网 =
  `tests/test_permission_real_shapes.py`（13 条）。R-018 本身不随之退休——
  它管的是「下次写安全测试怎么做」。

### 3.9 门禁有效性要**注入违规**验证，不能只看 0 违规

**R-019. 门禁的价值 = 注入违规后会不会红，不是"当前 0 违规"** · MUST

- **触发**：新增门禁 / 评估门禁 / 怀疑门禁盲区。
- **做法**：对每个门禁，按其**真实职责**注入一条违规（改一个文件 → 跑门禁 → 恢复），
  确认 rc≠0 且报出位置。只在必要时用 `--selftest`。
- **失败**：2026-11-11 实测 8 道门禁，7 道真拦，1 道有盲区——
  `check_path_literals` 的 `PATTERN_BRAND_DIR` 要求字符串**恰好**是 `.quantnodes`，
  于是 `".quantnodes/probe"`（拼路径的常见写法）**完全放行**。
- **注**：注入前先确认该文件**不在 `EXEMPT_FILES` 里**（`config/settings.py` 是 env 门禁的豁免文件，
  往那里注入当然不报——这是探针设计错误，不是门禁盲区）。
- **来源**：L2 2026-11-11（同文档 §2）。

---

## 4. 文档纪律（Doc First）

**R-014. Loop 结构变更前必须先给方案** · MUST

- **触发**：新增/删除任何 loop 相关的数据结构（Spec / Config / Context / 骨架 /
  Decider / 停止原因），或要动 `loop.py` / `skeleton.py` 的生命周期。
- **做法**：① **先出方案**（改什么、为什么、影响面、回滚方式），等确认；
  ② 方案里必须写清"这次改动的验收标准是什么"（哪个断言会从红变绿/从绿变红）；
  ③ 不要边改边发现——先摸清"有几个出口、几处调用点、谁在消费"。
- **失败**：越改越乱。已有实证（2026-11-11）：
  - `LoopStrategy` 的 L7–L8 从未执行，抽象空转；
  - `LoopSpec` 零消费者存活两个月；
  - `StopPolicy` 的唯一调用方变成孤儿；
  - 一次"统一 loop 规范"的尝试引入了 204 行协议 + 405 行**有缺陷**的契约测试
    （测试里 `phases.append(CLEANUP)` 伪造了实现没有的阶段，导致永远绿）。
- **来源**：L2 2026-11-11（用户要求：每次删减前先给方案）。

**R-016. 删 fallback 之前，先有覆盖「所有出口」的网** · MUST

- **触发**：删除一条执行路径（引擎、分支、兼容层）。
- **做法**：先穷举**旧路径的所有出口**（正常/异常/提前 return），逐个确认新路径
  在这些出口上的保证（资源释放、事件发射、结果字段）。不是"全量测试绿"就算过。
- **失败**：删掉有 6 个出口全部收尾的 legacy 引擎，换成一个**有 2 个 EXIT 出口
  不收尾**的骨架——而全量测试 7166 条全绿，因为它们只比结果字段、不比出口收尾。
- **来源**：L2 2026-11-11（V4-4b 的实测教训）。

**R-015. 删任何"接线对象"之前必须满足四项** · MUST

- **触发**：准备删除一个还在被引用/被依赖的结构（引擎、配置层、兼容层、抽象）。
- **做法**：四项**全部**满足才动手——
  ① 规范已定（谁接管、边界在哪）；
  ② 接线已完成（新结构真的在跑，不是"设计好了"）；
  ③ 完整测试（能力的**绝对值**断言，不是"两个实现一致"）；
  ④ 审计/诊断能力可独立发现"还有人在依赖它"。
- **失败**：删掉的是"还没有替代品的唯一路径"。批 E 的教训是"审计命令不能
  随兼容层一起死"；`StopPolicy` 的教训是"设计了但没接线就删，等于白设计"。
- **来源**：L2 2026-11-11（用户明确要求：接线 + 完整测试之后才删）。

**R-020. 死代码删除必须是任务的最后一个工序** · MUST

- **触发**：任何批次/任务包含"删除"动作（死代码、过渡壳、兼容层、退役协议、
  退役网）。
- **做法**：删除动作排在该任务工序表的**末位**——主体（新增/修改/迁移/接线）
  先全绿（全量 pytest + batch_gate），然后才执行删除；删除清单在删除前列出
  （衔接 R-015 四项 + R-016 出口网 + R-014 方案先行）；**删除后立即重跑**
  全量 + batch_gate 再确认；涉及删除的主体与删除**分两个 commit**（回滚粒度分离）。
- **禁止**：把删除混在迁移/修改的中间工序里顺手做；"边改边删"会让半迁移状态
  不可回滚，且删除的破坏面混进主体的 diff 里无法单独审。
- **失败**：迁移批中途顺手删桥接类 → 后续切片被迫原子化成一大坨
  （违反 R-011 的逐文件验证纪律）；或删除混进主体 commit，回滚时把
  无辜改动一起带走。
- **来源**：2026-11-13 维护者指令（B2-① 规划："任何删除死代码都是任务的
  最后一步"）。

**R-012. 先文档后代码，且必须回填实测数字** · MUST

- **触发**：任何改变行为的改动。
- **做法**：先落 `docs/design/<topic>-<YYYYMMDD>.md`；批次完成后回填实测数字（与预计并列，不等就写明差在哪）。
- **失败**：文档与代码两头各改一版，无所适从；估算当成实测传给下一批。
- **来源**：L2 2026-11-11（V4 各批的进度表）。

### 4.1 先文档后代码

**改行为之前**先落在 `docs/design/<topic>-<YYYYMMDD>.md`。文档里必须能回答：

- 现状**实测**（不是印象）——带文件行号或命令输出；
- 为什么这样改（含被否掉的替代方案与理由）；
- 每步的回滚方式；
- 明确不做的事。

**证据可追溯**：每个"已删除 / 已保留 / 行数"断言都要能指向一条 `git log` 或一次实测输出。

### 4.2 文档与代码冲突 → 先定「以谁为准」

不许两头都改一版。定完在文档里写明判定依据。

### 4.3 批次完成后回填实测数字

设计文档里的"预计"要和落地后的"实测"并列（例：`docs/design/param-naming-unification-20261109.md` 里各批次的"已执行结果"表格）。**估算与实测不符时，写明差在哪**——这是下一批不重复踩坑的唯一依据。

### 4.4 命名

`docs/design/<kebab-topic>-<YYYYMMDD>.md`。决策类文档标注**性质**（决策 / 实施设计 / 调研 / 复盘）。

---

## 5. 提交与分支

**R-013. 一批准一个 commit，message 写"为什么"** · MUST

- **触发**：每次提交。
- **做法**：分支 `platform-kernel`（不在 `main` 直接提交）；中文 message `<type>(<scope>): 说明`；body 写 现状实测 → 判断 → 改法 → 验证结果。
- **失败**：只写"改了什么"的 message 六个月后没人看得懂；一批拆成多个无关联 commit 无法整体回滚。
- **来源**：L2 2026-11-11（V4 系列 6 个 commit 的形状）。

- **分支**：工作分支 `platform-kernel`，主分支 `main`。
- **commit message 中文**，`type` ∈ `feat` / `fix` / `docs` / `test` / `refactor` / `chore`。
- **一批准一个 commit**（每批独立可回滚）。批次内部再拆步骤时，每步一个 commit。
- **不提交红色状态**（见 §3.5）。

---

## 6. 本仓专有陷阱

| 陷阱 | 症状 | 处理 |
|---|---|---|
| hypothesis 原生 DLL 被策略拦 | pytest 在插件加载阶段死，无 summary | 永远带 `-p no:hypothesispytest -p no:hypothesis` |
| PyMuPDF `_mupdf` DLL 被拦 | `read_document` 工具不可用 | `check_tool_refs.py` 用 `env_gated_tools()` 区分"环境缺失"与"未实现" |
| playwright chromium rev 1254曾被拦 | 2026-11-10：`BrowserType.launch: spawn UNKNOWN`；**2026-11-13 实测 rev 1254 已可正常 launch（chromium 与 msedge channel 双验）**——环境策略放行 | 环境事件，非代码问题。再现 spawn UNKNOWN 时先实测 launch，再查策略；用 stash 对照排除自身改动 |
| base64 填充位伪随机 | 篡改签名的测试偶发通过（43 字符 = 258 bit vs 256 bit）| 别改最后一个字符；改中间的（如 index 5）|
| `WindowsPath` vs `PosixPath` | 断言路径相等在 Windows 上失败 | 用 `Path(...)` 规范化或比较 `str()` |
| 中文输出乱码 | 控制台 GBK | 脚本里 `sys.stdout.reconfigure(encoding="utf-8")`；`findstr` 而非 `grep` |

---

## 7. 明确不做

- **不引入第三方配置库**（pydantic-settings 等）——手写声明表 + 类型转换足够。
- **不把构造参数并进 settings**——`AgentLoop.__init__` 的参数是运行时对象（registry / memory / hooks / strategy），不是可序列化的进程配置。判据见 `docs/design/param-naming-unification-20261109.md` §5.1。
- **不改外部生态约定的 env**（`OPENAI_API_KEY` / `NO_COLOR` / `HOME` / `LANGCHAIN_*`）。
- **不给业务 CLI 参数加品牌前缀**（`--strategy` / `--symbol` / `--metric` 等）。
- **不重建 GraphEngine / Ticket / fence**——编排层与执行层分离是对的。

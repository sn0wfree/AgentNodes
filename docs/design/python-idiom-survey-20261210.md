# Python 惯用法维度调研（2026-12-10）

> **性质**：**调研 + 判据**（承接 [design-pattern-reuse-survey-20261210.md](./design-pattern-reuse-survey-20261210.md)）。
> **基线**：commit `6b384931`（`src/` 干净）；测绘在隔离 worktree 上做。
> **范围**：前一轮谈 **GoF 设计模式**；本轮谈 **Python 特有的惯用法与语言机制**——
> 「哪些 Python 写法本仓还没用上，用上能省什么」。
> **方法**：AST 实测（全仓 `src/agentnodes` 482 个 py 文件 + `scripts/arch` 26 份门禁脚本），
> 并用**运行时**复现关键结论。
> **结论先行**：**本仓不缺设计模式，也不缺惯用法——缺的是异常层级的完整性。**

---

## 1. 一句话结论

上一轮结论是「模式用对了，只是实现被抄多遍」。本轮结论不同：

| 维度 | 实测 | 判定 |
|---|---|---|
| **结构化类型**（Protocol） | **32** 个 Protocol vs **4** 个 ABC | ✅ **已是 Pythonic 主流**，无需改造 |
| **数据类**（dataclass） | **90** 处 | ✅ 已充分使用 |
| **新式联合类型**（PEP 604） | **1751** 处 | ✅ **完全现代**（433 个文件带 `from __future__ import annotations`） |
| **异常层级**（Exception Hierarchy） | 曾有 **9 个异常类游离在外**、`ConfigError` **被定义两份** | ✅ **本轮全部收口**（6 个并入家族根 · 3 个信号改走 `BaseException`） |
| **宽泛 `except Exception`** | 559 处（其中 **132** 处会被 ruff `BLE001` 拦下） | ⚠️ 详见 §3.3 |
| **`match` 语句**（PEP 634） | **0** 处 | ❌ 有 18 条候选链，但**收益不足**（§4） |
| **`singledispatch`** | **0** 处 | ❌ 仅 9 条 isinstance 链，**不值得**（§4） |
| **`cached_property`** | **0** 处 | ❌ 9 个候选 property 的调用点几乎全为 **0**，**不值得**（§4） |

⇒ **真正可借鉴的 Python 惯用法只剩一个：统一的异常层级。**

---

## 2. 已经做对的：结构化类型是本仓的主流

这是最值得记录的**正面结论**——它说明本仓的架构决策**已经**走在 Pythonic 一侧：

| 项 | 实测 | 含义 |
|---|---|---|
| `typing.Protocol` 子类 | **32** | 依赖倒置靠**结构化子类型**，不靠名义继承 |
| `abc.ABC` 子类 | **4** | 名义继承只留给**真需要共同实现**的场合 |
| `runtime_checkable` | 11 个文件 | Protocol 还能做运行时检查 |
| `dataclass` | **90** 处 | 数据载体不再手写 `__init__` |
| PEP 604 联合类型 | **1751** 处 | 类型注解已彻底现代化 |

**具体落点**（Protocol 覆盖的领域）：
`kernel/agent/strategy/protocol.py`（4 个 Step 协议）· `kernel/agent/sandbox/protocol.py` ·
`kernel/context/protocol.py` · `kernel/session/state/projection_port.py`（2 个）·
`kernel/evolution/`（6 个 Source 协议）· `kernel/permission/approvals.py` ·
`kernel/runtimes/nodes/llm.py` · `kernel/workflow/agents.py` 等。

⇒ **「Ports & Adapters」（Cosmic Python / 六边形架构）在本仓已成型**：
`kernel/evolution/validation_gate.py` 的 `GenomeVersionStore` / `EventSink` 就是端口，
`kernel/agent/sandbox/protocol.py` 的 `ExecutionSandbox` 就是适配器端口。
**不需要再引入任何新模式来「对齐 Pythonic」——对齐早已发生。**

---

## 3. 真正的缺口：异常层级不完整（且有一处真缺陷）

### 3.1 缺陷：ConfigError 被定义了两份（同名不同类）✅ 已修

`foundation/errors.py` 与 `foundation/config/config_hub.py` **各定义了一个
ConfigError**——同名、**不同的类**：

| 位置 | 原定义 | 后果 |
|---|---|---|
| `foundation/errors.py:105` | `ConfigError(StrategyResearchError)` | 家族那份，except 它**抓不到** config_hub 抛的 |
| `foundation/config/config_hub.py`（原地 `from … import ConfigError`） | 曾自立 `ConfigError(Exception)`，与家族**无继承关系** |

**运行时实测**（本批修复前）：

~~~text
Hub    ConfigError: <class 'agentnodes.foundation.config.config_hub.ConfigError'>
Family ConfigError: <class 'agentnodes.foundation.errors.ConfigError'>
same class?  False
抓不到！Family except 漏过，落到 Exception: ConfigError
~~~

⇒ **「同名不同义」的定时炸弹**：任何人写 except ConfigError 时，
从哪个模块 import 决定了**捕获集合完全不同**。

**修法**：`config_hub.py` **删掉本地类**，直接复用家族那份
（名字保留以免破既有 import）。⇒ 全仓**只有一处** ConfigError 定义。

**行为变化（唯一的，且是修复方向）**：
except `foundation.errors.ConfigError` 现在**能**抓到 config_hub 抛的配置错误（此前漏过）。

**既有站点的捕获集合确实变宽了**（因两者现在是同一个类）：
`kernel/gateway/invariants.py:117` 的 `except ConfigError` 现在**也会**捕到
`LLMConfigError` 等 LLM 配置错误。但**实测影响为 0**——该 try 块只调用
`PlatformConfig.load()`（只抛配置错误），运行时验证：仍按预期抛出并被捕获。
⇒ 变宽方向**与修复方向一致**（配置错误归一），不引入误捕。

既有构造形态 `ConfigError("...")` **不变**（家族那份的 `details` 缺省为空字典）。

**回归锁**：新增 `tests/test_exception_hierarchy_contract.py`（5 用例）——
AST 断言「ConfigError 全仓唯一定义」+ 运行时断言「家族根能抓到 Hub 抛的」+ 构造形态兼容。

### 3.2 缺陷：9 个异常类游离在统一家族之外 ✅ 已收口

`foundation/errors.py` 的 docstring 原先声称：

> Every error raised by the agentnodes package derives from StrategyResearchError,
> so callers can catch the whole family with a single except clause.

**实测：9 个类直接继承 Exception，不在家族内**（docstring 与事实不符）：

| 类 | 位置（当前行号） | 被 except 的站点数 | 收口后 |
|---|---|---:|---|
| `SendTurnError` | `apps/chat/send_turn.py:72` | 0 | → `StrategyResearchError` |
| `ModelHubError` | `foundation/llm/model_hub.py:31` | 0 | → `StrategyResearchError` |
| `ProtocolVersionError` | `foundation/protocol.py:22` | 2 | → `StrategyResearchError` |
| `ToolError` | `kernel/agent/tools/core.py:138` | 3 | → `StrategyResearchError` |
| `InvariantViolation` | `kernel/gateway/invariants.py:38` | 0 | → `StrategyResearchError` |
| `PermissionDeniedError` | `kernel/permission/evaluator.py:55` | 0 | → `StrategyResearchError` |
| `PauseTimeout` | `kernel/agent/signals/pause.py:55` | 0 | → `BaseException`（控制流信号） |
| `RunCancelled` | `kernel/runtimes/cancel_scope.py:20` | 1 | → `BaseException`（控制流信号） |
| `GraphInterrupt` | `kernel/runtimes/graph_engine.py:102` | 4 | → `BaseException`（控制流信号） |

运行时复现（收口前）：`except StrategyResearchError` **抓不到 `ToolError`** ——
即 `foundation/errors.py` docstring 自己示范的「一条 except 抓全家族」用法有误导性。

**收口分两档，不是一视同仁**：

| 档 | 类 | 新基类 | 理由 |
|---|---|---|---|
| **真错误** | 上表前 6 个 | `StrategyResearchError` | 它们是失败，应当被家族根统一捕获、统一序列化（`code` / `details` / `to_dict`） |
| **控制流信号** | `GraphInterrupt` / `RunCancelled` / `PauseTimeout` | `BaseException`（**不是**家族） | 它们是「有理由的提前结束」，不是失败。放进家族会让 `except StrategyResearchError` 把**中断/取消/超时降级成错误**——正是要避免的语义丢失 |

信号改走 `BaseException` 的判据是 Python 自己的先例：`asyncio.CancelledError`
自 3.8 起从 `Exception` 改挂 `BaseException`，正是为了让宽泛 `except Exception`
吞不掉取消。**为什么现在可以改**（收口前不敢）：三个信号的**每一个**抛出点都在
引擎内被显式捕获，实测列出全部捕获点 —— `GraphInterrupt` 5 处
（`graph_engine.py` 节点包装 / t2 分支入口 / fanout 单分支、`swarm/runtime.py` worker、
`graph_compiler.py` 两处 node fn 抛出点之后的引擎捕获）、`RunCancelled` 2 处
（`graph_engine.py` 节点包装）、`PauseTimeout` 0 处（该异常当前**从未被抛出**，
只作类型备案）。`except Exception` 侧零依赖：无一处靠「宽泛捕获」来处理信号。

**回归锁**：`tests/test_exception_hierarchy_contract.py` 新增 5 条断言 ——
「除家族根外不得再有类直接继承 `Exception`」（AST）+「三个信号 `issubclass`
`BaseException` 且**不**是 `Exception`」+「运行时验证 `except Exception` 抓不到信号」+
「6 个真错误类现在都 `issubclass StrategyResearchError`」+ 
「`ToolError` / `PermissionDeniedError` 并入家族后 `to_payload` 的 wire 形态不变」。

> `foundation/errors.py` 的 docstring 同时订正：`Every error …` → `Most errors …`
> （收口前与事实不符），并新增「控制流信号不是错误」一节列出三个信号。

### 3.3 宽泛 except Exception：559 处，纪律不一

| 口径 | 数量 |
|---|---|
| 广义 except Exception/BaseException 总数 | **559** |
| 其中带 noqa: BLE001 标注（说明「故意宽泛」） | **383** |
| **未标注** | **176** |
| ruff BLE001 实际会拦下的 | **132**（与 AST 口径差 44：ruff 不报「捕获后立即重抛」的写法） |

⇒ 「故意宽泛」有标注、**无标注的 176 处**才是读者无法区分「故意」与「忘了」的地方。
**但本批不做**：176 处分布在 **67 个文件**，逐处判断动机需要业务语义
（已自动分类：log_only 59 · silent_pass 49 · other 29 · raises 24 · silent_none 15，
其中 48 处**无法**从代码形态推出动机）⇒ **自动生成注释会失真**。
正确做法是**逐处人工确认**，属独立工作。

---

## 4. 评估后明确不做的惯用法（附理由，避免以后重复讨论）

| 惯用法 | 实测候选 | 判定 |
|---|---|---|
| **match 语句**（PEP 634） | 18 条 ≥3 分支字符串链 | ❌ **不做**：本仓 requires-python >= 3.10（CI 最低 3.10）技术上可用，但这些链是**事件名分派**（`run.answer` / `text_delta`），改成 match **不减少行数、不消除重复**，只是换语法。且上一轮已实测 18 条链的**映射表零重复** ⇒ 无复用缺口 |
| **singledispatch** | 9 条 ≥2 分支 isinstance 链 | ❌ **不做**：全是 **2 分支**（`str/dict`、`dict/list`），singledispatch 的样板比 if isinstance 还长 |
| **cached_property** | 9 个「重活」property | ❌ **不做**：调用点频次实测 **`cost_samples`/`duration_ms_mean`/`active_loci`/`rule_ids` 全为 0**，`.mean` 仅 3 处 ⇒ **缓存收益为 0**，反而多一层状态失效语义 |
| **dataclass(slots=True)** | 88 个 dataclass | ❌ **不做**：仅 4 个类用了 `__slots__`；dataclass 默认已带 `__dict__`，改 slots 需逐个确认有无动态属性 ⇒ 收益小、回归面大 |
| **TypeGuard / TypeIs** | 0 | ❌ **不做**：无候选 |
| **ExitStack / contextlib.suppress** | 0 | ❌ **不做**：无候选 |
| **StrEnum** | 0 | ❌ **不做**：**3.11+ 才有**，而本仓下限是 **3.10**（CI `e2e.yml` 跑 3.10）⇒ **不可用** |
| **把 26 份门禁脚本的 AST 遍历抽公共件** | 11 份自带 helper | ❌ **不做**：逐字比对显示**无一逐字相同**（各扫各的领域：层归属 / SCC / 命名 / 路径字面量 / 边数）⇒ 是**形状相似**不是重复 |

---

## 5. 本批实施（1 项）

| # | 项 | 改动面 | 行为 |
|---|---|---|---|
| 1 | ConfigError 双定义收敛 | `foundation/config/config_hub.py` 删本地类、改用 `foundation.errors.ConfigError` | 家族 except ConfigError **新增**能抓 config_hub 抛的（修复漏过）；其余不变 |
| 2 | 6 个真错误类并入家族根 | `apps/chat/send_turn.py` · `foundation/llm/model_hub.py` · `foundation/protocol.py` · `kernel/agent/tools/core.py` · `kernel/gateway/invariants.py` · `kernel/permission/evaluator.py`：`(Exception)` → `(StrategyResearchError)` | `except StrategyResearchError` 现在**抓得到**这 6 类的实例（此前全部漏过）；各自 `to_payload` 不变 |
| 3 | 3 个控制流信号改走 `BaseException` | `kernel/runtimes/graph_engine.py`（`GraphInterrupt`）· `kernel/runtimes/cancel_scope.py`（`RunCancelled`）· `kernel/agent/signals/pause.py`（`PauseTimeout`）：`(Exception)` → `(BaseException)` | 宽泛 `except Exception` **不再**能吞掉中断/取消/超时；显式 `except GraphInterrupt` 等照常工作（引擎内全部捕获点未改） |

**验收标准**：

| # | 断言 |
|---|---|
| D1 | ConfigError 全仓**只有一处定义**（在 `foundation/errors.py`）—— AST 断言 |
| D2 | except `foundation.errors.ConfigError` 能抓到 config_hub 抛的配置错误 |
| D3 | except `config_hub.ConfigError` 站点（`kernel/gateway/invariants.py:117`）**运行时行为不变**（捕获集合变宽但该 try 块只抛配置错误，实测验证） |
| D4 | 构造形态 `ConfigError("...")` 不变 |
| D5 | 全量 pytest 0 failed；ruff check src 干净；层方向 / 模块环 / 文档引用门禁全绿 |

**实测回填（2026-12-10）**：
- `tests/test_exception_hierarchy_contract.py`：**10 用例全绿**（前 5 条锁 ConfigError，后 5 条锁 §3.2 的 9 类归位）
- 相关子集（异常契约 + config_hub + errors）：**32 passed**
- 全量 pytest：**9971 passed / 185 skipped / 13 xfailed / 0 failed**
- `ruff check src`：**All checks passed**
- `scripts/batch_gate.cmd`（19 步）：**ALL GREEN**
- `check_doc_code_refs.py`：**0 新增漂移**（2056 处引用全部解析；并行会话新增文档后引用总数上移，此处为复跑值）
- 架构图 / 框架数字：已按提交树口径回写复核全 [OK]（**482 文件 / 107,829 行**，L4 69 文件 / 13,337 行；新增 import 使 L2→L4 23→24、L3→L4 123→126）
- `foundation/errors.py` 的 docstring 原称「**Every** error … derives from `StrategyResearchError`」——
  实测有 9 个类不是，已订正为「**Most** errors …」并补上范围说明（行数中性）；
  `foundation/llm/errors.py` 的 `core.errors.ConfigError` 引用的是**改名前**的旧路径，已订正。

---

## 6. 遗留（记录，不在本批处理）

- **176 处宽泛 except Exception 未标注动机**（§3.3）：需逐处人工确认，67 个文件，不适合批量自动生成。
- **`openai_client._extract_error_code` 是生产死代码**（生产调用点 0，仅 2 个测试文件 import 它），
  且与 `provider/base.py::extract_error_code` **逐字相同** —— 删除属破坏性变更，已存卡跟进。

---

## 7. 减行数的余量测算（结论：本维度已耗尽，2026-12-10 收口后补测）

**基线**：本批三个提交之后的工作树。`src/agentnodes` 下 **484** 个 py 文件 / **107,945** 行
（含 `evals/` 等未并入四层口径的目录；四层口径是 482 文件 / 107,829 行，两个数不要混用）。

### 7.1 三个探测器的实测

| 探测 | 口径 | 结果 |
|---|---|---|
| 整函数体逐字重复 | 函数体去 docstring 后 AST 哈希相同；≥2 条语句、≥8 行、≥2 处 | 6 组，理论可省 **91 行** |
| 归一化语句块克隆 | 抹平标识符 / 字面量 / 参数名后；≥4 条连续语句、≥12 行、跨 ≥3 个函数 | **0 组** |
| if/elif 梯子 | ≥4 分支的分派链 | 15 处、**317 行** |

归一化克隆探测是最硬的一条：它问的是「**忽略它叫什么、只看它做了什么**」，答案是**一处都没有**。
⇒ 剩下的长函数是在做不同的事，不是同一件事被抄多遍。

### 7.2 那 6 组里一半是假收益

| 组 | 处数 | 可省 | 判定 |
|---|---:|---:|---|
| `_now_iso` | 4 | 27 行 | **不动** —— 正是上一轮裁定的 B 类时间戳（秒级 + `Z`，受事件/版本 schema 约束） |
| `_repo_root` | 2 | 19 行 | 真重复（`evals/run_evals.py` 与 `run_evals_llm.py` 连 docstring 都相同） |
| `extract_error_code` | 2 | 19 行 | 真重复，已有待办卡跟进 |
| `_read_llm_json` | 2 | 12 行 | **假** —— 体只剩一行委托，12 行是 docstring 撑的 |
| `to_dict` | 2 | 9 行 | 真（`kernel/session/models.py` 两个 dataclass） |
| `_get_db_path` / `_resolve_db_path` | 2 | 5 行 | 真但极小 |

### 7.3 107,945 行由什么构成

| 类别 | 行数 | 占比 |
|---|---:|---:|
| 代码 | 65,366 | 60.6% |
| docstring | 22,254 | 20.6% |
| 空行 | 13,617 | 12.6% |
| 注释 | 6,708 | 6.2% |

docstring 占比最高的文件：`kernel/memory/persistent.py` 31%（224 / 712 行）、
`foundation/llm/config.py` 25%、`kernel/agent/loop/core.py` 21%。

这三块非代码行合计 39.4%，删了行数立刻降——但它们是本仓赖以自查的契约（`file:line` 断言、§ 索引、
`check_doc_code_refs.py` 全靠它们），删属**删资产**，不是减冗余。

### 7.4 死代码候选：54 个 / 987 行，但绝大多数是假阳性

「全仓零引用的公开定义」实测 **54 个、987 行**。逐条核对后**多数是 FastAPI 端点**——
`@router.get/post` 由框架按装饰器注册，静态引用恒为 0：`search_sessions`、`system_info`、
`update_llm_config`、`goal_list`、`workflow_graph` 等全部属于此类。

**确认零调用的只有一处**：`apps/goal/workflow_config.py::build_autoresearch_workflow_config`，
**91 行**，其 8 个工具引用（`compute_factor` / `run_backtest` / `websearch` 等）全指向已删工具包。
它被 `scripts/arch/check_tool_refs.py:86` 的豁免注释遮住（理由是「R3 preset 化时整体删除」，而 R3 未执行），
使得门禁豁免变成了永久性遮蔽。本仓 2026-11-05 的设计
（[goal-capability-merge-design-20261105.md](./goal-capability-merge-design-20261105.md) §6 R3）
已裁定「删掉它、`goal_autoresearch_9agent.yaml` 成唯一事实源」——**决策已有，只是没落地**。

### 7.5 余量合计与判定

| 项 | 可省 |
|---|---:|
| 死函数 + 悬空工具引用 | 91 行 |
| 15 处 if/elif → 表驱动 | ~180 行 |
| 29 处手写 `to_dict` → `asdict` mixin | ~150 行 |
| **合计** | **~420 行 ≈ 0.39%** |

**判定：不推进（2026-12-10 决定）。** 不是「难做」，是**收益低于风险线**：`to_dict` 改造要动序列化
语义（键名映射、嵌套、自定义字段），15 处梯子改表要动分派面，而合计只减 0.39%。

**根本原因**：设计模式能把「重复 N 遍」变成「一份 + N 个空壳」，不能把「不同的事」变成「更少的事」。
所以**模式可削减的上界 = 现存重复量**。本仓逐字重复 0.08%、结构重复 0 组 ⇒ 上界 ≈ 100 行。
要「大幅」减行只有三条路，且都不是设计模式：

1. **删功能** —— 唯一能到 20%+ 的；
2. **折叠三前端**（api / cli / mcp）—— 但结构克隆 0 组说明它们是不同传输形态的各自适配，不是抄写，折叠要重新设计；
3. **删死代码** —— 真实可删量见 §7.4，远小于候选的 987 行。

**判据留档**：抽公共件的门槛只有「**逐字相同**」；形状相似、命名相像都不构成理由。
外加两个必要条件：语义同一（调用方不依赖差异行为）、收益真实（调用点频次 > 0）。

---

## 8. B 项落地：CLI 选项面声明式化（2026-12-10）

**做法**：新增 `foundation/utils/cli_args.py`（L4 通用件）——`Opt` 类型 + `add_opts()`
（按表逐条 `add_argument`）+ `opts_parent()`（构造可复用的 parent parser）。
`interfaces/cli/commands/rsi.py` 的 12 处 `add_argument` 收成 `_RSI_OPTS` 表，
装饰器改成 `add=lambda p: add_opts(p, _RSI_OPTS)`。

**实测收益：`rsi.py` 294 → 284 行（−10）。** 这就是 B 项的全部收益。

### 8.1 为什么另外 3 个文件不动（附实测理由）

| 文件 | add_argument | 不动的原因 |
|---|---:|---|
| `apps/goal/cli.py` | 46 | **零调用方**：`add_goal_subparsers` 在 `src/` 无任何引用，`interfaces/cli/__init__.py:458` 注明 goal 子命令已于 2026-11-04 从 CLI 移除 ⇒ 这 46 处是**不可达代码**。改它只是给死代码换写法（本次一度改动，核对可达性后已回退） |
| `interfaces/cli/__init__.py` | 39 | 散落在各子命令内、27 处本就单行。表条目与单行调用等长 ⇒ 收益 ≈ 0，可读性还变差 |
| `apps/scheduled_research/cli.py` | 18 | 17 处单行，同上 |

**口径澄清（关键）**：115 处里只有 **27 处是多行写法**，其余 **88 处本就是单行**。
声明式表只对「一处分 3-6 行」的多行写法有收益；把单行搬进表**行数不变**、
还把 `help` 文本挪进 dict 里更难读。⇒ **全量机械转换的净收益 ≈ 0**，实际收益全部来自
`rsi.py` 这一处「12 个选项挤在同一段 lambda 里」的块状结构。

### 8.2 验证

- `pytest tests -k cli`：**1088 passed**；`parse_args` 输出逐字比对不变
  （`rsi run --seed 7 --force` → `run 7 True None`；`rsi` → `status 0 None`）；
- `ruff check`：All checks passed；
- 层体量数字按提交树回写：L1 122 文件 / 23,731 行 · L4 70 文件 / 13,374 行 ·
  合计 483 文件 / 107,856 行，跨层边 L1→L4 88→89（新增 L4 件），上行违规仍 0。

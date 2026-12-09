# doc code refs 门禁：识别 `symbol(args)` 形态引用

> **性质**：缺陷修复（门禁盲区）· **日期**：2026-12-09
> **上游**：class 化批次 3 落地后，`check_doc_code_refs.py` 报「1 baseline entry no longer drift」——
> 根因是本门禁**取不到**改名后旧符号的期望符号，引用从「判定漂移」退化为「静默跳过」。
> **范围**：只改 `scripts/arch/check_doc_code_refs.py` 的符号取用与判定；不改 `docs/` 既有内容。

---

## §1 现状实测

### 1.1 盲区机制

`_expected_symbol()` 只认**纯标识符**（`_IDENT`）。引用后紧跟 `symbol(args)` 形态时：

```
`config.py:423` 的 `LLMConfig.coerce_int(out, "timeout_s", ...)`
                 ^^^^^^^^^^^ 含括号 -> 非 _IDENT -> 取不到期望符号 -> 静默跳过
```

跳过意味着该引用**只查存在性与行号越界，不查符号漂移**——门禁对这类引用半盲。

### 1.2 本仓实际暴露量（实测，非估算）

全仓 `docs/**/*.md`（排除 `archive/` 与 `design/adr/`）共 **1408** 处 file:line 引用，其中：

| 类别 | 数量 | 说明 |
|---|---|---|
| 期望符号为纯标识符 | 219 | 现行判定路径 |
| **期望符号取不到（跳过）** | **1189** | 其中 **59** 处紧邻存在 `symbol(args)` 形态候选 |
| 其余为多引用同行 / 表格多列 / 路径歧义 | — | 按脚本既有契约保持跳过 |

### 1.3 危害实证

class 化批次 3 把 `llm/config.py` 的 17 个模块级函数改名归入 `LLMConfig`（`_coerce_int` → `LLMConfig.coerce_int` 等）。
改名前后：

| | 引用形态 | 门禁行为 |
|---|---|---|
| 改名前 | `config.py:424` + `_coerce_int` | **判定漂移**（符号在别处）→ 进基线 → 门禁盯着 |
| 改名后 | `config.py:424` + `_coerce_int` | 取不到符号 → **静默跳过** → 基线条目失效 |

即：**改名会静默关掉门禁对这条引用的监视**。这不是文档错，是门禁的判定能力有洞。

---

## §2 方案

### 2.1 符号取用：增加「调用形态」分支

引用**紧邻**之后（跳过引用自身所在片段）的第一个反引号片段，若形态为 `name(...)`，取 `name` 作为期望符号。

### 2.2 判定：三条硬约束（逐条实测得出，不是推测）

裸扩展会引入约 **50% 误报**（实测：63 处候选里 40+ 处是误报）。下列约束是实测筛出来的：

| 约束 | 挡掉什么 | 实测依据 |
|---|---|---|
| **① 逐文件契约** | 跨文件导入符号（`SessionExecutionLease` 定义在别的模块）、commit hash（`d9945a5c`）、第三方符号（`FrozenInstanceError`） | 只在**被引文件内**找定义；找不到就跳过，不猜 |
| **② 邻接约束** | 引用与符号之间夹正文的误关联（如 `…（`genome_version.py:46` default_factory=dict）；`deactivate()`…`） | 间隔文本必须只含空白/箭头/开括号；夹正文即跳过 |
| **③ 接收者须本地** | `obj.method(...)` 里 `obj` 是别的对象 | 形如 `Cls.name(...)` 时，`Cls` 必须在被引文件内定义，否则符号不归本文件 |

### 2.3 判定结果四类

| 结果 | 条件 | 含义 |
|---|---|---|
| OK | 被引区间含该符号 | 引用正确 |
| OK | 被引区间落在该符号**定义体内** | 引用指向函数内部，正确 |
| **漂移** | 符号在被引文件内唯一定义，但被引区间既不含它、也不在它定义体内 | 锚点指错位置 |
| **改名** | 符号在被引文件内无定义，但**去掉前导下划线后**的名字在同文件内唯一存在 | 符号被改名（如 `_coerce_int` → `coerce_int`） |
| 跳过 | 上述都不满足（多定义 / 跨文件 / 第三方 / 间隔夹正文） | 不猜，保持现行契约 |

「改名」分支严格限定在**同一文件内**：批次 3 的改名就是文件内改名（`_coerce_int` → `LLMConfig.coerce_int`，同在 `llm/config.py`）。
跨文件定义（`try_load_dotenv` 在 `foundation/llm/config.py`、被引文件却是 `cli/commands/llm.py`）**不判改名**——那是另一文件的事。

### 2.4 定义体用 AST 区间，不用文本启发式

「引用区间是否落在定义体内」用 `ast` 取 `FunctionDef`/`ClassDef` 的 `lineno..end_lineno` 精确判定；
不靠缩进扫描（缩进启发式对多行签名、装饰器、嵌套函数都会算错）。

---

## §3 被否掉的方案

| 被否方案 | 否的理由（实测） |
|---|---|
| 只按「期望符号取不到就当漂移」 | 40 处误报：commit hash、跨模块导入符号、第三方符号（`FrozenInstanceError`）全被判漂移 |
| 符号在全仓找不到就判漂移 | 同上，且违反门禁**逐文件**契约（`defined_at` 会指向别的文件） |
| 允许引用与符号之间夹任意正文 | 同一行多个断言时，符号会被关联到错误的引用（如 `deactivate()` 实际属于下一处引用） |
| 接受 `obj.method(...)` 并取 `method` | `obj` 是别的对象时，`method` 不归本文件；实测此类全部无法在本文件内定位 |

---

## §4 明确不做

- 不改 `docs/` 既有文档内容（历史方案/审计快照的 `file:line` 是**当时事实**，改写即伪造历史）。
- 不动 `docs/archive/` 与 `docs/design/adr/`（脚本本就跳过）。
- 不改基线语义（既存漂移仍记基线，门禁仍只拦新增漂移）。
- 不引入第三方依赖（`ast` 是标准库）。

---

## §5 回滚

单文件改动：`git revert` 门禁脚本的那一个 commit 即可，基线文件随之回退。

---

## §6 验证

| 项 | 命令 | 结果 |
|---|---|---|
| 门禁自检 | `python scripts/arch/check_doc_code_refs.py` | 见 §6.1 |
| **注入违规（R-019）** | 插入一条 `symbol(args)` 形态的假引用 | 门禁须 exit 1 并报出 symbol_drift |
| 全量 pytest | `pytest tests -q -n 12 --dist loadgroup` | 见 §6.1 |
| batch_gate | `scripts\batch_gate.cmd` | 见 §6.1 |

### §6.1 实测数字回填

| 项 | 实测结果 |
|---|---|
| 门禁扫描量 | **1802** 处 file:line 引用（268 份 md） |
| 新分支判定结果 | 判出 **4** 条新漂移键（5 条记录，`gene-system-memory` 有 2 条同键） |
| 门禁自检 | `[OK] docs code references: 1802 file:line reference(s) resolve (268 md files scanned, 1525 skipped, 187 known drift)`，exit 0 |
| 基线 | 183 → **187** 条（新增 4 键，见 §6.3），diff 逐行核对：只多这 4 条，其余不动 |
| **注入违规（R-019）** | 新增 `test_doc_refs_callform_injection_goes_red`：合成仓库注入「引用行不在定义体内 + `target()`」→ 门禁 **exit 1** 且输出含 `symbol_drift` 与 `target` |
| 新增测试 | 7 条（`tests/test_scripts_arch.py`）：判漂移 / 正确行不判 / 注入变红 / 跨文件符号跳过 / 夹正文跳过 / 表格跨列跳过 / 改名判漂移；`-k doc_refs` **10 passed** |
| 全量 pytest | **9830 passed / 185 skipped / 14 xfailed / 0 failed**（98.55s） |
| batch_gate | **19 步 ALL GREEN**，exit 0 |
| ruff（门禁范围 `src` + `scripts/arch`） | All checks passed! |

> 注：`ruff check scripts`（含 `scripts/` 根目录的探针/回填脚本）另有 71 项既存违规，
> **不在** batch_gate 第 19 步的判定范围（`src` + `scripts/arch`）内，且与本批改动无关，
> 本批未触碰这些文件。

### §6.2 残留未判定量（启用新分支后仍保持跳过的）

| 项 | 实测 |
|---|---|
| 扫描总量 | 1802 处引用 |
| 其中 skipped（不判定符号） | **1525** 处 |
| 参与符号判定 | 277 处 |
| known drift（既存漂移，记基线） | 187 条 |

**跳过的原因分布**（实测，非估算）：

| 原因 | 说明 |
|---|---|
| 纯标识符取不到且无调用形态紧邻 | 引用后不跟 `symbol(...)`（原契约：只查存在性与越界） |
| 表格跨列 | `|` 分隔，符号不归本引用 |
| 夹正文 | 引用与调用形态之间有正文，多属下一处断言 |
| 跨文件符号 | 符号在被引文件内无定义（导入 / 第三方 / 别的模块）——**逐文件契约，不猜** |
| 本文件多处定义 | 无法归因到唯一定义处 |
| 接收者非本地 | `obj.method(...)` 中 `obj` 不是本文件的对象 |

> **口径说明**：1525 处 skipped 中绝大多数是**原契约下就不判定符号**的引用（纯标识符路径
> 同样会跳过），新分支只把其中「紧跟调用形态」的一部分变成可判定——即从「全盲」变为
> 「部分可判定」。剩余未判定量不等于「已知错误」，但也不等于「已验证正确」。

### §6.3 新增的 4 条基线条目（既存漂移，非新增问题）

| 文档 | 引用 | 符号 | 当前实际位置 |
|---|---|---|---|
| `auto-title-and-remove-tab-plus-20261123.md` | `kernel/session/service.py:1560` | `auto_title_session` | `service.py:1913` |
| `gene-system-memory-20261205.md`（2 处） | `harness_resolver.py:103` | `resolve_harness` | `harness_resolver.py:50` |
| `model-picker-key-gating-20261124.md` | `system.py:300` | `_provider_catalog` | `system.py:521` |
| `session-fork-turn-navigation-plan-20261128.md` | `event_store.py:405` | `replay` | `event_store.py:528` |

**为什么记基线而不改文档**（逐份核实文档性质）：

| 文档 | 自述性质 | 判定 |
|---|---|---|
| `auto-title-and-remove-tab-plus-20261123.md` | 「性质：方案。批准后才动代码；本文不改任何实现」 | 快照 → 记基线 |
| `gene-system-memory-20261205.md` | 「核验基线：`refactor/session-lifecycle-kernel` @ `89b5aa57`」 | 快照 → 记基线 |
| `model-picker-key-gating-20261124.md` | 「状态：方案。用户已批准……本文不改实现」 | 快照 → 记基线 |
| `session-fork-turn-navigation-plan-20261128.md` | 「性质：实施方案（已确认……B1-B3 已实施）」 | 快照 → 记基线 |

这 4 份文档的 `file:line` 是**当时事实**（写方案/取证时的代码位置），
改写成今天的行号即**伪造历史**——与门禁既有约定一致（`docs/archive/` 与
`docs/design/adr/` 正是为此被跳过）。既有基线里同批文档也早有同类条目
（如 `auto-title-...|service.py:223`），本批沿用同一处置方式。

**归因**：这 4 条漂移**不是本批改动引入**——实测批次 3 前后
`resolve_harness` 定义行均为 50、`_record_budget_usage` 均为 1021，
说明它们是长期存量，只是此前因门禁取不到符号而看不见。
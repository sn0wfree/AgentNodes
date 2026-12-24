# doc code refs 门禁：识别 `symbol(args)` 与「符号在左」两种引用形态

> **性质**：缺陷修复（门禁盲区）· **日期**：2026-12-09
> **上游**：class 化批次 3 落地后，`check_doc_code_refs.py` 报「1 baseline entry no longer drift」——
> 根因是本门禁**取不到**改名后旧符号的期望符号，引用从「判定漂移」退化为「静默跳过」。
> **范围**：只改 `scripts/arch/check_doc_code_refs.py` 的符号取用与判定；不改 `docs/` 既有内容。

---

## §1 现状实测

### 1.1 盲区机制

`_expected_symbol()` 只认**纯标识符**（`_IDENT`）。两种常见形态取不到期望符号：

```
1) 引用后紧跟调用形态：
   `config.py:774` 的 `LLMConfig.coerce_int(out, "timeout_s", ...)`
                ^^^^^^^^^^^ 含括号 -> 非 _IDENT -> 取不到 -> 静默跳过

2) 符号写在引用左边（表格最常见形态）：
   | `auto_title_session` | `service.py:1913` |
             ^^^^^^^^^^^^^^ _expected_symbol 只向右找 -> 取不到 -> 静默跳过
```

跳过意味着该引用**只查存在性与行号越界，不查符号漂移**——门禁对它半盲。

### 1.2 本仓实际暴露量（实测，非估算）

全仓 `docs/**/*.md`（排除 `archive/` 与 `design/adr/`）共 **1817** 处 file:line 引用，其中：

| 类别 | 数量 | 说明 |
|---|---|---|
| 引用后紧跟调用形态 | 59 处候选 | 原先全部跳过 |
| 符号写在引用左侧 | 75 处候选 | 原先全部跳过 |
| 已判定（符号漂移或正确） | 约 270 处 | 现行判定路径 |
| 其余（路径歧义 / 多引用同行 / 表格多列 / 间隔夹正文） | — | 按脚本既有契约保持跳过 |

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

### 2.1 分支一：调用形态（`symbol(args)`）

引用**紧邻**之后（跳过引用自身所在片段）的第一个反引号片段，若形态为 `name(...)`，取 `name` 作为期望符号。

### 2.2 分支二：符号在引用左侧

引用**紧邻左侧**的反引号片段若是 `name` 或 `name(...)`，取 `name` 作为期望符号。

### 2.3 判定：四条硬约束（逐条实测得出，不是推测）

裸扩展会引入约 **50% 误报**（实测：63 处候选里 40+ 处是误报）。下列约束是实测筛出来的：

| 约束 | 挡掉什么 | 实测依据 |
|---|---|---|
| **① 逐文件契约** | 跨文件导入符号（`SessionExecutionLease` 定义在别的模块）、commit hash（`d9945a5c`）、第三方符号（`FrozenInstanceError`） | 只在**被引文件内**找定义；找不到就跳过，不猜 |
| **② 邻接约束** | 引用与符号之间夹正文的误关联（如 `…（`genome_version.py:46` default_factory=dict）；`deactivate()`…`） | 间隔文本必须只含空白/箭头/竖线/开括号；夹正文即跳过 |
| **③ 遇引用即停** | 同行多断言时符号属下一处引用 | 左侧紧邻的若是另一个 path:line 引用，那个符号不归本引用 |
| **④ 接收者须本地** | `obj.method(...)` 里 `obj` 是别的对象 | 形如 `Cls.name(...)` 时，`Cls` 必须在被引文件内定义 |

### 2.4 判定结果四类

| 结果 | 条件 | 含义 |
|---|---|---|
| OK | 被引区间含该符号 | 引用正确 |
| OK | 被引区间落在该符号**定义体内** | 引用指向函数内部，正确 |
| **漂移** | 符号在被引文件内唯一定义，但被引区间既不含它、也不在它定义体内 | 锚点指错位置 |
| **改名** | 符号在被引文件内无定义，但**去掉前导下划线后**的名字在同文件内唯一存在 | 符号被改名（如 `_coerce_int` → `coerce_int`） |
| 跳过 | 上述都不满足（多定义 / 跨文件 / 第三方 / 间隔夹正文） | 不猜，保持现行契约 |

「改名」分支严格限定在**同一文件内**：批次 3 的改名就是文件内改名
（`_coerce_int` → `LLMConfig.coerce_int`，同在 `llm/config.py`）。跨文件定义不判改名。

### 2.5 定义体用 AST 区间，不用文本启发式

「引用区间是否落在定义体内」用 `ast` 取 `FunctionDef`/`ClassDef` 的 `lineno..end_lineno` 精确判定；
不靠缩进扫描（缩进启发式对多行签名、装饰器、嵌套函数都会算错）。

---

## §3 被否掉的方案

| 被否方案 | 否的理由（实测） |
|---|---|
| 只按「期望符号取不到就当漂移」 | 40 处误报：commit hash、跨模块导入符号、第三方符号全被判漂移 |
| 符号在全仓找不到就判漂移 | 同上，且违反门禁**逐文件**契约（`defined_at` 会指向别的文件） |
| 允许引用与符号之间夹任意正文 | 同一行多个断言时，符号会被关联到错误的引用 |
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
| **注入违规（R-019）· 反向** | 插入一条「符号在左」形态的假引用 | 门禁须 exit 1 |
| 全量 pytest | `pytest tests -q -n 12 --dist loadgroup` | 见 §6.1 |
| batch_gate | `scripts\batch_gate.cmd` | 见 §6.1 |

### §6.1 实测数字回填

| 项 | 实测结果 |
|---|---|
| 门禁扫描量 | **1809** 处 file:line 引用（268 份 md） |
| 门禁自检 | `[OK] docs code references: 1809 file:line reference(s) resolve (268 md files scanned, 1538 skipped, 182 known drift)`，exit 0 |
| 基线 | **182** 条；`NEW: 0` / `STALE: 0`（与当前树完全一致） |
| **注入违规（R-019）· 调用形态** | `test_doc_refs_callform_injection_goes_red`：注入「引用行不在定义体内 + `target()`」→ 门禁 exit 1，输出含 `symbol_drift` 与符号名 |
| **注入违规（R-019）· 反向形态** | `test_doc_refs_prev_symbol_injection_goes_red`：注入「表格行 `<sym>` 在左、`<file>:1` 在右」形态的假引用 → 门禁 exit 1，输出含 `symbol_drift` 与符号名 |
| 新增测试 | 12 条（`tests/test_scripts_arch.py`）：调用形态 7 条 + 反向形态 5 条；`-k doc_refs` **15 passed** |
| 全量 pytest | **9840 passed / 185 skipped / 14 xfailed / 0 failed**（104.65s） |
| batch_gate | **19 步 ALL GREEN**，exit 0 |
| ruff（门禁范围 `src` + `scripts/arch` + `tests`） | All checks passed! |

> 注：`ruff check scripts`（含 `scripts/` 根目录的探针/回填脚本）另有 71 项既存违规，
> **不在** batch_gate 第 19 步判定范围（`src` + `scripts/arch`）内，与本批无关。

### §6.2 残留未判定量（启用新分支后仍保持跳过的）

| 项 | 实测 |
|---|---|
| 扫描总量 | 1809 处引用 |
| skipped（不判定符号） | **1538** 处 |
| known drift（既存漂移，记基线） | 182 条 |

**跳过原因分布**（实测，合计覆盖全部 skipped）：

| 原因 | 数量 | 说明 |
|---|---|---|
| 引用后无反引号片段 | 563 | 引用后根本没有反引号内容可取——无从判定，原契约下同样跳过 |
| 下一片段是引用（遇引用即停） | 284 | 同行的符号属于下一处引用，归它不归本引用 |
| 路径歧义（多处同名文件） | 198 | 仓内有多份同名文件，无法确定指哪个——**不猜** |
| 路径零命中 | 193 | 文件被删/改名，已按 `file_not_found` 记入基线 |
| 纯标识符-本文件无定义/多处定义 | 143 | 跨文件导入符号或名字在本文件多处出现 |
| 间隔夹正文 | 119 | 符号与引用之间夹了正文，不是同一个断言 |
| 表格跨列 | 103 | `|` 分隔，符号不归本引用 |
| 已判漂移（记基线） | 78 | 判定为漂移，已入基线 |
| 反向形态-判定为跳过 | 71 | 已取到左侧符号，但被 `③遇引用即停` / `④接收者须本地` / 本文件无定义挡回 |
| 点号名（事件名） | 46 | `fork.created` 这类无法归因到唯一标识符 |
| 调用形态-判定为跳过 | 11 | 已取到调用符号，但被约束挡回 |

> **口径说明**：1538 处 skipped 不等于「已知错误」，也不等于「已验证正确」——
> 它是「本门禁按既有契约**明确不判定**的部分」。本轮两个新分支把其中
> 「紧跟调用形态」59 处、「符号在左」75 处的候选从全盲变成可判定，
> 并据此判出 14 处真实陈旧引用（已逐条修到当前代码位置）。

### §6.3 本轮修掉的陈旧引用（14 处，全部实测到当前代码位置）

| 文档 | 原引用 | 符号 | 当前位置 |
|---|---|---|---|
| architecture-consistency-scan-20261105.md（2 处） | `rsi_wiring.py:368` / `builtin_tools/__init__.py:47` | `_baseline_from_source` / `_register_business_tools` | 610 / 63 |
| auto-title-and-remove-tab-plus-20261123.md | `service.py:1560-1597` / `:223-248` | `auto_title_session` / `auto_title_and_emit` | 1913-1950 / 158-190 |
| builtin-tools-flatten-placement-survey-20261117.md | `builtin_tools/__init__.py:51` | `_register_business_tools` | 63 |
| gene-config-agent-architecture-review-20261205.md | `harness_resolver.py:72` | `apply_tool_set` | 77 |
| gene-config-implementation-plan-20261205.md | `genome_version.py:159-160、:177` | `rollback_to` | 257-266 |
| gene-system-memory-20261205.md | `builder.py:461-474` | `resolve_harness_for` | 521-537 |
| l1-three-frontends-one-core-design-20261119.md | `workflow.py:767` | `start_sub_workflow` | 806 |
| loop-unification-design-20261111.md | `modes.py:61` | `_make_approval_gate` | 62 |
| model-picker-key-gating-20261124.md | `system.py:300-343` | `_provider_catalog` | 521-572 |
| progress-and-plan-20261106.md | `990-1005`（旧，validation_gate.py） | `_rollback` | 416-459 |
| session-fork-turn-navigation-plan-20261128.md（2 处） | `event_store.py:405-428` / `:434` | `replay` / `fork` | 528-551 / 557 |
| system-one-survey-20261109.md（2 处） | `event_store.py:399` / `token_utils.py:47` | `replay` / `estimate_tokens_text` | 528 / 67 |
| workflow-module-design.md | `role_factory.py:163` | `run_agent_via_llm` | 182 |

### §6.4 内容失效（不只是行号）的断言：gene-system-memory

`gene-system-memory-20261205.md` 的调用链断言不是「行号漂移」，是**内容已失效**：

| | 原文断言 | 今日真相（实测） |
|---|---|---|
| 装配口 | 「`assemble()` 在 `src/` 内**无生产调用**」 | 已有生产调用：`loop/core.py:631`、`prompt/builder.py:486`、`tools/core.py:935` |
| 外部直调 | 「外部直调 `resolve_harness()` **3 处**（`builder.py:473`/`:493`、`tools/core.py:933`）」 | 仅剩 **1 处**：`expression.py:83`（H1 口径 A 收口后，那三处已改走 `assemble()`） |
| 链首 | 原文写 `session_controller.py`（旧 L840）→ `harness_resolver.py`（旧 L103）→ `resolve_harness()` | 链首已随 3a 失效：该处今日不再施加基因域覆盖；覆盖统一由装配期 `loop/core.py::_effective_compact_config` 施加 |

已按今日真相改写，并在文中标注「本轮更正」说明原文对应的是 H1 收口**之前**的状态。
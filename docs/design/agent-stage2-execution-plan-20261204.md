# 阶段 2 执行计划：骨架瘦身 · 第一批「减法与收口」（2026-12-04）

> **性质**：可执行计划（**只规划，不含实现**）。本文授权的是「按 §3 的批次执行」；
> 提交 / 推送 / 删除另行决定。
> **上位**：[长期路线六阶段](./agent-spine-roadmap-20261202.md) 阶段 2「骨架瘦身：边界外移」 ·
> [阶段 1 实施计划](./agent-stage1-bare-loop-plan-20261202.md)（阶段 1 已收官） ·
> [侵入点清单](./agent-loop-intrusion-map-20261203.md)（S1–S10 + P0–P4 排期）
> **来源**：侵入点清单的 S1–S10 判定 + 本轮对清单做的一次**源码级复核**（§2，有 5 处修正）
> **基线**：分支 `refactor/session-lifecycle-kernel` @ `35588364`（2026-12-04 08:41）
> **相关**：[补测第二轮执行计划](./test-round2-execution-plan-20261204.md)（并行会话在执行）

---

## 1. 范围

### 1.1 本批做（减法与口径统一，全部「行为零变化」）

| 项 | 内容 | 为什么现在做 |
|---|---|---|
| **S10** | max_iter 终答文案的数字读错来源（**两份同源**：`engine_adapters.py:379` 生产主路径 + `endings.py:91` legacy） | 已登记小缺陷，零风险；两处一起改，格式不动 |
| **S9a** | 删 `LoopEngineSpec.progress_approved` 死字段 | 全仓无写无读 |
| **S9b** | 删 `LoopEngine.run_to_completion` + 同步 2 处 docstring | 无真实调用点 |
| **S9c** | 退役 `_prepare_state` 的无 prepare 兜底分支 | 删前需先给测试注入 prepare（§2 修正 1） |
| **S8** | 两个薄转发壳退役（11 个方法搬进 `AgentLoop`） | 实现已搬走，只剩壳 |

### 1.2 本批不做（连同理由与前置）

| 项 | 为什么不做 | 前置条件 |
|---|---|---|
| **S6** 退役 legacy 循环体 | legacy **仍是可达回退路径**（`arun(engine="legacy")` + 两个环境变量回退链），删它 = 删回退能力，须走 R-004「删兼容层前先建只读审计」 | 批 3 单独做（§3.4） |
| **S7** 单一 messages 引用 | 落点 `engine_adapters.py` 与 `context/injector.py` **正是并行会话补测第二轮 P1-1 / P1-5 的对象**——先改实现 = 让对方照着会动的靶子写断言 | 等 P1-1 + P1-5 落地（批 4） |
| **S1** 事件统一进 Distributor | 影响所有 step，是本轮最大的单笔改动 | 另立方案 |
| **S2** 预算记账进 BudgetHook / **S3** 审批改 pause 原语 / **S4** 注入收编 ContextHub / **S5** 两套判定系统合并 | 属「外移」而非「减法」，需要各自的语义方案（S3 还涉及事件循环阻塞的架构缺陷） | 另立方案 |

> **为什么先做减法**：本批每一项都满足「**行为零变化**」——这正是阶段 2 的退出条件
> （[路线 §2](./agent-spine-roadmap-20261202.md)：*loop 体内不再出现「为外围系统而存在」的分支；
> 每个外围关注点都有唯一归属；行为零变化*）。外移批次（S1–S5）一旦动行为，差分测试的红绿
> 就分不清是「改对了」还是「改坏了」——先把尺子（bare 参照 + 差分 + 不变量）用顺，再动手术。

---

## 2. 复核：对侵入点清单的 5 处修正

侵入点清单是**静态取证**（调用点计数 + 文件体量）产物。本轮用 ripgrep 全仓复核 +
逐文件读实现，发现 5 处与当前代码不符。**按原清单直接执行会踩坑**，故先记在这里。

### 修正 1（影响排期）· S9 的 `SkeletonState` / `SimpleResult`：**兜底分支全仓无调用者**（2026-12-04 批 1 执行时二次核实）

清单把它们列为「引擎死代码，生产路径不达」。**本文初稿据此写成「不是死代码，是活兜底分支，
且有测试依赖」——那次判断错了，此处更正**：

- `engine.py` 的 `_prepare_state()` 在 `self._prepare is None` 时返回
  `SkeletonState(), SimpleResult()`——**确实是一个兜底分支**；
- 但**全仓没有任何调用者会走到它**：
  - 生产唯一构造点 `core.py:1248` **恒注入** `prepare=LoopPrepare(self)`；
  - 全部测试构造点（`test_loop_engine_gates.py:190`）**同样注入**；
  - `tests/test_decider_crash_isolation.py:77` 虽**不注入 prepare**，但它
    **只调 `_run_gate_once`（闸位级单测），从不驱动引擎循环** → 永远到不了
    `_prepare_state`；
  - 全仓 `run_stream` 的真实驱动点只有 4 处：`core.py:1211`（生产）·
    `test_loop_engine_gates.py:204` · `test_run_stream_dual_channel.py:118` ·
    `test_entry_unification.py:87`——后三者要么自建引擎（注入 prepare），
    要么走 `AgentLoop.run_stream`（内部经 `core.py:1248` 注入）。

⇒ **两个类 + 兜底分支都是死代码**，删除**不需要改任何测试**（初稿说「先给该测试
注入最小 prepare」是多余的）。批 1 实测：该测试在删兜底后**原样通过**。
连带把兜底改为**快速失败**（不注入 prepare 时驱动引擎即抛错），因为那个兜底
恰好掩盖「装配漏注入 prepare」这种真 bug。

（另一处初稿笔误：全仓 `LoopEngine(` 真实构造点只有 **3 处**（生产 1 + 测试 2），
`tests/test_entry_unification.py:154` 是 `assert "LoopEngine(" not in src` 的
**字符串字面量**，按文本 grep 会多算一处。）

### 修正 2 · S9 的 `progress_approved` 是**字段**不是函数

`engine.py:185` 是 `LoopEngineSpec` 的 dataclass 字段（`progress_approved: bool = False`）。
全仓 ripgrep 只命中定义行一处：**无写入、无读取** → 真死字段，可直接删（批 0）。

### 修正 3（影响排期）· S8 不是「纯减法」

清单写「实现已搬走，删除纯减法」。实测：

- 两个 mixin **仍是 `AgentLoop` 的基类**（`core.py:302-309`：六个 mixin 里 `LoopLifecycleMixin`
  与 `LoopTelemetryMixin` 各占一个位置，`core.py:295/298` 直接 import）；
- 它们承载 **11 个方法**。其中 10 个方法全仓共 **89 处**引用：
  `_trace_and_emit` 25 · `_afire_hooks` 19 · `_handle_stop` 10 · `_handle_max_iter` 9 ·
  `_finalize_metrics` 6 · `_run_claim_validation` 6 · `emit_tool_progress` 5 ·
  `_handle_iteration_timeout` 3 · `_handle_attempt_timeout` 3 · `_fire_hooks` 3；
  第 11 个是 `_emit`——**全仓同名符号太杂**（workflow / swarm / rsi_wiring 各有自己的
  `_emit`），故单独按 loop 包内口径计：**45 处调用点 / 7 个文件**
  （stream.py 20 · progress.py 7 · endings.py 6 · tools.py 6 · engine_adapters.py 3 ·
  core.py 2 · engine.py 1）；
- **11 个测试文件**直接**调用**这些方法（`test_agent_loop_events.py`、
  `test_assistant_message_event.py`、`test_loop_exit_net.py`、`test_llm_finalization_step_migration.py`
  等，见 §3.3 清单）——但它们**不 import 这两个 mixin**（调用的是真实
  `AgentLoop` 实例上的方法）→ **方法搬进本体后这些测试无需改动**；
- 且代码自己的 docstring 写的是「**阶段 3 删**」（`endings.py:8`、`loop/telemetry.py:5`），
  与清单的「阶段 2 P0」**冲突**。

⇒ **本批裁决挪到批 2**（而不是 P0）：它要搬方法（不是只删文件）。
阶段归属上，本计划认领「阶段 2 · 批 2」，`endings.py` / `loop/telemetry.py` 里
「阶段 3 删」的措辞同步改成指向本文。

> **初稿的一处错判（2026-12-04 批 2 执行时更正）**：本文初稿写「11 个测试文件
> 按名字 import mixin，改成 import 新落点」——**不成立**。全仓 grep
> `LoopLifecycleMixin` / `LoopTelemetryMixin` 在 `tests/` 下**零命中**；
> 唯一的字符串引用是 `tests/test_no_loop_compaction_cycle.py:51` 的参数化用例
> （`("compact.loop_compaction", "loop.lifecycle")`——它 import 的是**模块**，
> 删模块后该组合不再存在 → **删掉那一行参数**即可，不是改 import）。

### 修正 4（新增前置，清单未列）· S6 有一个「删前必须退役」的审计器

`kernel/agent/telemetry/legacy_audit.py:46` 定义 `LEGACY_ENGINE_SYMBOL = "_run_loop_core"`，
它的作用就是**审计 legacy 是否还在被用**；`tests/test_legacy_audit.py::test_audit_finds_current_residue`
断言当前仓库**必须**能扫到 `_run_loop_core` 的定义与调用。

而 R-004 要求「删兼容层前先建只读审计能力，且它**不依赖被删的那一侧**」。
legacy_audit 现在恰恰**依赖** legacy 的存在（它扫的就是 legacy 符号）→ 直接删 legacy
会让审计器失去判据、且测试断言反转。

⇒ **S6 的执行序必须是三步**（§3.4）：先把审计判据翻转为「legacy 残留」→ 再删 → 再让审计变绿。

### 修正 5 · S10 的文案有**两份**，生产主路径那份清单没记

清单只记了 `endings.py:91`（legacy 侧）。实测同一条文案在
`engine_adapters.py:376-381` 的 `LoopFinalize` 里还有一份，而 `arun` **默认走统一引擎**
（`core.py:1108-1123`）→ **生产主路径是 `engine_adapters.py:379` 那份**。

两处都读 `loop.max_iterations`，所以**缺陷在主路径上同样存在**；且
`engine_adapters.py:375` 的注释明写「语义与 legacy `_handle_max_iter` 逐字一致」——
只改一处会让两条路径文案分叉。⇒ S10 必须**两处同改、格式不动**（详见 §3.1）。

### 附注 · 一处行号漂移

清单写的 legacy 循环体范围 `core.py:1310-1594`（270 行）**已过时**：实测
`def _run_loop_core` 在 `core.py:1325`，函数体结束于 `:1607`（`return result`），
下一个 `def` 是 `:1609` → 实际 **283 行**。清单本身是 12-03 的静态取证，
此后 core.py 有过改动——**引用行号前必须现读**，别直接抄清单（§3.4 与 §3.5 已按实测值写）。

---

## 3. 批次

### 3.1 批 0 · S10 + S9a + S9b（零风险纯减法，≤1 小时）

**改动清单（6 个文件：4 个源码 + 2 个测试）**

| 文件 | 改动 | 行号锚 |
|---|---|---|
| `kernel/agent/loop/engine_adapters.py` | **统一引擎侧**：`LoopFinalize` 的 max_iter 文案改读 effective 值（**生产主路径**） | `:376-381`（文案在 `:379`） |
| `kernel/agent/loop/endings.py` | **legacy 侧**：`handle_max_iter` 的文案同样改读 effective 值 | `:86-99`（文案在 `:91`） |
| `kernel/agent/loop/engine.py` | 删 `LoopEngineSpec.progress_approved` 字段 | `:185` |
| `kernel/agent/loop/engine.py` | 删 `LoopEngine.run_to_completion` 方法 | `:607-613` |
| `kernel/agent/loop/core.py` | docstring 里「`run_to_completion` 等价物」改为「`_skeleton_result`」 | `:1215` |
| `tests/test_loop_exit_net.py` | docstring 里对 `run_to_completion` 的引用改为 `_skeleton_result` | `:27` |

> **同一条文案有两份**（侵入点清单只记了 `endings.py:91`）：
> `engine_adapters.py:379` 在 `LoopFinalize` 里又写了一遍，而 `arun` **默认走统一引擎**
> （`core.py:1108-1123`）——**这份才是生产主路径**，只改 legacy 那份等于缺陷没修。
> 两处必须一起改：`engine_adapters.py:375` 的注释明写「语义与 legacy `_handle_max_iter`
> **逐字一致**」，改一处会造成两条路径文案分叉。

> ⚠ **批 0 与并行会话的补测路径有文件重叠**（不是「零重叠」）：
> 并行会话正在写的 `tests/test_loop_engine_adapters.py:632-639`
> （`test_max_iter_answer_fallback_text`）正是对 `engine_adapters.py:379` 这段的**按字面断言**。
> 兼容条件见 §5.2 冲突点 1（只改数值来源、保留文案格式 → 其断言照过），
> 但**执行窗口必须避开它的覆盖跑批**（§5.3：跑批期间不动任何文件）。
> 另注：批 0 早前版本只改 `endings.py`，据此事写「与并行会话零重叠」；
> 修正 5 把 `engine_adapters.py` 纳入后，**该结论作废**。

**S10 的实现口径（防 AttributeError + 防第三处分叉）**

两处都是「读一个 loop 上的数字」，调用方可能是鸭子类型桩
（`engine_adapters` / 测试里的假 loop）。因此不能直接写 `loop._effective_max_iterations()`：

```python
effective = getattr(loop, "_effective_max_iterations", None)
cap = effective() if callable(effective) else loop.max_iterations
```

**建议抽成一个共享 helper**（如 `endings.effective_max_iterations(loop)`），两处都调它——
否则这次是「两处同改」，下次再加第三条路径又会分叉。

`_effective_max_iterations`（`core.py:850-856`）的语义：显式 strategy 时以
`strategy.config.max_iterations` 为准，否则用 `loop.max_iterations`——这正是
「显式 strategy 时文案数字错」（两处都读 `loop.max_iterations`）的根因。

**断言锚**（新增 `tests/test_loop_max_iter_message.py`）

按 R-009，断言必须**有正向前提**且用**绝对值**，不许靠对照物。
**统一引擎侧与 legacy 侧各跑一遍**（同一组语义，两条路径）：

1. 显式 strategy（`max_iterations=3`）而 `loop.max_iterations=10` → 文案必须含 `3`，
   且**不得**含 `10`（两条路径各一遍）；
2. 无显式 strategy → 文案必须含 `loop.max_iterations` 的实际值（两条路径各一遍）；
3. 鸭子桩 loop（无 `_effective_max_iterations`）→ 回落到 `max_iterations`，
   **不抛 AttributeError**（两条路径各一遍）；
4. **正向前提**：文案必须以 `Reached max_iterations=` 开头（否则用例 1 里
   `"10"` 恰好出现在别处也会通过——这是防空集合，不是走过场）；
5. **两条路径的文案必须逐字相同**（同一输入下 legacy 与统一引擎产出同一字符串）——
   这是 `engine_adapters.py:375` 那条注释的契约，必须有断言守着；
6. **非整数上限不得抛异常**（`None` / 字符串桩）——取数函数刻意**不强制 `int()`**：
   旧文案是 f-string 直接插值，任何值都能格式化；加 `int()` 会引入旧代码没有的
   TypeError 路径，与「行为零变化」冲突，也与参照实现
   （`tests/_fixtures/reference_loop.py:130` 的同名插值）不一致。

**新增/修改的 S9 断言**

7. `LoopEngine` 不再有 `run_to_completion` 属性（`not hasattr(LoopEngine, "run_to_completion")`）；
8. **正向前提**：`run_stream` 仍能产出恰一次 `done` 事件（删方法不得影响主路径）；
9. `dataclasses.fields(LoopEngineSpec)` 的字段集合不再含 `progress_approved`；
10. **不注入 prepare 时驱动引擎必须抛明确异常**（不是静默返回空结果）——批 1；
11. `SkeletonState` / `SimpleResult` 已从 `loop.engine` 模块消失，`__all__` 只剩
    `LoopEngine` 与 `LoopEngineSpec`——批 1。

**验证**：§4 全套 + `tests/test_loop_engine_gates.py`、`tests/test_engine_parity.py`、
`tests/test_loop_exit_net.py`、`tests/test_agent_loop_invariants.py` 定向跑。

**回退**：`git revert <本批提交>`（纯删除 + 一处文案，无需回填数据）。

---

### 3.2 批 1 · S9c：退役无 prepare 兜底分支（≤0.5 小时）

**前置**：批 0 已落地。

**改动清单**（**2026-12-04 实测后修订**——初稿以为要改测试，实测不需要，见 §2 修正 1）

| 文件 | 改动 |
|---|---|
| `kernel/agent/loop/engine.py` | 删 `SkeletonState` 与 `SimpleResult` 两个类；`_prepare_state` 在无 prepare 时**快速失败**（`RuntimeError`，带说明文案），不再返回空 state；`__all__` 只剩 `LoopEngine` / `LoopEngineSpec`；`dataclasses.field` 随之不再被引用（import 一并收窄） |
| `kernel/agent/loop/engine.py` | `__init__` 的 `prepare` 参数说明改写（「必须注入」+ 指向 `_prepare_state`） |
| `tests/test_loop_max_iter_message.py` | 断言 10（无 prepare → 抛错）与断言 11（两个桩类已删、`__all__` 已收窄） |
| ~~`tests/test_decider_crash_isolation.py`~~ | **不需要改**——该测试只调 `_run_gate_once`，从不驱动引擎循环（§2 修正 1） |

**为什么必须快速失败而不是留兜底**：兜底的语义是「引擎自测用」的 `SimpleResult`
（`engine.py:633` 原文）——它对生产毫无意义，且**掩盖**了「装配漏注入 prepare」
这种真 bug。删掉兜底后，漏注入会立刻炸——这正是我们要的（fail-closed）。

**为什么仍留作可选关键字参数**（而不是改成必填）：部分测试只测闸位
（`_run_gate_once`），从不驱动引擎循环——它们不需要 prepare。改成必填会让
那些测试被迫注入无用的桩；保持可选 + 运行时快速失败，两头都对。

**异常类型**：`RuntimeError`（不是初稿写的 `TypeError`/`ValueError`）——它是
**装配配置错误**（引擎被漏装了准备处理器），不是入参取值错误。

**断言锚**

10. 不注入 prepare 时，`LoopEngine.run_stream` 必须抛明确异常（不是静默返回空结果）；
11. **正向前提**：注入 prepare 的正常路径行为**不变**（`test_loop_engine_gates.py`
    现有断言全绿 + `run_stream` 仍产出恰一次 `done`）。

**风险**：若还有别处以 `LoopEngine(reasoner=None, actor=None)` 形态构造引擎，
会在运行期炸 → 执行前用 ripgrep 复查全部构造点（当前 **3 处**：生产 1 + 测试 2）。

---

### 3.3 批 2 · S8：两个薄转发壳退役（≤1.5 小时）

**前置**：批 0、批 1 已落地。

**改动清单**（**2026-12-04 实测后修订**——初稿以为要改 11 个测试的 import，实测不需要，见 §2 修正 3）

| 文件 | 改动 |
|---|---|
| `kernel/agent/loop/lifecycle.py` | **整文件删除**（`LoopLifecycleMixin` 6 个方法，壳里只剩 1 行转发） |
| `kernel/agent/loop/telemetry.py` | **整文件删除**（`LoopTelemetryMixin` 5 个方法） |
| `kernel/agent/loop/core.py` | 基类列表去掉两个 mixin（剩 4 个）+ 两行 import 删除 + **11 个方法搬进 `AgentLoop` 本体** + 新增 `from ...loop import endings as _end` |
| `kernel/agent/loop/__init__.py` | 文件布局说明同步（删两行 + 一句说明） |
| `kernel/agent/loop/endings.py` | docstring 的「保留为薄转发壳（阶段 3 删）」→ 已删除的措辞 |
| `kernel/agent/telemetry/agent_telemetry.py` | docstring 的「兼容层…（阶段 3 删）」→ 已删除的措辞 |
| `kernel/agent/loop/engine_adapters.py` | 注释里指向 `loop_lifecycle.py:41-68` 的行号 → 改指 `endings.py` |
| `tests/test_no_loop_compaction_cycle.py` | **删掉**参数化里的 `("compact.loop_compaction", "loop.lifecycle")` 一行（该模块已不存在） |
| `tests/test_loop_max_iter_message.py` | 断言：两个壳模块已不可 import · MRO 只剩其余 4 个 mixin · **11 个方法全部还在**（防搬漏） |
| ~~11 个调用方测试文件~~ | **不需要改**——它们调用的是实例方法，不是 import mixin |

**11 个方法的新落点**（`endings.py` 与 `telemetry/agent_telemetry.py` 已有模块级实现，
薄壳只是 1 行转发）：

| 方法 | 已有实现落点 | 新落点 |
|---|---|---|
| `_handle_iteration_timeout` / `_handle_attempt_timeout` / `_handle_max_iter` / `_handle_stop` / `_finalize_metrics` / `_run_claim_validation` | `loop/endings.py`（模块级函数） | `AgentLoop` 本体方法，方法体仍转发 `endings.*` |
| `_fire_hooks` / `_afire_hooks` / `_emit` / `_trace_and_emit` / `emit_tool_progress` | `agent/telemetry/agent_telemetry.py` | 同上 |

**为什么搬进 `AgentLoop` 而不是改成调用点直调模块函数**：89 处调用点里绝大多数是
`self._xxx(...)` 形式；改成 `endings.handle_max_iter(self, ...)` 要改全部调用点，
收益（少一层转发）抵不过 churn（89 处 + 11 个测试文件）。**先消除 mixin 这一层，
调用点形态保持不变**——这是本批的收益上限，也是诚实边界（见 §8）。

**受影响的测试文件**（ripgrep 实测，直接调用薄壳方法或 import mixin）：
`test_agent_loop_events.py`(2) · `test_assistant_message_event.py`(2) · `test_loop_exit_net.py`(2) ·
`test_llm_finalization_step_migration.py`(3) · `test_agent_runtime.py`(1) ·
`test_decider_crash_isolation.py`(1) · `test_engine_parity.py`(1) ·
`test_legacy_engine_net.py`(1) · `test_loop_engine_equivalence.py`(1) ·
`test_swarm_graph_unification.py`(1) · `test_tool_execution_step_hooks.py`(1)

**断言锚**

10. `AgentLoop` 的 MRO 中**不再有** `LoopLifecycleMixin` / `LoopTelemetryMixin`
    （`assert LoopLifecycleMixin not in AgentLoop.__mro__`）；
11. **正向前提**：11 个方法仍可调用且行为不变——用现有 11 个测试文件当护网，
    另补一条「`AgentLoop` 仍具全部 11 个方法」的存在性断言（防搬漏）。

---

### 3.4 批 3 · S6：退役 legacy 循环体（**本批只给前置与判据，细节待前置落地后补写**）

**必须先做的三步**（R-004「删兼容层前先建只读审计」）：

1. **改造 `legacy_audit`**：判据从「legacy 存在（阻塞删除）」翻转为
   「legacy 残留（退役后应为 0）」——扫的是**回退面**而非 legacy 符号本身：
   `AGENTNODES_ENGINE` / `AGENTNODES_SKELETON` 的读取点（`core.py:1113/1116`）、
   `engine == "legacy"` 分支（`core.py:1124-1126`）、旧循环体符号。
   改造后它**不依赖被删的那一侧**，符合 R-004。
2. **删 legacy**：`_run_loop_core`（`core.py:1325-1607`，**283 行**）+ `arun` 的
   `engine="legacy"` 分支 + 两个环境变量回退链。
   连带：`AGENTNODES_ENGINE` / `AGENTNODES_SKELETON` 按 **R-003** 降级为诊断事实
   （进 `_LEGACY_NAMES` / `LEGACY_LIVE_ENVS`，由 `settings.get_legacy()` 显式直读），
   **不留在读取层**。
3. **让审计变绿**：`tests/test_legacy_audit.py` 的断言从「必须扫到 legacy」
   翻转为「残留为 0」。

**判据**：`legacy_audit` 报告 0 残留 + 全量绿 + 差分测试仍全绿。

**未列依赖**（执行时必须逐条处理；前两条有 ripgrep 行号支撑，第三条是**语义锚**）：

| 依赖 | 实测形态 | 处置 |
|---|---|---|
| `tests/test_dual_path_permission.py:107/110` | **真跑** `_run_loop_core` 两种 `async_mode` | 该用例要改为跑统一引擎或退役 |
| `tests/test_m3d_image_guard.py:338` | monkeypatch `loop._run_loop_core` = legacy 替身 | 改指向统一引擎 |
| `tests/test_loop_gap_adjudication.py` | **不引用 legacy 代码**——ripgrep `legacy` / `engine=` / `_run_via_skeleton` / `_run_loop_core` 在该文件里只命中**注释与 docstring**（`:4` 「契约与 legacy 同向」、`:10` 「legacy core.py:1466-1472 语义恢复」、`:15` 「legacy 口径，endings.py:54/76」、`:120` 「必须回灌 tool 消息（legacy 语义）」）。它测的是**统一引擎**的行为，legacy 只是它的**语义参照物** | **不会红**，但注释里的 legacy 行号会随 legacy 退役而失效 → 属「失去可追溯性」而非「依赖断裂」：批 3 收尾时把这些注释改写成**自包含的语义描述**（说清「熔断应阻止工具执行」「attempt 超时应报 timeout」），不再指向将被删的行号 |

**连带（本轮新查证）**：删 legacy 后 `endings.py` **不会整体变成死代码**——
`_handle_stop` 与 `_handle_max_iter` 的**真实调用点各只有一处**，且都在 legacy 循环体内
（`core.py:1325-1607`）：`core.py:1489` / `core.py:1584`。
其余 4 个函数仍被使用：`_handle_iteration_timeout` / `_handle_attempt_timeout` 在超时包装器里
（`core.py:904/931/964/1064`，两条路径共用），
`_finalize_metrics` / `_run_claim_validation` 被**统一引擎**的
`strategy/steps/finalization.py:47/48` 调用。

⇒ 批 3 的删除范围**含**「`endings.py` 的这两个函数」，**不含**「整个 `endings.py`」。

**「唯一」的范围限定**（不要笼统写成「唯一」）：

| 名字 | 真实调用点 | `tests/` 里的出现 |
|---|---|---|
| `_handle_stop` | **1 处**：`core.py:1489` | **零真实调用**（带括号 ripgrep 0 命中）；5 处提及全是 docstring/注释：`test_assistant_message_event.py:4/70`·`test_engine_parity.py:11`·`test_legacy_engine_net.py:17`·`test_loop_engine_equivalence.py:163` |
| `_handle_max_iter` | **1 处**：`core.py:1584` | 同上（同一批 5 处提及） |

**独立佐证**：`tests/test_engine_parity.py:11` 的 docstring 已经写着
「``max_iter`` 终答文案（``_handle_max_iter`` **只由 legacy 调用**）」——
与本条结论一致，不是新推断。

⇒ 那 5 处 docstring/注释属**语义锚失效**（不红、但指向的代码要没了），
处置与 `test_loop_gap_adjudication.py` 同类：批 3 收尾时改写成自包含的语义描述。

另注：`tests/test_llm_finalization_step_migration.py:65/68` 里的
`_finalize_metrics` / `_run_claim_validation` 是**假 loop 自己定义的同名桩**
（不是对真函数的调用），删除真函数不会让它们红。

**风险**：legacy 虽是回退路径（`arun` 默认走 skeleton，`core.py:1108-1119`），
但**回退链是生产可用的应急手段**——删它等于放弃「统一引擎出问题时的人工回退」。
建议：先按 §3.4 第 1 步把审计改造成「残留清单」，用它产出一份**回退面清单**，
再决定是否连回退链一起删。

---

### 3.5 批 4 · S7：单一 messages 引用（**执行前发现语义冲突 → 待裁决**）

> **2026-12-04 执行前的取证结论**：本文初稿的方案（删掉 `list(messages)`，
> 改成单一可变引用）**与两处被刻意钉住的语义冲突**，不能直接照做。详见下。

**前置**：① 补测第二轮 P1-1（`engine_adapters` 接线契约）与 P1-5（`context/injector`）已落地；
② 批 3 完成。

**现状**：`core.py:136` 的 `_make_strategy_ctx` 做 `messages=list(messages)`（浅拷贝），
调用方必须 rebind——`core.py` 内 **8 处**（`:1402 / 1426 / 1464 / 1484 / 1498 / 1509 / 1557 / 1591`）、
`engine_adapters.py` 4 处（`:58 / 77 / 146 / 421`），
`engine_adapters.py:91` 的注释明写这件事；`strategy/loop_context.py:31/67` 也记着副本契约。
漏 rebind 的历史事故是 **provider 400**（MiniMax 事故线）。

**已有护网**：`tests/test_loop_message_ordering.py`（专门测副本契约）·
`tests/test_agent_loop_strategy_wiring.py`（import `_make_strategy_ctx`）·
`tests/test_loop_v2_decision_migration.py`（`:224/243` 测 `_make_strategy_ctx` 携带 hook ctx）。

#### 冲突证据（执行前取证，2026-12-04）

浅拷贝**不是**可以随手「优化」掉的实现细节，它承担两处**被明确钉住**的语义：

| # | 语义 | 证据 |
|---|---|---|
| 1 | **crash 隔离**：步骤中途抛异常时副本丢弃，部分 append 不被工作列表采纳 | `core.py:154-164` docstring 原文：「副本同时是 **crash 隔离**……**刻意语义，勿『优化』掉拷贝**」；且 `tests/test_loop_message_ordering.py::TestStrategyCtxCopyContract` 专门写了「**删掉 `list(messages)`（"优化"）会让本测试红**」 |
| 2 | **compaction 的整表替换**：`engine_adapters.py:66` 是 `ctx.messages = comp_r.output["messages"]`——compaction 产出的是**新列表**，不是原地修改 | 共享单一引用后，compaction 无处安放「整表替换」，只能改成原地重写（语义变化） |

⇒ **S7 的字面方案会删掉一条被两次钉住的刻意语义**，与阶段 2 的退出条件
（「**行为零变化**」）直接冲突，也与不变量 2（工具结果必须紧跟其对应 assistant 轮）
在步骤崩溃路径上冲突。

**真正要消的是事故类**（「漏 rebind → provider 400」），不是副本本身。
三个可选方向（**需拍板**）：

| 方案 | 做法 | 语义变化 | 代价 |
|---|---|---|---|
| **A（推荐）** | **保持副本 + 生产侧序列校验**：在发往 provider 前校验「tool result 必须紧跟携带匹配 tool_call_id 的 assistant 轮」，坏序列**本地 fail-fast**（可读错误）而不是发出去吃 400 | **无**（坏序列本来必 400，只是提前在本地报错） | 低：1 处校验 + 1 个用例；不动 12 个 rebind 点 |
| **B** | **共享列表 + 失败回滚**：删浅拷贝，步骤直接 append 共享列表；步骤抛异常时把列表截回调用前长度 | **有**（成功路径写回自动、失败路径需回滚；compaction 改原地重写） | 高：12 处 rebind 点 + compaction 语义 + `TestStrategyCtxCopyContract` 需按 R-009/R-010 重写 |
| **C** | **暂不做 S7**：阶段 2 收敛为「减法三批 + S6 退役 legacy」，S7 另立方案 | 无 | 0；风险是 rebind 事故类仍在（但护网测试 + 事故注释在） |

**裁决（2026-12-04，维护者拍板）**：**走方案 A**——保持副本 + 生产侧序列校验。
方案 B（共享列表 + 失败回滚）**不做**：它要改 12 个 rebind 点 + compaction 的整表替换语义，
且与被两次钉住的刻意语义（crash 隔离）正面冲突；方案 C（暂不做）不解决问题。

**方案 A 的实现（批 4 · 已落地）**

| 位置 | 改动 |
|---|---|
| `kernel/agent/loop/core.py` | 新增模块级 `_message_sequence_error(messages) -> str \| None`（判定规则 = 仓库 provider mock 的同一套）；在 `_get_response` **开头**（provider 唯一收口，stream/achat/chat 三条分支都在它里面）调用 |
| 同上 | 命中时**复用 provider 错误路径的形状**：`LLMConfigError` → `_handle_llm_error`（写 `result.error` + error 事件）→ `on_error` hook → 返回 None。**坏序列本来必被 provider 拒（必然 400），这里只是提前成本地可读错误** |
| `tests/test_loop_message_sequence_guard.py` | **新增**：判定规则单测（好/坏序列各若干）+ 接线两层（坏序列 → provider **一次未调** + `result.error` 有可读信息 + error 事件已发；合法序列 → provider 照常被调） |
| `tests/test_loop_message_ordering.py` | **既有缺陷修正**（见 §9.8）：它的 provider mock 比真实 provider 更严——并行工具调用（一条 assistant 带 N 个 tool_calls → N 条 tool 结果）是**合法**序列，旧 mock 会误判 |

**判据**：① 生产侧校验能在 provider 之前抓住坏序列（接线用例钉死）；② 合法序列不受影响
（含并行工具调用形态）；③ 全量绿（守卫在**每次** provider 请求前跑，全量是唯一能暴露
假阳性的关卡）；④ `result.error` 形状与 provider 400 路径一致。

---

## 4. 每批固定验证清单

| 步 | 命令 | 判据 |
|---|---|---|
| 1 | `git status` + `git log --oneline -5` | 确认不覆盖他人改动（并行会话在同仓作业） |
| 2 | `ruff check <本批改动文件>` | 0 问题 |
| 3 | 定向 pytest（本批涉及的测试文件） | 全绿 |
| 4 | 全量 `pytest tests -q -p no:hypothesispytest -p no:hypothesis -n 12 --dist loadgroup` | 0 failed（`-n 12` 是本仓默认，见 `.rules/rules.md` §2.1） |
| 5 | `scripts\batch_gate.cmd` | ALL GREEN（13 步 + 覆盖率锚） |
| 6 | `python scripts/arch/sync_architecture_diagram.py --write` + 复核 | 架构图与代码一致（**本批改 `src/` → 必跑**） |
| 6b | `python scripts/arch/check_framework_numbers.py` | **框架文档（md + HTML）体量数字与代码一致**（见 §4 补记：这条本批才补上） |
| 7 | 逐文件 diff 复核 | 只减不增（覆盖率分母会变，见 §5.3） |

**提交方式**：每批一个**路径限定**提交，message 用中文 `<type>(<scope>): 说明`
（`.rules/rules.md` §2.4；提交需用户确认）。

---

## 5. 与并行会话的互斥窗口

### 5.1 事实（**状态快照，执行前必须复查**）

- 并行会话正在执行[补测第二轮](./test-round2-execution-plan-20261204.md)（P0-A → P1 五项）；
- 2026-12-04 08:52 的快照：**批 0（P0-A 墙钟抗噪）已提交**（`58dda22d`），
  **批 1（P1-1 `engine_adapters` 接线契约）进行中**——
  `tests/test_loop_engine_adapters.py` 为未跟踪新文件；
- 它的纪律写死：「跑批期间**不动任何文件**」「逐文件 diff 只增不减」「每批一个路径限定提交」。

> 上面的批次状态是**快照，不是保证**——并行会话随时在推进。
> 动手前必须用下面的命令现场确认两件事：① 它当前在第几批；② **它此刻不在跑批窗口**。

**怎么确认它此刻不在跑批窗口**（不要假设，要现场查）：

```powershell
Get-CimInstance Win32_Process -Filter "Name like '%python%'" |
  Where-Object { $_.CommandLine -match 'cov_gate|pytest.*--cov' } |
  Select-Object ProcessId, CommandLine
```

命中 `cov_gate.py --run` 或 `pytest ... --cov=...` 即为**在跑批**。
（辅助信号：`tmp/coverage_run.log` 的 mtime 会随跑批刷新。）

**窗口内的硬约束**：跑批期间**任何文件都不动**——包括**新增测试文件**。
新增测试会改变 pytest 收集数与覆盖率分母（collect 锚 / `cov_gate` 锚都会被带偏），
所以「先写测试、跑批后再改实现」这条看似安全的拆法**不成立**：
必须先确认 `cov_gate.py --run` 与 `pytest ... --cov` **两个进程都已退出**，
再开始任何文件改动（含新增测试）。

### 5.2 冲突点（必须先对齐的两处）

| # | 冲突 | 说明 | 建议 |
|---|---|---|---|
| 1 | **S10 与它的 P1-1 同面** | 它的 P1-1 已写 `tests/test_loop_engine_adapters.py:637-639`，**按字面**钉死 `"Reached max_iterations=10 without a final answer."`；其 `_FakeLoop` 有 `_effective_max_iterations()`（`:214-215`）返回 `max_iterations` | **兼容条件已实测**：只改**数值来源**、**不动文案格式** → 它的 fake 上结果仍是 `10`，断言照过；**改格式会直接让它红**。我先做批 0 并同步此结论 |
| 2 | **批 2–4 与它的 P1-1 / P1-4 / P1-5 同文件** | 它补的是 `engine_adapters.py` / `loop/tools.py` / `context/injector.py` 的**测试**；我批 4 改 `engine_adapters.py` 的**实现** | 严格串行：**它的 P1-1/P1-5 落地后**才开始批 4 |

### 5.3 覆盖率锚的位移（它需要知道）

批 0–2 删的是 `src/` 里的语句 → 覆盖率**分母变小**。删掉的若是未覆盖语句，覆盖率百分比
**上移**；若删的是已覆盖语句，百分比可能**下移**。无论哪种，它那套方向性锚
（`scripts/cov_gate.py`）都会与新数字错位。

⇒ **约定**：我每批提交后主动报出「本批删了多少行 / 覆盖率锚应重算」，
它在自己的「收官：锚值重算」时用最新数字（它的计划里本来就有这一步）。

---

## 6. 退出条件

**本批（批 0–2）完成**：

1. `kernel/agent/loop/` 目录体量下降（当前 14 文件 / 5,069 行 → 目标：文件数与行数均减）；
2. **行为零变化**：差分测试（`test_engine_parity.py` + `test_loop_engine_equivalence.py`）
   与不变量门禁（`test_agent_loop_invariants.py`）全绿；
3. 混合路径与回退面未变（`AGENTNODES_ENGINE` / `AGENTNODES_SKELETON` 仍按原语义生效）；
4. 架构图与代码一致（`sync_architecture_diagram.py` 全 `[OK]`）；
5. `batch_gate` ALL GREEN，覆盖率锚无回归（或已重算并说明位移原因）。

**阶段 2 全部完成**（本批之后还有批 3、批 4 与 S1–S5 外移批次）：

- loop 体内不再出现「为外围系统而存在」的分支；
- 每个外围关注点有唯一归属（漏斗 / 钩子 / L4 端口）。

---

## 7. 风险表

| 风险 | 触发条件 | 预案 |
|---|---|---|
| 薄壳方法搬漏 | 批 2 只搬 11 个方法中的 10 个 | 断言 11（存在性）+ 11 个受影响的测试文件当护网 |
| 鸭子桩 loop 缺 `_effective_max_iterations` | 批 0 的 S10 改用直接属性访问 | 用 `getattr` + `callable` 兜底（§3.1），断言 3 覆盖 |
| 还有别处构造无 prepare 的 `LoopEngine` | 批 1 删兜底 | 执行前 ripgrep 复查全部构造点（当前 **3 处**：生产 1 + 测试 2） |
| 与并行会话抢同一文件 | 批 0 与 P1-1 同面 | §5.2 的两条约定 + 每批路径限定提交 |
| 覆盖率锚错位导致它的门禁红 | 批 0–2 改了 `src/` | §5.3 约定：主动报数，让它收官时重算 |
| 删 legacy 丢掉应急回退 | 批 3 | 先用改造后的审计产出「回退面清单」，再决定连回退链一起删 |
| 文档与代码漂移 | 批 2 后 `endings.py:8` / `loop/telemetry.py:5` 的「阶段 3 删」失效 | 批 2 内同步改这两处措辞指向本文 |

---

## 8. 诚实边界

- 本计划是**静态取证 + 读实现**得出的，未执行任何改动；批 0–2 的耗时估算是量级判断，不是实测；
- §3.4 / §3.5 只给了前置与判据，**细节待前置落地后补写**——现在写细节等于凭空设计
  （与 test-round2 计划对 P2/P3 的处理同风格：只给概要）；
- 批 0 的 S10 改动的是**用户可见文案**（max_iter 提示里的数字），虽然「行为零变化」指控制流不变，
  但文案会变 → 属于可观察变化，需在提交说明里写清；
- 本计划假定并行会话的补测按其计划推进；若它改了 `engine_adapters.py` 的**实现**
  （而非只加测试），批 4 的前置条件需重新评估；
- 未覆盖：真 LLM、真浏览器、跨进程隔离路径——本批不涉及，但「全量绿」也不等于真机验收。

---

## 9. 执行记录（批 0 – 批 2 + 批 4 · 2026-12-04）

### 9.1 实际改动

| 文件 | 改动 |
|---|---|
| `kernel/agent/loop/endings.py` | 新增 `effective_max_iterations(loop)`（共享取数函数）+ `handle_max_iter` 改用它 |
| `kernel/agent/loop/engine_adapters.py` | import 该函数 + `LoopFinalize` 的 max_iter 文案改用它（**生产主路径**） |
| `kernel/agent/loop/engine.py` | 删 `LoopEngineSpec.progress_approved` 字段、删 `LoopEngine.run_to_completion` |
| `kernel/agent/loop/core.py` | `_skeleton_result` 的 docstring（`run_to_completion` → 统一引擎路径的结果出口） |
| `tests/test_loop_max_iter_message.py` | **新增 9 个用例**（S10 断言 1–5 两路径各跑一遍 + S9 死代码退役断言） |
| `tests/test_loop_exit_net.py` | docstring 里 `run_to_completion` → `loop._skeleton_result` |
| `docs/design/framework-and-principles-v1.2.md` / `docs/框架与理念 · v1.2.html` | 层体量数字（L3 54,316→54,340 · 合计 101,431→101,455） |
| `docs/architecture-diagram.html` | `sync_architecture_diagram.py --write` 自动回写 |

### 9.2 验证结果

| 项 | 结果 |
|---|---|
| 定向回归（我的新文件 + 并行会话的 `test_loop_engine_adapters.py`） | 50 passed |
| **完整全量**（`PYTHONUTF8=1 -n 12 --dist loadgroup`，不剔除任何文件） | **8953 passed / 0 failed / 185 skipped / 2 xfailed**（151.20s） |
| `ruff check` 改动文件 | 无**新增**问题（`engine.py` 的 C901 `run_stream` 是**既有基线**——本批未触及该函数体，`ruff check src --statistics` 仍为 14，未加 noqa、未重构） |
| `check_framework_numbers.py` | [OK] 框架文档（md + HTML）体量数字与代码一致 |
| `sync_architecture_diagram.py` | [OK] 架构图与代码一致（L3 54,340 · 合计 101,455 · 上行违规 0） |
| `batch_gate.cmd` | **ALL GREEN**（13 步全 OK + 覆盖率锚无回归） |

### 9.3 过程中修正的 3 处（都是「先做完才发现」）

1. **`int()` 强制转换**（自伤）：初版 helper 里写了 `int(effective())` / `int(loop.max_iterations)`——
   这给「行为零变化」引入了一条旧代码没有的 TypeError 路径（旧文案是 f-string 直接插值，
   任何值都能格式化）。**去掉 `int()`**，并补用例 `test_non_integer_cap_does_not_raise`
   （`None` / 字符串桩不抛异常、两条路径仍逐字相同）。
2. **验证清单漏了框架文档体量门禁**：`check_framework_numbers.py`（batch_gate 第 9 步）
   把框架文档 md + HTML 的层体量数字与 `src/**/*.py` 实测逐项比对——**它管的是框架文档，
   不是架构图**（`sync_architecture_diagram --write` 管不到）。改了 `src/` 行数它必红。
   → §4 已补第 6b 步；批 0 已按实测值刷新 md 2 处 + HTML 2 处。
3. **行数漂移要刷两次**：docstring 扩写又动了 5 行 → 第二次刷新（54,335→54,340 / 101,450→101,455）。
   ⇒ 经验：**先写完实现与注释，再刷数字**，否则要刷两遍。

### 9.4 给并行会话的覆盖率位移（§5.3 约定的报数）

本批让 **L3 从 54,316 → 54,340 行（+24）· 合计从 101,431 → 101,455 行（+24）**；
`src/` 仍是 **473 文件**——**本批未增删任何 `src/` 文件**（删字段、删方法只影响行数），
故文件数不变；**行数 +24 全部落在 L3（kernel）**。
`batch_gate` 的 `[cov]` 步读的是 `tmp/coverage_run.log`（并行会话 09:03–09:06 那轮产出，
**量的是本批最后两处编辑之前的树**——即去掉 `int()` 之前）——判定为「无回归」
（合计 89.1% vs 锚 89.1%）。**该判定不能当作批 0 最终树的覆盖率结论**，
且**未由本会话重跑 `cov_gate --run`**：该命令会覆盖并行会话 gate 要读的同一路径日志。

### 9.5 过程中出现的失败及其归属（均非本批引入）

| 失败 | 归属 | 证据 |
|---|---|---|
| `test_git_commit_rich_message_format` | **已知 Windows 编码观察项**（自 2026-11-17 起有文档记录） | 本仓规范跑批命令本就带 `PYTHONUTF8=1`（`docs/design/foundation-structure-review-20261117.md:178`）；不加该变量时 Python 按 ACP=936 解码 git 的 UTF-8 输出 → 乱码。仓库已在 `agent-dir-structuring-plan-20261117.md:572` 把它记为「Windows 编码环境的独立观察项」 |
| `test_cancel_hard_timeout_terminates_workers_then_pool_heals` | **一次性瞬态，未复现** | 单跑通过 ✓；R-017 第②步「单文件 `-n 12 --dist loadgroup`」10 passed ✓；后续两版完整全量均绿 |
| `test_loop_tools_orchestration.py` 的 6 例 + lint 门禁 1 例 | **并行会话在制文件的写到一半快照** | 该文件未跟踪（`??`）；其失败栈不含本批改动的任何符号（`effective_max_iterations` / `endings` / `engine_adapters` / `loop.engine` / `progress_approved` / `run_to_completion` / `max_iter` 命中均为 0）；其后已被对方修好，单跑 25 passed、ruff 干净 |

---

### 9.6 批 1 · S9c 执行记录（2026-12-04）

**实际改动**

| 文件 | 改动 |
|---|---|
| `kernel/agent/loop/engine.py` | 删 `SkeletonState`、`SimpleResult` 两个类；`_prepare_state` 在无 prepare 时**快速失败**（`RuntimeError` + 说明文案）；`__all__` 收窄为 `["LoopEngine", "LoopEngineSpec"]`；`dataclasses.field` 随之不再被引用（import 一并收窄）；`__init__` 的 `prepare` 参数说明改写 |
| `tests/test_loop_max_iter_message.py` | 断言 10（无 prepare → 抛错）、断言 11（两个桩类已删、`__all__` 已收窄）→ 该文件累计 **11 个用例** |

**验证结果**

| 项 | 结果 |
|---|---|
| 定向回归（引擎相关 8 个文件：含 `test_decider_crash_isolation.py`） | **105 passed** |
| **完整全量**（`PYTHONUTF8=1 -n 12 --dist loadgroup`，不剔除任何文件） | **8955 passed / 0 failed / 185 skipped / 2 xfailed**（142.66s） |
| `ruff check` 改动文件 | 无**新增**问题（`engine.py` 的 C901 `run_stream` 仍是既有基线，`ruff check src --statistics` = 14，未加 noqa、未重构） |
| `check_framework_numbers.py` / `sync_architecture_diagram.py` | 均 [OK]（数字已按新实测刷新） |
| `batch_gate.cmd` | **ALL GREEN** |

**批 1 的关键更正（本文初稿判断错了）**：初稿把兜底分支判成「活代码、且
`test_decider_crash_isolation.py` 依赖它」，因此计划里写了「先给该测试注入最小
prepare」。**执行前二次核实推翻了它**：该测试只调 `_run_gate_once`（闸位级单测），
**从不驱动引擎循环**，因此永远到不了 `_prepare_state`；而全仓 `run_stream` 的真实
驱动点（`core.py:1211` + 3 处测试）**全部注入 prepare** ⇒ 兜底分支**无任何调用者**。

⇒ **批 1 一个测试都没改**（原计划要改的那处不需要改），删兜底零风险。
这条更正已同步写进 §2 修正 1——**计划里的判断也必须能被执行时的证据推翻**。

**覆盖率位移（累计：批 0 + 批 1）**：L3 **54,316 → 54,332 行（+16）** ·
合计 **101,431 → 101,447 行（+16）**；`src/` 仍 **473 文件**（两批都未增删 `src/` 文件）。
`[cov]` 步读的是并行会话 09:03–09:06 那轮日志（量的是**两批最后编辑之前**的树），
判定「无回归」（合计 89.1% vs 锚 89.1%）——**该判定不等于本批最终树的覆盖率**，
且本会话**未**重跑 `cov_gate --run`（会覆盖并行会话 gate 读的同一路径）。

---

### 9.7 批 2 · S8 执行记录（2026-12-04）

**实际改动**

| 文件 | 改动 |
|---|---|
| `kernel/agent/loop/lifecycle.py` / `loop/telemetry.py` | **整文件删除**（两个薄转发壳，进回收站可恢复） |
| `kernel/agent/loop/core.py` | 基类 6 → 4；两行 mixin import 删除；**11 个方法搬进 `AgentLoop` 本体**（方法体仍是 1 行转发，调用点形态不变）；新增 `from ...loop import endings as _end` |
| `kernel/agent/loop/__init__.py` · `endings.py` · `telemetry/agent_telemetry.py` · `engine_adapters.py` | 文档与注释同步（删掉的模块不再被引用） |
| `tests/test_no_loop_compaction_cycle.py` | 删掉参数化里的 `("compact.loop_compaction", "loop.lifecycle")`（该模块已不存在） |
| `tests/test_loop_max_iter_message.py` | +3 断言（壳模块不可 import · MRO 只剩 4 个 mixin · **11 个方法全在**）→ 累计 **14 个用例** |

**验证结果**

| 项 | 结果 |
|---|---|
| 定向回归（16 个文件：11 个方法调用方 + 引擎 4 个 + import 环检查） | **198 passed** |
| **完整全量**（`PYTHONUTF8=1 -n 12 --dist loadgroup`，不剔除任何文件） | **8957 passed / 0 failed / 185 skipped / 2 xfailed**（145.23s） |
| `ruff check src --statistics` | C901 仍 **14**（既有基线，未新增） |
| `check_dangling_imports.py` | **0 悬空**（删两个模块后无残留引用） |
| `check_framework_numbers.py` / `sync_architecture_diagram.py` | 均 [OK]（文件数与行数都变了，已按实测刷新） |
| `batch_gate.cmd` | **ALL GREEN** |

**批 2 的关键更正（本文初稿判断错了）**：初稿写「11 个测试文件按名字 import mixin，
要改成 import 新落点」——**不成立**：全仓 grep 两个 mixin 名在 `tests/` 下**零命中**；
那 11 个文件只是**调用**实例上的方法（方法搬进本体后照常可用）。
唯一的真实引用是 `test_no_loop_compaction_cycle.py` 的一个参数化组合（import 的是
**模块**本身）→ 删掉那一行即可。⇒ **批 2 只改了 1 个测试文件**（+3 断言在另一个文件）。

**覆盖率位移（累计：批 0 + 批 1 + 批 2）**：L3 **235 → 233 文件 · 54,316 → 54,302 行** ·
合计 **473 → 471 文件 · 101,431 → 101,417 行**。
（**文件数也变了**——这是三批里第一次删 `src/` 文件：两个壳模块。行数 −14 是
「删壳 ~110 行」与「搬方法 +80 行」相抵后的净值。）

---

### 9.8 批 4 · S7 方案 A 执行记录（2026-12-04）

**实际改动**

| 文件 | 改动 |
|---|---|
| `kernel/agent/loop/core.py` | 新增模块级 `_message_sequence_error(messages) -> str \| None`；在 `_get_response` 开头调用；命中时复用 provider 错误路径形状（`LLMConfigError` → `_handle_llm_error` → `on_error` → 返回 None） |
| `tests/test_loop_message_sequence_guard.py` | **新增**（**7 例**：判定规则单测 5 + 接线 2）：判定规则单测 + 接线两层 |
| `tests/test_loop_message_ordering.py` | **既有缺陷修正**：provider mock 的归属轮判定（见下） |

**验证结果**

| 项 | 结果 |
|---|---|
| 定向回归（守卫 + C4 护网 + 引擎 + 不变量 + 工具编排） | **86 passed** |
| **完整全量**（`PYTHONUTF8=1 -n 12 --dist loadgroup`，不剔除任何文件） | **8964 passed / 0 failed / 185 skipped / 2 xfailed**（133.38s） |
| `ruff check src --statistics` | C901 仍 **14**（既有基线） |
| `check_framework_numbers.py` / `sync_architecture_diagram.py` | 均 [OK] |
| `batch_gate.cmd` | **ALL GREEN** |

> **全量是这批唯一能证伪把关卡**：守卫在**每次** provider 请求前跑，合法序列若被误判
> （假阳性）→ 对话直接失败 → 全量红。全量绿 = 没有假阳性。

**新发现的既有缺陷（不是守卫引入的）**：`tests/test_loop_message_ordering.py` 的
`_validate_provider_sequence` 要求 **tool 消息的前一条必须是 assistant**——
这比真实 provider **更严**：并行工具调用（一条 assistant 带 N 个 `tool_calls`
→ N 条 tool 结果）是**合法**序列，但第 2 条 tool 的前驱是 tool 消息 → 旧 mock 误判。
我最初的守卫照抄了它，被自己的用例（`test_valid_sequences_pass` 的「一轮多工具」）
抓出假阳性后才改对（归属轮 = **最近的一条非 tool 前驱**）。
⇒ mock 已改成与真实 provider 一致，生产守卫与 mock 现用同一套规则。

**覆盖率位移（累计：批 0 + 批 1 + 批 2 + 批 4）**：L3 **235 → 233 文件 ·
54,316 → 54,366 行** · 合计 **473 → 471 文件 · 101,431 → 101,481 行**。
（批 4 是净增行的一批：守卫 + 注释 ~64 行。）

### 9.9 批 3（S6 退役 legacy）**未做**的原因（2026-12-04 取证）→ **已于同日执行，见 §9.10**

（本节保留：它记录的是批 3 执行**前**的取证与两次范围收敛，§9.10 是实际执行记录。）

维护者已拍板「**保留回退链**」。执行前取证发现两件事，导致本批**无法在不做大范围
测试改写的前提下落地**：

1. **回退链与「删 legacy 循环体」自相矛盾**：legacy 循环体（283 行）删掉后，
   `AGENTNODES_ENGINE=legacy` 指向的代码就不存在了 → 保留开关只能表现为
   **显式报错**（fail-loud + 迁移提示），而不是「可回退」。保留开关名 ≠ 保留回退能力。
2. **`engine=` 参数在 8 个测试文件里被广泛使用**，其中
   `tests/test_engine_parity.py`（467 行）、`test_loop_message_ordering.py`、
   `test_gateway_timeout_and_strict_history.py`、`test_goal_continuation_e2e.py`
   的**存在意义就是「双引擎 parity 对照」**——legacy 退役后这些对照物消失，
   文件要**退役或整体改写**，不是改一行 import。

⇒ 批 3 是一批**独立的大改**（core.py 删 283 行 + 4 个测试文件退役/改写 +
`legacy_audit` 角色翻转），必须**整批一起改**，否则中间态是红的。
详见 §3.4 的分步方案（已含每步的实测形态与判据）。

---

### 9.10 批 3 · S6 退役 legacy 执行记录（2026-12-04，维护者拍板「保留回退链」）

**实际改动**

| 文件 | 改动 |
|---|---|
| `kernel/agent/loop/core.py` | 删 `_run_loop_core`（**284 行**）；删随之变死的 `_handle_stop` / `_handle_max_iter` 两方法；`arun` 保留 `engine` 形参与两个环境变量读取点，但 **legacy 值改为显式报错**（`_LEGACY_RETIRED_MSG`：请移除 `AGENTNODES_ENGINE=legacy` / `AGENTNODES_SKELETON=0`，或改用 `engine='skeleton'`） |
| `kernel/agent/loop/endings.py` | 删随之变死的 `handle_stop` / `handle_max_iter`（真实调用点只在 legacy 循环体内）；`__all__` 同步收窄 |
| `kernel/agent/telemetry/legacy_audit.py` | **角色翻转**：从「阻塞删除 legacy 的证据」变成「**防止 legacy 复活**的看门狗」——`env_read` 与 `test_legacy` 改为**不阻塞**（回退链保留但只用于显式拒绝），`definition` / `call` 继续阻塞（复活检测）；文案同步 |
| `tests/test_loop_engine_equivalence.py` | 双引擎对照 → **统一引擎绝对行为契约**（5 场景各自断言 answer/success/finished_reason/工具轮数/轮数）——该文件自己的注释早已写明处置方式 |
| `tests/test_engine_parity.py` | 7 处 `("legacy", "skeleton")` → 只跑统一引擎；对偶断言改为**绝对值** |
| `tests/test_loop_message_ordering.py` · `test_goal_continuation_e2e.py` | 同上（只跑统一引擎） |
| `tests/test_gateway_timeout_and_strict_history.py` | 10 处 `@parametrize("engine", ["skeleton", "legacy"])` → 只留 skeleton |
| `tests/test_dual_path_permission.py` | 改跑**统一引擎的同步/异步两个公开入口**（文件名的 "dual_path" 是历史名，docstring 已注明） |
| `tests/test_m3d_image_guard.py` | 删 legacy 参数化分支；**新增**「`engine="legacy"` 显式报错」用例 |
| `tests/test_legacy_audit.py` | 断言翻转：退役后 **0 阻塞项**、退出码 0；`env_read` 仍可见但不阻塞 |
| `tests/test_loop_gap_adjudication.py` 外的 legacy 专项 | `tests/test_legacy_engine_net.py` **整文件退役**（其 docstring 自述生存期：「U6（删 legacy）时随 legacy 一起删」——批 3 即 U6）；`test_no_progress_event_sequence.py` 与 `test_trace_context_fallback.py` 各删 1 个 legacy 对照用例（同为遗产网形态） |
| `tests/test_step_contract.py` | 崩溃回填计数断言 **4 → 2**（legacy 循环体那 2 处回填随它消失——**不是漏填**，是那条路径已不存在） |

**「保留回退链」的诚实实现**：回退链指向的旧循环体已删除 ⇒ 保留的只是**开关面**，
legacy 值**显式报错**（fail-loud + 迁移提示），既不静默失效也不静默映射到统一引擎。
「保留开关名」≠「保留回退能力」——这一点在 §3.4.3 已记录。

**验证结果**

| 项 | 结果 |
|---|---|
| 定向回归（批 3 涉猎的 13 个文件） | **171 passed / 2 xfailed** |
| **完整全量**（`PYTHONUTF8=1 -n 12 --dist loadgroup`，不剔除任何文件） | **8945 passed / 0 failed / 185 skipped / 2 xfailed**（119.44s） |
| `ruff check src tests --statistics` | C901 仍 **14**（既有基线，无新增） |
| `check_dangling_imports.py` | **0 悬空**（删 284 行后无残留引用） |
| `check_framework_numbers.py` / `sync_architecture_diagram.py` | 均 [OK]（数字按新实测刷新） |
| `batch_gate.cmd` | **ALL GREEN** |

**一个观测（非缺陷，但值得记）**：`budget_max_seconds=0.0` **不预判首轮**——首轮模型给出
文本答案即收尾（`finished_reason="stop"`）。原双引擎测试只断言「两引擎一致」，
两者当时都是 stop，故无人发现。已写进 `test_loop_engine_equivalence.py` 的注释。

**覆盖率位移（累计：批 0 + 批 1 + 批 2 + 批 3 + 批 4）**：L3 **235 → 233 文件 ·
54,316 → 54,077 行** · 合计 **473 → 471 文件 · 101,431 → 101,192 行**。
（批 3 是净减行的一批：删 legacy 循环体 284 行 + 两个变死方法 + 两个变死函数。）

### 9.11 批 3 收尾 · 过时文档清理（2026-12-04）

删了 legacy 循环体后，src 里还留着 **29 处** legacy 文本引用。它们分两类：

| 类别 | 处置 | 例子 |
|---|---|---|
| **历史沿革陈述**（"原先在 X" / "旧循环体曾…"） | 保留——仍然准确 | `endings.py` 的「原先在 `loop_lifecycle.py`」 |
| **现状描述**（描述**现在**的行为） | **必须改**——已过时且误导 | `engine.py`「默认路径（legacy）不经过本模块任何一行」→ 引擎已是唯一实现 |

本轮共改 **21 处现状描述**（14 个文件）：引擎不再是「影子引擎」；策略早已被 loop 消费
（L7 已落地）；guardrail 早已有对应点（`scan_user_input` 不再永不执行）；异常不再由
legacy 抛；`loop_lifecycle` / `loop_telemetry` 两个已删壳的引用改为「已于阶段 2 批 2 删除」。

**残余**：只剩 `legacy_audit.py` 里的 4 处（**判据定义本身**——它就是要审计那个符号）
与 3 处明确标注「已退役/历史」的历史陈述。审计器的 `mention` 类不阻塞 ✓。

**体量**：注释清理使行数 +2 → L3 **54,079** · 合计 **101,194**（已按实测刷新 md + HTML + 架构图）。
**最终累计位移（批 0 + 1 + 2 + 3 + 4 + 收尾）**：L3 **235 → 233 文件 · 54,316 → 54,079 行** ·
合计 **473 → 471 文件 · 101,431 → 101,194 行**。

**完整全量**（`PYTHONUTF8=1 -n 12 --dist loadgroup`）：**8945 passed / 0 failed / 185 skipped / 2 xfailed**（122.48s；注释清理不改变用例数，与清理前一致）。

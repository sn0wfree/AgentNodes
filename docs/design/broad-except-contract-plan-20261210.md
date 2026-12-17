# 宽泛 except Exception 显式契约化计划（目标二）

> **性质**：**方案**（不改代码）。基线：HEAD `2efd6978`（本批 CLI 改动后）工作树 AST 实测。
> **范围**：`src/agentnodes` 下 **558** 个 `except Exception` 处理器中的 **176** 处未标注项。
> **目标**：每处能回答三件事 —— 捕什么、为什么捕、捕获后怎么处置。
> **不改逻辑、不减行数**，产出是故障可观测性与「异常作为契约」的一致性。
> **一句话**：不是消灭宽 catch，是让每一处都能被下一个人安全地判断和修改。

---

## 1. 现状实测（替换附件的基线数字）

附件的 176 是基线 `6b384931` 的数字；本会话已落 4 个 commit（`2b4ffbee` / `934e058e` /
`05353d73` / `2efd6978`），重测如下：

| 指标 | 实测 | 口径 |
|---|---:|---|
| `except Exception` 处理器 | **558** | AST；类型名含 `Exception`（含 `except (Exception, X)` 元组） |
| 分布文件 | **163** | |
| 带 `as` 变量 | 267 | |
| 不带 `as` | 291 | 「不想处理异常却还 catch」的主要来源 |
| 带 `noqa` 标注 | **382** | 行内或下一行 |
| **未标注** | **176** | 与附件一致 |
| `except BaseException` | **1** | `kernel/agent/runtime/sync_bridge.py` —— 捕获后立即重抛，**勿动** |
| 广义合计 | 559 | 558 + 1，与 [python-idiom-survey-20261210.md](./python-idiom-survey-20261210.md) §3.3 口径一致 |

### 1.1 形态分布（附件 7 形态，按本仓实测）

| 形态 | 全量 | 未标注 | 说明 |
|---|---:|---:|---|
| 2 log | 273 | 54 | 最大头 |
| 1 pass | 94 | 49 | 逐个判断「宽是否合理」 |
| 5 other | 92 | 35 | 首句非 pass/raise/continue/return/log，**必须人工读** |
| 3 return_default | 83 | 28 | 降级返回默认值，慎 |
| 4 raise_wrap | 15 | 10 | 边界转译，须补 `from` |
| 6 continue/break | 1 | 0 | 批处理跳坏条目 |
| 7 裸重抛 | **16** | — | 块内**任意位置**含裸 `raise`；其中 **7 处先 log**（重复记录候选） |

> **口径警告**：形态 7 必须按**块内任意位置**统计。按首句分类会把它掩盖成 `2_log` ——
> 本轮第一版探针就因此漏掉全部 16 处。

### 1.2 集中度

未标注 176 处里，`interfaces/cli/tui/app.py` **独占 34 处（19%）**；其次
`kernel/session/service.py` 8 · `kernel/session/state/event_store.py` 8 ·
`apps/goal/workflow.py` 7 · `interfaces/cli/llm_streaming.py` 6。

⇒ 单文件就能消掉近两成，**这是排期里性价比最高的一刀**。

### 1.3 ruff BLE001 实测

`ruff check src --select BLE001` 命中 **132** 处，与 AST 未标注 176 差 **44**：
ruff 不报「捕获后立即重抛」的写法。⇒ **132 与 176 是两个口径，工作量按 176 估。**

### 1.4 raise 缺 from：7 处，全部集中在两个文件

| 文件 | 行号 |
|---|---|
| `interfaces/api/routers/goal.py` | 88 · 129 · 167 · 209 · 255 |
| `interfaces/api/routers/workflow.py` | 129 · 467 |

---

## 2. 附件假设需修正的三处

### 2.1 手法 4（BaseException 信号对齐）已完成 —— 勿重复

`05353d73` 已把 `GraphInterrupt` / `RunCancelled` / `PauseTimeout` 改为继承 `BaseException`，
并由 `tests/test_exception_hierarchy_contract.py`（10 用例）锁死「信号 `issubclass BaseException`
且**不是** `Exception`」+「运行时验证 `except Exception` 抓不到信号」。
实测：全仓**零处**宽 catch 覆盖控制流信号。⇒ 这一条**只剩验收，不剩工作**。

### 2.2 `select = ["BLE"]` 现在打开会红

`pyproject.toml` 当前是 `select = ["F", "E", "W", "I", "C90"]`、`ignore = ["E501", "E741", "E402"]`,
**没有 BLE**。直接加进去会一次冒出 132 处 BLE001，`batch_gate.cmd` 第 19 步（ruff lint）立刻红。

⇒ **排在未标注清零之后**；或先把 132 处全部补成「`noqa: BLE001` + 可判定理由」再打开。

### 2.3 形态 7 不是「多数可删」

附件写「宽 catch + 记日志 + 原样重抛，几乎总是重复记录」。实测 **16 处裸 raise**：

- **7 处**先 log 再抛（重复记录候选）—— 判据是「同一条错误链只在一个边界记日志」；
- **9 处**块内裸 raise 且无 log —— **不能一律删**：纯 `except Exception: raise`（块内只有 raise）是
  no-op 可删，但块内若有前置语句（状态复位 / 清理 / 计数）则必须保留。

---

## 3. 门禁设计（含红线约束）

| 层 | 做法 | 前置条件 |
|---|---|---|
| 一 · ruff `BLE` | `select` 加 `BLE`，存量全部 `noqa: BLE001` + 理由 | **未标注清零后**（否则 132 处一次红） |
| 二 · `scripts/arch/check_broad_except.py` | AST 遍历 + baseline **只减不增**（参考 `check_doc_code_refs.py` / `check_complexity_baseline.py`） | 锚值 = 当前实测；每批手工下调 |
| 三 · review 清单 | PR 模板加一行「新增 `except Exception` 必须回答为什么不能收窄」 | 流程改动，需拍板 |

**红线**：`tests/test_guardrail_anchors.py::test_no_looser_complexity_anchor_is_wired_into_gates`
——「更宽松的基线锚不得接线进门禁」。

- broad-except baseline（锚 = 176）比现行**零约束**更严格 ⇒ 本身不触红线；
- **但若将来 ruff 打开了 BLE（要求 0），baseline 就变成更宽松的第二道门** ⇒ 接线前必须确认
  锚值口径与 ruff `select` 状态不冲突；
- 前车之鉴：`check_complexity_baseline.py` 的锚是 14，而 pytest 守卫要求 0 —— 那份文件**至今未接线**，
  正是这条红线测试在防的坑。新门禁不要重复它。

---

## 4. 排期（按实测重排，附件顺序需调整）

附件建议「先做形态 4 和形态 7」。实测两者都很小（7 处 / 16 处），而真正的量在 log 与 pass。

| 序 | 内容 | 量 | 为什么这个顺序 |
|---:|---|---:|---|
| 0 | 产出 **176 行分类表**（文件:行号 → 形态 → 建议修法 → **动机待人工填**） | 176 | 半自动；动机列必须人工，不能自动生成 |
| 1 | 补 `from`（§1.4 两个文件） | 7 | 机械、零行为变化、一次改完 |
| 2 | `interfaces/cli/tui/app.py` 未标注 | 34 | 单文件消 19%，性价比最高 |
| 3 | log+raise 重复记录 | 7 | 判据明确：同一错误链只在一处边界记日志 |
| 4 | 形态 2 log 补 `exc_info` / 级别 / 动机 | 54 | 影响可观测性，收益高 |
| 5 | 形态 1 pass / 3 return_default / 5 other | 112 | 逐个判断，**不批量改** |
| 6 | 建门禁，baseline = 剩余未处理项，只减不增 | — | 锁死回潮 |

**跨模块顺序**：`kernel/`（信号与引擎边界，风险最高收益最大）→ `interfaces/`（边界转译）→
`apps/`（业务降级）。但第 2 步的集中度建议插队先做。

**单处 SOP**（沿用附件）：选中一处 → 读 try 块调了什么 → 查形态定修法 → 只改这一处 → 跑该模块测试 →
一次一处一个 commit，可单独 revert。**不要一个 PR 改 50 处**。

---

## 5. 验收指标（基线值）

| 指标 | 现状 | 目标 |
|---|---:|---|
| 宽 `except Exception` 总数 | 558 | 只减不增（门禁锁死） |
| 未标注动机 | 176 | 逐模块推进，先 `kernel/` 与 `interfaces/` |
| `raise` 缺 `from` | 7 | 0 |
| `except BaseException` | 1 | **保持 1**（勿动） |
| log + raise 重复记录 | 7 | 同一错误链边界处各一次 |
| 控制流信号被宽 catch 覆盖 | **0** | 保持 0（已由 `05353d73` + 契约测试锁死） |

验收**不是**「pytest 全绿」（它本来就绿），而是：门禁 `--strict` 通过 + 抽查 10 处人工确认理由合格。

---

## 6. 不做什么

| 反模式 | 为什么 |
|---|---|
| 全自动改成具体异常 | 大量地方本就该宽，自动改会引入真 bug |
| 自动补理由注释 | 理由必须是「能用于判断改动的契约」，自动生成会失真 |
| 一次性全仓改 176 处 | diff 巨大、无法逐处证明行为等价、review 失效 |
| `except Exception` 一律改 `BaseException` | 方向反了；只有控制流信号才该挂 `BaseException` |
| 只加 `noqa` 不写理由 | 等于把「没理由」变成「假装有理由」，更糟 |
| 追求 176 → 0 | 有些宽 catch 是正确设计；目标是「每处可解释」 |
| 动 `kernel/agent/runtime/sync_bridge.py` 的 `except BaseException` | 捕获后立即重抛，是 sync↔async 桥的既有契约 |

---

## 7. 独立立项：27 个本地异常类不在家族根

这不是 176 处宽 catch 的一部分，是**另一批**。实测 `src/agentnodes` 下 27 个异常类继承内置类型
（`ValueError` / `RuntimeError` / `KeyError`）而非 `StrategyResearchError`，例如：

- `CapabilityNotFound` / `LocusNotFound`（`KeyError`）—— 靠字典语义被消费方捕获；
- `ASTValidationError` / `PathValidationError` / `WorkflowDefinitionError`（`ValueError`）—— 参数校验语义；
- `NodeDispatchError` / `AttemptTimeoutError`（`RuntimeError`）—— 由引擎按具体类型捕获。

**多数是有意挂内置类型，不该一律并入家族根**（并入会改变 `except ValueError` 一类既有捕获面）。
⇒ 单独立项逐个判断，不在本计划范围内。

---

## 8. 执行状态（2026-12-12 回填）

| 批次 | 内容 | 处数 | 全仓未标注 |
|---|---|---:|---:|
| 基线 | HEAD `2efd6978` AST 实测 | — | 176 |
| 1 | `interfaces/cli/tui/app.py` | 34 | 142 |
| 2 | `kernel/session/service.py` 8 · `kernel/session/state/event_store.py` 8 · `apps/goal/workflow.py` 7 | 23 | 119 |
| 3 | `interfaces/cli/llm_streaming.py` 6 · `apps/goal_tools.py` 5 · `interfaces/api/routers/goal.py` 5 · `kernel/session/state/memory_manager.py` 5 · `interfaces/api/routers/chat.py` 4 · `kernel/agent/builtin_tools/__init__.py` 4 | 29 | 90 |
| 4 | 其余 57 个文件（每文件 1–3 处） | 90 | **0** |

第 1 步（§1.4 的 7 处 `raise` 补 `from`：`routers/goal.py` 5 处 + `routers/workflow.py` 2 处）已落地，与批次 1–4 同处未提交工作树；176 处未标注已清零。

### 8.1 验证结果

- `ruff check src/agentnodes`（项目配置 `select = ["F","E","W","I","C90"]`）：All checks passed
- `ruff check --select BLE001 src/agentnodes`：0 处（批次 4 前为 62 处）
- AST 探针「未标注」：0 处 / 0 文件
- `git diff --numstat`：每个文件等量增删 —— 纯行内追加，净行数不变
- 全量 pytest：10103 passed / 185 skipped / 13 xfailed / 0 failed

### 8.2 口径：AST 未标注 176 ≠ ruff BLE001 命中

批次 4 的 90 处里，ruff 判 BLE001 的只有 **62** 处（`noqa` 起抑制作用）；另 **28** 处 ruff 本就不报：

- **14 处**捕获后重抛（清理 / 回滚 / 恢复备份后 `raise`）；
- **13 处**已记录异常（`logger.exception` 或 `logger.error|warning(..., exc_info=True)`）后降级或返回；
- **1 处** `kernel/memory/fts5.py:118` —— `logger.warning("FTS5 search failed: %s", e)` 把异常对象作为参数传入；实测 ruff 既不报 BLE001，也不把该行 `noqa` 判为未使用。

`ruff check --select BLE001,RUF100 src/agentnodes` 实测：这 28 处里 **27 处**被判「未使用 noqa」，只有 `fts5.py:118` 不在其中。
全仓同口径命中 **217** 条 RUF100，其中 **142** 条是「未使用 BLE001 noqa」、75 条是 non-enabled 规则
—— 即本仓早已存在 142 处同类「文档性 noqa」，本批 27 处与既有状态同构，不是新引入的债。

⇒ 这 28 处的 `noqa: BLE001` 作用是「把契约写下来」，不是抑制告警。若将来按 §3 打开 `BLE` 并同时开 `RUF100`，
这 27 处会被判未使用 —— 接线前需决定是排除它们，还是换一种承载方式（只在处理体注释里写理由、不加 noqa）。

### 8.3 未做 / 仍待拍板

- 分类表判「可收窄」的 **26 处未动** —— 收窄会改变异常集合（= 改逻辑），不在本批范围。
- §3 的三层门禁**未接线**：baseline 锚值与 ruff `select` 状态的冲突需先拍板（§3 红线）。
- `broad-except-classification-20261210.md` 的 176 行是基线快照，其中 86 行已被标注覆盖；按该文档自身约定（§2.1「不回改基线快照」）未回改。
- 目标二全部改动**未提交**，提交与否由维护者决定。

---

## 9. 二次评估（2026-12-13）

### 9.1 完整性

| 指标 | 实测 | 口径 |
|---|---:|---|
| 宽 `except Exception` 处理器 | **562** | AST；比基线 558 多 4 处，来自后续并行提交（同样带 `noqa`） |
| 带 `noqa` | **562** | 行内或下一行 |
| 未标注 | **0** | |

⇒ 「未标注清零」成立。但 **「有 noqa」≠「有理由」**：按理由长度分档实测
**空（裸 `# noqa: BLE001`）213 处** / <14 字 106 处 / 14–39 字 160 处 / ≥40 字 83 处。
「每处能回答三件事」只在被批次 1–4 覆盖的 176 处成立，存量约 319 处仍是裸标或极短标注。

### 9.2 本批质量问题（已修，未提交）

- **26 处「同上 / 同 goal_start」不自洽** —— 单看一行读不出契约。已全部改写为独立句子（16 文件 27 行，`git diff --numstat` 全部等量替换）。
- **1 处断言错误**：`memory_manager.py` 的 `list_recent_sessions` 原写「调用方是展示入口」，但其 docstring 明写「生产零调用（C5 退役候选）」⇒ 已改为「生产零调用，失败无副作用」。
- 另核对成立、保留：`tui/app.py` 的「调用方没有兜底路径」（`session.py::_write_transcript` 确实无 try）、`workflow.py` 的「调用方拿 goal_id」（`return self._goal_id`）、`get_stale` 的「调用方容忍无数据」（docstring「永不抛错」）。
- 审计脚本自动标记 117 条，其中多数是启发式误报（如「log 后 return」被判成「不返回却说返回」）—— 评估结论以人工核对为准。

### 9.3 修复后验证

`ruff check src/agentnodes` All checks passed；未标注 0；「同上」残留 0；
全量 pytest **10295 passed / 185 skipped / 13 xfailed / 0 failed**（用例数较批次 4 时的 10103 增长，来自并行合流提交；本批只改注释，`numstat` 等量替换）。

### 9.4 这笔投入的边界

- **买到**：176 处宽 catch 有了可读契约；顺带发现并修掉 2 个真缺陷（`chat_events` 内层异常被丢弃、`list_recent_sessions` 的错误断言）。
- **没买到强制性**：`pyproject.toml` 的 `select` 仍不含 `BLE`，新写的 `except Exception` 不会红 ⇒ 注释会随时间漂移。
- **仍开着的口子**：分类表判「可收窄」的 26 处未动；213 处裸 `noqa` 无理由；RUF100 口径下本批 27 处 `noqa` 属「未使用」（仓库存量同类 142 条）。

### 9.5 下一步的三个选项（需拍板，互斥）

| 选项 | 动作 | 代价 |
|---|---|---|
| A | 打开 ruff `BLE`（存量已全带 noqa，不会一次爆红）+ 分批给 213 处裸标补理由 | 量大，但从此有强制力 |
| B | 先做 26 处收窄 | 行为变更，需逐处评估 + 回归网 |
| C | 先接线 baseline 门禁（只减不增） | 锁住回潮，但不补理由 |

---

## 10. 决策与执行：选 A，BLE 已启用（2026-12-13）

- `pyproject.toml`：`select = ["F", "E", "W", "I", "C90", "BLE"]`（新增 `BLE`）。
- 首次按门禁同口径 `ruff check src scripts/arch` 跑：**只红 1 处** —— `scripts/arch/check_tool_refs.py:171`
  （`env_gated_tools()` 探测 `check_available()` 时捕获任意异常）。已补 `noqa: BLE001` + 理由，复跑 `All checks passed!`。
- `kernel/agent/runtime/sync_bridge.py:61` 的 `except BaseException` 原本就带 `noqa: BLE001 — re-raised below`，不在红里，未动。
- `scripts/arch/check_complexity_baseline.py` 显式 `--select C901`，不受新增 BLE 影响（实跑 `[OK] C901: 0 (baseline 14)`）。
- 口径提醒：ruff 的门禁范围是 `src` + `scripts/arch`，`tests/` 不在内 ⇒ BLE 只约束生产代码。

### 10.1 BLE 打开后仍看不见的量：裸 `noqa` 无理由

ruff 只报「没有 `noqa`」的宽捕获；**裸 `# noqa: BLE001`（一点理由都没有）在 BLE 下是静默通过的**。
实测 213 处裸标、102 处极短理由（<14 字），按二级目录：

| 目录 | 裸 noqa |
|---|---:|
| kernel/agent | 57 |
| interfaces/cli | 49 |
| interfaces（顶层） | 22 |
| kernel 其余（workflow 7 / evolution 5 / gateway 5 / permission 5 / swarm 4 / session 3 / runtimes 2 / memory 1 / skills 1） | 33 |
| apps（evolution 8 / goal 7 / chat 6 / scheduled_research 4 / 顶层 2） | 27 |
| foundation（storage 6 / llm 4 / utils 3 / web 2） | 15 |
| interfaces 其余（api 5 / mcp 2） | 7 |
| evals | 3 |
| **合计** | **213** |

另有 **102 处极短理由（<14 字）**，大头在 kernel/agent 27、kernel/gateway 11、kernel/evolution 9、interfaces 顶层 9、interfaces/api 8；建议随同文件批次顺带扩写，不单开一批。

### 10.2 建议批次（每批约 30–55 处，待拍板）

| 批 | 范围 | 裸 noqa |
|---|---|---:|
| 1 | `kernel/agent/**` | 57 |
| 2 | `kernel/` 其余（workflow / evolution / gateway / permission / swarm / session / runtimes / memory / skills） | 33 |
| 3 | `interfaces/cli/**` | 49 |
| 4 | `interfaces/` 其余（api / mcp / 顶层 wiring） | 29 |
| 5 | `apps/**` + `foundation/**` + `evals/**` | 45 |

极短理由的 102 处建议随同文件批次顺带扩写，不单开一批。

### 10.3 还缺的一半：理由门禁

BLE 只保证「必须有 `noqa`」；「`noqa` 必须带理由」没有机器约束 —— 新写一个裸 `# noqa: BLE001` 不会红。
建议加 `scripts/arch/check_broad_except.py`（AST：`noqa: BLE001` 同行理由长度 ≥ 阈值，baseline 只减不增，锚取当前 213），
与 BLE 配对使用。红线测试 `test_no_looser_complexity_anchor_is_wired_into_gates` 要求锚不得比现状更宽松 ——
「213 只减不增」比「零约束」严格，故不触红线；接线前仍需确认它不与 ruff 的 `select` 状态冲突（BLE 已开，两者互补）。

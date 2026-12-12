# 全局梳理与重规划（2026-12-05）

> 性质：**全局状态梳理 + 测试侧重排规划**。本文件由测试侧会话产写，与并行会话的两份规划（`agent-next-round-plan-20261204.md` 三轮路线、`test-suite-analysis-20261204.md` 测试套件分析）对齐，避免重复施工。
> 采样口径：当前工作树（并行会话阶段 4 记忆三标签 + S1-2 载荷包装器 + docs 治理在途），全量 `cov_gate --run` 一次 + 目录分类探针。

## 1. 一句话结论

项目现在有**三份互补的规划**在并行推进，本会话的测试侧工作已从「补覆盖率」转入「** Phase 4 / S1-2 落地后的回归保护 + 门禁收紧**」；当前唯一需要协调的两个硬信号是：**① 并行会话新加的两个 m3c 已知缺陷钉子没标 xfail 导致全量偶红；② 阶段 4 批 C（召回过滤链）与 shell 绕过测试集是下一个可立即动手的测试侧缺口**。

## 2. 当前规模与测试面

| 项 | 值 | 来源 |
|---|---:|---|
| 测试文件 | ~620 | `test_census`（第三轮 617 → 并行会话新增若干） |
| 用例 | **9,199 passed**（185 skipped / 2 xfailed） | 最新全量（2:24） |
| 源码有效行 | 与并行会话的 `codebase_stats` 口径一致 | 不做第二口径 |
| 层体量 | 并行会话 D1 删除后口径（471 文件 / 101,096 行 HEAD） | 见 `agent-next-round-plan` §5.1 第 0 步 |

## 3. 覆盖率四档（最新全量，非快照）

| 档位 | 第三轮快照 | 现在 | 变化 |
|---|---|---|---|
| A 平台内核 | 92.9% | **93.0%** | 持平 |
| B 研究域 | 87.2% | **87.2%** | 未动（P2 待做） |
| C 能力层 | 92.5% | **92.8%** ↑ | 并行会话阶段 4 记忆改动 + 我的两批 |
| H 兜底 | 85.4% | **86.0%** ↑ | **chat.py -301 行删除已落地**（D1），锚摩擦消失 |
| 合计 | 88.9% | **89.3%** ↑ | 未覆盖 4215 → 4109 行 |

**方向性锚已过时**：当前锚 A 92.9 / B 87.2 / C 92.4 / H 85.4 / total 88.9，全部低于实测——应在下一个稳定检查点 `--update-baseline` 抬回（棘轮恢复）。这证明上一轮的「带归因校准 + 落地后抬回」处置是对的。

## 4. 当前失败的正确归因（不是我的回归）

`tests/test_m3c_restore.py::TestLegacyBackupRetentionDefects`（两个用例）红：

- `test_confirm_failure_does_not_leave_orphan_snapshot`：`confirm_version` 失败后版本已从 index 移除但 .bak/.meta 仍落盘 → 孤儿；
- `test_legacy_encoded_names_do_not_collide`：`a%2Fb.txt` 与 `a/b.txt` 的 legacy 备份名冲突。

两个用例由并行会话 `55583cbb` 新增，**docstring 明写是「已知缺陷钉子」但没加 `xfail(strict=True)`**——即「目标状态的断言」被当成当前状态断言跑。修法只有两种：① 实现真修（涉及 edit_backups 语义，另立批）；② 按 R-010 补 `xfail(strict=True, raises=AssertionError)`，修实现后 XPASS 变红强制摘标。归并行会话，本会话不碰（工作区无该文件改动，但归属清晰）。

## 5. 三份规划的关系（避免重复施工）

| 规划 | 侧重 | 已完成 | 待做（与我相关） |
|---|---|---|---|
| `agent-next-round-plan-20261204.md`（并行会话） | 架构/删除/阶段 4 | D1 -301 行、D2、G2+G3、阶段 3 裁决、S1-2 载荷包装器、阶段 4 批 A/B | **批 C 召回过滤链**（§9.3，依赖 A+B） |
| `test-suite-analysis-20261204.md`（并行会话） | 测试套件性能 | 分片基线重建、慢因四类、xdist 共享 sqlite 修复 | 分片均衡增量 |
| 我的 `test-coverage-audit-and-plan-20261203.md`（三轮快照） | 覆盖率/高风险模块 | 三轮补测 15 个模块出危险区、P0-A/P1×4 落地 | P1-5 injector（**仍未做**）、P2 goal DB、P3 装配层 |

**交叉点**（只做一次）：并行会话审计 P1-1（C901 门禁缺口）与我的 P0-B（分支覆盖）→ 合并成一个「门禁收紧」批次；shell 提权绕过测试集是并行会话规划第 6 步 + 我上一轮排序第 2 顺位 → **谁先做谁做，另一个不重复**。

## 6. 测试侧重排（下一轮）

```
顺位 1  方向性锚抬回（稳定检查点：当前 D1 已落地、H 档回升）
        动作：cov_gate --update-baseline → 棘轮恢复；随后 batch_gate 验证

顺位 2  阶段 4 批 C：召回过滤链测试（依赖并行会话批 A/B 已落地）
        验证点：scope/时效/否定三标签进入召回后，过滤链对三类信号的
        语义一致；先补失败断言集（R-010 xfail 钉目标），再随实现转绿

顺位 3  shell 提权 5 类绕过测试集（并行会话规划第 6 步）
        验证点：sudo 双空格 / env sudo / bash -c sudo / $() 变形 /
        python -c rmtree —— 每类「注入即红」（R-019），与已有 13 例同族

顺位 4  m3c 两个已知缺陷钉子归位（协调并行会话）
        实现真修 or xfail(strict=True)——二选一，消除全量偶红

顺位 5  P1-5 injector（阶段 2 S4 收编 ContextHub 落地后）
顺位 6  P2 goal 域（DB 夹具）→ P3 装配层/CLI/回填

合并项  C901 门禁（他们的 P1-1）+ 分支覆盖独立锚（我的 P0-B）→ 一批
```

## 7. 诚实边界

- 本次梳理采于**并行会话在途窗口**（阶段 4 批 C 尚未落地、记忆模块在改），四档数值是 2:24 一次全量的实测，不保证下一个提交后不变；
- 两个 m3c 失败**不是本会话引入**，归因到 `55583cbb`，修法建议仅为协调信息；
- 「顺位 2/3」谁先做由维护者裁决——若并行会话已开工 shell 绕过集，本会话直接跳到顺位 5；
- 本文件只梳理和排序，**未修改任何源码测试**。

## 8. 实际执行顺序调整（2026-12-05 回填）

用户确认「按顺序做、可用 subagent 并行不干扰」，实际执行相对 §6 排序有一处调整：

| 顺位 | 计划 | 实际 | 原因 |
|---|---|---|---|
| 1 | 锚抬回 | ✅ 已做（`be5bd34b`） | — |
| 4 | m3c 钉子归位 | 第二做（`be5bd34b`） | **不先清掉这 2 条红，后面每一批的全量验证都会被门禁拦下**——它是所有后续验证的前提，与优先级无关 |
| 3 | shell 绕过集 | 与 4 同批（`be5bd34b`） | 与顺位 2 文件互不重叠，交给 subagent 并行写；我独立复核（ruff + 单跑 + 实证探针）后提交 |
| 2 | 批 C 召回过滤链 | subagent 进行中 | 与 3 文件不重叠，并行写；它的实现依赖 `persistent.py`（用户有在途改动），所以 subagent 只写测试、不碰 src |

**重要发现**：shell 5 类绕过的任务背景**已过时**——并行会话 S1-2「提权词位扫描」层（`evaluator.py::_scan_privilege_word` / `_COMMAND_WRAPPERS`，:541/:633）已落地，5 类里 4 类（`sudo  ` 双空格 / `env sudo` / `bash -c sudo` / `$(printf sudo)`）独立探针复核**已被拦**（deny+hard）；只剩 `python -c "shutil.rmtree"` 一类仍放行。按 R-010 只有后一类保留 strict xfail（含 run_bg 镜像 2 条），前 4 类转成正常断言的回归网。

**提交纪律修正**：`aaea2eff` 的初版误把并行会话已 stage 的 docs 治理文件（删除/重命名/新增 check_doc_links.py）一并带进我的提交，已 `git reset --soft HEAD~1` 撤销并重新只 add 我自己的文件（新提交 `aaea2eff` 只含 1 个文档）。后续每批提交都逐路径确认暂存区。


## 9. 执行收官（2026-12-05）

| 顺位 | 内容 | 提交 | 结果 |
|---|---|---|---|
| 1 | 方向性锚抬回（棘轮恢复） | `be5bd34b` | A 92.9 / B 87.2 / C 92.7 / H 86.0 / total 89.3 |
| 4 | m3c 两条已知缺陷钉子补 strict xfail | `be5bd34b` | 37 passed + 2 xfailed，全量偶红消除 |
| 3 | shell 提权绕过测试集 14 例（subagent） | `be5bd34b` | 4 类已修复转正常断言，`python -c rmtree` 一类保留 xfail |
| 2 | 阶段 4 批 C 召回过滤链 13 例（subagent） | `746905fb` | 6 passed（R-009 前提）+ 7 xfailed（R-010 目标），无 XPASS |

**最终验证**：全量 `cov_gate --run` → **9217 passed / 0 failed**（185 skipped / 13 xfailed，2:39）；四档 A 93.0 / B 87.2 / C 92.8 / H 86.0 / 合计 89.3%，**全部 ≥ 锚、无回归**；`scripts\batch_gate.cmd` **ALL GREEN**（含新增的 doc links 门禁）。

**两处 model 之外的发现**（已写进各自提交信息）：

1. shell 5 类绕过的任务背景**已过时**——并行会话 S1-2 提权词位扫描（`evaluator.py::_scan_privilege_word` / `_COMMAND_WRAPPERS`）已落地，4 类已被拦；我用独立探针（非 subagent 自报）复核 5 类真实判定后才提交。
2. 批 C 的目标 API 仍是空白（`find_relevant` / `_find_keyword` 无 scope/expires/negation 参数）——subagent 用 `inspect.signature` 探测，未实现时退回无过滤路径，使 xfail 因 `AssertionError` 而非 `TypeError` 红（符合 R-010），我复核了该逻辑。

**顺位 5/6 追加落地**（用户说「继续」，其他 agent 已停，目标文件稳定，不再需要等 S4）：

| 顺位 | 内容 | 提交 | 结果 |
|---|---|---|---|
| 5 | injector 生命周期契约 23 例（subagent） | `f62e1c86` | 21 passed + 2 strict xfail（S4 目标：默认链收敛 context_hub / pre_run 不直接调外部能力） |
| 6 | goal store/workflow 契约 44 例（subagent） | `807e2763` | 44 passed，B 研究域 **87.2% → 88.6%**（+1.4） |

**最终验证（顺位 5/6 后）**：全量 **9282 passed / 0 failed**（185 skipped / 15 xfailed，2:13）；四档 A 93.0 / B **88.6** / C 92.8 / H 86.0 / 合计 **89.4%**（未覆盖 4109 → 4075 行），全部 ≥ 锚、无回归；`batch_gate.cmd` **ALL GREEN**。方向性锚再次抬回（A 93.0 / B 88.5 / C 92.7 / H 86.0 / total 89.4，floor）。

**仍未做**：合并项「门禁收紧」（他们的 C901 + 我的分支覆盖独立锚）——需要动 batch_gate.cmd，属独立批；P3 装配层/CLI 命令族/事件回填（H 档剩余缺口）；S4 真修（当前以 strict xfail 钉目标态）。


## 10. 第五轮快照（2026-12-12）

> 采样于并行会话 broad-except 契约改造窗口（70+ src 文件在途）。全量 **10103 passed / 0 failed**（185 skipped / 13 xfailed，2:52）——并行在途改动未破坏任何测试。

### 10.1 五天进展（并行会话约 20+ 提交）

- **三层参数体系**：配置 class 化批次 4/5 落地（`PathsConfig` 10 个模块级函数、`EnvConfig` 28 个）；
- **代码质量收敛**：异常层级收口（ConfigError 去重复、6 真错误并入家族、3 控制流信号改走 BaseException）、DSML 过滤抽模板方法基类、复用收敛（锁映射与 llm.json 读取各留一份）、减行数余量测算——**结论「本维度已耗尽（余量 0.39%）」**；
- **门禁增强（合并项「门禁收紧」他们做了一半）**：体量数字门禁加 `--strict` 开关（默认 warn / 提交前 strict）、框架 HTML 跨层边数纳入门禁、簇内计数门禁加 `--write` 回写、收集锚点判定抽独立脚本（batch_gate 与 CI 共用）、`cov_gate --run` 补 PYTHONPATH；
- 其他：eval 交叉覆盖、M3 行为轴旧键退役（llm.json 4 项读到即告警）、接口端点阻塞 sqlite 移工作线程、`gene compaction-status` 只读命令（S5）。

### 10.2 规模与覆盖率

| 项 | 上轮（12-07） | 现在 |
|---|---|---|
| 测试文件 | 641 | **666**（+25） |
| 测试行数 | 152,078 | **159,970**（+7,892） |
| 用例 | 9,635 | **10,103 passed**（+468，新高） |
| A 平台内核 | 93.1% | **93.2%** |
| B 研究域 | 88.6% | **88.6%** |
| C 能力层 | 92.8% | **92.7%**（源码 +95 语句，持平） |
| H 兜底 | 86.7% | **87.0%**（新高） |
| 合计 | 89.6% | **89.7%**（新高，源码语句 39907→40519） |

上轮 2 条架构数字红**已被并行会话自行修复**（体量门禁按实测回写 `d3baf1c4`/`9934e856`，未待我同步）。

### 10.3 里程碑与固化效果

- **零覆盖模块清零**：唯一零覆盖的 `kernel/evolution/holdout_replay.py`（29 语句）已有测试；
- **两轮补测固化**：goal `store.py` 75.9% → **80.9%**（我的 44 例契约测试）、`chat.py` 与 `cli/commands/rsi.py` 退出低覆盖清单；
- **xfail 15 → 13**：并行会话 2 条对应真修落地后摘标——R-010 的预期工作方式；我加的 11 条全部在岗、无 XPASS。

### 10.4 剩余缺口与下一步

**B 档距 90% 仅差 1.4%**：剩余缺口 `workflow_config` 22 行 / `workflow.py` 78 行 / `store.py` 94 行 / `workflow_hook` 31 行 ≈ 225 行——补齐即 B 档达标（最后一个未达标档位之外的第一个）。

剩余低覆盖：C 档 `web_tools` 67.2% / `capability` 73.3% / `telemetry` 78.2% / `workspace_tools` 78.9%；H 档交互层 `rsi_host` 40%（新面孔）/ `resume_dialog` 38.5% / `interactive main` 53.1% / `transcript` 58.1%。

**下一步排序**：

```
1. B 档冲刺：goal 剩余 ~225 行（workflow_config/checkpoint/workflow_hook/store 尾部）
   → B 档达标后四档只剩 H
2. P0-B 分支覆盖独立锚（合并项剩下的一半——他们已做 C901 + 体量 strict）
3. P3 交互层（rsi_host/resume_dialog/transcript/interactive main——等 broad-except
   改造落地后评估，避免钉移动靶）
4. H 档收尾（缺口 2553 行分散在交互层与装配层）
```

诚实边界：本快照采于 broad-except 改造窗口（70+ 文件在途）；门禁收紧合并项他们已做 C901 + 体量 strict 部分，我的分支覆盖独立锚仍未做；本轮只梳理未改测试代码。

## 11. B 档冲刺收官（2026-12-12 续）

**B 研究域 88.6% → 91.6%，跨过 90% 门禁**（miss 266 → 195）。新增 `tests/test_goal_tail_defensive_paths.py`（35 例，`d27dd950`）：workflow_config 12 / workflow_hook 5 / checkpoint_store 7 / store 11，四模块的未覆盖**防御分支**全命中（_validate_config 六类 raise、坏 YAML 跳过、.bak 原子写失败恢复、RunStore 失败吞没、审计四分支、hypothesis 联动 best-effort 三态等）。

**重大口径发现（subagent 之外的独立确认）**：锚文件 note 显示**分支覆盖已开启**（`.coveragerc` 的 `branch=True` 生效，coverage 报告含 branch/brpart 列）——这正是合并项「门禁收紧」的 P0-B（分支覆盖独立锚），并行会话已落地。B 档 91.6% 是**分支覆盖口径**下的达标，含金量高于行覆盖。至此合并项「门禁收紧」的三部分（他们的 C901 / 体量 strict、他们的分支覆盖+独立锚）全部完成。

**最终验证**：全量 **10138 passed / 0 failed**（185 skipped / 13 xfailed，2:46）；四档 **A 93.2 ✅ / B 91.6 ✅ / C 92.7 ✅ / H 86.9**（分支口径）/ 合计 **89.9%**，三档达标、只剩 H；`batch_gate.cmd` **ALL GREEN**。锚已重算（floor，分支口径）：A 93.2 / B 91.6 / C 92.7 / H 86.9 / total 89.9。

**goal 尾部测试的关键发现**（测试按真实契约钉住，未改 src）：store.py 三处 reload `RuntimeError`（:854/:931/:1027）位于 `write_transaction` 块**外**——异常抛出前写入已持久化，是「提交后」防御而非「回滚」语义；首版测试误假设回滚，被实际行为证伪后按真实契约钉住，docstring 注明行号语义。

**下一步**：H 档是唯一未达标档位（分支口径 86.9%，缺口 2591 行分散在交互层与装配层）；P3 交互层补测建议等 broad-except 契约改造落地后评估。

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

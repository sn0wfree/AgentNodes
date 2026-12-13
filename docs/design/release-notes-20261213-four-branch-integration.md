# 发布说明草稿 · 四分支合流（2026-12-13）

> **状态**：**内容已并入 `CHANGELOG.md`**（见「Added（2026-12-13 · 四分支合流）」段），此处保留作详细存档。
> **合流分支**：`integration/20261213-four-branch-merge`
> **基线**：`refactor/session-lifecycle-kernel` @ `8779b9ef`（「docs: 入库 code-logic-architecture-review 设计文档并更新索引」）
> **基线关系**：集成分支**直接以主分支 tip 为起点**（`git merge-base 8779b9ef integration/20261213-four-branch-merge` = `8779b9ef` 本身；`git merge-base --is-ancestor` 退出码 0）。
> 因此集成分支**领先基线、落后 0**，`git merge --ff-only` 在拓扑上可用。
> **本批合入**：4 条分支的 **28 个原始提交** + 8 个合流 merge commit + 合流后新增提交（文档 + 竞态修复）
> ⇒ 领先基线的提交数随合流后文档提交递增，**以 `git rev-list --count 8779b9ef..integration/20261213-four-branch-merge` 的实测值为准**
> （本文档最后一次修订前实测 43）。
> · src +1,551 / −85 行 · tests +1,705 / −8 行（新增测试用例 83 例）

---

## ⚠️ 两处行为变更（**需迁移既有配置 / 需知会使用者**）

### 变更 1 · cron 星期字段改用标准 cron 口径（0=周日）——**旧配置必须迁移**

`schedule` 的 5 字段 cron 表达式，第 5 字段（星期）此前按
`datetime.weekday()` 解读（**0=周一 … 6=周日**），与标准 cron **正好相反**——
按标准 cron 写 `0 2 * * 0`（周日）实际会在**周一**跑。

现在统一为**标准 cron 口径**：**0=周日 … 6=周六**，并接受 `7` 作为周日的别名。

**迁移公式**：已创建的定时任务若第 5 字段用了具体数字，按 `新 = (旧 + 1) % 7` 换算后重写。
（第 5 字段写 `*` 的不受影响。）

| 旧值（ISO：0=周一） | 对应星期 | 新值（标准：0=周日） |
|---|---|---|
| 0 | 周一 | 1 |
| 1 | 周二 | 2 |
| 2 | 周三 | 3 |
| 3 | 周四 | 4 |
| 4 | 周五 | 5 |
| 5 | 周六 | 6 |
| 6 | 周日 | 0 |

区间同理换算：旧 `1-5`（周二至周六）→ 新 `2-6`；旧 `0`（周一）→ 新 `1`。

> **注意**：旧 `1-5` 与新 `1-5` **数字相同但含义不同**（旧=周二至周六，新=周一至周五），
> 必须换算而不是照抄。

**改动位置**：`src/agentnodes/apps/scheduled_research/cron_parser.py`
（`_parse_dow()` 新增、`next_cron_trigger()` 匹配口径改为 `cron_dow = (t.weekday() + 1) % 7`）。
**回归测试**：`tests/test_cron_parser.py`（新增 27 行）。
**详见**：`CHANGELOG.md`「Changed（2026-12-12 · 定时任务 cron 的星期字段改为标准 cron 口径）」。

### 变更 2 · 治理 locus 一律不可提案（提案入口 + 验证闸双道拦截）

仓库里有两套身份体系，此前**互不相通**：权限口径（`budget` / `stop_policy` /
`state_machine` / `methodology` / `prompt` / `skill` / `tool_set` / `compaction`）与
身份口径（`L0-P01..L0-P10` + `R-001..R-020` + 2 个结构块 `L0-S01` / `L0-S02`）。

**此前 30 个 locus 全属稳定层只是一句纸面保证**——manifest 里的 `tier` 标签
全仓只被当字符串传递、零决策消费，改标签不改变任何行为；且 locus ID
从来不是提案靶面。

现在**治理 locus 一律不是提案靶面**，提它们一律被拒：

| 层 | 位置 | 行为 |
|---|---|---|
| **第一道闸** | `GenomeProposal` 构造时（`genome_proposals.py`） | 违规在最靠近源头处暴露，抛 `TierViolation` |
| **第二道闸** | `validation_gate.py` | 野生对象（如从 DB 反序列化）也被拦住，与 Tier 0 二次拒绝同位 |

**判定源**是新增的 `src/agentnodes/kernel/evolution/locus_targets.py` 映射表
（32 条位点逐条有归属、无孤儿），**不读 manifest 的 `tier` 字段**——那是标签，不是真相。

**当前 32 条全部为 `frozen`**（治理文本本身，其内容域与 Tier 1 四组件逐条对照无一条交集）。
**为什么保留 Tier 1 组件名这个取值域**：让「闸可开」成为**结构性质**而不是硬编码——
映射表放行一条，提案就进 gate（反向注入用例钉住这条）。

**改动位置**：`kernel/evolution/locus_targets.py`（新增，154 行）、
`kernel/evolution/genome_proposals.py`、`kernel/evolution/validation_gate.py`。
**回归测试**：`tests/test_tier0_locus_gate.py`（284 行 / 新增）。
**详见**：`docs/design/tier0-locus-gate-20261213.md`。

---

## 本批合入的其余内容

### 1 · 阶段 0 + 阶段 1 缺陷修复批（`feature/defect-sweep-integration`，14 提交）

| 编号 | 修复 | 落点 |
|---|---|---|
| D-04 | 调度器线程模式不再起两份调度循环 | `apps/scheduled_research/executor.py` |
| D-05 | 一次性定时任务跑完不再被每个 tick 重复派发 | `apps/scheduled_research/executor.py` |
| D-06 | scheduled store 的读方法与写方法共用同一把锁 | `apps/scheduled_research/store.py` |
| D-07 | cron 星期字段改用标准 cron 口径（0=周日）→ **见上方「变更 1」** | `apps/scheduled_research/cron_parser.py` |
| D-08 | admin 种子密码的告警与 docstring 指向实际写入路径 | `interfaces/api/user_db.py` |
| D-09 | 后台任务的异常回调不再因已取消的 task 抛出 | `interfaces/api/routers/_task_utils.py` |
| — | 定时任务失败后不再被重排成 pending —— FAILED 状态真正落库 | `apps/scheduled_research/executor.py` |
| — | schedule/run 的后台派发不再使用已关闭的 store | `interfaces/api/routers/schedule.py` |
| — | 非法环境变量值不再让进程在 import 期崩溃 | `foundation/utils/bg_proc.py` + `kernel/agent/loop/core.py` |
| — | gene compaction-status 的弃用告警断言不再受用例顺序影响（**既有 flaky 修复**） | `tests/test_gene_compaction_status.py` |

### 2 · 模型接入补齐（`feat/auto-20261212-6b2a474c`，8 提交）

- **Anthropic 原生 Messages API**：`provider/_anthropic_protocol.py`（426 行翻译层）+ `provider/anthropic.py`
  adapter + `provider/base.py` 扩展。Anthropic 的 `/v1/messages`、`x-api-key` + `anthropic-version`、
  顶层 `system`、`tools[].input_schema`、`content[]` blocks、事件型 SSE 五处均与 OpenAI 不同，
  框架内部统一归一化成 OpenAI 形状。
  已知限制：多模态图片块被丢弃；`thinking` 参数未接入。
- **本地 OpenAI 兼容端点（免 key）**：`provider/ollama.py`、`provider/lmstudio.py`、
  `provider/_local_openai.py`。默认端点 `http://localhost:11434/v1`（Ollama）/ `http://localhost:1234/v1`
  （LM Studio）——**端点必须带 `/v1`**。
- **OpenRouter 注册**：`provider/openrouter.py` + 3 个 Anthropic 模型预设 + 1 个 LM Studio 模型预设。
- **onboard 预设修正**：预设与实现不一致（anthropic / ollama / lmstudio）已对齐。
- **`llm --list` 如实显示免 key**：本地端点不再被误报为缺 key。

**回归测试**：`tests/test_provider_anthropic.py`（369 行）、`tests/test_provider_local_endpoints.py`（149 行）、
`tests/test_onboard_provider_consistency.py`（102 行）。
**用户文档**：`docs/guides/llm-provider-setup.md` 新增 §4.1（Anthropic）与 §4.2（本地端点）。

### 3 · Tier 0 真闸（`feat/auto-20261213-a797e4ed`，3 提交）→ **见上方「变更 2」**

### 4 · 审批等待不阻塞事件循环（`feat/auto-20261213-3657c0d9`，3 提交）

`_check_no_progress` 改 `async def`；审批等待从 `threading.Event.wait`（默认 1800s **同步阻塞事件循环线程**）
改为 asyncio 原语 + `call_soon_threadsafe` 跨线程唤醒，并以 `_approval_lock` 防丢信号。

**修复前**：API 进程一旦触发 no-progress 审批，同进程其它请求全部停摆最长 30 分钟
（聊天、其它 session 的 loop、审批接口自身都在同一事件循环上）。
**修复后**：等待期间事件循环继续推进；超时语义、`user_rejected` / `approval_timeout_rejected`
口径、事件序列均不变。

**回归测试**：`tests/test_loop_approval_nonblocking.py`（314 行 / 新增）。
**详见**：`docs/design/loop-approval-nonblocking-20261213.md`。

---

## 文档与门禁同步

- **体量数字按合并后树实测回写**：`docs/design/framework-and-principles-v1.2.md` +
  `docs/框架与理念 · v1.2.html` + `docs/architecture-diagram.html`
  → **491 文件 / 109,734 行**（L1 123/24,127 · L2 51/12,037 · L3 241/59,159 · L4 76/14,411），
  跨层边 L1→L2 77 · L1→L3 153 · L1→L4 91 · L2→L3 49 · L2→L4 24 · L3→L4 127，上行违规 0。
  回写用官方工具 `check_framework_numbers.py --write` / `sync_architecture_diagram.py --write` /
  `check_cluster_counts.py --write`，非手改。
- `tests/baselines/doc_code_refs.json` 基线随 `3657c0d9` 分支一并刷新；
  `check_doc_code_refs.py` 复核 **2308 条 file:line 引用全部解析，无新增漂移**。

## 验收结果（合流工作树 `D:\Github\AgentNodes\.worktrees\integration-4branch`）

| 门禁 | 结果 |
|---|---|
| 全量 pytest | **10290 passed / 190 skipped / 13 xfailed / 0 failed** |
| `batch_gate.cmd` | **19/19 ALL GREEN** |
| ruff（src + scripts/arch） | 0 violations |
| `check_framework_numbers.py --strict` | OK（一致） |
| `check_doc_code_refs.py` | OK（2308 引用解析，无新增漂移） |

### ✅ 已修复红项：`tests/test_admin_seed_password.py` 的跨 worker 竞态（本批发现并修掉）

**现象**：`-n 12` 全量跑批**偶发**红 1 条——`test_random_seed_when_no_env` 或
`test_seed_warning_points_at_the_actual_password_file` 报
`assert _verify_password(stored, user["password_hash"])` 失败
（`stored` 是密码文件内容，与 DB 里的 hash 对不上）。`-n 8` 跑批稳定绿。

**根因**：`user_db._persist_admin_password()` 把随机播种口令写到
`Path.home()/.agentnodes/admin_password.txt`——而 `tests/_home_sandbox.py` 的
`SANDBOX_HOME` 是**跨 xdist worker 共享**的（刻意如此：整 home 按 worker 拆分会
导致 6 failed + 3 errors，见 `_home_sandbox.py::worker_user_db_dir` 注释；
per-worker 隔离只覆盖 user DB 目录）。于是**多个 worker 各自播种随机 admin 时
会互相覆盖同一个密码文件**，读到别人的口令自然验不过。

**归属**：**本批引入**（缺陷分支 D-08 的新增测试 `test_seed_warning_points_at_the_actual_password_file`
会 `delenv AGENTNODES_ADMIN_PASSWORD` 后再 `seed_admin_if_empty`，即**又一次触发随机播种与写文件**，
扩大了竞态窗口）。**不是产品代码缺陷**——本批对 `user_db.py` 的改动仅是
docstring 与告警文案里的路径（`~/.quantnodes` → `~/.agentnodes`），不触碰密码生成或写入逻辑。
**本批已在集成分支上修掉该竞态**（见下「修复」段）。

**基线复现证据**：在**基线树 `8779b9ef`（不含本批任何产品代码改动）**上，
仅注入本批那一个新增测试后跑 `-n 8` 全量 ⇒ **同一红项复现**
（`1 failed, 10133 passed`，红的是同文件另一条用例——竞态落在谁身上随机）；
不加注入时基线 `-n 12` 全量绿（`10133 passed`）。**红项随测试注入出现、与本批产品代码无关**。

**修复（已在本批做完）**：给该文件加 autouse fixture `_isolated_password_file`，
把 `Path.home()` 指向 per-worker 专属目录（手法与 `_home_sandbox.worker_user_db_dir`
同源：按 `PYTEST_XDIST_WORKER` 区分），让本文件的密码文件不与其它 worker 争抢。
**只改测试隔离**——不改产品行为、不改任何断言、不改被测的播种路径语义。
修复后 `-n 12` 与 `-n 8` 全量跑批均绿（`10290 passed`）。

**基线对照**：`df65789c` 上同环境全量 10133 passed / 190 skipped / 13 xfailed / 0 failed（本批 +157 例）。

## 并入主分支：拓扑可行，阻塞点已解除

**拓扑已就绪**（实测，非推断）：

```
$ git rev-list --count integration/20261213-four-branch-merge..8779b9ef   # => 0（落后 0）
$ git merge-base --is-ancestor 8779b9ef integration/20261213-four-branch-merge  # => exit 0
$ git merge-base 8779b9ef integration/20261213-four-branch-merge           # => 8779b9ef…（基线本身）
```

**历史沿革**：主目录原先有 71 条在途未提交改动（另一会话的宽 except 标注工作），
其中 8 个文件与本批合流内容重叠，当时 `git merge --ff-only` 会被 git 拒绝
（`Your local changes … would be overwritten by merge`）。
该批改动已由主目录提交为 `30ac64c5`，随后又提交 `8779b9ef`
（「docs: 入库 code-logic-architecture-review 设计文档并更新索引」）；
本集成分支**已把两个提交都合入**，冲突全部解决（见下），
因此当前 `git merge --ff-only integration/20261213-four-branch-merge` **可直接使用**。

### 合入主分支 tip 的冲突解决

**`git merge 30ac64c5`**：共 2 处冲突，6 个重叠文件自动合并成功。**两侧内容都保住**：

| 文件 | 冲突 | 解决方式 |
|---|---|---|
| `docs/INDEX.md` | 两侧各按自己树的实测写了 design 份数（239 vs 237） | **按合并后树实测重算**（见下表最终口径），两侧新增文档清单合并保留 |
| `docs/design/tier0-vs-30-loci-gap-20261210.md` | add/add：两侧各自新增同名文件 | 行号引用按**合并后树实测**裁决：`genome_proposals.py:40-47`（TIER0_COMPONENTS）、`validation_gate.py:392`（二次拒绝）。主分支侧的 `31-38` / `387` 基于未含 Tier 0 真闸的旧树，已漂移 |

6 个自动合并文件（`foundation/llm/config.py`、`interfaces/cli/onboard.py`、`kernel/gateway/singleton.py`、
`kernel/session/loop_events.py`、`kernel/session/service.py`、`kernel/session/state/cache.py`）
均为**功能改动 + noqa 注释共存**——功能改动一行未丢，
`# noqa: BLE001` 及其逐处理由落在对应的 `except` 行上。

**`git merge 8779b9ef`**：仅 1 处冲突（`docs/INDEX.md`），
两侧各自写的 design 份数口径冲突——主分支侧写 237 且自注「上面的份数口径未重测」，
本批侧写 242。**按合并后树实测重算为 243 份**
（`design/` 顶层 md **240** + `adr/` md **3**），
两侧新增文档清单（Tier 0 真闸 3 份 + `code-logic-architecture-review` 1 份）合并保留；
主分支侧新增的表格索引条目自动合并成功、位置正确。

**体量数字与引用基线**：

| 项 | 结果 |
|---|---|
| `check_framework_numbers.py --write` | 无改动（仍 491 文件 / 109,734 行）——新提交只含文档，不动 AST 语句行 |
| `sync_architecture_diagram.py --write` | 无改动（跨层边 77/153/91/49/24/127，上行违规 0） |
| `check_cluster_counts.py --write` | 无改动（L3 三带、L4 六桶计数一致） |
| `check_doc_code_refs.py` | 引用数 2251 → **2308**（+57，新增入库设计文档的引用全部解析），**无新增漂移**，基线无需刷新 |

### 并入主分支的命令

```powershell
cd D:\Github\AgentNodes
git merge --ff-only integration/20261213-four-branch-merge
```

主目录当前只剩未跟踪的 `_tmp_msgs.txt`（临时文件，与本批无关，未纳入、未删）——
它**不在**集成分支中，不会被 ff-only 覆盖。

> 本批**不代为提交、不暂存、不移动主分支指针**——在途改动归属另一会话。

> **跑测注意**：本机 `agentnodes` 是 editable 安装（`__editable__.quantnodes_strategy_research-0.6.0.pth`
> 硬指向主目录 `D:\Github\AgentNodes\src`）。**在 worktree 里跑测试必须显式设**
> `PYTHONPATH=<worktree>\src`，否则导入的是主目录代码——会得到大量与本批无关的假红
> （已在基线树 `df65789c` 上复现：同一顺序 `tests/test_legacy_audit.py` 确定性红）。

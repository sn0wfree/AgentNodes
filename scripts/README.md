# scripts/ — 工具目录说明

物理分层迁移（2026-11-03 → 11-04，docs/design/physical-layer-migration-plan-20261103.md）
沉淀的工具，按「运行时机 × 使用者」分三个子目录。**新增工具必须落对目录、
按命名规范命名**——目录名即使用契约。

## 命名规范

| 目录 | 定位 | 命名规范 | 退出码约定 | 运行时机 |
|---|---|---|---|---|
| `arch/` | 架构守卫 | `check_<对象>.py` | 0 通过 · 1 发现问题 | 每次 commit（已接入 pytest 门禁） |
| `arch/` | 架构评分（**非门禁**） | `score_<对象>.py` | 恒 0 | 按需（评审 / 复查时） |
| `migration/` | 包搬迁 | 动词开头 `rewrite_*` `fix_*` `find_*` | 0 成功 · 2 用法错误 | 搬迁 step 协议内（见下） |
| `dev/` | 开发辅助 | 描述式（无固定前缀） | 常规 | 按需 |

规则：
1. `arch/` 的脚本必须**无人值守可跑**：不交互、不依赖网络、失败即非零退出。
2. `migration/` 的脚本必须**可 --check / 可 dry-run** 或输出逐文件计数——
   搬迁协议要求每一步可审。
3. 一次性修复脚本（当时的 fix_*.py 补丁）**不进本目录**——它们的生命周期
   等于那次搬迁，留在 git 历史里即可。
4. `score_*` 是**评分器不是门禁**：它给「可疑模块」排序，**永远退出 0**，
   不进 pytest 门禁。它的结论必须**人工复核**后才算数——
   评分只用来缩小复核范围，不替代裁决。

## arch/ — 架构守卫（已接入 tests/test_architecture_gates.py）

| 脚本 | 检查什么 | 为什么是解析级/第二种量纲 |
|---|---|---|
| `check_dangling_imports.py` | import 解析目标在 agentnodes/ 下不存在 | 文本前缀替换对相对导入天然盲区；曾抓出 7 处静默功能失效 |
| `check_path_literals.py` | 非 import 语句里的旧路径拼接（`"core"` 段 / 非法层段） | import 改写工具的双盲区；曾抓出 11 处 presets/skills 目录定位漂移 |
| `graph_layer_audit.py` | graphify 符号图的层向矩阵 + core 残留 + god-nodes | 与语句级门禁互为**第二种量纲**；曾暴露门禁 level=0 拼接 bug |
| `layer_matrix.py` | 层归属表 + 判定原语（**唯一事实源**） | `test_layer_matrix` 与 `--layers` 共用，防止两份表漂移 |
| `sync_architecture_diagram.py` | 架构图数字与 AST 实测是否一致 | 图上的层体量/边数是实测来的；**曾出现图写 46 违规、实际 0 且过时 6 版** |
| `score_layer_attribution.py` | **评分器**：可疑归层模块排序（恒退出 0） | 领域标识符须用 AST 提取——词频会把 `strategy`（loop 策略 vs 量化策略）混为一谈，v1 误报率过半 |
| `check_skills_format.py` | 内置技能包是否符合 skills 开放标准（`<name>/SKILL.md`、name==目录名、description 必填、可选字段类型） | 规则与 `kernel/skills/loader.py::check_skill_package` **同源**——检查器不重写一份，避免两处漂移。暂不接 `batch_gate`（等价拦截在 `tests/test_skills_format.py`） |

### 悬空导入门禁的两种 import 形态（2026-11-05 补）

`check_dangling_imports.py` 必须同时看两种 AST 节点，缺一不可：

| 形态 | AST 节点 | 典型写法 |
|---|---|---|
| from-import | `ast.ImportFrom` | `from agentnodes.apps.db import get_conn` |
| plain import | `ast.Import` | `import agentnodes.interfaces.api.routers.workflow as wf` |

**为什么不能只看 `ImportFrom`**：批次 2 删掉 `interfaces/api/routers/workflow.py` 后，
两个测试文件用 `import ...routers.workflow as wf` 继续引用它。旧版 `scan()` 只遍历
`ast.ImportFrom`，门禁**显示 0 悬空**，而那 24 个用例在 fixture setup 期才炸——
收集期不报错，连 `pytest --collect-only` 都看不出问题。
现已补 `ast.Import` 分支，回归测试见
`tests/test_scripts_arch.py::test_dangling_detects_plain_import_alias`。

### Windows 控制台编码（GBK）

`arch/` 脚本必须能在 **Windows 默认 GBK 控制台**下跑完并给出正确退出码。
两个已踩的坑：

- `sync_architecture_diagram.py` 末行 `print("... ✅")` → `UnicodeEncodeError`
  → **在「全 [OK]」之后**崩、退出码 1，看起来像检查失败。现已
  `sys.stdout.reconfigure(errors="replace")` 兜底，且统一用 `[OK]` 标记。
- 新增脚本时不要在 `print()` 里放非 GBK 字符（✅ ⚠️ ❌ 等）。



运行：
```bash
python scripts/arch/check_dangling_imports.py
python scripts/arch/check_dangling_imports.py --layers   # 附层方向矩阵
python scripts/arch/check_path_literals.py
python scripts/arch/sync_architecture_diagram.py         # 架构图是否过时
python scripts/arch/sync_architecture_diagram.py --write # 把实测数字回写进图
python scripts/arch/check_skills_format.py          # 内置技能包是否符合 skills 开放标准
python scripts/arch/check_skills_format.py --selftest  # 校验器自检
python scripts/arch/check_cluster_counts.py         # 架构图簇内计数是否漂移（L3 条带 / L4 六桶）
python scripts/arch/check_cluster_counts.py --write # 把实测簇内计数回写进图
python scripts/arch/score_layer_attribution.py           # 可疑归层模块排序（评分器，非门禁）
python -m graphify extract . --code-only --no-cluster --out tmp/graphify2   # 先抽图
python scripts/arch/graph_layer_audit.py tmp/graphify2/graphify-out/graph.json
```

### `--write`：架构图自动回写（2026-11-05 落地）

「每次大改后自动更新架构图」这条规则此前只有**检查**没有**回写**——
数字得人手工改（错过一次就红一次）。现在 `--write` 把 AST 实测值直接写回：

- **只改数字，不动版式与文案结构**。每条替换都用带上下文的正则锚定
  （例：「112 文件」在图上出现两处，徽标与表行分别锚定），避免误伤同名数字。
- **写完立即复核**：`check()` 对**同一份文本**再跑一遍，不过就**还原原图**并报错。
  宁可不动，也不能写出一张半路坏掉的图。
- **零命中即报**：任何一条替换没命中，说明图的结构变了（版式改过），
  报告会点名让人核对，而不是静默跳过。
- **幂等**：写两次不产生差异（`tests/test_scripts_arch.py::
  test_architecture_diagram_write_is_idempotent` 断言）。
- **src/ 脏则拒写**（前置条件）：实测口径取自**当前工作树**，若 `src/` 有未提交
  改动，写进图里的数字会含在途改动，与提交树口径不一致 —— 随后只提交图、
  不提交 src，图就会比提交树多出/少掉若干行（`bd93747a` 那次 6 行漂移同族）。
  此时 `--write` 直接拒写（一个文件都不写）并点名脏文件；先把 `src/` 的改动
  提交（或 stash）后再回写。
  只读检查模式不受影响：仍照常报告偏差（那是事实），仅在末尾多一行提示
  「`src/` 有未提交改动，实测含在途改动」。

流程从「量实测 → 手改图 → 验证」变成：

```bash
python scripts/arch/sync_architecture_diagram.py --write   # 回写
python scripts/arch/sync_architecture_diagram.py            # 复核（应全 [OK]）
```

### `--write`：框架文档体量数字自动回写（2026-12-09 落地）

「每批源码改完，框架 md + 框架 html 里的体量数字要跟着改」这条规则此前
**只有检查没有回写** —— 仓内没有任何写回工具，能改这两个文件的脚本在
gitignore 的 `tmp/` 下（不在版本控制内，且多数带硬编码旧数字，误跑会静默
写坏文档）。数字因此只能人手改，而人改的数字没有口径保证：上一提交
`bd93747a` 就是「在探针代码仍在树上时」同步的数字，提交前移除探针 ⇒
tip 上文档比提交树多 6 行。

现在 `check_framework_numbers.py --write` 把实测值直接写回：

- **只改数字，不动版式与文案结构**。每条替换都用带上下文的正则锚定
  （md 层体量表行 / md 合计行 / HTML 5 个 `data-fw` 锚点分别锚定），
  避免误伤页面上历史对照表里的同形态数字。
- **数字格式沿用该处原有写法**（带不带千分位逗号）—— 只换数字，不顺手统一格式。
- **写前写后各复核一次**：用**与检查模式完全相同**的口径判定新文本与
  落盘内容，不过就**还原原文件**并报错。宁可不动，也不能写坏文件。
- **零命中即报**：任何一条替换没命中，说明文档结构变了（版式改过），
  报告点名让人核对，而不是静默跳过。
- **幂等**：写两次不产生差异。
- **保留换行风格**：以字节为单位读写，CRLF 原样保留，不产生整文件行尾 diff。
- **src/ 脏则拒写**（前置条件）：实测口径取自**当前工作树**，若 `src/` 有未提交
  改动，写进去的数字会含在途改动，与提交树口径不一致 —— 随后只提交文档、
  不提交 src，文档就会比提交树多出/少掉若干行（`bd93747a` 那次 6 行漂移同族）。
  此时 `--write` 直接拒写（一个文件都不写）并点名脏文件；先把 `src/` 的改动
  提交（或 stash）后再回写。
  只读检查模式不受影响：仍照常报告偏差（那是事实），仅在末尾多一行提示
  「`src/` 有未提交改动，实测列含在途改动」。

流程从「量实测 → 手改文档 → 验证」变成：

```bash
python scripts/arch/check_framework_numbers.py --write   # 回写
python scripts/arch/check_framework_numbers.py           # 复核（应全 [OK]）
```

默认（不带 `--write`）仍是**只读检查**，不改任何文档。

### `--write`：簇内计数自动回写（2026-12-10 落地 · 规划 S2 / 存卡 `c6460a22`）

「层体量 / 跨层边数」有 `sync_architecture_diagram.py --write` 管，但**层内簇的
计数**（L3 三条子带的标题与 13 个子框、L4 六个桶、L4 层徽标）此前**只有检查、
没有回写** —— 数字漂了只能人手改 `docs/architecture-diagram.html`，改坏了也没有
第二道关卡。

现在 `check_cluster_counts.py --write` 把实测值直接写回：

- **只改数字**：按坐标锚定（`<text x=".." y="..">`）只换行内的计数片段 ——
  swarm 那种「层循环退役 → 编译到 GraphEngine · 6 文件 1,563」的前置说明原样保留。
- **写前写后各复核一次**：用**与检查模式完全相同**的口径判定新文本与落盘内容，
  任一次不过就**还原原图**（宁可不动，也不能写出一张半路坏掉的图）。
- **零命中即报**：任何一条替换没命中（版式改过）都列出来，不会静默跳过。
- **保留换行风格**：以字节为单位读写，原图的 CRLF / LF 原样保留，不产生整文件行尾 diff。
- **src/ 脏则拒写**：实测口径取自当前工作树，src/ 有未提交改动时写进去的数字含
  在途改动 ⇒ 拒写（一个文件都不动），并点名脏文件。

```bash
python scripts/arch/check_cluster_counts.py --write   # 回写
python scripts/arch/check_cluster_counts.py           # 复核（应全 [OK]）
```

写回口径与 `sync_architecture_diagram.py` 共用 `scripts/arch/cluster_layout.py`
（簇归属与写回实现同一份）—— 两个写入口不会把图改出两种形态。

### `--strict`：默认 warn，严格失败（2026-12-10 · 规划 S1 / 存卡 `6720fb25`）

体量数字门禁有两种口径：

| 口径 | 行为 | 谁用 |
|---|---|---|
| 默认（无 `--strict`） | 数字漂了**照常打印偏差**，退出码 **0** | 并行窗口：别的会话正在改 `src/`，行数必然漂，此时硬失败会把整条流水线卡死 |
| `--strict` | 数字漂了打印偏差**并退出码 1** | 提交前自检、`scripts\batch_gate.cmd` 第 9 步、CI `architecture-gates` job |

**门禁与 CI 都显式传 `--strict`**，所以门禁判定与本开关落地前完全一致；只有「裸跑」默认从硬失败变成 warn。

```bash
python scripts/arch/check_framework_numbers.py           # 默认 warn：有偏差也返回 0
python scripts/arch/check_framework_numbers.py --strict  # 严格：有偏差返回 1
```

注意：**文档缺失 / 解析不出层体量表**属「门禁跑不起来」，不是「偏差」——两种口径都返回 1。

### ⚠ 架构图更新规则（用户要求，2026-11-04）

**每次大的修改后必须更新 `docs/architecture-diagram.html`。** "大的修改"指：

- 增删 apps 包（做减法 / 新增业务域）
- 搬模块跨层（比如把 Ticket 从 apps 挪到 kernel）
- 改 import 结构（端口化、注册反转）
- 任何让层体量变化 > 5% 或让跨层边数变化的改动

流程固定三步：

1. **量实测**（不得手写猜测）——`sync_architecture_diagram.py` 会打印每层的
   文件数与行数、6 项跨层边数、6 项上行违规
2. **改图**——`docs/architecture-diagram.html` 里的 L 徽标、功能域模块清单、
   ⑦ 矩阵、页脚总计
3. **验证**——重跑 `sync_architecture_diagram.py`，全 `[OK]` 才算完成

这条已接入 pytest（`tests/test_scripts_arch.py::test_architecture_diagram_matches_code`），
**图过时会直接让 CI 红**，不依赖人记得。

### ⚠ 工具选型规则：graphify 与门禁不可互换

2026-11-04 结构评审（docs/design/structure-review-graphify-20261104.md §0）实测：

| 度量 | 模块顶层 import | 函数体内 import | 结论 |
|---|---:|---:|---|
| graphify AST 抽取 | 1,166 / 1,171 = **99.6%** | 627 / 865 = **72.5%** | 对 lazy 有 ~27% 系统性盲区 |
| `test_layer_matrix` 门禁 | 全量（AST + PEP 328 解析） | 全量 | 语句级权威口径 |

**规则：**
1. **上行违规 / 循环依赖的判据只认 `test_layer_matrix`**，不用 graphify 计数替代基线。
2. graphify 的正确用途：**拓扑、热点（god nodes）、扇入扇出、体量统计**。
3. 两者只能比**方向与簇分布**，绝不比绝对值。曾出现"门禁 46 vs graphify 46"的
   **数值巧合**——逐条集合比对后交集仅 37/46 = 80.4%，graphify 漏了 9 条
   lazy import 上行（如 `apps/study/scheduler.py:779`，是门禁 L2→L1=1 的唯一来源）。
4. 判环必须**分两张图**：仅 eager（顶层 import，环 = 真 ImportError 风险）
   vs 含 lazy（环 = 概念耦合）。包级 SCC 会把 `from pkg import Name`（穿透 `__init__`）
   与 `import pkg.sub`（直达）混同，**必然产生假环**——实测 14 包巨环在 10 种导入顺序下
   全部可导入。真判据是模块级 eager SCC：当前 4 个，全部在单包内，跨包 = 0。

## migration/ — 包搬迁工具

下次「core/ → 层目录」级别的搬迁直接复用。每步迁移协议
（docs/design/physical-layer-migration-plan-20261103.md §1.2）中它们的位置：

```
1. find_importers.py <tail>                     # 定位受影响文件（爆破面普查）
2. git mv core/<pkg> <layer>/<pkg>
3. 处理被搬包内部跨层引用
4. rewrite_import_prefix.py <old> <new>         # 文本级三形态改写
   fix_relative_imports.py <tail> <new>         # 解析级相对导入改写
5. 门禁成员表登记
6. python -m compileall -q src tests -x attic
   python scripts/arch/check_dangling_imports.py
   python scripts/dev/clear_pyc.py && pytest <受影响> -q   # 清缓存再验证
7. commit（一包一 commit）
```

## dev/ — 开发辅助

| 脚本 | 用途 |
|---|---|
| `clear_pyc.py` | 清 __pycache__（搬迁后陈旧字节码会掩盖真实错误——陷阱③） |
| `diff_pytest_failures.py` | 两份全量日志失败集差分（差分验证制度固化版） |
| `codebase_stats.py` | 代码体量盘点（层体量 / 子包分解 / 大文件榜 / 测试与文档规模），**非门禁** |
| `tool_surface_budget.py` | 工具面上下文预算盘点（工具 schema 占多少 tokens / 装载形态对照 / 快照对比），**非门禁** |
| `inspect_package.py` | 装包产物普查：构建一份 wheel 并报告它里面到底有什么（条目分布 + 与源码树的两个方向差集：漏打包候选 / 幽灵条目），**非门禁** |
| `remap_doc_refs.py` | doc 引用重锚：代码移动后给出 docs 里 file:line 引用该改成的新行号（复用 doc-refs 门禁的判定逻辑），**非门禁** |
| `build_package.py` | 构建入口：清陈旧产物 → 构建 sdist → **从 sdist 构建 wheel**（结构性免疫陈旧 `build/` 残留）→ 复核产物无幽灵条目 |
| `reuse_probe.py` | 代码复用 / class 化候选的只读测量（层体量 / 重复组 / class 化候选 / file:line 核对），配 `docs/design/code-reuse-and-class-refactoring-survey-20261209.md`；**接受仓库根路径入参**，可在固定 commit 的干净树上复现同一组数字，**非门禁** |

### `codebase_stats.py` — 口径钉死的体量盘点

**为什么需要它**：体量数字在这仓被反复引用（README / 架构图 / 框架文档 / 评审结论），
但历史上**没有统一的量法**——同一天的同一棵树能算出三个数（PowerShell 的
`Measure-Object -Line` 不计空行；`readlines()` 与 `splitlines()` 对 `\x85`/`\u2028`
的切分不同）。2026-12-04 一次梳理就撞上了：手工统计 474 文件 / 100,306 行，
门禁实测 473 文件 / 101,431 行，差 1,125 行——差的不是代码，是**口径**。

本工具把口径钉成**架构门禁那一套**，并把「层外文件」显式列出来（差额落点）：

| 维度 | 口径来源 |
|---|---|
| 层归属 | `scripts/arch/layer_matrix.py::resolve_layer`（唯一事实源，本工具不存第二份层表） |
| 行数 | `read_text(encoding="utf-8", errors="replace").splitlines()`（与 `check_framework_numbers._layer_totals` 一致） |
| 文件范围 | `src/**/*.py`，跳过 `__pycache__` |

```bash
python scripts/dev/codebase_stats.py                  # 全量报告（人读）
python scripts/dev/codebase_stats.py --section layers # 只看层体量（layers/packages/files/tests/frontend/all）
python scripts/dev/codebase_stats.py --json           # 机器可读（UTF-8 JSON）
python scripts/dev/codebase_stats.py --top 25         # 大文件榜条数
python scripts/dev/codebase_stats.py --root <仓库根>  # 量别的 checkout
```

**它是盘点器不是裁判**：永远退出 0（用法错误 2），不进 pytest 门禁；结论要人看。
「漂了没有」的判定用 `scripts/arch/sync_architecture_diagram.py`。

**口径漂了就红**：`tests/test_codebase_stats.py` 把工具的层体量与门禁的
`_layer_totals()` **逐项比对**（两套独立实现相等才算没漂），并断言
「已登记层 + 层外文件 == src 下全部 .py」（不许有文件在统计里丢失）。

### `tool_surface_budget.py` — 工具面上下文预算盘点

**为什么需要它**：工具 schema 每次请求都进上下文，是上下文预算里最大且最容易失控的
一块。阶段 3 的退出条件要求「同场景 token 降幅有**实测数字**」——本工具就是产这个
数字的东西。

口径与纪律与 `codebase_stats.py` 同源：token 一律用**仓库自己的**估算器
（`foundation.utils.token_utils.estimate_tokens_text`），不引入第二套算法；
工具面 = `ToolRegistry.get_definitions()` 的 JSON（provider 收到的形态）。

```bash
python scripts/dev/tool_surface_budget.py                    # 基线（工具数 / 字符 / tokens / 最贵工具）
python scripts/dev/tool_surface_budget.py --shapes           # 三种装载形态的 token 对照
python scripts/dev/tool_surface_budget.py --signature X      # 某 task_signature 的裁剪面
python scripts/dev/tool_surface_budget.py --save base.json   # 存快照
python scripts/dev/tool_surface_budget.py --compare base.json # 与快照做差（token 降幅）
python scripts/dev/tool_surface_budget.py --json             # 机器可读
```

2026-12-04 基线：默认注册面 **21 个工具 / 每请求 2,449 tokens**；阶段装载形态
979 / 1,470（40% / 60%）、工具卡+检索 691（28.2%）。数字与诚实边界见
[基线快照](../docs/design/tool-surface-baseline-20261204.md)。

**它是盘点器不是裁判**：永远退出 0（用法错误 2）。「降幅有没有」靠快照对比
（`--save` / `--compare`），不靠退出码。

## 历史

全部工具来自 2026-11-03/04 物理分层迁移的实战沉淀，固化时做了三件事：
路径参数化（去 tmp 硬编码）、docstring 补「为什么存在」与历史教训、
退出码对齐目录契约。迁移期间的 20+ 个一次性 fix_*.py 补丁未固化。

## batch_gate.cmd
`scripts\batch_gate.cmd`: 默认跑 **18 个编号必跑步骤**（collect 锚 / 悬空导入+层向 / 路径字面量 / capability requires / 语义归位 / 工具引用 / kernel 名词 / env 访问 / 框架文档数字 / 日志装配 / 相对 import / kernel SCC / token 卫生 / 文档链接 / 位点清单漂移 / 架构簇计数 / 文档 `file:line` 引用漂移 / OpenAPI 快照漂移），外加 1 个可选步（graphify 符号审计，需 `--graph`：extract + `graph_layer_audit.py`）与 1 个 coverage 锚点判定。逐步清单与失败含义见 `.rules/rules.md` §2.2；`.cmd` 里 18 个编号步骤的 echo 分母统一为 `/18`，`[opt]` graphify 与 `[cov]` coverage 两段在编号之外、不参与计数。

coverage 锚点判定读最近一次 coverage 日志与基线比对：**未达 90% 目标是已知缺口，不判失败**；跌破基线 = 回归，硬失败。没有日志时 SKIP，需重跑用 `scripts\cov_gate.py --run`（约 3–5 分钟）。

`scripts\arch\check_doc_code_refs.py`: 扫 `docs/**/*.md` 里的 `file:line` 引用，判**文件不存在 / 行号越界 / 符号漂移**三类漂移。既存漂移记在 `tests/baselines/doc_code_refs.json`（与 `collect_anchor.json` 同款方向性锚），**门禁只拦新增漂移**；基线缺失或损坏时检查失败，不自动建立基线。`--write-baseline` 显式重写基线，须先审查既存漂移。跳过 `docs/archive/` 与 `docs/design/adr/`（历史事实）。同一检查与架构簇计数检查也在 CI 的 `architecture-gates` 中运行。

`--update-anchor` 回写 `tests/baselines/collect_anchor.json`，只在**有意**增减测试数时用（锚点是「收集数只许涨不许跌」的方向性闸）。双解释器是环境现实：Python313 有 pytest 无 playwright（e2e 模块已加 `importorskip` 守卫，缺 playwright 时降级为模块级 skip，收集错误数为 0，故只判数字不判 pytest 退出码），Python312 跑 `arch/` 门禁。

### lint 覆盖范围（2026-12-09 起）

CI 的 Ruff 步骤跑 `ruff check src scripts/arch` —— **`scripts/arch/` 是门禁本体**
（判定仓库结构是否合规的那 20 个脚本），此前只 lint `src/`，门禁脚本自身零覆盖：
未用 import、import 顺序错乱、复杂度超限都不会让 CI 响。`scripts/` 下其它目录
暂不纳入（要先单独清掉那批既存违规，是另一件事）。

**本地也跑**：batch_gate.cmd 第 **19** 步（`[19/19] ruff lint (src + scripts/arch)`）
用 `%PROBE_PI% -m ruff check src scripts/arch`，范围与 CI 的 lint job **完全一致**
——否则本地说绿、CI 说红就失去意义。此前本地 18 步里**没有任何 lint 步骤**：lint
违规要推到 CI 才红，而 rules.md §2.4 把 batch_gate ALL GREEN 列为提交前提。
注：本地 PROBE_PI 的 ruff 版本可能与 CI 不同（CI 装 pyproject 的 `ruff>=0.4`），
规则集若有差异**以 CI 为准**；本地这一步是快速反馈。

lint 违规时该步判 `[X]` 并让 batch_gate 整体 FAIL（与其它步骤同型）。

### openapi 快照与「前端是否已构建」无关（2026-12-09 起）

`scripts/export_openapi.py --check`（batch_gate 第 18 步 / CI 的 OpenAPI snapshot
drift 步）比对 committed `webui/frontend/openapi.json` 与实时导出的 API 面。
**两者必须与前端有没有构建无关**，否则门禁在「只装了包、没构建前端」的 CI 上必红。

根因：`src/agentnodes/interfaces/api/app.py` 的根路由有**两个**注册点，对同一路径
`/` 的 schema 参与性必须一致 ——
- 有前端（`webui/static` 存在）⇒ SPA 分支 `_mount_static_files` 内的
  `@app.get("/", include_in_schema=False)`；
- 无前端 ⇒ else 分支的根路由，此前是裸的 `@app.get("/")` ⇒ `/` **进** schema。

⇒ 无前端时导出的 paths 比 committed 快照多一条 `/`，门禁判红（实测 76 vs 77）。
现在 else 分支也是 `include_in_schema=False`，两种环境导出结果完全一致，
committed 快照**无需重生成**。
回归钉在 `tests/test_scripts_arch.py::
test_openapi_export_is_independent_of_frontend_build`（显式用临时 static_dir
指两个分支，不依赖本机有没有前端产物）。

# 既有问题梳理与修复批次（2026-12-02）

> **性质**：修复方案（doc first）。本文只处理**本批之外既有**的问题，
> 不改变 M3-D 的范围与口径；提交/部署仍由用户单独决定。
> 关联：[M3-D 接线方案](./m3d-wiring-plan-20261201.md)、
> [M3-C/M3-D 收口计划](./m3c-m3d-completion-plan-20261201.md)、
> [ruff 清理方案](./ruff-backlog-cleanup-20261128.md)。

## 0. 为什么要做这一轮

M3-D 提交前复核时踩到一个坑：**前端套件常驻 1 例失败**（自 2026-11-29
起），我一度以为是自己这批改坏的，实际 stash 掉本批的 3 个前端文件后
**同样失败**——它是既有问题。

既有问题的危害不是「多一条 TODO」，而是**污染每一次验证**：基线不干净
时，「本批是否引入回归」这个判断本身就要多花一轮取证，既有问题的数量
会持续增长。本文把散落的既有问题一次性列清、给出处置，并修掉其中
**低成本、低风险、且会持续误导后续验证**的那几项。

## 1. 既有问题清单

| 编号 | 现象 | 根因 | 证据 | 影响 | 处置 |
|---|---|---|---|---|---|
| E1 | 前端 `forkTurnNavigation.test.tsx` 常驻 1 例失败 | 2026-11-29 的 `fa896315` 改了**断言**（加「（仅重发文本）」后缀）却没改 **fixture**（`retryTurn: '重试本回合'`）；组件契约是「title = 配置标签」，而标签本身已含后缀（`chat-ui-config.json` 与 `DEFAULT_FORK_CONFIG` 都是全串） | `MessageActions.tsx:174` `title={forkConfig.labels.retryTurn}`；`chatUiConfig.ts:244` 默认 `retryTurn: '重试本回合（仅重发文本）'`；`git show fa896315` 的 diff 只改断言 | 前端套件长期带 1 红；后续每轮验证都要额外取证（本轮已发生一次） | **本批修**（改测试 fixture，不动组件） |
| E2 | 每次全量都刷 `PytestDeprecationWarning: asyncio_default_fixture_loop_scope is unset` | `pyproject.toml` 未设该项（pytest-asyncio 未来默认改为 function 作用域） | 全量日志首屏 | 噪声，且未来版本会变行为 | **本批修**（加一行配置） |
| E3 | 44 条 `marked with '@pytest.mark.asyncio' but it is not an async function` | `asyncio_mode = "auto"` 下模块级 `pytestmark = pytest.mark.asyncio` **多余**；含同步测试的文件里它把同步用例也标成异步 | `tests/test_event_store.py:14`、`tests/test_memory_manager.py:19` 等 7 个文件 | 噪声；未来 pytest-asyncio 版本可能直接报错 | **本批修**（删冗余标记） |
| E4 | `datetime.utcnow()` 弃用警告 | Python 3.12 起弃用、未来移除 | `src/agentnodes/kernel/session/service.py:1898`（全仓仅此一处） | 未来 Python 版本上会变成硬错误 | **本批修**（改写但输出逐字节不变） |
| E5 | 模型能力判定与仓库自带元数据冲突 | `get_info` 优先级 = 用户配置 → 内存缓存 → **磁盘缓存** → bundled → fallback；磁盘缓存里存的是 models.dev 的**渠道占位条目**（`minimax-cn-coding-plan`：description 空、release_date 空、supports_tools/reasoning/vision 全 false、max_output 128000），压过了仓库自带的**实测策展** TOML（`modalities.input = ["text","image","video"]`、`tool_call = true`、`reasoning = true`、`max_output = 524288`） | `model_catalog.py:449-466`；缓存条目 `~/.agentnodes/model_catalog.json` 的 `minimax-cn-coding-plan/MiniMax-M3.1-Flash`；`data/providers/minimax/MiniMax-M3.1-Flash.toml` | 能力误判（M3-D 的 vision gating 因此拒绝当前模型）；上下文/输出上限也可能取到渠道占位值 | **本批修**（bundled 优先，附回归测试） |
| E6 | ruff C901 14 项（复杂度 17~43） | 历史重构遗留 | `tests/test_lint_hygiene_guard.py::test_c901_is_still_visible_and_not_silenced` 断言数量恰为 14 | 已知且**被门禁盯着**的复杂度债 | **不修**（已登记债务，见 [ruff 清理方案 §批 4](./ruff-backlog-cleanup-20261128.md)；本批只保证不增长） |
| E7 | oxlint 31 warning（react-hooks 15 / react 12 / eslint 3 / oxc 1） | 组件依赖数组过期、`only-export-components`、表达式语句等 | `npx oxlint` 输出；`useKeyboardShortcuts.ts` 一处占 10 条 | 0 error，不挡门禁；改依赖数组有行为风险 | **不修**（单独立项，逐条评估） |
| E8 | 已提交文档指向未提交文件 | 两份方案文档当时未纳入 git 就被其它已提交文档引用 | `agent-capability-gap-closure-plan-20261129.md`（4 处）、`m3d-image-input-plan-20261201.md`（2 处） | 仓库内链接在克隆后断裂 | **部分修**（M3-D 方案随本批提交；总计划文档属并行会话产物，待用户裁决） |
| E9 | **HEAD 后端是红的** | M3-C 上次提交路径限定提交漏了三处：`settings.py` 未声明 `AGENTNODES_EDIT_BACKUP_TTL_DAYS`（未声明名 `get_int` 返回 `None` → `edit_backups._prune` 的 `ttl < 0` 抛 `TypeError`）、`builtin_tools` 未注册 `RestoreFileTool`（工具数 19 vs 20）、权限别名表缺 `restore_file → EDIT` | `git show HEAD:...settings.py` 无该声明；`edit_backups.py:394-396` | 已提交的 restore 路径在 HEAD 上必然失败 | **已在 M3-D 批次前序提交修掉** |
| E10 | `.gitignore` 的 `.testmondata*` 规则未提交 | pytest-testmon 装好后改的 | `git status` | 本地噪声 | **本批修**（一行） |
| E11 | 前端 `definitionWorkflowPage.test.tsx` **偶发**失败（本批全量里冒出来的那 1 例） | 只等了空态文案就断言下拉 `options`——而选项来自并行的 `definitions.list` 异步请求，存在竞态（同文件其它用例都先 `waitFor` 选项出现） | 本批前端全量 1 failed（`expected [ '' ] to deeply equal ArrayContaining{…}`），单跑该文件 14/14 通过 | 偶发红，污染每一轮前端验证 | **本批修**（补 `waitFor` 等选项出现，与同文件其它用例一致） |

## 2. 本批修复方案

### 2.1 E1：修测试 fixture，不动组件

组件契约（现状且合理）：**按钮 title = 配置里的标签**，标签本身承载
「（仅重发文本）」这句语义说明——这样文案可由 JSON 配置覆盖（改文案
不用改代码），也不必在组件里硬写后缀。

因此把 fixture 的 `retryTurn` 改成与真实配置一致的
`'重试本回合（仅重发文本）'`。组件、JSON、代码默认值一律不动。

### 2.2 E2/E3：pytest 配置与标记卫生

- `pyproject.toml` 增加 `asyncio_default_fixture_loop_scope = "function"`
  （显式写死 pytest-asyncio 的未来默认，行为与现在一致，只是消警告）。
- 删除 7 个文件里冗余的模块级 `pytestmark = pytest.mark.asyncio`
  （auto 模式下所有 async 用例自动被标记；同步用例不再被误标）。
  逐函数写 `@pytest.mark.asyncio` 的地方不动（无害，且不在警告范围）。

### 2.3 E4：utcnow 改写但输出不变

`datetime.utcnow().isoformat()` →
`datetime.now(timezone.utc).replace(tzinfo=None).isoformat()`：
仍是 naive ISO 字符串（**逐字节相同**），但不再走已弃用路径。

### 2.4 E5：bundled 优先于磁盘缓存

**规则**：某模型在仓库自带 TOML 里有策展元数据时，以 bundled 为准；
磁盘缓存只服务**没有策展数据**的模型（models.dev 抓回来的新模型等）。

**依据**：
1. bundled TOML 是「按渠道策展、含实测与踩坑记录」的元数据
   （MiniMax-M3.1-Flash.toml 里记着 2026-11-10 的实测与「思考全丢」事故根因）；
2. 缓存里的条目是 models.dev 的渠道占位条目，字段更少更粗
   （description/release_date 为空、tools/reasoning/vision 全 false）；
3. 项目已有同向先例：`foundation/llm/provider/__init__.py` 的渠道默认值
   本来就以 bundled TOML 为准（注释明写「否则渠道默认会随该渠道默认
   模型的 toml 漂移（实测：minimax 默认…）」）。

**影响面**：`get_info` 的 3 个调用点——`llm/config.py:559`（上下文/输出
上限）、`llm/vision.py:44`（M3-D 的 vision gating）、`api/routers/system.py:286`
（前端模型信息）。用户配置（优先级 1）不受影响。

**回归**：`tests/test_model_catalog.py` 现有「缓存优先」用例需按新契约
调整；新增用例锁定「bundled 命中时不取缓存」与「无 bundled 时仍走缓存」。

**诚实边界**：这只是让**能力判定**回到我们自己的策展数据；某个模型
**实际**是否支持视觉，仍以真机端到端为准（D3），不以任一数据源为准。

### 2.5 E8/E10：文档与忽略规则

- `docs/design/m3d-image-input-plan-20261201.md` 随 M3-D 批次提交
  （修掉 2 处断裂链接）。
- `docs/design/agent-capability-gap-closure-plan-20261129.md` 属并行会话
  产物，**本批不动**，是否纳入 git 由用户裁决。
- `.gitignore` 补 `.testmondata*`（pytest-testmon 产物）。

## 3. 本批不做

- E6（C901 14 项）：已登记的复杂度债，按 ruff 清理方案 §批 4 另立重构批次；
  本批只保证**不增长**（`test_lint_hygiene_guard.py` 盯着数量恰为 14）。
- E7（oxlint 31 warning）：改 hook 依赖数组有行为风险，逐条评估。
- E5 的上游问题（models.dev 渠道条目信息量不足）：属外部数据源，
  本批只调整**取用优先级**，不伪造外部数据。

## 4. 验证

1. 定向：E1 → `npx vitest run src/test/forkTurnNavigation.test.tsx`；
   E2/E3 → 跑 7 个改动文件 + 计数警告；E4 → 相关 session 测试；
   E5 → `tests/test_model_catalog.py` + `tests/test_m3d_send_images.py`。
2. 全量：`python -m pytest tests -q -p no:hypothesispytest -p no:hypothesis`
   （警告数应显著下降，0 failed）。
3. 前端：`npx vitest run`（应 1695/1695 绿）、`npx tsc --noEmit`、`npx oxlint`。
4. 门禁：`scripts\batch_gate.cmd` ALL GREEN；`ruff check src` 仍 14 项 C901。
5. 架构数字同步（若 src 行数变化）。
6. 路径限定中文 commit，不 push。

## 5. 实施结果（2026-12-02）

| 项 | 处置 | 证据 |
|---|---|---|
| E1 | ✅ 修 fixture：4 处 `retryTurn` 标签改为与真实配置一致的 `重试本回合（仅重发文本）`；组件/JSON/代码默认值一律未动 | `forkTurnNavigation.test.tsx` + `messageActionsFork.test.tsx` 23 例通过；前端全量 1695/1695 |
| E2 | ✅ `pyproject.toml` 增加 `asyncio_default_fixture_loop_scope = "function"` | 全量不再刷该弃用警告 |
| E3 | ✅ 删除 7 个文件里冗余的模块级 `pytestmark = pytest.mark.asyncio`（auto 模式下多余，且会把同步用例误标） | 44 条 `marked with '@pytest.mark.asyncio' but it is not an async function` 归零；async/sync 用例计数逐文件核对未变 |
| E4 | ✅ `datetime.utcnow()` → `datetime.now(timezone.utc).replace(tzinfo=None)`（输出逐字节不变，仍是 naive UTC ISO） | `kernel/session/service.py:_utc_now_iso`；session 相关用例全绿 |
| E5 | ✅ `get_info` 改为 **user_config → bundled → 磁盘缓存 → fallback**；模块 docstring 原本就写着 bundled 在前，实现与文档对齐 | 新增 2 例回归（bundled 压过冲突缓存 / minimax 渠道占位缓存不得压过实测 TOML）；实测 `minimax/MiniMax-M3.1-Flash` → `source=bundled, supports_vision=True, max_output=524288`（原为 cached/False/128000） |
| E10 | ✅ `.gitignore` 补 `.testmondata*`（pytest-testmon 产物） | 用户 2026-11 安装 testmon 时提出 |
| E11 | ✅ 下拉选项断言前补 `waitFor`（与同文件其它用例一致），消除竞态 | 修复后该文件连续多次单跑 14/14 通过 |

### 5.1 E5 的诚实边界（重要）

本次修的是**取用哪个数据源**，不是**模型到底支不支持视觉**：

- bundled TOML 是我们按渠道策展的元数据，其 `modalities` 依据的是
  2026-11-10 对 `api.minimaxi.com` 的实测，而产品默认渠道是
  `minimax-cn-coding-plan`（models.dev 渠道 id）——**两者不是同一条链路**；
- 因此「bundled 说支持 image」只意味着**我们不再用占位条目否定它**，
  不等于该渠道实测支持；
- 结论不变：**M3-D D3 必须用真实 provider 真机发图**才能宣称可用；
  入口在 D3 验收前保持 422。

### 5.2 未做

E6（C901 14 项）、E7（oxlint 31 warning）按 §3 单独立项；
E8 的「能力补齐总计划」文档属并行会话产物，本批不动。

### 5.3 验证结果（2026-12-02）

| 项 | 结果 |
|---|---|
| 后端全量（R-007 口径 `-n 12 --dist loadgroup`） | **8523 passed / 185 skipped / 2 xfailed / 0 failed**（1m47s；较修复前 +2 例 = 本批新增的 2 例 catalog 回归） |
| pytest 警告数 | **84 → 35**（E2/E3/E4 清掉 49 条：弃用警告 + 44 条 asyncio 误标） |
| 前端全量 vitest | **1695 / 1695 全绿**（修复前 1694/1695，唯一的红是 E1；E11 修完后本轮无偶发） |
| 前端 tsc / oxlint | 0 error（oxlint 仍是 31 个既有 warning = E7，未动） |
| batch_gate | **ALL GREEN**（13 步全过，collect 8710 / 0 errors） |
| ruff | `src` 仅 14 项 C901（与门禁断言齐平，未增） |
| 架构数字 | 472 文件 / 101,090 行（md + HTML + 架构图三处一致） |

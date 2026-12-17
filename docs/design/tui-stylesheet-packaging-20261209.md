## 5. 实测结果（批次完成后回填）

### 5.1 wheel 对照（干净树口径）

| | 修复前 | 修复后 |
|---|---|---|
| wheel 条目总数 | 589 | **590** |
| `*.tcss` | 0 | **1** |
| `*.yaml` | 37 | 37 |
| `*.jsonl` | 2 | 2 |
| `*.toml` | 8 | 8 |
| `*.json` | 6 | 6 |

净增 1 个条目 = `agentnodes/interfaces/cli/tui/styles.tcss`。
held-out 明文实测 **0 个**（wheel 与 sdist 两侧均为 0）。

> 上一批（`4d037f22`）同口径实测为 589 条目 ⇒ 本批后为 **590**（589 + 1 个 tcss）。

**测量口径**：离线构建 `pip wheel . --no-deps --no-build-isolation --no-cache-dir`，
且构建前确认工作树里**没有陈旧 `build/`** 残留——否则本地构建会多出已删除模块的
幽灵文件（上一批踩过：多出 `kernel/orchestration/config_hub.py` 与
`kernel/workflow/orchestrate_guard.py` 两个已删除模块）。本批构建后复查：
wheel 内**无任何幽灵条目**。

### 5.2 装包实测：从真实 wheel 解包后起 TUI（不再 StylesheetError）

解包到临时目录、以 `PYTHONPATH` 指向它跑子进程（无头 `run_test`）：

    entries: 590 · tcss: ['agentnodes/interfaces/cli/tui/styles.tcss']
    yaml: 37 jsonl: 2 toml: 8 json: 6
    heldout in wheel: []
    rc: 0 TUI_RUN_OK

⇒ 修复前同一路径抛 `StylesheetError: unable to read CSS file ...styles.tcss`，
修复后 TUI **真正跑起来**（`TUI_RUN_OK`）。

**对照实验**：同一份代码在**源码树**下无头跑通（rc 0）⇒ 失败只源于装包布局缺文件，
不是 TUI 本身的问题。

### 5.3 门禁与测试

| 项 | 结果 |
|---|---|
| `tests/test_package_data_assets.py` | **8 passed**（声明覆盖 + 通用断言 + 白名单有效性 + 模拟装包布局 + 真解析 + TUI 真启动 + 反向检验 + held-out 闸） |
| 全量 pytest | 见下方「提交前验证」 |
| `batch_gate.cmd` | 见下方「提交前验证」 |

### 5.4 通用断言在落地时纠正了「双处声明」的过严口径（实测校准）

通用断言初版要求每个包内数据文件被 **package-data 且 MANIFEST.in** 双处覆盖。
它立刻报红 `templates/workflows/*.json` 未被 MANIFEST.in 覆盖——**但我的口径是错的**：

- 实测 ①：这两个文件只被 package-data 的 `templates/**/*` 覆盖（MANIFEST.in 的
  templates 规则只列 `*.py *.md *.yaml`），**却确实在 sdist 与 wheel 里**；
- 实测 ②：临时只加 MANIFEST.in 声明（不动 package-data），该文件**也进 wheel**；
- 根因：pyproject 模式下 setuptools 的 `include-package-data` 生效值为 **True**
  ⇒ **两套机制各自充分**，任一覆盖即随包发布，不是「两处都要」。

⇒ 通用断言改为「**任一**覆盖即算随包发布」。运行期消费方（`RUNTIME_ASSETS`）
另保留一条更严的「双处都覆盖」断言——那是**纪律**（双处声明让意图显式、
sdist 与 wheel 两条链路各自可查），不是随包发布的必要条件。

### 5.5 白名单（按证据判定）

| 资产 | 判定 | 依据 |
|---|---|---|
| `evals/nightly-baseline.json` | **不进包** | 消费方 `scripts/check_eval_regression.py:22` 用仓库根相对路径（CI 侧资产），包内无读取方 |
| `apps/agent_plugins/quant_templates/*.json` | **不进包** | 全仓无运行期读取方（workflow 内置定义走 `templates/workflows/`，已随包发布） |

白名单条目额外断言「文件确实存在」——删了资产却留着白名单会让断言失效。

### 5.6 未改 `src/` 下任何 `.py` ⇒ 体量数字不变，无需刷新架构图。


# 随包运行期数据的打包声明补齐（2026-12-08）

> 性质：缺陷修复（装包可达性）。与位点清单那批（`bd93747a`）同源、不同资产。
> 范围：**打包声明**（`pyproject.toml` / `MANIFEST.in`）+ 回归钉。
> 明确不动：这些资产的**消费代码路径**（它们已按包内相对定位，路径本身正确）。

## 1. 现状实测

### 1.1 wheel 内确实缺这三类文件

离线构建（`pip wheel . --no-deps --no-build-isolation`，不联网），wheel 实测：

| 类别 | wheel 内条目数 |
|---|---|
| `*.yaml` | **0** |
| `*.jsonl` | **0** |
| `*.toml` | **0** |
| `*.json` | 3（2 个 templates/workflows + 1 个位点清单） |

即：包内**只有 templates 与位点清单**进了 wheel，其余运行期数据全丢。

### 1.2 而这些文件确实被运行期按**包内相对路径**读取

| 资产 | 读取方（包内相对） |
|---|---|
| `apps/swarm_presets/*.yaml`（37 个） | `apps/swarm_presets/__init__.py:16` `PRESETS_DIR = Path(__file__).resolve().parent`；`preset_path()`（:19）直接拼 `<PRESETS_DIR>/<name>.yaml`；消费方 `interfaces/mcp/server.py:396,443`、`interfaces/cli/commands/swarm.py:21,40,76` |
| `evals/golden_tasks.jsonl`、`evals/golden_tasks_heldin.jsonl` | `evals/golden_sets.py:115` `_EVALS_DIR = Path(__file__).resolve().parent` + `heldin_path()`（:118）/ `compat_golden_path()`（:123）；消费方 `interfaces/rsi_wiring.py:484,499`、`evals/run_evals_llm.py:270` |
| `evals/golden_sets_manifest.json` | `evals/golden_sets.py:166` `manifest_path()`（与 held-in 集同属一份拆分资产） |
| `foundation/llm/data/*.json` + `providers/**/*.toml`（10 个） | `foundation/llm/model_catalog.py:89-92` `_DATA_DIR = Path(__file__).parent / "data"`；`foundation/llm/provider/channel_spec.py:45` `_BUNDLED_DIR = .../data/providers` |

⇒ 装包后这四类能力**全部失效**：swarm preset 列不出来、held-in 评测集读不到、
模型目录索引与渠道默认拿不到。

### 1.3 与上一批的关系

上一批（`bd93747a`）把**位点清单**搬进包内并补了声明；本批是同一类缺陷的
**其余资产**。本仓既有正确先例：`src/agentnodes/templates/` 下的 `.md/.yaml`
经 `package-data` + `MANIFEST.in` 随包发布（wheel 实测 templates 条目 52 个）
——「运行期资产随包发布」是既有契约，不是新发明。

## 2. 判断

**为什么这次不动消费代码**：三类资产都已经按包内相对路径定位
（`Path(__file__).parent` 系），路径本身在源码树与装包布局下**同义**——
缺的不是路径，是**文件本身没进包**。所以修法只可能在打包声明侧。

**为什么不用「仓内原件 + 包内副本」**：会引入两个可写入口（平行账本），
与仓库自述的「同一份事实、一个名字」冲突。

**边界（按证据判定，不按目录名猜）**：

| 资产 | 判定 | 依据 |
|---|---|---|
| `evals/nightly-baseline.json` | **不进包** | 消费方 `scripts/check_eval_regression.py:22` 用的是**仓库根相对**路径（CI 侧资产），包内无读取方 |
| `apps/agent_plugins/quant_templates/*.json` | **不进包** | 全仓无运行期读取方（workflow 内置定义走 `templates/workflows/`，已随包发布） |
| `evals/golden_tasks_heldout.jsonl` | **绝不进包** | 实测 `src/` 下**不存在**任何 heldout 文件；held-out 明文按拆分契约住在仓外 `~/.agentnodes/eval_heldout/` |
| `evals/golden_sets_manifest.json` | 进包 | 与 held-in 集同属一份拆分资产；只含 id/行指纹摘要，**不含任何明文** |

## 3. 改法

1. `pyproject.toml` 的 `[tool.setuptools.package-data]` 补：
   - `apps/swarm_presets/*.yaml`
   - `evals/golden_tasks.jsonl`、`evals/golden_tasks_heldin.jsonl`、`evals/golden_sets_manifest.json`
   - `foundation/llm/data/*.json`、`foundation/llm/data/providers/**/*.toml`
2. `MANIFEST.in` 补对应规则（sdist → wheel 链路一致）。
   评测三个文件用**逐个 `include`** 而非通配：通配会把将来任何落进
   `evals/` 的 held-out 明文一并扫进包；逐个列 = 结构上不可能误扫。
3. 回归钉 `tests/test_package_data_assets.py`（三条断言 + 一条反向检验）：
   - **声明覆盖**：把包内实际存在的运行期资产逐个比对，确认被 `package-data`
     与 `MANIFEST.in` 同时覆盖；
   - **模拟装包布局**：按声明算出「会进包的文件集合」→ 只把 `.py` + 声明覆盖的
     数据文件拷进临时 site-packages → 子进程里断言四个消费方都取得到自己的资产
     （**只留包不留仓根**，否则旧缺口被掩盖）；
   - **反向检验（R-019）**：删掉一条声明 → 覆盖断言必须红；
   - **held-out 闸**：断言 `src/agentnodes` 下不存在任何 held-out 明文文件，
     且现有声明不覆盖任何 heldout 路径。

## 4. 明确不做

- **不改**任何资产的消费代码路径（已按包内相对定位，无需改）。
- **不动** `evals/nightly-baseline.json`、`apps/agent_plugins/quant_templates/`
  （无运行期读取方，见 §2）。
- **不引入** held-out 明文到包内（结构上用逐个 `include` 保证）。
- **不改** `src/` 下的 `.py` ⇒ 体量数字（只数 `.py`）不变，无需刷新架构图。

## 5. 实测结果（批次完成后回填）

### 5.1 wheel 对照（离线构建 `pip wheel . --no-deps --no-build-isolation`）

| | 修复前 | 修复后 |
|---|---|---|
| wheel 条目总数 | 541 | **591** |
| `*.yaml` | 0 | **37** |
| `*.jsonl` | 0 | **2** |
| `*.toml` | 0 | **8** |
| `*.json` | 3 | **6** |

新增的 50 个条目 = 37 个 swarm preset + 2 个 held-in 评测集 + 1 个拆分清单
+ 8 个策展模型 TOML + 2 个模型目录 json。

### 5.2 装包实测（从真实 wheel 解包后运行）

解包到临时目录、以 `PYTHONPATH` 指向它跑子进程：

    from agentnodes.apps.swarm_presets import PRESETS_DIR, preset_path
    from agentnodes.evals import golden_sets as gs
    from agentnodes.foundation.llm import model_catalog
    ...

实测输出：

    presets 37
    preset_path True
    heldin True
    compat True
    manifest True
    llm_index True
    llm_fallback True
    RULE_OBSERVER_OK
    returncode: 0

即：**装包后四类消费方都取得到自己的数据**（修复前它们拿到的是「目录在、文件空」），
且上一批的位点清单仍可用（回归未破）。

### 5.3 门禁与测试

| 项 | 结果 |
|---|---|
| 新增回归钉 `tests/test_package_data_assets.py` | 5 passed（声明覆盖 + 模拟装包布局 + 反向检验 + held-out 闸 + 数量断言） |
| `check_doc_code_refs.py` | 1795 处 `file:line` 全部解析（0 新增漂移） |
| `check_doc_links.py` | 相对链接全部可达 |
| 全量 pytest | 见下方「提交前验证」 |
| `batch_gate.cmd` | 见下方「提交前验证」 |

### 5.4 已知边界（按证据判定，不按目录名猜）

- **held-out 明文绝不进包**：实测 `src/` 下**不存在**任何 heldout 文件；
  评测三件套用**逐个 `include`**（非通配）⇒ 结构上不可能把将来的 held-out 明文
  扫进包。回归钉里有两道闸：仓内无 heldout 文件 + 声明不含 held-out 标记。
- **`evals/nightly-baseline.json` 不进包**：消费方 `scripts/check_eval_regression.py:22`
  用仓库根相对路径（CI 侧资产），包内无读取方。
- **`apps/agent_plugins/quant_templates/*.json` 不进包**：全仓无运行期读取方
  （workflow 内置定义走 `templates/workflows/`，已随包发布）。
- **未改 `src/` 下任何 `.py`** ⇒ 体量数字（只数 `.py`）不变，无需刷新架构图。

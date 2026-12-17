# 位点清单装包可达性与静默失效修复（2026-12-08）

> 性质：缺陷修复（装包可达性 + 失败可诊断）。
> 范围：位点清单**唯一副本的位置**、打包声明、`locus_registry` 的路径解析口径、
> 两处观察器挂载点的失败语义、回归钉。
> 依据：`scripts/dev/gene_locus_inventory.py`（清单生成器）、
> `src/agentnodes/kernel/evolution/locus_registry.py`（唯一运行时消费点）、
> `src/agentnodes/kernel/gateway/session_controller.py` 与
> `src/agentnodes/evals/run_evals_llm.py`（两个挂载点）。

## 1. 现状实测

### 1.1 缺陷确实存在（wheel 实测，不是读配置推断）

离线构建（`--no-build-isolation`，不联网）：

    D:\tools\python312\python.exe -m pip wheel . --no-deps --no-build-isolation -w D:\Github\_whl_probe
    → agentnodes-0.7.0-py3-none-any.whl（1,660,578 字节 / 540 个条目）

wheel 内清单类文件实测：

| 类别 | wheel 内实测 |
|---|---|
| `*.json` | 2 个（都在 `agentnodes/templates/workflows/`） |
| `*.jsonl` | **0 个** |
| `*.yaml` | **0 个** |
| 位点清单 | **不在 wheel 内** |

### 1.2 装包布局下 `RuleObserver` 直接失败

把 `src/agentnodes` 复制成临时 `site-packages/agentnodes` 后实测：

    default_manifest_path()  → <tmp>\docs\design\gene-locus-manifest-20261206.json
    exists()                 → False
    RuleObserver()           → FileNotFoundError: locus manifest not found: ...

根因在路径解析口径：清单用「本文件向上 4 层」反推**仓库根**——
源码树布局下恰好成立（`src/agentnodes/kernel/evolution/` 向上 4 层 = 仓库根），
装包后向上 4 层落到 `site-packages` 的上一级，清单路径随之错位。

### 1.3 失败此前是静默的

两处挂载点都用 `except Exception` 兜底、只记 warning：

- `session_controller._attach_rule_observer` → 「rule observer unavailable」
- `evals/run_evals_llm._attach_eval_rule_observer` → 「eval rule observer unavailable」

症状：开关已开、用户以为观测在工作，实际**一条 rule_check 都不会产生**，
日志里只有一行 warning，没有任何「你开的这个开关其实没生效」的信号。

### 1.4 打包声明为什么漏掉它

`pyproject.toml` 的 `package-data` 只列 `templates/**/*`；
`MANIFEST.in` 只覆盖 `src/agentnodes/templates`。
清单在 `docs/design/` 下——既不在包目录内，也没被任何一条打包声明覆盖。

## 2. 为什么这么改

### 2.1 选定方案：清单搬进包内（唯一副本）+ 模块相对解析

**做法**：清单唯一副本移到 `src/agentnodes/kernel/evolution/`（与它唯一的运行时
消费方同目录），解析口径改成**相对本模块文件**——源码树与装包布局同一条规则成立。
打包声明补上对应 glob。

**理由**：

1. **清单是运行期数据，不是文档**。它唯一的运行时消费方是包内的
   `locus_registry`；放在 `docs/` 下等于把运行期依赖放在不会被安装的位置。
2. **同一条规则覆盖两种布局**。模块相对（清单与模块同目录）在源码树与 site-packages
   下都成立；仓库根相对只在源码树下偶然成立。
3. **不产生第二份副本**。副本方案（仓内原件 + 包内副本）会引入两个可写入口，
   与仓库自述的「同一份事实、一个名字（零平行账本）」冲突；本仓已有先例是
   **原件搬家**（`golden_tasks.jsonl`、`llm/data/` 都在包内被相对读取）。

### 2.2 被否方案

| 方案 | 否掉的理由 |
|---|---|
| **乙：承认清单是仓内开发期资产**，装包环境本就不可用，只把 warning 改成可诊断错误 | 不满足本次诉求（清单要能随包走）；且观测是**运行期能力**，装包后理应可用 |
| **复制一份到包内** | 两个可写入口 = 平行账本；漂移风险靠人盯 |
| **用 `importlib.resources` 取包数据** | 需要 zip-safe / 包名耦合；本仓既有风格是 `Path(__file__)` 相对定位，一致即可，不引入新机制 |

### 2.3 静默失效怎么收口

「静默」有两层，**两层都要治**：

1. **根因层**（清单不可达）→ 修打包与解析口径，装包后功能真的可用。
2. **语义层**（失败被兜底吞掉）→ 显式开启的开关若装不出观察器，就是**配置错误**，
   装配期就拒启并给出可操作指引，而不是每轮静默降级。
   仓内既有先例：`singleton.get_gateway` 里 LLM provider 解析失败同样是
   `raise RuntimeError` 带可操作指引。

**行为变更（明确记录）**：`AGENTNODES_RULE_OBSERVATION=1` 且观察器不可用时，
`get_gateway()` 从「静默降级继续跑」改为 **抛 `RuntimeError` 拒启**。
开关默认关闭（实验性、需人工校准），默认路径零变化。

每轮 / 每评测的兜底 catch **保留**（观测不得阻断一轮对话或一次评测），
但消息带上真实原因，从「一句 warning」变成「可定位」。

## 3. 步骤与回滚

| # | 步骤 | 回滚方式 |
|---|---|---|
| 1 | 清单搬进包内（`git mv`，内容逐字节不变 ⇒ 纯 rename） | `git mv` 移回 |
| 2 | 打包声明：`pyproject.toml` package-data + `MANIFEST.in` | 删对应行 |
| 3 | `locus_registry`：模块相对解析 + 常量与 docstring 同步 | `git checkout` 该文件 |
| 4 | 生成器 `gene_locus_inventory.py`：写入点与渲染文案同步 | `git checkout` 该文件 |
| 5 | 两处挂载点：装配期 fail loud + 兜底消息带原因 | `git checkout` 两个文件 |
| 6 | 回归钉：装包布局可加载 + 打包声明覆盖 | 删新测试文件 |
| 7 | 文档与门禁文案同步 | `git checkout` 对应文档 |

每步独立可回滚；第 1 步与第 3 步同批落地（否则中间态必然报错）。

## 4. 明确不做

- **不改**清单内容口径（不新增/删除 locus、不改哈希算法、不改 `--check` 比对范围）。
- **不改** `AGENTNODES_RULE_OBSERVATION` 的默认值（仍是默认关、实验性）。
- **不改**观察锚点与判定逻辑（`rule_observer.py` 的正则与合规/违规形态）。
- **不新增** R-规则（会改动清单条目数与指纹，连带大面积断言失效；教训落本文档即可）。
- **不修**同族缺口（swarm_presets 的 yaml、golden_tasks.jsonl、llm/data 的 json
  同样不在 wheel 内）：它们与本次缺陷独立，另开任务处理。

## 5. 实测结果（批次完成后回填）

### 5.1 缺陷与修复的对照取证（wheel 实测，非读配置推断）

离线构建（`--no-build-isolation`，不联网）同一份源码，修复前后各构建一次：

| | wheel 条目数 | 位点清单是否在 wheel 内 |
|---|---|---|
| 修复前 | 540 | **无** |
| 修复后 | 541 | **有**：`agentnodes/kernel/evolution/gene-locus-manifest-20261206.json` |

### 5.2 装包实测（从真实 wheel 解包后运行）

把修复后的 wheel 解到临时目录、以 `PYTHONPATH` 指向它跑子进程：

    import agentnodes, pathlib
    print('AT', pathlib.Path(agentnodes.__file__).resolve().parent)
    from agentnodes.kernel.evolution.rule_observer import RuleObserver
    RuleObserver()

实测输出：

    AT <临时目录>\agentnodes
    RULE_OBSERVER_OK
    returncode: 0

即：**装包布局下 `RuleObserver()` 现在能构造**（修复前同一路径抛
`FileNotFoundError: locus manifest not found`）。

### 5.3 门禁与测试

| 项 | 结果 |
|---|---|
| 全量 pytest | 9752 passed / 185 skipped / 14 xfailed / **0 failed**（2m12s） |
| `batch_gate.cmd` | 18 步 **ALL GREEN**（覆盖率合计 89.6%，锚 89.4%） |
| `check_framework_numbers.py` | L3 240 文件 / 58,659 行；合计 479 文件 / 107,142 行（与代码一致） |
| `check_cluster_counts.py` | L3 条带与 L4 六桶全部 [OK] |
| `check_doc_links.py` | 987 条相对链接全部可达 |
| `check_doc_code_refs.py` | 1785 处 `file:line` 全部解析（0 新增漂移） |
| `check_semantics_placement.py` | 20 条全绿 |
| `gene_locus_inventory.py --check` | `locus 集合未变：3f73fe13eabb`（指纹与修复前一致 ⇒ 清单内容逐字节未变） |

### 5.4 已知副作用（实测记录）

- **装配期行为变更**：本批在 `singleton._rule_observer_provider()` 里加了装配期探针，
  `AGENTNODES_RULE_OBSERVATION=1` 且观察器造不出来时 `get_gateway()` 抛
  `RuntimeError`（带修复指引），不再静默降级。开关默认关 ⇒ 默认路径零变化。
  既有契约测试（`test_gateway_max_iterations_wiring.py`、
  `test_eval_runner_assembly.py`）全部通过。
- **文档行号引用**：探针代码插在 `_rule_observer_provider()` 内，使
  `singleton.py` 里 `_gate_shell_tools` 的定义处由 202 行移到 216 行 ⇒
  3 处文档引用（`m2a-quickfix-plan-20261130.md`、
  `m2-baseline-findings-20261130.md` ×2）随之更新。门禁第 17 步因此从红转绿。
- **同族缺口不在本批**：`swarm_presets/*.yaml`（37 个）、`evals/golden_tasks.jsonl`、
  `foundation/llm/data/*.json` 同样不在 wheel 内（wheel 实测：yaml 0 个、jsonl 0 个）。
  它们与本缺陷独立（各自的消费路径不同），另开任务处理。

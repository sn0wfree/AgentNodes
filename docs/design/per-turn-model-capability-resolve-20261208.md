# per-turn 换模型：模型能力四字段按新模型重解析（2026-12-08）

> 性质：**缺陷修复设计**（任务卡 `2f63823d`）。
> 上游口径：[`foundation-param-layers-20261207.md`](foundation-param-layers-20261207.md) §1.3 —— 模型能力 4 字段归 **Agent 运行域**
> （本仓可写、请求级、直接决定 agent 行为），只是**不可提案**。
> 本文把该归属在**请求级**的落地补齐：per-turn 换模型时，能力覆盖必须跟着换模型重解析。

## 0. 结论

判据一句话：**生效 `(provider, model)` 对 ≠ 配置层解析出的 `(provider, model)` 对 ⇒ 四个模型能力字段按新模型重新解析。**

- 重新解析走 ModelCatalog（离线：内置 TOML + 磁盘缓存），缺失回落既有默认值链；
- 用户显式声明、且针对的就是当前模型时**原样保留**（声明不被改写）；
- 不引入新的配置来源，不改四个字段的默认值与回落链。

四个字段：`model_context_tokens` / `model_max_output_tokens` / `model_supports_vision` / `model_supports_reasoning`。

## 1. 现状实测（2026-12-08，HEAD `882d7720`）

### 1.1 复现

探针 `tmp/probe_perturn5.py`（`tmp/` 被 gitignore，不入库）。llm.json 写：

```json
{"llm": {"provider": "openai", "model": "model-a", "model_context_tokens": 2000000, "model_supports_vision": true}}
```

输出：

```
raw ctx = 2000000 | raw vision = True
A: ctx = 2000000 | vision = True | model = model-a
B: ctx = 2000000 | vision = True | model = model-b
=> 换模型 B 后仍沿用为 A 声明的能力覆盖: True
```

### 1.2 成因链

| 环节 | 位置 | 行为 |
|---|---|---|
| 装载 | `src/agentnodes/foundation/llm/config.py:488` | `_apply_provider_defaults(out)` 按**llm.json 里的 model** 查目录，补 `model_context_tokens` / `model_max_output_tokens`；用户声明优先于目录值 |
| 覆盖 | `src/agentnodes/foundation/llm/model_hub.py:151` | `cfg.with_config(**overrides)` 只覆盖 `provider` / `model` 两个字段 |
| 结果 | — | 四个能力字段仍是为**旧模型**解析出的值 |
| **修复后** | `src/agentnodes/foundation/llm/model_hub.py:175` | 生效模型 ≠ 声明模型 ⇒ 四个能力字段按新模型重新解析 |

### 1.3 后果（两处消费点）

| 消费点 | 位置 | 症状 |
|---|---|---|
| 压缩阈值 | `src/agentnodes/kernel/agent/compact/loop_compaction.py:58` | 按 A 的窗口算触发点 → 换到窗口更小的 B 时压缩触发过晚 → provider 侧上下文溢出 |
| 图片准入 | `src/agentnodes/foundation/llm/vision.py:39` | `model_supports_images` 优先取 override（True）→ 对不支持图片的 B 也放行图片 |

## 2. 改法

### 2.1 判据与落点

落点：`src/agentnodes/foundation/llm/model_hub.py`（provider/model 的**唯一解析入口**）。

1. 记下配置层解析出的 `(provider, model)`（`declared_*`）；
2. 覆盖后得到生效 `(eff_provider, eff_model)`；
3. 两者不等 ⇒ 对四个能力字段做**按新模型的重新解析**，写回 config。

比的是 **(provider, model) 对**而不是 model 字符串：provider 换了、模型名没换时，目录键已变，能力值同样必须重解析。

### 2.2 重解析的回落链（与 `config.py::_apply_provider_defaults` 同源）

| 字段 | 回落链 | 目录无此模型时 |
|---|---|---|
| `model_context_tokens` | 目录窗口 → provider 默认窗口 | provider 默认窗口 |
| `model_max_output_tokens` | 目录窗口 | `None` |
| `model_supports_vision` | 目录（`source != "fallback"`） | `None` → 消费侧查目录后 fail-closed 为 False |
| `model_supports_reasoning` | 目录（`source != "fallback"`） | `None` → 消费侧按不支持处理 |

「目录无此模型」的判定复用 `config.py::_catalog_window` 的既有启发式（占位默认值 8192 上下文 / 4096 输出 = 目录里没有这个模型），**不复制第二份**（复制 = 两处漂移）。

vision / reasoning 留 `None`（未知）而不是写死 False：写死会把「没数据」伪装成「不支持」，且消费侧本来就有自己的 fail-closed 回落。

### 2.3 明确不做

- **不改 `max_tokens`**：它是**请求预算**不是模型能力；请求侧 `resolve_max_tokens` 每请求以 `model_max_output_tokens` 为 ceiling 夹取（`src/agentnodes/foundation/llm/config.py` 的 `resolve_max_tokens`），能力天花板重解析后仍然生效。
- **不在 `llm/config.py` 动刀**：该文件在并行会话在途改动中，修复必须留在 `model_hub.py`。
- **不引入新配置来源**（不给 override 加「绑定模型」字段）。
- **不改四个字段的默认值与回落链**（阈值 `fallback_threshold_tokens=8000` / 输出预算 `compaction_buffer_tokens=20000` / vision、reasoning 消费侧回落 False）。

## 3. 被否掉的替代方案

| 方案 | 否掉理由 |
|---|---|
| 在 `LLMConfig.load()` 里按 model 重解析 | 装载层不知道「生效模型」——per-turn 覆盖发生在它之后 |
| 换模型时把四个字段一律置 `None` | 丢掉目录值：压缩阈值失去依据，退化成固定默认 |
| 给 override 加「绑定模型」字段 | 新的配置来源，超出本次范围；它解决的是「每个模型配不同窗口」的未来需求 |
| 只比 model 字符串、不比 provider | provider 换了、模型名没换时，目录键 `(provider, model)` 已变 |

## 4. 回滚

- 主体：`src/agentnodes/foundation/llm/model_hub.py` 单文件、单块改动 → `git revert` 即回滚；
- 测试与主体同 commit 落定（不留红测试，见 R-010）。

## 5. 实测数字（2026-12-08 回填）

| 项 | 实测 |
|---|---|
| 修复前（HEAD `882d7720`） | `resolve(provider=openai, model=model-b)` → ctx=**2000000** / vision=**True**（沿用 model-a 的声明） |
| 修复后 · 换到目录内无此模型 | ctx=**200000**（目录通用 fallback）/ max_output=**None** / vision=**None** / reasoning=**None** |
| 修复后 · 换到目录内有数据的模型（`gpt-4o-mini`） | ctx=**128000** / max_output=**16384** / vision=**True** / reasoning=**False**（取自内置 TOML） |
| 修复后 · 同模型（声明针对的就是当前模型） | ctx=**2000000** / max_output=**32000** / vision=**True** / reasoning=**True** —— 原样保留 |
| 消费侧 · 图片准入 | 新模型 `model_supports_images` → **False**（fail-closed）；同模型 → **True** |
| 回归用例 | `tests/test_llm_config_dual_path.py` **30 passed**（新增 7 条：同模型保留 ×2 / 换模型重解析 ×3 / 消费侧 ×1 / 换回恢复 ×1） |
| 全量 pytest | **9738 passed / 185 skipped / 14 xfailed / 0 failed**（103.04s，`-n 12 --dist loadgroup`；较修复前的 9731 多的 7 条即本次新增） |
| ruff | `src tests` 全绿 |
| 门禁 | `check_framework_numbers` / `check_cluster_counts` / `check_doc_links`（985 链接可达）/ `check_doc_code_refs`（1757 引用解析）/ `check_dangling_imports --layers`（上行 0 · 悬空 0）/ `check_semantics_placement`（20 条）/ `check_env_access` / `check_kernel_scc` / `check_logging_assembly` / `check_path_literals` / `check_no_relative_imports` / `check_tool_refs` / `check_kernel_nouns` / `check_capability_requires` / `gene_locus_inventory --check` 全绿 |
| 层体量（同步后实测） | L1 121 文件 / 23,278 行 · L2 51 / 11,980 · L3 240 / 58,616 · L4 67 / 13,187 · 合计 **479 文件 / 107,061 行** |

**与预计的差异**：无。回落链沿用装载层同源的 `_catalog_window`，因此未知模型的上下文窗口取目录通用 fallback 的 200000（不是 provider 默认的 8192）——`data/_default_fallback.json` 的 `context_tokens=200000` 被 `_catalog_window` 判为"真实值"（它只把 8192/4096 当占位）。这是既有链的行为，本次未改。

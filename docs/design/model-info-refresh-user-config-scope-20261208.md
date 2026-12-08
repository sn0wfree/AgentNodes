# 模型元数据刷新：用户能力声明只对它声明的那个模型生效（2026-12-08）

> 性质：**缺陷修复设计**（任务卡 `94cc792b-c583-4fe5-aea6-f5e72afba0f8`）。
> 同源判据：[`per-turn-model-capability-resolve-20261208.md`](per-turn-model-capability-resolve-20261208.md)
> —— per-turn 换模型时四个模型能力字段必须按新模型重解析。本文把同一条判据补到
> **另一个入口**：`POST /api/system/model-info/refresh`。

## 0. 结论

**用户显式声明的模型能力覆盖，只对它声明时针对的那个 `(provider, model)` 生效。**

刷新目标与声明目标不是同一对时：

1. 返回值取被刷新模型的目录值（不带别的模型的声明）；
2. 写入模型目录磁盘缓存的条目也不带这些值（不被长期污染）。

落点两处，互为防线：

- `src/agentnodes/interfaces/api/routers/system.py::refresh_model_info` —— 不是同一对时**不传** `user_config`；
- `src/agentnodes/foundation/llm/model_catalog.py::ModelCatalog.refresh_async` —— 合并与落盘前再判一次（其它调用方 / 未来调用方的兜底）。

## 1. 现状实测

### 1.1 代码路径

| 环节 | 位置 | 行为 |
|---|---|---|
| 取刷新目标 | `src/agentnodes/interfaces/api/routers/system.py:338` | `provider = body.provider` / `model = body.model`（**请求体优先**） |
| 取声明 | `src/agentnodes/interfaces/api/routers/system.py:342` | `declared = LLMConfig.load()`（当前配置的模型 + 它的能力声明） |
| 合并 | `src/agentnodes/foundation/llm/model_catalog.py:567` | `_merge_user_on_fetched(user_config, fetched_info, provider, model)` 把 user_config 的四项覆盖到 fetched 值上 |
| 落盘 | `src/agentnodes/foundation/llm/model_catalog.py:574` | `cache[cache_key] = final.to_dict()` + `_write_cache(cache)` ⇒ **被污染的值进了磁盘缓存** |

### 1.2 症状

llm.json 为 model-a 声明 `model_context_tokens: 2000000`；POST body 指定 model-b ⇒ 返回值与磁盘缓存里 model-b 的窗口都是 2000000（应为 model-b 的目录值）。

### 1.3 对照组（同规则、无缺陷）

- `src/agentnodes/interfaces/api/app.py:458`：provider/model 与 user_config 出自同一次 `LLMConfig.load()` ⇒ 同一对。
- `src/agentnodes/interfaces/api/routers/system.py:286`：同上。

只有「body 指定别的模型」这一条会错配。

## 2. 改法

### 2.1 判据

**目录键相同即同一对**：`models_dev_id(provider) / model`。

新增 `model_catalog.user_config_targets(user_config, provider, model)`：

- 声明侧的一对取自 `user_config.provider` / `user_config.model`（那是**声明侧**，不是刷新目标）；
- 归一（`models_dev_id`）后与刷新目标相同 ⇒ 声明适用；不同 ⇒ 不适用；
- 拿不到声明侧（没有 provider / model）⇒ 不适用（无从判断就不套）。

### 2.2 两处落点

| # | 位置 | 改法 |
|---|---|---|
| 1 | `src/agentnodes/interfaces/api/routers/system.py:342` | 刷的不是声明侧那个模型 ⇒ 不把 `user_config` 传给目录层 |
| 2 | `src/agentnodes/foundation/llm/model_catalog.py:300` | 新增 `user_config_targets()`；`refresh_async` 合并前用同一条判据再判一次（`:567`）——不适用 ⇒ `final = fetched_info`（落盘的是 fetched 值，`:574`） |

### 2.3 明确不做

- 不改 ModelCatalog 的解析序（user_config → 内存缓存 → bundled TOML → 磁盘缓存 → fallback）—— 因此**不动** `get_info` 的 user_config 分支；
- 不改 `_merge_user_on_fetched` 的合并语义（同配时的合并结果逐字不变）；
- 不改 bundled 策展数据、磁盘缓存格式；
- 不改 `foundation/llm/config.py`（并行会话在途改动）；
- 不引入新配置来源（判据由 provider/model 推出，不需要「声明属于哪个模型」的新字段）。

## 3. 被否掉的替代方案

| 方案 | 否掉理由 |
|---|---|
| 只在 router 拦（不碰目录层） | 目录层是**合并与落盘**的唯一入口；换个调用方（直接刷别的模型）同样的错配会复现 |
| 落盘写 fetched、返回写 merged | 返回值仍是错配的窗口——错配从「缓存被污染」变成「接口返回错值」，没治本 |
| 落盘写 fetched、返回也写 fetched | 那就是本卡的方案；同配时用户的声明会失效 ⇒ 违反「同配仍生效」 |
| 把「声明属于哪个模型」记进 LLMConfig | 新的状态 / 新配置来源，超出本次范围（判据已能由 provider/model 推出） |

## 4. 回滚

- 主体：`src/agentnodes/interfaces/api/routers/system.py` + `src/agentnodes/foundation/llm/model_catalog.py` 两处小改 → `git revert` 即回滚；
- 测试与主体同 commit 落定（不留红测试，见 R-010）。

## 5. 实测数字（2026-12-08 回填）

| 项 | 实测 |
|---|---|
| 修复前（基线 HEAD `58d23ffd`，worktree 实测） | 当前配置为 model-a 声明 2,500,000 时，刷 `other-model` ⇒ 返回 context_tokens = **2,500,000**（别的模型的声明），**磁盘缓存条目同样是 2,500,000** |
| 修复后 · 刷别的模型 | 返回 context_tokens = **111,111** / max_output = **22,222**（被刷新模型的目录值）；磁盘缓存条目同样是 111,111 |
| 修复后 · 刷当前配置那个模型 | 返回 context_tokens = **2,500,000**（用户声明照旧生效，不回归） |
| 目录层兜底 | 直接 `refresh_async("openai", "other-model", user_config=cfg_for_model_a)` ⇒ 111,111，落盘 111,111 |
| 回归用例 | `tests/test_system_api.py` +2（错配不套用且缓存干净 / 同配仍套用）、`tests/test_model_catalog.py` +1（目录层兜底）；两文件 **29 passed** |
| 全量 pytest | **9741 passed / 185 skipped / 14 xfailed / 0 failed**（108.44s，`-n 12 --dist loadgroup`；较上一轮的 9738 多的 3 条即本次新增） |
| ruff | `src tests` 全绿 |
| 门禁 | `check_framework_numbers` / `check_cluster_counts` / `check_doc_links`（987 链接可达）/ `check_doc_code_refs`（1766 引用解析）/ `check_dangling_imports --layers`（上行 0 · 悬空 0）/ `check_semantics_placement`（20 条）/ `check_env_access` / `check_kernel_scc` / `check_logging_assembly` / `check_path_literals` / `check_no_relative_imports` / `check_tool_refs` / `check_kernel_nouns` / `check_capability_requires` / `gene_locus_inventory --check` 全绿 |
| 层体量（同步后实测） | L1 121 文件 / 23,287 行 · L2 51 / 11,980 · L3 240 / 58,616 · L4 67 / 13,216 · 合计 **479 文件 / 107,099 行** |

**与预计的差异**：无。判据按**目录键**归一（`models_dev_id`）而不是裸字符串比较——provider 别名（qwen→alibaba）与大小写差异因此不影响判定。

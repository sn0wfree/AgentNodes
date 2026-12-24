# 设计模式维度复用梳理（2026-12-10）

> **性质**：**现状测绘 + 判据**（承接 [code-factory-registry-reuse-20261210.md](./code-factory-registry-reuse-20261210.md)）。
> **基线**：commit `6b384931`（并行会话已落地，`src/` 干净）——测绘在 `.worktrees/pattern` 干净 worktree 上做。
> **范围**：前两轮之后的**第四个维度**——**设计模式**（Design Pattern）在本仓的落点与可借力处。
> **方法**：AST 实测（自建探针）+ **逐字实现体比对**（函数体归一化后哈希比对，非「形状相似」）。
> **行为不变**：本批只做实现收敛，**不改任何运行时语义**。

---

## 1. 当前基线

| 项 | 数值 |
|---|---|
| 层体量 | **480 文件 / 107,665 行**（L1 122/23,730 · L2 51/11,980 · L3 240/58,705 · L4 67/13,250） |
| 函数总数 | 3,965 |
| 工厂 / 注册表类 | **20** 个（类名以 `Factory` / `Registry` 结尾） |
| module 级 `register_*` 函数 | **41** 个 |
| 策略 / 判定器类 | 策略 5（bare/explorer/minimal/validator/react）· 判定器 12（`kernel/agent/policy/deciders.py`） |
| provider adapter | **9** 个（openai / deepseek / minimax / qwen / kimi / nvidia / siliconflow / fallback / channel 基类） |
| 通用基类 `Registry[T]` | **生产消费者 0**（承上一轮结论） |

---

## 2. 逐模式判定：哪些模式本仓已经用对了

### 2.1 策略（Strategy）——**已用对，不动** ✅

`kernel/agent/strategy/` 下 5 个策略 + 5 个工厂（`kernel/agent/strategy/factory.py:83` 起），
`kernel/agent/policy/deciders.py` 下 12 个判定器共享 `Decider` 协议。
**形态一致、各自独立**，没有「同一份实现抄多遍」的问题。

### 2.2 观察者（Observer）——**已用对，但有两套** ⚠️

| 位置 | 机制 | 用途 |
|---|---|---|
| `apps/goal/event_bus.py:38` `WorkflowEventBus` | `subscribe/unsubscribe/emit/clear` + 观察者异常隔离 | goal workflow 事件扇出（L2 业务域） |
| `kernel/session/state/event_store.py:94` `EventStore` | `publish/subscribe/emit/emit_limited` + 持久化 | session 事件存储与回放（L3 内核域） |

两者**不是同一件事**：前者是内存里的进程内扇出，后者带**持久化 + 回放 + fork + 投影**。
强行合并要把事件溯源塞进业务扇出器 ⇒ **不做**（与上一轮「12 个手搓注册表」的判断同源）。

### 2.3 空对象（Null Object）——**已用对** ✅

`kernel/agent/strategy/bare.py:65` / `:78` 的 `NoOpProgressStep` / `NoOpResilienceStep`、
`kernel/agent/prompt/builder.py:304` 的 `_NullBuilder`、
`foundation/llm/provider/fallback.py:20` 的 `FallbackAdapter` 都是标准空对象：
「不做事」比「到处写 if None」好。**保持现状**。

### 2.4 模板方法（Template Method）——**本批落地的模式** ✅

见 §3.1。

---

## 3. 本批实施（2 项，均为**逐字真重复**）

### 3.1 provider 层 DSML 过滤器 → 抽取**模板方法基类**

**实测**：`foundation/llm/provider/deepseek.py` 与 `foundation/llm/provider/siliconflow.py` 的
**6 个方法逐字相同**（函数体归一化后哈希一致）：

| 方法 | deepseek | siliconflow |
|---|---|---|
| `__init__` | 31 | 32 |
| `fix_delta` | 51 | 57 |
| `extract_thinking_from_delta` | 67 | 72 |
| `extract_thinking_from_message` | 77 | 82 |
| `sanitize_delta` | 83 | 88 |
| `sanitize_message` | 90 | 95 |

连渠道默认 `fallback_spec` 也逐字相同（thinking_fields=`reasoning_content` · include_usage · 4096 下限）。

**改法**：新增 `foundation/llm/provider/_dsml_adapter.py::DsmlFilteringAdapter(ChannelAdapter)`
（**模板方法**——基类定下「fix_delta → extract → sanitize」三步流水线与 DSML 跨 chunk 状态机），
两个渠道类改为继承它，**只保留各自的身份信息**：

| 类 | 保留 | 落地 |
|---|---|---|
| `DeepSeekAdapter` | name / default_base_url / default_model | `foundation/llm/provider/deepseek.py:23` |
| `SiliconFlowAdapter` | 同上 + `fallback_max_tokens = 16384` | `foundation/llm/provider/siliconflow.py:24` |

**为什么用继承而不是组合**：两个类本来**就都继承** `ChannelAdapter`（`foundation/llm/provider/channel.py:184`），
DSML 过滤是「渠道适配器的横切能力」⇒ 插在中间一层最自然，且**不新增任何 import 边**（同包内）。

**行为不变**：6 个方法体**逐字搬移**，无改写。既有回归用例
（`tests/test_provider_dsml.py`，含「其他 provider 不受影响」参数化用例）**未改一行即通过**
——实测 **240 passed / 2 skipped**。

### 3.2 `UserDB.count_users` / `user_count` → 别名收敛

`interfaces/api/user_db.py:199` 与 `:220` 两个方法**函数体逐字相同**
（`SELECT COUNT(*) FROM users`）。
⇒ `user_count()` 改为**转调** `count_users()`。

**两个名字都保留**：`system.py:310` 用 `user_count`、`admin_users.py:108` 用 `count_users`，
属**公开 API 面**，不是重复实现 ⇒ 收敛实现、保留名字。

---

## 4. 明确不做（附理由，避免以后重复讨论）

| 项 | 理由 |
|---|---|
| 把 `WorkflowEventBus` 与 `EventStore` 合并 | 前者进程内扇出、后者带持久化+回放+fork+投影 ⇒ 不是同一件事（§2.2） |
| 迁移 12 个手搓注册表到通用 `Registry[T]` | 各家要的**不是同一件事**（承上一轮 §2.2） |
| 合并 4 份 B 类时间戳（秒级+`Z`） | **上一轮已钉死**：事件 schema 的一部分，改动 = 数据迁移而非重构；且已有契约测试 `test_b_class_helper_stays_local` 钉住「原地不动」 |
| 合并 `evals/run_evals.py` 与 `run_evals_llm.py` 的 `_repo_root` | 逐字相同，但两者是**独立可执行脚本**（各自可能被单独拷走运行），跨脚本共享会引入包依赖；docstring 已写明「Keep in sync」 |
| 把 `openai_client._extract_error_code` 删掉 | 生产代码**零调用**（仅 2 个测试文件直接 import），但它是公开可测面的历史别名；删除属破坏性变更 ⇒ 本批只记录（§6） |
| 合并 `config_loader.with_user_yaml` / `with_workspace_yaml` | 归一化后形状相同但**字符串字面量不同**（`"user"` vs `"workspace"`）⇒ 不是逐字重复；且 `with_yaml_data(label, ...)` 已覆盖通用形态 |
| 合并 `settings.get_int` / `get_float` | 归一化后形状相同但**转换函数不同**（`int()` vs `float()`）⇒ 不是逐字重复 |
| 合并 `_verify_token` 两处（`api/middleware.py` / `api/routers/auth.py`） | 两者都只是**转调** `auth_tokens.verify_token` ⇒ 实现本就唯一，不是重复 |

---

## 5. 验收标准

| # | 断言 |
|---|---|
| B1 | DSML 过滤器的 6 个方法**实现体全仓唯一**（在 `foundation/llm/provider/_dsml_adapter.py`） |
| B2 | `DeepSeekAdapter` / `SiliconFlowAdapter` 都**继承** `DsmlFilteringAdapter`，且不再各自定义这 6 个方法 |
| B3 | 既有 `tests/test_provider_dsml.py` **未改一行**即全绿（含非 DSML provider 不受影响的回归） |
| B4 | `UserDB.count_users` 的实现体全仓唯一；`user_count` 为薄委托 |
| B5 | 两个 provider 的**公开导出与注册表条目不变**（`provider/__init__.py` 的 `__all__` 与 `_REGISTRY` 不动） |
| B6 | 全量 pytest 0 failed；`ruff check src` 干净；arch 门禁与 `check_doc_code_refs` 无新增漂移；架构图数字已按提交树回写 |
| B7 | 新增 `tests/test_design_pattern_consolidation.py`（8 用例）**AST 锁死** B1/B2/B4：DSML 实现唯一性、两个渠道类只继承不自带实现、`count_users` 唯一 + `user_count` 薄委托 |

**实测回填（2026-12-10）**：
- 全量 pytest：**9948 passed / 185 skipped / 13 xfailed / 0 failed**（`-n 12 --dist loadgroup`，112.01s）
- `ruff check src`：**All checks passed**
- 受影响子集（`test_scripts_arch.py + test_provider_dsml.py + test_user_db.py`）：**131 passed**
- 架构图 / 框架数字：已按**提交树口径**回写（架构图 + 框架 md + 框架 HTML 三处），复核全 [OK]
  —— 层体量 **482 文件 / 107,788 行**（L1 122/23,741 · L2 51/11,980 · L3 240/58,751 · **L4 69/13,316**）
- `scripts/batch_gate.cmd`：19 步中 **18 步全绿**；唯一 FAIL 是
  `docs/design/foundation-param-remaining-work-plan-20261210.md:36` 的行号漂移 ——
  **并行会话自己的未跟踪文件**（其 commit `76440fd8` 移动了 `loop/core.py` 的
  `_effective_compact_config` 607 → 642）。已在**纯净 HEAD worktree** 上复制该文件复现同一漂移 ⇒ 与本批无关。

---

## 6. 遗留（记录，不在本批处理）

- **`openai_client._extract_error_code` 是生产死代码**：与 `provider/base.py:163` 的
  `extract_error_code` **逐字相同**，但前者生产调用点 **0**（只有 `tests/test_llm_retry_logic.py` 与
  `tests/test_openai_client_helpers.py` 直接 import 它）⇒ 真实错误路径走的是
  `adapter.handle_error(status, body)`（`foundation/llm/openai_client.py:238`）。
  **删它要同时改 2 个测试文件** ⇒ 属破坏性变更，另行处置。
- **`interfaces/cli/commands/show.py:127` 的 `run_show` / `:134` 的 `run_pine` 与
  `interfaces/cli/interactive/main.py:163` 的 `_show_dispatch` / `:169` 的 `_pine_dispatch`
  逐字相同**（归一化后哈希一致），但两处**调用面不同**（前者是 slash-router 入口、后者进 `_DISPATCH` 表）
  ⇒ 是「同一逻辑的两个派发层」，不是重复实现；收敛会动公开入口 ⇒ **不做**。
- **`kernel/agent/policy/deciders.py` 的 12 个判定器共享 `Decider` 协议**——
  形态统一已是「策略模式」的正确形态，但**每个判定器的判定逻辑各不相同** ⇒ 无重复可收。

---

## 7. 本批与上一批的关系

本轮是**第四个维度**（设计模式），上一轮是**第三个维度**（代码工厂 / 注册表），
两批改动**同处一个工作树**，按 R-013「一批准一个 commit」应分两次提交：

| 批次 | 内容 |
|---|---|
| 批次 A（上一轮） | `KeyedLockMap`（锁映射 2 → 1）· `read_json_dict`（llm.json 读取 3 → 1，含 `isinstance` 行为修复）· `Registry.restricted()` 保留子类类型 |
| 批次 B（本轮） | `DsmlFilteringAdapter`（DSML 过滤器 2 → 1，模板方法）· `UserDB.user_count` 转调 `count_users` |

**两批共享**架构图 / 框架数字回写（层体量口径是全仓的，不按批拆分）⇒ 数字回写随**最后**一次提交落盘。

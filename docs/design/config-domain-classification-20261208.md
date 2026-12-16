---
title: 配置域值对象 class 化（2026-12-08）
type: 实施设计
status: 批次 1–5 已完成；`ConfigHub` facade 已施工（2026-12-13 · S6）
---

# 配置域值对象 class 化

> **裁决（2026-12-08）**：采用**方案乙 · 值对象 class 化**（**先行**），
> 承载该域的**全部参数与功能**；调用点统一为 `obj.method()`；
> 迁移按 **fan-in 从低到高**；旧模块级函数**彻底替换**（不保留转发）。
> **乙全部做完后再加一个「组合式 `ConfigHub`」作为唯一入口**（进程级单例）。
> —— 原提案里的「facade 直接继承所有域的类」经实测**否决**（理由见 §3.1），改用组合。

## 0. 为什么做

现状实测（2026-12-08）：

| 模块 | 当前形态 | 文件级 fan-in |
|---|---|---|
| `foundation/config/config_hub.py` | 3 个 frozen dataclass + `load_platform_config()` + `config_fingerprint()` | **2** |
| `foundation/compact_config.py` | `CompactConfig` dataclass + 4 个模块级 `effective_*` / `set_keep_all_override` | **10** |
| `foundation/llm/config.py` | `LLMConfig` dataclass（27 字段）+ `LLMConfig.load()` + **17 个模块级函数**（2026-12-09 实测，规格原写 15 漏算 2 个） | **22** |
| `foundation/config/paths.py` | 纯函数 `data_dir` / `llm_json_path` / `dotenv_path` / … | **20**（2026-12-11 批次 4 落地实测：src 20 文件 / **39 处函数调用** + 2 处常量引用；tests **12 文件 / 57 处**引用；规格原写 15） |
| `foundation/config/settings.py` | 纯函数 `get_*` + `ENV_TABLE` 全局字典 + 模块级告警去重集 | **50**（2026-12-10 实测：src 50 文件 / 92 处调用；规格原写 48） |

问题：**要拿到一个配置值，得知道「哪个模块、哪个函数名、哪种参数形式」** —— 四种形态混着。
用户诉求：**用 class 承载该层的所有参数和功能，一次 import class 来用**。

仓内已有 class 范式（本次对齐，不新造）：

- `foundation/llm/model_catalog.py::ModelCatalog` —— 「singleton-style class」+ 模块级便利函数 + `reset_cache_for_tests()`
- `foundation/llm/structured_output.py` —— 模块级单例 + `get_parser()`
- `foundation/config/config_loader.py::ConfigBuilder` —— 链式 builder（`with_*().build()`）

## 1. 目标形态

每个配置域一个类，**类同时承载参数与功能**：

| 域 | 类 | 承载的参数 | 承载的功能 |
|---|---|---|---|
| 平台侧 | `PlatformConfig` | `gateway` / `mailbox` 两节 | 装载（文件+env 分层）+ 校验 + 指纹 |
| 压缩 | `CompactConfig` | 23 字段 | 生效值解析（4 个 `effective_*`）+ 紧急开关读写 |
| LLM | `LLMConfig` | 27 字段 | `load()` + 覆盖 + 脱敏 |
| 路径 | `PathsConfig` | `PROFILES`（**留模块级**）+ 当前 profile（**调用时解析**，不绑实例） | 全部路径推导 |
| 环境 | `EnvConfig` | `ENV_TABLE` | 读取 + 旧名诊断 + 审计快照 |

**调用点统一形态**：

```python
# 旧：四种形态混着
from agentnodes.foundation.config import settings as _settings
from agentnodes.foundation.config import paths as _paths
from agentnodes.foundation.llm.config import LLMConfig
_settings.get_bool("AGENTNODES_COMPACT_KEEP_ALL")
_paths.data_dir()
LLMConfig.load()

# 新：一个域一个类，一次 import
from agentnodes.foundation.config.settings import EnvConfig
from agentnodes.foundation.config.paths import PathsConfig

env = EnvConfig.current()          # 共享实例：告警去重状态必须进程级唯一
env.get_bool("AGENTNODES_COMPACT_KEEP_ALL")
PathsConfig.current().data_dir()   # 共享实例：本域暂无实例状态，但入口唯一
```

> **偏离标注（2026-12-10 · 批次 5 落地时订正）**：本节原写的
> `from agentnodes.foundation.config import EnvConfig, PathsConfig`（以及 §3.2 的
> `ConfigHub`）**与本仓规则冲突**——`foundation/config/__init__.py` 明写
> 「本包不做 re-export」（R-014 / agent-dir-structuring-plan §3.3）。
> 实际用法一律指向具体子模块：
> `from agentnodes.foundation.config.settings import EnvConfig`。
> §3.2 的 facade 入口同理，应为 `agentnodes.foundation.config.hub`。
>
> **偏离标注（2026-12-11 · 批次 4 落地时订正）**：§1 示例原写
> `PathsConfig().data_dir()`（直接构造）——实际实现统一走**共享实例**
> `PathsConfig.current().data_dir()`（与 `EnvConfig.current()` 同一范式）。
> 两者行为等价（路径域无实例状态，每次调用重读 env），
> 但入口唯一更不易分裂语义。

## 2. 迁移批次（按 fan-in 从低到高）

| 批次 | 域 | fan-in | 动作 |
|---|---|---|---|
| **1** | `config_hub` | 2 | `load_platform_config()` → `PlatformConfig.load()` 类方法；`config_fingerprint()` → `PlatformConfig.fingerprint()` 实例方法 |
| **2** | `compact_config` | 10 | 4 个 `effective_*` → `CompactConfig` 的类方法/实例方法；`set/get_keep_all_override` → 实例状态 |
| **3** | `llm/config` | 22 | ✅ 已完成：**17 个**模块级函数 → `LLMConfig` 的类方法/实例方法（实测 17，规格原写 15） |
| **4** | `paths` | **20** | ✅ 已完成：**10 个**模块级纯函数 → `PathsConfig` **实例方法**；共享实例 `PathsConfig.current()`；**profile 不绑实例**（每次调用重读 env ⇒ 逐值一致）；常量（`PROFILES` 等）**留模块级**（fan-in 口径 = **src 文件数**；实测 20 文件 / 39 处函数调用 + 2 处常量引用；tests 12 文件 / 57 处引用） |
| **5** | `settings` | **50** | ✅ 已完成：**28 个**模块级函数（16 公开 + 12 私有）→ `EnvConfig` 实例方法；`_warned_legacy` / `_warned_unknown` 全局集 → **实例状态**（共享实例 `EnvConfig.current()`）；`reset_warnings()` → 实例方法；声明构造器 `_s`/`_i`/`_f`/`_b`/`_flag` → `Setting.of_*`（fan-in 口径 = **src 文件数**；实测 50 文件 / 92 处调用） |

**批次 1 先做**：fan-in 最低（2 个文件），改动面最小，用来验证范式与门禁适配。



1. **R-002 env 门禁**：`check_env_access.py` 现在扫「是否绕过 settings 直读 env」。
   `EnvConfig` 化之后读取入口变成 `EnvConfig.current().get_bool(...)`，**门禁规则要同步适配**（按 R-019 注入违规验证）。
   —— 批次 5 已落地：登记表改读 `EnvConfig.ENV_TABLE` / `EnvConfig.EXTERNAL_ENV_VARS`，
   错误文案与「修复方向」同步改成新入口；**豁免名单不变**（读取层仍在
   `foundation/config/settings.py`，未搬新模块）。
2. **告警去重状态**：`settings._warned_legacy` / `_warned_unknown` 是模块级全局集，
   class 化后变实例状态 ⇒ `reset_warnings()` 语义随之变（实例方法）。
   注意 `kernel/agent/prompt/governance.py` **另有一份同名** `reset_warnings()`，两边语义要对齐。
### 3.1 facade 形态：实测否决「直接继承」，改用**组合**

原提案：「先往乙方向改，然后再来一个 class **直接继承**所有乙方案中的 class」。
**实测（2026-12-08，`tmp/probe_inherit.py` / `tmp/probe_inherit2.py`）**：

| 实测项 | 直接继承 | 组合 |
|---|---|---|
| 字段是否丢失 | **会**：dataclass 只认 MRO 首个基类的 `__dataclass_fields__`，其余基类字段**静默丢弃**（实测 `Hub(EnvStub, PathsStub)` → fields 只剩 `['profile', 'env_table']`） | 不会 |
| `__post_init__` | **只跑 MRO 首个**（实测 `P1` 跑、`P2` 被遮蔽）⇒ 各域校验互相遮蔽 | 各自跑，互不干扰 |
| 同名字段 | **静默按 MRO 取第一个**（实测 `C().x = 1`，不报错） | 不可能撞（各域是独立属性） |
| 调用形态 | `hub.get_bool(...)` 扁平，域之间会撞名 | `hub.env.get_bool(...)` 带域前缀，永不撞 |
| 域内方法可见性 | 只有 MRO 首个基类的 | 全部 |

**字段名的巧合**：三个真实配置类的字段名**恰好不撞**（LLMConfig 27 + CompactConfig 23 + PlatformConfig 2 = 52，去重后仍是 52）⇒ 直接继承这次侥幸不丢字段。**但这是运气不是设计** —— 将来任一类加一个同名字段，冲突就静默发生。

**安全后果**：`GatewayConfig.__post_init__` 钉死 `workers == 1`（多 worker = mailbox 分裂）。直接继承时它位于 MRO 末尾，**当前顺序恰好仍能拦住** `Facade(workers=4)`；一旦基类顺序变化，护栏会静默失效 ⇒ 护栏不能靠 MRO 顺序碰巧对。

### 3.2 最终形态：组合式 `ConfigHub`（进程级单例）

> **落地（2026-12-13 · S6）**：本节已施工，落在 `src/agentnodes/foundation/config/hub.py`。
> **实际形态与初稿不同**：初稿是「frozen dataclass + 五个字段」，落地改成
> 「**属性 + 每次重新装载**」——dataclass 的字段**就是**缓存，与 §6 Q1
> 「不缓存 llm/compact」冲突（缓存 ⇒ admin 改完配置不生效，是明确回归）。

`````````python
class ConfigHub:
    """五域配置的统一入口（组合式，不是继承式）。"""

    @classmethod
    def current(cls) -> "ConfigHub":
        """进程级单例（对齐 ModelCatalog / get_parser() 既有范式）。"""
        ...

    @property
    def env(self) -> EnvConfig:          # 共享实例（告警去重集是进程级状态）
        ...
    @property
    def paths(self) -> PathsConfig:      # 共享实例（无实例状态）
        ...
    @property
    def llm(self) -> LLMConfig:          # 不缓存：每次重新 LLMConfig.load()
        ...
    @property
    def compact(self) -> CompactConfig:  # 不缓存：随一次新的 llm 装载得出
        ...
    @property
    def platform(self) -> PlatformConfig:  # 不缓存：每次重新 PlatformConfig.load()
        ...
`````````

**调用形态**（满足「一次性 import class 来使用」）：

`````````python
from agentnodes.foundation.config.hub import ConfigHub

hub = ConfigHub.current()
hub.env.get_bool("AGENTNODES_COMPACT_KEEP_ALL")
hub.paths.data_dir()
hub.llm.provider
hub.compact.summary_output_tokens
`````````

**import 路径**：走完整路径 `agentnodes.foundation.config.hub`，**不在
`foundation/config/__init__.py` 做 re-export**（R-014 的教训：re-export 会让
monkeypatch 静默失效；该包 `__init__.py` 明写「本包不做 re-export」）。

**缓存语义（硬约束）**：`hub.llm` / `hub.compact` / `hub.platform`
**每次取用都重新装载**——admin 端 `PUT /system/llm` 写完 llm.json 后必须
立即生效。只有 `hub.env` / `hub.paths` 走共享实例。

**`hub.compact` 是基线不是生效值**：行为轴 4 项的真值源在**基因域版本链**，
生效值由装配点解析（`kernel/agent/loop/core.py::_effective_compact_config`）
⇒ facade 拿不到，也不假装拿得到。

**为什么是进程级单例**：`EnvConfig` 的告警去重状态（`_warned_legacy` / `_warned_unknown`）在实例内共享，每次 new 会把它重置 ⇒ 同一个旧名会被反复告警。单例与仓内既有范式（`ModelCatalog` / `get_parser()`）一致。

### 3.3 硬约束（必须逐条满足）
3. **测试替身失效**：`monkeypatch.setattr(paths, "dotenv_path", ...)` 这类替身
   （实测 `tests/test_reload_user_dotenv.py:34`）在 class 化后必须改成打**类属性**
   `PathsConfig.dotenv_path`——打模块属性会**静默失效**（假绿），打实例属性则在
   monkeypatch 回滚后留残留在共享单例上。
4. **写入口唯一**：旧模块级函数**彻底删除**，不留转发（P5：两个可写入口 = 不算中枢化）。
5. **R-020**：删除动作排在该批次**末位** —— 先让新 class 全绿，再删旧函数，再复跑全量 + batch_gate。
6. **层方向**：全部在 foundation（L4），不改层依赖方向。

## 4. 每批次的验收

| 批次 | 验收 |
|---|---|
| 通用 | 该域的**旧模块级函数零残留**（grep 断言）+ 全部消费点改到 class + 全量 pytest 0 failed + batch_gate ALL GREEN + ruff 全过 |
| 1 | `PlatformConfig.load()` / `.fingerprint()` 可用；`load_platform_config` / `config_fingerprint` 全仓 0 命中 |
| 2 | `CompactConfig` 的生效值解析全部走类方法；紧急开关状态在实例内 |
| 3 | `LLMConfig` 的 15 个模块级函数全部有类内归属 |
| 4 | 路径推导走 `PathsConfig` 实例方法；profile **不绑实例**（每次调用重读 env，与迁移前逐值一致） |
| 5 | `EnvConfig` 化；`check_env_access.py` 适配新入口并通过注入验证 —— ✅ 批次 5 已完成（28 个模块级函数零残留 + 注入违规必红 + 豁免文件盲区仍不报） |

## 5. 不做

- 不引入第三方配置库（pydantic-settings 等）—— 手写声明表 + 类型转换足够。
- 不把构造参数并进 settings（`AgentLoop.__init__` 的参数是运行时对象，不是可序列化进程配置）。
- 不改外部生态约定的 env。
- 不在这一批里做 3b 的 M1–M3（真值源迁移）—— 两件事的边界不同，M1 要改 `compact show` 与装载层告警，class 化会动同一批文件。**顺序（2026-12-08 晚 · 讨论纪要裁决 12）**：**H1 → 批次 3（`llm/config`）→ M1 → M2 → M3 → 批次 4/5 → facade** —— 冲突点已核实只在批次 3（M1/M3 都改 `llm/config.py::_build_compact_config`，批次 3 把该函数归位类方法），故先做批次 3 消冲突，M1–M3 改类方法、不返工；不必等批次 4/5 与 facade 全部完成。

### 批次 1 · `config_hub`（✅ 已完成）

| 项 | 内容 |
|---|---|
| 改法 | `load_platform_config()` → `PlatformConfig.load()` 类方法；`config_fingerprint(config)` → `PlatformConfig.fingerprint()` 实例方法 |
| 删除 | 两个模块级函数**彻底删除**（全仓 0 命中） |
| src 消费点 | `kernel/gateway/gateway.py`（2 处）、`kernel/gateway/invariants.py`（2 处） |
| tests | `test_config_hub.py`、`test_orchestration_finishing_extended.py`、`test_r2_aging.py`、`test_e2_sensitive.py`（monkeypatch 改打类方法） |

### 批次 2 · `compact_config`（✅ 已完成）

| 项 | 内容 |
|---|---|
| 改法 | 5 个模块级函数收进 `CompactConfig`：`set_keep_all_override` / `get_keep_all_override` / `effective_keep_all` / `effective_goal_evidence_truncate_chars` / `effective_serialize_tool_max_chars` |
| 状态搬家 | 模块级 `_ADMIN_KEEP_ALL` → **`ClassVar` `CompactConfig._admin_keep_all`**（不进 dataclass 字段集） |
| 为什么用类方法 | 三个消费点拿到的 CompactConfig 可能**是 None**（llm.json 没有 `compact` 段）⇒ 生效值解析必须能处理「压根没有配置对象」 |
| 删除 | 5 个旧模块级函数**彻底删除** |
| src 消费点 | `kernel/session/service.py`（2）、`apps/chat/send_turn.py`、`kernel/agent/compact/core.py`（转发）、`interfaces/api/routers/admin.py`、`interfaces/api/routers/goal.py` |
| tests | `test_compact_keep_all_override.py`、`test_compact_safety.py`、`test_compact_config_wiring.py`、`test_compact_llm_json_wiring.py`、`test_admin_kill_switch.py` |

**批次 2 的一个真实回归（已修）**：`_admin_keep_all` 从模块全局搬进 `ClassVar` 后，
`importlib.reload` **不再清它**（旧实现靠 reload 重置模块全局，恰好掩盖了跨文件污染）
⇒ 同 worker 里上一个测试文件留下的 `True` 会漏进下一个文件。修法：`test_compact_safety.py`
的 `TestEnvVarKillSwitch` 加 autouse 隔离夹具（前后各复位一次）。**教训**：状态从模块全局
搬进实例/类状态后，原先靠 reload 隐式复位的那批测试必须补显式隔离。

### 批次 3 · `llm/config`（✅ 已完成 · 提交 `7a86e025`）

| 项 | 内容 |
|---|---|
| 改法 | **17 个模块级函数**（规格原写 15，2026-12-09 实测多出 `_build_provider_defaults` / `_bridge_env_override_fields`）全部归入 `LLMConfig`：**15 个 `@staticmethod`** + **2 个实例方法**（`resolve_max_tokens` / `apply_api_key` —— 本来就把 config 当首参） |
| 命名 | 去掉下划线前缀（类成员不再需要模块级私有约定）：`_resolve_bridge_path` → `LLMConfig.resolve_bridge_path`、`_build_compact_config` → `LLMConfig.build_compact_config`、… |
| 内部调用 | 一律 **`LLMConfig.xxx()` 类访问**（不是 `self.xxx()`）——静态方法无 self 绑定，类访问对「测试替身 monkeypatch 成普通函数」也成立 |
| 模块常量 | `PROVIDER_DEFAULTS` **留在模块级**（数据快照，不是功能）：由 `LLMConfig.provider_defaults()` 在 import 期构建一次，**取值时点与迁移前完全一致**（运行期 `register_provider` 不进快照 —— 行为零变化） |
| 不搬的 | `ENV_*` / `_DEFAULT_MAX_TOKENS` / `LLM_JSON_RUNTIME_DEFAULTS` 等**常量**留在模块级（配置域常量，与本批次「函数归位」是两件事） |
| 删除 | 17 个旧模块级函数**彻底删除**（AST 断言：`llm/config.py` 顶层 FunctionDef 数 == 0） |
| src 消费点 | `model_hub.py`（`_catalog_window`）、`openai_client.py`（`resolve_max_tokens`）、`config_audit.py`（`PROVIDER_DEFAULTS` 常量，不变）、`cli/commands/llm.py`（`_try_load_dotenv`）、`cli/commands/compact_show.py`（`find_llm_config_path`）、`cli/llm_config.py`（`find_llm_config_path`） |
| 顺带修 | `compact_show.py` 原先 `from ...config import find_llm_config_path, load_config` —— **`load_config` 全仓不存在**，ImportError 被 `except Exception` 吞掉 ⇒ `compact show` 永远显示默认值、读不到用户 llm.json。类化时改为 `LLMConfig.load()`（真读配置） |
| tests | `conftest.py`（`_try_load_dotenv` 替身改打类属性）、`test_llm_config.py`、`test_llm_config_dual_path.py`、`test_config_migrate_to_yaml.py`、`test_cli_llm_flags.py`、`test_llm_profiles.py`、`test_llm_quantnodes_bridge.py`、`test_system_llm_api.py`、`test_llm_max_tokens_auto.py`（替身对象从 `SimpleNamespace` 换成真 `LLMConfig`） |
| 零残留断言 | 新增 `tests/test_llm_config_class_migration.py`：AST 断言 `llm/config.py` **顶层无函数** + 17 个类成员齐备 |


### 批次 4 · `paths`（✅ 已完成 · 2026-12-11 · 分支 `feature/s4-paths-config`）

| 项 | 内容 |
|---|---|
| 改法 | **10 个模块级纯函数**全部归入 `PathsConfig`，且**都是实例方法**：`active_profile` / `data_dir` / `data_subdir` / `env_override` / `session_db_filename` / `llm_json_path` / `dotenv_path` / `display_data_dir` / `display_data_file` / `display_llm_json_path` |
| 共享实例 | **`PathsConfig.current()`**（进程级单例，对齐 `EnvConfig.current()` / `ModelCatalog` 范式）；本域**无实例状态**，每次调用重读 env ⇒ `PathsConfig()` 与 `current()` 行为等价，但入口统一走 `current()` |
| profile 不绑实例 | `active_profile()` / `data_dir()` 仍在**调用时**读 env（不缓存 profile 值）——施工计划 §6 Q4 的推荐口径，保证**零行为变化** |
| 常量留模块级 | `PROFILES` / `DEFAULT_PROFILE` / `PROFILE_ENV` / `PROFILE_ENV_LEGACY` / `LEGACY_DIRS` / `DataProfile` **不搬进类**（施工计划 §4.3 K5 裁决）：`PROFILES` 是**规则锚点**——R-005 规则文本钉的是「从 `foundation/config/paths.py::PROFILES` 取」，`check_path_literals.py` 的旧品牌字面量豁免名单也只认这一个文件；搬进类会让规则文本与门禁豁免名单同时漂移。批次 3 的 `PROVIDER_DEFAULTS` 同款处理 |
| 删除 | 10 个旧模块级函数**彻底删除**（AST 断言：`paths.py` 顶层 FunctionDef 数 == 0），不留转发壳 |
| src 消费点 | 20 个文件 / 39 处函数调用（另 2 处 `PROFILES` / `LEGACY_DIRS` 常量引用）→ 统一 `PathsConfig.current().xxx()`；**另发现规划文档漏列的 2 个根级消费者**：`install.py` / `install.sh`（安装期路径渲染） |
| tests 消费点 | **12 个文件 / 57 处**引用（规划文档写 8 文件 / 51 处——实测更高，已按实测订正） |
| 替身打点 | `tests/test_reload_user_dotenv.py` 的 monkeypatch 目标由模块级函数改为**类属性** `PathsConfig.dotenv_path`（打模块属性会静默失效 = 假绿；打实例属性则在回滚后残留在单例上） |
| 零残留断言 | 新增 `tests/test_paths_config_class_migration.py`：AST 断言 `paths.py` **顶层无函数** + 10 个能力齐备且是实例方法 + 全仓不再 import 旧入口 + 共享实例语义 + **替身有效性**（打类属性确实生效 / 打模块属性无效） |
| 零行为变化 | 与迁移前实现**逐值差分**：11 种环境态（默认 / 规范名 profile / 旧名 profile / `AGENTNODES_DATA_DIR` 覆盖 / `AGENTNODES_CHECKPOINTS_DIR` 覆盖 / 空白 profile / 未知 profile 抛错…）× 20 项能力 = **220 次比对，0 差异** |

### 批次 5 · `settings`（✅ 已完成 · 提交 `e6221f5d`）

| 项 | 内容 |
|---|---|
| 改法 | **28 个模块级函数**（16 公开 + 12 私有）全部归入 `EnvConfig`，且**都是实例方法**：读取面（`get` / `get_str` / `get_int` / `get_float` / `get_bool` / `is_set`）、诊断面（`known_names` / `unknown_env_vars` / `legacy_names` / `legacy_risk` / `legacy_usage` / `legacy_usage_summary` / `resolve_canonical` / `get_legacy` / `snapshot` / `reset_warnings`）、私有辅助（`_coerce` / `_default_of` / `_mask` / `_get_logger` / `_warn_legacy` / `_warn_unknown` / `_resolve`） |
| 声明构造器 | 模块级 `_s` / `_i` / `_f` / `_b` / `_flag` **不搬进 `EnvConfig`**——它们是**声明类型自己的工厂**，归位为 `Setting.of_str` / `of_int` / `of_float` / `of_bool` / `of_flag`（批次 5 要求「旧模块级函数彻底删除」，不能让它们以模块级函数残留） |
| 名册落点 | `ENV_TABLE` / `EXTERNAL_ENV_VARS` / `LEGACY_LIVE_ENVS` / `TEST_INFRA_ENV_VARS` 由模块级公开名改为 **`EnvConfig` 的 `ClassVar`**（唯一公开入口）；`Setting` / `LegacyUsage` 两个**类型**留在模块级（类型不是「功能」） |
| 共享实例 | **`EnvConfig.current()`**（进程级单例，对齐 `ModelCatalog` / `get_parser()` 范式）：告警去重集（`_warned_legacy` / `_warned_unknown`）是**实例状态**——各自 `EnvConfig()` 会让同一条旧名被反复告警（告警疲劳） |
| 删除 | 28 个旧模块级函数**彻底删除**（AST 断言：`settings.py` 顶层 FunctionDef 数 == 0），不留转发壳 |
| src 消费点 | 50 个文件 / 92 处调用点（含 `paths.py` 的惰性 import、`config_cmd.py` 的 `S.` 别名、`app.py` 的 `settings_mod`）→ 统一 `EnvConfig.current().get_xxx(...)` |
| 调用形态 | **不引入模块级实例别名**（`_env = EnvConfig.current()`）——`kernel/session/*` 的「顶层名字必须被垫片完整转出」不变式会因新增顶层名而红；改为调用点内联 `EnvConfig.current()` |
| 门禁适配 | `scripts/arch/check_env_access.py`：登记表改读 `EnvConfig.ENV_TABLE` / `EnvConfig.EXTERNAL_ENV_VARS`，错误文案与「修复方向」同步改成新入口；**豁免名单不变**（读取层仍在 `foundation/config/settings.py`，未搬新模块） |
| 零残留断言 | 新增 `tests/test_env_config_class_migration.py`：AST 断言 `settings.py` **顶层无函数** + 28 个能力都有归属 + 全仓不再 import 旧入口 + 共享实例语义（`current()` 同实例 / 去重集实例级） |
| 隔离夹具 | 批次 2 的坑（状态从模块全局搬进实例后 `importlib.reload` 不再复位 ⇒ 跨文件污染）：`tests/test_legacy_env_audit.py` 加 autouse 夹具，前后各复位一次共享实例的告警集 |
| 零行为变化 | 与迁移前实现**逐值差分**（71 条声明 × 4 种环境态 × 全部读取/诊断入口）——完全一致 |

## 7. 实测回填（批次 1–3、5）

| 项 | 实测 |
|---|---|
| 全量 pytest | **9819 passed / 185 skipped / 14 xfailed / 0 failed**（批次 3 落地后复跑） |
| 受影响测试 | 批次 1：50 passed；批次 2：67 + 35 passed；批次 3：268 passed / 2 skipped（9 个受影响文件）+ 零残留断言 38 passed |
| ruff | `ruff check src tests` 全过 |
| 门禁 | `batch_gate.cmd` **18 步 ALL GREEN**（含 `check_framework_numbers` / `sync_architecture_diagram` / `check_cluster_counts` / `check_doc_links` / `check_doc_code_refs`（1798 引用全解析）/ `check_dangling_imports --layers`（上行 0）/ `check_semantics_placement` / `check_env_access` 全绿） |
| 层体量（批次 3 落地后实测） | L1 121/23285 · L2 51/11980 · L3 240/58696 · L4 67/13210 · 合计 479/107171 |
| 层体量（M3 落地后实测 · 提交树口径） | L1 122/23730 · L2 51/11980 · L3 240/58705 · L4 67/13250 · 合计 **480/107665** |
| 全量 pytest（批次 5 落地后复跑） | **10013 passed / 190 skipped / 13 xfailed / 0 failed**（工作树 `feature/s3-env-config`；此前一次 10007 passed / 6 failed 的失败全部来自本批的两处返工：模块级实例别名破坏垫片不变式、体量数字未回填） |
| 受影响测试（批次 5） | 187 passed（settings / legacy_env_audit / env_config_class_migration / session_kernel_migration / m2a_quickfix / p0_fixes_regression / trace_env_registration） |
| 门禁（批次 5） | `check_env_access` **0 问题** + **注入违规必红**（非豁免文件直读已登记变量 ⇒ exit 1）+ **豁免文件盲区仍不报**（往 settings.py 塞直读探针 ⇒ 仍 0 问题）；`check_doc_code_refs` 1958 引用全解析；`check_doc_links` 1009 链接可达；`ruff check src scripts/arch` 全过 |
| 层体量（批次 5 落地后实测 · 提交树口径） | L1 122/23729 · L2 51/11980 · L3 240/58777 · L4 67/13323 · 合计 **480/107809**；跨层边 L1→L4 **87 → 86**（`app.py` 的两处 settings import 合并为一处 `config.settings`） |
| 全量 pytest（批次 4 落地后复跑） | **10081 passed / 190 skipped / 13 xfailed / 0 failed**（隔离工作树 `feature/s4-paths-config`，`-n 12 --dist loadgroup`）。首次复跑的 2 处失败是**体量数字未回填**（`test_scripts_arch.py::test_architecture_diagram_matches_code` / `::test_framework_numbers_real_repo_consistent`）——按门禁要求先提交 src 再回写数字，回写后即绿 |
| 受影响测试（批次 4） | 233 passed / 1 skipped（默认路径 / dotenv 重载 / 双路径 / CLI flags / 向导 / 模型目录 / proposal / 基因持久化 / admin kill switch / api 依赖与容器）+ 零残留断言 **46 passed** |
| 逐值差分（批次 4） | 11 种环境态 × 20 项能力 = **220 次比对，0 差异**（与 `HEAD~1` 的旧模块级函数实现逐项对照，含异常类型与消息） |
| 层体量（批次 4 落地后实测 · 提交树口径） | L1 122/23732 · L2 51/11983 · L3 240/58771 · L4 70/13512 · 合计 **483/107998**；跨层边数**不变**（L1→L4 88）——模块别名 import 改为具体子模块 import 不改变层归属 |

**批次 3 的两处实测偏差（已按实测订正，不迁就旧文档）**：
1. 规格写「15 个模块级函数」，实测 **17 个**（漏算 `_build_provider_defaults` /
   `_bridge_env_override_fields`）—— §2 批次表与本节均已改为 17。
2. 批次 3 改了 `src/` 行数 ⇒ 层体量数字整体漂移（479 文件不变 / 107142 → 107171 行）。
   按 `check_framework_numbers --write` + `sync_architecture_diagram --write` 回写，
   簇内计数由 `check_cluster_counts` 复核一致。



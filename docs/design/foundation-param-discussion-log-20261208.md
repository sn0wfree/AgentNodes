---
title: foundation 参数三层体系 · 讨论纪要与裁决台账（2026-12-08）
type: 讨论纪要 / 决策台账
status: 15 条裁决已定；施工顺序见裁决 12；H1 产出点口径见裁决 15；**class 化批次 3、M1、M2 已施工（2026-12-09）**；**M3 已施工（2026-12-10，提交 `6b384931`）**；**class 化批次 5 已施工（提交 `e6221f5d`）、批次 4 已施工（2026-12-11，分支 `feature/s4-paths-config`）**；`ConfigHub` facade 已施工（2026-12-13 · S6）
---

# foundation 参数三层体系 · 讨论纪要与裁决台账

> 本文汇总 2026-12-07 ～ 2026-12-08 的**全部讨论与裁决**，供后续讨论续接。
> **性质**：纪要 + 台账，不是实施规格 —— 实施规格在下列文档里：
>
> - 三层体系与归属：`docs/design/foundation-param-layers-20261207.md`（+ 展示页 `docs/foundation-param-layers-20261207.html`）
> - 3b 真值源与 M1–M3：`docs/design/compact-config-truth-source-20261208.md`
> - 配置域 class 化：`docs/design/config-domain-classification-20261208.md`

---

## 1. 一句话现状

foundation 的三层配置已按**作用域**分成三层（宿主/平台侧 · Agent 运行侧 · gene 层）；
> **口径更新（2026-12-25 批 0）**：实时盘点以 `tests/baselines/config_layers.json` 为唯一口径，
> 当前快照 **147 项** = platform **103** · agent **39** · gene **5**（ENV 84 / LLM 27 / Compact 23 /
> Platform 9 / MCP 2 / 资产 schema 1 / 静态预算 1）；相对此前复核 143 项新增 MCP 顶层键 2 项、
> 治理 frontmatter `paths:` 资产字段 1 项、`DEFAULT_SESSION_BUDGET` 1 项。下文裁决 11/13 与 §3
> 的 85 / 40 / 4 / 129 为 2026-12-08 时点历史口径，已按快照口径更新 §3。
**CompactConfig 的真值源归属已拍板为「分轴」**；基因层热更新的边界已写进契约（G-1 第 6 款）；
配置域正在从「模块级函数」向「值对象 class」迁移（批次 1–5 已完成）。

---

## 2. 裁决台账（15 条，全部已定）

| # | 议题 | 裁决 | 状态 |
|---|---|---|---|
| 1 | 第三层命名 | **gene 层（基因域）** | ✅ 已落地 |
| 2 | 导入契约 | **G-1 六条款**（2026-12-08 增第 6 款） | ✅ 已落地 |
| 3 | CompactConfig 真值源归属 | **分轴**：行为轴 4 项归 gene，资源/预算/测量/护栏轴 19 项归宿主 | ✅ M3 已施工（2026-12-10，提交 `6b384931`；M1 / M2 ✅）|
| 4 | 正文资产归属 | 与代码分层**正交，不占层编号** | ✅ 已落地 |
| 5 | 平台侧下沉 | `config_hub.py` + `PlatformConfig` → foundation | ✅ 已落地 |
| 6 | 3b 的交接方式 | **甲 · 显式一次性迁移**（装配期全程只读） | ✅ M2 已施工 |
| 7 | 告警强度 | **warning + `compact show` 标注生效值来源** | ✅ M1 已施工 |
| 8 | 3c 排期 | **整个 3c 先做**（H2/H3 已落地，H1 后置） | ✅ 部分落地 |
| 9 | 体量数字漂移 | 并行窗口 **warn**，提交前 **strict** | ⏸ 存卡 `6720fb25` |
| 10 | 配置域 class 化 | **乙（值对象 class 化）+ 组合式 `ConfigHub`** | 🔄 批次 1–3 完成，4–5 待施工 |
| 11 | 三域项数与物理位置 | 容器不计项 → 宿主 **85** / 运行 **40** / gene **+4**，合计 **129**；§2 物理位置改标「L4 声明 + L3/L2 消费」 | ✅ 文档已回填（三层文档 §1.3 / §2：85 + 40 + 基因域 4 = 129） |
| 12 | 施工顺序（3c / class 化 / M1–M3） | **C**：H1 → class 化批次 3 → M1 → M2 → M3 → 批次 4/5 → facade（冲突点先消：M1/M3 与批次 3 都改 `llm/config.py::_build_compact_config`） | 🔄 H1 ✅ → 批次 3 ✅ → M1 ✅ → M2 ✅ → M3 ✅（2026-12-10）→ 批次 4/5 ⏸ → facade ⏸ |
| 13 | 废弃键告警档位 + 调用级字段归属 | 废弃键（7 个资源轴运行期忽略字段）：**装载层 warning + `compact show` 标注**；`model` / `provider` 移入 Agent 运行域（38→40，宿主 87→85） | ✅ M1 已施工（提交 `6f75165b`）+ 文档已回填 |
| 14 | M2 缓解手段 | **文字警告**（命令输出说明本次迁移的 workspace + 其余需各自显式迁移）；枚举能力另立卡 `0678ad01` | ✅ M2 已施工；枚举卡 `0678ad01` **✅ 已施工**（2026-12-12 · 施工项 S5：独立只读命令 `agentnodes gene compaction-status`） |
| 15 | H1 的 CompactConfig 产出点 | **A · 装配点名副其实**：`_effective_compact_config` 改为消费 `assemble()` 的结果 ⇒ 单一入口 + 结构化冻结（`AssembledHarness.compact_config` 即生效值、与 loop 同源；`version_id` 随它走） | ✅ 已施工（`loop/core.py` 消费 `assemble()` 的结果；`AssembledHarness` 在 `kernel/agent/factory/harness_resolver.py`） |

---

## 3. 三层配置体系

| 层 | 谁配 | 生效边界 | 载体 | 项数 |
|---|---|---|---|---|
| **宿主 / 平台侧** | 部署者 | 进程级 | `llm.json` + env + admin API | **103**（54 env + 19 LLMConfig 调用级 + 9 PlatformConfig + 19 资源轴 + 2 MCP 顶层键） |
| **Agent 运行侧** | 框架 / 调用方 | 装配级 + 请求级覆盖 | `llm.json` + per-turn 覆盖（`model_hub.resolve`） | **39**（30 env + 8 LLMConfig〔`max_iterations` / `agent_max_iterations` / `model` / `provider` + 4 模型能力〕+ 1 静态默认预算） |
| **gene 层（基因域）** | RSI 提案 + 版本链 | 装配级（热更新已天然成立） | genome 版本链 → `resolve_harness` | 30 locus + 2 结构块 + **5**（4 行为轴 + 1 资产字段） |

**三层不是都启动期固定**（实测）：宿主/平台侧 = 进程级；Agent 运行侧 = 装配级 + 请求级；
gene 层 = **装配级热更新已天然成立**（`resolve_harness` 每次读 `get_active_genome()` 当前版本链）。

---

## 4. 3b：CompactConfig 真值源（本轮核心讨论）

### 4.1 两个方案

- **方案 A（gene 侧唯一真值源）**：llm.json 的 `compact` 段降级为 seed，生效值只由基因域版本链给出。
- **方案 B（宿主侧唯一真值源）**：生效值只来自 llm.json；gene 侧对 compaction 只提案不改生效。

### 4.2 为什么不选纯 A / 纯 B

| | 理由 |
|---|---|
| ✗ 纯 A | gene 侧现只放行 **4 项**。切 23 项要么扩提案面（=让 RSI 改预算，违反分轴裁决），要么靠 seed 把 19 项灌进去（=两个可写入口，P5 不算中枢化） |
| ✗ 纯 B | 砍掉「提案 → 生效值」通道，RSI 对 compaction 只剩建议权；而宿主侧能力并不比现在强（仍是手改 JSON + typo 静默丢弃） |

### 4.3 采纳：分轴真值源

| 轴 | 字段 | 真值源 |
|---|---|---|
| **行为轴** | `tail_turns` / `preserve_recent_tokens` / `quality_decay` / `summary_template`（4 项） | **gene 侧唯一**；llm.json 降级为 seed，迁移后旧键退役 |
| **资源 / 预算 / 测量 / 护栏轴** | 其余 19 项 | **宿主侧唯一**（llm.json + env + admin） |
| **紧急开关** | `keep_all` | **宿主侧**（env ∨ admin，只做加法） |

### 4.4 迁移三步（每步独立可回滚）

| 步 | 做什么 | 硬约束 |
|---|---|---|
| **M1** | 未知键显式告警 + 标注 7 个「写了也不生效」字段 + `compact show` 标来源 + 修 llm.json 路径文案 | 未知键**不被采用** |
| **M2** | 新建 `gene` CLI 命名空间 → `agentnodes gene migrate-compaction`，把行为轴 4 项写进**当前 workspace** 的基因域初始版本并记审计 | **只迁当前 workspace**；**装配期全程只读**；无 workspace 须明确拒绝 |
| **M3** | 行为轴旧键在 llm.json 退役 | 判定放**装载层**（能指名具体键）；资源轴不动 | ✅ 已施工（2026-12-10） |

**已知取舍**：M2 只迁当前 workspace ⇒ 多 workspace 部署下**未迁移**的 workspace 在 M3 之后
**回落到 dataclass 默认行为轴值**（`tail_turns=2` 等），**不再**从 llm.json 直供 —— 这是
M3 的一次性可见变化（llm.json 里的旧值被忽略并告警）。迁移命令输出会提示这一点。

---

## 5. 3c：gene 层热更新边界（已落地）

**契约 G-1 第 6 款**（2026-12-08 补入）：

> 生效边界 = 装配边界 —— 第 2 条的「一次」指**一次装配内**一次，不是进程一次。
> 版本链升版后，**下一个装配点**自动读到新值；**迭代内不做热更新**（破坏可复现性，
> 且违反第 2 条）。生效版本必须可观测（`version_id`）—— 否则「这次跑的是哪一版基因」
> 无法回答，热更新等于不可归因。

| 项 | 内容 | 状态 |
|---|---|---|
| **H1** | 装配点显式化（`harness_resolver.assemble()`） | ✅ 已落地（口径 A，2026-12-09；`harness_resolver.py::assemble()` 是生效 CompactConfig 的唯一产出点） |
| **H2** | `EffectiveHarnessConfig.version_id` | ✅ 已落地 + 6 项测试 |
| **H3** | 契约增第 6 款 | ✅ 已落地 |

---

## 6. 配置域 class 化

### 6.1 目标形态

> 用 class 承载该层的**所有参数和功能**，一次性 import class 来使用。

每个配置域一个类：

| 域 | 类 | 参数 | 功能 |
|---|---|---|---|
| 平台侧 | `PlatformConfig` | `gateway` / `mailbox` | 装载 + 校验 + 指纹 |
| 压缩 | `CompactConfig` | 23 字段 | 生效值解析 + 紧急开关 |
| LLM | `LLMConfig` | 27 字段 | `load()` + 覆盖 + 脱敏 |
| 路径 | `PathsConfig` | `PROFILES`（留模块级）+ profile（调用时解析） | 路径推导 |
| 环境 | `EnvConfig` | `ENV_TABLE` | 读取 + 旧名诊断 + 审计快照 |

末尾加**组合式 `ConfigHub`** 作为唯一入口（进程级单例）：

`````````python
from agentnodes.foundation.config.hub import ConfigHub

hub = ConfigHub.current()
hub.env.get_bool("AGENTNODES_COMPACT_KEEP_ALL")
hub.paths.data_dir()
hub.llm.provider
hub.compact.summary_output_tokens
`````````

**import 路径订正（2026-12-13 · S6 施工）**：初稿写的是
`from agentnodes.foundation.config import ConfigHub`，**违反本仓既有规则**——
`foundation/config/__init__.py` 明写「本包不做 re-export」（R-014 的教训：
re-export 会让 monkeypatch 静默失效）。**落地路径是
`agentnodes.foundation.config.hub`**（新模块 `foundation/config/hub.py`）。

**取值语义**：`hub.llm` / `hub.compact` / `hub.platform` 每次取用都
**重新装载**（不缓存）——admin 端 `PUT /system/llm` 写完 llm.json 后必须
立即生效；只有 `hub.env` / `hub.paths` 走进程级共享实例
（`EnvConfig` 的告警去重集是进程级状态）。`hub.compact` 是**基线**不是
生效值（行为轴 4 项的真值源在基因域版本链）。

### 6.2 facade 为什么用组合而不是直接继承（实测否决）

原提案是「直接继承所有乙方案的类」。实测（`tmp/probe_inherit.py` / `tmp/probe_inherit2.py`）：

| 实测项 | 直接继承 | 组合 |
|---|---|---|
| 字段是否丢失 | **会** —— dataclass 只认 MRO 首个基类的 `__dataclass_fields__`，其余基类字段**静默丢弃**（实测 `Hub(EnvStub, PathsStub)` → fields 只剩 `['profile', 'env_table']`） | 不会 |
| `__post_init__` | **只跑 MRO 首个**（实测 P1 跑、P2 被遮蔽）⇒ 各域校验互相遮蔽 | 各自跑 |
| 同名字段 | **静默按 MRO 取第一个**（实测 `C().x = 1`，不报错） | 不可能撞 |
| 调用形态 | `hub.get_bool(...)` 扁平，域之间会撞名 | `hub.env.get_bool(...)` 带域前缀 |

**安全后果**：`GatewayConfig.__post_init__` 钉死 `workers == 1`（多 worker = mailbox 分裂）。
直接继承时它落在 MRO 末尾，**当前顺序恰好**仍能拦住 `Facade(workers=4)`；一旦基类顺序变化，
护栏静默失效 ⇒ 护栏不能靠 MRO 顺序碰巧对。

**字段名的巧合**：三个真实配置类的字段名**恰好不撞**（27 + 23 + 2 = 52，去重后仍 52）
⇒ 直接继承这次侥幸不丢字段。**但这是运气不是设计**。

### 6.3 批次进度（按 fan-in 从低到高）

| 批次 | 域 | fan-in | 状态 |
|---|---|---|---|
| 1 | `config_hub` | 2 | ✅ `PlatformConfig.load()` / `.fingerprint()`；旧函数彻底删除 |
| 2 | `compact_config` | 10 | ✅ 5 个函数收进 `CompactConfig`；`_ADMIN_KEEP_ALL` → `ClassVar` |
| 3 | `llm/config` | 22 | ✅ **17 个**模块级函数归位（实测 17，规格原写 15 漏算 2 个）；`LLMConfig` 类成员 22 个 |
| 4 | `paths` | 20 | ✅ **10 个**模块级纯函数归位 `PathsConfig` 实例方法；共享实例 `PathsConfig.current()`；profile **不绑实例**（调用时读 env）；常量留模块级（实测 src 20 文件 / 39 处函数调用 + 2 处常量引用；tests 12 文件 / 57 处引用） |
| 5 | `settings` | 50 | ✅ **28 个**模块级函数归位 `EnvConfig` 实例方法；告警状态搬实例（共享实例 `EnvConfig.current()`）；`check_env_access.py` 门禁适配（实测 50 文件 / 92 处调用） |

---

## 7. 已落地的两张卡

| 卡 | 内容 | 结果 |
|---|---|---|
| `24f6e718` | 两个「声明可配却没接线」的字段 | ✅ `serialize_tool_max_chars` → kernel L4 序列化截断；`goal_evidence_truncate_chars` → goal 事件证据截断 |
| `cc2052ee` | kernel 侧 `keep_all` 影子量与真值源分歧 | ✅ 镜像 `_KEEP_ALL_COMPACTIONS_OVERRIDE` 删除（写入口唯一，全仓无残留，静态守卫锁住） |

---

## 8. 待办清单

### 8.1 施工项（按依赖顺序）

| # | 事项 | 阻塞 | 状态 |
|---|---|---|---|
| 1 | **H1**（装配点显式化） | ✅ 无阻塞（原 4 个在途文件 2026-12-08 已全部入库） | ✅ 已落地（2026-12-09） |
| 2 | class 化批次 3（`llm/config`） | 先做以消掉与 M1/M3 的冲突（都改 `_build_compact_config`） | ✅ 已落地（17 个函数） |
| 3 | **M1**（宿主侧盲区：未知键告警 ✅ 已落地 + 废弃键 warning + `compact show` 标来源） | 依赖 2（改类方法而非模块级函数） | ✅ 已落地（2026-12-09） |
| 4 | **M2**（一次性迁移） | 依赖 3 | ✅ 已落地（2026-12-09） |
| 5 | **M3**（旧键退役） | 依赖 4 | ✅ 已落地（2026-12-10，提交 `6b384931`） |
| 6 | class 化批次 4（`paths`） | — | ✅ 已落地（2026-12-11，10 个模块级纯函数 → `PathsConfig` 实例方法；实测 fan-in 20 文件 / 39 处函数调用 + 2 处常量引用；tests 12 文件 / 57 处引用） |
| 7 | class 化批次 5（`settings`） | 含 env 门禁适配 | ✅ 已落地（提交 `e6221f5d`，28 个模块级函数 → `EnvConfig` 实例方法） |
| 8 | `ConfigHub` 组合式 facade | 依赖批次 3–5 全部完成 | ⏳ 前置已满足（批次 1–5 全部完成），待启动 |

### 8.2 存卡（等你启动）

| 卡 | 内容 | 状态（2026-12-08 晚复核） |
|---|---|---|
| `3d2700be` | llm.json `compact` 段未知键静默丢弃（M1 的内容） | ✅ **已落地**（提交 `97c5ded9`，`config.py:511`）⇒ 可 dismiss |
| `d79deb12` | `core.py` 零引用重复常量 `_TOOL_OUTPUT_MAX_CHARS` | ⏸ **仍在**（`kernel/agent/compact/core.py:333`，仍零引用；2026-12-08 复核） |
| `6720fb25` | 体量数字门禁加 `--strict` 开关（并行窗口 warn / 提交前 strict） | ⏸ 仍有效 |
| `c6460a22` | 簇内计数门禁只检查不修，仓内无写回工具 | ⏸ 仍有效 |
| `0b357388` | `foundation-param-layers` 页面的体量数字无门禁覆盖 | ⏸ 仍有效（`check_framework_numbers.py` 只钉框架 md + 框架 html） |
| `01244613` | onboard 路径档位与 .env 显示不一致（并行会话在途问题） | ✅ **已覆盖**（onboard 的 llm.json 与 .env 已同源，`onboard.py:122-136`）⇒ 可 dismiss |
| `0678ad01` | workspace 枚举能力（裁决 14 另立） | ✅ **已施工**（2026-12-12 · 施工项 S5：独立只读命令 `agentnodes gene compaction-status`；零写状态；判定口径见 `compact-config-truth-source` §7.4 / §7.8） |

---

## 9. 本轮实测数字（2026-12-08 批次口径）

> 本节为 2026-12-08 批次口径；M1 / M2 施工后的当前树数字见 `compact-config-truth-source-20261208.md` §6.6。

| 项 | 实测 |
|---|---|
| 全量 pytest | **9729 passed / 185 skipped / 14 xfailed / 0 failed** |
| 受影响测试 | 批次 1：50 passed；批次 2：67 + 35 passed |
| ruff | `ruff check src tests` 全过 |
| 门禁 | 全部全绿（详见各设计文档 §6.2 / §7） |
| 层体量 | L1 121/23265 · L2 51/11980 · L3 240/58616 · L4 67/13121 · 合计 479/106982 |

---

## 10. 2026-12-08 晚 · 四项补充裁决与回填

> 承接 §2 台账的裁决 11–14。本节只记结论与回填位置；四项的实测证据与被否选项在本次讨论中逐条给出。

| # | 议题 | 结论 | 回填位置 |
|---|---|---|---|
| 11 | 三域项数与物理位置 | 容器不计项 → 宿主 **85** / 运行 **40** / gene **+4**，合计 **129**（130 → 129 的差额是 `compact_config` 容器字段的重复计数）；§2 物理位置改标「L4 声明 + L3/L2 消费」 | 三层文档 §0 / §1.3 / §2 + 页面图 1 |
| 12 | 施工顺序 | **C**：H1 → class 化批次 3 → M1 → M2 → M3 → 批次 4/5 → facade。冲突点已核实：M1 与 M3 都要改 `llm/config.py::_build_compact_config`，而批次 3 正是把 LLMConfig 的 15 个模块级函数（含该函数）归位类方法 | 三层文档 §7、`compact-config-truth-source` §4.6、`config-domain-classification` §5 |
| 13 | 废弃键告警 + 调用级字段归属 | 废弃键（7 个资源轴运行期忽略字段）：装载层 **warning** + `compact show` 标注；`model` / `provider` 移入 Agent 运行域（38→40，宿主 87→85）。实测：客户端只对 `model` / `temperature` / `top_p` / `max_tokens` 支持 per-request 覆盖，其中只有 `model`（+`provider`，经 `model_hub`）有生产调用方。**`max_tokens` 留宿主域（请求预算 ≠ 模型能力）**：换模型后沿用旧模型的派生值，实际请求值由 `resolve_max_tokens` 每请求以重解析后的 `model_max_output_tokens` 为 ceiling 夹取（`openai_client.py:168-169` / `config.py:767`） | `compact-config-truth-source` §4.7 裁决 ④ / §4.8 M1；本纪要 §3 表；**三层文档 §1.3 已补口径说明** |
| 14 | M2 缓解手段 | 文字警告（命令输出说明本次迁移的 workspace + 其余需各自显式迁移）；枚举另立卡 `0678ad01`。实测：无枚举能力（全仓零命中）、进程只绑一个 workspace ⇒ 文档原写的「同一进程内不同 workspace」不成立，真实后果是**不同进程之间**（2026-12-12 更新：枚举能力已施工，见 §8.2 卡 `0678ad01`） | `compact-config-truth-source` §4.7 / §4.8；存卡表 §8.2 |
| 15 | H1 的 CompactConfig 产出点 | **A**：装配点单一入口 + 结构化冻结。优劣已对比——A 结构上不可能分叉、`version_id` 与 compact 覆盖同源，但要把 `assemble()` 从「传了才覆盖」改成「总是产出生效值」，并重排 `AgentLoop.__init__` 的时序（3a 的 8 条测试锚点跟着移）；B 零回归面但装配点仍非唯一入口（冻结靠纪律不靠结构）。**用户选 A** | 三层文档 §11.3 H1 行 + §4.3 C1 |
| 16 | class 化批次 3 的两处实测偏差 + 顺带修的隐藏缺陷 | **① 函数数**：规格写「15 个模块级函数」，实测 **17 个**（漏算 `_build_provider_defaults` / `_bridge_env_override_fields`）⇒ 规格与三层文档均按实测改为 17。**② `PROVIDER_DEFAULTS` 归属**：留在**模块级**（数据快照不是功能），由 `LLMConfig._build_provider_defaults()` 在 import 期构建 ⇒ **取值时点与迁移前完全一致**（运行期 `register_provider` 不进快照，行为零变化）；`ENV_*` / `_DEFAULT_MAX_TOKENS` 等常量同理留模块级。**③ 顺带修**：`interfaces/cli/commands/compact_show.py` 原先 import 的 `load_config` **全仓不存在**（无任何 `def load_config`），ImportError 被同函数 `except Exception` 吞掉 ⇒ `compact show` 永远显示默认值、读不到用户 llm.json；类化时改为 `LLMConfig.load()` | `config-domain-classification` §2 批次表 / §7 实测回填；三层文档 §7 施工顺序 |

**本轮回填的文档**：三层设计文档（§0 速览、§1.3 合计、§2 三域终稿表、§4.1 过期「待拍板」段、§7 施工顺序、§12 标题与导语）、`compact-config-truth-source-20261208.md`（§4.6 顺序、§4.7 裁决 ④ 告警档位、§4.7/§4.8 后果表述）、`config-domain-classification-20261208.md`（§5 顺序）、展示页（图 1 三域项数与构成）。

**本轮实测（2026-12-08 晚）**：全量 pytest **9745 passed / 185 skipped / 14 xfailed / 0 failed**；`ruff check src tests` 全过；batch_gate 18 步 ALL GREEN；层体量 L1 121/23287 · L2 51/11980 · L3 240/58616 · L4 67/13216 · 合计 **479 / 107099**。

**后续一轮实测（2026-12-09 · H1 + class 化批次 3 落地）**：全量 pytest **9819 passed / 185 skipped / 14 xfailed / 0 failed**；`ruff check src tests` 全过；batch_gate 18 步 ALL GREEN；层体量 L1 121/23285 · L2 51/11980 · L3 240/58696 · L4 67/13210 · 合计 **479 / 107171**（批次 3 改了 `src/` 行数 ⇒ 数字按实测回写，未迁就旧值）。

**再一轮实测（2026-12-10 · M3 落地）**：M3 提交 `6b384931`（amend 前提交号 `801da0e7` 已被取代）；M3 目标测试 **65 passed**；全量 pytest **9943 passed / 185 skipped / 14 xfailed / 0 failed**（Python 3.13，`-n 12 --dist loadgroup`）；层体量 L1 122/23730 · L2 51/11980 · L3 240/58705 · L4 67/13250 · 合计 **480 / 107665**（提交树口径，M3 改了 `src/` 行数 ⇒ 数字按实测回写）；跨层边 L1→L4 **87**（`compact_show` → `foundation.llm.config` 新增 1 条）。



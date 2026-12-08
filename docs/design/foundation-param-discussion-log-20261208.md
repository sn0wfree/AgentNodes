---
title: foundation 参数三层体系 · 讨论纪要与裁决台账（2026-12-08）
type: 讨论纪要 / 决策台账
status: 10 条裁决已定；M1–M3 与 class 化批次 3–5 待施工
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

foundation 的 130 项配置已按**作用域**分成三层（宿主/平台侧 · Agent 运行侧 · gene 层）；
**CompactConfig 的真值源归属已拍板为「分轴」**；基因层热更新的边界已写进契约（G-1 第 6 款）；
配置域正在从「模块级函数」向「值对象 class」迁移（批次 1–2 已完成）。

---

## 2. 裁决台账（10 条，全部已定）

| # | 议题 | 裁决 | 状态 |
|---|---|---|---|
| 1 | 第三层命名 | **gene 层（基因域）** | ✅ 已落地 |
| 2 | 导入契约 | **G-1 六条款**（2026-12-08 增第 6 款） | ✅ 已落地 |
| 3 | CompactConfig 真值源归属 | **分轴**：行为轴 4 项归 gene，资源/预算/测量/护栏轴 19 项归宿主 | ⏸ M1–M3 待施工 |
| 4 | 正文资产归属 | 与代码分层**正交，不占层编号** | ✅ 已落地 |
| 5 | 平台侧下沉 | `config_hub.py` + `PlatformConfig` → foundation | ✅ 已落地 |
| 6 | 3b 的交接方式 | **甲 · 显式一次性迁移**（装配期全程只读） | ⏸ M2 待施工 |
| 7 | 告警强度 | **warning + `compact show` 标注生效值来源** | ⏸ M1 待施工 |
| 8 | 3c 排期 | **整个 3c 先做**（H2/H3 已落地，H1 后置） | ✅ 部分落地 |
| 9 | 体量数字漂移 | 并行窗口 **warn**，提交前 **strict** | ⏸ 存卡 `6720fb25` |
| 10 | 配置域 class 化 | **乙（值对象 class 化）+ 组合式 `ConfigHub`** | 🔄 批次 1–2 完成，3–5 待施工 |

---

## 3. 三层配置体系

| 层 | 谁配 | 生效边界 | 载体 | 项数 |
|---|---|---|---|---|
| **宿主 / 平台侧** | 部署者 | 进程级 | `llm.json` + env + admin API | 68 |
| **Agent 运行侧** | 框架 / 调用方 | 装配级 + 请求级覆盖 | `CompactConfig` 实例 | 58（含 CompactConfig 23） |
| **gene 层（基因域）** | RSI 提案 + 版本链 | 装配级（热更新已天然成立） | genome 版本链 → `resolve_harness` | 30 locus + 2 结构块 |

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
| **M3** | 行为轴旧键在 llm.json 退役 | 判定放**装载层**（能指名具体键）；资源轴不动 |

**已知取舍**：只迁当前 workspace ⇒ 多 workspace 部署下未迁移的 workspace 仍从 llm.json 直供，
**同进程内不同 workspace 的压缩行为可能不同**（迁移命令输出须列出未迁移的 workspace）。

---

## 5. 3c：gene 层热更新边界（已落地）

**契约 G-1 第 6 款**（2026-12-08 补入）：

> 生效边界 = 装配边界 —— 第 2 条的「一次」指**一次装配内**一次，不是进程一次。
> 版本链升版后，**下一个装配点**自动读到新值；**迭代内不做热更新**（破坏可复现性，
> 且违反第 2 条）。生效版本必须可观测（`version_id`）—— 否则「这次跑的是哪一版基因」
> 无法回答，热更新等于不可归因。

| 项 | 内容 | 状态 |
|---|---|---|
| **H1** | 装配点显式化（`harness_resolver.assemble()`） | ⏸ 后置：4 个目标文件在并行会话在途改动中 |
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
| 路径 | `PathsConfig` | `PROFILES` + profile | 路径推导 |
| 环境 | `EnvConfig` | `ENV_TABLE` | 读取 + 旧名诊断 + 审计快照 |

末尾加**组合式 `ConfigHub`** 作为唯一入口（进程级单例）：

```python
from agentnodes.foundation.config import ConfigHub

hub = ConfigHub.current()
hub.env.get_bool("AGENTNODES_COMPACT_KEEP_ALL")
hub.paths.data_dir()
hub.llm.provider
hub.compact.tail_turns
```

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
| 3 | `llm/config` | 22 | ⏸ 15 个模块级函数归位；`llm/config.py` 在并行会话在途改动中 |
| 4 | `paths` | 15 | ⏸ profile 绑实例 |
| 5 | `settings` | 48 | ⏸ **最重**：48 个调用点 + `check_env_access.py` 门禁适配 + 告警状态搬实例 |

---

## 7. 已落地的两张卡

| 卡 | 内容 | 结果 |
|---|---|---|
| `24f6e718` | 两个「声明可配却没接线」的字段 | ✅ `serialize_tool_max_chars` → kernel L4 序列化截断；`goal_evidence_truncate_chars` → goal 事件证据截断 |
| `cc2052ee` | kernel 侧 `keep_all` 影子量与真值源分歧 | ✅ 镜像 `_KEEP_ALL_COMPACTIONS_OVERRIDE` 删除（写入口唯一，全仓无残留，静态守卫锁住） |

---

## 8. 待办清单

### 8.1 施工项（按依赖顺序）

| # | 事项 | 阻塞 |
|---|---|---|
| 1 | class 化批次 3（`llm/config`） | 与并行会话在途改动重叠 |
| 2 | class 化批次 4（`paths`） | — |
| 3 | class 化批次 5（`settings`） | 含 env 门禁适配 |
| 4 | `ConfigHub` 组合式 facade | 依赖 1–5 全部完成 |
| 5 | M1（宿主侧盲区） | class 化会动同一批文件 ⇒ 排在 class 化之后 |
| 6 | M2（一次性迁移） | 依赖 M1 |
| 7 | M3（旧键退役） | 依赖 M2 |

### 8.2 存卡（等你启动）

| 卡 | 内容 |
|---|---|
| `3d2700be` | llm.json `compact` 段未知键静默丢弃（M1 的内容） |
| `d79deb12` | `core.py` 零引用重复常量 `_TOOL_OUTPUT_MAX_CHARS` |
| `6720fb25` | 体量数字门禁加 `--strict` 开关（并行窗口 warn / 提交前 strict） |
| `c6460a22` | 簇内计数门禁只检查不修，仓内无写回工具 |
| `0b357388` | `foundation-param-layers` 页面的体量数字无门禁覆盖 |
| `01244613` | onboard 路径档位与 .env 显示不一致（并行会话在途问题） |

---

## 9. 本轮实测数字

| 项 | 实测 |
|---|---|
| 全量 pytest | **9729 passed / 185 skipped / 14 xfailed / 0 failed** |
| 受影响测试 | 批次 1：50 passed；批次 2：67 + 35 passed |
| ruff | `ruff check src tests` 全过 |
| 门禁 | 全部全绿（详见各设计文档 §6.2 / §7） |
| 层体量 | L1 121/23265 · L2 51/11980 · L3 240/58616 · L4 67/13121 · 合计 479/106982 |


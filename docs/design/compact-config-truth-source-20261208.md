---
title: CompactConfig 真值源归属与字段接线（2026-12-08）
type: 实施设计 + 决策记录
status: 3b 已拍板「分轴 + 显式一次性迁移 + warning+show 告警」（2026-12-08）；M1–M3 未施工
---

# CompactConfig 真值源归属与字段接线

> 性质：**实施设计**（两张已启动卡的改法与验收）+ **决策记录**（3b 真值源归属）。
> **2026-12-08 裁决：3b 走「分轴真值源」**（§4.3）——行为轴 4 项归 gene 侧，资源/预算/测量/护栏轴 19 项归宿主侧。
> 迁移三步（M1→M2→M3，§4.4）**尚未施工**；M1 的告警强度与 M2 的冲突判据仍待定（§4.5）。

## 0. 本文档要回答

1. 两个「声明可配却没接线」的字段怎么接、接完怎么验收（卡 `24f6e718`）。
2. kernel 侧 `keep_all` 影子量与生产真值源的分歧怎么消（卡 `cc2052ee`）。
3. CompactConfig 的真值源该放 gene 侧还是宿主侧（3b，**待拍板**）。

## 1. 现状实测

### 1.1 CompactConfig 的形状（2026-12-08 实测）

| 项 | 实测值 |
|---|---|
| 字段总数 | **23**（`dataclasses.fields(CompactConfig)`） |
| gene 侧可提案（行为轴） | **4**：`tail_turns` / `preserve_recent_tokens` / `quality_decay` / `summary_template` |
| 运行期被忽略（`RUNTIME_IGNORED_FIELDS`） | **7**（接线后；接线前 9） |
| 生产消费点（`keep_all`） | **3**：`apps/chat/send_turn.py:538`、`kernel/session/service.py:1064`、`kernel/session/service.py:1659` |

字段轴归属（2026-12-07 裁决「compaction 按字段分轴」）：

- **行为轴**（4 项）：改它 = 改「agent 记得什么、怎么取舍」⇒ 归 gene 侧，可提案。
- **资源 / 预算 / 测量 / 护栏轴**（其余 19 项）：与 Tier0 `budget` 同族 ⇒ 归 Agent 运行侧，gene 提案面不得进入。

### 1.2 两个「声明可配却没接线」的字段

| 字段 | 声明处 | 接线前状态 | 接线后 |
|---|---|---|---|
| `serialize_tool_max_chars` | `foundation/compact_config.py:74`（默认 2000） | **零消费点**：`_serialize_message` 吃模块常量 `TOOL_OUTPUT_MAX_CHARS=2000`（`kernel/agent/compact/core.py:241`） | L4 序列化截断长度取自配置（`core.py::_llm_summarize_v2` 两处调用点） |
| `goal_evidence_truncate_chars` | `foundation/compact_config.py:106`（默认 100） | **零消费点**：`apps/goal/events.py` 硬编码 100，唯一调用方 `interfaces/api/routers/goal.py` 不传参 | 目标事件证据截断长度取自 llm.json `compact` 段 |

配套：`foundation/compact_config.py::CompactConfig.effective_goal_evidence_truncate_chars(config)` 收「有没有 `compact` 段」这一处判空，与 `CompactConfig.effective_keep_all` 同款形态（2026-12-08 class 化后这两个生效值解析已是类方法）。

### 1.3 `keep_all` 影子量分歧（**接线前实测**，2026-12-08 已修，见 §3）

```
kernel/agent/compact/core.py:110  _KEEP_ALL_COMPACTIONS_OVERRIDE = settings.get_bool('AGENTNODES_COMPACT_KEEP_ALL')   # import 时快照
kernel/agent/compact/core.py:171  def set_keep_all_override(enabled): ... _KEEP_ALL_COMPACTIONS_OVERRIDE = enabled   # 只写
```

| 场景 | kernel 镜像 | foundation 真值 | 生产生效值 |
|---|---|---|---|
| env=1，admin 未动 | True（若 env 在 import 后设置 ⇒ **False**） | True | True |
| env=1，admin `enabled=false` | **False**（admin 写入覆盖了镜像） | **True**（env ∨ admin） | **True** |

分歧根因：**镜像是 import 时快照 + admin 写入值**，而真值是「env 实时读 ∨ admin 运行期状态」。env 在 import 之后设置、或 admin 关掉时，镜像与真值就分叉。

判定：生产判定（3 个消费点）全部读 `foundation.compact_config.CompactConfig.effective_keep_all()`，**生产无分歧**；分叉的是镜像本身，而它被 **7 处既有测试断言锁死**（`tests/test_admin_kill_switch.py:97,235,237`；`tests/test_compact_safety.py:149,162,175,188`）⇒ 测试锁住了一个错误的量。

### 1.4 宿主侧 `compact` 段的写入口

- 装载：`foundation/llm/config.py::_build_compact_config`（llm.json → `LLMConfig.compact_config`）。
- **写入口：仅手改 llm.json**。实测 `src/agentnodes/interfaces/cli` 全目录只有 `compact show`（只读展示），`onboard.py` / `config_cmd.py` / `quantnodes_bridge.py` / `llm.py` 对 `compact` 段 **0 命中**。
- **未知键静默丢弃**：`_build_compact_config` 只取 `valid_fields` 交集，多余键既不报错也不告警 ⇒ typo（实测 `threshhold_tokens`）= 静默失效。

## 2. 卡 `24f6e718`：两个字段接线

### 2.1 改法

**`serialize_tool_max_chars` → kernel L4 序列化截断**

- `kernel/agent/compact/core.py::_llm_summarize_v2`：两处 `_serialize_message(m)` ⇒ 传 `tool_max_chars=config.serialize_tool_max_chars`。
- `getattr` 兜底 `TOOL_OUTPUT_MAX_CHARS`：`compact_config` 在测试里可能是鸭子类型替身（`SimpleNamespace`）。
- 不改 `_serialize_message` 的默认参数：它是**无配置时的兜底值**，且默认值与 dataclass 默认同值（2000）⇒ 接线前后行为逐字一致。

**`goal_evidence_truncate_chars` → goal 事件证据截断**

- `interfaces/api/routers/goal.py::_emit_goal_updated`：经 API 层既有构造入口 `routers/chat.py::_build_llm_config()` 取 `LLMConfig` ⇒ `CompactConfig.effective_goal_evidence_truncate_chars(cfg.compact_config)` ⇒ 传入 `build_goal_updated_payload(truncate_chars=...)`。
- `apps/goal/events.py` 不读配置、只按给定长度截断（apps=L2 只做「按给定长度截断」，配置读取留在 L1/L4）。
- `_build_llm_config()` 的既有语义：load 失败返回 `None` ⇒ `CompactConfig.effective_goal_evidence_truncate_chars(None)` 回落 dataclass 默认 100 ⇒ **行为与接线前一致**。

### 2.2 回滚

- 字段接线：还原两处调用点 + 还原 router 调用 ⇒ 回到「配置字段不生效」的原状（无数据迁移、无落盘状态）。
- `effective_goal_evidence_truncate_chars`：纯新增（2026-12-08 class 化后为 `CompactConfig.effective_goal_evidence_truncate_chars` 类方法），删除即可。

### 2.3 明确不做

- 不改 `CompactConfig` 的字段集合（23 项不变）。
- 不把这两个字段纳入 gene 可提案面（它们属测量/预算轴，提案改了也不该生效）。
- 不给 llm.json 未知键告警（另议，见 §4）。

## 3. 卡 `cc2052ee`：`keep_all` 影子量

### 3.1 改法

真值源已在 `foundation/compact_config.py`（L4），三个生产消费点已统一读 `CompactConfig.effective_keep_all()`。本卡只做一件事：**删掉 kernel 侧那份会与真值分叉的镜像**，并把锁死镜像的测试断言改到真值源上。

- `kernel/agent/compact/core.py`：删除 `_KEEP_ALL_COMPACTIONS_OVERRIDE`（定义 + `set_keep_all_override` 里的写入）。
- `kernel/agent/compact/core.py::set_keep_all_override` 改为 **foundation 的转发**（不再持有自己的状态）⇒ 公开 API 不变，写入口唯一。
- `foundation/compact_config.py::set_keep_all_override` 承担 warning 日志（原在 kernel 侧）⇒ 观测能力不丢。
- 测试：`tests/test_admin_kill_switch.py`（3 处）、`tests/test_compact_safety.py`（4 处）改为断言**真值源的绝对值**（`CompactConfig.get_keep_all_override()` / `CompactConfig.effective_keep_all(...)`），不再断言 import 时快照。
- 新增静态守卫：全仓（`src/` + `tests/`）不得再出现 `_KEEP_ALL_COMPACTIONS_OVERRIDE` ⇒ R-015 第 4 项「审计能力可独立发现还有人在依赖它」。

### 3.2 为什么可以删（R-015 四项）

| 条件 | 状态 |
|---|---|
| ① 规范已定 | 真值源 = foundation `compact_config.py`（L4），语义与来源已在 `docs/design/compaction-history-filter.md` 写明 |
| ② 接线已完成 | 3 个生产消费点全部读 `CompactConfig.effective_keep_all()`；`tests/test_compact_keep_all_override.py` 已按**绝对值**覆盖 3 个消费点 |
| ③ 完整测试 | 新增静态守卫 + 既有 7 处断言改到真值源 |
| ④ 审计能力 | 静态守卫测试（独立于被删对象） |

### 3.3 工序（R-020：删除排末位）

1. 先补两字段接线 + 全部测试绿（全量 pytest + batch_gate）。
2. 再删镜像 + 改断言 + 加静态守卫。
3. 删完重跑全量 + batch_gate。

## 4. 3b：真值源放 gene 侧还是宿主侧（**待拍板，本轮只讨论**）

### 4.1 两个方案

**方案 A —— gene 侧为唯一真值源**：llm.json 的 `compact` 段降级为 **seed**（首次装载时写进基因域版本链），此后生效值只由基因域版本链给出；llm.json 里的值与生效值不一致时**显式告警**。

**方案 B —— 宿主侧为唯一真值源**：生效值只来自 llm.json（+ env + admin 紧急开关）；gene 侧对 compaction **只提案不改生效**，提案落地为「建议」而非「生效值」。

### 4.2 对比（按实测证据）

| 维度 | 方案 A（gene 侧真值） | 方案 B（宿主侧真值） |
|---|---|---|
| 可写入口 | 宿主手改 llm.json + 基因域版本链（两个）⇒ 需 seed/告警规则消歧 | 只有手改 llm.json + 3 个紧急开关（env/admin/字段） |
| 热更新 | **已天然成立**：装配边界读 `get_active_genome()` 当前版本链 | 进程级固定（llm.json 改完要重启或重建装配） |
| 可回滚 / 可审计 | **有**：版本链含 activate/deactivate/落盘/按 workspace 分槽 | 只有 git 手工回滚 + 文件备份，无运行期审计 |
| 提案闸门 | **有**：提案层拒未知字段与 `RUNTIME_IGNORED_FIELDS`，消费侧再过滤一次 | 不适用（提案不改生效值） |
| typo 风险 | 高（手改 llm.json 且未知键静默丢弃）⇒ 需补告警 | **同高**（宿主侧就是手改 JSON，且现在无 CLI 写入口） |
| 覆盖面 | gene 侧现只放行**行为轴 4 项**，其余 19 项要么扩提案面、要么走 seed | 23 项全覆盖，零迁移成本 |
| 部署者控制力 | 弱（部署者改 llm.json 不再直接生效，只作 seed） | **强**（部署者说了算） |

### 4.3 推荐（✅ 2026-12-08 已采纳）

**推荐「分轴真值源」，不是二选一**：

| 轴 | 真值源 | 理由 |
|---|---|---|
| **行为轴 4 项** | **gene 侧唯一真值源**；llm.json 里的这 4 项**迁移后退役**（读到即告警、不参与判定） | 这 4 项是「agent 记得什么、怎么取舍」——正是 RSI 该改的；gene 侧已有版本链/回滚/审计/提案闸门，而宿主侧只有手改 JSON |
| **资源 / 预算 / 测量 / 护栏轴 19 项** | **宿主侧唯一真值源**（llm.json + env + admin） | 与 Tier0 `budget` 同族，预算类不该由提案面控制；且 gene 侧现无覆盖这 19 项的提案面，一次切会丢能力 |
| **紧急开关**（`keep_all`） | **宿主侧**（env ∨ admin，只做加法） | 部署级/事故级旋钮，不能由进化链改写 |

**为什么不是纯方案 A**：gene 侧现只放行 4 个字段，把 23 个字段的真值源一次切到 gene 侧，要么扩提案面（等于让提案改预算，违反分轴裁决），要么靠一次性迁移把 19 个字段「灌进去」——那就既不是单一真值源，又多一个写入口（P5：两个可写入口 = 不算中枢化）。

**为什么不是纯方案 B**：gene 侧提案要真能改生效值，就得有一条「提案 → 生效值」的通道；方案 B 把这条通道砍掉，RSI 对 compaction 只剩 4 个字段的「建议权」，进化链的价值被削掉一半，而宿主侧的能力并不比现在强（仍是手改 JSON + typo 静默丢弃）。

**推荐方案的额外前提**：宿主侧手改 llm.json 的 typo 静默丢弃必须先堵上（未知键告警），否则「宿主侧是资源轴真值源」= 部署者写错字而无人知晓。

### 4.5 已拍板的两个子决定（2026-12-08）

| 议题 | 裁决 | 被否决的选项与理由 |
|---|---|---|
| **B · 行为轴怎么从 llm.json 交接出去** | **甲：显式一次性迁移** —— 迁移命令把行为轴 4 项写进基因域初始版本并留审计；完成后这 4 个键在 llm.json 退役 | ✗ 隐式 seed 建链：把写操作塞进装配期（实测 `set_active_genome` 只在 `interfaces/gateway_wiring.py:215`、`interfaces/rsi_wiring.py:95/101/582/587` 调用，`resolve` 路径只读），且多 worker 会重复建链、还要额外回答「seed 与版本链谁赢」<br>✗ 直接废弃：老值静默失效，对已部署实例是破坏性的<br>✗ gene 优先 + 兼容兜底：两个源长期共存，与分轴初衷相反 |
| **C · 告警强度** | **warning + `compact show` 标注生效值来源** | ✗ 仅 `logger.warning`：需翻日志才发现<br>✗ 启动硬失败：违反 G-1 第 4 条（失败降级、不抛错） |

> **甲的核心收益**：同一个键在任何时刻只从一个源读 ⇒ 「冲突判据」这个问题不存在，不需要 seed 快照、不需要比对哈希、不会有告警疲劳。
### 4.6 排期与流程裁决（2026-12-08）

| 议题 | 裁决 | 落地要点 |
|---|---|---|
| **D · 3c 排期** | **整个 3c（H1/H2/H3）先做，再 M1–M3** | 3c 是 M1–M3 的前置：H2 提供 `version_id`（M2/M3 验收要用）、H1 让「一次装配」可命名（迁移后断言「同一装配内冻结」）、H3 把生效边界写进契约 |
| **E · 体量数字漂移** | **并行窗口降为 warn，提交前硬校** | 门禁加 strict 开关：默认 warn（打印漂移但不失败），`batch_gate` 打开 strict ⇒ 提交前仍是硬门禁。理由：并行会话每改一次 `src/` 文档就滞后，warn 保留可见性、不把真实滞后变成噪声阻塞 |
| **F · llm.json 路径文案** | **并入 M1** | M1 本就要改 `compact show` 与配置装载文案，一并修 `~/.quantnodes/llm.json` → `~/.agentnodes/llm.json`（实测默认路径） |

**施工顺序（已定）**：3c（H2 → H1 → H3）→ M1 → M2 → M3。每步独立可回滚、独立跑全量。
### 4.7 M1–M3 施工细则裁决（2026-12-08）

| 议题 | 裁决 | 落地要点 |
|---|---|---|
| **M2 迁移命令落点** | **新建 `gene` 命名空间** | `agentnodes gene migrate-compaction`。仓内实测**无任何 `gene` CLI**（`interfaces/cli/__init__.py` 对 `gene` 零命中），现有子命令为 `session`/`skills`/`swarm`/`mcp`/`compact`/`api`/`webui`/`serve` ⇒ 本次新开命名空间 |
| **M2 迁移的 workspace 范围** | **只迁当前 workspace** | `build_genome_store(workspace)` 有 workspace 时落盘 `<workspace>/.quantnodes/genome/`，无 workspace 时**退化为纯内存**（测试路径）；llm.json 是**全局单份**。只迁当前 workspace ⇒ 其余 workspace 保持旧行为（仍读写 llm.json），**workspace 间行为不一致是已知取舍**，须在命令输出与文档中写明 |
| **M3 退役判定层次** | **装载层拦** | 放 `foundation/llm/config.py::_build_compact_config` —— 装载时就知道该键不在管辖范围，告警能**指名具体键**；构造层（`foundation/compact_config.py`）不知道键来源，只能笼统说「已被基因域接管」 |
| **资源轴 7 个「写了也不生效」字段** | **M1 里标注为已废弃**（不删字段） | 实测：资源轴 19 项中有 **7 项**在 `RUNTIME_IGNORED_FIELDS`（`microcompact_ratio` / `hard_truncate_ratio` / `microcompact_tool_result_chars` / `tool_truncate_chars` / `collapse_keep_recent` / `enable_incremental_summary` / `harness_task_signature`）⇒ **资源轴实际只有 12 项是活的**。M1 在 `compact show` 里标出「该字段运行期不读」，让部署者知道写了没用 |

**M2 只迁当前 workspace 的后果**（须在施工时写进命令输出）：多 workspace 部署下，未迁移的 workspace 仍从 llm.json 直供行为轴 4 项，迁移过的 workspace 从版本链取 ⇒ **同一进程内不同 workspace 的压缩行为可能不同**。缓解手段：迁移命令输出里列出「本次未迁移的 workspace」；后续若需一致性，另起一张卡做「枚举并逐个迁移」（仓内现无「列出所有 workspace」的现成能力）。
### 4.8 M1–M3 施工顺序与验收（2026-12-08 定）

| 步 | 做什么 | 关键约束 | 验收 |
|---|---|---|---|
| **M1** | ① `foundation/llm/config.py::_build_compact_config` 对 `compact` 段**未知键**显式告警（含键名）；② 装载层标注**资源轴 7 个运行期忽略字段**（`RUNTIME_IGNORED_FIELDS`）为「已废弃，运行期不读」；③ `compact show` 标注每项生效值来源；④ 顺带修 llm.json 路径文案（`~/.quantnodes/` → `~/.agentnodes/`，实测默认路径） | 未知键**不被采用**（不静默丢弃） | 注入一个 typo 键 ⇒ 告警出现且值不生效；正常配置零告警；7 个废弃字段在 show 里可辨 |
| **M2** | 新建 **`gene` 命名空间**（`agentnodes gene migrate-compaction`），把 llm.json `compact` 段的**行为轴 4 项**写进**当前 workspace** 的基因域初始版本，并记审计（来源文件 + 迁移时间 + 迁移了哪些键） | **只迁当前 workspace**；**装配期全程只读**（不在 `resolve` 路径上写状态）；无 workspace ⇒ 退化为纯内存，命令须明确拒绝并说明原因 | 迁移后 4 项生效值 == 迁移前 llm.json 值；重复执行不产生重复版本；`set_active_genome` 调用点仍只在 wiring 层 |
| **M3** | 行为轴 4 项在 llm.json `compact` 段**退役** | 判定放**装载层**（`_build_compact_config`），告警能指名具体键；资源轴 19 项**不动** | 改 llm.json 行为轴 ⇒ 告警 + 生效值不变；改资源轴 ⇒ 生效值变 |

**已知取舍（写入命令输出与文档）**：

- **只迁当前 workspace** ⇒ 多 workspace 部署下，未迁移的 workspace 仍从 llm.json 直供行为轴 4 项 ⇒ 同一进程内不同 workspace 的压缩行为可能不同。迁移命令输出须列出「本次未迁移的 workspace」；后续若需一致性，另起一张卡做「枚举并逐个迁移」（仓内现无「列出所有 workspace」的现成能力）。
- **M3 退役后** llm.json 里残留的行为轴键会被告警，但**文件里仍然留着**（不自动删用户的文件）⇒ 需要人工清理，命令输出里应给出清理提示。
- **7 个废弃字段只标注不删**（§4.7 裁决 ④）⇒ `CompactConfig` 字段集合仍是 23 个，不变。




### 4.4 迁移边界（已采纳分轴方案；分三步，每步独立可回滚）

| 步 | 做什么 | 验收 | 回滚 |
|---|---|---|---|
| **M1** | **堵宿主侧盲区**：llm.json `compact` 段未知键显式告警（含 key 名）；`compact show` 标注每项生效值来源（默认值 / 基因域版本链 / llm.json 直供） | 注入一个 typo 键 ⇒ 告警出现且该值不被采用；正常配置零告警 | 删告警分支 |
| **M2** | **一次性迁移**：新增显式迁移入口，把 llm.json `compact` 段的**行为轴 4 项**写进基因域初始版本，并记审计（来源文件 + 迁移时间 + 迁移了哪些键）。**装配期全程只读**——不在 `resolve` 路径上写任何状态 | 迁移后 4 项生效值 == 迁移前的 llm.json 值；装配期零写操作（`set_active_genome` 调用点仍在 wiring 层）；重复执行不产生重复版本 | 删除迁移入口；基因域回到迁移前版本 |
| **M3** | **旧键退役**：行为轴 4 项在 llm.json 的 `compact` 段退役——读到即告警「已迁往基因域，此值被忽略」，不参与任何判定；资源轴 19 项**不动** | 改 llm.json 行为轴 ⇒ 告警 + 生效值不变；改资源轴 ⇒ 生效值变（宿主侧仍是真值源） | 恢复「行为轴也可由 llm.json 直供」的兼容期（带告警） |

**M1–M3 都不碰**：资源轴 19 项的真值源、紧急开关语义、「装配边界 = 生效边界」这条热更新边界、CompactConfig 的 23 个字段集合。

**M2 的硬约束**：迁移是**显式动作**，不是装配期副作用。装配期（`resolve_harness` → `skill_memory.resolve`）必须保持只读——这是现有形态，不是新增限制。

**代价**：M1 多一处告警路径（要接 `config_audit` 的既有告警通道）；M2 需要一条**全新 CLI 入口**（实测仓内目前没有任何 `gene` CLI，`interfaces/cli/__init__.py` 对 `gene` 零命中），且「没跑迁移 = 用默认值而不是老值」这个行为变化必须靠告警说清；M3 之后宿主改行为轴不再生效，**部署者的心理预期会变**，需要在 llm.json 里写清「这几项由进化链接管」。

## 5. 验收

| 卡 | 验收点 |
|---|---|---|
| `24f6e718` | ① `serialize_tool_max_chars` 非默认值的截断在 L4 序列化里可见；② `goal_evidence_truncate_chars` 非默认值时 goal 事件 `evidence_text_llm` 长度随之变化；③ 未配置时行为与接线前逐字一致 |
| `cc2052ee` | ① 3 个生产消费点的 keep_all 判定 == `CompactConfig.effective_keep_all()`；② env/admin 两条开关都真实生效；③ 全仓无 `_KEEP_ALL_COMPACTIONS_OVERRIDE` 残留 |

回填实测数字见 §6。

## 6. 实测回填

### 6.0 评测 workspace 交叉覆盖（2026-12-08 复核，待修）

评测先按 `harness_workspace` 计算候选压缩配置，再创建使用任务目录的
`AgentLoop`；当前 loop 初始化会以任务目录再次解析压缩覆盖。若两个 workspace
分别设 `tail_turns=3` 和 `tail_turns=9`，实际值为 **9** 而不是候选的 **3**。
本次用真实 `AgentLoop` 和两个独立的基因组槽复现，未调用模型；普通 loop 使用
自身 workspace 的既有行为不应改变。

候选修复需在 loop 初始化前传入候选归属，并让压缩与工具解析使用同一归属，
任务文件操作仍使用任务目录；默认未指定时保持现有行为。影响评测 runner、
loop 装配及相关测试；回滚应同时撤销归属传递和消费变更，不改已有版本记录。
验收须通过真实 runner → loop 的回归：候选值 3、任务目录值 9 时生效值为 3，
并覆盖普通 loop 与未指定候选归属。涉及 LoopSpec/装配契约的具体改法须按
R-014 确认后实施；不能以初始化后覆盖 `loop.cc` 掩盖二次错误解析。

### 6.1 测试

| 范围 | 结果 |
|---|---|
| 受影响测试（6 个文件：admin 开关 / compact 安全 / keep_all 覆盖 / 接线守卫 / llm.json 接线 / harness 生效配置） | **71 passed** |
| 全量 pytest（`-n 12 --dist loadgroup`） | **9731 passed / 185 skipped / 14 xfailed / 0 failed** |
| `scripts/batch_gate.cmd`（17 步） | **ALL GREEN** |

此前记录的 4 条红（2 条 `test_init_wizard`、2 条体量漂移）在并行会话落定 + 本卡
同步体量数字后**已全部转绿**，全量 0 failed。

本卡对 admin 响应语义的补正（2026-12-08）：`effective_keep_all` 原本只报
**开关层**（env ∨ admin 运行期层），未含 llm.json 的 `keep_all_compactions_in_history`
基线 ⇒ llm.json 把基线打开时，生产仍保留全部压缩历史而接口报 False（与本卡
消灭的「假保证」同型）。现在它取 `CompactConfig.effective_keep_all(cfg.compact_config)`，
与三个生产消费点**同一算法、同一配置来源**；`keep_all_compactions` 明确为**本次请求值**。
两者语义不同、可以不同（env 仍在强制时前者 false 后者 true），但都不再是第二份判定。
新增两条回归：`tests/test_admin_kill_switch.py::TestKeepAllTruthSource`。

### 6.2 门禁（同步完成后实测）

| 门禁 | 结果 |
|---|---|
| `check_framework_numbers.py` | [OK] 文档 md + HTML 双锚点与实测一致 |
| `sync_architecture_diagram.py --quiet` | [OK] 架构图与代码一致 |
| `check_cluster_counts.py` | [OK] 簇内计数与代码一致 |
| `check_doc_code_refs.py` | [OK] 1741 条 `file:line` 引用全解析 |
| `check_doc_links.py` | [OK] 979 条相对链接可达（565 份 md） |
| `check_dangling_imports.py --layers` | 上行违规 **0** / 悬空 **0** |
| `check_semantics_placement.py` | 20 条全绿 |
| `check_env_access.py` | 0 问题 |
| `ruff check src tests` | 全过 |

### 6.3 层体量（同步时实测，2026-12-08）

**L1 121 / 23,235 · L2 51 / 11,980 · L3 240 / 58,599 · L4 67 / 13,042 · 合计 479 / 106,856**

> 数字随并行会话的在途 `src/` 改动持续漂移；同步四步固定为
> `sync_architecture_diagram.py --write` → `tmp/sync_numbers.py` → `tmp/sync_refs.py` → `tmp/fix_clusters.py`。

### 6.4 已知但本次未修（提，不删）

- `kernel/agent/compact/core.py` 里 `_TOOL_OUTPUT_MAX_CHARS = 2_000` 是**零引用**的重复常量（与同文件 `TOOL_OUTPUT_MAX_CHARS` 同值）。属并发编辑体在途产物，不在本卡授权范围 ⇒ 保留待其自行处置。
- llm.json `compact` 段未知键**静默丢弃**（`foundation/llm/config.py::_build_compact_config`）—— 已在 §4.3 列为推荐方案的前置条件（M1），并单独存卡。


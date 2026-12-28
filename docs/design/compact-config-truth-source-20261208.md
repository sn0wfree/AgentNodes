---
title: CompactConfig 真值源归属与字段接线（2026-12-08）
type: 实施设计 + 决策记录
status: 3b 已拍板「分轴 + 显式一次性迁移 + warning+show 告警」（2026-12-08）；**M1 ✅ / M2 ✅ 已施工并入库（2026-12-09）**，**M3 ✅ 已施工并入库（2026-12-10，提交 `6b384931`）**
---

# CompactConfig 真值源归属与字段接线

> 性质：**实施设计**（两张已启动卡的改法与验收）+ **决策记录**（3b 真值源归属）。
> **2026-12-08 裁决：3b 走「分轴真值源」**（§4.3）——行为轴 4 项归 gene 侧，资源/预算/测量/护栏轴 19 项归宿主侧。
> 迁移三步（M1→M2→M3，§4.4）：**M1、M2 已施工并入库**（§4.9 / §6.5），**M3 已施工并入库**（2026-12-10，§6.7）；M1 的告警强度与 M2 的冲突判据已在施工中定案（§4.7 / §4.9）。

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
| 生产消费点（`keep_all`） | **3**：`apps/chat/send_turn.py:538`、`kernel/session/service_attempt.py:257`、`kernel/session/service.py:280` |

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
- **未知键已告警、值仍不生效**：`_build_compact_config` 只取 `valid_fields` 交集，多余键**在装载层发 warning**（`foundation/llm/config.py:562-566`，逐个列出键名）⇒ typo（实测 `threshhold_tokens`）= 有信号、但值仍失效。已随卡 `3d2700be` 落地（提交 `97c5ded9`）。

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

## 4. 3b：真值源放 gene 侧还是宿主侧（✅ 2026-12-08 已拍板：分轴，见 §4.3）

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
| typo 风险 | 高（手改 llm.json；未知键**已告警**但值仍不生效） | **同高**（宿主侧就是手改 JSON，且现在无 CLI 写入口） |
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

**为什么不是纯方案 B**：gene 侧提案要真能改生效值，就得有一条「提案 → 生效值」的通道；方案 B 把这条通道砍掉，RSI 对 compaction 只剩 4 个字段的「建议权」，进化链的价值被削掉一半，而宿主侧的能力并不比现在强（仍是手改 JSON；typo 已有告警，但值仍不生效）。

**推荐方案的额外前提**：宿主侧手改 llm.json 的 typo 必须有信号——未知键告警**已落地**（`foundation/llm/config.py:562-566`，卡 `3d2700be`，提交 `97c5ded9`），未知键会逐个列出；但 **M1 其余项仍未落地**：资源轴 7 个废弃字段的装载层 warning（`RUNTIME_IGNORED_FIELDS` 现只在 `foundation/compact_config.py:245` 与提案层使用）与 `compact show` 标注生效值来源。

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

**施工顺序（2026-12-08 晚 · 讨论纪要裁决 12 修订）**：**H1 ✅ → class 化批次 3 ✅ → M1 ✅ → M2 ✅ → M3 ✅ → class 化批次 4/5 → `ConfigHub` facade**。每步独立可回滚、独立跑全量。
冲突点已核实：M1 与 M3 都要改 `foundation/llm/config.py::_build_compact_config`，而 class 化批次 3 正是把 LLMConfig 的
17 个模块级函数（含该函数）归位类方法 ⇒ 先做批次 3 消掉冲突，M1/M3 直接改类方法、不返工。
（原顺序「3c → M1 → M2 → M3」与 `config-domain-classification` §5 的「M1 排在 class 化全部批次之后」互相否定，本次统一为上述顺序。）
### 4.7 M1–M3 施工细则裁决（2026-12-08）

| 议题 | 裁决 | 落地要点 |
|---|---|---|
| **M2 迁移命令落点** | **新建 `gene` 命名空间** | `agentnodes gene migrate-compaction`。仓内实测**无任何 `gene` CLI**（`interfaces/cli/__init__.py` 对 `gene` 零命中），现有子命令为 `session`/`skills`/`swarm`/`mcp`/`compact`/`api`/`webui`/`serve` ⇒ 本次新开命名空间 |
| **M2 迁移的 workspace 范围** | **只迁当前 workspace** | `build_genome_store(workspace)` 有 workspace 时落盘 `<workspace>/.quantnodes/genome/`，无 workspace 时**退化为纯内存**（测试路径）；llm.json 是**全局单份**。只迁当前 workspace ⇒ 其余 workspace 保持旧行为（仍读写 llm.json），**workspace 间行为不一致是已知取舍**，须在命令输出与文档中写明（2026-12-08 晚裁决 14：缓解手段 = **文字警告**——命令输出说明本次迁移的是哪个 workspace + 其余需各自显式迁移；枚举能力另立卡 `0678ad01`） |
| **M3 退役判定层次** | **装载层拦** | 放 `foundation/llm/config.py::_build_compact_config` —— 装载时就知道该键不在管辖范围，告警能**指名具体键**；构造层（`foundation/compact_config.py`）不知道键来源，只能笼统说「已被基因域接管」 |
| **资源轴 7 个「写了也不生效」字段** | **M1 里标注为已废弃**（不删字段） | 实测：资源轴 19 项中有 **7 项**在 `RUNTIME_IGNORED_FIELDS`（`microcompact_ratio` / `hard_truncate_ratio` / `microcompact_tool_result_chars` / `tool_truncate_chars` / `collapse_keep_recent` / `enable_incremental_summary` / `harness_task_signature`）⇒ **资源轴实际只有 12 项是活的**。这 7 个是**合法字段名**，未知键告警不覆盖它们 ⇒ M1 在装载层对它们 **warning**（2026-12-08 晚裁决 13；措辞与未知键区分：未知键 = 键名不在字段集，废弃键 = 字段在但运行期不读），并在 `compact show` 里标出「该字段运行期不读」 |

**M2 只迁当前 workspace 的后果**（须在施工时写进命令输出）：多 workspace 部署下，未迁移的 workspace 仍从 llm.json 直供行为轴 4 项，迁移过的 workspace 从版本链取 ⇒ **不同进程（不同 workspace）之间的压缩行为可能不同**。实测口径更正（2026-12-08 晚）：**一个进程只绑一个 workspace**（`create_app(workspace_path=…)` / `Gateway(workspace=…)` / env 或 cwd；API 路由层无 per-request workspace 参数），因此不存在「同一进程内多 workspace 分叉」——原表述不成立。缓解手段（裁决 14）：迁移命令输出用**文字警告**说明本次迁移的 workspace 与「其余需各自显式迁移」；**枚举并逐个迁移**另立卡 `0678ad01`。
### 4.8 M1–M3 施工顺序与验收（2026-12-08 定）

| 步 | 做什么 | 关键约束 | 验收 |
|---|---|---|---|
| **M1** | ① `foundation/llm/config.py::_build_compact_config` 对 `compact` 段**未知键**显式告警（含键名）；② 装载层对**资源轴 7 个运行期忽略字段**（`RUNTIME_IGNORED_FIELDS`）**warning**「已废弃，运行期不读」（2026-12-08 晚裁决 13：与未知键同档、措辞区分）；③ `compact show` 标注每项生效值来源；④ 顺带修 llm.json 路径文案（`~/.quantnodes/` → `~/.agentnodes/`，实测默认路径） | 未知键**不被采用**（不静默丢弃） | 注入一个 typo 键 ⇒ 告警出现且值不生效；正常配置零告警；7 个废弃字段在 show 里可辨 |
| **M2** | 新建 **`gene` 命名空间**（`agentnodes gene migrate-compaction`），把 llm.json `compact` 段的**行为轴 4 项**写进**当前 workspace** 的基因域初始版本，并记审计（来源文件 + 迁移时间 + 迁移了哪些键） | **只迁当前 workspace**；**装配期全程只读**（不在 `resolve` 路径上写状态）；无 workspace ⇒ 退化为纯内存，命令须明确拒绝并说明原因 | 迁移后 4 项生效值 == 迁移前 llm.json 值；重复执行不产生重复版本；`set_active_genome` 调用点仍只在 wiring 层 |
| **M3** | 行为轴 4 项在 llm.json `compact` 段**退役** | 判定放**装载层**（`_build_compact_config`），告警能指名具体键；资源轴 19 项**不动** | 改 llm.json 行为轴 ⇒ 告警 + 生效值不变；改资源轴 ⇒ 生效值变 |

**已知取舍（写入命令输出与文档）**：

- **只迁当前 workspace** ⇒ 多 workspace 部署下，未迁移的 workspace 仍从 llm.json 直供行为轴 4 项 ⇒ **不同进程（不同 workspace）之间**的压缩行为可能不同（实测：一个进程只绑一个 workspace，不存在进程内分叉）。迁移命令输出用**文字警告**说明本次迁移的 workspace 与「其余需各自显式迁移」；枚举能力另立卡 `0678ad01`。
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

### 4.9 M2 施工细则（实施设计，2026-12-09）

**命令形态**

```
agentnodes gene migrate-compaction [--workspace PATH] [--dry-run]
```

`gene` 是**新命名空间**（仓内此前无任何 gene CLI，裁决见 §4.7）。子命令只有一个：
`migrate-compaction`。

**workspace 语义（只迁当前 workspace）**

- `--workspace` 缺省 = **当前工作目录**（`os.getcwd()`），命令输出**必须写明**本次迁的是哪个
  workspace，并追加一句「其余 workspace 需各自显式迁移」（裁决 14 的文字警告）。
- 解析不出绝对路径（含非法值）→ **拒绝执行**并说明原因（`build_genome_store` 无 workspace 时
  退化纯内存，迁移无落点，故不许静默跑）。

**迁移什么**

llm.json `compact` 段 ∩ `PROPOSABLE_COMPACTION_FIELDS`（行为轴 4 项：`tail_turns` /
`preserve_recent_tokens` / `quality_decay` / `summary_template`），且值非 `None` 才迁。
资源轴 19 项**一律不动**（分轴裁决 §4.3）。

**落到哪**

`GenomeVersion.tier1_active["compaction"]`。这是 `skill_memory.resolve()` 实际读的键——
它把该 dict 直接给 `EffectiveHarnessConfig.compaction_config`
（`kernel/evolution/skill_memory.py:210`），随后 `harness_resolver.apply_compaction_overrides`
施加到 `compact_config` 上。写别的形状等于写进黑洞。

**幂等与拒覆盖**

| 当前版本 `tier1_active["compaction"]` | 行为 |
|---|---|
| 不存在 | 建**新版本**（`activate("migrate-compaction", {...})`） |
| 与待迁值**相同** | 报告「已迁移过」，**不建新版本**，exit 0 |
| 存在但**不同** | **拒绝**（exit 1）：基因域已有提案落地的行为轴值，迁移不得覆盖进化结果 |

第三条是刻意收紧的：M2 是「一次性交接」，不是「以 llm.json 为准的同步器」。若允许覆盖，
每次重跑都会把提案改过的值打回旧值。

**审计**

`<workspace>/<profile-home>/genome/compaction-migration.jsonl`，每行一条：

```json
{"migrated_at": "...Z", "workspace": "...", "source_file": "llm.json",
 "keys": ["tail_turns", "summary_template"], "values": {...}, "version_id": "gv-xxxxxxxx"}
```

**为什么单独文件而不是塞进版本**：`GenomeVersion` 是 frozen dataclass、字段集合固定；
往里加审计元数据会污染基因组语义（Tier 分层里没有「迁移日志」这一层）。审计要求
「来源文件 + 迁移时间 + 迁了哪些键」三者可追溯，JSONL 追加即可满足，且不破坏版本不可变性。

**装配期只读（硬约束）**

命令**不调用** `set_active_genome`（该函数仍只在 wiring 层调用）。它只写盘；运行中的进程
下次装配时由 `build_genome_store` 从 `chain.jsonl` 读回，天然生效。

**空迁移**

llm.json 没有行为轴任一键 → 报告「无需迁移」，exit 0，**不建版本**、不写审计。

**明确不做**

- 不删 llm.json 里的行为轴键（那是 M3）。
- 不迁移资源轴 19 项。
- 不枚举其它 workspace（枚举能力另立卡 `0678ad01`）。
- 不改 `resolve()` 的任何读取逻辑。

---

### 4.10 M3 施工细则（实施设计，2026-12-09；**✅ 已落地 2026-12-10，提交 `6b384931`**）

**目标**：行为轴 4 项（`tail_turns` / `preserve_recent_tokens` / `quality_decay` /
`summary_template`）在 llm.json `compact` 段**退役**；资源轴 19 项**不动**。

| 议题 | 裁决 | 落地要点 |
|---|---|---|
| **退役判定层次** | **装载层拦**（§4.7 裁决 ②） | 改 `foundation/llm/config.py::LLMConfig.build_compact_config`：读到行为轴键 ⇒ 告警（**指名具体键**）+ **不参与判定**（不进 `CompactConfig` 构造） |
| **告警措辞** | 第三类，与未知键 / 废弃键**都**不同 | 未知键 = 键名不在字段集；废弃键 = 字段存在但运行期不读；**退役键 = 行为轴字段，真值源已迁往基因域，此值被忽略** |
| **不自动改用户文件** | 文件里的键**留着** | 告警里给人工清理提示；系统不删、不改用户文件 |
| **`compact show` 必须同步** | 来源标注跟着变 | 行为轴 4 项来源改为「gene domain」；原文件里有该键 ⇒ 追加「ignored in file」；表注写明真值源已迁往基因域 |
| **show 的读入口** | 与装载层**同一条** `resolve_bridge_path` | M1 的 `_raw_compact_section` 自己遍历 `CONFIG_PATHS`，与装载层（`AGENTNODES_LLM_CONFIG` 单文件覆盖优先）分叉 ⇒ 设了覆盖的用户会「show 读 A、装载读 B」，来源标注成假保证。M3 一并对齐（M2 迁移命令已按同口径对齐） |
| **迁移命令的输出** | 必须给清理提示 | `gene migrate-compaction` 成功后提示：M3 起 llm.json 的这些键已退役、此值被忽略、可手动删除；未迁移的 workspace 会**回落默认**而非继续直供 |

**已知后果（必须写进告警与文档）**：未迁移的 workspace（基因域无版本）原先由
llm.json 直供行为轴 4 项，M3 后回落 dataclass 默认值 —— 这是**一次性**可见变化
（迁移后由基因域给出真值）。告警文本与 §6.7 回填都要点名这一条。

**回滚**：恢复「行为轴也可由 llm.json 直供」的兼容期（去掉退役分支即可，键仍留在
`CompactConfig` 构造里）⇒ 代码级可回滚，不涉及数据迁移。

**验收**（对应 §4.8 M3 行）：

1. llm.json 写行为轴键 ⇒ 装载层告警指名该键 + 生效 `CompactConfig` 不含该键（取默认）；
2. llm.json 写资源轴键 ⇒ 生效值**变**（资源轴仍归宿主侧）；
3. `compact show` 对行为轴 4 项不再标 `<file> (explicit)`，改标基因域 +（文件里有则）ignored；
4. `gene migrate-compaction` 仍能从 llm.json 读到行为轴键并迁移（M3 不砍迁移入口）。

---

## 5. 验收

| 卡 | 验收点 |
|---|---|---|
| `24f6e718` | ① `serialize_tool_max_chars` 非默认值的截断在 L4 序列化里可见；② `goal_evidence_truncate_chars` 非默认值时 goal 事件 `evidence_text_llm` 长度随之变化；③ 未配置时行为与接线前逐字一致 |
| `cc2052ee` | ① 3 个生产消费点的 keep_all 判定 == `CompactConfig.effective_keep_all()`；② env/admin 两条开关都真实生效；③ 全仓无 `_KEEP_ALL_COMPACTIONS_OVERRIDE` 残留 |
| M1 / M2（§4.8） | 验收点逐条见 §4.8 表；M2 回填见 §6.5，当前树复核见 §6.6 |
| 评测交叉覆盖（§6.0） | ① 真实 runner → loop：候选值 3 / 任务目录值 9 时生效 **3**，且任务文件仍落任务目录；② 未指定归属 ⇒ 压缩仍读自身 workspace；③ 显式归属 ⇒ 压缩读归属槽、任务目录仍归任务目录；④ 全量 pytest 0 failed + 门禁全绿 |

回填实测数字见 §6。

## 6. 实测回填

### 6.0 评测 workspace 交叉覆盖（2026-12-08 复核 → **2026-12-10 已修**）

**缺陷**：评测先按 `harness_workspace` 计算候选压缩配置，再创建使用任务目录的
`AgentLoop`；loop 初始化会以**任务目录**再次解析压缩覆盖。若两个 workspace
分别设 `tail_turns=3` 和 `tail_turns=9`，实际值为 **9** 而不是候选的 **3**。
复现用真实 `AgentLoop` 和两个独立的基因组槽，未调用模型；普通 loop 使用自身
workspace 的既有行为不应改变。

**方案（R-014）**

- **改什么**：`AgentLoop.__init__` 新增 `harness_workspace` 参数，**三态**：
  未指定（哨兵 `UNSET_HARNESS_WORKSPACE`）/ 显式 `None`（= 基因域默认槽）/
  `Path`（= 该 workspace 的槽）；随 `LoopSpec` 的 `ScopeSpec.harness_workspace`
  一起折叠（`_LEGACY_MAP` 同步登记）。**压缩覆盖**（`_effective_compact_config`）
  与**工具定义解析**（`_effective_tools`）改读**同一归属槽**；
  `harness_resolver.assemble` / `apply_compaction_overrides` 不动。评测 runner 改为
  **构造期**传 `harness_workspace=harness_workspace`，删掉构造后补挂
  `loop._harness_workspace` 的写法（即「初始化后掩盖」的反面写法）。
- **为什么**：归属是**装配期**属性，必须在构造期进入 LoopSpec —— 否则 loop 会拿
  任务目录的基因域把候选值覆盖掉。三态而非两态，是因为基因域语义里 `None` 已是
  **有效显式选择**（默认槽），与「未指定」混同会让「未指定时保持既有行为」失守。
  **归属只影响基因域解析**，任务文件读写永远落任务目录。
- **影响面**：`kernel/agent/loop/spec.py`、`kernel/agent/loop/core.py`、
  `evals/run_evals_llm.py`、`tests/test_eval_runner_assembly.py`。**未指定归属时
  逐字回落任务目录** ⇒ chat / gateway / plugin 路径零变化。
- **验收标准**：① 真实 runner → loop 回归：候选值 3、任务目录值 9 ⇒ 生效 **3**，
  且任务文件仍落任务目录；② 未指定归属 ⇒ 压缩仍读自身 workspace；③ 显式归属 ⇒
  压缩读归属槽、任务目录仍归任务目录；④ 全量 pytest 0 failed + 门禁全绿。
- **回滚方式**：同时撤销归属传递（runner 构造参数）与两处消费点
  （`_effective_compact_config` / `_effective_tools`）及 `ScopeSpec.harness_workspace`；
  **不改已有版本记录**（基因域版本链无写入，回滚不复活旧值）。

### 6.5 M2 实测回填（2026-12-09）

**命令实测**（临时 workspace + `AGENTNODES_LLM_CONFIG` 指向一份含 `tail_turns=5` /
`summary_template='x'` 的 llm.json）：

```
dry-run : # 待迁移 : summary_template, tail_turns
          [dry-run] 将新建一个版本，写入 tier1_active 的 compaction 键：
              {"summary_template": "x", "tail_turns": 5}
首次迁移: [OK] 已迁移到基因域：gv-e5f126b4
          compaction = {"summary_template": "x", "tail_turns": 5}
          审计：<workspace>/.agentnodes/genome/compaction-migration.jsonl
重复执行: [OK] 已迁移过：当前版本的 compaction 与待迁值一致，未新建版本。
```

**验收逐条**（对照 §4.8 M2 行）：

| 验收点 | 实测 |
|---|---|
| 迁移后 4 项生效值 == 迁移前 llm.json 值 | ✅ 逐字相等（`tier1_active["compaction"]` 即 `resolve()` 的 `compaction_config`） |
| 重复执行不产生重复版本 | ✅ 第二次运行 `GenomeStore.load_chain()` 条数不变 |
| `set_active_genome` 调用点仍只在 wiring 层 | ✅ 命令**不调用**它；只写 `chain.jsonl`，运行进程下次装配读回 |
| 无 workspace ⇒ 拒绝并说明原因 | ✅ 无法解析绝对路径时 exit 1 |
| 资源轴 19 项不动 | ✅ 注入 `threshold_tokens` 也不会被迁（有测试钉住） |
| 基因域已有不同值 | ✅ 拒绝覆盖 exit 1（防止把提案改过的值打回旧值） |

**测试**：`tests/test_gene_migrate_compaction.py` **6 passed**（迁移落地/资源轴不混入、
重复幂等、拒覆盖、dry-run 不写盘、无行为轴键、审计字段完整）；
M2 目标集合（+`test_cli_command_surface.py` 命令面快照）**89 passed**。

**体量**：480 文件 / 107,555 行（M2 前 479/107,340；新增 `interfaces/cli/commands/gene.py`）。

### 6.6 当前树复核（**2026-12-09 快照**）

> **本节是 2026-12-09 的快照，不再代表当前树** —— 当前树的复核见 §6.7。

| 项 | 实测（2026-12-09 当时） |
|---|---|
| HEAD | `d592c80c`（工作区干净） |
| M1 提交 | `6f75165b`（未知键告警另计：卡 `3d2700be` / 提交 `97c5ded9`） |
| M2 提交 | `3252d2f2`（数字同步 `e4d7a7ed`） |
| 层体量 | 480 文件 / 107,623 行（L1 122/23,706 · L2 51/11,980 · L3 240/58,705 · L4 67/13,232） |
| M1/M2 目标测试 | **166 passed**（gene / compact show / llm_config / admin 开关 / 命令面快照 共 5 个文件） |
| 全量 pytest | **9940 passed / 185 skipped / 14 xfailed / 0 failed**（Python 3.13，`-n 8 --dist loadgroup`，含 `tests/test_scripts_arch.py`） |
| 三道门禁 | 架构图 `[OK]` / 框架数字 `[OK]`（体量 + 跨层边数）/ 文档引用 `[OK]`（1958 条引用，0 新增漂移） |
| ruff | `All checks passed!` |
| `scripts\batch_gate.cmd` | **ALL GREEN**（19/19） |

覆盖率判定已按当前树刷新（`scripts\cov_gate.py --run`）：A 93.3% / B 88.6% / C 92.6% / H 86.9%，
合计 89.7%（锚 89.4%）⇒ 无回归；B 与 H 未达 90% 目标线属已登记缺口（见
`docs/design/test-coverage-audit-and-plan-20261203.md`）。

### 6.7 当前树复核（**2026-12-10 · M3 落地后**）

> 取代 §6.6 的 2026-12-09 快照。数字口径 = **提交树**（M3 代码已入库、`src/` 干净）。

| 项 | 实测 |
|---|---|
| HEAD | `6b384931`（M3 提交，含数字回填的 amend；规划稿 `docs/design/foundation-param-remaining-work-plan-20261210.md` 未提交） |
| M3 提交 | `6b384931` —— 行为轴旧键退役（装载层拦 + `compact show` 同步 + `gene migrate-compaction` 提示） |
| 层体量 | **480 文件 / 107,665 行**（L1 122/23,730 · L2 51/11,980 · L3 240/58,705 · L4 67/13,250） |
| 跨层边 | L1→L2 77 · L1→L3 153 · **L1→L4 87**（M3 的 `compact_show` → `foundation.llm.config` 新增 1 条 L1→L4 边） |
| M3 目标测试 | **65 passed**（`test_llm_config.py` + `test_compact_show_cli.py` + `test_gene_migrate_compaction.py`） |
| 全量 pytest | **9943 passed / 185 skipped / 14 xfailed / 0 failed**（Python 3.13，`-n 12 --dist loadgroup`；唯一失败为体量数字漂移，已随本次回填转绿） |
| 体量门禁 | `check_framework_numbers.py` 由红转绿（107,623 → 107,665 · L1→L4 86 → 87）；`sync_architecture_diagram --write` + `check_cluster_counts` 复核一致 |

**M3 的可见行为变化**（一次性、不可回退于用户侧）：llm.json 的 `compact` 段若含行为轴 4 项 ⇒
装载层一条告警点名该键且**此值不参与判定** ⇒ **未迁移**的 workspace 回落到 dataclass 默认行为轴值
（`tail_turns=2` 等），不再从 llm.json 直供；已迁移的 workspace 其值已落进基因域版本链（回滚代码不会「复活」旧值）。
迁移入口 `agentnodes gene migrate-compaction` 仍读这份原始段（它正是迁移的来源）。

### 6.8 评测交叉覆盖修复后复核（**2026-12-10**）

| 项 | 实测 |
|---|---|
| 缺陷状态 | §6.0 **已修** —— 原 `xfail(strict=True)` 转正为硬断言，另加 2 个回归 |
| 目标测试 | **68 passed**（`test_eval_runner_assembly.py` + `test_loop_spec.py` + `test_golden_eval.py` + `test_bare_loop.py` + `test_bare_loop_differential.py`） |
| 层体量（**提交树**口径） | **480 文件 / 107,737 行**（L1 122/23,730 · L2 51/11,980 · L3 240/58,777 · L4 67/13,250） |
| 数字回填前后 | L3 58,705 → **58,777**（+72 行）；合计 107,665 → **107,737**（+72 行）；**文件数不变** |
| 跨层边 | L1→L2 77 · L1→L3 153 · L1→L4 87 · L2→L3 49 · L2→L4 23 · L3→L4 121 —— **与 M3 完全相同**（本次改动不新增跨层 import 边） |
| 数字回填位置 | `docs/architecture-diagram.html`、`docs/design/framework-and-principles-v1.2.md`、`docs/框架与理念 · v1.2.html` |
| 全量 pytest（提交树隔离跑） | **9943 passed / 190 skipped / 13 xfailed / 0 failed**（`-n 12 --dist loadgroup`；xfail 14 → 13 即 §6.0 那条严格 xfail 转正） |
| batch_gate（提交树隔离跑） | **ALL GREEN**（19/19：collect 10146 · 层体量数字一致 · 簇内计数一致 · doc 链接与引用无漂移 · locus 无漂移 · openapi 无漂移 · ruff 干净） |

> **口径说明**：主仓工作树同时存在**另一会话未提交的 src 改动**（registry / locks 重构），
> 体量实测因此偏离提交树。数字按「提交树」口径在独立 worktree（`git worktree add`
> 的干净检出）实测回写；全量 pytest 与门禁亦在该提交树上跑 —— 主仓工作树跑同一条
> 命令时，`tests/test_scripts_arch.py` 的 3 条体量断言会因那份**在途改动**转红，
> 与本卡改动无关。

### 6.1 测试

| 范围 | 结果 |
|---|---|
| 受影响测试（6 个文件：admin 开关 / compact 安全 / keep_all 覆盖 / 接线守卫 / llm.json 接线 / harness 生效配置） | **71 passed** |
| 全量 pytest（`-n 12 --dist loadgroup`） | **9731 passed / 185 skipped / 14 xfailed / 0 failed** |
| `scripts/batch_gate.cmd`（18 步） | **ALL GREEN** |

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
- llm.json `compact` 段未知键**已在装载层告警**（`foundation/llm/config.py:511` 的 `logger.warning` 逐个列出键名）—— 值**仍被忽略、不生效**（加载结果不变），不再是「静默丢弃」；对应卡 `3d2700be` 已落地（提交 `97c5ded9`），讨论纪要 §8.2 已标为可 dismiss。


## 7. workspace 集合来源与枚举能力（卡 `0678ad01`）

> 性质：**决策 + 现状实测**；**✅ 已施工（2026-12-12 · 施工项 S5）** —— §7.2 / §7.4 / §7.5 的口径全部落地为独立只读命令 `agentnodes gene compaction-status`（落地细节见 §7.8）。
> 与 §4.7 裁决 ④ 的关系：M2 侧的缓解手段仍是**文字警告**；本节只定「另立的那张枚举卡」的集合来源与只读形态。

### 7.0 本卡为什么只写文档（阻塞实测，2026-12-08）

| 阻塞 | 实测 |
|---|---|
| **M2 未施工** | `src/agentnodes/interfaces/cli/commands/gene.py` **不存在**（ENOENT）；`interfaces/cli/__init__.py` 的子命令为 `session`/`skills`/`swarm`/`mcp`/`api`/`webui`/`serve`/`compact`/`hangs`/`schedule` + registry 注册的核心命令，**无 `gene` 命名空间** |
| **M2 前置未落地** | 裁决 12 要求 class 化批次 3 先做，但 `_build_compact_config` 仍是**模块级函数**（`foundation/llm/config.py:522`）；M1 只落了未知键告警（`foundation/llm/config.py:548`） |
| **后果** | 本卡范围 3「`agentnodes gene migrate-compaction` 输出已迁/未迁清单」**没有可接线的对象** |

⇒ 2026-12-08 裁决：本卡交付**设计文档**（集合来源 + 取舍 + 只读形态 + 退化语义），代码留给 M2 落地后的批次。

### 7.1 现状实测（2026-12-08 本卡自查）

| 候选来源 | 实测 | 结论 |
|---|---|---|
| 枚举能力 | 全仓 `list_workspace` / `iter_workspace` / `all_workspaces` / `list_workspaces` / `workspace_registry` / `known_workspaces` **零命中** | 无现成能力 |
| `src/` 广义检索 | `workspaces` / `recent_workspace` / `workspace_registry` / `known_workspace` / `workspace_list` 仅 2 处命中：`genome_runtime.py:120`（日志文案）、`kernel/session/db.py:644`（连接缓存注释） | 均非枚举 |
| 会话库 | `sessions` 表列为 `id`/`user_id`/`title`/`created_at`/`updated_at`/`starred`/`tags_json`/`message_count`/`archived`（`kernel/session/db.py:75-85`），**无 workspace 列** | 不能当注册表 |
| env | `AGENTNODES_WORKSPACE`（`foundation/config/settings.py:164`）是**单根覆盖** | 只给一个 |
| 进程绑定 | `interfaces/api/app.py:93` 的 `workspace_path` 形参与 `interfaces/api/app.py:234` 的 `app.state.workspace_path`；另有 `Gateway(workspace=…)` 与 singleton 的 env/cwd | 一个进程只绑一个 workspace |
| genome 落盘位置 | `build_genome_store(workspace)` → `<workspace>/<profile.home_dir_name>/genome`（`interfaces/gateway_wiring.py:103-106`） | 可作只读**判定**入口，**不是集合来源** |

### 7.2 裁决：集合来源 = 调用方显式 `--workspace` 列表

- 形态：枚举入口接受**可重复**的 `--workspace <path>`；集合 = 显式给出的路径 **∪ 当前 workspace**（当前 workspace 恒在集合内——M2 只迁当前 workspace，见 §4.7）。
- 未给 `--workspace` ⇒ 集合退化为「仅当前 workspace」= 枚举**不可用** ⇒ 走 §7.5 的文字警告。
- 硬约束：**零扫盘**、**零写状态**、**零新配置面**。

**落地形态（2026-12-12 · S5）**：命令 `agentnodes gene compaction-status`；可重复参数的 canonical 名为 `--an-workspace`（旧名 `--workspace` 为 hidden alias，沿用 `cli-an-prefix-20261111.md` 约定）⇒「显式列表」= 这两个名字给出的全部路径；「当前 workspace」= env `AGENTNODES_WORKSPACE`（规范名）否则 cwd，**且 cwd 恒在集合内**（M2 的默认迁移目标恒是 cwd——见 §7.8 的「与 §7.2 的出入」）。

### 7.3 被否选项与理由

**✗ 扫盘（哪怕带严格 genome 痕迹标记）**

- **根仍要一个来源**：默认「当前 workspace 的父目录」= 隐式范围，扫到哪算哪，集合不可解释；
- **判定依据从「声明」退化为「磁盘巧合」**：只认 `<ws>/<home>/genome` 存在的目录虽能挡掉普通手滑目录，但「磁盘上恰好有 genome 痕迹」仍被当成集合成员；
- **只读但有 I/O 面**（权限 / 符号链接 / 深层遍历 / 慢盘），与「只读、**可解释**」中的可解释相悖；
- **最关键**：扫盘解决不了「从未建过 genome 的 workspace 不可见」——那恰是最需要被告知「未迁移」的一类，扫盘给的是**虚假的安全感**。

**✗ 新增配置面（env / 配置文件里的 workspace 列表）**

- 违反体系约束「不引入新的配置来源」；R-002 要求 env 经 `ENV_TABLE` 声明，新增一个 env = 新增真值源，旧名诊断与 `config audit-legacy` 面跟着长；
- workspace 列表是**每次迁移动作的输入**，不是进程配置；写进配置面会让「这次迁了哪些」与「配置说有哪些」分叉。

**✗ 会话库当注册表**

- `sessions` 无 workspace 列（§7.1 实测）；要当来源必须新增写入契约 = 改会话真值源，且历史行全空。

### 7.4 只读枚举入口的形态（**已施工 · 2026-12-12 · S5**）

- **落点**：**已落地** —— `foundation/storage/genome_store.py`（L4）新增两个**模块级纯读函数** `read_chain_versions(root)` / `read_active_version_id(root)`，**不构造 `GenomeStore` 实例**（现有 `GenomeStore.__init__` 会 `mkdir(parents=True, exist_ok=True)`（`foundation/storage/genome_store.py:59-61`）⇒ 直接复用会给**不存在的 workspace 建目录**，违反「枚举不得写任何状态」）。纯读函数**先判存在、再读文件**；损坏行**显式抛错**（静默跳过会让枚举结论「看起来完整」而实际缺段历史）。
- **判定口径（M2 已定稿，此处回填）**：**已迁移 ⇔ 基因域版本链里存在 `activated_by_proposal == "migrate-compaction"` 的版本**。M2 落地的标记形态 = `store.activate(MIGRATION_PROPOSAL_ID, …)` 写下的版本，其 `activated_by_proposal` 字段即 `"migrate-compaction"`（常量单一来源：`interfaces/cli/commands/gene.py::MIGRATION_PROPOSAL_ID`）。**以版本链为准、审计文件只作旁证**：审计写失败只告警不阻断迁移 ⇒ 审计可能缺失而迁移确实成功；反过来审计有记录而链上没有对应版本 ⇒ 不判已迁移，并显式提示两者矛盾。
- **输出**：每个 workspace 一行（路径 / 有无 genome 链 / 是否已迁移 / 判定依据），并**显式打印**「集合由调用方给定，未列出的 workspace 不在本次判断范围」。

### 7.5 退化语义（硬约束）

- 枚举不可用（未给 `--workspace` / 判定标记未定 / 读取失败）⇒ M2 输出**文字警告**并**成功退出**（退出码 0）；
- M2 **不得**因枚举缺失而失败，**不得**把「集合为空」当成「没有未迁移的 workspace」；
- 不改 workspace 解析口径（env / cwd / 构造参数）；不改 `build_genome_store` 的落盘与纯内存退化语义。

**落地形态（2026-12-12 · S5）**：枚举是**独立命令**（§6 Q6 已拍板）⇒「枚举不可用」不再影响 M2（M2 的命令路径与输出**一字未改**）。命令侧口径：未给 `--an-workspace` ⇒ 集合退化为「仅当前 workspace」+ **文字警告**「这**不等于**『所有 workspace 都已迁移』」，**退出码仍是 0**；某个 workspace 读取失败 ⇒ 该行标「读取失败 / 迁移状态未知（不是『未迁移』）」，其余照常，**退出码仍是 0**。**读取失败 ≠ 未迁移**，绝不把「集合为空 / 读不出」当成「没有未迁移的 workspace」。

### 7.6 明确不做

- 不实现代码（本卡）；不扫盘；不新增配置面；不建链 / 不写状态 / 不触碰版本链；不改 M1–M3 规格；不把枚举塞进 M2 的必需路径。

### 7.7 验收（**已回填 · 2026-12-12 · S5 施工完成**）

- 本文写明集合来源、取舍、只读形态、退化语义与阻塞事实；
- 跑文档门禁：`check_doc_links.py` / `check_doc_code_refs.py` / `gene_locus_inventory.py --check`；
- ~~**待 M2 定稿后回填**：审计标记字段名 ⇒ 才能定「是否已迁移」的判定实现。~~ → **已回填**（判定口径见 §7.4；实现见 `interfaces/cli/commands/gene_status.py`）。

### 7.8 实施结果（2026-12-12 · 施工项 S5）

**命令入口**：`agentnodes gene compaction-status`（`gene` 命名空间下的第二个子命令；**M2 的 `gene migrate-compaction` 路径与行为一字未改**）。

**用法**：

    agentnodes gene compaction-status                                   # 集合 = 仅当前 workspace（退化 + 警告，退出码 0）
    agentnodes gene compaction-status --an-workspace <ws1> --an-workspace <ws2>   # 显式列表 ∪ 当前 workspace
    agentnodes gene compaction-status --workspace <ws1>                  # 旧名（hidden alias，stderr 一次性弃用告警）

**输出形态**（每个 workspace 一行：路径 / 有无基因链 / 是否已迁移 / 判定依据 / 审计旁证）：

    === gene compaction-status —— workspace 迁移状态（只读） ===
    # 集合来源 : 显式 --an-workspace 列表 ∪ 当前 workspace（env AGENTNODES_WORKSPACE，否则 cwd）
    # 判定口径 : 基因域版本链存在 activated_by_proposal == "migrate-compaction" 的版本 ⇒ 已迁移
    ...
    1. D:\ws\a  [来源: 显式]  基因链: 有 2 个版本（活动 gv-b6d4d682）@ D:\ws\a\.agentnodes\genome  |  迁移: 已迁移  |  依据: chain.jsonl 存在 activated_by_proposal == "migrate-compaction" 的版本  |  审计: 1 条（最近 2026-12-10T08:00:00Z）
    2. D:\ws\b  [来源: 显式]  基因链: 无（D:\ws\b\.agentnodes\genome 不存在或为空链）  |  迁移: 未迁移  |  依据: 无基因域存储（该 workspace 从未建过基因域版本链）  |  审计: 0 条

    # 集合由调用方给定，未列出的 workspace 不在本次判断范围。

**验收**：

| 验收点 | 结果 |
|---|---|
| 零写状态 | 枚举前后 workspace 目录树**文件集合完全一致**；**不存在的 workspace 未被创建目录**（只读原语不构造 `GenomeStore`） |
| 判定口径 | 有 `migrate-compaction` 版本 ⇒ 已迁移；只有基础版本 ⇒ 未迁移；别的提案版本 ⇒ 未迁移 |
| 退化语义 | 未给 `--an-workspace` ⇒ 文字警告 + **退出码 0**；链损坏 ⇒ 「读取失败 / 未知」+ **退出码 0** |
| 目标测试 | `tests/test_gene_compaction_status.py` **17 passed** |

**与 §7.2 的出入（需知悉）**：集合比「显式列表 ∪ 当前 workspace」**多一项 cwd**——env `AGENTNODES_WORKSPACE` 与 cwd 可能**都**已被 M2 迁过（M2 的默认目标恒是 cwd），只列一个会漏掉另一个的结论。cwd 恒以「来源: cwd」标注，不冒充「当前 workspace」。

**与 §7.4 的出入**：§7.4 原写「版本链里是否已有**携带该审计标记的初始版本**」；实现取更精确的口径——**任意**带 `activated_by_proposal == "migrate-compaction"` 的版本（M2 的迁移是**新起一版**、append-only，回滚不改历史 ⇒ 迁移标记留在链上）。


# D7 + D8 可执行修复计划（2026-12-06）

> **范围**：只做两件事——
> **D7 审批三段分离**（validate → pending_review → approve → activate）；
> **D8 评测消费 genome**（A1' 的候选必须真正使用被激活的基因）。
> 不重写 RSI，不新建规则语言，不动 `AGENTS.md` / `rules.md`。
>
> **基线**：HEAD `2cf12a79` + 工作树。工作树已含：
> - 版本链 `active.json` 修复（并行会话，未提交；`test_genome_persistence.py` 19 passed）；
> - D7 状态机最小实现（本轮接续：`PENDING_REVIEW` / `ProposalService` / gate 返回 pending；
>   `test_evolution_gate.py` 62 passed）。
>
> **与架构稿的关系**：对象模型与 D1–D10 见
> [`gene-system-architecture-design-20261206.md`](./gene-system-architecture-design-20261206.md)。
> 本文是其中 **D7/D8** 的施工级计划；接口字段级契约见 §8。

---

## 0. 并行工作边界（先确认重合）

> 结论：**D7 的“未完成工作”就是 `genome_proposals.py` 的审批状态机**；本轮已接续完成
> 最小闭环（状态 + 服务 + gate + 测试）。**D8 尚未被任何人开始**（`golden_eval.py` /
> `rsi_wiring.py` 无 D8 改动）。以下文件仍属其他会话，**本计划不碰**。

| 文件 / 工作 | 当前状态 | 与本计划的关系 |
|---|---|---|
| `kernel/orchestration/genome_version.py` · `foundation/storage/genome_store.py` | **并行会话在途**：`active.json` 版本指针修复 | D7 依赖它；**不修改**，只消费 `activate/current_version_id/rollback_to` |
| `interfaces/gateway_wiring.py` | **并行会话在途**：指针损坏 fail-closed | 不修改 |
| `kernel/evolution/genome_proposals.py` | **本轮接续**：`PENDING_REVIEW` / `reviewed_by` / `to_pending_review` / `to_approved` | D7-1 已完成；后续只加 change schema（D8-3） |
| `kernel/evolution/validation_gate.py` | **本轮接续**：通过 → `pending_review`，不再 activate | D7-1 已完成；后续只加 change 校验（D8-3） |
| `kernel/evolution/proposal_service.py` | **本轮新增**：approve / activate / approve_and_activate | D7-1 已完成；D7-2 扩展为 store-backed |
| `interfaces/rsi_wiring.py` | **本轮接续**：返回 `pending_review / requires_review`；`_version_of` 修复 | D7-3 还要改 replay overlay 与 approval 注入 |
| `evals/run_evals_llm.py` | **并行会话在途**：`_repo_root` / `_default_workspace` 路径修复 | D8-1 只改 `_run_one` 的装配，**不动路径 helper** |
| `evals/golden_eval.py` · `kernel/evolution/golden_eval.py` | 无 D8 改动 | D8-1/D8-4 主要落点 |
| `kernel/agent/loop/core.py` · `plugins/executor.py` · `session/service.py` · `session/state/event_store.py` · `memory/persistent.py` | **并行会话在途** | **不碰**；D8 只用公开装配 API |
| `loop/assembly.py` · `prompt/builder.py` | 无在途改动（本计划读取/必要时最小改） | D8-1 复用 `assemble_loop_parts` |
| `docs/design/gene-*` | 本轮/并行会话文档 | 本计划只新增本文件 + 状态回填 |

**避免重合的三条纪律**：

1. D7 剩余工作优先落在**新文件**（`proposal_store.py`、`proposal_service` 扩展）与
   `rsi_wiring`，不改版本链/网关。
2. D8 只改 `run_evals_llm._run_one`、`golden_eval`、`rsi_wiring` 与（必要时）
   `assembly.py`；不碰 `loop/core.py` / `plugins/executor.py`。
3. 任何一批提交前先 `git status` 确认上述在途文件没有被带入；一批准一个 commit。

---

## 1. 完成定义（DoD）

### D7

- `ValidationGate.validate()` 只产生 `pending_review` / `rejected` / `rolled_back`，
  **绝不** `activate`。
- `ProposalService` 是唯一审批/生效入口：`approve` 必须带 `reviewed_by`，
  `activate` 只接受 `approved` 且 `reviewed_by` 非空。
- 提案可持久化：保存 `proposal_id`、状态、change、证据、审批人/时间；
  重启后可查、可再审。
- replay 不再写生产版本链：评测候选使用内存 overlay / 副本；生产
  `chain.jsonl` 行数在 replay 前后不变。
- CLI/API 可列出 pending、批准、激活、拒绝；agent 自身不能调用 approve/activate。

### D8

- 默认 golden eval 的候选**真正消费当前（或候选）genome**：
  prompt / skill / tool_set / compaction 至少各有一条测试证明“提案改变候选”。
- prompt 提案的合法形状是 `{role: {"text": ...}}`；`{"text": ...}` 这类
  no-op 在提案创建或 gate 入口被拒，不进入评测。
- 评测 harness 使用生产装配核 `assemble_loop_parts`，并传 `task_signature`；
  评测结果带 `genome_version_id` / `expression_id`。
- A1' 可跑：1 个提案 + 1 次 gate + 明确 role/task_signature；读数可追溯到
  “哪条基因、哪个行为点、哪个分数”。

---

## 2. D7：审批三段分离

### D7-1 · 状态机 + 服务 + gate（已完成，待提交）

**已改文件**：

| 文件 | 变更 |
|---|---|
| `kernel/evolution/genome_proposals.py` | `ProposalStatus.PENDING_REVIEW`；`reviewed_by` / `review_evidence` / `approved_at` / `validation_summary`；`to_pending_review()`；`to_approved(reviewed_by=...)` 强制审批人 |
| `kernel/evolution/proposal_service.py` | 新增：`approve` / `activate` / `approve_and_activate`；未批准或无人批准 → `ValueError` |
| `kernel/evolution/validation_gate.py` | 通过 → `to_pending_review(validation_summary=...)`；不 activate；`_validation_summary()` |
| `interfaces/rsi_wiring.py` | `run_cycle` 返回 `pending_review` + `requires_review=True`；`_version_of` 用 `version_id` |
| `tests/test_evolution_gate.py` | 10 处 APPROVED → PENDING_REVIEW；新增 `TestApprovalSeparation` 4 例 |
| `tests/test_golden_sets.py` / `tests/test_isolated_replay.py` | 双门通过 → pending；显式批准后才激活；slot 在 pending 时已归还 |

**验证（已跑）**：

```bash
python -m pytest tests/test_evolution_gate.py tests/test_golden_sets.py tests/test_isolated_replay.py \
  tests/test_harness_wiring.py tests/test_tier1_channels.py tests/test_golden_eval.py \
  tests/test_genome_persistence.py tests/test_genome_tiers.py tests/test_evolution_cycle_driver.py \
  tests/test_rsi_host.py tests/test_production_wiring.py -q -p no:hypothesispytest -p no:hypothesis
# 265 passed
python -m ruff check <changed files>
# All checks passed
```

**提交边界**：1 个 commit（状态机 + 服务 + gate + 测试）。提交前补全量 + batch_gate。
**回滚**：`git revert <commit>`；gate 恢复 auto-approve 需要同时回退测试。

### D7-2 · ProposalStore + 审批表面（已完成，待提交）

> **状态（2026-12-06，工作树）**：已实现 `kernel/evolution/proposal_store.py`
> （JSONL 事件回放）、store-backed `ProposalService`（create/record_validation/
> approve_by_id/activate_by_id/reject_by_id/list_pending）、`rsi pending/approve/
> activate/reject` CLI、`rsi_host.build_proposal_service`。测试
> `test_proposal_store.py` 11 passed + `test_rsi_proposal_cli.py` 6 passed。
> **实现差异**：store 放 L3（见下），路径 helper 仍依赖 L4；`rsi_wiring`
> 用 `gw._workspace` 定位，未改 Gateway/GenomeStore。

**目标**：让 `proposal_id` 在 `run_cycle` 返回后仍可查、可批准；当前
`GenomeProposal` 只是内存对象，进程结束即丢。

**新增文件**：`kernel/evolution/proposal_store.py`

> **层归属修正（实现时发现）**：store 需要把事件回放成 ``GenomeProposal``，
> 若放 `foundation/storage/` 会触发 L4→L3 上行 import。故 store 放 L3
> （`kernel/evolution/`），与 `GenomeVersionStore` 同层；路径 helper 仍只
> 依赖 L4 的 `foundation.config.paths`（L3→L4 合法）。

**数据形态（JSONL，append-only）**：`<workspace>/<profile-home>/genome/proposals.jsonl`
（默认 `<workspace>/.agentnodes/genome/proposals.jsonl`；`--store` 可覆盖，测试用 tmp 路径）。
**路径与 genome 对齐**：store 文件放在 `GenomeStore` 同一目录，避免“提案在 A 工作区、
生效到 B 工作区”的跨库错配。`GenomeStore` 增加只读 `root` 属性供定位。

每行一个事件：

```jsonc
{"type":"created","proposal_id":"gpr-…","target_component":"prompt","change":{…},"evidence_refs":[…],"created_at":"…","created_by":"rsi"}
{"type":"validated","proposal_id":"gpr-…","status":"pending_review","validated_at":"…","validation_summary":"…"}
{"type":"approved","proposal_id":"gpr-…","reviewed_by":"maintainer","review_evidence":["eval:run-1"],"approved_at":"…"}
{"type":"activated","proposal_id":"gpr-…","version_id":"gv-…","activated_at":"…"}
{"type":"rejected","proposal_id":"gpr-…","reason":"…","reviewed_by":"maintainer","at":"…"}
```

**接口**：

```python
class ProposalStore:
    def append_event(self, event: dict) -> None: ...
    def load_all(self) -> list[dict]: ...          # 按写入顺序
    def get(self, proposal_id: str) -> GenomeProposal | None: ...  # 事件回放
    def list_pending(self) -> list[GenomeProposal]: ...
```

**ProposalService 扩展**：

```python
class ProposalService:
    def __init__(self, genome, store: ProposalStore | None = None): ...
    def create(self, target_component, change, evidence_refs, created_by="rsi") -> GenomeProposal: ...
    def record_validation(self, proposal) -> None: ...                   # gate 已跑，写 validated 事件
    def approve(self, proposal_id, *, reviewed_by, evidence=None) -> GenomeProposal: ...
    def activate(self, proposal_id) -> str: ...                          # 从 store 取，校验 approved
    def reject(self, proposal_id, *, reason, reviewed_by=None) -> GenomeProposal: ...
    def list_pending(self) -> list[GenomeProposal]: ...
```

**CLI（最小）**：

```text
agentnodes rsi pending [--store <path>]      # 列出 pending_review
agentnodes rsi approve <proposal_id> --reviewer <name> [--evidence <ref> ...] [--store <path>]
agentnodes rsi activate <proposal_id> [--store <path>]
agentnodes rsi reject <proposal_id> --reason "..." [--store <path>]
```

`--store` 缺省用当前 workspace 的 `genome/proposals.jsonl`；测试用 tmp 路径，
不污染真实库。

**验收**：

- 创建 → 验证 → 进程重启 → `pending` 仍可列出；
- `approve` 无 `--reviewer` → 非零退出 + 不写 approved；
- 未批准直接 `activate` → 非零退出；
- 批准后 `activate` → 新版本 + `proposal.activated` 事件；
- 事件序列可按 `proposal_id` 回放，重复 `activate` 幂等/显式拒绝（选一，写测试）。

**提交边界**：store 1 commit；service/CLI 1 commit（或 store+service 1 commit，
CLI 1 commit）。**不做 UI**。

### D7-3 · Replay overlay（已完成 overlay 版，待提交；D8 前置）

> **状态（2026-12-06，工作树）**：`rsi_wiring._make_applier` 已改为
> 进程内 `_CandidateGenome` overlay；不再 `genome.activate("replay:...")`。
> `chain.jsonl` / `active.json` 在 replay 前后逐字节不变；
> `skill_memory.resolve()` 在 overlay 期间看到候选。
> 测试 `test_replay_overlay.py` 3 passed。
>
> **与计划的差异**：计划首选“显式 candidate genome 注入”；本轮先做
> overlay（不改 `assemble_loop_parts` 接口），D8-1 再把 `harness_source`
> 显式化。overlay 是进程级单槽，并发 chat/RSI 的隔离风险已登记；
> D8-1 落地后应优先切换到显式注入。

**问题**：`interfaces/rsi_wiring.py::_make_applier` 现在用
`genome.activate(f"replay:{proposal_id}", ...)` 应用候选，随后 `rollback_to(before)`。
这会**持久化**临时版本（`active.json` 修复后仍会追加行），污染生产链。

**目标**：评测候选使用**内存副本/overlay**，生产 `chain.jsonl` 行数不变。

**推荐实现（二选一）**：

- **A. 显式注入（首选）**：`_make_applier` 返回一个 candidate genome
  （`GenomeVersionStore` 的内存副本 + 应用 proposal），评测装配时把
  `harness_source=candidate_genome` 传给 `assemble_loop_parts` /
  `PromptBuilderFactory`。评测结束丢弃副本。
- **B. 上下文覆盖**：`genome_runtime.use_genome(candidate)` 上下文管理器，
  在评测期间临时替换全局 `_active`，结束后恢复；**必须加锁**，避免并发
  chat/RSI 串基因组。

**D8 依赖**：A 需要给 `assemble_loop_parts` 增加 `harness_source` 参数
（或让 `PromptBuilderFactory.get_for_signature` 接受 source）；B 不改接口但有
全局状态风险。计划倾向 **A**，与架构稿 D4/D5 的显式注入一致。

**验收**：

- `chain.jsonl` 行数与 `active.json` 在 replay 前后逐字节不变；
- 评测候选确实读到 proposal 的 change（用 D8 的 candidate-changed 断言）；
- 失败/异常路径也恢复原 genome，不残留 overlay。

**提交边界**：1 个 commit；D8-1 在其后。

### D7-4 · 激活守门（已完成，待提交）

> **状态（2026-12-06，工作树）**：`GenomeVersionStore.activate_approved()`
> 校验 approved + reviewed_by；`ProposalService.activate` 优先走它。
> 测试 `TestApprovalSeparation.test_store_activate_approved_guards` 覆盖
> pending / 无 reviewed_by / 正常三条路径。

**目标**：production 路径只能经 `ProposalService.activate` 写 genome。

**做法**：

- 给 `GenomeVersionStore` 增加 `activate_approved(proposal)`：
  - 校验 `status is APPROVED` 且 `reviewed_by` 非空；
  - 内部调用现有 `activate()`；
  - 现有 `activate()` 保留为底层/测试原语，docstring 标注「生产用
    ProposalService / activate_approved」。
- `ProposalService.activate` 优先调用 `genome.activate_approved(proposal)`，
  适配器没有该方法时回退到 `activate`（测试替身兼容）。
- `rsi_wiring` / CLI 不直接调用 `genome.activate`。

**验收**：静态 grep `src/` 中除 `genome_version.py` / `proposal_service.py` /
测试外，无 `genome.activate(` 调用；加 AST/文本门禁（可选）。

---

## 3. D8：评测消费 genome

### D8-1 · 评测 harness 使用生产装配核（已完成，待提交）

> **状态（2026-12-06，工作树）**：`run_evals_llm._run_one` 已改为
> `assemble_loop_parts(role, task_signature)` + `apply_compaction_overrides`
> + `AgentLoop(task_signature=..., compact_config=...)`；`GoldenTask` 新增可选
> `role` / `task_signature`。测试 `test_eval_runner_assembly.py` 2 passed。
> **仍用进程内 overlay**（D7-3）提供 candidate genome；显式 `harness_source`
> 注入未做（D8-1 后续/D7-3 硬化）。

**文件**：`evals/run_evals_llm.py::_run_one`（只改函数体，不动路径 helper）。

**现状**：

```python
loop = AgentLoop(
    config=cfg, registry=registry, workspace=workspace,
    system_prompt=("你是量化研究助手。…"),   # 硬编码
    ...
)
```

**目标**：

```python
from agentnodes.kernel.agent.loop.assembly import assemble_loop_parts
from agentnodes.kernel.agent.compact.core import CompactConfig
from agentnodes.kernel.agent.factory.harness_resolver import apply_compaction_overrides

role = getattr(task, "role", "") or "researcher"
sig = getattr(task, "task_signature", "") or ""
assembly = assemble_loop_parts(
    role=role,
    registry=registry,
    workspace=workspace,
    task_signature=sig,
    harness_source=candidate_genome,   # D7-3 的显式注入；无候选时 None
)
compact = apply_compaction_overrides(CompactConfig(), sig) if sig else CompactConfig()
loop = AgentLoop(
    config=cfg,
    registry=assembly.registry,
    workspace=workspace,
    system_prompt=assembly.system_prompt,
    task_signature=sig,
    compact_config=compact,
    ...
)
```

**角色来源**：`GoldenTask` 增加可选 `role` 字段（默认 `"researcher"`）；
A1' 任务集必须显式选一个有 role prompt 的角色。若不改 `GoldenTask`，
用 `DEFAULT_EVAL_ROLE` 常量 + 任务 payload 里的 `role` 覆盖；计划倾向前者
（schema 显式）。

**工具集**：`AgentLoop(task_signature=sig)` 会走
`registry.get_definitions_for(sig)`（`loop/core.py:1058-1066`），从而应用
Tier 1 `tool_set`；不再只依赖 `task.toolset`。

**compaction**：显式 `apply_compaction_overrides(CompactConfig(), sig)`；
不再依赖 `SessionController`。

**验收**：

- 用 monkeypatch 的 PromptBuilder / 固定 system prompt 断言：
  同一 task + 同一 genome → system prompt 逐字节一致；不同 prompt 版本 →
  system prompt 不同；
- `tool_set` 提案 → 发给模型的 tools schema 少/多对应工具（只减法）；
- `compaction` 提案 → `AgentLoop` 的 compact config 字段变化；
- 现有 golden eval 测试零回归（默认 role/sig 空时行为与旧路径一致或显式
  记录差异）。

**提交边界**：1 commit（runner + `GoldenTask.role` + 测试）。

### D8-2 · change schema 校验（已完成，待提交）

> **状态（2026-12-06，工作树）**：`genome_proposals.validate_change()` 已落地，
> `GenomeProposal.new()` 与 `ValidationGate.validate()` 双重调用；
> prompt 顶层 `{"text": ...}` 明确拒绝；skill/tool_set 的 list 形状在 `new()`
> 归一为 `{"skills": [...]}` / `{"tools": [...]}`。测试
> `TestChangeSchema` 6 例 + 既有 gate 测试更新。

**文件**：`kernel/evolution/genome_proposals.py`（新增 `validate_change`）。

**规则**：

| 组件 | 合法形状 | 拒绝 |
|---|---|---|
| `prompt` | `{role: {"text": str}}`，至少一个 role；text 非空 | `{"text": ...}`、空 dict、未知 role 形状 |
| `skill` | `list[str]` 或 `{"skills": [str]}` | 裸 str、空/未知 |
| `tool_set` | `list[str]` 或 `{"tools": [str]}` | 裸 str、未知 |
| `compaction` | `dict`（已知字段由 `CompactConfig` 校验） | 非 dict |
| `graph_shape` | `dict`（先允许，A1' 不评） | 非 dict |

**调用点**：

- `GenomeProposal.new()`：fail fast（最靠近源头）。
- `ValidationGate.validate()`：对野生对象再校验一次（同 Tier 0 双重拒绝）。
- `ProposalService.create()`：持久化前校验。

**验收**：

- `change={"text": "..."}` → `TierViolation`/`ValueError`（明确 no-op 形状）；
- `change={"researcher": {"text": "..."}}` → 通过；
- 未知/空 change → 拒绝；
- 所有现有测试的 `change` 形状仍通过（`{"a":1}` 等测试桩可能需要显式豁免
  或改为合法形状；逐条判定，不批量改）。

**提交边界**：1 commit（校验 + 测试）。

### D8-3 · 候选必须变化（effect check）（已完成，待提交）

> **状态（2026-12-06，工作树）**：新增 `kernel/evolution/expression.py` 的
> `ExpressionSnapshot` / `snapshot()`；`RsiLoop.run_once` 在 gate 前比较
> 基线/候选的 prompt/skill/tool_set/compaction 指纹；无变化 → rejected，
> **不进入 LLM replay**。测试 `test_expression_snapshot.py` 6 例。

**目标**：即使 schema 合法，也要证明提案**真的改变了候选装配**；否则
gate 不得判「无退化」。

**实现**：

- 新增 `ExpressionSnapshot`（最小版，见 §8.3）：
  - `system_prompt_sha256`
  - `tool_schema_sha256`
  - `skill_block_sha256`
  - `compact_config_sha256`
  - `selected_genes[]`
- 在 `_make_applier` 应用候选后、`run_golden_eval` 前，计算候选 snapshot；
  与基线 snapshot 比较：
  - `prompt` 提案 → `system_prompt_sha256` 必须变；
  - `skill` → `skill_block_sha256` 必须变；
  - `tool_set` → `tool_schema_sha256` 必须变；
  - `compaction` → `compact_config_sha256` 必须变；
  - 任何一项未变 → 抛 `SlotUnavailable("proposal has no observable effect")`
    （走 gate escalate，不计回滚；或新增 `InvalidReplay`，明确判无效）。
- 该检查失败时**不跑 LLM**（省成本）或跑但明确标记无效；计划倾向前者。

**验收**：

- no-op prompt 提案 → 不进入 LLM，gate 返回 rejected/escalated；
- 真实 prompt 提案 → snapshot 变化；
- 每个 Tier 1 组件一条正/负测试；
- 评测结果记录 `expression_id` / `genome_version_id`。

**提交边界**：1 commit（snapshot + effect check + 测试）。

### D8-4 · A1' 最小实验（基线已跑；候选因 429 未验证）

**前置**：D7-1/2/3 + D8-1/2/3 全绿；A1' 前先做一次冒烟：
- 选一条 `role=researcher` 的 prompt 条款；
- 构造 `change={"researcher": {"text": <删一条、其余逐字不变>}}`；
- 跑 gate → 期望 `pending_review`；
- 检查 snapshot：system prompt 确实变化；
- 人工 approve → activate → 记录新 `gv-…`；
- 跑 baseline/candidate 各 10 条（`DEFAULT_SAMPLE_SIZE=10`，seed 固定）；
- 记录 `ValidationResult` + `ExpressionSnapshot` + 成本/延迟；
- 判读：单敲 null ≠ 无用；敲掉后变好 = 规则有害；不得用 47/23 分数差当
  条款效应量。

**产出**：1 份 A1' 读数文档 + 1 个 `pending_review` 提案记录；**不提交生产代码**。

> **当前状态**：A1' 的代码链路（prompt proposal → schema → effect check →
> gate pending → approve/activate → snapshot）已由
> `tests/test_a1_prime_flow.py` 2 例做**离线全链**覆盖（含未批准前不可见、
> 批准后 resolve 读到候选、store 事件顺序）。
>
> **真实实测（2026-12-06）**：基线 held-in 10 条 **0.9650**（0 errors），
> held-out 5 条 **0.8200**（1 次 429，error_rate 0.20）。候选删
> `researcher.md` 第 13 行 JSON 自检条款，snapshot 确认 system prompt
> 变化；但候选 gate replay 的 10/10 条 held-in 任务全部 HTTP 429，
> `SlotUnavailable` → `error rate 10/10 exceeds 20% — escalated`，
> 提案被拒、**未产生 candidate metric、未批准/未激活**。因此 A1' 仍是
> **未完成**：不是条款失败，是 provider 配额耗尽。详见
> [`gene-a1-prime-reading-20261206.md`](gene-a1-prime-reading-20261206.md)。
>
> A1' 是实验，不是单元测试可替代的 go/no-go 读数；配额恢复后需重跑
> `--stage candidate`（基线可在同 provider/model 下复用，否则两批同跑）。

---

## 4. 顺序与依赖

```text
D7-1（已完成）
  ├─→ D7-2 ProposalStore + CLI（已完成）
  │       └─→ D7-4 激活守门（已完成）
  └─→ D7-3 replay overlay（已完成）
          └─→ D8-1 评测装配（已完成）
                  ├─→ D8-2 change schema（已完成）
                  └─→ D8-3 effect check（已完成）
                          └─→ D8-4 A1' 冒烟（基线已跑；候选因 429 未验证）
```

**关键依赖**：

- D8-1 的 `candidate_genome` 来自 D7-3；先做 D7-3 可避免“评测读不到候选”的假验证。
- D8-2 的合法形状决定 A1' 的提案怎么写；D8-3 的 effect check 防止 no-op。
- D7-2 的 ProposalStore 是 CLI/审批的前提；没有它，A1' 的 pending 提案在
  进程结束后无法批准。

---

## 5. 提交与验证矩阵

| 批次 | 文件 | 定向测试 | 门禁 |
|---|---|---|---|
| D7-1 | 状态机/服务/gate/rsi_wiring/测试 | 265 passed（见 §2.1） | 全量 + batch_gate + 架构图 |
| D7-2 | `kernel/evolution/proposal_store.py`、`proposal_service.py`、`interfaces/cli/commands/rsi.py`、`interfaces/rsi_host.py`、测试 | `test_proposal_store.py`、`test_rsi_proposal_cli.py` | 全量 + batch_gate（枚举/环境变量门禁） |
| D7-3 | `rsi_wiring.py`、`assembly.py`/`builder.py`（如需 source 注入）、测试 | `test_replay_overlay.py`、`test_evolution_cycle_driver.py` | 全量 + batch_gate + 架构图 |
| D7-4 | `genome_version.py`、`proposal_service.py`、测试 | `test_genome_persistence.py`、`test_evolution_gate.py` | 全量 + batch_gate |
| D8-1 | `run_evals_llm.py`、`scorecard.py`、测试 | `test_eval_runner_assembly.py`、`test_eval_runner_entry.py`、`test_golden_eval.py` | 全量 + batch_gate |
| D8-2 | `genome_proposals.py`、`proposal_service.py`、测试 | `test_evolution_gate.py`、新 no-op 用例 | 全量 + batch_gate |
| D8-3 | `rsi_wiring.py`、新 `expression.py`、测试 | `test_expression_snapshot.py`、`test_evolution_cycle_driver.py` | 全量 + batch_gate |
| D8-4 | 仅文档/实验记录（离线链路测试 `test_a1_prime_flow.py`） | A1' 脚本 + 离线全链 2 例 | 不提交生产代码 |

**每批提交前**：

```bash
python -m pytest tests -q -p no:hypothesispytest -p no:hypothesis -n 12 --dist loadgroup
scripts\batch_gate.cmd
python scripts/arch/sync_architecture_diagram.py --write   # 若 src 行数变化
python -m ruff check src tests
```

**回滚**：每批一个 commit，`git revert <commit>`；D7-1 回滚会恢复 auto-approve，
需同时回退测试；D7-2 删除新 store/CLI 即可；D7-3 恢复旧 `_make_applier`；D8
回滚后评测回到硬编码 prompt（A1' 暂停）。

---

## 6. 风险与缓解

| 风险 | 等级 | 缓解 |
|---|---|---|
| D7 改变 gate 返回语义，CLI/RSI 调用方误以为“通过=生效” | 高 | `requires_review=True`；`rsi.validated` 事件明确 pending；CLI 文案写“待评审” |
| ProposalStore 事件回放不一致 | 中 | append-only + 逐事件状态机校验；损坏行显式失败；`get` 只认最后合法状态 |
| replay overlay 与生产 genome 串写 | 高 | 显式 candidate genome（首选）或加锁上下文；测试断言 chain 行数不变 |
| D8 改 `run_evals_llm` 与并行路径修复冲突 | 中 | 只改 `_run_one`，不动 `_repo_root/_default_workspace`；提交前 `git diff` 逐行核对 |
| `assemble_loop_parts` 增加 `harness_source` 影响生产 chat | 中 | 参数默认 `None`，默认行为逐字节不变；chat 不传；定向 + 全量回归 |
| change schema 拒绝现有测试桩形状 | 中 | 先加“合法形状”测试，再逐条修测试桩；不批量正则替换（R-011） |
| effect check 误判（例如 prompt 只改空白） | 中 | 规范化后哈希；A1' 要求“其余逐字不变”，只改目标条款 |
| A1' 统计功效不足 | 高 | 触发场景集（≥3/规则）；held-in 47 只看一般行为；held-out 23 只判回归；禁止用 47/23 分数差当效应量 |

---

## 7. 明确不做

- 不新建通用规则语言 / 不预建 locus schema v1（A1' 只用稳定 ID + hash）。
- 不物理搬迁 `templates` / `settings` / `genome_store`；不做 UI（先 CLI）。
- 不把 30 个 stable locus 塞进 `TIER0_COMPONENTS`（两轴分开）。
- 不调数值参数、不做参数优化；首批只登记。
- 不改 `AGENTS.md` / `rules.md`；不碰 `loop/core.py` / `plugins/executor.py`
  / `session/*` / `memory/persistent.py` 等并行在途文件。
- 不把 `traces` 入基因；不建独立观测账本（先 trace/event）。

---

## 8. 接口字段级契约（初稿）

> 对象模型已按架构稿确认。以下为 D7/D8 期间需要稳定下来的三个接口；
> 先落最小字段，后续版本只加不改（向后兼容）。

### 8.1 GeneRegistry（只读）

```python
class GeneRegistry(Protocol):
    def get(self, locus_id: str, version: int | None = None) -> GeneVersion | None: ...
    def list(self, *, kind: str | None = None, tier_class: str | None = None,
             status: str = "active") -> list[GeneVersion]: ...
    def history(self, locus_id: str) -> list[GeneVersion]: ...
    def fingerprint(self) -> dict[str, str]: ...   # {"locus_set_sha256": ..., "source:...": ...}
```

`GeneVersion` 最小字段：

```jsonc
{
  "locus_id": "R-002",
  "kind": "rule",                 // principle|rule|prompt|skill|tool_set|graph_shape|compaction|parameter
  "layer": "L1",                  // governance layer（与物理层 L1 区分）
  "authority": "governance",      // governance|templates|settings|code
  "tier_class": "stable",         // stable|tendency|parameter
  "version": 3,
  "content_sha256": "…",
  "source": {"file": ".rules/rules.md", "start_line": 33, "end_line": 49},
  "status": "active",             // active|proposed|deprecated|retired
  "provenance": {"origin": "…", "created_at": "…", "evidence_refs": []},
  "relations": [{"type": "depends_on", "target": "R-004"}],
  "verifier": {"type": "script", "ref": "scripts/arch/check_env_access.py"}
}
```

**不变式**：

- `locus_id` 稳定，内容变 → `version+1`、`content_sha256` 变；
- 删除 → `status=retired`，ID 不复用；
- 30 个 stable locus 的 manifest 是只读事实源；registry 不修改 carrier。

### 8.2 ProposalService

```python
class ProposalService:
    def create(self, *, target_component: str, change: dict, evidence_refs: list[str],
               created_by: str) -> GenomeProposal: ...
    def list_pending(self) -> list[GenomeProposal]: ...
    def approve(self, proposal_id: str, *, reviewed_by: str,
                evidence: list[str] | None = None) -> GenomeProposal: ...
    def activate(self, proposal_id: str) -> str: ...
    def reject(self, proposal_id: str, *, reason: str,
               reviewed_by: str | None = None) -> GenomeProposal: ...
    def rollback(self, version_id: str) -> str: ...
    def get(self, proposal_id: str) -> GenomeProposal | None: ...
```

`GenomeProposal` 最小字段（已有 + 新增）：

```jsonc
{
  "proposal_id": "gpr-…",
  "target_component": "prompt",
  "change": {"researcher": {"text": "…"}},
  "evidence_refs": ["eval:run-1"],
  "status": "pending_review",
  "created_at": "…",
  "validated_at": "…",
  "validation_summary": "metric 1.0 -> 1.0; degradation=0.00%; …",
  "reviewed_by": null,
  "review_evidence": [],
  "approved_at": null,
  "rejection_reason": null
}
```

**状态机**：

```text
draft → validating → pending_review → approved → (activated: genome version)
                    ↘ rejected        ↘ rejected
连续 3 次失败 → rolled_back（gate 回滚锚）
```

**授权**：

- `create` 可由 RSI/agent 调用；
- `approve` / `reject` / `activate` 只允许维护者入口（CLI/API 鉴权），
  agent 工具不暴露这三个方法；
- `activate` 必须从 store 取 `approved` 记录，不能只收一个字符串。

### 8.3 ExpressionSnapshot

```python
@dataclass(frozen=True)
class ExpressionSnapshot:
    snapshot_id: str
    genome_version_id: str
    task_signature: str
    role: str
    workspace: str
    selected_genes: list[SelectedGene]
    assembly_chain: list[str]
    rendered_hashes: dict[str, str]   # system_prompt/tool_schema/skill_block/compact_config
    degradations: list[Degradation]
    created_at: str
```

```jsonc
{
  "snapshot_id": "exp-…",
  "genome_version_id": "gv-…",
  "task_signature": "…",
  "role": "researcher",
  "workspace": "…",
  "selected_genes": [
    {"locus_id": "role:researcher#p3", "version": 1, "content_sha256": "…",
     "reason": "tier1", "rendered": true}
  ],
  "assembly_chain": ["PromptBuilderFactory", "SkillRegistry", "ToolRegistry", "CompactConfig"],
  "rendered_hashes": {
    "system_prompt": "…",
    "tool_schema": "…",
    "skill_block": "…",
    "compact_config": "…"
  },
  "degradations": [
    {"locus_id": "tool:foo", "reason": "capability-missing", "enforcement": "advisory"}
  ],
  "created_at": "…"
}
```

**不变式**：

- 只存引用与哈希，不存敏感正文；正文可回查 carrier；
- `genome_version_id` 必须能在版本链上解析；
- RSI/eval 运行 snapshot 写失败 → 本轮无效（不是“无退化”）；
- 普通 chat 可 best-effort，但失败必须发事件。

---

## 9. 待确认问题（影响施工）

| # | 问题 | 默认建议 | 阻塞 |
|---|---|---|---|
| 1 | `GoldenTask` 是否加 `role`，还是用固定 `eval_role`？ | 加可选 `role`，默认 `researcher` | D8-1 |
| 2 | replay overlay 用显式 candidate genome 还是全局上下文？ | 显式 candidate（无全局状态） | D7-3/D8-1 |
| 3 | ProposalStore 用 JSONL 还是 SQLite？ | JSONL append-only（与 genome_store 一致） | D7-2 |
| 4 | `activate` 重复调用是幂等还是拒绝？ | 拒绝（状态机已 activated），需新提案 | D7-2 |
| 5 | 30 个 stable locus 的提案是否允许 RSI 创建？ | 允许创建，只进 pending_review；禁止自动生效 | 长期 |
| 6 | A1' 用哪个 role / 条款？ | 先选 `researcher` 的一条 JSON/工具纪律条款 | D8-4 |
| 7 | prompt 条款级 locus 粒度？ | 先整段 role prompt；clause 级后续 | D8-2 |
| 8 | effect check 失败走 escalate 还是 reject？ | 新增 `InvalidReplay` → escalate（不计回滚） | D8-3 |

---

## 10. 来源

| 结论 | 来源 |
|---|---|
| D7 状态机/审批分离 | `gene-system-architecture-design-20261206.md` §4.5、§5 D7；`gene-foundation-design-memory-20261205.md` §9 F3 |
| D8 评测不消费 genome | `gene-foundation-design-memory-20261205.md` §9 F1/F4；`run_evals_llm.py:109-123`；`golden_eval.py:284-291` |
| 版本链修复 | 工作树 `genome_store.py` / `genome_version.py`；`tests/test_genome_persistence.py` 19 passed |
| 装配核 | `kernel/agent/loop/assembly.py`；`prompt/builder.py`；`harness_resolver.py` |
| 工具集/压缩 | `loop/core.py:1058-1066`；`session_controller.py:840` |
| 用户裁决 | `gene-config-agent-architecture-discussion-20261205.md` §3；`gene-system-principles-20261205.md` §3.1 |
| 30 locus | `gene-locus-manifest-20261206.{md,json}`；`scripts/dev/gene_locus_inventory.py` |

---

## 11. 诚实边界

- **D7-1/2/3/4 + D8-1/2/3** 已改代码并提交：
  `b8077b93`（D7 三段分离 + D8-1）、`6985f75e`（并行文档/门禁收口）、
  `af9236d2`（D7-4 + D8-2/3）；工作树 clean。
- **定向套件 329 passed**（含 `test_proposal_store.py` 11、
  `test_rsi_proposal_cli.py` 6、`test_replay_overlay.py` 3、
  `test_expression_snapshot.py` 6、`test_eval_runner_assembly.py` 2、
  `test_a1_prime_flow.py` 2）。
- **全量（最终）**（`cov_gate --run`，`-n 12`）实测 **9,349 passed /
  185 skipped / 15 xfailed / 0 failed**。
- **`scripts\\batch_gate.cmd`（最终）ALL GREEN**（含新鲜覆盖率日志；
  A 92.9（锚 93.0）/ B 88.6 / C 92.8 / H 86.0 / 合计 89.3%（锚 89.4%），
  未跌破方向性锚；B/H 未达 90% 仍是已知缺口）。
- **D8-4**：A1' 离线全链已由 `test_a1_prime_flow.py` 覆盖。真实实测：
  基线 held-in 10 条 **0.9650**、held-out 5 条 **0.8200**（1 次 429）；
  候选 gate replay 10/10 条 HTTP 429，`SlotUnavailable` → rejected，
  **无 candidate metric、未批准/未激活**。实验因 provider 配额耗尽而未完成；
  不冒充 go/no-go 结论。读数见 `gene-a1-prime-reading-20261206.md`。
- 版本链修复来自并行会话，已随 `b8077b93` 入库。
- **D7-3 是进程内 overlay，不是计划首选的显式 candidate 注入**；全局单槽的
  并发隔离风险仍在，后续可切换显式 `harness_source`。
- A1' 成本数字（1 提案 + 1 次 gate ≈ 20 次 LLM 调用）是设计推算，不是本轮实测；
  真实实验开工前须先跑冒烟。

### 11.1 提交边界（待维护者确认）

**可归入 D7 批次（本轮新增/修改）**：

- `src/agentnodes/kernel/evolution/proposal_store.py`（新）
- `src/agentnodes/kernel/evolution/proposal_service.py`（新）
- `src/agentnodes/interfaces/rsi_host.py`
- `src/agentnodes/interfaces/cli/commands/rsi.py`
- `tests/test_proposal_store.py`（新）
- `tests/test_rsi_proposal_cli.py`（新）
- `tests/test_replay_overlay.py`（新）

**可归入 D8-1 批次**：

- `src/agentnodes/evals/run_evals_llm.py`（`_run_one` 部分；同文件另有并行
  会话的 `_repo_root` / `_default_workspace` 路径修复，需用 `git add -p`
  或等其先提交）
- `src/agentnodes/evals/scorecard.py`（GoldenTask 可选 role/task_signature）
- `tests/test_eval_runner_assembly.py`（新）

**混合文件（含并行会话改动，不能简单整文件 stage）**：

- `kernel/evolution/genome_proposals.py`：并行会话的 `PENDING_REVIEW` 状态机
  + 本轮接续；
- `kernel/evolution/validation_gate.py` / `interfaces/rsi_wiring.py`：
  本轮 D7-1/3；
- `genome_store.py` / `genome_version.py`：并行会话的版本链修复（本计划只依赖，
  不主张归属）；
- `docs/INDEX.md` / `gene-system-memory` / `framework-and-principles-v1.2.md` /
  `框架与理念 · v1.2.html` / `architecture-diagram.html`：并行会话的文档改动
  + 本轮数字同步；
- `docs/design/gene-d7-d8-executable-plan-20261206.md` 等新文档：本轮。

**建议**：由维护者裁决二选一——
(a) 把 D7 状态机视为“接续工作”整体收口，一个 commit 包含上述混合文件；
(b) 等并行会话先提交版本链/文档，再把本轮 D7-2/3 作为独立 commit（需要
`git add -p` 或先 rebase/整理）。在裁决前**不提交**，避免吞并他人改动。

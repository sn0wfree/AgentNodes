# AgentNodes 代码质量全面扫描报告（2026-12-04）

## 0. 审计口径

| 项 | 内容 |
|---|---|
| 分支 | `refactor/session-lifecycle-kernel` @ `469d079c` |
| 工作区 | **有未提交改动**（`.shard-timings.json`、`tests/conftest.py`、`kernel/agent/telemetry/legacy_audit.py` 等 11 项）。本报告基于当前工作树，只读扫描，**未修改任何源码** |
| 范围 | `src/agentnodes/` 474 个 Python 文件 / 77,812 有效行 / 3,695 个函数；API 路由 6 个模块；权限与会话核心 |
| 工具 | `ruff check src`（可用）+ 内置 AST/正则自写扫描器；`bandit` / `vulture` / `radon` / `pylint` 本机未安装，未安装依赖 |
| 方法 | AST 结构扫描 + 引用计数 + 逐文件人工复核关键路径。所有"问题"均做过反证，已排除项见 §5 |

**结论概览**：未发现可直接利用的 P0 漏洞或数据丢失路径。本轮最高优先级为 **P1**，共 5 项；P2 共 5 项。真正值得先动的不是"增加复用"，而是**补门禁、删已标记死代码、拆核心巨型函数**。

---

## 1. P1 — 本轮最高优先级

### P1-1 `batch_gate` 不检查圈复杂度，14 处 C901 已在线上

- **位置**：`src/agentnodes/` 共 14 处。核心路径三处最重：
  - `interfaces/api/routers/chat.py:625` `_install_chat_event_bridge` — **复杂度 43**
  - `apps/chat/send_turn.py:242` `_event_bridge` — **复杂度 35**
  - `kernel/agent/loop/engine.py:439` `run_stream` — **复杂度 24**
  - 其余：`send_turn.py:501`(18)、`chat.py:769`(20)、`gateway/session_controller.py:327`(21)、`kernel/runtimes/graph_engine.py:449`(21)、`kernel/context/breakdown.py:142`(24)、`telemetry/legacy_audit.py:306`(25，位于未提交改动中)
- **影响范围**：这三处恰好是事件桥、流式执行、SSE 翻译——本仓历史事故最密集的区域（R-008/R-016/R-018 的教训都在此）。`pyproject.toml:127` 已配置 `C90` + `max-complexity=15`，但 `scripts/batch_gate.cmd` 的 9 步不含 `ruff`，所以**门禁全绿并不代表复杂度没回退**。
- **执行步骤**：
  1. 把 `python -m ruff check src` 作为第 10 步加入 `scripts/batch_gate.cmd`（先只报不拦，跑一周观察）。
  2. 按 R-019 注入一个复杂度 >15 的函数，确认门禁真的会红；确认目标文件不在豁免清单里。
  3. 按排名拆 top 3：`_install_chat_event_bridge`（见 P1-3，直接删）、`_event_bridge`（按事件类型分派表）、`run_stream`（先拆 `_run_stream_iteration`）。
- **验证**：`scripts\batch_gate.cmd`；`python -m ruff check src --output-format concise`；全量 `pytest -n 12 --dist loadgroup`。
- **预期效果**：`C901` 从 14 → 0；把"巨型函数"从可被接受变成会被拦下的回归。

### P1-2 shell 提权拦截是字符串 glob，存在结构性绕过

- **位置**：`kernel/permission/schema.py:100-126`（`DEFAULT_HARD_DENY`）、`kernel/agent/builtin_tools/shell_tools.py:26-33,112-120`
- **现状**：H2 提权规则是 `HardDenyRule("shell", "sudo *", ...)`，对**整条命令串**做 `fnmatch`（`evaluator.py:303-339`）。`shell_tools.py` 自身只有 6 条固定子串黑名单：`rm -rf /`、`mkfs`、`:(){ :|:& };:` 等。
- **可绕过形态**（均可被 `string.lower()` + `fnmatch` 放过）：`sudo  echo x`（双空格）、`env sudo echo x`、`bash -c 'sudo echo x'`、`$(printf sudo) echo x`、`python -c "import shutil; shutil.rmtree(...)"`。`schema.py:97-99` 的注释已诚实承认 shell 重定向（`echo x > .agentnodes/...`）拦不住。
- **影响范围**：仅在 `allow_shell_tools` opt-in 开启时可达（默认不注册），默认仍为 ASK；因此**不是可直接利用的漏洞**，是纵深防御缺口。但 AGENTS.md 原则 9 的 `pkill -f` / `rm -rf` 红线目前只靠提示词 + 6 条子串，不是强制。
- **执行步骤**：
  1. `evaluator._extract_target` 对 shell 增加 `normalized_command`：按 `shlex` 词法取首命令与 flag，hard_deny 同时匹配 raw 与 normalized。
  2. 补规则覆盖 `env * sudo*`、`bash -c *sudo*`、`python -c *rmtree*` 等；黑名单改为命令词 + 参数结构，不用子串。
  3. 按 R-019 对每条规则注入违规验证：改一个测试文件 → 跑 → 恢复 → 确认 rc≠0。
  4. 若 shell 要在 CI/非交互下开放，必须加 OS 沙箱；文本层永远做不到强制。
- **验证**：`tests/test_permission_real_shapes.py`（已有 13 条真实形态用例）扩展新绕过；`python -m pytest tests/test_permission_real_shapes.py -q -p no:hypothesispytest -p no:hypothesis`。
- **预期效果**：把"能读到的文本"升级为"能解析出的命令结构"，消除 5 类已知绕过；诚实保留"无 OS 沙箱即非强制"的边界说明。

### P1-3 `routers/chat.py` 约 300 行已标记 DEPRECATED 的双份实现

- **位置**：`interfaces/api/routers/chat.py:474-521`（`_install_answer_persister` + `_persist_answer`，约 48 行）、`:621-870`（`_install_chat_event_bridge` 及其 4 个闭包，250 行）。注释明写 **"DEPRECATED（2026-11-19，3a.4 裁决）：生产零调用；下一版本删除"**。
- **影响范围**：文件 1215 行中约 **25% 是不可达代码**；同时它们把 `_install_chat_event_bridge` 的圈复杂度（43）永久留在门禁视野里。`_send_via_gateway`（`:523-604`）仍被 `send_async` / `send_sync` 调用，**不可删**。
- **卡点**：被 8 个测试文件引用（`test_chat_events.py`、`test_r7_sink_and_wait.py`、`test_w3_sse_seed.py`、`test_r2_consumer.py`、`test_chat_control_contract.py` 等），属于 R-016 的"出口网"。
- **执行步骤**（严格按 R-020：删除是末位工序）：
  1. 先迁测试锚到 `apps/chat/send_turn.py` 的真实 seam；逐文件 `git diff` 复核（R-011）。
  2. `pytest --collect-only -q` 确认收集数未意外下降；单文件跑一遍看耗时（防打真网络）。
  3. 删除主体，单独一个 commit；删后立即重跑全量 + `batch_gate`。
  4. 同步 `docs/architecture-diagram.html`（行数变化会触发 `test_architecture_diagram_matches_code`）。
- **验证**：`pytest tests -n 12 --dist loadgroup`；`scripts\batch_gate.cmd`；`python scripts/arch/sync_architecture_diagram.py`。
- **预期效果**：router 1215 → 约 900 行；C901 违规减少 2 处；删除后零行为变更（测试锚迁移前后逐项对拍）。

### P1-4 `AgentLoop.__init__` 291 行 / 44 个参数

- **位置**：`kernel/agent/loop/core.py:315`，`AgentLoop` 类 1478 行 / 40 个方法；`_run_loop_core` 同文件 `:1294`（270 行）。
- **影响范围**：44 个构造参数意味着至少 10 个协作者没有被提取。任何新增能力都要改构造器 → 所有构造点与测试同步修改。注意：这与 `AGENTS.md`/`.rules/rules.md §7` 的"不把构造参数并进 settings"**不冲突**——那是运行时对象，应打包成 dataclass 参数对象，不是塞进配置层。
- **执行步骤**：
  1. 先把 44 参数按职责分组统计真实共现率（哪些参数总是一起传），不要凭直觉分组。
  2. 提取 3 个内部 dataclass：`LoopLLMDeps`（client/config/事件）、`LoopToolDeps`（registry/hooks/权限）、`LoopRuntimeDeps`（budget/策略/存储）。
  3. 保留旧签名作过渡（内部转成 dataclass），分 3 批迁移调用点，每批跑全量。
  4. 用 `serena` 的 `find_references` 或 AST 引用扫描确认构造点全集，不靠 grep。
- **验证**：`pytest tests -n 12 --dist loadgroup`；`scripts\batch_gate.cmd`；架构图同步；建议同时对 `LoopResult` 事件序列做绝对值断言（R-009）。
- **预期效果**：`__init__` 291 → 约 60 行；参数 44 → 3 个协作者对象；新增能力的改动面从"所有构造点"降为"一个 deps 定义"。

### P1-5 单轮 chat 请求重复加载 LLM 配置 3 次

- **位置**：`interfaces/api/routers/chat.py:167`（`_build_llm_config`）、`apps/chat/send_turn.py:451`（`_precheck_history` 内）、`send_turn.py:519`（`_admit_images`）、`kernel/session/service_attempt.py:133`（`_run_attempt`）。正常路径 `prevalidated_history` 虽跳过一次，仍有 **3 次** `LLMConfig.load()`。
- **现状**：每次 `load()`（`foundation/llm/config.py:279`）都会 `_try_load_dotenv()` + 读 bridge JSON + 合并环境变量 + 4 层 merge。
- **影响范围**：所有 chat 请求；子 agent 每调用一次还会在 `kernel/agent/builtin_tools/subagent_tool.py:258` 再加载一次。单次成本不高（毫秒级），但乘以轮数和并发很明显，且每次读取的结果本应一致。
- **执行步骤**：
  1. 在 `SendTurnDeps` / `HistoryDeps` 增加一个 `cfg` 字段，由组合根在请求入口加载一次并透传。
  2. `_precheck_history` / `_admit_images` / `_run_attempt` 改为消费注入的 cfg；保留 `None` 时自行 load 的降级以兼容直测。
  3. 加一条测试断言"单轮至多 1 次 `LLMConfig.load()`"（monkeypatch 计数）。
- **验证**：`pytest tests/test_chat*.py -q -p no:hypothesispytest -p no:hypothesis`；全量 + gate。
- **预期效果**：每轮减少 2 次文件 I/O + JSON 解析 + dotenv 调用；配置读取口径统一，消除"同一轮里配置不一致"的可能。

---

## 2. P2 — 建议排期处理

| 编号 | 问题 | 位置 | 影响范围 | 执行要点 | 预期效果 |
|---|---|---|---|---|---|
| P2-1 | 149 处 `except: pass` / 447 处宽泛 `except Exception` | 全仓；重点 `kernel/session/state/event_store.py:284-289`（投影失败只 warning） | 投影失败时 `messages` 表缺 assistant 消息，前端刷新后丢消息；失败不可观测 | 给投影失败加计数与 rate-limited 告警；对 `run.answer` 的投影失败引入一次重试；禁止新增裸 `pass` | 失败从"静默"变"可发现"，R-009 的正向前提得到满足 |
| P2-2 | `create_task` 未持有引用 | `apps/goal/completion_strategy.py:122`、`interfaces/api/app.py:187`（局部变量） | 任务可能被 GC 中断；无异常出口 | 用 `self._bg_tasks: set[Task]` 持有 + `add_done_callback(discard)`（参照 `session/service_queue.py:193` 的写法） | 消除 fire-and-forget 的生命周期不确定性 |
| P2-3 | `_run_attempt` 的 `cfg is None` 出口缺终态信号 | `kernel/session/service_attempt.py:167-171` | 该分支标记 failed 并 emit `ATTEMPT_FAILED`，但**没有** `agent_done` 和 `_signal_attempt_done`；对比 `:1096-1121`、`:1238-1253`、`:1255-1270` 都做了。`wait=true` 请求会挂到超时 | 补齐两步；或删掉该分支（`LLMConfig.load()` 注解为 `-> LLMConfig` 且恒返回实例，当前不可达） | 所有终态出口一致，消除潜在的 300s 挂起 |
| P2-4 | 110 个 ≥80 行函数，合计 13,488 行（17% 代码在 3% 函数里） | 分布见 `loop/core.py`、`apps/goal/store.py`、`session/service.py` | 复杂度集中，与 P1-1/P1-4 重叠 | 不全面铺开；只处理 `session/service_attempt.py:133 _run_attempt`(281) 与 `session_controller.py:327 _execute`(244) | 单文件认知负荷下降，为后续重构腾出空间 |
| P2-5 | 8 个测试文件锚定已退役实现 | 见 P1-3 | 删除动作被测试阻塞 | 与 P1-3 同批执行，不单独列为任务 | — |

---

## 3. 建议执行顺序（对齐 R-020：删除永远是末位工序）

1. **P1-1 补门禁**：先把 ruff C901 接入 `batch_gate` 并注入违规验证——这是所有后续改动的安全网。
2. **P1-5 配置透传**：改动面小、风险低，先建立一个可验证的"小胜"。
3. **P1-4 拆 `AgentLoop.__init__`**：分 3 批，每批全量 + gate。
4. **P2-1 / P2-2 / P2-3 修补可见性与生命周期**：可与 3 并行，但每个单独 commit。
5. **P1-3 迁测试锚 → 删 300 行**：删除放在本轮最后，单独 commit。
6. **P1-2 shell 结构防御**：需要独立的绕过测试集，建议单独立项。

每一批都必须执行 `.rules/rules.md §2.4` 的提交前清单：`git status/log` → 全量 pytest（`-n 12 --dist loadgroup`）→ `batch_gate.cmd` → 架构图同步 → 设计文档回填实测数字（R-012）。

---

## 4. 本轮重点反证：看起来是问题、实际不该动

这些是扫描中命中模式但**经复核确认不是缺陷**的点，列出来避免后续重复劳动或误删：

| 命中 | 复核结论 |
|---|---|
| `web_session.py:275` f-string SQL `UPDATE sessions SET {set_clause}` | `set_clause` 由 `fields` 字典的**内部固定字段名**拼接，值全部走 `?` 占位符。不是注入 |
| `schedule.py` 5 个路由带 `session_id` 但无直接 `enforce_session_owned` | 统一经 `_load_job_owned` → `_require_owner` → `enforce_session_owned`；IDOR 链完整（`2026-11-19 批1` 已修） |
| `AuthMiddleware.PUBLIC_PREFIXES` 含 `/api/system/`、`/api/admin/` | `/api/system/` 的非 GET 会 break 出公开分支走认证；admin 端点逐个校验 `X-Admin-Token`（`hmac.compare_digest`）；`GET /llm` 的 api_key 已 mask |
| `kernel/agent/loop/tools.py:276` `time.sleep` 在 async 函数里 | 位于 `if async_mode: await asyncio.sleep(...)` 的 **else 分支**（同步模式），正确 |
| `event_store.py` 每个 emit 调 `_flush_projector` | `Projector.FLUSH_ON` 只含 5 类事件（`message_received` / `assistant_message` / `compact` / `compact.ended` / `iter_start`），`text_delta` 不触发落库，不是写放大 |
| `deepseek.py` ↔ `siliconflow.py` 36 处重复窗口 | diff 确认两者**已经**配置驱动，Python 侧只剩 DSML 装配 + 3 个常量。抽基类省约 20 行，但会重演 R-014 记录的"抽象空转"（`LoopStrategy` L7–L8、`LoopSpec` 零消费者）。**结论：不动** |
| `session/service.py:673-678` 队列消费者退出竞态 | `finally` 里会重查队列，非空则重启消费者，并同步 `_processing_sessions`；exit-vs-enqueue handoff 已处理 |
| `_run_attempt` 4 个 try 无 finally | 逐出口复核：`cfg=None`(P2-3 例外)、timeout、cancelled、exception 均显式收尾；不是普遍缺 finally |

---

## 5. 扫描方法附注

- 函数长度与分布：AST 遍历 `FunctionDef` / `AsyncFunctionDef`，取 `end_lineno - lineno + 1`。
- 重复窗口：连续 6 行非注释非空语句归一化后取 MD5，跨文件统计；已排除 import 与纯长度 <120 字符的块。该方法是**线索**不是判定，P1-3 的重复经人工复核才定性为迁移残留。
- 鉴权覆盖：AST 列出所有 `router.*` 装饰函数及其参数，再人工追 `_require_owner` / `_load_job_owned` 等间接包装——直接 grep `enforce_session_owned` 会产生假阳性。
- 优先级口径：**P0 = 可直接利用漏洞或数据丢失**（本轮 0 项）；P1 = 确定存在且影响核心路径；P2 = 影响可控或需排期。

---

## 6. 执行记录（2026-12-04，实测回填）

| 批次 | 改动 | 验证结果 |
|---|---|---|
| P1-1 补门禁 | `scripts/batch_gate.cmd` 新增第 14 步；`scripts/arch/check_complexity_baseline.py` + `tests/baselines/complexity_anchor.json`（基线 14，只拦增长）；`.rules/rules.md` 从 9 步对齐到 14 步 | 注入复杂度 18 的探针 → 门禁红（`15 > baseline 14`）；删探针后绿；完整门禁 ALL GREEN |
| P1-5 配置透传 | `SendTurnDeps` / `HistoryDeps` 增加 `llm_config`；单次 turn 只解析一次 LLMConfig；新增 2 条计数回归测试 | 相关用例 54 passed；全量 **8995 passed / 185 skipped / 2 xfailed**；门禁 ALL GREEN |
| P1-4 拆 `__init__` | `kernel/agent/loop/core.py::__init__` **301 → 135 行**，拆为 `_fold_spec` / `_init_core_state` / `_init_strategy_and_context` / `_init_tools_and_controls` / `_init_runtime_tail`；44 参数签名保持不变 | 相关用例 155 passed；全量 8995 passed；架构图与两份框架文档体量数字已同步；门禁 ALL GREEN |
| P2 修补 | 投影失败计数 + 只读属性 `projection_failure_count`；`complete_goal` 持有后台任务引用；`_run_attempt` 的 `cfg is None` 出口补 `agent_done` 与等待者信号 | 全量 8995 passed；门禁 ALL GREEN |
| P1-3 测试锚迁移（**未删除**） | 新增 `tests/bridge_anchor.py`；6 个测试文件、16 处锚点迁到 `apps.chat.send_turn` 真实 seam | 相关用例 77 passed；全量 8995 passed；门禁 ALL GREEN；生产侧 297 行**仍未删除**，等待维护者确认 |

**实测修正**：报告中 P1-5 原写「service_attempt.py:133 也参与单轮加载」——经复核，当前 chat 走 gateway → SessionController，`SessionService._run_attempt` 不在热路径；实际是预检 1 次 + 图片准入 1 次，已收敛为 1 次。gateway 的配置加载是进程级，未改。

**未执行 / 需另立批次**：
- 297 行 DEPRECATED 代码删除（等确认；测试锚已迁完，删除动作本身尚未执行）。
- 44 参数签名 → 参数对象：全仓 **129 个构造点**（src 6 + tests 123，40 种参数组合），一次性迁移违反 R-011 的逐文件复核纪律，需单独批次。
- shell 结构防御（P1-2）：需独立绕过测试集，本轮未动。

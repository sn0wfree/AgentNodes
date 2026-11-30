# M2-A 快修包实施方案（2026-11-30）

> **性质**：实施方案（doc first）。用户已裁决 D1-D5（见
> [m2-baseline-findings-20261130.md §7](./m2-baseline-findings-20261130.md)）：
> 可信自托管 / legacy 双轨另批删除 / 审批完整落 DB / 只修实际缺口。
> **范围**：6 项全 S 级快修，只改 gateway 生产侧与 L1 门禁；不碰将删的 legacy 路径。
> **接入点**：由并行只读取证逐项实读确认（file:line 见下文）。

## 1. A3-G2 · Gateway consumer 统一在 lifespan 启动（含 --reload 分支）

**现状**：`interfaces/cli/commands/server.py:16-52` 的 `_start_gateway_consumer()`
含 recover（:35）+ 配置指纹（:44）+ `start_consumer(kinds={CHAT})`（:47）；
仅非 reload 分支（:127/:173）调用。`--reload` 分支（:102-118/:155-166）走
uvicorn factory，无人调用。`api/app.py:23-29` `create_app` 无相关参数，
lifespan（:77-125）无 consumer 挂钩。`start_consumer`（gateway.py:632-657）
线程存活时 no-op（幂等），`stop_consumer`（:704-710）可关。

**改法**：

1. 把 recover / 指纹 / start 的启动逻辑收拢为 `_start_gateway_consumer()`
   等 4 个 helper（app.py 模块级，降低 `create_app` 复杂度），在 `create_app`
   的 lifespan 启动段调用；`finally` 中补 `_shutdown_gateway_consumer()`；
2. `create_app` 新增 `start_gateway_consumer: bool = False` 参数（显式
   opt-in）——CLI 两分支通过参数/partial 显式传 True：非 reload 直接给
   `create_app(start_gateway_consumer=True)`；reload 分支把
   `functools.partial(create_app, start_gateway_consumer=True)` 作为 factory
   传给 uvicorn（uvicorn 支持 callable factory）。
   **实施修订（真机踩坑）**：原方案曾用 env 开关 `AGENTNODES_START_GATEWAY_CONSUMER`，
   但 CLI 测试里 `os.environ[...] = "1"` 是**直接赋值**，monkeypatch 无法自动
   还原 → 污染后续 P51/r2 测试的 `create_app()`，导致真实 consumer 抢先构造
   gateway 单例、FakeClient 注入失败（P51 8 例 + r2 1 例全量失败）。
   改为纯显式参数后彻底消除全局状态；不探测 pytest、不读 env；
3. 删除 CLI :127/:173 两处旧调用，避免双重语义；保留日志
   `[STARTUP] gateway consumer started`。

**验收**：非 reload / reload 两分支启动后发一条 chat 消息均能执行；
单测 `create_app()` 默认不起线程（`tests/test_cli_server_cmd.py`、
`tests/test_gateway_entry.py` 覆盖）；进程退出 consumer 被 stop。

## 2. A3-G1 · attempts 僵尸行启动收敛为 failed

**现状**：`kernel/session/db.py:194-218` attempts.status 无 CHECK 约束；
`models.py:31-39` 枚举 pending/running/waiting_user/completed/failed/cancelled；
`Attempt.from_dict`（:188-199）严格解析。`apps/chat/attempts_query.py:59-73`
已用 `gateway.attempt_state()` 丢弃僵尸行（仅查询侧显示过滤，行永不收敛）。
前端 `stores/chat.ts:507-568` 按 running/queued/failed 三态消费。

**改法**：复用 `failed` 枚举（**不新增 INTERRUPTED**——避免 DDL、枚举解析、
前端映射三处联动）：

- 在 lifespan 启动段（与项 1 同处，顺序：先收敛再起 consumer）执行
  `UPDATE attempts SET status='failed', error='interrupted by restart',
  completed_at=<now> WHERE status IN ('pending','running')`；
- 连接**不用** `_get_db()` 的 thread-local 长连接——lifespan 跑在事件循环线程，
  该缓存连接会长期持有写锁，测试/多工作区下别的线程 INSERT 直接
  `database is locked`（真机教训：全量 18 例 search_like + 8 例 P51 被此击垮）。
  改为函数内 `sqlite3.connect(...timeout=10)` 自管短连接、用完即关；
- 记录收敛行数到启动日志；`eligible` 判定只认 STATUS 列文本，不依赖 DB CHECK。

**验收**：构造 pending/running 行 → 重启 create_app → 行变 failed 且
error 明示；`attempts_query` 与前端不需要改动
（`tests/test_chat_attempts_query.py`、`tests/test_session_db_unit.py`）。

## 3. G2 · goal IDOR kill-switch 收紧

**现状**：`goal.py:21-37` 三条旁路：canonical `AGENTNODES_ENFORCE_STUDY_IDOR`
（:30）、legacy `..._LEGACY`（:32）、`SR_ENFORCE_STUDY_IDOR`（:34 经
`get_legacy`）。默认全部强制——是显式逃生门，不是默认漏洞（复核 §6.1）。

**改法**：

- 只保留 :30 一处判断；删除 :32-35 的 legacy/historical 旁路；
- 在 lifespan 启动段用 `foundation/config/settings.py:94-95` 的
  `legacy_usage()` / `resolve_canonical()` 检测残留旧名，打一次 warning
  日志「旧环境变量已忽略，请改用 canonical 名」；
- 文档（部署说明）补一句「关闭 IDOR 校验需显式设置 canonical 变量，
  仅限可信内网排障」——文档改动并入本批。

**验收**：canonical=0 → 旁路生效；legacy=0 → 不再旁路且 warning 出现
（`tests/test_api_goal_router.py`）。

## 4. G9 · gateway 路径 plan 模式禁 shell 工具

**现状**：`gateway/singleton.py:186-205` `_gate_shell_tools` 只在构造时改
进程级 `registry._tools`，无 per-request 视图；注释明说 plan 恒禁靠 evaluator
ASK 兜底。`session_controller.py:337-342` 从 payload 取 `allowed_tools`，
:370-374 把 mode 写入 state，:621-628 以此构造 AgentLoop——请求级拦截点。
`apps/chat/policy.py:25,28-41` 已有 `shell_tools_enabled(mode)`（plan 恒禁），
`loop_events.py:233-245` 的 `_PLAN_READONLY_TOOLS` 可复用。

**改法**：在 `session_controller.py` 的 `_build_engine()`（约 :621）之前，
若本轮 mode 命中 `SHELL_BLOCKED_MODES`（从 L2 policy 导入——层向 L3→L2
**禁止**！改用 kernel 本地只读集合，或由 payload 携带的 `allowed_tools`
直接决定），把 `_turn_allowed_tools` 收敛为 `_PLAN_READONLY_TOOLS` 的交集，
并显式剔除 `shell` / `run_bg_command`。**注意层向**：kernel 不得 import
apps（层矩阵会拦），常量从 `kernel/session/loop_events.py` 取。

**验收**：plan 请求下 registry 即使含 shell 工具，AgentLoop 可见工具集
无 shell/run_bg_command；非 plan 行为零变化
（`tests/test_gateway_permission_wiring.py`、`tests/test_tool_gateway.py`、
`tests/test_session_controller.py`）。

## 5. A3-G8 · 工具拒绝专用事件 `tool.denied`

**现状**：`agent/tools/gateway.py:62-70` 拒绝仅返回 JSON error envelope，
无 session 上下文。`event_v2.py:69-225` 注册表由 `dir()` 自动收集新常量
（:227-231），工具段 :105-110、TOOL_ERROR :128、权限 :115-116。
`loop_events.py:69-130` forwarder 把任意事件透传 `event_bus.emit`；
构造于 `service.py:1322-1357`。SSE 由 `composition.py:139-162` `_push_event`。

**改法**：

- `EventType` 增 `TOOL_DENIED = "tool.denied"`；
- **实施修订（实读发现）**：原方案首选 composition.py 的 permission 回调，
  但 evaluator 的 `on_decision` dict **不带 session_id / tool_call_id**，且
  `rule` 字段是字符串而非 dict——无法在 L1 组装带归属的事件。改为在
  `kernel/agent/tools/core.py` 的两处 DENY 分支（ainvoke 异步 :698、
  invoke_sync 同步 :795）直接 emit：那里有 `ctx.session_id` / `ctx.message_id`
  / 工具名 / target / 规则，复用既有 `ctx.emit_event`（display tools 同款 SSE
  出口），层内合规、zero cross-layer injection；
- 投影不挂 handler（纯观测事件，不影响消息状态）；
- 前端接线**仅列出不改**：`sse.ts` / `chat.ts` 若要显示拒绝提示，另批做。

**验收**：模拟 DENY → SSE 收到 `tool.denied` 帧、event_log 有对应行；
既有 deny 行为零变化（`tests/test_event_v2.py`、`tests/test_event_fanout.py`）。

## 6. G11 · schedule workspace 路径校验

**现状**：`schedule.py:106-111` 只验 `exists()`，:136 原样落库；
`scheduled_research/executor.py:172-176,202-206` 同样只验存在，:286-293
把 `job.workspace` 直接拼进子进程命令。`kernel/agent/sandbox/legacy.py:132,
164-234` 有 `PathWhitelist.resolve_write` / `PathValidationError`；根来自
`settings.py:164` 的 `AGENTNODES_WORKSPACE` 或 gateway singleton cwd 回退。

**改法**：

- create 时经 `foundation/utils/path_scope.resolve_workspace()` 校验：
  必须存在且是目录、不得是盘符/卷根或用户主目录根，否则 400；
- executor 派发前后复用同一判据做纵深防御（即使 DB 被手工改坏也不执行）；
- **实施修订（实跑发现）**：原方案写的是「必须位于 settings 工作区根内」，
  但 `workspace_path` 的设计本就是**显式覆盖**默认工作区（多工作区部署 +
  既有 23 例契约测试用 tmp_path 覆盖），强制 containment 会把合法用法
  全部打断。D1=可信自托管下，威胁目标是防误配/宿主敏感根，而非锁死目录，
  故改为上述 2 条判据；错误信息保留 `workspace_path` 字样兼容既有断言。
- 判据放在 L4 foundation 新模块（L1 router 与 L2 executor 双向合规），
  不复用 `PathWhitelist`——后者约束的是工作区内的相对 write/read roots，
  与本项「外部传入的 workspace 根」互补而非同类。

**验收**：workspace_path 指向不存在/文件/卷根/主目录根 → 400 且无 job 落库；
正常路径（含显式覆盖工作区的 tmp_path）行为零变化
（`tests/test_api_schedule_router.py`、`tests/test_scheduled_executor.py`）。

## 7. 实施顺序与批次

1. 项 2（lifespan 收敛与项 1 同处，先收敛再起 consumer）
2. 项 1（consumer 统一 lifespan 启动 + CLI 两分支显式 opt-in）
3. 项 3 / 6（独立 L1 门禁与校验）
4. 项 4（请求级工具收敛，注意层向）
5. 项 5（事件注册表新增后 emit）

每完成一项：定向测试 → 全量 pytest → batch_gate → 路径限定中文 commit；
6 项可一批提交（全 S 级、同主题 M2-A）或拆 2 批（1+2 一批、3-6 一批），
视测试时长决定——默认一批。

## 8. 部署披露（D1=a 可信自托管）

按 D1 裁决，以下限制**以部署文档披露代替沙箱建设**——本仓库不承诺
OS 级隔离；使用者应只在可信内网/单机环境授予 shell 与网络工具权限：

- `shell` 工具以 `subprocess.run(shell=True, cwd=workspace)` 执行（六条
  字符串黑名单仅挡明显破坏命令）——**opt-in 后等同主机级执行**，不是
  安全边界；
- `webfetch` 无 SSRF/host 白名单，`StaticSandbox.allow_network` 是 stub；
- 隔离 worker 未接生产（POSIX 禁用）；
- 多用户隔离 = 应用层 RBAC + owner 过滤，**无 OS 级 per-user 隔离**；
- 关闭 goal IDOR 校验需显式设置 canonical `AGENTNODES_ENFORCE_STUDY_IDOR=0`，
  仅限可信内网排障，旧名已忽略。

（业界依据：Claude Code 官方明确「权限规则不是安全边界」；三大
self-hosted 平台均为应用层 RBAC；Windows 原生沙箱生态缺失——见
[m2-industry-practices-20261130.md](./m2-industry-practices-20261130.md)。）

## 9. 不做（裁决边界）

- 不做 shell 沙箱 / 隔离 worker / 网络限制（D1=a，另立项）；
- 不碰 legacy `send_message` / `_session_queues` / 旧超时（D2=b，另批删除）；
- 不做审批持久化（M2-C 单独批，D3=a 完整版）；
- 不改 authz 4 个特例 wrapper（D4=a，仅审计记录）；
- 不动用户真实会话数据、不 push。

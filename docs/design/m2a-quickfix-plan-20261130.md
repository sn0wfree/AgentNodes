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

1. 把 recover / 指纹 / start 的启动逻辑收拢为一个可复用函数（可放
   `interfaces/api/composition.py` 或 app.py 内），在 `create_app` 的 lifespan
   启动段调用；`finally` 中补 `stop_consumer()`；
2. `create_app` 新增 `start_gateway_consumer: bool = False` 参数（显式
   opt-in）——CLI 两分支通过 factory kwargs 显式传 True（reload 分支用
   `uvicorn.run(..., extra_kwargs/…)` 或等价方式注入；若 factory 无法传参，
   改为 env 显式开关 `AGENTNODES_START_GATEWAY_CONSUMER=1` 由 CLI 两分支设置，
   默认关——判据只用显式开关，不探测 pytest）；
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
- 连接复用 `kernel/session/db.py:_get_db()` / `_ensure_schema(conn)`；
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
- 在**有 session 上下文的层** emit：首选 `composition.py` 的 permission
  回调（:178-205，同款 on_request 钩子）已能感知拒绝 decision——在
  decision=DENY/ASK-timeout 时经 event_bus emit（带 tool_name / reason /
  attempt_id），复用现有 SSE fanout；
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

- create 时取已 resolve 的 workspace 根，`target = Path(req.workspace_path).resolve()`，
  要求 `target.is_relative_to(root)` 且是目录，否则 400（错误文案明示根）；
- executor 派发前复用同一判据做纵深防御（即使 DB 被手工改坏也不执行）；
- 复用现有 `PathWhitelist` 而非新写路径逻辑；调用方在 L1/L2，层向合规。

**验收**：workspace_path 指向根外/文件/不存在 → 400 且无 job 落库；
正常路径行为零变化（`tests/test_api_schedule_router.py`、
`tests/test_scheduled_executor.py`）。

## 7. 实施顺序与批次

1. 项 2（lifespan 收敛与项 1 同处，先收敛再起 consumer）
2. 项 1（consumer 统一 lifespan 启动 + CLI 两分支显式 opt-in）
3. 项 3 / 6（独立 L1 门禁与校验）
4. 项 4（请求级工具收敛，注意层向）
5. 项 5（事件注册表新增后 emit）

每完成一项：定向测试 → 全量 pytest → batch_gate → 路径限定中文 commit；
6 项可一批提交（全 S 级、同主题 M2-A）或拆 2 批（1+2 一批、3-6 一批），
视测试时长决定——默认一批。

## 8. 不做（裁决边界）

- 不做 shell 沙箱 / 隔离 worker / 网络限制（D1=a，另立项）；
- 不碰 legacy `send_message` / `_session_queues` / 旧超时（D2=b，另批删除）；
- 不做审批持久化（M2-C 单独批，D3=a 完整版）；
- 不改 authz 4 个特例 wrapper（D4=a，仅审计记录）；
- 不动用户真实会话数据、不 push。

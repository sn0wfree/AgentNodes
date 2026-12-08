# M2 基线取证：A2 身份/权限/隔离 + A3 任务生命周期/队列/SSE/Plan（2026-11-30）

> **性质**：取证记录（doc first，零代码改动）。对应
> [agent-capability-gap-closure-plan-20261129.md](./agent-capability-gap-closure-plan-20261129.md)
> §5 A2/A3、§6 M2「执行可信」。
> **方法**：两路并行只读取证（file:line 级证据）+ 既有真机观察（F8 批次）。
> 定性口径：已验证 / 部分可用 / 不可用 / 未验证——证据不足不转成新需求。

## 1. A2 现状（身份、权限与隔离）

### 1.1 认证

| 事实 | 证据 | 定性 |
|---|---|---|
| 密码 PBKDF2-HMAC-SHA256（260k 迭代 + 16B salt），旧 SHA-256 登录时自动升级 | `api/routers/auth.py:64-71,197-198` | 已验证 |
| Token = 自制 HMAC-SHA256 两段式（`b64url(payload).b64url(sig)`），TTL 86400s，常时比较+过期校验；**无吊销/刷新，改密不失效旧 token** | `api/auth_tokens.py:146-172,36` | 已验证（G8） |
| 密钥：env `AGENTNODES_JWT_SECRET` > `~/.agentnodes/jwt_secret`（O_EXCL+0600）；dev 兜底需显式 opt-in 否则 fail-loud | `api/auth_tokens.py:96-128,42` | 已验证 |
| 校验全在 L1 middleware：SKIP/PUBLIC 前缀表、`/api/admin/` 走 X-Admin-Token、禁用账号每请求校验且 DB 故障 fail-closed；token 可走 query（SSE） | `api/middleware.py:19-42,83,111-167,129` | 已验证 |
| admin.py X-Admin-Token 实现未逐行核验 | — | 未验证 |
| 角色仅 `role TEXT DEFAULT 'user'`，admin 判定只在 admin_users 路由 | `user_db.py:52`、`routers/admin_users.py:57-58` | 已验证 |

### 1.2 授权

| 事实 | 证据 | 定性 |
|---|---|---|
| 归属原语 `enforce_session_owned`：request.state.user_id → 查 sessions.user_id → 403/404 | `api/authz.py:20-57` | 已验证 |
| 覆盖点齐全：chat（9 处含 SSE events）/goal/permission/schedule（全端点 `_require_owner`）/web_session（list、search 按 user_id 过滤）/workflow 主链路 | `chat.py:180-1008`、`goal.py`、`schedule.py`、`web_session.py:239-544`、`workflow.py:60-711` | 已验证 |
| **workflow definitions 写端点（create/delete/copy）无归属隔离**：全局命名空间，任何登录用户可改/删他人定义 | `workflow.py:535,567,588` | 缺陷（G1） |
| **goal IDOR 存在环境变量 kill-switch**（`AGENTNODES_ENFORCE_STUDY_IDOR=0` 整体关闭归属校验） | `goal.py:30-34` | 缺陷（G2） |
| **user_id 仅 L1 门禁标记**：kernel 查询一律按 session_id（authz 直接读 kernel db），内核不感知用户——隔离=每端点手写 enforce，无纵深 | `authz.py:32-35` | 部分可用（G7） |

### 1.3 审批 / 权限网关

| 事实 | 证据 | 定性 |
|---|---|---|
| 评估链：hard_deny 不可覆盖 → 规则 last-match-wins → 只读工具 R0 自动放行 → 兜底 ASK → 非交互 ASK→DENY | `kernel/permission/evaluator.py:162-231` | 已验证 |
| **审批 pending/历史纯进程内存**（`_pending: tool_call_id → (Future, owner_session_id)`）；**默认 300s 超时自动 DENY(permanent=False)**；respond 即 set Future；permanent 规则写 `~/.agentnodes/permissions.yaml` 全局单文件（多用户共享规则集） | `kernel/permission/approvals.py:99,42,162-170,196-211,224-246` | 已验证（G3） |
| SSE 推送：gateway on_request → `PERMISSION_REQUEST` 事件 → `/api/chat/events`；前端经 `POST /api/chat/permission/respond` 批准（带归属校验） | `api/composition.py:165-207`、`kernel/events/event_v2.py:115`、`permission.py:31-79` | 已验证 |
| 审批 future 与 gateway consumer 线程的桥接（线程内 get_event_loop）未真机验证 | — | 未验证 |

### 1.4 Shell / 工具隔离

| 事实 | 证据 | 定性 |
|---|---|---|
| `allow_shell_tools` 链完整：L2 policy（env 控制；**plan 恒禁**在 policy 层生效）→ legacy service 默认 False → factory 剔除；gateway 路径按 env pop shell 工具 | `apps/chat/policy.py:25-41`、`service.py:533,1361`、`factory/chat_loop.py:172`、`gateway/singleton.py:216-235` | 已验证 |
| **gateway 路径 plan 不禁 shell 开关位**：注册表无 per-request 视图，plan 恒禁依赖 evaluator ASK 兜底（interactive=True 时 shell 是 ASK 而非禁） | `gateway/singleton.py:221-224` | 缺陷（G9，部分可用） |
| Plan 白名单 10 工具：read/list/websearch/webfetch/read_document/list_history/git_diff/list_skills/skill/tool_help | `kernel/session/loop_events.py:233-245`、`chat.py:84` | 已验证 |
| **shell 工具 = `subprocess.run(shell=True, cwd=workspace)`**：仅 6 条字符串黑名单、timeout 1-120s、输出截断；**无路径/网络约束**，可触达任意绝对路径（opt-in 后等同主机级执行） | `builtin_tools/shell_tools.py:26-33,125-130` | 缺陷·by-design（G4） |
| 隔离 worker（进程级独立解释器 + JSONL IPC + Windows Job Object 树杀）**未接生产**，POSIX 显式禁用；worker 内不做权限判定 | `tools/isolation.py:2-7,64-79`、`_isolation_win32.py:1-9` | 不可用·未接线（G5） |
| **网络零限制**：webfetch 任意 URL 无 SSRF/host 白名单；`StaticSandbox.allow_network` 是 stub（NotImplementedError） | `web_tools.py:99-155`、`sandbox/static_sandbox.py:85-89` | 不可用·无（G6） |

### 1.5 路径安全

| 事实 | 证据 | 定性 |
|---|---|---|
| 文件工具统一走 `PathWhitelist` → `sandbox/legacy.py`：拒绝对路径/UNC/盘符/`~`、resolve+relative_to 防 `..` 逃逸、root 白名单；**写根默认=整个工作区** | `file_tools.py:95-110`、`sandbox/legacy.py:164-319,149-151` | 已验证 |
| 无显式 symlink/TOCTOU 处理（仅靠 resolve 后 relative_to 间接防护，无打开时复检） | `sandbox/legacy.py:293-300` | 部分可用（G10，低概率） |
| **shell 工具完全绕过路径白名单**；**schedule.py `workspace_path` 来自请求体且仅验存在**，可指向宿主任意目录建定时任务 | `shell_tools.py:125-130`、`schedule.py:107` | 缺陷（并入 G4 / 新缺口 G11） |

## 2. A3 现状（任务生命周期、队列、SSE 与 Plan）

### 2.1 身份链

| 事实 | 证据 | 定性 |
|---|---|---|
| 生产路径（send_async）由 L1 生成 user_message_id / assistant_message_id / attempt_id（uuid4/hex12），先落 attempts 表再入 Gateway；事件（message_received / attempt.started / assistant_message）均带关联 id | `chat.py:231-246,287-298`、`db.py:194-216`、`store.py:236-261`、`service.py:630-645,1036-1043` | 已验证 |
| `event_log.session_key/run_id` 列恒为 NULL（schema 注释明说）；run_id 只在 Gateway 事件 data 载荷——会话事件流里未接线 | `foundation/storage/event_schema.py:64-65,172-174` | 不可用·未接线 |

### 2.2 队列语义

| 事实 | 证据 | 定性 |
|---|---|---|
| 生产队列 = Gateway mailbox，FOLLOWUP 模式（chat.py 显式覆写 API_CHAT 默认 STEER），max_pending=10 → 溢出 `queue.full` → 429；mailbox cap 20 / steer_cap 5 / aging 15s | `chat.py:261-262,540`、`orchestration/mailbox.py:65-67`、`config_hub.py:47-51` | 已验证 |
| FOLLOWUP/STEER 双语义真实存在：STEER 经 steer_inbox → 安全点注入 | `orchestration/contracts.py:58-79`、`mailbox.py:186-260`、`agent/loop/core.py:1352` | 已验证 |
| 消费循环 = **独立 daemon 线程**，仅 CLI serve 启动；**`app.py` lifespan 不启动 consumer → uvicorn 直启 / --reload 模式队列无消费者，消息永不执行** | `gateway.py:632-657`、`interfaces/cli/commands/server.py:47,127,173`、`api/app.py:78-125` | 缺陷（A3-G2，高危） |
| **纯内存队列**：重启丢 mailbox 待办；多 worker 失效（config 强制 workers=1，注释明说 mailbox 多 worker 分裂） | `config_hub.py:23,176-178` | 已验证（L 级） |
| legacy `_session_queues`/`_process_session_queue`（_QUEUE_LIMIT=10）逻辑完整但生产零调用（send_message 无 caller）——**双轨平行实现** | `service.py:114,880-987,37,621-627` | 部分可用（死代码） |

### 2.3 取消

| 事实 | 证据 | 定性 |
|---|---|---|
| 路径：POST /cancel → mailbox.pause() + CancelScope 置位 → emit `queue_paused`；resume → `queue_resumed` | `chat.py:324-353`、`gateway.py:362-394` | 已验证 |
| 传播 = 协作式：GraphEngine 节点边界检查 cancel_scope，LLM/工具执行中不强杀；置位后事件转 `graph.interrupted` → run.cancelled | `runtimes/graph_engine.py:302-332`、`cancel_scope.py:3-9`、`session_controller.py:412-432` | 已验证 |
| **已排队未运行消息无逐条取消**（cancel 只 pause mailbox，无 remove-attempt 原语）；**排队消息的 attempts 行终态不落库**（终态只由 legacy 路径写） | `gateway.py:375-376`、`mailbox.py:391`、`service.py:1238-1254` | 缺陷（A3-G4，M） |
| **取消不传播到审批等待**：审批等待=Future（300s 超时 DENY），节点内无取消检查；`_pending` 无取消清理——迟到 respond 仍解析成功但 run 已死 | `approvals.py:42,162-170` | 缺陷（A3-G5，未设计） |

### 2.4 重启恢复

| 事实 | 证据 | 定性 |
|---|---|---|
| **attempts 无启动清理/标记**：lifespan 无 sweep；`gateway.recover()` 只补 `run.interrupted` 事件 + Assignment 标 blocked，不碰 attempts 行，且仅 CLI serve 调用；查询侧只做显示过滤，僵尸行永不收敛（库中实测有 11-09 的 running 行） | `app.py:78-125`、`gateway.py:485-607`、`apps/chat/attempts_query.py:69-73`、`service.py:824-836` | 缺陷（A3-G1，S） |
| SSE 游标：Last-Event-ID 头+query 双收；未知游标全量重放+warning；replay.done 哨兵；live 去重 replay_ids | `chat.py:864-891,1113`、`event_store.py:431-458` | 已验证 |
| attempt 完成后仍可补发 queue_paused/queue_state/error 类事件——幂等由前端保证，**后端无终态屏障** | `event_store.py` live 路径 | 部分可用 |

### 2.5 Plan 模式

| 事实 | 证据 | 定性 |
|---|---|---|
| 白名单 10 工具经 chat.py → payload → controller → ToolGateway.restricted；拒绝可观察性=模型幻觉调用返回 JSON error envelope，**无专用 deny 事件** | `loop_events.py:233-245`、`chat.py:84`、`session_controller.py:337-340`、`agent/tools/gateway.py:33-69` | 部分可用（A3-G8） |
| gateway 路径 plan 恒禁仅靠 evaluator 兜底（见 1.4 G9）；Plan×审批同链无特判 | `singleton.py:221-224`、`factory/chat_loop.py:55-78` | 缺陷（G9） |

### 2.6 超时

| 事实 | 证据 | 定性 |
|---|---|---|
| 默认 600s、0=禁用；**双实现并存**：legacy `asyncio.wait_for` → mark_failed + 事件；gateway 路径 loop 内 deadline → AttemptTimeoutError（从执行起算不含排队）——语义漂移风险 | `settings.py:302`、`service.py:43,1072-1122`、`session_controller.py:503-520`、`agent/loop/core.py:970-1029` | 已验证（A3-G9，M） |

## 3. 合并缺口总表（按严重度 × 工作量）

| # | 问题 | 影响 | 级 | 量 |
|---|---|---|---|---|
| A3-G2 | lifespan 不启动 gateway consumer | uvicorn 直启队列死=消息永不执行 | **高** | S |
| A3-G1 | attempts 僵尸行无启动收敛 | 终态不可信、审计脏数据（实锤） | 高 | S |
| G1 | workflow definitions 写端点无归属 | 跨用户删/改定义 | 高 | S |
| G2 | goal IDOR kill-switch | 误配即全量越权 | 高 | S |
| G9 | gateway 路径 plan 不禁 shell 开关位 | plan 模式可能 ASK 放行 shell | 高 | S |
| A3-G4 | 排队消息无逐条取消、终态不落表 | 取消语义不完整 | 中 | M |
| A3-G5 | 取消不传播到审批等待、_pending 无清理 | 取消后 300s 挂起 / 迟到 respond 错乱 | 中 | M |
| G3 | 审批 pending/历史纯内存、300s 自动拒、规则全局单文件 | 重启丢审批；多用户共享规则 | 中 | M |
| G7 | user_id 仅 L1 门禁，kernel 不感知用户 | 单点遗漏=越权，无纵深 | 中 | M/L |
| G8 | token 无吊销/刷新 | 凭据泄露无法止损 | 中 | M |
| A3-G8 | 工具拒绝无专用事件 | Plan 失败路径难观测 | 中 | S |
| G10 | PathWhitelist 无 symlink/TOCTOU 显式处理 | 竞态逃逸（低概率） | 低 | S |
| G11 | schedule workspace_path 请求体可控 | 宿主任意目录定时任务 | 中 | S |
| G4 | shell=shell=True 主机级执行（黑名单 6 条） | opt-in 后等同 RCE | 见裁决 | L |
| G5 | 隔离 worker 未接生产 | 无爆炸半径控制 | 见裁决 | L |
| G6 | 网络零限制（SSRF/外带） | 内网探测/数据外带 | 见裁决 | M |
| A3-G3 | 队列纯内存、workers 恒 1 | 水平扩展不可用 | 见裁决 | L |
| A3-G9 | 超时/队列/取消 legacy-gateway 双轨漂移 | 行为不一致；legacy 零调用 | 中 | M |
| A3-? | 审批 future × consumer 线程桥接 | 可能非主循环挂死 | 未验证 | 真机验证 |

## 4. 待裁决事项

| # | 事项 | 选项 | 未裁决前 |
|---|---|---|---|
| D1 | **隔离威胁模型**（A2 验收口径的根） | a. **可信自托管**（推荐）：单/可信用户，shell/网络限制以「文档披露」代替沙箱建设（符合计划验收「按已披露的部署策略处理」）；G4/G5/G6 移出 M2、另立项；b. 不可信多租户：G4/G5/G6 变 M2 必修，工期大幅增加 | 按现状披露（shell=主机级、网络无限制），不宣称沙箱保证 |
| D2 | **legacy 双轨处置**（决定多个 M 级项的工作量） | a. **标记废弃**：send_message/_session_queues 等零调用路径本批不修只冻结（超时双轨仅改 gateway 侧）；b. 删除：与 C901 待删事件桥一并立清理批 | 冻结不修 |
| D3 | **审批持久化**（G3）是否纳入 M2 | a. 纳入（pending/历史落 DB + 重启恢复）——支撑 A3 验收「断线重连不丢失最终状态」；b. 移 A4/后续 | 内存态现状 |
| D4 | **kernel 层 user_id 纵深**（G7）深度 | a. 仅补 G1/G2/G11 三处实际缺口（S 包）；b. kernel 查询全面感知 user_id（纵深改造，L 级另批） | 只修实际缺口 |
| D5 | **M2 批次切分** | 见 §5 建议，可增删 | — |

## 5. 建议实施批切分（每批 git first、路径限定、验证后提交）

| 批 | 内容 | 量 |
|---|---|---|
| **M2-A 快修包**（全部 S） | A3-G2 lifespan 启动 consumer；A3-G1 僵尸行启动收敛；G1 workflow definitions 归属；G2 移除 IDOR kill-switch；G9 plan 禁 shell 开关位；A3-G8 工具拒绝专用事件；G11 schedule workspace 校验 | ~7 项 |
| **M2-B 取消语义**（M） | 排队消息逐条取消 + 终态落 attempts 表；取消传播到审批等待 + _pending 清理；真机验证审批×consumer 线程桥接 | 2 项 |
| **M2-C 审批持久化**（M，视 D3） | pending/历史落 DB、重启恢复、SSE 重放审批态 | 1 项 |
| **M2-D 凭据与纵深**（M，视 D4） | token 吊销/刷新；（若 D4=b）kernel user_id 纵深另批 | 1-2 项 |
| **另立项**（视 D1） | G4 shell 沙箱、G5 隔离 worker 接生产、G6 网络限制、A3-G3 持久化队列、A3-G9 双轨清理 | L×4 + M |

## 6. 复核记录（2026-11-30 · 承重项逐条实读验证）

对两路 agent 报告的全部承重结论做独立实读复核。**11 项确认、2 项修正、
1 项范围扩大**——以下为对 §1-§5 的勘误与再定性：

### 6.1 确认项（file:line 复核一致）

- A3-G1 僵尸行：`apps/chat/attempts_query.py:69-73` 注释自认「僵尸行…不得
  当作活跃返回」——查询侧显示过滤、行永不收敛 ✓
- A3-G4 取消不逐条：`gateway.py:362-382` cancel_session 仅 `mailbox.pause()`
  + `_cancel_active_run`，无排队项移除原语、无终态落表 ✓
- G2 goal kill-switch：`goal.py:30-35` 三个环境变量旁路 ✓（注意：**默认
  全部强制**，需显式设 0 才关闭——是「显式逃生门」而非默认漏洞）
- G4 shell：`kernel/agent/builtin_tools/shell_tools.py:127` `shell=True`、
  `:26-33` 六条黑名单、timeout clamp 1..120、cwd=workspace ✓
- G3 审批内存态：`approvals.py:99` `_pending` dict、`:101` history list、
  `:162-170` 300s 超时 → 自动 DENY(permanent=False) ✓
- G7 kernel 不感知用户：`authz.py:32-35` 直连 kernel `_get_db`，user_id
  仅 L1 门禁 ✓（缓解注记：docstring 载明 21 个调用点已收拢为单一 helper
  ——风险从「每端点实现漂移」降为「调用点遗漏」）
- Plan 白名单 10 工具 `loop_events.py:233-245`、policy 层 plan 恒禁 shell
  `apps/chat/policy.py:25,37`（SHELL_BLOCKED_MODES）✓
- legacy `send_message` 零生产调用（全 src 仅定义处 1 个命中）✓
- `event_schema.py:172` 注释自认 session_key/run_id 恒 NULL ✓
- 协作式取消：`graph_engine.py:303` 节点边界查 cancel_scope ✓

### 6.2 修正项

| # | 原结论 | 复核后 |
|---|---|---|
| **G1** | 「workflow definitions 写端点无归属隔离，任何登录用户可删/改他人定义——高危」 | **降级为设计使然**：DELETE 端点 `workflow.py:567-585` 有 `_verify_admin(x_admin_token)` 保护（P5-5③ 裁决：definitions=团队资产，读共享、破坏性写需 admin token）；create/copy 无归属同为注释载明的设计。**多租户威胁模型下才成缺口**——从 M2-A 快修包移除，改为 D1=b 时的可选项（definitions 按 user_id 命名空间化） |
| G4 路径 | `apps/builtin_tools/shell_tools.py` | 实际在 `kernel/agent/builtin_tools/shell_tools.py`（文档勘误） |

### 6.3 范围扩大

**A3-G2**：不止「uvicorn 直启」——CLI serve 的 **--reload 分支
（`server.py:102-118`）同样不调用 `_start_gateway_consumer()`**（仅非
reload 分支 `:127` 调用）。开发态 reload 与任何 factory 直启都踩坑。
修法不变（lifespan 或 create_app 统一挂钩），仍 S 级，且必要性更强。
（当前真机后端 = CLI serve 非 reload → consumer 在跑，F8 实测消息可执行
与此吻合。）

### 6.4 复核新增观察

- `authz.py:20-31` docstring 载明 4 个**本地特例 wrapper**（goal 旁路 /
  chat study-404 重建 / permission 条件检查 / workflow live-runner 短路）
  有意绕过公共 helper——这 4 个 wrapper 是 G7 类遗漏风险的实际落点，
  M2-D（若做纵深）应逐个审计；其中 goal 旁路即 G2。

### 6.5 对裁决建议的修订

- **D5 M2-A 快修包由 7 项修订为 6 项**：A3-G2（扩大版）、A3-G1、G2
  （重定性：默认强制，收紧为「仅 canonical 变量可关 + 启动日志明示」）、
  G9、A3-G8、G11。G1 移出（降级）。
- **D1 的选项 a（可信自托管）更有依据**：definitions 团队资产语义、
  goal 显式逃生门都是该形态下的自洽设计。
- 其余裁决项（D2/D3/D4）不变。

## 7. 用户裁决（2026-11-30 · 本节覆盖 §4/§5 的选项与建议）

| # | 事项 | **裁决** | 对实施的影响 |
|---|---|---|---|
| D1 | 隔离威胁模型 | **a. 可信自托管** | G4 shell 沙箱 / G5 隔离 worker / G6 网络限制**移出 M2**，以部署文档披露代替；另立项（Windows 无原生沙箱，成本更高）。与业界 self-hosted 默认形态一致 |
| D2 | legacy 双轨处置 | **b. 另立清理批删除** | `send_message` / `_session_queues` / 旧超时实现不冻结、不修齐——单独立清理批删除（可与 C901 待删事件桥合并）；M2-A/B 只改 gateway 生产侧，不碰将删代码 |
| D3 | 审批持久化 | **a. 完整落 DB** | pending 请求与历史全部落 SQLite，支持跨重启恢复审批——自研路线、无业界先例（调研已披露），用户明确接受；M2-C 按完整版实施（非缩编版） |
| D4 | kernel 层 user_id 纵深 | **a. 只修实际缺口** | 收口 G2 kill-switch、G11 schedule workspace、G9 plan 禁 shell；authz 的 4 个特例 wrapper 仅审计记录不改动 |

**D5 批次切分（按裁决重排，取代 §5 建议表）**：

| 批 | 内容 | 量 |
|---|---|---|
| **M2-A 快修包**（6 项，全 S） | A3-G2（扩大版：lifespan + CLI --reload 统一挂 consumer，幂等）；A3-G1 僵尸行启动收敛为 interrupted；G2 kill-switch 收紧（仅 canonical 变量、启动日志明示）；G9 gateway 路径 plan 禁 shell 开关位；A3-G8 工具拒绝专用事件；G11 schedule workspace 路径校验 | ~6 项 |
| **M2-B 取消语义**（M） | 取消传播到审批等待 + `_pending` 清理 + 审批 future×consumer 线程真机验证；排队消息逐条取消降为 P2 可选（CLI 特性、服务端少见） | 1-2 项 |
| **M2-C 审批完整持久化**（M） | pending 请求 + 审批历史落 SQLite、重启恢复、SSE 重放审批态（按 D3=a 完整版） | 1 项 |
| **M2-D 凭据**（M） | token 吊销/刷新（G8）——按 D4=a 不做 kernel 纵深 | 1 项 |
| **清理批**（另立，与 M2 并行不混批） | 删除 legacy `send_message` / `_session_queues` / 旧超时路径（D2=b），可并 C901 待删事件桥 | L |
| **另立项**（D1=a） | G4 shell 沙箱、G5 隔离 worker 接生产、G6 网络限制、A3-G3 持久化队列——部署文档披露 + 后续专项 | L×3 + L |

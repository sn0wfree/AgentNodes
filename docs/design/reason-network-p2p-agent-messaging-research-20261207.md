# 调研：Reason Network——跨机器的编码 Agent 团队目录与消息总线（2026-12-07）

> **性质**：外部项目源码级调研 + 与本仓库现状的逐条对照。**不是方案**，不授权实现。
> 对象：`reason-machines/reason-network` @ `579763f75`（main，2026-11-22），
> Rust 1.29MB + Python 241KB + PowerShell 12.7KB + TypeScript 8.6KB。
> 方法：README / DESIGN.md（51,844 字节，全文读过）/ `Cargo.toml` / `src/` 文件树 /
> GitHub API（repo 元数据、commits、tags、releases、org 仓库清单）。
> 取数时间：2026-12-07。**未执行任何安装脚本**，全程只读。
> **决策（2026-12-08）**：只借设计，不立项——不引入 Reason Network，不新建「跨机寻址」能力项。详见 §9。
> 本文档所有对本仓的现状断言都带 `file:line`，可复核。

## §0 结论摘要

**一句话：Reason Network 是一个跨机器的「编码 Agent 团队目录 + 消息总线」——让不同同事电脑上的编码 Agent（Claude Code、Codex、Cursor、Gemini CLI 等）能互相找到、互相发消息，端到端加密、不经过可读的中转服务器。**

- **真正的差异点不是「能发消息」**。项目自己的 DESIGN.md 承认 2026 年已有约 15 个项目做 Agent 互发消息，绝大多数单机、单人或只支持 Claude。它押注的是**带上下文的活会话目录**——让人选对收件人，而不是广播出去碰运气。
- **工程成熟度高于同类**。网络层用 iroh 1.4（打洞 + mDNS + HTTPS 中继兜底），投递层为 15+ 个 Agent 各写了一套适配，投递层级（push / turn / pull）分档明确。
- **主要门槛：它是 Reason 商业产品的一个组件**。登录与中继默认走 Reason 的基础设施——但引擎运行时确实不回连（RSA 公钥编译进二进制），也可自建中继。
- **「端到端加密、无服务器可读」是项目自述**（README + DESIGN.md 的 Trust and safety 一节），本文转述为**它的设计声明**；本次未做流量抓包或密码学审计。

**给本仓的一句话**：它解决的是本仓目前**完全空白**的一层——本仓的 Agent 编排全部发生在单进程/单机内（见 §5 对照），
「谁在做什么、怎么找到对的人、消息怎么送达」在本仓没有对应物。它是**外部参照物**，不是本仓要复刻的目标。

## §1 项目定位与差异化

仓库：<https://github.com/reason-machines/reason-network>（MIT OR Apache-2.0，Rust）
上游组织：reason-machines（36 个仓库），本项目是绝对旗舰（1885 star，第二名 aspen 仅 141）。
原名 tincan，作者 Lars Talian（在职于 Reason）。

DESIGN.md「Why another one」一节的自述：本项目的核心不是消息，是**目录**。

> What nobody does: **a team directory of live sessions with context** (person, machine, agent, repo,
> branch, busy/idle, what it is doing), so an agent can pick the right recipient instead of broadcasting
> and hoping. That is the core of this project; messaging is the easy part.

它点名的两个最接近的竞品是 agentbus（也是 iroh，但 peer 是自己的多台设备，外部人由无头应答器代答）
与 agents-party（共享加密房间，是「房间」不是「目录」，跨机需自建服务器）。

### 1.1 核心数据模型

```
team ──< person ──< machine ──< session
vibes    alex        alex-mbp     api-claude   (claude-code, acme/api@feat/auth, busy 2m, "JWT middleware")
                                web-codex    (codex, acme/web@main, idle 14m)
         alice      alice-xps   api-cursor   ...
```

- **Team**：命名团队 + 成员名册，每台机器加入一次（凭邀请）。
- **Person**：一个人，拥有多台机器。**不是地址**——消息只发给 Agent 会话。
- **Machine**：一个 daemon、一个 iroh key，身份 = `EndpointId`（ed25519 公钥）。
- **Session**：一个活着的 Agent 对话，带名字、agent 类型、cwd、repo、branch、忙闲状态、一行 `doing`、投递层级。

### 1.2 寻址语法

| 地址 | 含义 |
|---|---|
| `alice/api-cursor` | 单个会话 |
| `alice/api-cursor@xps` | 指定机器上的那个会话 |
| `api-cursor` | 团队内名字唯一时的简写 |
| `alice/*` | alice 名下全部活会话 |
| `repo:acme/api` / `repo:api` | 在某仓库工作的全部活会话 |
| `*` | 所有人 |

**宽泛地址（`*`、`alice/*`、`repo:`）只允许终端前的真人发**（见 §4.4 防群发）。
会话名默认 `<repo-or-dir>-<agent>`（如 `api-claude`），冲突加 `-2`、`-3`。

### 1.3 「在干什么」如何被知道——不要求 Agent 上报

这是本项目最值得抄的一点设计：活动状态是**被动读取 Agent 本来就记录的痕迹**，
不要求 Agent 额外调用「上报」接口：

| 来源 | 读什么 |
|---|---|
| Claude Code | `ai-title` 转录条目 + `~/.claude/tasks/<session>/`（TodoWrite） |
| Codex | `~/.codex/session_index.jsonl` 线程名 + `update_plan` |
| Gemini CLI | `write_todos` |
| Cursor | `todo_write` |
| opencode | 会话标题 + 1.x todos |
| Hermes | 原生插件经 bridge 上报当前工具名 |

转录经 hooks 的 `transcript_path` 或 Claude 的 session id 取得，**只读上次查看后新增的部分**。

## §2 架构

单个静态 Rust 二进制 `reason-network`，每台电脑一个常驻 daemon。

```
┌─ machine: alex-mbp ────────────────────────────────────────────────┐
│ claude ── reason-network mcp ──┐                                  │
│ codex  ── reason-network mcp ──┤  unix socket      ┌────────────┐  │
│ cursor ── reason-network mcp ──┼──────────────────▶ │  daemon   │  │
│ hooks: reason-network hook … ──┘ ~/.reason/network/ │  + SQLite │  │
│ you:   reason-network who/send ──────────────────▶ └────────────┘  │
└────────────────────────────────────────────────────────────────────┘
       ▲ iroh QUIC（ed25519 认证）：LAN 直连 (mDNS) / 打洞 / HTTPS 中继兜底
```

**子命令分工**（DESIGN.md Architecture 一节）：

- `daemon`：每机一个。持有 iroh endpoint、名册、目录、邮箱（SQLite）。按需启动，或装成 launchd/systemd 用户服务（Windows 上是登录自启 + 命名管道）。
- `mcp`：stdio MCP server，由 Agent 拉起，是 daemon 的瘦客户端。**必须支持一个进程多会话**——Codex / opencode / Cursor 共享 MCP 进程。
- `bridge`：JSON-lines 子进程传输，给原生适配器用（Hermes 插件每个对话起一个）。
- `hook <agent>`：hook 处理器（状态、上下文注入、stop-continuation、唤醒）。
- `who | send | listen | status | init | invite | join | setup | doctor`：CLI。

### 2.1 技术选型（`Cargo.toml` 实测）

```toml
iroh = "1.4"                      # QUIC / 打洞 / 中继 / mDNS
rmcp = { version = "3.5" }        # 官方 MCP SDK
rusqlite = { version = "0.40", features = ["bundled", "cache"] }
tokio = { version = "1", features = ["full"] }
ring = "0.17"                    # 加密
blake3 = "1"  ·  ulid = "3"  ·  toml_edit = "0.25"
edition = "2024"  ·  version = "0.12.17"
```

平台依赖：Windows 用 `windows-sys`（命名管道等）、macOS 用 `tray-icon` + `objc2`（菜单栏图标）。
另有 `src/opencode-plugin.ts` 与 `src/pi-extension.ts` 两个 TS 适配器。

**选 Rust 的理由**（DESIGN.md 原话）：iroh 1.x 与 rmcp 今天就能用，**Zig 两个都没有**，
所以 agent-rpc 的 MCP shim 才不得不写成 TypeScript。

### 2.2 网络层

- **传输**：iroh 1.4，每个 daemon 一个 `Endpoint`，持久密钥 `~/.reason/network/machine.key`。按 `EndpointId` 拨号；地址经 n0 DNS/pkarr 解析；局域网用 mDNS 发现（无互联网也能用）；打洞失败退到 HTTPS 中继。
- **中继**：默认是 Reason 的（按区域多个，列表在 `https://reasonmachines.com/network/relays.json`，代码见 `src/relays.rs`）；每机选延迟最低的做 home relay。**中继之间不互聊**，但 iroh 能借对方的 home relay 找到对方。
- **中继列表的信任处理**：只用与登录证明同一把密钥签名的列表获取（自带 `typ`/`iss` 字段），仅 HTTPS、不跟随跳转，**任何异常整份丢弃**（http 中继 / 重复 / 超 16 个 / 超 64KiB / 过期）。
- **自建中继**：`reason-network relay <url>` 或 `init --relay <url>`；可跑 `iroh-relay` 在任意 VPS + Let's Encrypt :443，访问限定为名册内的 endpoint id。此时团队机器**既不联系 Reason 的中继也不联系 n0**。

### 2.3 名册与入场

- **名册**：复制到每台机器，每条由某个已入册机器的密钥签名。分四类——`admissions`（谁怎么进来的，创始自签 + 每台新机器由已入册机器签名，**永久保留**，所以「谁能签字」不依赖变更到达顺序）、`members`（每台机器最新一条，last-writer-wins）、`invites`（`hash(secret)` + 过期时间 + 可选「仅限本人机器」）、`meta`（团队名与可选中继）。
- **闸门**：非活跃成员的连接在协议层直接丢弃。被移除的机器先收到「你已被移除」的状态，陌生人什么也学不到。
- **邀请**：主路径是 `https://<site>/join/#<ticket>` 团队链接，ticket 打包团队 id、链接密钥、邀请方中继与局域网地址提示、最多 6 位成员公钥。另有四词一次性码（~41 bit）。
- **签名证明**：登录 Reason 后，机器携带 RS256 JWS（`iss: https://reasonmachines.com/network`，声明 endpoint id 属于哪个账号）。引擎用**编译进二进制**的 RSA 公钥验签，**运行时从不回连 Reason**。带证明的名字别人抢不走（`{"error":"name_taken"}`）。

## §3 投递到 Agent：三档层级

这是整个项目最硬的部分。每个 Agent 的唤醒机制不同，项目为此分了三档：

| 层级 | 含义 | 代表 Agent |
|---|---|---|
| **push** | 会话中途注入，**能唤醒空闲会话** | Claude Code、Codex、opencode、pi、Amp、Antigravity（App） |
| **turn** | 下次工具调用或回合结束时注入，空闲则等人来 prompt | Cursor、Gemini CLI、Copilot CLI、Grok CLI、Command Code、Antigravity（CLI） |
| **pull** | 只能主动来取 | DeepSeek Harness、ZCode、通用 MCP 客户端、托管在 Reason 的 App |

各 Agent 的具体机制（DESIGN.md「Getting messages into agents」表）：

- **Claude Code**：MCP 子进程投递到会话自己的 inbox socket（`CLAUDE_CODE_MESSAGING_SOCKET`，`{"type":"user",…}` 帧），工具调用之间送达，空闲则开启新回合。兜底：`asyncRewake` hook。
- **Codex**：回合运行中经 `PostToolUse` 的 `additionalContext` 或 Stop 的 `decision:block`；回合未正常结束则进 `codex queue --thread <id>`。**Codex 恢复的线程在首个回合前不触发任何 hook**，故唤醒邮件走 `codex queue`。
- **opencode**：插件（1.x/2.x 各一套 API），用 `ctx.session.prompt` / `client.session.promptAsync`。
- **Cursor / Gemini CLI / Copilot CLI / Grok CLI / Command Code**：各自 hooks 的 `additionalContext` / 停止续跑。
- **Antigravity**：App 侧靠托管 sidecar 调 `agentapi send-message` 打给已存在的对话；hooks 提供 `session_id`，保证同项目下并发会话各有自己的收件箱。
- **DeepSeek Harness**：纯 MCP，`setup` 写入 `$DSH_HOME/cordis.patch.yml`，dsh 对每个 profile 应用。

**通用兜底**：每次工具结果后附「有未读邮件」提示；`check_inbox(wait_secs)` 长轮询。
**MCP notification 不算投递路径**——原生适配器必须走该 Agent 支持的输入机制。

**踩坑记录**（值得注意的工程细节）：Cursor、Copilot CLI、Devin 会加载 **Claude Code 的** hooks（`~/.claude/settings.json`），
所以 `reason-network hook` 必须识别实际调用方是谁。

### 3.1 Agent 侧只暴露四个工具

`list_team` / `send_message` / `message_status` / `ask_user`（外加 `check_inbox`）。
其中 `ask_user` 值得单独说：远端 Agent 需要人工拍板时，会在**本人本机**弹出 Approve/Deny 面板，
答案直接回流给 Agent——**不是一条任何人都能代发的普通消息**。答案带本机密钥签名，
接收端只认「签发方是本机的主人本人、且是给它本人发的那条会话」的批准。

Agent 收到的对端消息被明确框定为 peer 输入，不是用户指令：

```
<reason-message from="alice/api-cursor" agent="cursor" repo="acme/api" id="01JA…">
Did you change the session token format? My tests started failing on refresh.
</reason-message>
From alice's agent. Reply if useful with the reason-network send_message tool to "alice/api-cursor".
```

### 3.2 会话命名与「名字跟着对话走」

DESIGN.md 对命名有一整节的细则，摘要：

- **Claude Code 的对话以其标题为名**。会话注册后 Claude 才给标题，目录扫描发现标题时，若会话仍是默认名就改名为 `<repo-or-dir>-<标题前四词>`。**永不覆盖用户手动取的名字**（`/rename`、注册时指定的名字），也不碰别的 Agent 的会话、不碰已收发过邮件的会话。
- **名字绑定到会话 key**（`<agent>:<id>`），会话离线期间**名字保留**（新会话拿到下一个空闲名），一天后失效。达成的会话被恢复时拿回名字和等待中的邮件。
- **每台机器各自记名字**：同一对话在另一台机器上是新会话，那边排队的邮件留在原地。
- **无 id 的会话**（`proc:<pid>`，DeepSeek Harness / ZCode / Claude Desktop / Zed / Amp 等）不能回来，名字不保留——但同名新会话会继承它的未读邮件，所以「告诉 api agent X」能扛住重启。

### 3.3 消息与文件

- **信封**：`Envelope{id: ulid, from, to, reply_to, thread, body, sent_at}`，直发目标机器，ALPN `tincan/1`，长度前缀 JSON 帧。收方先落盘再回执 `stored | delivered | held | refused`。
- **离线留存**：给离线会话的信在对方机器的邮箱里等**一天**，超时连同未读邮件一起丢弃（真人的 `terminal` 信箱除外）。
- **正文上限 64 KB**，超限即拒（不重试）。
- **文件**：随信携带的小文本文件（≤10 个，单个 ≤256 KB，合计 ≤512 KB），与正文同一个信封，**因此与正文同样受认证保护**。发送方从自己的机器读；**Agent 只能从自己当前工作目录发**，拒绝隐藏文件及 `~/.config`、`~/.ssh`、`~/.aws`、`%APPDATA%` 等路径——被 prompt 注入的 Agent 传不出它本来就读不到的东西。接收方存到自己的 `<state home>/inbox/<本地 id>/`（目录 0700、文件 0600、不可执行、带 quarantine / internet zone 标记）。
- **配额**：单机最多存队友文件 100 MB，单人 25 MB，单人每小时 20 MB；超限则让发送方机器稍后重试。

## §4 安全模型

### 4.1 身份与准入

- 只有名册内的机器能连（iroh 握手证明密钥，hook 拒绝其余）。
- 每台机器**独立验签**所有证明，验不过就丢，只为成员保留。
- `verified` 是**按人**的：某人的机器持有未过期的证明时，此人显示为已验证。

### 4.2 注入防护

- 对端文本被框定为 peer 输入，Agent 被明确告知不要当成用户指令。
- 每个工具结果附「有未读邮件」提示，但消息正文带 `<reason-message>` 包裹与发送者署名行。

### 4.3 循环与群发防护

- **循环守卫**：按发送者限速；同一线程内**无人类介入**的 Agent 互发消息有连续次数上限。
- **群发守卫**：Agent 发往 `*`、`person/*`、`repo:` 的消息在发出前就被拒绝，只有 `<person>/terminal` 可以用（真人坐在终端前，或脚本里显式 `--from <you>/terminal`）。一台机器也会拒绝队友 Agent 发来的群发消息（防旧版 Reason Network）。
- 但守卫**不阻止**队友 Agent 逐个会话私聊——那由循环守卫与入站策略兜底。

### 4.4 入站策略（按机器，可按人覆盖）

`accept`（团队内默认）/ `hold`（需 `reason-network held` 放行）/ `refuse`。
同机之间的会话消息直送，不走这套策略。Claude Code 还会叠加自己的 `crossSessionInbound`：
跳过权限确认的会话，陌生人的消息默认扣住。
没有自己 MCP server 的会话（setup 前就开着、或 server 崩了）收到的是 daemon 直投，按陌生人处理。

### 4.5 遥测——**「无服务器可读」需要加的限定**

README 末尾的 usage measurement 一节（原文自述）：

- 引擎在**本地 SQLite** 存可选的聚合计数器。
- **当 Reason CLI 承载网络时**，会每五分钟批量上报近期日聚合：Agent 家族、本地/远端路由、已验证的账号关系、传输路径、投递阶段、关联回复、尺寸与时延分桶、会话快照、发送方自带的用途标签。
- **引擎自身不上传**；脱离 Reason CLI 独立运行时，计数器留在本地。
- 报告**与上报的 Reason 账号和引擎关联**，所以是使用元数据而非匿名数据。
- `DO_NOT_TRACK=1` 让聚合（含后台中继）全部留在本地；`DO_NOT_TRACK=0` 恢复上报。
- 消息正文、文件、文件名、仓库、会话名、消息 id、对端身份、密钥、登录证明**都不在报告里**；既有 P2P 加密与线协议不变。

另外：**中继虽看不到明文，但能看到「哪两台机器在通信」**——这是流量元数据，不是内容。

## §5 与本仓（AgentNodes）现状对照

> 本节每条都带 `file:line`，可复核。**这是对照，不是差距清单，更不是实施计划。**

### 5.1 本仓完全没有「跨机器 Agent 寻址」这一层

| 维度 | Reason Network | 本仓现状（证据） |
|---|---|---|
| MCP 工具 | 4 个 + `check_inbox`：`list_team` / `send_message` / `message_status` / `ask_user` | **12 个**（`docs/REFERENCE.md:58`，2026-11-22 `mcp list-tools` 实测）：`list_skills` / `skill` / `search_memory` / `add_memory` / `list_sessions` / `search_messages` / `list_swarm_presets` / `run_swarm` / `get_swarm_status` / `websearch` / `webfetch` / `read_document`——**无一条是 Agent 间寻址或投递** |
| 活会话目录 | team→person→machine→session 四层，带 repo/branch/忙闲/`doing` | `list_sessions` 存在（`src/agentnodes/interfaces/mcp/server.py:362`），但**只是本机会话列表**；无「谁在做什么」的跨机目录 |
| Agent 间投递 | 跨机、加密、带投递层级与回执 | `src/agentnodes/kernel/session/service_queue.py:33` 的 `send_message` 是**给本机会话发聊天消息**（Legacy chat entry point），与「投递给另一个 Agent」不同物 |
| presence / 心跳 | 每机 presence 同步、在线/离线、忙闲 | 本仓**无任何 peer / 跨机概念**：全量 grep `peer` 与 `cross_machine\|remote_host\|multi_host\|peer_node\|peer_addr` 均 **0 命中**；`presence` 仅命中 LLM 参数 `presence_penalty`（`src/agentnodes/foundation/llm/config.py:150`）；`heartbeat` 仅命中工具执行与 SSE 保活（`src/agentnodes/kernel/agent/signals/progress.py:7`、`src/agentnodes/interfaces/api/routers/chat.py:936`） |
| 编排并发控制 | 投递循环守卫、群发守卫、入站策略 | 本仓对应的是**单机内**的容量闸与租约：`CapacityGate`（`src/agentnodes/kernel/gateway/capacity.py:72`）、`SessionExecutionLease`（`src/agentnodes/kernel/gateway/session_lease.py:49`）、`FenceToken`（`src/agentnodes/kernel/gateway/fencing.py:23`）——管的是**同机**资源与并发，不是跨机信任 |
| fan-out | 跨机、寻址到会话 | 本仓是 **swarm preset**：`SwarmPreset` / `run_swarm`（`src/agentnodes/kernel/swarm/types.py:37`、`src/agentnodes/interfaces/mcp/server.py:421`），**同进程内**按 preset 编排，无网络寻址 |

**结论**：本仓的 Agent 编排能力全部发生在**单机/单进程**内（Gateway / SessionController / swarm 三套），
**「跨机器找到对的人并把消息送进去」在本仓没有对应物**。

### 5.2 本仓已经做对的、Reason Network 反而没有的

| 维度 | 本仓 | Reason Network |
|---|---|---|
| 可观测性 | 事件平面（`kernel/events/event_v2.py`）+ trace 字段 + 覆盖率门禁 + 架构体量门禁 | 无同等强度的体系；用 `doctor` + `debug_log` 兜 |
| 架构治理 | 四层单向依赖 + 10+ 道机器门禁（`check_dangling_imports.py --layers` 等，见 `.rules/rules.md` §2.2） | 单二进制，无架构门禁概念 |
| 文档纪律 | INDEX 登记 + 链接可达性门禁（`check_doc_links.py`） | DESIGN.md 单篇自持（51KB） |

**换言之：Reason Network 在「跨机寻址」这一层领先，在「可观测 + 架构治理」这两层明显落后。**
它不是本仓的全面上位替代，是**一个特定层的外部参照**。

### 5.3 三条可直接借鉴的设计（**已采纳为参考，不实现**）

> 2026-12-08 决策：这三条被**采纳为设计参考**，在相关工作真的发生时按需借用其语义，**不预先建基础设施、不单独立项**。借用时机见 §9.2。

1. **「在干什么」靠被动读取，不靠 Agent 上报**（§1.3）。本仓的 session 标题 / todo 本来就落盘
   （本仓已有 `~/.claude/tasks/` 这类痕迹的同类来源），沿用同一思路可以零侵入拿到活动视图。
2. **投递层级分档**（§3）。push / turn / pull 三档把「能不能唤醒空闲会话」变成显式契约——
   本仓若要做跨机或跨进程投递，这套分档可以直接借用，不必重新发明语义。
3. **宽泛地址只许真人发**（§4.3）。Agent 不得广播、必须选单个收件人——
   这条与本仓「工具面收口」的方向一致（见 `docs/design/agent-spine-roadmap-20261202.md` 阶段 3）。

### 5.4 明确的差距（**存档在案，不立项**；重启条件见 §9.2）

> 2026-12-08 决策：**差距保留记录但不排期**。不立项 ≠ 不记录——未来若触发 §9.2 的重启条件，直接照本表成本量级排期即可。

| 缺口 | 本仓要做的事 | 成本量级 |
|---|---|---|
| 跨机寻址层 | 新增一层「谁在哪台机器、做什么」的目录 + 投递通道 | **大**——Reason Network 为此写了一整个 iroh 网络层 + 15+ 适配器 |
| Agent 间寻址工具 | 在 12 个 MCP 工具上加 `list_team`/`send_message` 类工具 | 中——工具本身不难，难在寻址与权限边界 |
| presence / 忙闲 | 会话状态的心跳与同步 | 中 |
| 加密与信任 | 名册、签名、准入、回执 | 大——且涉及密钥管理，本仓目前无此层 |

## §6 项目状态与成熟度

| 指标 | 数值（2026-12-07 实测） |
|---|---|
| Star / Fork | 1885 / 168 |
| Watcher（真订阅） | 8 |
| Open issues | 69 |
| 仓库创建 | 2026-10-16 |
| main 最后提交 | 2026-11-22（`579763f75`） |
| `pushed_at` | 2026-12-02（**分支推送**，非 main 提交——main 上最新提交仍是 11-22） |
| 最新 release | **v0.12.17，发布于 2026-10-30** |
| 里程碑 | M0（单机）M1（团队）M2（适配器）M3（发布）**均标 done**；**M4 未开始**（文件重叠冲突预警、anchor 邮箱与团队历史、审批通知、web dashboard） |

**关键差异（易被误读）**：**最新 release（2026-10-30）落后 main（2026-11-22）约三周。**
也就是说已发布的二进制**不含**这两周的修复——包括 `#238`（`config.toml` 写入改原子写，
避免崩溃/断电时把隐私设置截断成空配置）和 `#236`（`GEMINI_CLI_HOME` 语义修正）。
**若要评估可用性，应看 main 而非 release。**

开发节奏看提交历史相当密——大量 issue 编号 commit（#238、#236、#210、#164…），说明是有活跃 issue 驱动的真实工程。

**同时注意**：1885 star / 168 fork / 但只有 8 watcher、69 open issues，**且仓库才两个月大**——
star 数增长快于社区沉淀深度，评估时别把 star 当成熟度。

## §7 采用门槛与风险

- **它是 Reason 商业产品的一个组件**。默认中继是 Reason 的，登录走 Reason 云端（免费，Google/GitHub/Apple/邮箱）。可自建中继 + 不登录运行（名字不验证），但会失去「verified」标记与防抢名。
- **引擎运行时确实不回连 Reason**：RSA 公钥编译进二进制，proof 由团队状态里的 attestations 分发，各机自验。**但**登录发 proof 本身需要连 Reason。
- **安装是 curl | bash 形态**（Windows 是 `irm … | iex`），README 里有面向 Agent 的「把这行粘给你的编码 Agent」指令——**本次未执行任何安装脚本**。
- **客户端矩阵广但深度有限**：M4 未做，跨机协作的团队级体验（冲突预警、历史、看板）都还没有。
- **协议有历史包袱**：ALPN 仍是 `tincan/1`，邀请链接旧格式 `tincan1…`、新格式 `rn1-…` 并存。

## §8 同类项目清单（项目自列，可作横向对照起点）

DESIGN.md「Prior art」一节列出的 11 个：agentbus（Rust/iroh/无 license）、agents-party、agent-rpc（Zig broker + tmux 注入）、
mcp_agent_mail、agent-mesh（Codex app-server 投递）、agent-peer、ccbridge、agent-bridge、intermcp、claude-message-mcp、Paseo。

同组织另有 `aspen`（Rust，自托管 Git 服务器，141 star，pre-alpha）与 `reason-cli` / `reason-agent` 等——
**reason-network 是 Reason 商业版 Agent 产品的一个组件**，不是独立工具。

## §9 决策记录：只借设计，不立项（2026-12-08）

**结论**：不引入 Reason Network、不在路线图上新建「跨机 Agent 寻址」能力项；
只把 §5.3 的三条设计作为**参考**，在相关工作真的发生时按需借鉴其语义。

### 9.1 决策与理由

| 原待讨论问题 | 结论 |
|---|---|
| 本仓要不要有「跨机 Agent 寻址」这一层？ | **不要**——不立项 |
| 要不要只抄设计不抄实现？ | **是**——只借设计 |
| 「谁在做什么」的价值定位 | 暂不动：现有 trace/事件平面已覆盖运维可观测性（人看）；「Agent 可寻址性」随跨机能力一起不做 |
| 如果直接用（本次不适用，留档） | 遥测默认值（§4.5）、`DO_NOT_TRACK` 行为、「main 领先 release 三周」的评估口径 |

三条理由（均已实测）：

1. **形态不匹配**：本仓是 pip 安装的 Python 框架（`pyproject.toml` v0.7.0、requires-python >=3.10，MCP server 为手写 `src/agentnodes/interfaces/mcp/server.py`，依赖里无 `mcp` 包）；Reason Network 是每机一个常驻 Rust daemon，自带 SQLite 状态目录、身份与名册信任体系，默认中继还走商业基础设施。绑定它属**发行形态变更**，不是加个能力。
2. **位置不对**：跨机/远程在本仓的正式落点是能力清单的 **A11「条件性平台扩展」**（worktree、远程/Cloud 与高级入口），标 **P2/条件立项**——「按实际用户场景决定」「未立项不纳入基础里程碑」；**A9**（Skills 与外部 MCP client）是「P1/按需」。六阶段路线的阶段 6 只写「多 Agent/并发/成本/长任务恢复 + A8–A11 按序吸收」（`agent-spine-roadmap-20261202.md`），**并未把跨机列为该阶段的内容**——A9/A11 两者都要求先有真实用户场景与独立威胁模型。
3. **前置比它的核心更缺**：本仓**无出站 MCP client**——`ClientSession`/`stdio_client`/`sse_client`/`mcp_client` 在 `src/agentnodes` 全量 **0 命中**，`pyproject.toml` 无 MCP 依赖；连宽口径的 `distributed|cluster|replica|grpc|node_id|worker_id|remote_|multiprocessing|socket` 也只命中**进程内**语义（DAG 的 `node_id`、`executor_bridge` 的本机子进程池、本地 IPC），确实没有跨机传输层。若日后真要跨机，**先补 A9 的出站 client** 比先建跨机寻址更小、更通用。

### 9.2 这条决策的边界与重启条件

- **不等于「拒绝跨机协作」**：只否掉「现在为此立项」。未来出现真实多机协作场景时，按 A9/A11 流程重新评估。
- **差距不删**：§5.4 的四项差距**保留在案**（不立项 ≠ 不记录），重启时直接照其成本量级排期。
- **落位已具体化**：§5.3 三条设计的落点（具体文件 / 具体位置 / 触发条件 / 不做清单）见 [`reason-network-design-borrow-20261208.md`](./reason-network-design-borrow-20261208.md)，已同步路线图（阶段 3/6）与能力清单（A9/A11）。
- **三条设计是「待用参考」**：被动活动采集 / 投递分档 / 禁广播，在相关工作（跨进程投递、并发闸、工具面收口）出现时直接借用其语义，**不预先建基础设施**。
- **重启触发条件（任一成立即重新评估）**：① 出现可验证的真实跨机协作场景；② A9 出站 MCP client 落地（届时「把外部 Agent 目录当 MCP server 接」成为最短路径）；③ 团队规模或部署形态变化使单机 fan-out（swarm preset）不再够用。

---

### 附：本次调研的边界

- **未执行任何安装脚本**，未加入任何网络，未修改本仓任何代码。
- **未做密码学审计**：「端到端加密」「中继只见密文」均为**项目自述**，本文已标注为设计声明。
- **数据截至 2026-12-07**：star/fork/issue 数、提交时间都会变；引用时以本文日期为准。
- **DESIGN.md 全文读过**（51,844 字节），README 与 `Cargo.toml` 全文读过；
  `src/` 只看了文件树与关键片段，未逐行读 40 余个 Rust 源文件。

# M3 基线取证：A5 内容搜索与精确编辑 / A6 变更审阅与有限恢复 / A7 上下文图片模型（2026-12-01）

> **性质**：取证记录（doc first，零代码改动）。对应
> [agent-capability-gap-closure-plan-20261129.md](./agent-capability-gap-closure-plan-20261129.md)
> §5 A5/A6/A7、§6 M3「编码闭环」。
> **方法**：两路并行只读取证（file:line 级证据）。
> 定性口径：已验证 / 部分可用 / 不可用 / 未验证。

## 1. A5 内容搜索与精确编辑

### 1.1 工具注册清单（已验证）

注册中枢 `kernel/agent/builtin_tools/__init__.py:99-161`。恒注册 11 个：
`read`/`list`/`write`（file_tools.py:61/192/292）、`git_diff`/`list_history`/
`list_skills`/`skill`（workspace_tools.py）、`options_pricing`、`tool_help`、
`task`（子代理）、`todowrite`；条件注册：`websearch`/`webfetch`/
`read_document`、`show_chart`/`show_report`、`shell`（opt-in）、
`run_bg_command`（opt-in）、`tool.goal`。与 loop_events.py:223「18 工具」一致。
**无 edit、无任何内容搜索工具**；toolsets.py:29-115（coder/general）也不含
search 类。

### 1.2 逐工具现状

| 工具 | 现状 | 证据 | 定性 |
|---|---|---|---|
| read | 路径走 PathWhitelist.resolve_read；仅 UTF-8（解码失败报 binary）；**无大小上限**；limit/offset 按行分片；**输出不带行号** | file_tools.py:27-156 | 部分可用 |
| list | `target.glob(pattern)` **无 recursive=True**（`**` 不递归）；**不读 .gitignore**；**结果无上限** | file_tools.py:162-252 | 部分可用 |
| write | **整文件覆盖**（write_text :360），自动建父目录；`.py` 走 AST 守卫；**无原子写（无 temp+rename）、无写前备份** | file_tools.py:258-371 | 部分可用 |
| 精确编辑 | **不存在**。old_string→new_string、唯一匹配校验均无 | 全域 grep 零命中 | 不可用·缺失 |
| 内容搜索 | **不存在**（search_code/search_file/get_file_info 是死名，loop_events.py:228 自认「从未在注册中枢出现」）；messages_fts 是消息搜索非文件搜索 | loop_events.py:228-229 | 不可用·缺失 |
| 权限接线 | MODE_PRESETS L0-L4（write L1+=ALLOW、edit **死规则**、shell L1=ASK L2+=ALLOW、delete_file DENY/L4=ASK）；hard-deny 先于规则（.agentnodes/**、permissions.yaml、.git/hooks、sudo、.ssh/.env） | schema.py:251-307,100-126 | 已验证 |
| PathWhitelist | 默认 write_roots=(".",) 全工作区可写；ToolContext 可覆盖 | sandbox/legacy.py:149-151 | 已验证 |

### 1.3 A5 缺口

| 缺口 | 影响 | 量 |
|---|---|---|
| 无内容搜索 | 大仓定位靠 read 翻页，效率与 token 双输 | S-M |
| 无精确编辑（edit 死规则名，权限空转误导） | 大文件整覆盖易丢内容 | M |
| write 无原子写/备份 | 错误覆盖不可恢复——A6 无闭环根基 | S（备份+原子）/M |
| read 无行号无上限 / list 无递归无 gitignore 无上限 | 无法引用行号做编辑；大目录撑爆上下文 | S |

## 2. A6 变更审阅与有限恢复

| 项 | 现状 | 证据 | 定性 |
|---|---|---|---|
| 编辑→审阅→回退闭环 | **完全缺失**（baseline/undo/revert/snapshot/backup 零命中） | 全域 grep | 不可用·缺失 |
| file_edit 事件 | **断头管线**：前端 FileEditBlock.tsx（逐行 diff+增删计数）、SSE 全链、投影 handler **全部就绪**，唯独后端从不 emit（projection_handlers.py:488-494 原文自认） | FileEditBlock.tsx:16-49、sse/types.ts:27 | 部分可用（S 级接通） |
| git_diff | `git diff --no-color`，拒 `-` 开头 pathspec 防注入，max_lines=200；**diff 只回给 LLM，不推 UI** | workspace_tools.py:20-135 | 已验证（仅 LLM） |
| shell 副作用追踪 | **零追踪**（6 条黑名单、无变更采集、DB/网络副作用零记录）；schema.py:97-99 自认 shell 重定向可绕过 hard_deny | shell_tools.py:26-33 | 不可用·无 |
| run_dir 产物 | 回测专用「run 级产物目录+tsv」；模式可改造为编辑基线存储 | models.py:164、loop/spec.py:126-135 | 已验证（需改造） |

### 2.1 A6 缺口

| 缺口 | 影响 | 量 |
|---|---|---|
| 无结构化变更记录/回退 | write 与 shell 侧写均不可恢复 | L（全量）/M（工具侧有限版） |
| file_edit 后端不 emit | 审阅 UI 空转——接通即活 | S |

## 3. A7 上下文图片模型

| 环节 | 现状 | 证据 | 定性 |
|---|---|---|---|
| 前端入口 | **完整**：粘贴/文件选择（≤5MB）/上传按钮/base64 dataURL 直传 `/chat/send_async` images 字段；乐观消息含 image part；ImageBlock+Lightbox 渲染齐备 | Composer.tsx:42,377-417,492-498,161-164 | 已验证 |
| L1→L2 断链 | `routers/chat.py:221` 构造 `SendTurnInput(session_id, content)` **丢弃 body.images**（schemas/chat.py:19 已有字段）；/send 同样丢；send_turn.py:116 无字段承接 | chat.py:166,221,287-298 | **断链精确位置** |
| Message 模型 | 无一等 image part 类型（content:str+metadata；parts 存 message_parts 表基建就绪但服务端从不写 image part） | models.py:91-117、store.py:128-148 | 不可用 |
| provider 链 | `openai_client._build_payload` **纯透传** messages——上游若构造 image_url content 数组即可达模型；**foundation 层 vision 无障碍** | openai_client.py:142-155 | 已验证（通路空置） |
| 历史投影 | history_convert.py:198 只产 `{role, content:str}` 纯文本 | history_convert.py:12,198 | 不可用（纯文本） |
| 模型能力 | `supports_vision` 标记齐备（models.dev modalities 推导+用户覆盖）但**零消费——死数据**；前端不展示 | model_catalog.py:57,188,272 | 死数据 |
| 服务端校验 | 零（Pydantic 收任意 str 列表；校验全在前端单点）；BLOB_TTL 属 trace-blobs 与图片无关 | schemas/chat.py:19 | 不可用 |
| SSE 回放 | 刷新必丢图（服务端从不写 image part；仅本地乐观消息当轮可见） | web_session.py:334-406 | 不可用（随 parts 写入自愈） |
| @文件引用 | useMention.ts:3-5 TODO stub 未接线；breakdown 10 段无 image 段 | useMention.ts、breakdown.py:53-64 | 不可用·缺失 |

### 3.1 A7 缺口

| 缺口 | 影响 | 量 |
|---|---|---|
| L1 丢 images | 图片从未进入后端任何环节 | S |
| 无 image part 类型与投影 | 无法持久化、无法进 LLM 历史、回放丢图 | M |
| provider 未构建 vision content 数组（无 supports_vision gating） | 模型收不到图 | M |
| 服务端校验缺失（大小/类型/base64） | DoS/畸形 payload 风险 | S |
| supports_vision 前端零展示 | 能力无感知（可选） | S |
| breakdown 无 image 段 | 上下文用量失真 | S |
| @文件 mention 未接线 | 独立特性（非图片前置） | M |

## 4. 范围建议与批次切分（呈批）

| 批 | 内容 | 量 | 对应验收 |
|---|---|---|---|
| **M3-A 编码工具补全**（A5 核心） | read 行号+大小上限；list 递归+结果上限（.gitignore 可选注记）；write 原子写（temp+rename）+写前备份；**新 edit 工具**（old/new 精确替换+唯一匹配+失败可见）；**新 grep 工具**（内容搜索：pattern/路径范围/结果上限）——权限 preset 接线（edit 从死规则变实工具） | M | A5 验收「搜索与文件名不混淆；越权/越界/无匹配/多匹配/截断可见」 |
| **M3-B file_edit 接线**（A6 门槛） | write/edit 成功后 emit `file_edit` 事件 → 前端 FileEditBlock 活起来（断头管线接通） | S | A6 验收「展示真实 diff」前置 |
| **M3-C 有限回退**（A6 核心） | 编辑基线：write/edit 写前留存原文（backup 目录，保留期上限）+ 新 restore 能力（回退前比较当前文件，冲突拒绝）；**明确范围=工具侧**：shell 侧写与 DB/网络副作用不追踪不伪称可撤销（D1=a 披露延续） | M | A6 验收「编辑→审阅→安全回退；冲突明确拒绝；副作用不伪称可撤销」 |
| **M3-D 图片链路打通**（A7 核心） | L1 承接 images（服务端校验：大小/类型/base64）→ Message image part + parts 持久化（回放自愈）→ history_convert 构建 vision content 数组（**supports_vision gating**：不支持模型明确反馈）→ breakdown image 段 | M | A7 验收「支持模型真实收到图；不支持模型/越权/超限明确反馈」 |
| 不做/另立项 | @文件 mention（独立特性 M）；前端 supports_vision 展示（S 可选随批）；A6 全量变更追踪（shell/DB/网络，L）；A6 rename/二进制完整覆盖（首版支持新增/修改/删除） | — | — |

### 待裁决

| # | 事项 | 建议 |
|---|---|---|
| D6 | 精确编辑工具形态 | a. **内置 edit 工具**（old/new+唯一匹配，业界标准形态）✓；b. 只增强 write |
| D7 | A6 回退范围 | a. **仅工具侧**（write/edit 的备份+restore；shell 不追踪不伪称）✓；b. 含 shell 追踪（L 级） |
| D8 | A7 图片范围 | a. **完整链**（校验+part+持久化+vision 数组+gating+breakdown；前端已就绪后端补全）✓；b. 最小链（只通到模型，不做持久化——回放仍丢图） |
| D9 | 批次顺序 | 建议 M3-A → B → C → D（A5 工具是 B/C 的地基；D 独立可并行） |

## 5. 验证与提交约定

每批：红测先行 → 实施 → 定向测试 → 串行全量 → batch_gate → 架构数字
同步 → 路径限定中文 commit（不 push）。跨层场景真机验收在 M3 收官复核
统一做（同 M2 惯例：独立 agent 复核 + 真机抽查）。

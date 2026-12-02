# M3-D D3 端到端与受控启用方案（2026-12-02）

> **性质**：实施方案（doc first）。前置：[接线方案 §7](./m3d-wiring-plan-20261201.md)、
> [收口计划 §7](./m3c-m3d-completion-plan-20261201.md)、
> [既有问题修复批次](./preexisting-issues-fix-20261202.md)。
> 提交/部署由用户单独决定；本方案不授权 push。

## 0. 目标与口径

D1/D2 已把链路接通，但**入口仍在无条件拒绝**，且复核发现三个接线缺口。
D3 的目标：受控启用 → 全链路验证 → 真机验收 → 才能宣称「图片输入可用」。

诚实口径（三条不放松）：
1. 底层支持 ≠ 用户可用；D3 全绿之前入口保持拒绝（开关默认关）。
2. 能力判定依据仓库策展元数据，**不等于**渠道实测；真机发图才算数。
3. 只回退工具侧写入的文件、只覆盖图片输入通道；不承诺其它副作用可撤销。

## 1. 复核发现的三个接线缺口

| 缺口 | 现象 | 证据 | 后果 |
|---|---|---|---|
| G1 入口未传 images | `/send_async` 与 `/send` 调 `_send_via_gateway(...)` 时**没有 images 参数** → `SendTurnInput.images` 永远为空 | `interfaces/api/routers/chat.py:279-292`、`:900-902`；`_send_via_gateway` 签名无 images | 链路虽通，但请求侧根本没把图传下去 |
| G2 事实源丢图 | `/send_async` 路径上 send_turn 在 `receipt_only` 分支**早退**（`send_turn.py:582-589`）→ **不发** `message_received`；该路径唯一的事实源发射是 router 自己的（`chat.py:308-319`），**不带 images** → 投影里没有 image part | `chat.py:308-319`；`send_turn.py:582-589` | **不是「被覆盖」，是「压根没带上」**——Web 主路径的图片永远不进投影（刷新即丢图）。另注：投影 handler 是整条替换（`state.messages[message_id] = message`），所以若将来两条路径都发射，**后到的会抹掉先到的 image parts** |
| G3 准入位置太晚 | 准入在 `send_turn._admit_images`，而 `/send_async` **先创建 attempt + 发 attempt.created**（`:256-275`）才调 `_send_via_gateway` | `chat.py:256-279` | 违反 D1「attempt/事件副作用之前拒绝」 |

## 2. 设计

### 2.1 受控启用开关（L2 策略层）

- `foundation/config/settings.py` 声明 `AGENTNODES_CHAT_IMAGE_INPUT`
  （domain: api；**默认未设置 = 关闭**，与现状行为逐字一致）。
- `apps/chat/policy.py` 新增 `image_input_enabled()`——与
  `shell_tools_enabled()` 同款：**产品策略属 L2**，L1 只做哑适配，
  CLI/API/MCP 三个渠道用同一判据。

开关语义：
- **关闭** → 入口对带图请求返回 422「图片输入未启用」（**显式拒绝**，不是静默丢图）；
- **开启** → 走校验 + 能力准入（不支持的模型 → 422）。

### 2.2 准入统一到 L2

`apps/chat/images.py` 新增 `admit_images(images, *, model, config)`：
校验（数量/单张/总量/base64/签名）→ 生效模型解析（`model` 覆盖）→
fail-closed 能力判定。失败抛 `ImageAdmissionError`（带 reason code）。

`send_turn._admit_images` 改为调用它（避免两套判据）；router 在
**创建 attempt 之前**调用它 → 拒绝时零 attempt、零事件副作用。

### 2.3 入口接线

- `_send_via_gateway(..., images=...)` → `SendTurnInput.images`；
- router 的 `message_received` 发射带 images（事实源）；
- `error_map` 增加 `ImageNotSupportedError` / `ImageInputDisabled` → 422。

### 2.4 前端对齐（D2 §3）

Composer 目前对超限文件**静默丢弃**（`size <= 5MiB` 不满足就什么都不发生），
也没有张数/总量上限。改为与服务端同一组数字并**显式提示**：
4 张 / 单张 5 MiB / 总量 20 MiB（按解码后字节计，与后端一致）。

## 3. 测试计划

| 类别 | 用例 |
|---|---|
| 入口 | 开关关闭 + 带图 → 422 且零副作用（无 attempt、无事件）；开关关闭 + 纯文本 → 正常；开关开启 + 合法图 → 200；畸形/超限 → 422（校验文案）；不支持模型 → 422（能力文案） |
| 接线 | `/send_async` 与 `/send` 的请求体 images 到达 `api_chat_request` payload；router 的 `message_received` 带 images |
| 投影 | 写后 GET messages 的 user 消息含 image part（url = data URL） |
| 端到端（假 provider） | 真实 HTTP → 队列 → event_log → 投影 → 捕获 provider 请求，断言**当前用户消息的 content 数组里确实有 image_url**；覆盖纯图片 / 图文 / 多图 / FOLLOWUP / STEER 拒绝 / 不支持模型 / 含图历史 |
| 前端 | Composer 超限提示、数量上限、总量上限（vitest） |
| 真机 | 用宿主已配置的 MiniMax 通道真发一张图 → 拿到回复；记录 provider/模型，不记录密钥与图片数据 |

## 4. 隐私与体量评估口径

- base64 相对原图的放大 ≈ 4/3；叠加事件日志、SSE 帧、快照与历史预算，
  4 张 × 5 MiB ≈ 27 MiB base64。
- 要求：**日志/错误/审计不出现 base64**；历史图片有独立预算
  （28 MiB 字符）；上下文统计对图片按 256 token/张粗估并标注是估算。
- 验收：给出一组**实测**数字（event_log 字节、SSE 帧大小、历史裁剪后残留）。

## 5. 不做

- @文件 mention（另立）；压缩摘要保留视觉内容（明示不保留）；
- 图片下载/外链、抓取远程 URL（只接受 data URL）；
- 二进制/图片的 diff 与回退（M3-C 只覆盖文本文件的写前备份）。

## 6. 退出条件

1. 上述用例全绿 + 全量 pytest 0 failed + batch_gate ALL GREEN；
2. 前端 vitest/tsc/lint 全绿；
3. 真机（真实 provider）发图成功，或**如实记录**阻塞与证据；
4. 隐私/体量实测数字写入文档；
5. 只有 1~4 全过，才把「图片输入可用」写进 README/状态说明；
   开关仍默认关闭，由用户决定何时打开。

## 7. 实施状态（2026-12-02 收尾）→ **方案成文，实施未开始**

- **已完成**：本文（方案）成文；§1 的三个接线缺口（G1/G2/G3）复核定位，
  证据落到 `file:line`。
- **未实施**：§2 的全部改动（开关、准入统一、入口接线、前端对齐）与 §3 的
  全部用例。
- **尝试过并回退**：先落了 `settings.py` 的 `AGENTNODES_CHAT_IMAGE_INPUT`
  声明与 `apps/chat/policy.py::image_input_enabled()`（第一步），收尾时
  **回退未提交**——理由：只有开关没有入口接线时它是**死代码**，且
  `settings.py` 的声明必须与读取点同批落地（声明表要求「与读取点逐条对齐」），
  半截落地会让下一批的人误以为开关已生效。下一批按 §2 重做即可，
  改动量：settings 1 条声明 + policy 1 个函数 + `apps/chat/images.py` 准入
  函数 + router 接线 4 处 + 前端 1 处 + 用例。
- **当前对外行为不变**：入口仍对带图请求明确拒绝（422），开关不存在。

### 7.1 真机条件已确认

宿主 `~/.agentnodes/llm.json` 的激活 profile 是
`minimax / MiniMax-M3.1-Flash`（base_url `https://api.minimaxi.com/v1`），
`~/.agentnodes/.env` 里有 `MINIMAX_API_KEY` → **D3 的真机环节具备条件**
（凭据不在文档里记录值，只记「哪个 provider/模型」）。
注意该 profile 自带 `model_max_output_tokens: 128000`（用户配置，优先级最高，
不受 catalog 取用顺序变更影响）。

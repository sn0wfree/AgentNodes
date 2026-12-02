# 现状数据流图：一次「用户发消息（含图片）」走完全链路（2026-12-02）

> **性质**：**现状**测绘（as-is），不是方案。每条关键路径都带 `file:line` 锚点，可复核。
> 图中的 ⚠ 标出**已确认的缺口**（不是推测），编号见
> [D3 方案 §1](./m3d-d3-acceptance-plan-20261202.md)。
> 配套：[长期路线](./agent-spine-roadmap-20261202.md)、[阶段 1 计划](./agent-stage1-bare-loop-plan-20261202.md)。

## 图 1 · 主干：Web Chat 一次发送（含图片）

```
┌─ 浏览器 webui/frontend ─────────────────────────────────────────────┐
│  Composer.tsx ──images[]/content──► api/client.ts                    │
│  chatStore ◄──SSE 帧── useSSE ◄── GET /api/chat/events              │
│  MessageList ◄─刷新读回─ GET /api/chat/session/{id}/messages        │
└──────────────────────────────────────────────────────────────────────┘
        │  POST /api/chat/send_async  {session_id, content, images[], model}
        │  POST /api/chat/send        （脚本/CLI 同款入口）
        ▼
┌─ L1 interfaces/api/routers/chat.py ──────────────────────────────────┐
│  ① enforce_session_owned()                    归属校验（authz）      │
│  ② _reject_unavailable_images(body)           ⚠ 图未通：现状无条件 422│
│  ③ precheck_history(model=body.model)         含图历史→能力判定      │
│  ④ create Attempt + emit attempt.created      ⚠ G3 准入应在此之前    │
│  ⑤ _send_via_gateway(...)                                            │
│  ⑥ emit message_received（仅 /send_async 路径）⚠ G2 不带 images      │
└──────────────────────────────────────────────────────────────────────┘
        ▼
┌─ L2 apps/chat/send_turn.py ─────────────────────────────────────────┐
│  _precheck_history()      历史严格读（失败→HistoryUnavailable）      │
│  _admit_images()          校验→生效模型→fail-closed 能力  ⚠ G3 偏晚  │
│  api_chat_request(...)    payload{text, images, history, model,...}   │
│  gw.entry.submit(payload) → receipt（accepted / queue_full / reject）│
│  ★ emit message_received（仅 /send 路径，带 images）                 │
│  _event_bridge()          → publish_sse（进程内 SSE 缓冲）           │
└──────────────────────────────────────────────────────────────────────┘
        ▼
┌─ L3 kernel/gateway ──────────────────────────────────────────────────┐
│  EntryPoint.submit → mailbox（per-session FIFO）                     │
│      │  consumer（create_app(start_gateway_consumer=True)）           │
│      ▼                                                               │
│  SessionController._execute                                          │
│    ├─ 组装 messages：ContextHub 前缀注入（goal / memory / skills）    │
│    ├─ _attach_images → 多模态 content 数组 [text, image_url…]         │
│    ├─ _assert_image_capability → 执行时二次防线（fail-closed）       │
│    └─ state → GraphEngine.run → node "react" → make_agent_loop_node │
└──────────────────────────────────────────────────────────────────────┘
        ▼
┌─ L3 kernel/agent/loop（默认 skeleton 引擎）──────────────────────────┐
│  AgentLoop.arun → _run_via_skeleton → LoopEngine.run_stream           │
│                                                                       │
│   PRECHECK ─► REASON ─► after_reason ─► ACT ─► after_act ─► OBSERVE  │
│                │                      │        │                      │
│                │ compaction           │        │ tool_execution       │
│                │ injectors            │        │  ├ 权限闸           │
│                │ llm_call ★           │        │  ├ 执行             │
│                │  └ client.astream    │        │  └ 结果回灌 ★       │
│                │    → deltas ★        │        │                     │
│                │    → assistant 入史 ★│        │                     │
│                └ 预算记账             │        │                     │
│                          FINALIZE（唯一收尾漏斗，幂等）               │
└──────────────────────────────────────────────────────────────────────┘
        │  loop 事件
        ▼
┌─ L3 kernel/session（事实源）─────────────────────────────────────────┐
│  event_log（EventBusV2 / EventStore，append-only）  ← 单一事实源     │
│     ├─ 投影 ─► messages / message_parts（read model，刷新读回）      │
│     └─ 订阅 ─► SSE（Last-Event-ID 游标 + replay.done 哨兵）          │
└──────────────────────────────────────────────────────────────────────┘
        ▼
   L1 GET /api/chat/events（SSE）──► chatStore ─► MessageList / FileEditBlock / ContextRing
   L1 GET /api/chat/session/{id}/messages ─► 刷新读回（投影）
```

**旁路（不进主干，但会拦截它）**
- **权限**：`tools/core.py` 权限闸 → DENY 直接拒；ASK → 挂起等
  `POST /api/chat/permission/respond` 回填（fail-closed）。
- **预算**：`BudgetDecider`（precheck + after_reason）。
- **审批（no-progress）**：`loop/progress.py` 同步阻塞等用户批准。
- **trace/指标**：`telemetry/agent_telemetry.py`（每轮算指纹、写 sink）。
- **压缩**：`compaction` 步骤（历史折叠）。

## 图 2 · agent loop 内部（阶段 1 的对象）

```
                    ┌──────────────── LoopEngine.run_stream ────────────────┐
                    │                                                       │
  prepare ────────►│ ATTACH（事件分发器接管）                              │
                    │   ↓                                                   │
                    │ PRECHECK 闸  ← MaxIterations / Budget / CircuitBreaker│
                    │              ← ExternalTermination                  │
                    │   │  （⚠ 缺口 A：此闸只处理 STOP，CONTINUE 被忽略）   │
                    │   ▼ PROCEED                                          │
                    │ REASON     ← compaction → injectors → llm_call ★    │
                    │   │                                                  │
                    │   ├─ llm_call：client.astream/achat                   │
                    │   │     ├→ deltas（thinking/text）→ SSE              │
                    │   │     └→ assistant 消息 → ctx.messages（rebind）   │
                    │   │                                                  │
                    │   ▼                                                  │
                    │ after_reason 闸 ← Budget → GoalContinuation          │
                    │                 ← Injector → StopSignal → TextFinal │
                    │   │ （顺序敏感：续跑类必须在终答之前）                │
                    │   ▼ CONTINUE=跳过 ACT（进下一轮）                    │
                    │ ACT         ← tool_execution                        │
                    │   ├─ 权限闸 → 执行（只读并行/写串行）                 │
                    │   ├─ 结果 → tool 消息 → ctx.messages（rebind）★      │
                    │   └─ 失败 → error JSON 回灌（不终止循环）             │
                    │   ▼                                                  │
                    │ after_act 闸 ← NoProgress（可挂起审批）              │
                    │   ▼                                                  │
                    │ OBSERVE（after_iteration hook）                      │
                    │   └─ 循环回 PRECHECK（iteration+1）                    │
                    │ FINALIZE（幂等漏斗：loop_end / assistant / iter_end）  │
                    └───────────────────────────────────────────────────────┘
```

## 图 3 · 事实源与投影（为什么刷新能还原）

```
   事件写入（append-only）                      读模型（可重建）
   ┌────────────────────────────┐             ┌─────────────────────────┐
   │ event_log                  │  ──投影──►  │ messages                │
   │  message_received          │             │ message_parts           │
   │  assistant_message         │             │  (text / image /         │
   │  tool_call / tool_result   │             │   file_edit / thinking)  │
   │  iter_start / iter_end     │             └─────────────────────────┘
   │  attempt.* / queue_state   │                      ▲
   │  compact / file_edit …     │                      │ GET /api/chat/session/{id}/messages
   └────────────────────────────┘                      │
            ▲                                          │
            │ 同一个库也直接写 attempts 表（终态摘要+metrics+error）
            │  ★ loop 状态（迭代位置/消息历史/预算/hash 窗口/inbox/审批/挂起）**只在内存**
            │    → 崩溃不可恢复；session/service.py 的重试是「整轮重来」，不是断点续跑
```

## 三个已确认缺口在图上的位置

| 缺口 | 图上位置 | 事实 |
|---|---|---|
| **G1** 入口未传 images | 图 1 的 L1→L2 边界 | `_send_via_gateway(...)` 没有 images 参数 → `SendTurnInput.images` 恒空 → 图 1 的「多模态 content 数组」这一段**永远不会发生** |
| **G2** 事实源不带图 | 图 1 的 ⑥ | `/send_async` 路径上 send_turn 在 `receipt_only` 分支早退（`send_turn.py:582-589`）**不发** `message_received`；唯一的事实源发射是 router 自己的（`chat.py:308-319`），**不带 images** → 投影里没有 image part（**不是被覆盖，是压根没带上**） |
| **G3** 准入位置偏晚 | 图 1 的 ④ vs L2 的 `_admit_images` | `/send_async` 先建 Attempt + 发 `attempt.created`（`chat.py:256-275`），**之后**才进 send_turn 做准入 → 违反「attempt/事件副作用之前拒绝」 |

**另两个引擎级缺口**（在图 2 上）：缺口 A（熔断在 precheck 被忽略 → 熔断打开仍执行工具）
与缺口 B（工具内 attempt 超时被 `_call_step` 吞成 fail-result → `stop_reason="error"` 而非 `"timeout"`），
见[阶段 1 计划 §5](./agent-stage1-bare-loop-plan-20261202.md)。

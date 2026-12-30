import type { SSEHandler } from './types'

/**
 * session_total_tokens: backend authoritative figure for the current
 * attempt. Carries both cumulative spend (total_tokens) and the current
 * context-window occupancy (context_used = size of the prompt most
 * recently sent to the model). ContextUsageBar needs the BOUNDED
 * occupancy, not the cumulative spend — so we store context_used
 * (falling back to total_tokens defensively). Marks the session so
 * later llm_usage deltas are not applied on top (regression B2).
 */
export const sessionTotalTokens: SSEHandler = (data, ctx) => {
  const { sessionId, setTokensUsed, markTotalTokensSeen } = ctx
  const { context_used, total_tokens } = data as {
    context_used?: number
    total_tokens?: number
  }
  if (!sessionId) return
  const used = typeof context_used === 'number' ? context_used : total_tokens
  if (typeof used !== 'number') return
  setTokensUsed(sessionId, used)
  markTotalTokensSeen(sessionId)
}

/**
 * llm_usage: per-call usage delta. The backend accumulates spend into
 * session_total_tokens and re-emits it for every LLM call, so adding
 * here would double-count (regression B2). The current context
 * occupancy is "the prompt size of the most recent call" — an overwrite,
 * not an accumulate. Only act as a fallback when the authoritative
 * session_total_tokens was never seen for this session.
 */
export const llmUsage: SSEHandler = (data, ctx) => {
  const { sessionId, setTokensUsed, state } = ctx
  if (!sessionId || state.hasSeenTotalTokens(sessionId)) return
  const d = data as {
    prompt_tokens?: number
    input_tokens?: number
    total_tokens?: number
  }
  const used =
    d.prompt_tokens ?? d.input_tokens ?? d.total_tokens
  if (typeof used === 'number' && used > 0) {
    setTokensUsed(sessionId, used)
  }
}

/**
 * context.breakdown (R-014 H1): 7 段上下文构成估算。后端每次 LLM call
 * 发一次（agent_telemetry），前端存到 per-session store，供圆环 + hover
 * 明细使用。事件缺失时 UI 走本地估算兜底。
 */
export const contextBreakdown: SSEHandler = (data, ctx) => {
  const { sessionId, setContextBreakdown } = ctx
  if (!sessionId) return
  const segments = data.segments
  if (!segments || typeof segments !== 'object') return
  const clean: Record<string, number> = {}
  for (const [k, v] of Object.entries(segments)) {
    if (typeof v === 'number' && Number.isFinite(v)) clean[k] = v
  }
  if (Object.keys(clean).length === 0) return
  setContextBreakdown(sessionId, clean)
}

/**
 * compact: backend loop auto-compaction succeeded.
 *
 * - tokens_after：压缩后消息估算占用。后端循环压缩后立即回传，前端同步刷新
 *   tokensUsed 并清空旧的 context.breakdown（下一次 LLM 调用会重新发新分段），
 *   避免圆环/顶条停在压缩前的旧值。
 * - 回放期（replay.done 之前）只刷新用量，不弹横幅、不累加 agent 计数——
 *   历史 compact 事件在每次重连/切回会话时都会被重放，否则横幅会重复弹出、
 *   计数会重复累加。
 */
export const compact: SSEHandler = (data, ctx) => {
  const { updateAgent, setLastCompaction, setTokensUsed, setContextBreakdown } = ctx
  const compactData = data as {
    agent_id?: string
    layer?: string
    iteration?: number
    summary?: string
    tokens_after?: number
  }
  if (
    ctx.sessionId &&
    typeof compactData.tokens_after === 'number' &&
    Number.isFinite(compactData.tokens_after) &&
    compactData.tokens_after > 0
  ) {
    setTokensUsed(ctx.sessionId, compactData.tokens_after)
    setContextBreakdown(ctx.sessionId, {})
  }
  if (ctx.isReplay?.()) return
  if (compactData.agent_id) {
    updateAgent(compactData.agent_id, (agent: any) => {
      agent.compaction_count = (agent.compaction_count || 0) + 1
      agent.last_compaction = {
        layer: compactData.layer || 'unknown',
        timestamp: Date.now(),
      }
    })
  }
  setLastCompaction({
    status: 'success',
    layer: compactData.layer || 'unknown',
    timestamp: Date.now(),
    sessionId: ctx.sessionId,
  })
}

/**
 * compact_failed: backend loop compaction threw and rolled back to the full
 * history. Surfaced as a visible failure banner (never console-only), and
 * suppressed during SSE replay for the same reason as compact above.
 */
export const compactFailed: SSEHandler = (data, ctx) => {
  if (ctx.isReplay?.()) return
  const d = data as { stage?: string; error?: string }
  ctx.setLastCompaction({
    status: 'failed',
    layer: d.stage || 'auto',
    error: d.error || '未知错误',
    timestamp: Date.now(),
    sessionId: ctx.sessionId,
  })
}

/**
 * compact_truncated: L4 compaction could not reduce further; oversized tool
 * results were truncated in the LLM-facing copy (originals kept in DB/file).
 * Refreshes usage from tokens_after; replay only refreshes usage.
 */
export const compactTruncated: SSEHandler = (data, ctx) => {
  const d = data as {
    count?: number
    tokens_before?: number
    tokens_after?: number
    tokens_after_upper?: number
    threshold?: number
  }
  if (
    ctx.sessionId &&
    typeof d.tokens_after === 'number' &&
    Number.isFinite(d.tokens_after) &&
    d.tokens_after > 0
  ) {
    ctx.setTokensUsed(ctx.sessionId, d.tokens_after)
    ctx.setContextBreakdown(ctx.sessionId, {})
  }
  if (ctx.isReplay?.()) return
  const count = typeof d.count === 'number' ? d.count : 0
  const usageText =
    typeof d.tokens_before === 'number' && typeof d.tokens_after === 'number'
      ? typeof d.tokens_after_upper === 'number'
        ? `${d.tokens_before} → 估算 ${d.tokens_after} / 保守上界 ${d.tokens_after_upper} tokens`
        : `${d.tokens_before} → ${d.tokens_after} tokens`
      : ''
  const detail = [
    count > 0 ? `已截断 ${count} 条超大工具结果` : '已截断超大工具结果',
    usageText,
    typeof d.threshold === 'number' ? `阈值 ${d.threshold}` : '',
  ].filter(Boolean).join('；')
  ctx.setLastCompaction({
    status: 'truncated',
    layer: 'tool_truncate',
    count,
    tokensBefore: d.tokens_before,
    tokensAfter: d.tokens_after,
    tokensAfterUpper: d.tokens_after_upper,
    threshold: d.threshold,
    error: detail,
    timestamp: Date.now(),
    sessionId: ctx.sessionId,
  })
}

/**
 * compact_segmented: segmented/recursive summary of oversized tool results
 * runs BEFORE truncation when normal compaction is stuck; its process/result
 * reaches the frontend through this compact-series event. Progress rounds
 * update the visible success banner; the final `done` carries the layer
 * counts (targets/segments/rounds/calls). Replay stays silent for the banner
 * but still refreshes usage on done.
 */
export const compactSegmented: SSEHandler = (data, ctx) => {
  const d = data as {
    stage?: string
    round?: number
    targets?: number
    rounds?: number
    segments?: number
    calls?: number
    tokens_before?: number
    tokens_after?: number
    tokens_after_upper?: number
    threshold?: number
  }
  if (d.stage === 'done' && ctx.sessionId && typeof d.tokens_after === 'number' && d.tokens_after > 0) {
    ctx.setTokensUsed(ctx.sessionId, d.tokens_after)
    ctx.setContextBreakdown(ctx.sessionId, {})
  }
  if (ctx.isReplay?.()) return
  if (d.stage === 'round') {
    ctx.setLastCompaction({
      status: 'success',
      layer: `segmented_tool_summary(round=${d.round ?? '?'},targets=${d.targets ?? 0},segments=${d.segments ?? 0},calls=${d.calls ?? 0})`,
      timestamp: Date.now(),
      sessionId: ctx.sessionId,
    })
    return
  }
  if (d.stage === 'done') {
    ctx.setLastCompaction({
      status: 'success',
      layer: `segmented_tool_summary(targets=${d.targets ?? 0},segments=${d.segments ?? 0},rounds=${d.rounds ?? 0},calls=${d.calls ?? 0})`,
      tokensBefore: d.tokens_before,
      tokensAfter: d.tokens_after,
      tokensAfterUpper: d.tokens_after_upper,
      threshold: d.threshold,
      timestamp: Date.now(),
      sessionId: ctx.sessionId,
    })
  }
}

/** C4.2: compact.count — observability event for compact operations. */
export const compactCount: SSEHandler = (data) => {
  const { messages_before, messages_after, tokens_before, tokens_after } = data as {
    messages_before?: number
    messages_after?: number
    tokens_before?: number
    tokens_after?: number
  }
  if (messages_before != null && messages_after != null) {
    // Log for debugging — the banner already shows via compact.ended
    console.log(
      `[compact] ${messages_before} → ${messages_after} messages, ` +
      `${tokens_before ?? '?'} → ${tokens_after ?? '?'} tokens`,
    )
  }
}

/**
 * Defensive cleanup: clear `isStreaming` on every part of every
 * assistant message. The per-protocol handlers (text.ended /
 * thinking_done / tool_result) normally do this, but on disconnect,
 * cancel, or error the terminal event may never arrive — this keeps
 * the UI from showing stuck `running` spinners or perpetually
 * expanding thinking blocks.
 */
function clearAllStreamingParts(ctx: Parameters<SSEHandler>[1]): void {
  // Iterate the live messages and clear isStreaming on every part via
  // the store's `updateMessage` action (which runs inside immer's
  // `set` so the part object is a mutable draft). Direct assignment
  // throws TypeError because the part is a frozen object from immer's
  // auto-freeze — this function is the safety net for disconnect /
  // cancel / error paths where the terminal event never arrives.
  for (const msg of ctx.state.getMessages()) {
    if (msg.role !== 'assistant') continue
    let touched = false
    for (const part of msg.parts) {
      if ((part as { isStreaming?: boolean }).isStreaming) {
        ;(part as { isStreaming?: boolean }).isStreaming = false
        touched = true
      }
    }
    if (!touched) continue
    const id = msg.id
    ctx.updateMessage(id, (draft) => {
      for (const part of draft.parts) {
        ;(part as { isStreaming?: boolean }).isStreaming = false
      }
    })
  }
}

/** agent_done: AgentLoop finished — clear streaming state. */
export const agentDone: SSEHandler = (data, ctx) => {
  clearAllStreamingParts(ctx)
  ctx.setStreamingMessage(null)
  ctx.setActiveAttempt(null)
  // The orchestrator flags attempts that ended with a question to the
  // user (backend runs a continuation guard; this flag survives only
  // when the guard gave up). The orchestrator panel surfaces a
  // "keep going" action from it.
  if (ctx.sessionId) {
    const asked = Boolean((data as { asked_user?: boolean }).asked_user)
    const rawStatus = (data as { status?: unknown }).status
    // 仅正常完成（旧事件无 status 或 status='completed'）才落 completed/等待你；
    // 失败/取消链路带 status:'error'|'failed'|'cancelled'，不在四态枚举内，清空状态点。
    const normalCompletion =
      rawStatus === undefined || rawStatus === null || rawStatus === '' || rawStatus === 'completed'
    ctx.setAskedUser(ctx.sessionId, asked)
    if (normalCompletion) {
      ctx.setSessionStatus(ctx.sessionId, asked ? 'waiting_for_you' : 'completed')
    } else {
      ctx.setSessionStatus(ctx.sessionId, null)
    }
  }
}

/** error: backend surfaced a fatal error — toast + clear streaming.
 *
 * §9 复核：SSE 断线重连会回放历史事件；历史 error 若在每次切回时
 * 重新弹 toast，用户会看到一个早已过时（可能已成功重试多轮）的错误
 * 反复出现。用 addErrorToastOnce 按 message_id/attempt_id 去重——
 * 同一错误只提示一次，新错误仍正常提示。
 */
export const errorEvent: SSEHandler = (data, ctx) => {
  const error = data.error as string
  if (error) {
    // 优先用 message_id / attempt_id 作为稳定去重键；无 id 时退化为错误摘要
    const mid = data.message_id as string | undefined
    const aid = data.attempt_id as string | undefined
    const key = mid || aid || error.slice(0, 120)
    // 2026-11-29：回放期（replay.done 哨兵未到）的历史 error 不弹 toast——
    // 错误气泡已由 DB 恢复（message_type='error' 持久化），重复弹出的完整
    // 429 文本正是「打开会话重放报错」的根因。哨兵之后的实时错误照常提示。
    if (!ctx.isReplay?.()) {
      ctx.addErrorToastOnce(key, error)
    }
  }
  clearAllStreamingParts(ctx)
  ctx.setStreamingMessage(null)
  ctx.setActiveAttempt(null)
  // 失败终止不在四态枚举内：清空状态点，避免误显示「运行中」。
  // 批 7：同时清掉 askedUserSessions，避免后续状态回退把失败会话重新显示为「等待你」。
  if (ctx.sessionId) {
    ctx.setAskedUser(ctx.sessionId, false)
    ctx.setSessionStatus(ctx.sessionId, null)
  }
}

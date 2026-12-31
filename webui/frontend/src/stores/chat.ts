import { create } from 'zustand'
import { immer } from 'zustand/middleware/immer'
import { enableMapSet } from 'immer'
import { api } from '../api/client'
import { shouldInsertSpaceBetween } from '../utils/mastraSmoothStream'
import type { SessionStatus } from '../utils/status'
import { useSessionStore } from './session'
import { useSSEStore } from './sse'

// Required for immer to handle Map/Set types in chat state
enableMapSet()

export type MessageRole = 'user' | 'assistant' | 'system' | 'tool' | 'compaction'

export type MessageType = 'user' | 'assistant' | 'tool' | 'compaction' | 'error' | 'goal'

export interface TextPart {
  type: 'text'
  id: string
  text: string
  /** True while the part is still receiving text_delta events. */
  isStreaming?: boolean
}

export interface ToolCallPart {
  type: 'tool_call'
  id: string
  name: string
  arguments: string | unknown
  result?: string | unknown
  status: 'pending' | 'running' | 'done' | 'error'
  progress?: string[]
  /** True while the tool is still being awaited (tool_call → tool_result). */
  isStreaming?: boolean
  /** Frontend-only timing for A-01 summary rows (not persisted; absent on history reload). */
  startedAt?: number
  endedAt?: number
}

export interface ThinkingPart {
  type: 'thinking'
  text: string
  collapsed?: boolean
  /** True while the reasoning block is still receiving thinking_delta events. */
  isStreaming?: boolean
  /** Per-iteration id from the backend's thinking protocol (think_id).
   * Routes deltas to the exact block and dedupes SSE replays — text
   * parts have the same via text_id. */
  id?: string
}

export interface FileEditPart {
  type: 'file_edit'
  file_path: string
  old_content: string
  new_content: string
}

export interface TablePart {
  type: 'table'
  headers: string[]
  rows: string[][]
  caption?: string
}

export interface ChartPart {
  type: 'chart'
  chart_type: 'bar' | 'line' | 'pie' | 'scatter'
  data: unknown[]
  title?: string
}

export interface ImagePart {
  type: 'image'
  url: string
  alt?: string
}

export interface HtmlPart {
  type: 'html'
  title?: string
  /** Self-contained HTML content (rendered in a sandboxed iframe). */
  content: string
  isStreaming?: boolean
}

/**
 * G7 变更集（审阅 UI 的数据源）。
 *
 * 与后端 change_set_event_payload / 投影 _change_set_part_data 同形：
 * set_id 既是 part 的去重键，也是 /api/chat/changeset/{set_id} 的 id。
 * change_set（落盘前，status=pending_review）与 change_set_decided（终态）
 * 打同一个 part —— 后者就地更新，所以这里不区分事件类型。
 */
export interface ChangeSetFileEntry {
  path: string
  op: string
  status: string
  diff_text?: string | null
  before_hash?: string | null
  after_hash?: string | null
  backup_version_id?: string | null
  error?: string | null
  /** Q6：批注列预留，本轮不做 UI。 */
  comment?: string | null
}

export interface ChangeSetPart {
  type: 'change_set'
  set_id: string
  source: string
  status: string
  files: ChangeSetFileEntry[]
}

export interface AgentPart {
  type: 'agent'
  id: string
  agentId: string
  name: string
  status: 'pending' | 'running' | 'completed' | 'failed'
  toolCalls: ToolCallPart[]
  streamingText: string
  startedAt: number
  finishedAt?: number
  tokensUsed?: number
  error?: string
  isStreaming?: boolean
}

export type MessagePart = TextPart | ToolCallPart | ThinkingPart | FileEditPart | TablePart | ChartPart | ImagePart | HtmlPart | ChangeSetPart | AgentPart

export interface CompactionNotice {
  /** 压缩层（成功时）；失败时可为阶段标记（如 compact / persist） */
  layer?: string
  status?: 'success' | 'failed' | 'truncated'
  error?: string
  sessionId?: string | null
  timestamp: number
  /** 截断的超大工具结果条数 */
  count?: number
  tokensBefore?: number
  tokensAfter?: number
  /** 保守上界（按密度假设；与估算 tokensAfter 区分展示） */
  tokensAfterUpper?: number
  threshold?: number
}

export interface Message {
  id: string
  session_id: string
  role: MessageRole
  agent_id?: string
  parts: MessagePart[]
  created_at: number
  message_type?: MessageType
  metadata?: {
    model?: string
    tokens_used?: number
    iteration?: number
    queue_position?: number
    queue_length?: number
    queue_status?: 'processing' | 'queued'
    status?: string
    details?: string
    error?: string
    /** L2 claim validation result (truthfulness). Populated by the
     *  backend when claim validation is enabled; drives the
     *  🟢/🟡/🔴 verifiability badge in AssistantMessage. */
    claim_validation?: {
      ok: boolean
      total_claims: number
      verified: string[]
      unverified: string[]
      confidence: number
      detail: string
    }
    /** Goal state snapshot (message_type='goal'). Populated by the
     *  goal_updated SSE handler / projector; drives the GoalMessage
     *  card in the chat stream (docs/goal-events-panel-link.md). */
    goal_id?: string
    change_type?: 'create' | 'evidence' | 'complete' | string
    objective?: string
    progress_percent?: number
    goal_status?: string
    criteria?: Array<{
      criterion_id: string
      text: string
      status: string
      evidence_count: number
    }>
    evidence_count?: number
    evidence_text?: string
    recap?: string
    /** Study chat: message category for filtering/display. */
    kind?: 'agent' | 'directive' | 'chat' | 'system' | 'round-separator'
    /** Study chat: round number this message belongs to. */
    round?: number
  }
}

interface ChatState {
  messages: Map<string, Message>
  streamingMessageId: string | null
  streamingText: string
  activeAttemptId: string | null
  /**
   * Tier 1 A1: most recent pending permission_request from the
   * backend. The PermissionRequestDialog subscribes to this and
   * posts the verdict via /api/chat/permission/respond.
   * Single-slot — concurrent requests are unusual because the
   * AgentLoop is sequential within one attempt.
   */
  pendingPermission: import('../hooks/sse/permissionHandlers').PermissionRequest | null
  /** Per-session flag: true when the consumer queue was paused after cancel. */
  queuePaused: Map<string, boolean>
  /**
   * Per-session flag: true when the last finished attempt ended with the
   * agent asking the user a question instead of completing the task
   * (backend agent_done.asked_user). The DAG orchestrator surfaces a
   * "continue" action from this.
   */
  askedUserSessions: Map<string, boolean>
  setAskedUser: (sessionId: string, asked: boolean) => void
  /** Per-session current queue length snapshot. */
  queueLengths: Map<string, number>
  /**
   * A-03：per-session 任务状态，由既有 SSE 事件（message_received /
   * attempt.started / permission_request|result / queue_paused /
   * agent_done / error）写入；只做四态映射，不新增语义状态。
   */
  sessionStatuses: Map<string, SessionStatus>
  setSessionStatus: (sessionId: string, status: SessionStatus | null) => void
  /**
   * Per-session current context-window occupancy (bounded token count,
   * from session_total_tokens.context_used). Drives ContextUsageBar.
   * Reflects compaction: drops after the context is compressed.
   */
  tokensUsed: Map<string, number>
  /**
   * R-014 H1：per-session 7 段上下文构成（来自 context.breakdown SSE 事件）。
   * 供圆环 + hover 明细使用；无数据时为空对象，UI 走估算兜底。
   */
  contextBreakdown: Map<string, Record<string, number>>
  setContextBreakdown: (sessionId: string, segments: Record<string, number>) => void
  /**
   * Per-session flag: true once `session_total_tokens` has been seen.
   * `session_total_tokens` is the backend-authoritative value; per-call
   * `llm_usage` deltas must NOT be applied on top of it (double
   * counting). `llm_usage` only acts as a fallback for sessions that
   * never saw the authoritative event.
   */
  totalTokensSeen: Map<string, boolean>
  /** Most recent compaction event (for CompactBanner). */
  lastCompaction: CompactionNotice | null
  setLastCompaction: (c: CompactionNotice | null) => void
  /** C3: latest trace_id from SSE events (for log correlation). */
  traceId: string | null
  setTraceId: (id: string | null) => void
  /**
   * Per-part streaming text preview buffer.
   *
   * Modeled after opencode's `part_text_accum_delta`: every text_delta
   * / thinking_delta / tool.input_delta event lands here keyed by
   * partId, on top of the persistent part.text update. `readPartText`
   * prefers the accum buffer (so the first character of a new part
   * becomes visible the instant it arrives) and falls back to the
   * persistent text once the part is sealed (text.ended /
   * thinking_end / tool_result).
   *
   * Cleared by `clearPartAccum` when the corresponding part transitions
   * to a terminal state, and wholesale by `clearMessages` /
   * `setMessages`.
   */
  partTextAccumDelta: Record<string, string>
  accumulatePartText: (partId: string, delta: string) => void
  clearPartAccum: (partId: string) => void
  clearAllPartAccum: () => void
  setMessages: (messages: Message[]) => void
  addMessage: (message: Message) => void
  removeMessage: (id: string) => void
  updateMessage: (id: string, updater: (msg: Message) => void) => void
  /** P0-1: atomic text-delta write — canonical part text, per-part preview
   * buffer and legacy global stream in a single immer set(), so one SSE
   * chunk triggers one store notification instead of three. */
  applyTextDelta: (messageId: string, textId: string, text: string) => void
  setStreamingMessage: (id: string | null) => void
  setStreamingText: (text: string) => void
  appendStreamingText: (delta: string) => void
  setActiveAttempt: (attemptId: string | null) => void
  cancelAttempt: () => Promise<void>
  resumeQueue: () => Promise<void>
  setQueuePaused: (sessionId: string, paused: boolean) => void
  setQueueLength: (sessionId: string, length: number) => void
  setTokensUsed: (sessionId: string, tokens: number) => void
  markTotalTokensSeen: (sessionId: string) => void
  /** Per-session flag: older messages exist beyond the loaded window. */
  hasMore: Map<string, boolean>
  setHasMore: (sessionId: string, more: boolean) => void
  /** Load the next older page (before the earliest loaded message). */
  loadMoreMessages: (sessionId: string) => Promise<void>
  loadMessages: (sessionId: string) => Promise<void>
  /**
   * Reload recovery: rebuild streaming/queued state after a page
   * reload from GET /api/chat/attempts (see
   * docs/streaming-reload-recovery.md). Called at the end of
   * loadMessages; SSE replay alone cannot restore it because
   * `attempt.started` / `message_received` sit before the
   * Last-Event-ID cursor.
   */
  fetchSessionAttempts: (sessionId: string) => Promise<void>
  clearMessages: () => void
}

// Bump on every loadMessages call so stale responses are dropped
// (rapid session switching must not let an old response overwrite
// the currently viewed session's messages).
let loadMessagesSeq = 0

// ── F6: SSE-synthetic vs DB-message twin dedup ──────────────────────
// Live study/agent events are injected locally with synthetic ids
// (sse:/agent:/skip:); the projector also materializes the same events
// as DB messages. loadMessages replaces the map so twins can't
// accumulate there, but loadMoreMessages APPENDS the older DB window —
// without dedup the boundary page coexists with its synthetic twin.

const SYNTHETIC_ID_PREFIXES = ['sse:', 'agent:', 'skip:']
const TWINS_TIME_TOLERANCE_S = 2

function syntheticSignature(m: Message): string | null {
  const first = m.parts.find((p) => p.type === 'text') as TextPart | undefined
  if (!first || !first.text) return null
  return first.text.slice(0, 40)
}

function dedupeSyntheticTwins(
  state: { messages: Map<string, Message> },
  sessionId: string,
  loaded: Message[],
): void {
  if (loaded.length === 0) return
  const loadedSigs = loaded.map((m) => ({
    at: m.created_at,
    sig: syntheticSignature(m),
  }))
  for (const [id, m] of Array.from(state.messages)) {
    if (m.session_id !== sessionId) continue
    if (!SYNTHETIC_ID_PREFIXES.some((p) => id.startsWith(p))) continue
    const sig = syntheticSignature(m)
    if (sig === null) continue
    const hasTwin = loadedSigs.some(
      (l) =>
        l.sig === sig &&
        Math.abs(l.at - m.created_at) <= TWINS_TIME_TOLERANCE_S,
    )
    if (hasTwin) state.messages.delete(id)
  }
}

export const useChatStore = create<ChatState>()(
  immer((set, get) => ({
    messages: new Map(),
    streamingMessageId: null,
    streamingText: '',
    activeAttemptId: null,
    queuePaused: new Map(),
    askedUserSessions: new Map(),
    queueLengths: new Map(),
    sessionStatuses: new Map(),
    tokensUsed: new Map(),
    contextBreakdown: new Map(),
    totalTokensSeen: new Map(),
    lastCompaction: null,
    partTextAccumDelta: {},
    pendingPermission: null,
    traceId: null,
    setLastCompaction: (c) => set({ lastCompaction: c }),
    setTraceId: (id) => set({ traceId: id }),
    accumulatePartText: (partId, delta) =>
      set((state) => {
        if (!delta) return
        const prev = state.partTextAccumDelta[partId] ?? ''
        // Chunk-boundary space recovery — see
        // ``shouldInsertSpaceBetween`` in utils/mastraSmoothStream.
        // DeepSeek-V4-Flash streams one BPE token per SSE chunk and
        // drops the leading space of each. We re-insert one here so
        // ``partTextAccumDelta`` carries the words the user expects
        // to see. The persisted backend ``part.text`` is *not* touched
        // — it stays raw.
        state.partTextAccumDelta[partId] = shouldInsertSpaceBetween(prev, delta)
          ? prev + ' ' + delta
          : prev + delta
      }),
    clearPartAccum: (partId) =>
      set((state) => {
        if (partId in state.partTextAccumDelta) {
          delete state.partTextAccumDelta[partId]
        }
      }),
    clearAllPartAccum: () =>
      set((state) => {
        state.partTextAccumDelta = {}
      }),
    setMessages: (messages) =>
      set((state) => {
        state.messages.clear()
        messages.forEach((m) => state.messages.set(m.id, m))
        state.partTextAccumDelta = {}
      }),
    addMessage: (message) =>
      set((state) => {
        state.messages.set(message.id, message)
      }),
    removeMessage: (id) =>
      set((state) => {
        state.messages.delete(id)
      }),
    updateMessage: (id, updater) =>
      set((state) => {
        const msg = state.messages.get(id)
        if (msg) updater(msg)
      }),
    applyTextDelta: (messageId, textId, text) =>
      set((state) => {
        // 1) Canonical part text (findLast by id).
        const msg = state.messages.get(messageId)
        if (msg) {
          let found = false
          for (let i = msg.parts.length - 1; i >= 0; i--) {
            const p = msg.parts[i]
            if (p && p.type === 'text' && p.id === textId) {
              p.text += text
              p.isStreaming = true
              found = true
              break
            }
          }
          if (!found) {
            msg.parts.push({ type: 'text', id: textId, text, isStreaming: true })
          }
        }
        // 2) Per-part preview buffer with chunk-boundary space recovery.
        const prev = state.partTextAccumDelta[textId] ?? ''
        state.partTextAccumDelta[textId] = shouldInsertSpaceBetween(prev, text)
          ? prev + ' ' + text
          : prev + text
        // 3) Legacy global streaming text (back-compat).
        state.streamingText += text
      }),
    setStreamingMessage: (id) => set({ streamingMessageId: id }),
    setStreamingText: (text) => set({ streamingText: text }),
    appendStreamingText: (delta) =>
      set((state) => {
        state.streamingText += delta
      }),
    setActiveAttempt: (attemptId) => set({ activeAttemptId: attemptId }),
    setAskedUser: (sessionId, asked) =>
      set((state) => {
        const next = new Map(state.askedUserSessions)
        next.set(sessionId, asked)
        return { askedUserSessions: next }
      }),
    cancelAttempt: async (sessionId?: string) => {
      const { activeAttemptId } = get()
      const sid =
        sessionId ?? useSessionStore.getState().currentSessionId
      if (!sid) return

      let cancelled = false
      try {
        const res = await api.post<{ status?: string }>('/chat/cancel', {
          session_id: sid,
          attempt_id: activeAttemptId,
        })
        cancelled = res?.status === 'cancelled'
      } catch (err) {
        console.error('Cancel failed:', err)
      }

      // Clear streaming state. 后端确认取消后邮箱进入 paused；前端同步置位，
      // 避免 queue_paused SSE 到达前的窗口里 A-04 本地队列抢跑自动派发。
      set((state) => {
        state.streamingMessageId = null
        state.streamingText = ''
        state.activeAttemptId = null
        if (cancelled) state.queuePaused.set(sid, true)
        state.sessionStatuses.delete(sid)
      })
    },
    resumeQueue: async (sessionId?: string) => {
      const sid =
        sessionId ?? useSessionStore.getState().currentSessionId
      if (!sid) return
      try {
        await api.post('/chat/queue/resume', { session_id: sid })
        set((state) => {
          state.queuePaused.set(sid, false)
        })
      } catch (err) {
        console.error('Resume queue failed:', err)
      }
    },
    setQueuePaused: (sessionId, paused) =>
      set((state) => {
        state.queuePaused.set(sessionId, paused)
      }),
    setQueueLength: (sessionId, length) =>
      set((state) => {
        state.queueLengths.set(sessionId, length)
      }),
    setSessionStatus: (sessionId, status) =>
      set((state) => {
        if (status) state.sessionStatuses.set(sessionId, status)
        else state.sessionStatuses.delete(sessionId)
      }),
    setTokensUsed: (sessionId, tokens) =>
      set((state) => {
        state.tokensUsed.set(sessionId, tokens)
      }),
    setContextBreakdown: (sessionId, segments) =>
      set((state) => {
        state.contextBreakdown.set(sessionId, segments)
      }),
    markTotalTokensSeen: (sessionId) =>
      set((state) => {
        state.totalTokensSeen.set(sessionId, true)
      }),
    hasMore: new Map(),
    setHasMore: (sessionId, more) =>
      set((state) => {
        state.hasMore.set(sessionId, more)
      }),
    clearMessages: () =>
      set((state) => {
        state.messages.clear()
        state.streamingMessageId = null
        state.streamingText = ''
        state.activeAttemptId = null
        state.queuePaused.clear()
        state.queueLengths.clear()
        state.sessionStatuses.clear()
        state.tokensUsed.clear()
        state.totalTokensSeen.clear()
        state.hasMore.clear()
        state.partTextAccumDelta = {}
      }),
    loadMessages: async (sessionId: string) => {
      const seq = ++loadMessagesSeq
      try {
        const data = await api.get<{ messages: Message[]; has_more?: boolean }>(
          `/chat/session/${sessionId}/messages?limit=200`
        )
        if (seq !== loadMessagesSeq) return // stale response (session switched)
        // 标记历史快照写入窗口：订阅 chatStore 的组件（如 DAG 步骤应用）
        // 不能把刚加载的历史工具结果当成实时完成事件。
        useSSEStore.getState().setSessionHydrating(sessionId, true)
        try {
          set((state) => {
            state.messages.clear()
            data.messages.forEach((m) => state.messages.set(m.id, m))
            state.hasMore.set(sessionId, !!data.has_more)
            // History load brings persisted parts back; any preview buffer
            // from a previous live stream is now stale.
            state.partTextAccumDelta = {}
          })
        } finally {
          useSSEStore.getState().setSessionHydrating(sessionId, false)
        }
        // Reload recovery: re-attach streaming/queued state for any
        // in-flight attempt (see fetchSessionAttempts docstring).
        await useChatStore.getState().fetchSessionAttempts(sessionId)
      } catch (err) {
        console.error('loadMessages error:', err)
        // Stale requests are already superseded by a newer session load;
        // swallow those. A real failure propagates so switchSession can
        // surface a visible error state instead of leaving a blank pane.
        if (seq !== loadMessagesSeq) return
        throw err
      }
    },
    fetchSessionAttempts: async (sessionId: string) => {
      const seq = loadMessagesSeq
      try {
        const data = await api.get<{
          attempts: {
            attempt_id: string
            message_id: string
            status: 'running' | 'queued' | 'failed'
            prompt: string
            created_at: string
            error?: string
          }[]
        }>(`/chat/attempts?session_id=${sessionId}`)
        if (seq !== loadMessagesSeq) return // stale response (session switched)
        const attempts = data.attempts ?? []
        set((state) => {
          // §9 复核修复（过时错误反复重现）：
          // failed attempt 只在「它是本 session 最新一轮」时才显示错误气泡。
          // 若用户已继续对话（后面有更晚的消息），这次失败早已过时，不该在
          // 每次切回会话时重新弹出。
          //
          // 比较基准用「该失败所对应消息自身的时间」而不是 attempt.created_at：
          // attempt 记录比消息落库早约 0.1s（先记 attempt，后 flush 消息），
          // 若用 attempt 时间比较，会把「失败即最新一轮」误判为过时而不显示 ——
          // 那样真正该弹的错误就丢了。
          const newestAt = state.messages.size
            ? Math.max(...[...state.messages.values()].map((m) => m.created_at ?? 0))
            : 0
          attempts.forEach((a, i) => {
            const mid = a.message_id
            if (!mid) return
            const createdAt = a.created_at ? Date.parse(a.created_at) / 1000 : Date.now() / 1000
            if (a.status === 'running') {
              // The message may not be materialized yet (reload inside
              // the first iteration, before the iter_start flush) —
              // create a placeholder so the streaming indicator has a
              // message to attach to. Later flush/SSE events take over.
              if (!state.messages.has(mid)) {
                state.messages.set(mid, {
                  id: mid,
                  session_id: sessionId,
                  role: 'assistant',
                  parts: [{ type: 'text', id: `seed-${mid}`, text: '' }],
                  created_at: createdAt,
                })
              }
              state.activeAttemptId = a.attempt_id
              state.streamingMessageId = mid
            } else if (a.status === 'failed' && a.error) {
              // C1: show failed attempt as an error message bubble —
              // 但仅限**最新**失败；更早的失败已被后续对话覆盖（过时）。
              const failedMsg = state.messages.get(mid)
              const failedAt = failedMsg?.created_at ?? createdAt
              const isLatest = failedAt >= newestAt
              if (isLatest && !state.messages.has(mid)) {
                state.messages.set(mid, {
                  id: mid,
                  session_id: sessionId,
                  role: 'assistant',
                  parts: [{ type: 'text', id: `err-${mid}`, text: a.error }],
                  created_at: createdAt,
                  metadata: { status: 'error', error: a.error },
                })
              }
            } else {
              // Queued: rebuild the in-memory placeholder (it is never
              // persisted; projector only materializes user messages).
              const meta = {
                queue_status: 'queued' as const,
                queue_position: i + 1,
                queue_length: attempts.length,
              }
              const existing = state.messages.get(mid)
              if (existing) {
                existing.metadata = { ...(existing.metadata ?? {}), ...meta }
              } else {
                state.messages.set(mid, {
                  id: mid,
                  session_id: sessionId,
                  role: 'assistant',
                  parts: [{ type: 'text', id: `seed-${mid}`, text: '' }],
                  created_at: createdAt,
                  metadata: meta,
                })
              }
            }
          })
        })
      } catch (err) {
        // Degrade gracefully: no streaming indicator (same as before
        // this feature); live SSE events take over on the next delta.
        console.error('fetchSessionAttempts error:', err)
      }
    },
    loadMoreMessages: async (sessionId: string) => {
      const { messages } = useChatStore.getState()
      // Find the earliest loaded message (oldest created_at) as cursor
      let earliest: Message | null = null
      for (const m of messages.values()) {
        if (m.session_id !== sessionId) continue
        if (!earliest || m.created_at < earliest.created_at) earliest = m
      }
      if (!earliest) return
      try {
        const data = await api.get<{ messages: Message[]; has_more?: boolean }>(
          `/chat/session/${sessionId}/messages?limit=200&before=${earliest.created_at}`
        )
        set((state) => {
          data.messages.forEach((m) => state.messages.set(m.id, m))
          state.hasMore.set(sessionId, !!data.has_more)
          // Drop synthetic live messages that this older DB page now
          // covers (same event injected twice would render twice).
          dedupeSyntheticTwins(state, sessionId, data.messages)
        })
      } catch (err) {
        console.error('loadMoreMessages error:', err)
      }
    },
  }))
)

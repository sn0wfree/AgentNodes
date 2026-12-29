import { describe, it, expect, beforeEach, vi } from 'vitest'
import { useChatStore } from '../stores/chat'
import {
  SESSION_STATUS_META,
  resolveSessionStatus,
  type SessionStatus,
} from '../utils/status'
import { messageReceived, attemptStarted, queuePaused } from '../hooks/sse/queueHandlers'
import { agentDone, errorEvent } from '../hooks/sse/controlHandlers'
import { permissionRequest, permissionResult } from '../hooks/sse/permissionHandlers'
import type { SSEContext } from '../hooks/sse/types'

function makeCtx(overrides: Partial<SSEContext> = {}): SSEContext {
  const store = useChatStore.getState()
  return {
    sessionId: 'sess-1',
    state: {
      getMessage: (id) => store.messages.get(id),
      getMessages: () => useChatStore.getState().messages.values(),
      isQueuePaused: (sid) => !!useChatStore.getState().queuePaused.get(sid),
      hasSeenTotalTokens: () => false,
      getTokensUsed: () => 0,
    },
    addMessage: store.addMessage,
    updateMessage: store.updateMessage,
    applyTextDelta: store.applyTextDelta,
    setStreamingMessage: store.setStreamingMessage,
    setStreamingText: store.setStreamingText,
    appendStreamingText: () => {},
    setQueuePaused: store.setQueuePaused,
    setQueueLength: store.setQueueLength,
    setSessionStatus: (sid, status) => useChatStore.getState().setSessionStatus(sid, status),
    setTokensUsed: () => {},
    setContextBreakdown: () => {},
    markTotalTokensSeen: () => {},
    setActiveAttempt: () => {},
    setAskedUser: store.setAskedUser,
    setLastCompaction: () => {},
    accumulatePartText: () => {},
    clearPartAccum: () => {},
    updateAgent: () => {},
    updateNodeStatus: () => {},
    setExecutionProgress: () => {},
    setGoal: () => {},
    addToast: () => {},
    addErrorToastOnce: () => true,
    patchSessionMeta: () => {},
    setPendingPermission: (req) => useChatStore.setState({ pendingPermission: req }),
    clearPendingPermission: (toolCallId) =>
      useChatStore.setState((state) =>
        state.pendingPermission?.tool_call_id === toolCallId
          ? { pendingPermission: null }
          : {},
      ),
    ...overrides,
  } as SSEContext
}

beforeEach(() => {
  useChatStore.setState({
    messages: new Map(),
    streamingMessageId: null,
    streamingText: '',
    queueLengths: new Map(),
    queuePaused: new Map(),
    sessionStatuses: new Map(),
    askedUserSessions: new Map(),
    pendingPermission: null,
  } as never)
})

describe('A-03 会话状态枚举与既有状态映射', () => {
  it('exposes exactly four states with the expected labels', () => {
    const keys = Object.keys(SESSION_STATUS_META) as SessionStatus[]
    expect(keys.sort()).toEqual(['completed', 'needs_input', 'running', 'waiting_for_you'])
    expect(SESSION_STATUS_META.running.label).toBe('运行中')
    expect(SESSION_STATUS_META.waiting_for_you.label).toBe('等待你')
    expect(SESSION_STATUS_META.needs_input.label).toBe('需输入')
    expect(SESSION_STATUS_META.completed.label).toBe('已完成')
  })

  it('resolveSessionStatus maps existing store fields one-to-one and returns null when unknown', () => {
    expect(resolveSessionStatus('s', { statuses: new Map([['s', 'completed']]) })).toBe('completed')
    expect(resolveSessionStatus('s', { statuses: new Map([['s', 'running']]) })).toBe('running')
    expect(
      resolveSessionStatus('s', {
        askedUserSessions: new Map([['s', true]]),
      }),
    ).toBe('waiting_for_you')
    expect(
      resolveSessionStatus('s', {
        queuePaused: new Map([['s', true]]),
      }),
    ).toBe('waiting_for_you')
    expect(
      resolveSessionStatus('s', {
        pendingPermission: { session_id: 's' },
      }),
    ).toBe('needs_input')
    expect(
      resolveSessionStatus('s', {
        streamingMessageId: 'm-1',
        currentSessionId: 's',
      }),
    ).toBe('running')
    expect(
      resolveSessionStatus('s', {
        queueLengths: new Map([['s', 2]]),
      }),
    ).toBe('running')
    expect(resolveSessionStatus('s', {})).toBeNull()
    // 别的会话的 streaming/permission 不会污染本会话
    expect(
      resolveSessionStatus('s', {
        streamingMessageId: 'm-1',
        currentSessionId: 'other',
        pendingPermission: { session_id: 'other' },
      }),
    ).toBeNull()
  })

  it('message_received and attempt.started mark the session running', () => {
    messageReceived(
      {
        user_message_id: 'u-1',
        assistant_message_id: 'a-1',
        content: 'hi',
        status: 'processing',
      },
      makeCtx(),
    )
    expect(useChatStore.getState().sessionStatuses.get('sess-1')).toBe('running')

    useChatStore.getState().setSessionStatus('sess-1', null)
    attemptStarted({ message_id: 'a-1' }, makeCtx())
    expect(useChatStore.getState().sessionStatuses.get('sess-1')).toBe('running')
  })

  it('queue_paused marks waiting_for_you (existing pause state)', () => {
    queuePaused({}, makeCtx())
    expect(useChatStore.getState().queuePaused.get('sess-1')).toBe(true)
    expect(useChatStore.getState().sessionStatuses.get('sess-1')).toBe('waiting_for_you')
  })

  it('permission_request marks needs_input + carries session_id; permission_result resumes running', () => {
    permissionRequest(
      { tool_call_id: 'tc-1', tool_name: 'write_file', args: {}, pattern: '*', target: 'x' },
      makeCtx(),
    )
    expect(useChatStore.getState().sessionStatuses.get('sess-1')).toBe('needs_input')
    expect(useChatStore.getState().pendingPermission?.session_id).toBe('sess-1')

    permissionResult({ tool_call_id: 'tc-1', action: 'allow' }, makeCtx())
    expect(useChatStore.getState().pendingPermission).toBeNull()
    expect(useChatStore.getState().sessionStatuses.get('sess-1')).toBe('running')
  })

  it('agent_done maps asked_user to waiting_for_you, otherwise completed; error clears the badge', () => {
    agentDone({ asked_user: true }, makeCtx())
    expect(useChatStore.getState().sessionStatuses.get('sess-1')).toBe('waiting_for_you')

    agentDone({ asked_user: false }, makeCtx())
    expect(useChatStore.getState().sessionStatuses.get('sess-1')).toBe('completed')

    useChatStore.getState().setSessionStatus('sess-1', 'running')
    const errCtx = makeCtx({ addErrorToastOnce: vi.fn(() => true) })
    errorEvent({ error: 'boom' }, errCtx)
    expect(useChatStore.getState().sessionStatuses.get('sess-1')).toBeUndefined()
  })

  it('agent_done with non-completed status (error/failed/cancelled) clears the badge instead of completed', () => {
    for (const status of ['error', 'failed', 'cancelled']) {
      useChatStore.getState().setSessionStatus('sess-1', 'running')
      agentDone({ status, asked_user: false }, makeCtx())
      expect(useChatStore.getState().sessionStatuses.get('sess-1')).toBeUndefined()
      expect(
        resolveSessionStatus('sess-1', {
          statuses: useChatStore.getState().sessionStatuses,
        }),
      ).toBeNull()
    }
    // 显式 status='completed' 仍是正常完成
    useChatStore.getState().setSessionStatus('sess-1', 'running')
    agentDone({ status: 'completed', asked_user: false }, makeCtx())
    expect(useChatStore.getState().sessionStatuses.get('sess-1')).toBe('completed')
  })

  it('errorEvent clears askedUserSessions so resolveSessionStatus does not fall back to waiting_for_you', () => {
    useChatStore.getState().setAskedUser('sess-1', true)
    expect(
      resolveSessionStatus('sess-1', {
        statuses: useChatStore.getState().sessionStatuses,
        askedUserSessions: useChatStore.getState().askedUserSessions,
      }),
    ).toBe('waiting_for_you')

    errorEvent({ error: 'boom' }, makeCtx({ addErrorToastOnce: vi.fn(() => true) }))
    expect(useChatStore.getState().askedUserSessions.get('sess-1')).toBe(false)
    expect(
      resolveSessionStatus('sess-1', {
        statuses: useChatStore.getState().sessionStatuses,
        askedUserSessions: useChatStore.getState().askedUserSessions,
      }),
    ).toBeNull()
  })
})

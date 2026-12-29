/**
 * 批 5：切会话加载态与失败提示。
 */
import { describe, it, expect, beforeEach, vi } from 'vitest'
import { render, screen, fireEvent, act } from '@testing-library/react'
import { useSessionStore } from '../stores/session'
import { useChatStore } from '../stores/chat'
import { useAgentStore } from '../stores/agents'
import { useWorkflowStore } from '../stores/workflow'
import { useGoalStore } from '../stores/goal'
import { MessageList } from '../components/chat/MessageList'
import { ChatSessionProvider } from '../contexts/ChatSessionContext'

vi.mock('../api/client', () => ({
  api: {
    get: vi.fn(),
    post: vi.fn(),
    put: vi.fn(),
    patch: vi.fn(),
    delete: vi.fn(),
    sse: vi.fn(),
  },
}))

import { api } from '../api/client'
const mockedApi = api as unknown as {
  get: ReturnType<typeof vi.fn>
  post: ReturnType<typeof vi.fn>
  patch: ReturnType<typeof vi.fn>
  delete: ReturnType<typeof vi.fn>
}

const EMPTY_STATE = { agents: null, goal: null, workflow: null }

function resetStores() {
  useChatStore.setState({
    messages: new Map(),
    streamingMessageId: null,
    streamingText: '',
    activeAttemptId: null,
    partTextAccumDelta: {},
    hasMore: new Map(),
  })
  useSessionStore.setState({
    sessions: [],
    openSessionIds: [],
    currentSessionId: null,
    loadingSessionId: null,
    sessionLoadError: null,
  })
  useAgentStore.setState({ agents: new Map() })
  useWorkflowStore.setState({
    presets: [],
    currentPresetId: null,
    dagNodes: [],
    dagEdges: [],
    executionProgress: 0,
  })
  useGoalStore.setState({ currentGoal: null })
}

beforeEach(() => {
  vi.clearAllMocks()
  resetStores()
})

describe('session store — loading / failure / retry', () => {
  it('sets loadingSessionId while switching and clears it on success', async () => {
    useSessionStore.setState({
      sessions: [
        { id: 'a', title: 'A', created_at: 1, updated_at: 1, starred: false, tags: [], message_count: 0, archived: false },
        { id: 'b', title: 'B', created_at: 2, updated_at: 2, starred: false, tags: [], message_count: 0, archived: false },
      ],
      openSessionIds: ['a', 'b'],
      currentSessionId: 'a',
    })
    let resolveMessages!: (v: unknown) => void
    mockedApi.get.mockImplementation((url: string) => {
      if (url.includes('/messages')) {
        return new Promise((r) => { resolveMessages = r })
      }
      if (url.includes('/state')) return Promise.resolve(EMPTY_STATE)
      if (url.includes('/chat/attempts')) return Promise.resolve({ attempts: [] })
      return Promise.resolve({})
    })

    const p = useSessionStore.getState().switchSession('b')
    expect(useSessionStore.getState().currentSessionId).toBe('b')
    expect(useSessionStore.getState().loadingSessionId).toBe('b')
    expect(useSessionStore.getState().sessionLoadError).toBeNull()

    await act(async () => {
      resolveMessages({ messages: [], has_more: false })
      await p
    })
    expect(useSessionStore.getState().loadingSessionId).toBeNull()
    expect(useSessionStore.getState().sessionLoadError).toBeNull()
  })

  it('records a visible error when loading messages fails, and clears it on retry', async () => {
    useSessionStore.setState({
      sessions: [
        { id: 'a', title: 'A', created_at: 1, updated_at: 1, starred: false, tags: [], message_count: 0, archived: false },
        { id: 'b', title: 'B', created_at: 2, updated_at: 2, starred: false, tags: [], message_count: 0, archived: false },
      ],
      openSessionIds: ['a', 'b'],
      currentSessionId: 'a',
    })
    const consoleSpy = vi.spyOn(console, 'error').mockImplementation(() => {})
    mockedApi.get.mockImplementation((url: string) => {
      if (url.includes('/messages')) return Promise.reject(new Error('网络中断'))
      if (url.includes('/state')) return Promise.resolve(EMPTY_STATE)
      if (url.includes('/chat/attempts')) return Promise.resolve({ attempts: [] })
      return Promise.resolve({})
    })

    await act(async () => {
      await useSessionStore.getState().switchSession('b')
    })
    const failed = useSessionStore.getState()
    expect(failed.loadingSessionId).toBeNull()
    expect(failed.sessionLoadError).toEqual({ sessionId: 'b', message: '网络中断' })

    // Retry (force even though currentSessionId === b) succeeds and clears error.
    mockedApi.get.mockImplementation((url: string) => {
      if (url.includes('/messages')) return Promise.resolve({ messages: [], has_more: false })
      if (url.includes('/state')) return Promise.resolve(EMPTY_STATE)
      if (url.includes('/chat/attempts')) return Promise.resolve({ attempts: [] })
      return Promise.resolve({})
    })
    await act(async () => {
      await useSessionStore.getState().switchSession('b', { force: true })
    })
    const recovered = useSessionStore.getState()
    expect(recovered.loadingSessionId).toBeNull()
    expect(recovered.sessionLoadError).toBeNull()
    consoleSpy.mockRestore()
  })

  it('keeps the latest switch state when an older switch resolves later', async () => {
    useSessionStore.setState({
      sessions: [
        { id: 'a', title: 'A', created_at: 1, updated_at: 1, starred: false, tags: [], message_count: 0, archived: false },
        { id: 'b', title: 'B', created_at: 2, updated_at: 2, starred: false, tags: [], message_count: 0, archived: false },
        { id: 'c', title: 'C', created_at: 3, updated_at: 3, starred: false, tags: [], message_count: 0, archived: false },
      ],
      openSessionIds: ['a', 'b', 'c'],
      currentSessionId: 'a',
    })
    let resolveB!: (v: unknown) => void
    mockedApi.get.mockImplementation((url: string) => {
      if (url.includes('/session/b/messages')) {
        return new Promise((r) => { resolveB = r })
      }
      if (url.includes('/messages')) return Promise.resolve({ messages: [], has_more: false })
      if (url.includes('/state')) return Promise.resolve(EMPTY_STATE)
      if (url.includes('/chat/attempts')) return Promise.resolve({ attempts: [] })
      return Promise.resolve({})
    })

    const pB = useSessionStore.getState().switchSession('b')
    const pC = useSessionStore.getState().switchSession('c')
    await act(async () => { await pC })
    expect(useSessionStore.getState().currentSessionId).toBe('c')
    expect(useSessionStore.getState().loadingSessionId).toBeNull()

    await act(async () => {
      resolveB({ messages: [], has_more: false })
      await pB
    })
    expect(useSessionStore.getState().currentSessionId).toBe('c')
    expect(useSessionStore.getState().loadingSessionId).toBeNull()
    expect(useSessionStore.getState().sessionLoadError).toBeNull()
  })

  function stateFor(tag: string) {
    return {
      agents: [{
        id: `agent-${tag}`, session_id: `s-${tag}`, status: 'completed',
        name: `Agent ${tag}`, created_at: 1, updated_at: 2,
      }],
      workflow: {
        name: `wf-${tag}`,
        nodes: [{ id: `n-${tag}` }],
        edges: [],
        progress: null,
      },
      goal: {
        goal_id: `goal-${tag}`, session_id: `s-${tag}`, status: 'active',
        objective: `目标${tag}`, progress_percent: 10, criteria: [], evidence_count: 0,
      },
    }
  }

  it('ignores a late /state response from an older session (panels keep latest session data)', async () => {
    useSessionStore.setState({
      sessions: [
        { id: 'a', title: 'A', created_at: 1, updated_at: 1, starred: false, tags: [], message_count: 0, archived: false },
        { id: 'b', title: 'B', created_at: 2, updated_at: 2, starred: false, tags: [], message_count: 0, archived: false },
      ],
      openSessionIds: ['a', 'b'],
      currentSessionId: null,
    })
    const consoleSpy = vi.spyOn(console, 'error').mockImplementation(() => {})
    let resolveAState!: (v: unknown) => void
    mockedApi.get.mockImplementation((url: string) => {
      if (url.includes('/session/a/state')) return new Promise((r) => { resolveAState = r })
      if (url.includes('/session/b/state')) return Promise.resolve(stateFor('b'))
      if (url.includes('/messages')) return Promise.resolve({ messages: [], has_more: false })
      if (url.includes('/chat/attempts')) return Promise.resolve({ attempts: [] })
      return Promise.resolve({})
    })

    const pA = useSessionStore.getState().switchSession('a')
    const pB = useSessionStore.getState().switchSession('b')
    await act(async () => { await pB })
    expect(useAgentStore.getState().agents.has('agent-b')).toBe(true)
    expect(useGoalStore.getState().currentGoal?.goal_id).toBe('goal-b')
    expect(useWorkflowStore.getState().currentPresetId).toBe('wf-b')

    await act(async () => {
      resolveAState(stateFor('a'))
      await pA
    })
    expect(useSessionStore.getState().currentSessionId).toBe('b')
    expect(useAgentStore.getState().agents.has('agent-a')).toBe(false)
    expect(useAgentStore.getState().agents.has('agent-b')).toBe(true)
    expect(useGoalStore.getState().currentGoal?.goal_id).toBe('goal-b')
    expect(useWorkflowStore.getState().currentPresetId).toBe('wf-b')
    expect(useWorkflowStore.getState().dagNodes.map((n) => n.id)).toEqual(['n-b'])
    consoleSpy.mockRestore()
  })

  it('ignores a late /state failure from an older session (does not clear latest panels)', async () => {
    useSessionStore.setState({
      sessions: [
        { id: 'a', title: 'A', created_at: 1, updated_at: 1, starred: false, tags: [], message_count: 0, archived: false },
        { id: 'b', title: 'B', created_at: 2, updated_at: 2, starred: false, tags: [], message_count: 0, archived: false },
      ],
      openSessionIds: ['a', 'b'],
      currentSessionId: null,
    })
    const consoleSpy = vi.spyOn(console, 'error').mockImplementation(() => {})
    let rejectAState!: (e: unknown) => void
    mockedApi.get.mockImplementation((url: string) => {
      if (url.includes('/session/a/state')) {
        return new Promise((_r, reject) => { rejectAState = reject })
      }
      if (url.includes('/session/b/state')) return Promise.resolve(stateFor('b'))
      if (url.includes('/messages')) return Promise.resolve({ messages: [], has_more: false })
      if (url.includes('/chat/attempts')) return Promise.resolve({ attempts: [] })
      return Promise.resolve({})
    })

    const pA = useSessionStore.getState().switchSession('a')
    const pB = useSessionStore.getState().switchSession('b')
    await act(async () => { await pB })
    expect(useAgentStore.getState().agents.has('agent-b')).toBe(true)

    await act(async () => {
      rejectAState(new Error('state boom'))
      await pA
    })
    // Stale failure must NOT run the fallback clears for session B.
    expect(useAgentStore.getState().agents.has('agent-b')).toBe(true)
    expect(useGoalStore.getState().currentGoal?.goal_id).toBe('goal-b')
    expect(useWorkflowStore.getState().currentPresetId).toBe('wf-b')
    expect(useWorkflowStore.getState().dagNodes.map((n) => n.id)).toEqual(['n-b'])
    consoleSpy.mockRestore()
  })
})

describe('MessageList — 加载态与失败提示可见', () => {
  it('shows a visible loading state while the current session is loading', () => {
    useSessionStore.setState({
      currentSessionId: 's1',
      loadingSessionId: 's1',
      sessionLoadError: null,
    })
    render(<MessageList />)
    expect(screen.getByTestId('session-loading')).toBeTruthy()
    expect(screen.getByText('正在加载会话…')).toBeTruthy()
    // No misleading empty-state / quick-start chips while loading.
    expect(screen.queryByText('开始对话')).toBeNull()
  })

  it('shows a visible error with a working retry button when loading failed', () => {
    const switchSpy = vi.fn().mockResolvedValue(undefined)
    useSessionStore.setState({
      currentSessionId: 's1',
      loadingSessionId: null,
      sessionLoadError: { sessionId: 's1', message: '网络中断' },
      switchSession: switchSpy,
    })
    render(<MessageList />)
    expect(screen.getByTestId('session-load-error')).toBeTruthy()
    expect(screen.getByText('会话加载失败')).toBeTruthy()
    expect(screen.getByText('网络中断')).toBeTruthy()
    fireEvent.click(screen.getByText('重试'))
    expect(switchSpy).toHaveBeenCalledWith('s1', { force: true })
  })

  it('does not leak the main chat loading state into a provider-scoped (study/dag) list', () => {
    useSessionStore.setState({
      currentSessionId: 's1',
      loadingSessionId: 's1',
      sessionLoadError: null,
    })
    render(
      <ChatSessionProvider sessionId="study:abc">
        <MessageList />
      </ChatSessionProvider>,
    )
    expect(screen.queryByTestId('session-loading')).toBeNull()
  })
})

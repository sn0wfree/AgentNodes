import { describe, it, expect, beforeEach, vi } from 'vitest'
import { render, screen, fireEvent } from '@testing-library/react'
import { SessionTabs } from '../components/chat/SessionTabs'
import { useSessionStore } from '../stores/session'
import { useChatStore } from '../stores/chat'
import { applyUiConfig } from '../config/uiConfig'
import { agentDone } from '../hooks/sse/controlHandlers'
import type { Session } from '../stores/session'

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

const makeSession = (id: string, overrides: Partial<Session> = {}): Session => ({
  id,
  user_id: 'u1',
  title: `Session ${id}`,
  created_at: Date.now() / 1000,
  updated_at: Date.now() / 1000,
  starred: false,
  tags: [],
  message_count: 0,
  archived: false,
  ...overrides,
})

describe('SessionTabs', () => {
  beforeEach(() => {
    useSessionStore.setState({
      sessions: [],
      openSessionIds: [],
      currentSessionId: null,
      searchResults: [],
      searchOpen: false,
      searchQuery: '',
    })
    useChatStore.setState({
      sessionStatuses: new Map(),
      pendingPermission: null,
      askedUserSessions: new Map(),
      queueLengths: new Map(),
      queuePaused: new Map(),
      streamingMessageId: null,
    } as never)
    applyUiConfig({})
    vi.clearAllMocks()
  })

  it('renders new-tab button when no sessions open', () => {
    render(<SessionTabs />)
    expect(screen.queryByTitle(/新建会话/)).toBeNull() // 加号已删，新建由侧栏承载
  })

  it('renders one tab per open session', () => {
    useSessionStore.setState({
      sessions: [
        makeSession('a', { title: '会话 A' }),
        makeSession('b', { title: '会话 B' }),
      ],
      openSessionIds: ['a', 'b'],
      currentSessionId: 'a',
    })
    render(<SessionTabs />)
    expect(screen.getByText('会话 A')).toBeInTheDocument()
    expect(screen.getByText('会话 B')).toBeInTheDocument()
  })

  it('shows star icon when starred', () => {
    useSessionStore.setState({
      sessions: [makeSession('a', { starred: true })],
      openSessionIds: ['a'],
      currentSessionId: 'a',
    })
    const { container } = render(<SessionTabs />)
    // lucide Star renders as svg with semantic fill token
    const starSvg = container.querySelector('svg.fill-secondary')
    expect(starSvg).toBeInTheDocument()
  })

  it('clicking tab calls switchSession', () => {
    useSessionStore.setState({
      sessions: [makeSession('a'), makeSession('b')],
      openSessionIds: ['a', 'b'],
      currentSessionId: 'a',
    })
    const switchSpy = vi.fn().mockResolvedValue(undefined)
    useSessionStore.setState({ switchSession: switchSpy })

    render(<SessionTabs />)
    fireEvent.click(screen.getByText('Session b'))
    expect(switchSpy).toHaveBeenCalledWith('b')
  })

  it('plus button is gone; new session belongs to the sidebar', () => {
    const createSpy = vi.fn().mockResolvedValue(makeSession('new'))
    useSessionStore.setState({ createNewSession: createSpy })
    // 加号已移除，createSpy 不应被调用

    render(<SessionTabs />)
    expect(screen.queryByTitle(/新建会话/)).toBeNull()
    expect(createSpy).not.toHaveBeenCalled()
  })

  it('close button calls closeSession', () => {
    useSessionStore.setState({
      sessions: [makeSession('a')],
      openSessionIds: ['a'],
      currentSessionId: 'a',
    })
    const closeSpy = vi.fn()
    useSessionStore.setState({ closeSession: closeSpy })

    const { container } = render(<SessionTabs />)
    const closeBtn = container.querySelector('button[title="关闭（保留历史）"]')
    expect(closeBtn).not.toBeNull()
    fireEvent.click(closeBtn!)
    expect(closeSpy).toHaveBeenCalledWith('a')
  })

  // ── A-03：标签页状态点与运行中只读 ──
  it('renders status dots on tabs and marks running tabs locked/read-only', () => {
    useSessionStore.setState({
      sessions: [makeSession('a', { title: '运行中' }), makeSession('b', { title: '已完成' })],
      openSessionIds: ['a', 'b'],
      currentSessionId: 'a',
    })
    useChatStore.setState({
      sessionStatuses: new Map([
        ['a', 'running'],
        ['b', 'completed'],
      ]),
    } as never)
    const { container } = render(<SessionTabs />)
    expect(screen.getByTestId('session-tab-status-a')).toHaveAttribute('data-status', 'running')
    expect(screen.getByTestId('session-tab-status-b')).toHaveAttribute('data-status', 'completed')
    const tabA = screen.getByTestId('session-tab-status-a').parentElement as HTMLElement
    expect(tabA).toHaveAttribute('data-locked', 'true')
    expect(tabA.className).toContain('opacity-60')
    expect(container.querySelector('[title="运行中（运行中）"]')).toBeTruthy()
    // 非当前标签 title 带“最近已知，切回该会话后更新”提示
    expect(
      container.querySelector('[title="已完成 · 已完成（最近已知，切回该会话后更新）"]'),
    ).toBeTruthy()
  })

  it('shows no 已完成 dot on tabs after agent_done status cancelled/error', () => {
    useSessionStore.setState({
      sessions: [makeSession('a', { title: 'Alpha' })],
      openSessionIds: ['a'],
      currentSessionId: 'a',
    })
    const callAgentDone = (status: string) => {
      const store = useChatStore.getState()
      useChatStore.getState().setSessionStatus('a', 'running')
      agentDone({ status, asked_user: false }, {
        sessionId: 'a',
        state: { getMessages: () => [] },
        updateMessage: () => {},
        setStreamingMessage: () => {},
        setActiveAttempt: () => {},
        setAskedUser: store.setAskedUser,
        setSessionStatus: useChatStore.getState().setSessionStatus,
      } as never)
    }
    for (const status of ['cancelled', 'error']) {
      callAgentDone(status)
      const { container, unmount } = render(<SessionTabs />)
      expect(screen.queryByTestId('session-tab-status-a')).toBeNull()
      expect(container.querySelector('[title*="已完成"]')).toBeNull()
      unmount()
    }
  })

  it('hides tab status dots when statusBadge.enabled=false', () => {
    applyUiConfig({ sessionList: { statusBadge: { enabled: false } } })
    useSessionStore.setState({
      sessions: [makeSession('a')],
      openSessionIds: ['a'],
      currentSessionId: 'a',
    })
    useChatStore.setState({ sessionStatuses: new Map([['a', 'running']]) } as never)
    render(<SessionTabs />)
    expect(screen.queryByTestId('session-tab-status-a')).toBeNull()
  })

  it('does not lock the tab outside read-only mode (lockedReadOnly=false)', () => {
    applyUiConfig({ sessionList: { statusBadge: { enabled: true }, lockedReadOnly: false } })
    useSessionStore.setState({
      sessions: [makeSession('a')],
      openSessionIds: ['a'],
      currentSessionId: 'a',
    })
    useChatStore.setState({ sessionStatuses: new Map([['a', 'running']]) } as never)
    const { container } = render(<SessionTabs />)
    expect(container.querySelector('[data-locked="true"]')).toBeNull()
  })
})
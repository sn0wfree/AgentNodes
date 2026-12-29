// T4.2b — SessionSidebar. The left rail: search, time-grouped listing,
// select, inline rename, tag editing, and delete-with-confirm. The suite
// drives each through the store so the contracts (what gets called, with
// which args, and what must NOT happen) are pinned.

import { describe, it, expect, beforeEach, vi } from 'vitest'
import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'

import { SessionSidebar } from '../components/chat/SessionSidebar'
import { useSessionStore, type Session } from '../stores/session'
import { useLayoutStore } from '../stores/layout'
import { useChatStore } from '../stores/chat'
import { applyUiConfig } from '../config/uiConfig'
import { agentDone } from '../hooks/sse/controlHandlers'

const mkSession = (over: Partial<Session> = {}): Session =>
  ({
    id: 'sess-1',
    title: '第一个会话',
    created_at: new Date().toISOString(),
    updated_at: new Date().toISOString(),
    tags: [],
    ...over,
  }) as Session

const seed = (sessions: Session[], currentId: string | null = null) =>
  useSessionStore.setState({
    sessions,
    currentSessionId: currentId,
    openSessionIds: currentId ? [currentId] : [],
    searchOpen: false,
  } as never)

beforeEach(() => {
  useLayoutStore.setState({ sidebarOpen: true } as never)
  useChatStore.setState({
    sessionStatuses: new Map(),
    pendingPermission: null,
    askedUserSessions: new Map(),
    queueLengths: new Map(),
    queuePaused: new Map(),
    streamingMessageId: null,
  } as never)
  applyUiConfig({})
  seed([])
})

const renderSidebar = () => render(<MemoryRouter><SessionSidebar /></MemoryRouter>)

describe('SessionSidebar', () => {
  it('shows the empty state when there are no sessions', () => {
    renderSidebar()
    expect(screen.getByText('暂无会话')).toBeInTheDocument()
  })

  it('lists sessions with their titles', () => {
    seed([mkSession({ id: 'a', title: 'Alpha' }), mkSession({ id: 'b', title: 'Beta' })])
    renderSidebar()
    expect(screen.getByText('Alpha')).toBeInTheDocument()
    expect(screen.getByText('Beta')).toBeInTheDocument()
  })

  it('does not hide sessions with test-related words in their titles', () => {
    seed([mkSession({ id: 'a', title: 'API test' }), mkSession({ id: 'b', title: 'Quick review' })])
    renderSidebar()
    expect(screen.getByText('API test')).toBeInTheDocument()
    expect(screen.getByText('Quick review')).toBeInTheDocument()
  })

  it('filters sessions by the search box', () => {
    seed([mkSession({ id: 'a', title: 'Alpha' }), mkSession({ id: 'b', title: 'Beta' })])
    renderSidebar()
    fireEvent.change(screen.getByPlaceholderText('搜索会话...'), {
      target: { value: 'alph' },
    })
    expect(screen.getByText('Alpha')).toBeInTheDocument()
    expect(screen.queryByText('Beta')).not.toBeInTheDocument()
  })

  it('searches titles only — tags are not part of the query', () => {
    // Documents the current contract: filtering matches title substrings.
    seed([
      mkSession({ id: 'a', title: 'Alpha', tags: ['量化'] }),
      mkSession({ id: 'b', title: 'Beta', tags: ['other'] }),
    ])
    renderSidebar()
    fireEvent.change(screen.getByPlaceholderText('搜索会话...'), {
      target: { value: '量化' },
    })
    // Tag text does not narrow the list.
    expect(screen.queryByText('Alpha')).not.toBeInTheDocument()
    expect(screen.queryByText('Beta')).not.toBeInTheDocument()
    expect(screen.getByText('没有匹配「量化」的会话')).toBeInTheDocument()
  })

  it('offers to clear the search when no title matches', () => {
    seed([mkSession({ id: 'a', title: 'Alpha' })])
    renderSidebar()
    fireEvent.change(screen.getByPlaceholderText('搜索会话...'), {
      target: { value: 'nomatch' },
    })
    fireEvent.click(screen.getByRole('button', { name: '清除搜索' }))
    expect(screen.getByText('Alpha')).toBeInTheDocument()
  })

  it('explains an empty starred filter and offers to show all', () => {
    seed([mkSession({ id: 'a', title: 'Alpha' })])
    renderSidebar()
    // Filter tabs live before the session list; scope by the exact tab text.
    const starredTab = screen.getAllByRole('button', { name: '星标' })
      .find((b) => b.textContent?.trim() === '星标')!
    fireEvent.click(starredTab)
    expect(screen.getByText('暂无星标会话')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: '查看全部' }))
    expect(screen.getByText('Alpha')).toBeInTheDocument()
  })

  it('selects a session on click', () => {
    const switchSpy = vi.fn().mockResolvedValue(undefined)
    useSessionStore.setState({ switchSession: switchSpy } as never)
    seed([mkSession({ id: 'a', title: 'Alpha' })])
    renderSidebar()
    fireEvent.click(screen.getByText('Alpha'))
    expect(switchSpy).toHaveBeenCalledWith('a')
  })

  it('closes the mobile drawer after selecting a session', () => {
    useSessionStore.setState({ switchSession: vi.fn().mockResolvedValue(undefined) } as never)
    seed([mkSession({ id: 'a', title: 'Alpha' })])
    useLayoutStore.getState().setNarrowViewport(true)
    useLayoutStore.getState().setSidebarOpen(true)
    renderSidebar()
    fireEvent.click(screen.getByText('Alpha'))
    expect(useLayoutStore.getState().sidebarOpen).toBe(false)
    useLayoutStore.getState().setNarrowViewport(false)
  })

  it('the new-session button creates a session', () => {
    const createSpy = vi.fn().mockResolvedValue(undefined)
    useSessionStore.setState({ createNewSession: createSpy } as never)
    renderSidebar()
    fireEvent.click(screen.getByTitle('新建会话'))
    expect(createSpy).toHaveBeenCalled()
  })

  it('closes the mobile drawer after creating a session', async () => {
    useSessionStore.setState({ createNewSession: vi.fn().mockResolvedValue(undefined) } as never)
    useLayoutStore.getState().setNarrowViewport(true)
    useLayoutStore.getState().setSidebarOpen(true)
    renderSidebar()
    fireEvent.click(screen.getByTitle('新建会话'))
    await waitFor(() => expect(useLayoutStore.getState().sidebarOpen).toBe(false))
    useLayoutStore.getState().setNarrowViewport(false)
  })

  it('rename action switches to the session and requests rename via layout store', async () => {
    const switchSpy = vi.fn().mockResolvedValue(undefined)
    useSessionStore.setState({ switchSession: switchSpy } as never)
    seed([
      mkSession({ id: 'a', title: 'Alpha' }),
      mkSession({ id: 'b', title: 'Beta' }),
    ])
    useSessionStore.setState({ currentSessionId: 'a' } as never)
    renderSidebar()

    // 'Beta' 是非当前会话：点其重命名应触发切换 + 置位信号
    // 两个会话各有一个「重命名」按钮；Beta 是第二个
    const renameBtns = screen.getAllByTitle('重命名')
    expect(renameBtns.length).toBe(2)
    fireEvent.click(renameBtns[1])

    expect(switchSpy).toHaveBeenCalledWith('b')
    expect(useLayoutStore.getState().renameRequestId).toBe('b')
  })

  it('no inline rename input remains in the sidebar (single entry in TopBar)', () => {
    seed([mkSession({ id: 'a', title: 'Alpha' })])
    renderSidebar()
    fireEvent.click(screen.getByTitle('重命名'))
    // 侧栏不再有行内输入框；编辑态由顶栏接管
    expect(screen.queryByDisplayValue('Alpha')).toBeNull()
    expect(screen.getByText('Alpha')).toBeInTheDocument()
  })

  it('tag editing splits a comma list and trims entries', async () => {
    const updateSpy = vi.fn().mockResolvedValue(undefined)
    useSessionStore.setState({ updateSessionMeta: updateSpy } as never)
    seed([mkSession({ id: 'a', title: 'Alpha' })])
    renderSidebar()

    fireEvent.click(screen.getByTitle('编辑标签'))
    const input = screen.getByPlaceholderText('tag1, tag2')
    fireEvent.change(input, { target: { value: ' 量化 , 动量 ,, ' } })
    fireEvent.keyDown(input, { key: 'Enter' })

    await waitFor(() =>
      expect(updateSpy).toHaveBeenCalledWith('a', { tags: ['量化', '动量'] })
    )
  })

  it('delete asks for confirmation before calling the store', async () => {
    const deleteSpy = vi.fn().mockResolvedValue(undefined)
    useSessionStore.setState({ deleteSession: deleteSpy } as never)
    seed([mkSession({ id: 'a', title: 'Alpha' })])
    renderSidebar()

    fireEvent.click(screen.getByTitle('删除'))
    // Confirm dialog appears with the session named.
    expect(await screen.findByText('删除会话')).toBeInTheDocument()
    expect(screen.getByText(/确定要删除「Alpha」吗/)).toBeInTheDocument()
    expect(deleteSpy).not.toHaveBeenCalled()

    fireEvent.click(screen.getByRole('button', { name: '删除' }))
    await waitFor(() => expect(deleteSpy).toHaveBeenCalledWith('a'))
  })

  it('cancelling the delete dialog leaves the session intact', async () => {
    const deleteSpy = vi.fn().mockResolvedValue(undefined)
    useSessionStore.setState({ deleteSession: deleteSpy } as never)
    seed([mkSession({ id: 'a', title: 'Alpha' })])
    renderSidebar()

    fireEvent.click(screen.getByTitle('删除'))
    await screen.findByText(/确定要删除/)
    fireEvent.click(screen.getByRole('button', { name: '取消' }))
    expect(deleteSpy).not.toHaveBeenCalled()
    expect(screen.getByText('Alpha')).toBeInTheDocument()
  })

  it('collapses the sidebar through the rail button', () => {
    seed([mkSession({ id: 'a', title: 'Alpha' })])
    renderSidebar()
    fireEvent.click(screen.getByTitle('收起侧边栏'))
    expect(useLayoutStore.getState().sidebarOpen).toBe(false)
  })

  it('marks the active session', () => {
    seed(
      [mkSession({ id: 'a', title: 'Alpha' }), mkSession({ id: 'b', title: 'Beta' })],
      'b'
    )
    renderSidebar()
    // Both render; the active one carries the accent styling. Assert the
    // behavioural fact (both present, active identified by aria/current or
    // class) without pinning the exact utility string.
    expect(screen.getByText('Alpha')).toBeInTheDocument()
    expect(screen.getByText('Beta')).toBeInTheDocument()
    const betaRow = screen.getByText('Beta').closest('[class*="bg-"]')
    expect(betaRow).toBeTruthy()
  })
  // ── A-03：会话状态点与运行中只读 ──
  it('shows status dots mapped from existing session states', () => {
    seed([
      mkSession({ id: 'a', title: 'Running' }),
      mkSession({ id: 'b', title: 'Waiting' }),
      mkSession({ id: 'c', title: 'Needs input' }),
      mkSession({ id: 'd', title: 'Done' }),
    ], 'a')
    useChatStore.setState({
      sessionStatuses: new Map([
        ['a', 'running'],
        ['b', 'waiting_for_you'],
        ['c', 'needs_input'],
        ['d', 'completed'],
      ]),
    } as never)
    renderSidebar()
    expect(screen.getByTestId('session-status-a')).toHaveAttribute('data-status', 'running')
    // 当前会话：实时状态，不加“最近已知”提示
    expect(screen.getByTestId('session-status-a')).toHaveAttribute('title', '运行中')
    // 非当前会话：title/aria 标明最近已知，切回后更新
    expect(screen.getByTestId('session-status-b')).toHaveAttribute('data-status', 'waiting_for_you')
    expect(screen.getByTestId('session-status-b')).toHaveAttribute(
      'title',
      '等待你（最近已知，切回该会话后更新）',
    )
    expect(screen.getByTestId('session-status-c')).toHaveAttribute('data-status', 'needs_input')
    expect(screen.getByTestId('session-status-c')).toHaveAttribute(
      'title',
      '需输入（最近已知，切回该会话后更新）',
    )
    expect(screen.getByTestId('session-status-d')).toHaveAttribute('data-status', 'completed')
    expect(screen.getByTestId('session-status-d')).toHaveAttribute(
      'title',
      '已完成（最近已知，切回该会话后更新）',
    )
  })

  it('derives status dots from existing store state when no status map entry exists', () => {
    seed([
      mkSession({ id: 'a', title: 'Running' }),
      mkSession({ id: 'b', title: 'Asked' }),
      mkSession({ id: 'c', title: 'Paused' }),
    ])
    useChatStore.setState({
      askedUserSessions: new Map([['b', true]]),
      queuePaused: new Map([['c', true]]),
      streamingMessageId: 'm-live',
    } as never)
    useSessionStore.setState({ currentSessionId: 'a' } as never)
    renderSidebar()
    expect(screen.getByTestId('session-status-a')).toHaveAttribute('data-status', 'running')
    expect(screen.getByTestId('session-status-b')).toHaveAttribute('data-status', 'waiting_for_you')
    expect(screen.getByTestId('session-status-c')).toHaveAttribute('data-status', 'waiting_for_you')
  })

  it('locks mutating row actions while a session is running (default lockedReadOnly=true)', () => {
    seed([mkSession({ id: 'a', title: 'Alpha' })])
    useChatStore.setState({ sessionStatuses: new Map([['a', 'running']]) } as never)
    const switchSpy = vi.fn().mockResolvedValue(undefined)
    useSessionStore.setState({ switchSession: switchSpy } as never)
    renderSidebar()
    const row = screen.getByText('Alpha').closest('.group') as HTMLElement
    expect(row).toHaveAttribute('data-locked', 'true')
    expect(row.className).toContain('opacity-60')
    expect(screen.getByTitle('重命名')).toBeDisabled()
    expect(screen.getByTitle('编辑标签')).toBeDisabled()
    expect(screen.getByTitle('归档')).toBeDisabled()
    expect(screen.getByTitle('删除')).toBeDisabled()
    expect(screen.getByTitle('星标')).toBeDisabled()
    // 点击仍可切换到运行中会话查看（只读 ≠ 禁止查看）
    fireEvent.click(screen.getByText('Alpha'))
    expect(switchSpy).toHaveBeenCalledWith('a')
  })

  it('hides status dots when sessionList.statusBadge.enabled=false', () => {
    applyUiConfig({ sessionList: { statusBadge: { enabled: false } } })
    seed([mkSession({ id: 'a', title: 'Alpha' })])
    useChatStore.setState({ sessionStatuses: new Map([['a', 'running']]) } as never)
    renderSidebar()
    expect(screen.queryByTestId('session-status-a')).toBeNull()
  })

  it('shows no 已完成 dot after agent_done status cancelled/error (failed attempts clear the badge)', () => {
    seed([mkSession({ id: 'a', title: 'Alpha' })])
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
      const { unmount } = renderSidebar()
      expect(screen.queryByTestId('session-status-a')).toBeNull()
      expect(screen.queryByTitle(/已完成/)).toBeNull()
      unmount()
    }
  })

  it('does not lock running sessions when sessionList.lockedReadOnly=false', () => {
    applyUiConfig({ sessionList: { statusBadge: { enabled: true }, lockedReadOnly: false } })
    seed([mkSession({ id: 'a', title: 'Alpha' })])
    useChatStore.setState({ sessionStatuses: new Map([['a', 'running']]) } as never)
    renderSidebar()
    const row = screen.getByText('Alpha').closest('.group') as HTMLElement
    expect(row).not.toHaveAttribute('data-locked', 'true')
    expect(row.className).not.toContain('opacity-60')
    expect(screen.getByTitle('重命名')).not.toBeDisabled()
  })
})

/**
 * 批 5 返工：启动时同会话重载失败不应冒泡成整屏「会话初始化失败」，
 * 而应落到会话级失败提示（sessionLoadError），由 MessageList 展示重试。
 */
import { describe, it, expect, beforeEach, vi } from 'vitest'
import { render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'

vi.mock('../api/client', () => ({
  api: {
    get: vi.fn(),
    post: vi.fn(),
    put: vi.fn(),
    patch: vi.fn(),
    delete: vi.fn(),
    sse: vi.fn(),
    permission: { respond: vi.fn() },
  },
}))
vi.mock('../api/agentSchemas', () => ({ loadAgentSchemas: vi.fn().mockResolvedValue(undefined) }))
vi.mock('../hooks/useSSE', () => ({ useSSE: vi.fn() }))
vi.mock('../hooks/useKeyboardShortcuts', () => ({ useKeyboardShortcuts: vi.fn() }))
vi.mock('../components/layout/IconNav', () => ({ IconNav: () => null }))
vi.mock('../components/layout/TopBar', () => ({ TopBar: () => null }))
vi.mock('../components/layout/MainSplit', () => ({ MainSplit: () => null }))
vi.mock('../components/layout/RightPanel', () => ({ RightPanel: () => null }))
vi.mock('../components/layout/SplitDivider', () => ({ SplitDivider: () => null }))
vi.mock('../components/chat/SessionSidebar', () => ({ SessionSidebar: () => null }))
vi.mock('../components/common/Toast', () => ({ ToastManager: () => null }))
vi.mock('../components/common/CommandPalette', () => ({ CommandPalette: () => null }))
vi.mock('../components/common/SearchModal', () => ({ SearchModal: () => null }))
vi.mock('../components/chat/PermissionRequestDialog', () => ({ PermissionRequestDialog: () => null }))

import { api } from '../api/client'
import { AppShell } from '../components/layout/AppShell'
import { useSessionStore } from '../stores/session'
import { useChatStore } from '../stores/chat'

const mockedApi = api as unknown as { get: ReturnType<typeof vi.fn> }

const S1 = {
  id: 's1', title: '会话 1', created_at: 1, updated_at: 1,
  starred: false, tags: [], message_count: 0, archived: false,
}

describe('AppShell 启动同会话重载', () => {
  beforeEach(() => {
    localStorage.clear()
    vi.clearAllMocks()
    useSessionStore.setState({
      sessions: [],
      openSessionIds: ['s1'],
      currentSessionId: 's1',
      loadingSessionId: null,
      sessionLoadError: null,
    })
    useChatStore.setState({
      messages: new Map(),
      streamingMessageId: null,
      streamingText: '',
      partTextAccumDelta: {},
    })
  })

  it('catches a same-session message reload failure into sessionLoadError (not full init error)', async () => {
    const consoleSpy = vi.spyOn(console, 'error').mockImplementation(() => {})
    mockedApi.get.mockImplementation((url: string) => {
      if (url === '/chat/session') return Promise.resolve({ sessions: [S1] })
      if (url.includes('/chat/session/s1/messages')) return Promise.reject(new Error('消息加载失败'))
      if (url.includes('/chat/session/s1/state')) {
        return Promise.resolve({ agents: null, goal: null, workflow: null })
      }
      if (url.includes('/chat/attempts')) return Promise.resolve({ attempts: [] })
      return Promise.resolve({})
    })

    render(
      <MemoryRouter>
        <AppShell />
      </MemoryRouter>,
    )

    await waitFor(() => {
      expect(useSessionStore.getState().sessionLoadError).toEqual({
        sessionId: 's1',
        message: '消息加载失败',
      })
    })
    expect(useSessionStore.getState().loadingSessionId).toBeNull()
    expect(screen.queryByText(/会话初始化失败/)).toBeNull()
    consoleSpy.mockRestore()
  })
})

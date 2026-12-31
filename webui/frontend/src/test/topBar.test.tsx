// TopBar 重命名信号消费（入口合并：侧栏 hover → 顶栏编辑）
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { TopBar } from '../components/layout/TopBar'
import { useSessionStore } from '../stores/session'
import { useLayoutStore } from '../stores/layout'
import { useRightPanelStore } from '../stores/rightPanel'

const { themeMock } = vi.hoisted(() => ({
  themeMock: {
    theme: 'dark' as 'dark' | 'light',
    themeSetting: 'dark' as 'dark' | 'light' | 'system',
    setTheme: vi.fn(),
    toggleTheme: vi.fn(),
  },
}))

vi.mock('../stores/theme', () => ({
  useThemeStore: (sel: any) => sel({
    theme: themeMock.theme,
    themeSetting: themeMock.themeSetting,
    setTheme: themeMock.setTheme,
    toggleTheme: themeMock.toggleTheme,
  }),
}))
vi.mock('../stores/thinkingPref', () => ({
  useThinkingPrefStore: (sel: any) => sel({ collapsed: true, setCollapsed: vi.fn() }),
}))
vi.mock('../stores/model', () => ({
  useModelStore: (sel: any) => sel({
    providers: [], sessionModels: {}, setSessionModel: vi.fn(),
    clearSessionModel: vi.fn(), loadProviders: vi.fn().mockResolvedValue(undefined),
  }),
}))
vi.mock('../stores/system', () => ({
  useSystemStore: (sel: any) => sel({ modelInfo: { model: 'test', context_tokens: 1000 } }),
}))
vi.mock('../components/common/SSEStatus', () => ({ SSEStatus: () => null }))

describe('TopBar rename signal', () => {
  beforeEach(() => {
    localStorage.clear()
    useRightPanelStore.setState({ isOpen: true, maximized: false, bySession: {} })
    themeMock.theme = 'dark'
    themeMock.themeSetting = 'dark'
    themeMock.setTheme.mockClear()
    useSessionStore.setState({
      sessions: [{ id: 's1', title: 'Alpha', created_at: 1, updated_at: 1,
                   starred: false, tags: [], message_count: 0, archived: false }],
      currentSessionId: 's1',
      updateSessionMeta: vi.fn().mockResolvedValue(undefined),
      setSearchOpen: vi.fn(),
    } as never)
    useLayoutStore.setState({
      renameRequestId: null, density: 'comfortable',
      setDensity: vi.fn(),
    } as never)
  })

  it('enters edit mode when the rename signal matches the current session', async () => {
    render(<MemoryRouter><TopBar /></MemoryRouter>)

    fireEvent.click(screen.getByTitle('重命名'))
    expect(screen.getByDisplayValue('Alpha')).toBeTruthy()

    fireEvent.change(screen.getByDisplayValue('Alpha'), { target: { value: 'Renamed' } })
    fireEvent.keyDown(screen.getByDisplayValue('Renamed'), { key: 'Enter' })

    await waitFor(() =>
      expect(useSessionStore.getState().updateSessionMeta).toHaveBeenCalledWith('s1', { title: 'Renamed' })
    )
  })

  it('consumes the signal from the sidebar and clears it', async () => {
    render(<MemoryRouter><TopBar /></MemoryRouter>)
    useLayoutStore.getState().requestRename('s1')

    await waitFor(() => expect(screen.getByDisplayValue('Alpha')).toBeTruthy())
    expect(useLayoutStore.getState().renameRequestId).toBeNull()
  })

  it('ignores a signal for a different session', () => {
    render(<MemoryRouter><TopBar /></MemoryRouter>)
    useLayoutStore.getState().requestRename('other')
    expect(screen.queryByDisplayValue('Alpha')).toBeNull()
  })

  it('renders three theme states with aria-pressed/selected class and passes the chosen value to setTheme', () => {
    const { unmount } = render(<MemoryRouter><TopBar /></MemoryRouter>)
    const darkBtn = screen.getByTitle('暗色')
    const lightBtn = screen.getByTitle('亮色')
    const systemBtn = screen.getByTitle('跟随系统')

    expect(darkBtn).toHaveAttribute('aria-pressed', 'true')
    expect(darkBtn.className).toContain('bg-accent-solid')
    expect(darkBtn.className).toContain('text-accent-foreground')
    expect(lightBtn).toHaveAttribute('aria-pressed', 'false')
    expect(lightBtn.className).not.toContain('bg-accent-solid')
    expect(systemBtn).toHaveAttribute('aria-pressed', 'false')

    fireEvent.click(lightBtn)
    expect(themeMock.setTheme).toHaveBeenCalledWith('light')
    fireEvent.click(systemBtn)
    expect(themeMock.setTheme).toHaveBeenCalledWith('system')
    unmount()

    themeMock.themeSetting = 'system'
    render(<MemoryRouter><TopBar /></MemoryRouter>)
    const systemSelected = screen.getByTitle('跟随系统')
    expect(systemSelected).toHaveAttribute('aria-pressed', 'true')
    expect(systemSelected.className).toContain('bg-accent-solid')
    expect(screen.getByTitle('暗色')).toHaveAttribute('aria-pressed', 'false')
  })

  it('renders the right-panel toggle bound to rightPanel store', () => {
    render(<MemoryRouter><TopBar /></MemoryRouter>)
    fireEvent.click(screen.getByTitle('隐藏右侧面板'))
    expect(useRightPanelStore.getState().isOpen).toBe(false)
    expect(screen.getByTitle('显示右侧面板')).toBeInTheDocument()
    fireEvent.click(screen.getByTitle('显示右侧面板'))
    expect(useRightPanelStore.getState().isOpen).toBe(true)
  })
})

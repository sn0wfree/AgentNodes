import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest'
import { useLayoutStore } from '../stores/layout'
import { applyUiConfig } from '../config/uiConfig'

const rawState = () => useLayoutStore.getState() as unknown as Record<string, unknown>

describe('useLayoutStore', () => {
  beforeEach(() => {
    localStorage.clear()
    useLayoutStore.setState({
      navWidth: 64,
      sidebarOpen: true,
      narrowViewport: false,
      desktopSidebarOpen: true,
      workMode: 'monitor',
      density: 'comfortable',
      fontSize: 'medium',
      settingsOpen: false,
      chatLayout: 'bubble',
    })
  })

  it('keeps desktop sidebar choice when opening and closing mobile drawers', () => {
    useLayoutStore.getState().setSidebarOpen(true)
    expect(localStorage.getItem('sr-sidebar-open')).toBe('true')

    localStorage.removeItem('sr-sidebar-open')
    useLayoutStore.getState().setNarrowViewport(true)
    expect(useLayoutStore.getState().sidebarOpen).toBe(false)

    useLayoutStore.getState().toggleSidebar()
    expect(useLayoutStore.getState().sidebarOpen).toBe(true)
    expect(localStorage.getItem('sr-sidebar-open')).toBeNull()

    useLayoutStore.getState().setNarrowViewport(false)
    expect(useLayoutStore.getState().sidebarOpen).toBe(true)
  })

  it('ignores legacy right-panel localStorage keys without clearing them', async () => {
    localStorage.setItem('sr-right-visible', 'false')
    localStorage.setItem('sr-right-ratio', '0.5')
    vi.resetModules()
    const { useLayoutStore: fresh } = await import('../stores/layout')
    const state = fresh.getState() as unknown as Record<string, unknown>
    expect(state.rightPanelVisible).toBeUndefined()
    expect(state.rightRatio).toBeUndefined()
    expect(localStorage.getItem('sr-right-visible')).toBe('false')
    expect(localStorage.getItem('sr-right-ratio')).toBe('0.5')
  })

  it('switches work mode', () => {
    useLayoutStore.getState().setWorkMode('chat')
    expect(useLayoutStore.getState().workMode).toBe('chat')
  })

  it('setWorkMode does not touch legacy right-panel keys or state', () => {
    expect('rightPanelVisible' in rawState()).toBe(false)
    expect('rightRatio' in rawState()).toBe(false)

    useLayoutStore.getState().setWorkMode('monitor')
    expect(useLayoutStore.getState().workMode).toBe('monitor')
    expect('rightPanelVisible' in rawState()).toBe(false)
    expect('rightRatio' in rawState()).toBe(false)
    expect(localStorage.getItem('sr-right-visible')).toBeNull()
    expect(localStorage.getItem('sr-right-ratio')).toBeNull()
  })

  it('defaults chatLayout to bubble', () => {
    expect(useLayoutStore.getState().chatLayout).toBe('bubble')
  })

  it('switches chatLayout to flat and persists to localStorage', () => {
    useLayoutStore.getState().setChatLayout('flat')
    expect(useLayoutStore.getState().chatLayout).toBe('flat')
    expect(localStorage.getItem('sr-chat-layout')).toBe('flat')
  })

  it('switches chatLayout back to bubble and updates localStorage', () => {
    useLayoutStore.getState().setChatLayout('flat')
    useLayoutStore.getState().setChatLayout('bubble')
    expect(useLayoutStore.getState().chatLayout).toBe('bubble')
    expect(localStorage.getItem('sr-chat-layout')).toBe('bubble')
  })

  it('defaults density to comfortable', () => {
    expect(useLayoutStore.getState().density).toBe('comfortable')
  })

  it('setDensity persists density and writes data-density', () => {
    useLayoutStore.getState().setDensity('compact')
    expect(useLayoutStore.getState().density).toBe('compact')
    expect(localStorage.getItem('sr-density')).toBe('compact')
    expect(document.documentElement.dataset.density).toBe('compact')
    useLayoutStore.getState().setDensity('spacious')
    expect(document.documentElement.dataset.density).toBe('spacious')
  })

  it('setDensity("spacious") persists the spacious density', () => {
    useLayoutStore.getState().setDensity('spacious')
    expect(useLayoutStore.getState().density).toBe('spacious')
    expect(localStorage.getItem('sr-density')).toBe('spacious')
  })

  it('defaults fontSize to medium and setFontSize persists + writes data-font-size', () => {
    expect(useLayoutStore.getState().fontSize).toBe('medium')
    useLayoutStore.getState().setFontSize('small')
    expect(useLayoutStore.getState().fontSize).toBe('small')
    expect(localStorage.getItem('sr-font-size')).toBe('small')
    expect(document.documentElement.dataset.fontSize).toBe('small')
    useLayoutStore.getState().setFontSize('large')
    expect(document.documentElement.dataset.fontSize).toBe('large')
  })
})

describe('useLayoutStore — ui-config defaults (批 5)', () => {
  beforeEach(() => {
    localStorage.clear()
  })

  afterEach(() => {
    applyUiConfig({})
  })

  it('applies chat layout / appearance defaults from ui-config when no explicit choice', () => {
    applyUiConfig({
      chat: { layout: 'flat' },
      appearance: { density: 'compact', fontSize: 'large' },
    })
    const s = useLayoutStore.getState()
    expect(s.chatLayout).toBe('flat')
    expect(s.density).toBe('compact')
    expect(s.fontSize).toBe('large')
    expect('rightRatio' in rawState()).toBe(false)
    expect(document.documentElement.dataset.density).toBe('compact')
    expect(document.documentElement.dataset.fontSize).toBe('large')
    // 配置默认值不写 localStorage（用户未显式选择）
    expect(localStorage.getItem('sr-chat-layout')).toBeNull()
    expect(localStorage.getItem('sr-density')).toBeNull()
    expect(localStorage.getItem('sr-font-size')).toBeNull()
  })

  it('keeps explicit persisted choices over ui-config defaults', () => {
    useLayoutStore.getState().setChatLayout('bubble')
    useLayoutStore.getState().setDensity('comfortable')
    useLayoutStore.getState().setFontSize('medium')
    applyUiConfig({
      chat: { layout: 'flat' },
      appearance: { density: 'spacious', fontSize: 'small' },
    })
    const s = useLayoutStore.getState()
    expect(s.chatLayout).toBe('bubble')
    expect(s.density).toBe('comfortable')
    expect(s.fontSize).toBe('medium')
  })

  it('removing the config falls back to DEFAULT_UI_CONFIG values', () => {
    applyUiConfig({ chat: { layout: 'flat' }, appearance: { density: 'spacious', fontSize: 'small' } })
    applyUiConfig({})
    const s = useLayoutStore.getState()
    expect(s.chatLayout).toBe('bubble')
    expect(s.density).toBe('comfortable')
    expect(s.fontSize).toBe('medium')
  })
})

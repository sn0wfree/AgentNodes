import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { applyUiConfig } from '../config/uiConfig'
import { useLayoutStore } from '../stores/layout'
import {
  RIGHT_PANEL_OPEN_KEY,
  RIGHT_PANEL_WIDTH_KEY,
  clampRightPanelWidth,
  leftColumnWidth,
  maxRightPanelWidth,
  useRightPanelStore,
} from '../stores/rightPanel'

const resetStore = () => {
  useRightPanelStore.setState({ isOpen: true, widthPx: 640, maximized: false, bySession: {} })
}

beforeEach(() => {
  localStorage.clear()
  applyUiConfig({})
  resetStore()
  useLayoutStore.setState({ navWidth: 64, sidebarOpen: true, narrowViewport: false, desktopSidebarOpen: true })
})

afterEach(() => {
  vi.unstubAllGlobals()
  applyUiConfig({})
  localStorage.clear()
})

describe('useRightPanelStore', () => {
  it('默认开关与宽度来自 ui-config（无显式 localStorage 时联动）', () => {
    applyUiConfig({ rightPanel: { openByDefault: false, width: { default: 520 } } })
    expect(useRightPanelStore.getState().isOpen).toBe(false)
    expect(useRightPanelStore.getState().widthPx).toBe(520)
  })

  it('localStorage 显式值优先于 ui-config 默认值', async () => {
    localStorage.setItem(RIGHT_PANEL_OPEN_KEY, 'false')
    localStorage.setItem(RIGHT_PANEL_WIDTH_KEY, '520')
    vi.resetModules()
    const cfg = await import('../config/uiConfig')
    cfg.applyUiConfig({ rightPanel: { openByDefault: true, width: { default: 640 } } })
    const fresh = await import('../stores/rightPanel')
    expect(fresh.useRightPanelStore.getState().isOpen).toBe(false)
    expect(fresh.useRightPanelStore.getState().widthPx).toBe(520)
  })

  it('toggle / setOpen 持久化 sr-rp-open', () => {
    const st = useRightPanelStore.getState()
    st.toggle()
    expect(useRightPanelStore.getState().isOpen).toBe(false)
    expect(localStorage.getItem(RIGHT_PANEL_OPEN_KEY)).toBe('false')
    useRightPanelStore.getState().setOpen(true)
    expect(useRightPanelStore.getState().isOpen).toBe(true)
    expect(localStorage.getItem(RIGHT_PANEL_OPEN_KEY)).toBe('true')
  })

  it('setWidth 夹取到 [width.min, 视口−左栏−reservedMain] 并持久化', () => {
    vi.stubGlobal('innerWidth', 1400)
    useLayoutStore.setState({ navWidth: 64, sidebarOpen: true })
    expect(leftColumnWidth(64, true)).toBe(320)
    expect(maxRightPanelWidth(1400, 320)).toBe(620)
    expect(clampRightPanelWidth(900, 1400, 320)).toBe(620)
    expect(clampRightPanelWidth(100, 1400, 320)).toBe(440)

    useRightPanelStore.getState().setWidth(900)
    expect(useRightPanelStore.getState().widthPx).toBe(620)
    expect(localStorage.getItem(RIGHT_PANEL_WIDTH_KEY)).toBe('620')

    useRightPanelStore.getState().setWidth(100)
    expect(useRightPanelStore.getState().widthPx).toBe(440)
    expect(localStorage.getItem(RIGHT_PANEL_WIDTH_KEY)).toBe('440')

    useLayoutStore.setState({ sidebarOpen: false })
    useRightPanelStore.getState().setWidth(900)
    expect(maxRightPanelWidth(1400, 64)).toBe(876)
    expect(useRightPanelStore.getState().widthPx).toBe(876)
  })

  it('按会话保存/恢复 openTabs 与 activeTab', () => {
    const st = useRightPanelStore.getState()
    st.setActiveTab('s1', 'changes')
    expect(useRightPanelStore.getState().bySession.s1).toEqual({
      openTabs: ['overview', 'changes'],
      activeTab: 'changes',
    })
    useRightPanelStore.getState().closeTab('s1', 'overview')
    expect(useRightPanelStore.getState().bySession.s1).toEqual({
      openTabs: ['changes'],
      activeTab: 'changes',
    })
    useRightPanelStore.getState().setActiveTab('s2', 'overview')
    expect(useRightPanelStore.getState().bySession.s2?.activeTab).toBe('overview')
    expect(useRightPanelStore.getState().bySession.s1?.activeTab).toBe('changes')
  })

  it('关闭最后一个页签会收起右栏并清空会话页签', () => {
    useRightPanelStore.setState({
      isOpen: true,
      bySession: { s1: { openTabs: ['changes'], activeTab: 'changes' } },
    })
    useRightPanelStore.getState().closeTab('s1', 'changes')
    const s = useRightPanelStore.getState()
    expect(s.isOpen).toBe(false)
    expect(s.bySession.s1).toEqual({ openTabs: [], activeTab: null })
    expect(localStorage.getItem(RIGHT_PANEL_OPEN_KEY)).toBe('false')
  })

  it('openTab 重新展开面板并切到目标页签；被配置禁用的页签不可打开', () => {
    useRightPanelStore.setState({ isOpen: false, bySession: {} })
    useRightPanelStore.getState().openTab('s1', 'changes')
    expect(useRightPanelStore.getState().isOpen).toBe(true)
    expect(useRightPanelStore.getState().bySession.s1).toEqual({
      openTabs: ['overview', 'changes'],
      activeTab: 'changes',
    })
    expect(localStorage.getItem(RIGHT_PANEL_OPEN_KEY)).toBe('true')

    applyUiConfig({ rightPanel: { tabs: { overview: { enabled: false } } } })
    useRightPanelStore.setState({ isOpen: false, bySession: {} })
    useRightPanelStore.getState().openTab('s1', 'overview')
    expect(useRightPanelStore.getState().isOpen).toBe(false)
    expect(useRightPanelStore.getState().bySession.s1).toBeUndefined()
  })

  it('maximized 可设置与切换', () => {
    expect(useRightPanelStore.getState().maximized).toBe(false)
    useRightPanelStore.getState().toggleMaximized()
    expect(useRightPanelStore.getState().maximized).toBe(true)
    useRightPanelStore.getState().setMaximized(false)
    expect(useRightPanelStore.getState().maximized).toBe(false)
  })
})

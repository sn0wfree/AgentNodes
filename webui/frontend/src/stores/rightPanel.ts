import { create } from 'zustand'
import { getUiConfig, subscribeUiConfig, type UiConfig } from '../config/uiConfig'
import { useLayoutStore } from './layout'

export type RightTabId = 'overview' | 'changes'

/** 固定页签顺序（§4.2：不引入数组排序配置；按配置以独立布尔过滤）。 */
export const RIGHT_TAB_IDS: readonly RightTabId[] = ['overview', 'changes']

export interface RightPanelSessionState {
  openTabs: RightTabId[]
  activeTab: RightTabId | null
}

export const RIGHT_PANEL_OPEN_KEY = 'sr-rp-open'
export const RIGHT_PANEL_WIDTH_KEY = 'sr-rp-width'
const SIDEBAR_WIDTH = 256

export function isRightTabEnabled(tabId: RightTabId, config: UiConfig = getUiConfig()): boolean {
  return tabId === 'changes'
    ? config.rightPanel.tabs.changes.enabled
    : config.rightPanel.tabs.overview.enabled
}

export function defaultSessionState(config: UiConfig = getUiConfig()): RightPanelSessionState {
  const openTabs = RIGHT_TAB_IDS.filter((id) => isRightTabEnabled(id, config))
  return { openTabs, activeTab: openTabs[0] ?? null }
}

function sessionStateFor(
  bySession: Record<string, RightPanelSessionState>,
  sessionId: string,
  config: UiConfig,
): RightPanelSessionState {
  return bySession[sessionId] ?? defaultSessionState(config)
}

function readStoredOpen(): boolean | null {
  if (typeof window === 'undefined') return null
  try {
    const raw = localStorage.getItem(RIGHT_PANEL_OPEN_KEY)
    if (raw === 'true') return true
    if (raw === 'false') return false
    return null
  } catch {
    return null
  }
}

function readStoredWidth(): number | null {
  if (typeof window === 'undefined') return null
  try {
    const raw = localStorage.getItem(RIGHT_PANEL_WIDTH_KEY)
    if (raw === null) return null
    const n = Number(raw)
    return Number.isFinite(n) && n > 0 ? n : null
  } catch {
    return null
  }
}

function persistOpen(open: boolean) {
  if (typeof window === 'undefined') return
  try {
    localStorage.setItem(RIGHT_PANEL_OPEN_KEY, String(open))
  } catch {
    // localStorage 不可用时仅内存态生效
  }
}

function persistWidth(widthPx: number) {
  if (typeof window === 'undefined') return
  try {
    localStorage.setItem(RIGHT_PANEL_WIDTH_KEY, String(widthPx))
  } catch {
    // localStorage 不可用时仅内存态生效
  }
}

/** 左栏占用 = 导航栏 + 桌面侧栏（侧栏 w-64）。 */
export function leftColumnWidth(navWidth: number, sidebarOpen: boolean): number {
  return navWidth + (sidebarOpen ? SIDEBAR_WIDTH : 0)
}

export function maxRightPanelWidth(viewportWidth: number, leftOccupied: number): number {
  const { min, reservedMain } = getUiConfig().rightPanel.width
  return Math.max(min, viewportWidth - leftOccupied - reservedMain)
}

export function clampRightPanelWidth(
  widthPx: number,
  viewportWidth: number,
  leftOccupied: number,
): number {
  const { min, default: defaultWidth } = getUiConfig().rightPanel.width
  const max = maxRightPanelWidth(viewportWidth, leftOccupied)
  const safe = Number.isFinite(widthPx) ? widthPx : defaultWidth
  return Math.max(min, Math.min(max, Math.round(safe)))
}

function viewportWidthNow(): number {
  if (typeof window === 'undefined') return 1280
  const w = window.innerWidth
  return Number.isFinite(w) && w > 0 ? w : 1280
}

function leftOccupiedNow(): number {
  if (typeof window === 'undefined') return 0
  const layout = useLayoutStore.getState()
  return leftColumnWidth(layout.navWidth, layout.sidebarOpen)
}

interface RightPanelState {
  isOpen: boolean
  widthPx: number
  maximized: boolean
  bySession: Record<string, RightPanelSessionState>
  toggle: () => void
  setOpen: (open: boolean) => void
  setWidth: (widthPx: number) => void
  setMaximized: (maximized: boolean) => void
  toggleMaximized: () => void
  openTab: (sessionId: string, tabId: RightTabId) => void
  closeTab: (sessionId: string, tabId: RightTabId) => void
  setActiveTab: (sessionId: string, tabId: RightTabId) => void
}

const initialConfig = getUiConfig()
const initialOpen = readStoredOpen() ?? initialConfig.rightPanel.openByDefault
const initialWidth = readStoredWidth() ?? initialConfig.rightPanel.width.default

export const useRightPanelStore = create<RightPanelState>()((set, get) => ({
  isOpen: initialOpen,
  widthPx: initialWidth,
  maximized: false,
  bySession: {},
  toggle: () => {
    const next = !get().isOpen
    persistOpen(next)
    set({ isOpen: next })
  },
  setOpen: (open) => {
    persistOpen(open)
    set({ isOpen: open })
  },
  setWidth: (widthPx) => {
    const clamped = clampRightPanelWidth(widthPx, viewportWidthNow(), leftOccupiedNow())
    persistWidth(clamped)
    set({ widthPx: clamped })
  },
  setMaximized: (maximized) => set({ maximized }),
  toggleMaximized: () => set((s) => ({ maximized: !s.maximized })),
  openTab: (sessionId, tabId) => {
    const config = getUiConfig()
    if (!isRightTabEnabled(tabId, config)) return
    const cur = sessionStateFor(get().bySession, sessionId, config)
    const openTabs = cur.openTabs.includes(tabId) ? cur.openTabs : [...cur.openTabs, tabId]
    persistOpen(true)
    set((s) => ({
      isOpen: true,
      bySession: { ...s.bySession, [sessionId]: { openTabs, activeTab: tabId } },
    }))
  },
  closeTab: (sessionId, tabId) => {
    const config = getUiConfig()
    const cur = sessionStateFor(get().bySession, sessionId, config)
    const openTabs = cur.openTabs.filter((id) => id !== tabId)
    if (openTabs.length === 0) {
      persistOpen(false)
      set((s) => ({
        isOpen: false,
        bySession: { ...s.bySession, [sessionId]: { openTabs: [], activeTab: null } },
      }))
      return
    }
    const candidate = cur.activeTab === tabId || !cur.activeTab ? openTabs[0] : cur.activeTab
    const activeTab = candidate && openTabs.includes(candidate) ? candidate : openTabs[0]
    set((s) => ({
      bySession: { ...s.bySession, [sessionId]: { openTabs, activeTab } },
    }))
  },
  setActiveTab: (sessionId, tabId) => {
    const config = getUiConfig()
    if (!isRightTabEnabled(tabId, config)) return
    const cur = sessionStateFor(get().bySession, sessionId, config)
    if (!cur.openTabs.includes(tabId)) return
    set((s) => ({
      bySession: { ...s.bySession, [sessionId]: { ...cur, activeTab: tabId } },
    }))
  },
}))

// ui-config 加载/刷新后：无用户显式 localStorage 选择时跟随配置默认值（不写回 storage）。
subscribeUiConfig((config) => {
  const patch: Partial<RightPanelState> = {}
  if (readStoredOpen() === null) patch.isOpen = config.rightPanel.openByDefault
  if (readStoredWidth() === null) patch.widthPx = config.rightPanel.width.default
  if (Object.keys(patch).length > 0) useRightPanelStore.setState(patch)
})

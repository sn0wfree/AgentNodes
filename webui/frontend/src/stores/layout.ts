import { create } from 'zustand'
import { getUiConfig, subscribeUiConfig } from '../config/uiConfig'

export type WorkMode = 'chat' | 'monitor' | 'focus'
export type ChatLayout = 'bubble' | 'flat'
export type Density = 'compact' | 'comfortable' | 'spacious'
export type FontSize = 'small' | 'medium' | 'large'

/**
 * Per-density presets for the two-column layout. The left chat column
 * is `flex-1` (absorbs all leftover width), so only the right panel
 * carries a fixed ratio of the parent flex container.
 */
const DENSITY_PRESETS: Record<Density, { rightRatio: number }> = {
  compact:    { rightRatio: 0.28 },
  comfortable: { rightRatio: 0.30 },
  spacious:   { rightRatio: 0.34 },
}

const CHAT_LAYOUT_KEY = 'sr-chat-layout'
const SIDEBAR_KEY = 'sr-sidebar-open'
const RIGHT_RATIO_KEY = 'sr-right-ratio'
const DENSITY_KEY = 'sr-density'
const FONT_SIZE_KEY = 'sr-font-size'
const RIGHT_VISIBLE_KEY = 'sr-right-visible'

const RIGHT_RATIO_MIN = 0.25
const RIGHT_RATIO_MAX = 0.55

function isChatLayout(value: unknown): value is ChatLayout {
  return value === 'bubble' || value === 'flat'
}

function isDensity(value: unknown): value is Density {
  return value === 'compact' || value === 'comfortable' || value === 'spacious'
}

/** 读取用户显式持久化的值；缺失或非法 = 未选择（回落配置默认值）。 */
function readStored<T>(key: string, isValid: (v: unknown) => v is T): T | null {
  if (typeof window === 'undefined') return null
  try {
    const raw = localStorage.getItem(key)
    return isValid(raw) ? raw : null
  } catch {
    return null
  }
}

function hasStoredValue(key: string, isValid: (raw: string) => boolean): boolean {
  if (typeof window === 'undefined') return false
  try {
    const raw = localStorage.getItem(key)
    return raw !== null && isValid(raw)
  } catch {
    return false
  }
}

// 默认值唯一来源：DEFAULT_UI_CONFIG / ~/.agentnodes/ui-config.json（经 getUiConfig 合并）。
// 优先级：用户 localStorage 显式选择 > ui-config 默认值。
function configDefaultLayout(): ChatLayout {
  return getUiConfig().chat.layout
}

function configDefaultDensity(): Density {
  return getUiConfig().appearance.density
}

function configDefaultFontSize(): FontSize {
  return getUiConfig().appearance.fontSize
}

function loadInitialLayout(): ChatLayout {
  return readStored(CHAT_LAYOUT_KEY, isChatLayout) ?? configDefaultLayout()
}

function loadInitialSidebar(): boolean {
  if (typeof window === 'undefined') return true
  return localStorage.getItem(SIDEBAR_KEY) !== 'false'
}

function loadInitialRightVisible(): boolean {
  if (typeof window === 'undefined') return true
  return localStorage.getItem(RIGHT_VISIBLE_KEY) !== 'false'
}

function clamp(value: number, min: number, max: number): number {
  return Math.max(min, Math.min(max, value))
}

function loadInitialDensity(): Density {
  return readStored(DENSITY_KEY, isDensity) ?? configDefaultDensity()
}

const FONT_SIZES: readonly FontSize[] = ['small', 'medium', 'large']

function isFontSize(value: unknown): value is FontSize {
  return value === 'small' || value === 'medium' || value === 'large'
}

function loadInitialFontSize(): FontSize {
  return readStored(FONT_SIZE_KEY, isFontSize) ?? configDefaultFontSize()
}

/** 把密度档位写入根元素 data-density（驱动间距/控件高/行高与工具可见度）。 */
export function applyDensity(density: Density) {
  if (typeof document !== 'undefined') {
    document.documentElement.dataset.density = density
  }
}

/** 把字号档位写入根元素 data-font-size（驱动 --font-scale）。 */
export function applyFontSize(fontSize: FontSize) {
  if (typeof document !== 'undefined') {
    document.documentElement.dataset.fontSize = fontSize
  }
}

function loadInitialRightRatio(density: Density): number {
  if (typeof window === 'undefined') return DENSITY_PRESETS[density].rightRatio
  // getItem returns null when absent; Number(null) === 0 which would be
  // clamped up — treat missing as the preset default.
  const raw = localStorage.getItem(RIGHT_RATIO_KEY)
  if (raw === null) return DENSITY_PRESETS[density].rightRatio
  const n = Number(raw)
  if (!Number.isFinite(n)) return DENSITY_PRESETS[density].rightRatio
  return clamp(n, RIGHT_RATIO_MIN, RIGHT_RATIO_MAX)
}

interface LayoutState {
  navWidth: number
  sidebarOpen: boolean
  rightPanelVisible: boolean
  narrowViewport: boolean
  desktopSidebarOpen: boolean
  desktopRightPanelVisible: boolean
  workMode: WorkMode
  rightRatio: number
  density: Density
  fontSize: FontSize
  settingsOpen: boolean
  chatLayout: ChatLayout
  /** 重命名入口合并：侧栏 hover → 切换会话 + 置位，顶栏消费后清理（不持久化）。 */
  renameRequestId: string | null
  requestRename: (id: string) => void
  clearRenameRequest: () => void
  setNavWidth: (w: number) => void
  toggleSidebar: () => void
  setSidebarOpen: (open: boolean) => void
  toggleRightPanel: () => void
  setNarrowViewport: (narrow: boolean) => void
  setWorkMode: (mode: WorkMode) => void
  setRightRatio: (r: number) => void
  setDensity: (d: Density) => void
  setFontSize: (size: FontSize) => void
  setSettingsOpen: (open: boolean) => void
  setChatLayout: (layout: ChatLayout) => void
}

const initialDensity = loadInitialDensity()
const initialFontSize = loadInitialFontSize()
applyDensity(initialDensity)
applyFontSize(initialFontSize)

export const useLayoutStore = create<LayoutState>()((set) => {
  const density = initialDensity
  const sidebarOpen = loadInitialSidebar()
  const rightPanelVisible = loadInitialRightVisible()
  return {
    navWidth: 64,
    sidebarOpen,
    rightPanelVisible,
    narrowViewport: false,
    desktopSidebarOpen: sidebarOpen,
    desktopRightPanelVisible: rightPanelVisible,
    workMode: 'monitor',
    rightRatio: loadInitialRightRatio(density),
    density,
    fontSize: initialFontSize,
    settingsOpen: false,
    chatLayout: loadInitialLayout(),
    renameRequestId: null,
    requestRename: (id) => set({ renameRequestId: id }),
    clearRenameRequest: () => set({ renameRequestId: null }),
    setNavWidth: (w) => set({ navWidth: w }),
    toggleSidebar: () =>
      set((s) => {
        const next = !s.sidebarOpen
        if (s.narrowViewport) {
          return { sidebarOpen: next, rightPanelVisible: next ? false : s.rightPanelVisible }
        }
        if (typeof window !== 'undefined') {
          localStorage.setItem(SIDEBAR_KEY, String(next))
        }
        return { sidebarOpen: next }
      }),
    setSidebarOpen: (open) =>
      set((s) => {
        if (s.narrowViewport) {
          return { sidebarOpen: open, rightPanelVisible: open ? false : s.rightPanelVisible }
        }
        if (typeof window !== 'undefined') localStorage.setItem(SIDEBAR_KEY, String(open))
        return { sidebarOpen: open }
      }),
    toggleRightPanel: () =>
      set((s) => {
        const next = !s.rightPanelVisible
        if (s.narrowViewport) {
          return { rightPanelVisible: next, sidebarOpen: next ? false : s.sidebarOpen }
        }
        if (typeof window !== 'undefined') {
          localStorage.setItem(RIGHT_VISIBLE_KEY, String(next))
        }
        return { rightPanelVisible: next }
      }),
    setNarrowViewport: (narrow) =>
      set((s) => {
        if (s.narrowViewport === narrow) return s
        if (narrow) {
          return {
            narrowViewport: true,
            desktopSidebarOpen: s.sidebarOpen,
            desktopRightPanelVisible: s.rightPanelVisible,
            sidebarOpen: false,
            rightPanelVisible: false,
          }
        }
        return {
          narrowViewport: false,
          sidebarOpen: s.desktopSidebarOpen,
          rightPanelVisible: s.desktopRightPanelVisible,
        }
      }),
    setWorkMode: (mode) =>
      set((s) => s.narrowViewport
        ? { workMode: mode, desktopRightPanelVisible: mode === 'monitor' }
        : { workMode: mode, rightPanelVisible: mode === 'monitor' }),
    setRightRatio: (r) => {
      const clamped = clamp(r, RIGHT_RATIO_MIN, RIGHT_RATIO_MAX)
      if (typeof window !== 'undefined') {
        localStorage.setItem(RIGHT_RATIO_KEY, String(clamped))
      }
      set({ rightRatio: clamped })
    },
    setDensity: (d) => {
      if (!isDensity(d)) d = configDefaultDensity()
      const preset = DENSITY_PRESETS[d]
      applyDensity(d)
      if (typeof window !== 'undefined') {
        localStorage.setItem(DENSITY_KEY, d)
        // Switching density restores its preset width (user's manual
        // overrides are stored separately under their own key).
        localStorage.removeItem(RIGHT_RATIO_KEY)
      }
      set({
        density: d,
        rightRatio: preset.rightRatio,
      })
    },
    setFontSize: (size) => {
      if (!FONT_SIZES.includes(size)) size = configDefaultFontSize()
      applyFontSize(size)
      if (typeof window !== 'undefined') {
        localStorage.setItem(FONT_SIZE_KEY, size)
      }
      set({ fontSize: size })
    },
    setSettingsOpen: (open) => set({ settingsOpen: open }),
    setChatLayout: (layout) => {
      if (!isChatLayout(layout)) layout = configDefaultLayout()
      if (typeof window !== 'undefined') {
        localStorage.setItem(CHAT_LAYOUT_KEY, layout)
      }
      set({ chatLayout: layout })
    },
  }
})

// ui-config 加载/刷新后：没有用户显式选择时应用配置默认值（不写 localStorage）。
subscribeUiConfig((config) => {
  const state = useLayoutStore.getState()
  const patch: Partial<LayoutState> = {}

  if (!readStored(CHAT_LAYOUT_KEY, isChatLayout)) {
    patch.chatLayout = config.chat.layout
  }
  if (!readStored(FONT_SIZE_KEY, isFontSize)) {
    patch.fontSize = config.appearance.fontSize
  }
  if (!readStored(DENSITY_KEY, isDensity)) {
    patch.density = config.appearance.density
    // 未手动覆盖右栏比例时，跟随密度预设。
    if (!hasStoredValue(RIGHT_RATIO_KEY, (raw) => Number.isFinite(Number(raw)))) {
      patch.rightRatio = DENSITY_PRESETS[config.appearance.density].rightRatio
    }
  }

  if (patch.density) applyDensity(patch.density)
  if (patch.fontSize) applyFontSize(patch.fontSize)

  if (
    (patch.chatLayout !== undefined && patch.chatLayout !== state.chatLayout) ||
    (patch.density !== undefined && patch.density !== state.density) ||
    (patch.fontSize !== undefined && patch.fontSize !== state.fontSize) ||
    (patch.rightRatio !== undefined && patch.rightRatio !== state.rightRatio)
  ) {
    useLayoutStore.setState(patch)
  }
})

import { create } from 'zustand'
import { getUiConfig, subscribeUiConfig } from '../config/uiConfig'

export type WorkMode = 'chat' | 'monitor' | 'focus'
export type ChatLayout = 'bubble' | 'flat'
export type Density = 'compact' | 'comfortable' | 'spacious'
export type FontSize = 'small' | 'medium' | 'large'

const CHAT_LAYOUT_KEY = 'sr-chat-layout'
const SIDEBAR_KEY = 'sr-sidebar-open'
const DENSITY_KEY = 'sr-density'
const FONT_SIZE_KEY = 'sr-font-size'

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

interface LayoutState {
  navWidth: number
  sidebarOpen: boolean
  narrowViewport: boolean
  desktopSidebarOpen: boolean
  workMode: WorkMode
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
  setNarrowViewport: (narrow: boolean) => void
  setWorkMode: (mode: WorkMode) => void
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
  return {
    navWidth: 64,
    sidebarOpen,
    narrowViewport: false,
    desktopSidebarOpen: sidebarOpen,
    workMode: 'monitor',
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
        if (!s.narrowViewport && typeof window !== 'undefined') {
          localStorage.setItem(SIDEBAR_KEY, String(next))
        }
        return { sidebarOpen: next }
      }),
    setSidebarOpen: (open) =>
      set((s) => {
        if (!s.narrowViewport && typeof window !== 'undefined') {
          localStorage.setItem(SIDEBAR_KEY, String(open))
        }
        return { sidebarOpen: open }
      }),
    setNarrowViewport: (narrow) =>
      set((s) => {
        if (s.narrowViewport === narrow) return s
        if (narrow) {
          return {
            narrowViewport: true,
            desktopSidebarOpen: s.sidebarOpen,
            sidebarOpen: false,
          }
        }
        return {
          narrowViewport: false,
          sidebarOpen: s.desktopSidebarOpen,
        }
      }),
    setWorkMode: (mode) => set({ workMode: mode }),
    setDensity: (d) => {
      if (!isDensity(d)) d = configDefaultDensity()
      applyDensity(d)
      if (typeof window !== 'undefined') {
        localStorage.setItem(DENSITY_KEY, d)
      }
      set({ density: d })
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
  }

  if (patch.density) applyDensity(patch.density)
  if (patch.fontSize) applyFontSize(patch.fontSize)

  if (
    (patch.chatLayout !== undefined && patch.chatLayout !== state.chatLayout) ||
    (patch.density !== undefined && patch.density !== state.density) ||
    (patch.fontSize !== undefined && patch.fontSize !== state.fontSize)
  ) {
    useLayoutStore.setState(patch)
  }
})

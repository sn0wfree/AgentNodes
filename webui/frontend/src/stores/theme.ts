import { create } from 'zustand'
import { DEFAULT_UI_CONFIG, getUiConfig, subscribeUiConfig, type ThemeSetting } from '../config/uiConfig'

export type Theme = 'dark' | 'light'
export type { ThemeSetting }

const THEME_KEY = 'sr-theme'
const SYSTEM_MEDIA_QUERY = '(prefers-color-scheme: dark)'

export function isThemeSetting(value: unknown): value is ThemeSetting {
  return value === 'dark' || value === 'light' || value === 'system'
}

function getSystemMediaQuery(): MediaQueryList | null {
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return null
  try {
    return window.matchMedia(SYSTEM_MEDIA_QUERY)
  } catch {
    return null
  }
}

/** 把主题设置解析成实际渲染主题（system 读取 prefers-color-scheme）。 */
export function resolveTheme(setting: ThemeSetting): Theme {
  if (setting === 'system') {
    const mq = getSystemMediaQuery()
    return mq && mq.matches ? 'dark' : 'light'
  }
  return setting
}

function readStoredSetting(): ThemeSetting | null {
  if (typeof window === 'undefined') return null
  try {
    const raw = localStorage.getItem(THEME_KEY)
    return isThemeSetting(raw) ? raw : null
  } catch {
    return null
  }
}

function configDefaultSetting(): ThemeSetting {
  const mode = getUiConfig().theme.defaultMode
  return isThemeSetting(mode) ? mode : DEFAULT_UI_CONFIG.theme.defaultMode
}

/** 优先级：用户 localStorage 显式选择 > ui-config 的 theme.defaultMode（默认值唯一来源 DEFAULT_UI_CONFIG）。 */
function initialSetting(): ThemeSetting {
  return readStoredSetting() ?? configDefaultSetting()
}

export function applyTheme(theme: Theme, setting?: ThemeSetting) {
  if (typeof document !== 'undefined') {
    document.documentElement.dataset.theme = theme
    if (setting) document.documentElement.dataset.themeSetting = setting
  }
}

/**
 * 应用主题并在切换瞬间临时关闭 CSS 过渡（两帧后恢复），
 * 避免 transition-colors 元素在新底色上继续显示旧主题颜色造成闪烁。
 */
export function applyThemeInstant(theme: Theme, setting?: ThemeSetting) {
  if (typeof document === 'undefined') return
  const root = document.documentElement
  root.dataset.themeSwitching = 'true'
  applyTheme(theme, setting)
  const clear = () => {
    delete root.dataset.themeSwitching
  }
  if (typeof window !== 'undefined' && typeof window.requestAnimationFrame === 'function') {
    window.requestAnimationFrame(() => {
      window.requestAnimationFrame(clear)
    })
  } else if (typeof setTimeout === 'function') {
    setTimeout(clear, 0)
  } else {
    clear()
  }
}

interface ThemeState {
  /** 当前实际渲染主题（system 解析后的结果） */
  theme: Theme
  /** 用户设置：dark | light | system */
  themeSetting: ThemeSetting
  setTheme: (setting: ThemeSetting) => void
  /** 兼容旧入口：在明/暗之间切换（system 下切到当前解析值的反色并持久化） */
  toggleTheme: () => void
  /** 配置默认值生效（仅在用户没有显式存储有效偏好时） */
  applyConfigDefault: (setting: ThemeSetting) => void
}

const initial = initialSetting()
const initialResolved = resolveTheme(initial)
applyTheme(initialResolved, initial)

export const useThemeStore = create<ThemeState>()((set, get) => ({
  theme: initialResolved,
  themeSetting: initial,
  setTheme: (setting) => {
    if (!isThemeSetting(setting)) setting = configDefaultSetting()
    const resolved = resolveTheme(setting)
    applyThemeInstant(resolved, setting)
    if (typeof window !== 'undefined') {
      try {
        localStorage.setItem(THEME_KEY, setting)
      } catch {
        // localStorage 不可用时仅本次内存生效
      }
    }
    set({ themeSetting: setting, theme: resolved })
  },
  toggleTheme: () => {
    const current = get().theme
    get().setTheme(current === 'dark' ? 'light' : 'dark')
  },
  applyConfigDefault: (setting) => {
    if (!isThemeSetting(setting)) setting = configDefaultSetting()
    if (readStoredSetting()) return
    const resolved = resolveTheme(setting)
    applyThemeInstant(resolved, setting)
    set({ themeSetting: setting, theme: resolved })
  },
}))

// ui-config 加载/刷新后：没有用户显式主题偏好时应用配置默认模式。
subscribeUiConfig((config) => {
  useThemeStore.getState().applyConfigDefault(config.theme.defaultMode)
})

// 跟随系统：监听 prefers-color-scheme 变化（仅在当前设置为 system 时切换）。
if (typeof window !== 'undefined' && typeof window.matchMedia === 'function') {
  try {
    const mq = window.matchMedia(SYSTEM_MEDIA_QUERY)
    if (mq) {
      const onChange = () => {
        const state = useThemeStore.getState()
        if (state.themeSetting !== 'system') return
        const resolved = resolveTheme('system')
        applyThemeInstant(resolved, 'system')
        useThemeStore.setState({ theme: resolved })
      }
      if (typeof mq.addEventListener === 'function') {
        mq.addEventListener('change', onChange)
      } else if (typeof (mq as MediaQueryList).addListener === 'function') {
        ;(mq as MediaQueryList).addListener(onChange)
      }
    }
  } catch {
    // matchMedia 不可用时 system 退化为浅色（resolveTheme 的兜底）
  }
}

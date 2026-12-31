import { getUiConfig, subscribeUiConfig, type UiConfig } from './uiConfig'

/** 批 2：声明式桥接表 —— rightPanel 配置路径 → :root CSS 变量。 */
export const RIGHT_PANEL_CSS_VARS: ReadonlyArray<{
  path: string
  varName: string
  unit?: 'px'
}> = [
  { path: 'rightPanel.width.default', varName: '--rp-width-default', unit: 'px' },
  { path: 'rightPanel.width.min', varName: '--rp-width-min', unit: 'px' },
  { path: 'rightPanel.width.reservedMain', varName: '--rp-reserve-main', unit: 'px' },
  { path: 'rightPanel.width.narrow', varName: '--rp-width-narrow', unit: 'px' },
  { path: 'rightPanel.tabBar.height', varName: '--rp-tabbar-h', unit: 'px' },
  { path: 'rightPanel.style.background', varName: '--rp-bg' },
  { path: 'rightPanel.style.borderColor', varName: '--rp-border' },
  { path: 'rightPanel.style.radius', varName: '--rp-radius' },
  { path: 'rightPanel.style.padding', varName: '--rp-padding' },
]

function readConfigPath(config: UiConfig, path: string): unknown {
  let value: unknown = config
  for (const key of path.split('.')) {
    if (!value || typeof value !== 'object') return undefined
    value = (value as Record<string, unknown>)[key]
  }
  return value
}

/** 把 rightPanel 配置写到 :root 的 --rp-* 变量（数值按表决定是否拼 px，字符串原样写入）。 */
export function applyRightPanelConfig(config: UiConfig) {
  if (typeof document === 'undefined') return
  const root = document.documentElement
  for (const { path, varName, unit } of RIGHT_PANEL_CSS_VARS) {
    const value = readConfigPath(config, path)
    if (typeof value === 'number') {
      root.style.setProperty(varName, `${value}${unit ?? ''}`)
    } else if (typeof value === 'string') {
      root.style.setProperty(varName, value)
    }
  }
}

/**
 * 把 interaction 配置落地到根元素 CSS 变量：
 * - --focus-ring-effective 供全局 :focus-visible 使用（默认值 var(--focus-ring) 随主题变化）
 * - --focus-ring-width / --focus-ring-offset 驱动线宽与偏移
 * - --shadow-focus 在 globals.css 中按主题混色，由 --focus-ring-effective 派生
 */
export function applyInteractionConfig(config: UiConfig) {
  if (typeof document === 'undefined') return
  const { color, width, offset } = config.interaction.focusRing
  const root = document.documentElement
  root.style.setProperty('--focus-ring-effective', color)
  root.style.setProperty('--focus-ring-width', width)
  root.style.setProperty('--focus-ring-offset', offset)
}

/** 启动时初始化为代码默认值，并订阅 ui-config 加载/更新。 */
export function initUiConfigEffects(): () => void {
  const applyAll = (config: UiConfig) => {
    applyInteractionConfig(config)
    applyRightPanelConfig(config)
  }
  applyAll(getUiConfig())
  return subscribeUiConfig(applyAll)
}

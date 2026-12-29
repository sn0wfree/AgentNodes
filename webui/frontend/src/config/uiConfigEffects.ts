import { getUiConfig, subscribeUiConfig, type UiConfig } from './uiConfig'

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
  applyInteractionConfig(getUiConfig())
  return subscribeUiConfig(applyInteractionConfig)
}

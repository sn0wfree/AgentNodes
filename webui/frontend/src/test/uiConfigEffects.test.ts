import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { applyUiConfig, getUiConfig } from '../config/uiConfig'
import { applyInteractionConfig, initUiConfigEffects } from '../config/uiConfigEffects'

describe('uiConfigEffects：焦点环配置派生', () => {
  let stop: (() => void) | undefined

  beforeEach(() => {
    document.documentElement.style.cssText = ''
    applyUiConfig({})
  })

  afterEach(() => {
    stop?.()
    stop = undefined
    applyUiConfig({})
    applyInteractionConfig(getUiConfig())
    document.documentElement.style.cssText = ''
  })

  it('默认把代码默认值写入根元素 CSS 变量', () => {
    stop = initUiConfigEffects()
    const root = document.documentElement
    expect(root.style.getPropertyValue('--focus-ring-effective')).toBe('var(--focus-ring)')
    expect(root.style.getPropertyValue('--focus-ring-width')).toBe('2px')
    expect(root.style.getPropertyValue('--focus-ring-offset')).toBe('2px')
  })

  it('applyUiConfig 后更新颜色 / 宽度 / 偏移，非法值回退默认', () => {
    stop = initUiConfigEffects()
    const root = document.documentElement
    applyUiConfig({
      interaction: { focusRing: { color: '#ff0000', width: '3px', offset: '4px' } },
    })
    expect(root.style.getPropertyValue('--focus-ring-effective')).toBe('#ff0000')
    expect(root.style.getPropertyValue('--focus-ring-width')).toBe('3px')
    expect(root.style.getPropertyValue('--focus-ring-offset')).toBe('4px')

    applyUiConfig({
      interaction: { focusRing: { color: 'not-a-color', width: 'wide', offset: 'nope' } },
    })
    expect(root.style.getPropertyValue('--focus-ring-effective')).toBe('var(--focus-ring)')
    expect(root.style.getPropertyValue('--focus-ring-width')).toBe('2px')
    expect(root.style.getPropertyValue('--focus-ring-offset')).toBe('2px')
  })
})

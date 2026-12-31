import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { DEFAULT_UI_CONFIG, applyUiConfig, getUiConfig } from '../config/uiConfig'
import {
  RIGHT_PANEL_CSS_VARS,
  applyInteractionConfig,
  applyRightPanelConfig,
  initUiConfigEffects,
} from '../config/uiConfigEffects'

const readPath = (value: unknown, path: string): unknown => {
  let current: unknown = value
  for (const key of path.split('.')) {
    if (!current || typeof current !== 'object') return undefined
    current = (current as Record<string, unknown>)[key]
  }
  return current
}

describe('uiConfigEffects：焦点环与右栏 --rp-* 配置派生', () => {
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
    applyRightPanelConfig(getUiConfig())
    document.documentElement.style.cssText = ''
  })

  it('默认把代码默认值写入根元素 CSS 变量', () => {
    stop = initUiConfigEffects()
    const root = document.documentElement
    expect(root.style.getPropertyValue('--focus-ring-effective')).toBe('var(--focus-ring)')
    expect(root.style.getPropertyValue('--focus-ring-width')).toBe('2px')
    expect(root.style.getPropertyValue('--focus-ring-offset')).toBe('2px')
  })

  it('默认配置下 RIGHT_PANEL_CSS_VARS 每个 --rp-* 变量都写入 :root', () => {
    stop = initUiConfigEffects()
    const root = document.documentElement
    expect(RIGHT_PANEL_CSS_VARS.map((v) => v.varName)).toEqual([
      '--rp-width-default',
      '--rp-width-min',
      '--rp-reserve-main',
      '--rp-width-narrow',
      '--rp-tabbar-h',
      '--rp-bg',
      '--rp-border',
      '--rp-radius',
      '--rp-padding',
    ])
    for (const { path, varName, unit } of RIGHT_PANEL_CSS_VARS) {
      const expected = readPath(DEFAULT_UI_CONFIG, path)
      const expectedText = typeof expected === 'number' ? `${expected}${unit ?? ''}` : String(expected)
      expect(root.style.getPropertyValue(varName), varName).toBe(expectedText)
    }
    expect(root.style.getPropertyValue('--rp-width-default')).toBe('640px')
    expect(root.style.getPropertyValue('--rp-width-min')).toBe('440px')
    expect(root.style.getPropertyValue('--rp-reserve-main')).toBe('460px')
    expect(root.style.getPropertyValue('--rp-width-narrow')).toBe('320px')
    expect(root.style.getPropertyValue('--rp-tabbar-h')).toBe('40px')
    expect(root.style.getPropertyValue('--rp-bg')).toBe('var(--surface)')
    expect(root.style.getPropertyValue('--rp-border')).toBe('var(--border-subtle)')
    expect(root.style.getPropertyValue('--rp-radius')).toBe('12px')
    expect(root.style.getPropertyValue('--rp-padding')).toBe('12px')
  })

  it('applyUiConfig 覆盖 rightPanel 字段后 --rp-* 更新，非法值回退默认', () => {
    stop = initUiConfigEffects()
    const root = document.documentElement
    applyUiConfig({
      rightPanel: {
        width: { default: 520, min: 360, reservedMain: 500, narrow: 280 },
        tabBar: { height: 48 },
        style: {
          background: '#101010',
          borderColor: '#abcdef',
          radius: '8px',
          padding: '10px',
        },
      },
    })
    expect(root.style.getPropertyValue('--rp-width-default')).toBe('520px')
    expect(root.style.getPropertyValue('--rp-width-min')).toBe('360px')
    expect(root.style.getPropertyValue('--rp-reserve-main')).toBe('500px')
    expect(root.style.getPropertyValue('--rp-width-narrow')).toBe('280px')
    expect(root.style.getPropertyValue('--rp-tabbar-h')).toBe('48px')
    expect(root.style.getPropertyValue('--rp-bg')).toBe('#101010')
    expect(root.style.getPropertyValue('--rp-border')).toBe('#abcdef')
    expect(root.style.getPropertyValue('--rp-radius')).toBe('8px')
    expect(root.style.getPropertyValue('--rp-padding')).toBe('10px')

    applyUiConfig({
      rightPanel: {
        width: { default: 9999, min: 9999 },
        tabBar: { height: 'tall' },
        style: { background: 'not-a-color', radius: 'banana' },
      },
    })
    expect(root.style.getPropertyValue('--rp-width-default')).toBe('640px')
    expect(root.style.getPropertyValue('--rp-width-min')).toBe('440px')
    expect(root.style.getPropertyValue('--rp-tabbar-h')).toBe('40px')
    expect(root.style.getPropertyValue('--rp-bg')).toBe('var(--surface)')
    expect(root.style.getPropertyValue('--rp-radius')).toBe('12px')
  })

  it('subscribeUiConfig 退订后不再更新 --rp-* 与焦点环变量', () => {
    const stopEffects = initUiConfigEffects()
    stopEffects()
    const root = document.documentElement
    applyUiConfig({
      rightPanel: { width: { default: 520 } },
      interaction: { focusRing: { color: '#ff0000', width: '3px', offset: '4px' } },
    })
    expect(root.style.getPropertyValue('--rp-width-default')).toBe('640px')
    expect(root.style.getPropertyValue('--focus-ring-effective')).toBe('var(--focus-ring)')
    expect(root.style.getPropertyValue('--focus-ring-width')).toBe('2px')
    expect(root.style.getPropertyValue('--focus-ring-offset')).toBe('2px')
  })

  it('既有 --surface / --border-subtle / --focus-ring 变量未被改名或删除', () => {
    stop = initUiConfigEffects()
    const css = readFileSync(resolve(__dirname, '../../src/styles/globals.css'), 'utf-8')
    expect(css).toContain('--surface:')
    expect(css).toContain('--border-subtle:')
    expect(css).toContain('--focus-ring:')
    const root = document.documentElement
    expect(root.style.getPropertyValue('--focus-ring-effective')).toBe('var(--focus-ring)')
    expect(root.style.getPropertyValue('--rp-bg')).toBe('var(--surface)')
    expect(root.style.getPropertyValue('--rp-border')).toBe('var(--border-subtle)')
  })
})

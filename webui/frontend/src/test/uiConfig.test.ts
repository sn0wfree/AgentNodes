import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import {
  DEFAULT_UI_CONFIG,
  applyUiConfig,
  getUiConfig,
  getUiConfigWarnings,
  loadUiConfig,
  resolveConfigWithDefaults,
  resolveUiConfig,
  subscribeUiConfig,
} from '../config/uiConfig'

describe('ui-config: 默认值兜底与校验', () => {
  let restoreWarn: (() => void) | undefined

  beforeEach(() => {
    const spy = vi.spyOn(console, 'warn').mockImplementation(() => {})
    restoreWarn = () => spy.mockRestore()
    applyUiConfig({})
  })

  afterEach(() => {
    restoreWarn?.()
    applyUiConfig({})
  })

  it('无配置 / null / 空对象都返回完整默认配置', () => {
    expect(resolveUiConfig(undefined).config).toEqual(DEFAULT_UI_CONFIG)
    expect(resolveUiConfig(null).config).toEqual(DEFAULT_UI_CONFIG)
    expect(resolveUiConfig({}).config).toEqual(DEFAULT_UI_CONFIG)
    expect(resolveUiConfig({}).warnings).toEqual([])
  })

  it('缺字段时只为缺的字段兜底，已写字段保留', () => {
    const { config, warnings } = resolveUiConfig({
      theme: { defaultMode: 'light' },
      bubbles: { assistant: { maxWidth: '80%' } },
    })
    expect(warnings).toEqual([])
    expect(config.theme.defaultMode).toBe('light')
    expect(config.bubbles.assistant.maxWidth).toBe('80%')
    expect(config.bubbles.assistant.background).toBe(DEFAULT_UI_CONFIG.bubbles.assistant.background)
    expect(config.bubbles.assistant.enabled).toBe(true)
    expect(config.overlays.toast.successBg).toBe(DEFAULT_UI_CONFIG.overlays.toast.successBg)
    expect(config.interaction.focusRing.width).toBe('2px')
  })

  it('删字段（重新加载不含该字段）与 null / 空串都回到默认值', () => {
    applyUiConfig({
      theme: { defaultMode: 'light' },
      bubbles: { assistant: { maxWidth: '75%', background: '#111111' } },
    })
    expect(getUiConfig().bubbles.assistant.maxWidth).toBe('75%')

    // 下一次配置删掉了 maxWidth 和 theme.defaultMode → 回到代码默认
    applyUiConfig({ bubbles: { assistant: { background: '#111111' } } })
    expect(getUiConfig().theme.defaultMode).toBe('dark')
    expect(getUiConfig().bubbles.assistant.maxWidth).toBe('100%')
    expect(getUiConfig().bubbles.assistant.background).toBe('#111111')

    // 显式 null / 空串按「删除字段」处理
    applyUiConfig({ bubbles: { assistant: { maxWidth: null, background: '' } } })
    expect(getUiConfig().bubbles.assistant.maxWidth).toBe('100%')
    expect(getUiConfig().bubbles.assistant.background).toBe(DEFAULT_UI_CONFIG.bubbles.assistant.background)
  })

  it('非法值只回退该字段：错类型 / 错枚举 / 非法颜色 / 不安全 CSS / 非正整数版本', () => {
    const { config, warnings } = resolveUiConfig({
      version: 1.5,
      theme: { defaultMode: 'sepia' },
      bubbles: {
        assistant: {
          enabled: 'yes',
          borderRadius: 12,
          background: '#12345',
          maxWidth: '88%; color: red',
          paddingX: '12px',
        },
      },
      overlays: { permissionDialog: { scrim: 'not-a-color' } },
      interaction: { focusRing: { color: '#0369a1', width: '2px; color: red' } },
    })
    expect(config.version).toBe(1)
    expect(config.theme.defaultMode).toBe('dark')
    expect(config.bubbles.assistant.enabled).toBe(true)
    expect(config.bubbles.assistant.borderRadius).toBe('16px')
    expect(config.bubbles.assistant.background).toBe(DEFAULT_UI_CONFIG.bubbles.assistant.background)
    expect(config.bubbles.assistant.maxWidth).toBe('100%')
    expect(config.bubbles.assistant.paddingX).toBe('12px')
    expect(config.overlays.permissionDialog.scrim).toBe(DEFAULT_UI_CONFIG.overlays.permissionDialog.scrim)
    expect(config.interaction.focusRing.color).toBe('#0369a1')
    expect(config.interaction.focusRing.width).toBe('2px')
    expect(warnings.length).toBeGreaterThanOrEqual(8)
  })

  it('合法 CSS 颜色与合法 CSS 值可通过', () => {
    const { config, warnings } = resolveUiConfig({
      bubbles: {
        assistant: { background: 'rgb(3 105 161)', borderColor: 'var(--border-subtle)', borderRadius: '12px 12px 4px 12px' },
      },
      interaction: { focusRing: { color: '#38bdf8', width: '3px', offset: '2px' } },
    })
    expect(warnings).toEqual([])
    expect(config.bubbles.assistant.background).toBe('rgb(3 105 161)')
    expect(config.bubbles.assistant.borderRadius).toBe('12px 12px 4px 12px')
    expect(config.interaction.focusRing.color).toBe('#38bdf8')
  })

  it('Object 原型链同名键（toString/valueOf/hasOwnProperty）不抛错、按未知字段忽略，合法兄弟字段保留', () => {
    for (const raw of [{ toString: null }, { valueOf: {} }, { hasOwnProperty: '1' }]) {
      expect(() => resolveUiConfig(raw)).not.toThrow()
      const result = resolveUiConfig(raw)
      expect(result.config).toEqual(DEFAULT_UI_CONFIG)
      expect(result.warnings.length).toBeGreaterThan(0)
    }
    const nested = resolveUiConfig({ theme: { defaultMode: 'light', toString: null } })
    expect(nested.config.theme.defaultMode).toBe('light')
    expect(nested.warnings.some((w) => w.includes('theme.toString'))).toBe(true)

    const nested2 = resolveUiConfig({ bubbles: { assistant: { maxWidth: '90%', valueOf: {} } } })
    expect(nested2.config.bubbles.assistant.maxWidth).toBe('90%')
    expect(nested2.config.bubbles.assistant.enabled).toBe(true)

    const applied = applyUiConfig({ theme: { defaultMode: 'light', hasOwnProperty: '1' } })
    expect(applied.theme.defaultMode).toBe('light')
  })

  it('非对象 section 回退整段默认值并告警；null/空串按删除处理', () => {
    const { config, warnings } = resolveUiConfig({
      theme: 'dark',
      bubbles: [],
      overlays: 42,
      interaction: true,
    })
    expect(config.theme).toEqual(DEFAULT_UI_CONFIG.theme)
    expect(config.bubbles).toEqual(DEFAULT_UI_CONFIG.bubbles)
    expect(config.overlays).toEqual(DEFAULT_UI_CONFIG.overlays)
    expect(config.interaction).toEqual(DEFAULT_UI_CONFIG.interaction)
    expect(warnings.filter((w) => w.includes('期望对象')).length).toBe(4)

    const empty = resolveUiConfig({ theme: null, bubbles: '', overlays: null, interaction: '' })
    expect(empty.config).toEqual(DEFAULT_UI_CONFIG)
  })

  it('deepClone 对非对象/函数默认值不做 JSON 序列化（不抛错）', () => {
    const fn = () => 42
    const result = resolveConfigWithDefaults({ fn, n: 1 }, { n: 2, fn: undefined }, {})
    expect(typeof result.config.fn).toBe('function')
    expect(result.config.fn()).toBe(42)
    expect(result.config.n).toBe(2)
  })

  it('未知字段被忽略并告警，不污染默认 schema；原型污染键被忽略', () => {
    const raw = JSON.parse('{"theme":{"defaultMode":"light","unknownField":1, "__proto__":{"polluted":true}},"extraSection":{}}')
    const { config, warnings } = resolveUiConfig(raw)
    expect(config.theme.defaultMode).toBe('light')
    expect((config as unknown as Record<string, unknown>).extraSection).toBeUndefined()
    expect(({} as Record<string, unknown>).polluted).toBeUndefined()
    expect(warnings.some((w) => w.includes('unknownField'))).toBe(true)
    expect(warnings.some((w) => w.includes('extraSection'))).toBe(true)
  })

  it('applyUiConfig 更新生效配置并通知订阅者，且配置对象被冻结', () => {
    const listener = vi.fn()
    const unsubscribe = subscribeUiConfig(listener)
    const effective = applyUiConfig({ theme: { defaultMode: 'system' } })
    expect(listener).toHaveBeenCalledTimes(1)
    expect(effective).toBe(getUiConfig())
    expect(effective.theme.defaultMode).toBe('system')
    expect(Object.isFrozen(effective)).toBe(true)
    expect(Object.isFrozen(effective.bubbles.assistant)).toBe(true)
    unsubscribe()
    applyUiConfig({})
    expect(listener).toHaveBeenCalledTimes(1)
  })

  it('loadUiConfig 成功时合并；失败时保留当前配置并记录告警', async () => {
    const ok = await loadUiConfig(async () => ({ theme: { defaultMode: 'light' } }))
    expect(ok.theme.defaultMode).toBe('light')

    const before = getUiConfig()
    const failed = await loadUiConfig(async () => {
      throw new Error('offline')
    })
    expect(failed).toBe(before)
    expect(getUiConfig().theme.defaultMode).toBe('light')
    expect(getUiConfigWarnings().some((w) => w.includes('offline'))).toBe(true)
  })

  it('批 3：用户气泡字段与工具可见度/摘要配置默认值完整', () => {
    expect(DEFAULT_UI_CONFIG.bubbles.user).toEqual({
      enabled: true,
      background: 'var(--bubble-user-bg)',
      borderColor: 'var(--bubble-user-border)',
      borderRadius: '16px 16px 6px 16px',
      paddingX: 'var(--bubble-x, 16px)',
      paddingY: 'var(--bubble-y, 10px)',
      maxWidth: '70%',
    })
    expect(DEFAULT_UI_CONFIG.toolCalls).toEqual({
      summaryLine: true,
      expandOnFailure: true,
      expandOnPending: true,
    })
    expect(DEFAULT_UI_CONFIG.density.toolVisibility).toEqual({
      compact: 'compact',
      comfortable: 'balanced',
      spacious: 'detailed',
    })
    expect(DEFAULT_UI_CONFIG.bubbles.assistant.maxWidth).toBe('100%')
  })

  it('批 3：密度→工具可见度枚举非法回退，用户气泡颜色校验生效', () => {
    const { config, warnings } = resolveUiConfig({
      bubbles: {
        user: {
          background: 'not-a-color',
          borderColor: '#112233',
          maxWidth: '68%',
          paddingX: '14px',
        },
      },
      density: {
        toolVisibility: {
          compact: 'minimal',
          comfortable: 'detailed',
          spacious: 'balanced',
        },
      },
      toolCalls: { summaryLine: false, expandOnFailure: false },
    })
    expect(config.bubbles.user.background).toBe(DEFAULT_UI_CONFIG.bubbles.user.background)
    expect(config.bubbles.user.borderColor).toBe('#112233')
    expect(config.bubbles.user.maxWidth).toBe('68%')
    expect(config.bubbles.user.paddingX).toBe('14px')
    expect(config.density.toolVisibility).toEqual({
      compact: 'compact',
      comfortable: 'detailed',
      spacious: 'balanced',
    })
    expect(config.toolCalls.summaryLine).toBe(false)
    expect(config.toolCalls.expandOnFailure).toBe(false)
    expect(config.toolCalls.expandOnPending).toBe(true)
    expect(warnings.some((w) => w.includes('bubbles.user.background'))).toBe(true)
    expect(warnings.some((w) => w.includes('density.toolVisibility.compact'))).toBe(true)
  })
})

describe('批 4：CSS 值字段合法性校验', () => {
  it('bubbles / overlays / interaction 的 CSS 值非法时回退默认值并告警', () => {
    const { config, warnings } = resolveUiConfig({
      bubbles: {
        assistant: {
          maxWidth: 'banana',
          borderRadius: '16px banana',
          paddingX: 'oops',
          paddingY: '12px',
        },
        user: { maxWidth: '88%', borderRadius: '10px 12px' },
      },
      overlays: {
        permissionDialog: { borderRadius: 'wide', shadow: 'banana' },
      },
      interaction: {
        focusRing: { width: 'wide', offset: 'nope' },
      },
    })
    expect(config.bubbles.assistant.maxWidth).toBe('100%')
    expect(config.bubbles.assistant.borderRadius).toBe('16px')
    expect(config.bubbles.assistant.paddingX).toBe('var(--bubble-x, 16px)')
    expect(config.bubbles.assistant.paddingY).toBe('12px')
    expect(config.bubbles.user.maxWidth).toBe('88%')
    expect(config.bubbles.user.borderRadius).toBe('10px 12px')
    expect(config.overlays.permissionDialog.borderRadius).toBe('12px')
    expect(config.overlays.permissionDialog.shadow).toBe('var(--shadow-overlay)')
    expect(config.interaction.focusRing.width).toBe('2px')
    expect(config.interaction.focusRing.offset).toBe('2px')
    expect(warnings.some((w) => w.includes('bubbles.assistant.maxWidth'))).toBe(true)
    expect(warnings.some((w) => w.includes('bubbles.assistant.borderRadius'))).toBe(true)
    expect(warnings.some((w) => w.includes('bubbles.assistant.paddingX'))).toBe(true)
    expect(warnings.some((w) => w.includes('overlays.permissionDialog.shadow'))).toBe(true)
    expect(warnings.some((w) => w.includes('interaction.focusRing.width'))).toBe(true)
    expect(warnings.some((w) => w.includes('interaction.focusRing.offset'))).toBe(true)
  })

  it('合法 CSS 值（var / calc / 多值圆角 / 阴影 / 负偏移）通过', () => {
    const { config, warnings } = resolveUiConfig({
      bubbles: {
        assistant: {
          maxWidth: 'calc(100% - 20px)',
          borderRadius: '10px / 12px',
          paddingX: 'var(--bubble-x, 16px)',
        },
      },
      overlays: {
        permissionDialog: {
          shadow: '0 8px 24px rgba(0,0,0,.2)',
          borderRadius: '14px',
        },
      },
      interaction: {
        focusRing: { width: '3px', offset: '-2px' },
      },
    })
    expect(warnings).toEqual([])
    expect(config.bubbles.assistant.maxWidth).toBe('calc(100% - 20px)')
    expect(config.bubbles.assistant.borderRadius).toBe('10px / 12px')
    expect(config.overlays.permissionDialog.shadow).toBe('0 8px 24px rgba(0,0,0,.2)')
    expect(config.interaction.focusRing.offset).toBe('-2px')
  })
})

describe('批 5：外观与聊天布局默认值统一进 DEFAULT_UI_CONFIG', () => {
  it('默认值只来自 DEFAULT_UI_CONFIG（appearance / chat）', () => {
    expect(DEFAULT_UI_CONFIG.appearance).toEqual({ density: 'comfortable', fontSize: 'medium' })
    expect(DEFAULT_UI_CONFIG.chat).toEqual({ layout: 'bubble' })
    expect(resolveUiConfig({}).config.appearance).toEqual(DEFAULT_UI_CONFIG.appearance)
    expect(resolveUiConfig({}).config.chat).toEqual(DEFAULT_UI_CONFIG.chat)
  })

  it('appearance / chat 合法覆盖生效，非法枚举逐字段回退默认值并告警', () => {
    const ok = resolveUiConfig({
      appearance: { density: 'spacious', fontSize: 'large' },
      chat: { layout: 'flat' },
    })
    expect(ok.warnings).toEqual([])
    expect(ok.config.appearance).toEqual({ density: 'spacious', fontSize: 'large' })
    expect(ok.config.chat).toEqual({ layout: 'flat' })

    const bad = resolveUiConfig({
      appearance: { density: 'huge', fontSize: 'giant' },
      chat: { layout: 'grid' },
    })
    expect(bad.config.appearance).toEqual({ density: 'comfortable', fontSize: 'medium' })
    expect(bad.config.chat).toEqual({ layout: 'bubble' })
    expect(bad.warnings.some((w) => w.includes('appearance.density'))).toBe(true)
    expect(bad.warnings.some((w) => w.includes('appearance.fontSize'))).toBe(true)
    expect(bad.warnings.some((w) => w.includes('chat.layout'))).toBe(true)
  })
})

describe('批 6：会话状态 / 排队 / 变更卡配置默认值', () => {
  it('默认值唯一来自 DEFAULT_UI_CONFIG：全部开启（inlineComment 默认关闭）', () => {
    expect(DEFAULT_UI_CONFIG.sessionList).toEqual({
      statusBadge: { enabled: true },
      lockedReadOnly: true,
    })
    expect(DEFAULT_UI_CONFIG.composer).toEqual({
      queue: { editable: true },
    })
    expect(DEFAULT_UI_CONFIG.changeSet).toEqual({
      card: { showLineCounts: true },
      inlineComment: { enabled: false },
    })
    const resolved = resolveUiConfig({}).config
    expect(resolved.sessionList).toEqual(DEFAULT_UI_CONFIG.sessionList)
    expect(resolved.composer).toEqual(DEFAULT_UI_CONFIG.composer)
    expect(resolved.changeSet).toEqual(DEFAULT_UI_CONFIG.changeSet)
  })

  it('批 6：合法覆盖生效，非法布尔逐字段回退默认值并告警', () => {
    const ok = resolveUiConfig({
      sessionList: { statusBadge: { enabled: false }, lockedReadOnly: false },
      composer: { queue: { editable: false } },
      changeSet: {
        card: { showLineCounts: false },
        inlineComment: { enabled: false },
      },
    })
    expect(ok.warnings).toEqual([])
    expect(ok.config.sessionList).toEqual({
      statusBadge: { enabled: false },
      lockedReadOnly: false,
    })
    expect(ok.config.composer).toEqual({ queue: { editable: false } })
    expect(ok.config.changeSet).toEqual({
      card: { showLineCounts: false },
      inlineComment: { enabled: false },
    })

    const bad = resolveUiConfig({
      sessionList: { statusBadge: { enabled: 'yes' }, lockedReadOnly: 1 },
      composer: { queue: { editable: 'off' } },
      changeSet: { card: { showLineCounts: 0 }, inlineComment: { enabled: 'no' } },
    })
    expect(bad.config.sessionList).toEqual(DEFAULT_UI_CONFIG.sessionList)
    expect(bad.config.composer).toEqual(DEFAULT_UI_CONFIG.composer)
    expect(bad.config.changeSet).toEqual(DEFAULT_UI_CONFIG.changeSet)
    expect(bad.warnings.some((w) => w.includes('sessionList.statusBadge.enabled'))).toBe(true)
    expect(bad.warnings.some((w) => w.includes('sessionList.lockedReadOnly'))).toBe(true)
    expect(bad.warnings.some((w) => w.includes('composer.queue.editable'))).toBe(true)
    expect(bad.warnings.some((w) => w.includes('changeSet.card.showLineCounts'))).toBe(true)
    expect(bad.warnings.some((w) => w.includes('changeSet.inlineComment.enabled'))).toBe(true)
  })
})

describe('批 2：rightPanel 配置底座', () => {
  it('DEFAULT_UI_CONFIG.rightPanel 全字段默认值', () => {
    expect(DEFAULT_UI_CONFIG.rightPanel).toEqual({
      openByDefault: true,
      width: { default: 640, min: 440, reservedMain: 460, narrow: 320 },
      tabBar: { height: 40, maximizable: true, showAddMenu: true },
      style: {
        background: 'var(--surface)',
        borderColor: 'var(--border-subtle)',
        radius: '12px',
        padding: '12px',
      },
      tabs: {
        changes: { enabled: true },
        overview: { enabled: true },
      },
    })
  })

  it('旧配置缺 rightPanel 整节时完整拿到默认值', () => {
    const { config, warnings } = resolveUiConfig({ theme: { defaultMode: 'light' } })
    expect(warnings).toEqual([])
    expect(config.rightPanel).toEqual(DEFAULT_UI_CONFIG.rightPanel)
  })

  it('合法覆盖生效（布尔 / 数值 / 颜色 / CSS 值）', () => {
    const { config, warnings } = resolveUiConfig({
      rightPanel: {
        openByDefault: false,
        width: { default: 520, min: 360, reservedMain: 500, narrow: 300 },
        tabBar: { height: 48, maximizable: false, showAddMenu: false },
        style: {
          background: '#111827',
          borderColor: 'rgb(255 0 0)',
          radius: '8px',
          padding: '10px 14px',
        },
        tabs: { changes: { enabled: false }, overview: { enabled: true } },
      },
    })
    expect(warnings).toEqual([])
    expect(config.rightPanel).toEqual({
      openByDefault: false,
      width: { default: 520, min: 360, reservedMain: 500, narrow: 300 },
      tabBar: { height: 48, maximizable: false, showAddMenu: false },
      style: {
        background: '#111827',
        borderColor: 'rgb(255 0 0)',
        radius: '8px',
        padding: '10px 14px',
      },
      tabs: { changes: { enabled: false }, overview: { enabled: true } },
    })
  })

  it('合法边界值可通过（440/960、320/800、320/1280、240/480、28/64）', () => {
    const { config, warnings } = resolveUiConfig({
      rightPanel: {
        width: { default: 440, min: 320, reservedMain: 1280, narrow: 480 },
        tabBar: { height: 64 },
      },
    })
    expect(warnings).toEqual([])
    expect(config.rightPanel.width).toEqual({
      default: 440, min: 320, reservedMain: 1280, narrow: 480,
    })
    expect(config.rightPanel.tabBar.height).toBe(64)

    const upper = resolveUiConfig({
      rightPanel: { width: { default: 960, min: 800 }, tabBar: { height: 28 } },
    })
    expect(upper.warnings).toEqual([])
    expect(upper.config.rightPanel.width.default).toBe(960)
    expect(upper.config.rightPanel.width.min).toBe(800)
    expect(upper.config.rightPanel.tabBar.height).toBe(28)
  })

  it('数值越界（高于上限 / 低于下限）逐字段回退默认并告警', () => {
    const { config, warnings } = resolveUiConfig({
      rightPanel: {
        width: { default: 961, min: 319, reservedMain: 1281, narrow: 200 },
        tabBar: { height: 27 },
      },
    })
    expect(config.rightPanel.width).toEqual({
      default: 640, min: 440, reservedMain: 460, narrow: 320,
    })
    expect(config.rightPanel.tabBar.height).toBe(40)
    for (const key of [
      'rightPanel.width.default',
      'rightPanel.width.min',
      'rightPanel.width.reservedMain',
      'rightPanel.width.narrow',
      'rightPanel.tabBar.height',
    ]) {
      expect(warnings.some((w) => w.includes(key))).toBe(true)
    }
  })

  it('非有限数字回退默认并告警', () => {
    const { config, warnings } = resolveUiConfig({
      rightPanel: {
        width: { default: Number.NaN, reservedMain: Number.POSITIVE_INFINITY },
        tabBar: { height: Number.NEGATIVE_INFINITY },
      },
    })
    expect(config.rightPanel.width.default).toBe(640)
    expect(config.rightPanel.width.reservedMain).toBe(460)
    expect(config.rightPanel.tabBar.height).toBe(40)
    expect(warnings.some((w) => w.includes('rightPanel.width.default'))).toBe(true)
    expect(warnings.some((w) => w.includes('rightPanel.width.reservedMain'))).toBe(true)
    expect(warnings.some((w) => w.includes('rightPanel.tabBar.height'))).toBe(true)
  })

  it('类型错逐字段回退默认并告警（布尔 / 数值 / 颜色 / CSS）', () => {
    const { config, warnings } = resolveUiConfig({
      rightPanel: {
        openByDefault: 'yes',
        width: { default: '640', min: 900, reservedMain: true, narrow: [] },
        tabBar: { height: '40', maximizable: 0, showAddMenu: 'true' },
        style: {
          background: 'not-a-color',
          borderColor: 123,
          radius: 'banana',
          padding: '12px; color: red',
        },
        tabs: { changes: { enabled: 'no' }, overview: { enabled: 1 } },
      },
    })
    expect(config.rightPanel).toEqual(DEFAULT_UI_CONFIG.rightPanel)
    for (const key of [
      'rightPanel.openByDefault',
      'rightPanel.width.default',
      'rightPanel.width.min',
      'rightPanel.width.reservedMain',
      'rightPanel.width.narrow',
      'rightPanel.tabBar.height',
      'rightPanel.tabBar.maximizable',
      'rightPanel.tabBar.showAddMenu',
      'rightPanel.style.background',
      'rightPanel.style.borderColor',
      'rightPanel.style.radius',
      'rightPanel.style.padding',
      'rightPanel.tabs.changes.enabled',
      'rightPanel.tabs.overview.enabled',
    ]) {
      expect(warnings.some((w) => w.includes(key)), key).toBe(true)
    }
  })

  it('未知 rightPanel 字段告警并忽略', () => {
    const { config, warnings } = resolveUiConfig({
      rightPanel: {
        unknownField: true,
        width: { mystery: 1 },
        tabs: { mystery: { enabled: true } },
      },
    })
    expect(config.rightPanel).toEqual(DEFAULT_UI_CONFIG.rightPanel)
    expect(warnings.some((w) => w.includes('rightPanel.unknownField'))).toBe(true)
    expect(warnings.some((w) => w.includes('rightPanel.width.mystery'))).toBe(true)
    expect(warnings.some((w) => w.includes('rightPanel.tabs.mystery'))).toBe(true)
  })

  it('width.default < width.min 时回退默认宽度 640 / 最小宽度 440 并告警', () => {
    const { config, warnings } = resolveUiConfig({
      rightPanel: { width: { default: 440, min: 500 } },
    })
    expect(config.rightPanel.width.default).toBe(640)
    expect(config.rightPanel.width.min).toBe(440)
    expect(
      warnings.some((w) => w.includes('rightPanel.width.default') && w.includes('rightPanel.width.min')),
    ).toBe(true)
  })
})

/**
 * 界面样式配置（配置文件 + 代码内默认值）。
 *
 * 流程：
 *   后端 GET /api/system/ui-config 读取 ~/.agentnodes/ui-config.json 原始 JSON
 *   → 本模块用 DEFAULT_UI_CONFIG 做 schema 白名单合并 + 校验 + 缺省兜底
 *   → 订阅方（theme store 等）拿到最终生效配置。
 *
 * 约定：
 * - 只写需要覆盖的字段；缺字段 / null / 空字符串 = 使用代码内默认值。
 * - 字段类型不匹配、枚举非法、颜色非法、不安全 CSS 字符串 = 仅该字段回退默认值，
 *   兄弟字段仍生效；未知字段忽略并记入 warnings（防止拼写错误静默失效）。
 * - 默认值只存在本文件一处；后端不缓存、不合并默认值。
 */

export type ThemeSetting = 'dark' | 'light' | 'system'
export type ToolVisibility = 'compact' | 'balanced' | 'detailed'
export type DensitySetting = 'compact' | 'comfortable' | 'spacious'
export type FontSizeSetting = 'small' | 'medium' | 'large'
export type ChatLayoutSetting = 'bubble' | 'flat'

export interface UiConfig {
  version: number
  theme: {
    defaultMode: ThemeSetting
  }
  /** 批 5：外观默认值（密度档位 / 字号档位）；用户显式选择仍优先。 */
  appearance: {
    density: DensitySetting
    fontSize: FontSizeSetting
  }
  /** 批 5：聊天布局默认值（气泡式 / 扁平式）；用户显式选择仍优先。 */
  chat: {
    layout: ChatLayoutSetting
  }
  /** 批 2：新右栏配置底座（几何 / 样式 / 页签开关；批 3 组件消费）。 */
  rightPanel: {
    openByDefault: boolean
    width: {
      /** 默认宽度（px） */
      default: number
      /** 最小宽度（px） */
      min: number
      /** 主列预留宽度（px） */
      reservedMain: number
      /** 窄屏覆盖层上限（px） */
      narrow: number
    }
    tabBar: {
      height: number
      maximizable: boolean
      showAddMenu: boolean
    }
    style: {
      background: string
      borderColor: string
      radius: string
      padding: string
    }
    tabs: {
      changes: { enabled: boolean }
      overview: { enabled: boolean }
    }
  }
  /** A-03：会话列表状态点与运行中只读态（仅配置文件，默认开启）。 */
  sessionList: {
    statusBadge: {
      enabled: boolean
    }
    lockedReadOnly: boolean
  }
  /** A-04：生成中排队消息的可编辑/删除（仅配置文件，默认开启）。 */
  composer: {
    queue: {
      editable: boolean
    }
  }
  /** A-05：变更卡只读入口与行数统计（行内评论回传不在 A 做，默认关闭）。 */
  changeSet: {
    card: {
      showLineCounts: boolean
    }
    inlineComment: {
      enabled: boolean
    }
  }
  bubbles: {
    assistant: {
      enabled: boolean
      background: string
      borderColor: string
      borderRadius: string
      paddingX: string
      paddingY: string
      maxWidth: string
    }
    user: {
      enabled: boolean
      background: string
      borderColor: string
      borderRadius: string
      paddingX: string
      paddingY: string
      maxWidth: string
    }
  }
  /** A-01：工具调用摘要行与失败/待审批默认展开（全量默认值，不含设置页开关）。 */
  toolCalls: {
    summaryLine: boolean
    expandOnFailure: boolean
    expandOnPending: boolean
  }
  /** A-02：密度三档同时映射到工具活动可见度（Compact / Balanced / Detailed）。 */
  density: {
    toolVisibility: {
      compact: ToolVisibility
      comfortable: ToolVisibility
      spacious: ToolVisibility
    }
  }
  overlays: {
    toast: {
      successBg: string
      errorBg: string
      warningBg: string
      infoBg: string
      successBorder: string
      errorBorder: string
      warningBorder: string
      infoBorder: string
    }
    permissionDialog: {
      scrim: string
      background: string
      borderColor: string
      borderRadius: string
      shadow: string
    }
  }
  interaction: {
    focusRing: {
      color: string
      width: string
      offset: string
    }
  }
}

/** 代码内唯一默认配置；字段常量命名与 ui-config.json 一致。 */
export const DEFAULT_UI_CONFIG: UiConfig = {
  version: 1,
  theme: {
    defaultMode: 'dark',
  },
  appearance: {
    density: 'comfortable',
    fontSize: 'medium',
  },
  chat: {
    layout: 'bubble',
  },
  rightPanel: {
    openByDefault: true,
    width: {
      default: 640,
      min: 440,
      reservedMain: 460,
      narrow: 320,
    },
    tabBar: {
      height: 40,
      maximizable: true,
      showAddMenu: true,
    },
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
  },
  sessionList: {
    statusBadge: {
      enabled: true,
    },
    lockedReadOnly: true,
  },
  composer: {
    queue: {
      editable: true,
    },
  },
  changeSet: {
    card: {
      showLineCounts: true,
    },
    inlineComment: {
      enabled: false,
    },
  },
  bubbles: {
    assistant: {
      enabled: true,
      background: 'var(--surface)',
      borderColor: 'var(--border-subtle)',
      borderRadius: '16px',
      paddingX: 'var(--bubble-x, 16px)',
      paddingY: 'var(--bubble-y, 10px)',
      maxWidth: '100%',
    },
    user: {
      enabled: true,
      background: 'var(--bubble-user-bg)',
      borderColor: 'var(--bubble-user-border)',
      borderRadius: '16px 16px 6px 16px',
      paddingX: 'var(--bubble-x, 16px)',
      paddingY: 'var(--bubble-y, 10px)',
      maxWidth: '70%',
    },
  },
  toolCalls: {
    summaryLine: true,
    expandOnFailure: true,
    expandOnPending: true,
  },
  density: {
    toolVisibility: {
      compact: 'compact',
      comfortable: 'balanced',
      spacious: 'detailed',
    },
  },
  overlays: {
    toast: {
      successBg: 'var(--toast-success-bg)',
      errorBg: 'var(--toast-error-bg)',
      warningBg: 'var(--toast-warning-bg)',
      infoBg: 'var(--toast-info-bg)',
      successBorder: 'var(--success-border)',
      errorBorder: 'var(--danger-border)',
      warningBorder: 'var(--warning-border)',
      infoBorder: 'var(--info-border)',
    },
    permissionDialog: {
      scrim: 'var(--scrim)',
      background: 'var(--surface-overlay)',
      borderColor: 'var(--warning-border)',
      borderRadius: '12px',
      shadow: 'var(--shadow-overlay)',
    },
  },
  interaction: {
    focusRing: {
      color: 'var(--focus-ring)',
      width: '2px',
      offset: '2px',
    },
  },
}

const TOOL_VISIBILITY_VALUES: readonly string[] = ['compact', 'balanced', 'detailed']

const DENSITY_VALUES: readonly string[] = ['compact', 'comfortable', 'spacious']
const FONT_SIZE_VALUES: readonly string[] = ['small', 'medium', 'large']
const CHAT_LAYOUT_VALUES: readonly string[] = ['bubble', 'flat']

const ENUMS: Record<string, readonly string[]> = {
  'theme.defaultMode': ['dark', 'light', 'system'],
  'appearance.density': DENSITY_VALUES,
  'appearance.fontSize': FONT_SIZE_VALUES,
  'chat.layout': CHAT_LAYOUT_VALUES,
  'density.toolVisibility.compact': TOOL_VISIBILITY_VALUES,
  'density.toolVisibility.comfortable': TOOL_VISIBILITY_VALUES,
  'density.toolVisibility.spacious': TOOL_VISIBILITY_VALUES,
}

const COLOR_PATHS = new Set<string>([
  'bubbles.assistant.background',
  'bubbles.assistant.borderColor',
  'bubbles.user.background',
  'bubbles.user.borderColor',
  'overlays.toast.successBg',
  'overlays.toast.errorBg',
  'overlays.toast.warningBg',
  'overlays.toast.infoBg',
  'overlays.toast.successBorder',
  'overlays.toast.errorBorder',
  'overlays.toast.warningBorder',
  'overlays.toast.infoBorder',
  'overlays.permissionDialog.scrim',
  'overlays.permissionDialog.background',
  'overlays.permissionDialog.borderColor',
  'interaction.focusRing.color',
  'rightPanel.style.background',
  'rightPanel.style.borderColor',
])

/** 批 4：CSS 值字段 → 对应 CSS 属性（用 CSS.supports 校验，非法值回退默认值） */
const CSS_VALUE_PATHS: Record<string, string> = {
  'bubbles.assistant.borderRadius': 'border-radius',
  'bubbles.assistant.paddingX': 'padding',
  'bubbles.assistant.paddingY': 'padding',
  'bubbles.assistant.maxWidth': 'max-width',
  'bubbles.user.borderRadius': 'border-radius',
  'bubbles.user.paddingX': 'padding',
  'bubbles.user.paddingY': 'padding',
  'bubbles.user.maxWidth': 'max-width',
  'overlays.permissionDialog.borderRadius': 'border-radius',
  'overlays.permissionDialog.shadow': 'box-shadow',
  'interaction.focusRing.width': 'outline-width',
  'interaction.focusRing.offset': 'outline-offset',
  'rightPanel.style.radius': 'border-radius',
  'rightPanel.style.padding': 'padding',
}

/** 批 2：数值字段的合法区间（非有限数或越界 → warning + 回退默认值）。 */
const NUMBER_RANGES: Record<string, { min: number; max: number }> = {
  'rightPanel.width.default': { min: 440, max: 960 },
  'rightPanel.width.min': { min: 320, max: 800 },
  'rightPanel.width.reservedMain': { min: 320, max: 1280 },
  'rightPanel.width.narrow': { min: 240, max: 480 },
  'rightPanel.tabBar.height': { min: 28, max: 64 },
}

function deepClone<T>(value: T): T {
  if (value === null || typeof value !== 'object') return value
  if (Array.isArray(value)) return value.map((item) => deepClone(item)) as unknown as T
  const out: Record<string, unknown> = {}
  for (const key of Object.keys(value as Record<string, unknown>)) {
    if (key === '__proto__' || key === 'constructor' || key === 'prototype') continue
    out[key] = deepClone((value as Record<string, unknown>)[key])
  }
  return out as T
}

function isPlainObject(value: unknown): value is Record<string, unknown> {
  return !!value && typeof value === 'object' && !Array.isArray(value)
}

function describe(value: unknown): string {
  if (value === null) return 'null'
  if (Array.isArray(value)) return 'array'
  return typeof value
}

/** 不安全或明显非法的 CSS 字符串拦截（配置值会进 CSS 变量/内联样式）。 */
function isSafeCssValue(value: string): boolean {
  const s = value.trim()
  if (!s || s.length > 300) return false
  if (/[;{}\r\n<>]/.test(s)) return false
  if (s.includes('/*') || s.includes('*/')) return false
  return true
}

function cssSupportsColor(s: string): boolean | null {
  try {
    if (typeof CSS !== 'undefined' && CSS && typeof CSS.supports === 'function') {
      return CSS.supports('color', s)
    }
  } catch {
    // ignore
  }
  return null
}

function isValidCssColor(value: string): boolean {
  const s = value.trim()
  if (!isSafeCssValue(s)) return false
  if (s.startsWith('var(')) {
    return /^var\(\s*--[\w-]+\s*(?:,\s*[^;{}]+)?\)$/.test(s)
  }
  const supported = cssSupportsColor(s)
  if (supported !== null) return supported
  return (
    /^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{4}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})$/.test(s) ||
    /^(?:rgb|rgba|hsl|hsla|oklch|oklab|lab|lch|color|color-mix)\([^;{}]+\)$/i.test(s) ||
    /^(?:transparent|currentColor|white|black|inherit|initial|unset)$/i.test(s)
  )
}

function cssSupportsProperty(property: string, value: string): boolean | null {
  try {
    if (typeof CSS !== 'undefined' && CSS && typeof CSS.supports === 'function') {
      return CSS.supports(property, value)
    }
  } catch {
    // ignore
  }
  return null
}

/** 无 CSS.supports 环境（如 jsdom）下的保守 CSS 值语法兜底。 */
function isPlausibleCssValue(property: string, value: string): boolean {
  const s = value.trim()
  if (!s) return false
  if (/^var\(\s*--[\w-]+\s*(?:,\s*[^;{}]+)?\)$/.test(s)) return true
  const isFunc = /^(?:calc|min|max|clamp)\([^;{}]+\)$/i
  if (isFunc.test(s)) return true
  const lengthRe = /^(?:0|[+-]?(?:\d+\.?\d*|\.\d+)(?:px|rem|em|%|vw|vh|vmin|vmax|ch|ex|pt|cm|mm|in))$/i
  const isLengthOrFunc = (v: string) => lengthRe.test(v) || isFunc.test(v)
  if (property === 'max-width') {
    if (/^(?:none|min-content|max-content|fit-content)$/i.test(s)) return true
    return isLengthOrFunc(s)
  }
  if (property === 'border-radius') {
    const parts = s.split(/[\s/]+/).filter(Boolean)
    return parts.length > 0 && parts.length <= 8 && parts.every((p) => isLengthOrFunc(p))
  }
  if (property === 'padding') {
    const parts = s.split(/\s+/).filter(Boolean)
    return parts.length > 0 && parts.length <= 4 && parts.every((p) => isLengthOrFunc(p))
  }
  if (property === 'outline-width') {
    return isLengthOrFunc(s) || /^(?:thin|medium|thick)$/i.test(s)
  }
  if (property === 'outline-offset') {
    return isLengthOrFunc(s)
  }
  if (property === 'box-shadow') {
    if (/^none$/i.test(s)) return true
    // 允许 var/calc/rgb 颜色与长度；拒绝无任何长度/变量的裸单词（如 banana）
    return (/\d(?:\.\d+)?(?:px|rem|em|%|vw|vh)|(?:^|\s)0(?:\s|$)|var\(|calc\(/i.test(s))
  }
  return true
}

function isValidCssPropertyValue(property: string, value: string): boolean {
  const s = value.trim()
  if (!isSafeCssValue(s)) return false
  const supported = cssSupportsProperty(property, s)
  if (supported !== null) return supported
  return isPlausibleCssValue(property, s)
}

export interface ConfigValidationOptions {
  /** 路径 → 合法枚举值（如 theme.defaultMode） */
  enums?: Record<string, readonly string[]>
  /** 需要按 CSS 颜色校验的路径集合 */
  colorPaths?: Iterable<string>
  /** 需要按 CSS 属性值校验的路径 → CSS 属性名集合（批 4） */
  cssValuePaths?: Record<string, string>
  /** 数值字段 → 合法区间（批 2；越界回退默认值） */
  numberRanges?: Record<string, { min: number; max: number }>
}

function mergeValue(
  def: unknown,
  raw: unknown,
  path: string,
  warnings: string[],
  enums: Record<string, readonly string[]>,
  colorPaths: Set<string>,
  cssValuePaths: Record<string, string>,
  numberRanges: Record<string, { min: number; max: number }>,
): unknown {
  if (isPlainObject(def)) {
    const out: Record<string, unknown> = {}
    for (const key of Object.keys(def)) {
      out[key] = deepClone((def as Record<string, unknown>)[key])
    }
    // 缺字段 / null / 空串 = 使用默认值（整段）
    if (raw === undefined || raw === null || raw === '') return out
    if (!isPlainObject(raw)) {
      warnings.push(`${path || 'root'}: 期望对象，收到 ${describe(raw)}，已回退默认值`)
      return out
    }
    for (const key of Object.keys(raw)) {
      if (key === '__proto__' || key === 'constructor' || key === 'prototype') continue
      if (!Object.prototype.hasOwnProperty.call(def, key)) {
        warnings.push(`${path ? path + '.' : ''}${key}: 未知字段，已忽略`)
        continue
      }
      out[key] = mergeValue(
        (def as Record<string, unknown>)[key],
        raw[key],
        path ? `${path}.${key}` : key,
        warnings,
        enums,
        colorPaths,
        cssValuePaths,
        numberRanges,
      )
    }
    return out
  }

  // 原始类型字段：undefined / null / 空串 → 默认
  if (raw === undefined || raw === null || raw === '') return deepClone(def)
  const label = path || 'value'

  if (typeof def === 'boolean') {
    if (typeof raw === 'boolean') return raw
    warnings.push(`${label}: 期望布尔值，收到 ${describe(raw)}，已回退默认值`)
    return def
  }

  if (typeof def === 'number') {
    if (typeof raw === 'number') {
      if (!Number.isFinite(raw)) {
        warnings.push(`${label}: 不是有限数字，收到 ${String(raw)}，已回退默认值`)
        return def
      }
      if (path === 'version' && (!Number.isInteger(raw) || raw < 1)) {
        warnings.push(`${label}: 期望正整数，收到 ${String(raw)}，已回退默认值`)
        return def
      }
      const range = numberRanges[path]
      if (range && (raw < range.min || raw > range.max)) {
        warnings.push(`${label}: 超出允许区间 ${range.min}–${range.max}，收到 ${String(raw)}，已回退默认值`)
        return def
      }
      return raw
    }
    warnings.push(`${label}: 期望数字，收到 ${describe(raw)}，已回退默认值`)
    return def
  }

  if (typeof def === 'string') {
    if (typeof raw !== 'string') {
      warnings.push(`${label}: 期望字符串，收到 ${describe(raw)}，已回退默认值`)
      return def
    }
    const s = raw.trim()
    if (!s) return def
    const allowed = enums[path]
    if (allowed) {
      if (allowed.includes(s)) return s
      warnings.push(`${label}: 仅支持 ${allowed.join(' / ')}，收到 "${s}"，已回退默认值`)
      return def
    }
    if (colorPaths.has(path)) {
      if (isValidCssColor(s)) return s
      warnings.push(`${label}: 不是合法 CSS 颜色值 "${s}"，已回退默认值`)
      return def
    }
    if (!isSafeCssValue(s)) {
      warnings.push(`${label}: CSS 值不安全或过长，已回退默认值`)
      return def
    }
    const cssProp = cssValuePaths[path]
    if (cssProp) {
      if (isValidCssPropertyValue(cssProp, s)) return s
      warnings.push(`${label}: 不是合法的 CSS ${cssProp} 值 "${s}"，已回退默认值`)
      return def
    }
    return s
  }

  return deepClone(def)
}

/**
 * 通用纯函数：把任意来源 JSON 与任意默认 schema 合并（供界面 A / 界面 B 复用）。
 * 只认 defaults 里的键；缺省/删除回默认；非法值逐字段回默认；永不抛错。
 */
export function resolveConfigWithDefaults<T>(
  defaults: T,
  raw: unknown,
  options: ConfigValidationOptions = {},
): { config: T; warnings: string[] } {
  const warnings: string[] = []
  if (raw !== undefined && raw !== null && raw !== '' && !isPlainObject(raw)) {
    warnings.push(`root: 期望 JSON 对象，收到 ${describe(raw)}，已回退全部默认值`)
  }
  const enums = options.enums ?? {}
  const colorPaths = new Set(options.colorPaths ?? [])
  const cssValuePaths = options.cssValuePaths ?? {}
  const numberRanges = options.numberRanges ?? {}
  const config = mergeValue(defaults, raw, '', warnings, enums, colorPaths, cssValuePaths, numberRanges) as T
  return { config, warnings }
}

/** 纯函数：把任意来源 JSON 与界面 A 默认值合并；永不抛错。 */
export function resolveUiConfig(raw: unknown): { config: UiConfig; warnings: string[] } {
  const { config, warnings } = resolveConfigWithDefaults(DEFAULT_UI_CONFIG, raw, {
    enums: ENUMS,
    colorPaths: COLOR_PATHS,
    cssValuePaths: CSS_VALUE_PATHS,
    numberRanges: NUMBER_RANGES,
  })
  // 批 2：跨字段约束 —— width.default 必须 ≥ width.min；冲突时回退默认宽度 640 / 最小宽度 440。
  if (config.rightPanel.width.default < config.rightPanel.width.min) {
    warnings.push(
      `rightPanel.width.default: default(${config.rightPanel.width.default}) < rightPanel.width.min(${config.rightPanel.width.min})，已回退默认宽度 ${DEFAULT_UI_CONFIG.rightPanel.width.default} / 最小宽度 ${DEFAULT_UI_CONFIG.rightPanel.width.min}`,
    )
    config.rightPanel.width.default = DEFAULT_UI_CONFIG.rightPanel.width.default
    config.rightPanel.width.min = DEFAULT_UI_CONFIG.rightPanel.width.min
  }
  return { config, warnings }
}

function deepFreeze<T>(value: T): T {
  if (value && typeof value === 'object') {
    Object.freeze(value)
    for (const child of Object.values(value as Record<string, unknown>)) deepFreeze(child)
  }
  return value
}

let currentConfig: UiConfig = deepFreeze(deepClone(DEFAULT_UI_CONFIG))
let currentWarnings: readonly string[] = []
const listeners = new Set<(config: UiConfig) => void>()

/** 当前生效配置（只读冻结对象）；未加载/加载失败时即代码内默认值。 */
export function getUiConfig(): UiConfig {
  return currentConfig
}

/** 最近一次解析的告警（未知字段、非法值回退等），便于用户排查配置。 */
export function getUiConfigWarnings(): readonly string[] {
  return currentWarnings
}

/** 订阅配置生效事件；返回取消订阅函数。 */
export function subscribeUiConfig(listener: (config: UiConfig) => void): () => void {
  listeners.add(listener)
  return () => {
    listeners.delete(listener)
  }
}

/** 应用原始配置（解析 + 校验 + 默认兜底），通知订阅者并返回生效配置。 */
export function applyUiConfig(raw: unknown): UiConfig {
  const { config, warnings } = resolveUiConfig(raw)
  currentConfig = deepFreeze(config)
  currentWarnings = warnings
  if (warnings.length > 0) {
    console.warn('[ui-config] 配置存在问题，已按字段回退默认值：\n' + warnings.join('\n'))
  }
  for (const listener of Array.from(listeners)) {
    try {
      listener(currentConfig)
    } catch {
      // 订阅方异常不应拖垮配置加载
    }
  }
  return currentConfig
}

/**
 * 从后端加载配置；失败时保留当前配置（初始为默认值）并记录告警。
 * fetcher 由调用方注入（main.tsx 传入 api.get），便于测试与界面 B 复用。
 */
export async function loadUiConfig(
  fetcher: () => Promise<unknown>,
): Promise<UiConfig> {
  try {
    const raw = await fetcher()
    return applyUiConfig(raw)
  } catch (error) {
    const reason = error instanceof Error ? error.message : String(error)
    currentWarnings = [`ui-config: 加载失败，保持当前配置（${reason}）`]
    console.warn(`[ui-config] ${currentWarnings[0]}`)
    return currentConfig
  }
}

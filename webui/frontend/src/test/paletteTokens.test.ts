// 配色统一 · 阶段 1（设计 2026-11-26）：中性色语义 token 必须存在。
// globals.css 双主题定义变量 → tailwind.config 映射为语义类。
// 组件迁移（阶段 2）依赖这些类名，此测试是契约锚点。

import { describe, it, expect } from 'vitest'
import { readFileSync, readdirSync, statSync } from 'node:fs'
import { relative, resolve } from 'node:path'

const cssPath = resolve(__dirname, '../../src/styles/globals.css')
const twPath = resolve(__dirname, '../../tailwind.config.js')
const composerPath = resolve(__dirname, '../../src/components/chat/Composer.tsx')
const statusBarPath = resolve(__dirname, '../../src/components/chat/ComposerStatusBar.tsx')
const chatUiConfigPath = resolve(__dirname, '../../public/chat-ui-config.json')
const assistantMessagePath = resolve(__dirname, '../../src/components/chat/AssistantMessage.tsx')
const traceViewerPath = resolve(__dirname, '../../src/components/chat/TraceViewer.tsx')
const indexHtmlPath = resolve(__dirname, '../../index.html')
const toolCallBlockPath = resolve(__dirname, '../../src/components/chat/ToolCallBlock.tsx')

const css = readFileSync(cssPath, 'utf-8')
const tw = readFileSync(twPath, 'utf-8')
const composer = readFileSync(composerPath, 'utf-8')
const statusBar = readFileSync(statusBarPath, 'utf-8')
const chatUiConfig = JSON.parse(readFileSync(chatUiConfigPath, 'utf-8'))
const assistantMessage = readFileSync(assistantMessagePath, 'utf-8')
const traceViewer = readFileSync(traceViewerPath, 'utf-8')
const indexHtml = readFileSync(indexHtmlPath, 'utf-8')
const toolCallBlock = readFileSync(toolCallBlockPath, 'utf-8')

// 批 7 补漏：原生色扫描必须覆盖 placeholder-*（旧式）、ring-offset-*、shadow-* 前缀，
// 以及带变体的 placeholder:text-slate-500 形式，避免 0 残留的假阴性。
const NATIVE_PALETTE_CLASS_RE = /(?<![\w-])(?:(?:hover|focus|active|disabled|group-hover|dark|placeholder|focus-visible):)*!?(?:bg|text|border|ring-offset|ring|divide|from|via|to|fill|stroke|outline|decoration|placeholder|shadow)-(?:slate|gray|zinc|neutral|stone|white|black|red|rose|pink|orange|amber|yellow|lime|green|emerald|teal|cyan|sky|blue|indigo|violet|purple|fuchsia)(?:-\d+)?(?:\/\d+)?/g

// §9 批 7：语义角色 → 色族（槽命名用：--<role>-<family>-<shade>-rgb）。
// 配置按色族独立控制，保留 red 错误红 / rose 玫瑰红 的色相区分。
const ROLE_FAMILIES: Record<string, string[]> = {
  success: ['emerald', 'green'],
  danger: ['rose', 'red', 'pink'],
  info: ['sky', 'cyan', 'teal'],
  thinking: ['indigo', 'violet', 'purple', 'fuchsia'],
  warning: ['orange', 'amber', 'yellow'],
}
const ALL_FAMILIES = Object.values(ROLE_FAMILIES).flat()
const SHADES = [50, 100, 200, 300, 400, 500, 600, 700, 800, 900, 950]

// 从 CSS 抽取指定主题块的变量名集合
function varsOf(themeBlock: string): Set<string> {
  const start = css.indexOf(`[data-theme='${themeBlock}']`)
  const next = css.indexOf('[data-theme=', start + 1)
  const block = css.slice(start, next === -1 ? css.length : next)
  return new Set([...block.matchAll(/--[\w-]+(?=\s*:)/g)].map((m) => m[0]))
}

describe('semantic color tokens (stage 1 of palette unification)', () => {
  it('defines surface tokens in both dark and light themes', () => {
    for (const theme of ['dark', 'light'] as const) {
      const vars = varsOf(theme)
      expect(vars.has('--surface'), `${theme} --surface`).toBe(true)
      expect(vars.has('--surface-raised'), `${theme} --surface-raised`).toBe(true)
    }
  })

  it('defines text hierarchy tokens in both themes', () => {
    for (const theme of ['dark', 'light'] as const) {
      const vars = varsOf(theme)
      expect(vars.has('--foreground'), `${theme} --foreground`).toBe(true)
      expect(vars.has('--text-secondary'), `${theme} --text-secondary`).toBe(true)
      expect(vars.has('--muted-foreground'), `${theme} --muted-foreground`).toBe(true)
    }
  })

  it('defines border strength tokens in both themes', () => {
    for (const theme of ['dark', 'light'] as const) {
      const vars = varsOf(theme)
      expect(vars.has('--border'), `${theme} --border`).toBe(true)
      expect(vars.has('--border-strong'), `${theme} --border-strong`).toBe(true)
    }
  })

  it('suppresses transitions while theme switching (first frame uses new theme colors)', () => {
    expect(css).toMatch(/html\[data-theme-switching='true'\][\s\S]*?transition:\s*none\s*!important/)
  })

  it('uses --warning-foreground directly and removes the transition-era aliases (批 5)', () => {
    for (const theme of ['dark', 'light'] as const) {
      expect(varsOf(theme).has('--warning-fg'), `${theme} --warning-fg`).toBe(false)
    }
    // §2.10 六行旧名别名（7 个变量名）全部删除，消费点改指新名。
    for (const legacy of [
      '--card', '--popover', '--input', '--surface-solid',
      '--warning-fg', '--shadow-composer-soft', '--ease-smooth',
    ]) {
      const decl = new RegExp(`${legacy}(?![A-Za-z0-9_-])\\s*:`)
      expect(css, `globals.css 仍声明旧变量 ${legacy}`).not.toMatch(decl)
    }
    expect(css).not.toMatch(/\.badge-awaiting[^}]*color:\s*var\(--warning-fg\)/)
    expect(css).toMatch(/\.badge-awaiting[^}]*color:\s*var\(--warning-foreground\)/)
    expect(css).toMatch(/\.shadow-composer\s*\{\s*box-shadow:\s*var\(--shadow-composer\)/)
  })

  it('maps surface/text/border semantic classes in tailwind config (A0: correct keys + alpha channels)', () => {
    // A0（2026-12-28）：键名对齐真实类名，颜色走 -rgb/-alpha 通道。
    expect(tw).toMatch(/background:\s*'rgb\(var\(--background-rgb\) \/ <alpha-value>\)'/)
    expect(tw).toMatch(/foreground:\s*'rgb\(var\(--foreground-rgb\) \/ <alpha-value>\)'/)
    expect(tw).toMatch(/surface:\s*\{[\s\S]*?DEFAULT:\s*'rgb\(var\(--surface-rgb\) \/ calc\(var\(--surface-alpha\) \* <alpha-value>\)\)'/)
    expect(tw).toMatch(/surface:\s*\{[\s\S]*?raised:\s*'rgb\(var\(--surface-raised-rgb\) \/ calc\(var\(--surface-raised-alpha\) \* <alpha-value>\)\)'/)
    expect(tw).toMatch(/strong:\s*'rgb\(var\(--border-strong-rgb\) \/ calc\(var\(--border-strong-alpha\) \* <alpha-value>\)\)'/)
    expect(tw).toMatch(/subtle:\s*'rgb\(var\(--border-subtle-rgb\) \/ calc\(var\(--border-subtle-alpha\) \* <alpha-value>\)\)'/)
    expect(tw).toMatch(/secondary:\s*'rgb\(var\(--text-secondary-rgb\) \/ <alpha-value>\)'/)
    expect(tw).toMatch(/muted:\s*\{[\s\S]*?foreground:\s*'rgb\(var\(--muted-foreground-rgb\) \/ <alpha-value>\)'/)
    // text-muted 按项目实际语义指向 muted-foreground；旧错键不再存在
    expect(tw).toMatch(/textColor:\s*\{[\s\S]*?muted:\s*'rgb\(var\(--muted-foreground-rgb\) \/ <alpha-value>\)'/)
    expect(tw).not.toMatch(/'text-secondary':/)
    expect(tw).not.toMatch(/'border-strong':/)
    expect(tw).not.toMatch(/'border-subtle':/)
  })

  it('declares RGB/alpha companion channels for semantic tokens in both themes', () => {
    const required = [
      '--background-rgb', '--foreground-rgb', '--surface-rgb', '--surface-alpha',
      '--surface-raised-rgb', '--surface-raised-alpha', '--surface-overlay-rgb', '--surface-overlay-alpha',
      '--muted-rgb', '--muted-alpha', '--muted-foreground-rgb',
      '--text-secondary-rgb', '--border-rgb', '--border-alpha',
      '--border-strong-rgb', '--border-strong-alpha', '--border-subtle-rgb', '--border-subtle-alpha',
      '--primary-rgb', '--accent-solid-rgb', '--on-accent-rgb',
      '--warning-rgb', '--warning-foreground-rgb', '--success-rgb', '--success-fg-rgb',
      '--danger-rgb', '--danger-fg-rgb', '--thinking-rgb', '--thinking-fg-rgb', '--info-rgb', '--info-fg-rgb',
    ]
    for (const theme of ['dark', 'light'] as const) {
      const vars = varsOf(theme)
      for (const token of required) {
        expect(vars.has(token), `${theme} ${token}`).toBe(true)
      }
    }
  })

  it('derives the primary numeric ladder from RGB CSS variables (not hardcoded sky)', () => {
    // 阶段 1 关键一致性修复：primary 色板曾是写死的 sky 蓝（写死在 config），
    // 与 --primary（dark 白 / light 深灰）矛盾。A0 起改为 -rgb 通道，支持 /NN。
    for (const shade of [50, 100, 200, 300, 400, 500, 600, 700, 800, 900, 950]) {
      expect(
        tw,
        `primary-${shade}`,
      ).toMatch(new RegExp(`${shade}:\\s*'rgb\\(var\\(--primary-${shade}-rgb\\) / <alpha-value>\\)'`))
    }
    expect(tw).toMatch(/DEFAULT:\s*'rgb\(var\(--primary-rgb\) \/ <alpha-value>\)'/)
  })

  it('defines --primary-50..950 in both themes', () => {
    for (const theme of ['dark', 'light'] as const) {
      const vars = varsOf(theme)
      for (const shade of [50, 100, 200, 300, 400, 500, 600, 700, 800, 900, 950]) {
        expect(vars.has(`--primary-${shade}`), `${theme} --primary-${shade}`).toBe(true)
      }
    }
  })

  it('§9 深评估: Tailwind 原生色族改指 RGB 通道变量（theme.json 可控）', () => {
    // 323 处 text-/bg-/border-emerald|rose|sky|violet|... 此前走 Tailwind 内置
    // 硬编码色板 → 不受 theme.json 控制。改为 rgb(var(--x-NN-rgb) / <alpha-value>)，
    // 组件零改动，且 /NN 透明度修饰符原生可用。
    // §9 批 7 起：每个色族指向自己的「角色+族」语义槽。
    const families = ['emerald', 'red', 'rose', 'violet', 'purple', 'amber', 'orange',
      'yellow', 'lime', 'green', 'teal', 'cyan', 'sky', 'indigo', 'fuchsia', 'pink']
    for (const fam of families) {
      // §9 批 7 起：角色族指向自己的「角色+族」语义槽；
      // 未归入角色的族（lime/blue）仍指向自身材质。
      const slot = ALL_FAMILIES.includes(fam)
      const target = slot ? `[a-z]+-${fam}` : fam
      expect(tw, `${fam} 族未映射`).toMatch(
        new RegExp(`${fam}:\\s*\\{[\\s\\S]*?\\d+:\\s*'rgb\\(var\\(--${target}-\\d+-rgb\\) / <alpha-value>\\)'`),
      )
    }
  })

  it('§9 深评估: 色族通道变量在双主题都声明', () => {
    for (const theme of ['dark', 'light'] as const) {
      const vars = varsOf(theme)
      for (const [fam, shade] of [
        ['emerald', 400], ['emerald', 500], ['rose', 700], ['sky', 500],
        ['violet', 300], ['violet', 500], ['amber', 500], ['indigo', 400],
        ['cyan', 900], ['red', 500],
      ]) {
        expect(vars.has(`--${fam}-${shade}-rgb`), `${theme} --${fam}-${shade}-rgb`).toBe(true)
      }
    }
  })

  it('§9 批 3: accent/sky/blue ladders map to RGB-channel variables with alpha support', () => {
    // 用 rgb(var(--x-rgb) / <alpha-value>) 才能原生支持 bg-sky-500/10 等 /NN 类，
    // 且整条通道值可由 theme.json 覆盖（历史 !bg-background/95 回归防线）。
    for (const family of ['accent', 'sky', 'blue']) {
      for (const shade of [50, 100, 200, 300, 400, 500, 600, 700, 800, 900, 950]) {
        expect(tw, `${family}-${shade}`).toMatch(
          new RegExp(`${shade}:\\s*['"]rgb\\(var\\(--${family === 'accent' ? 'sky' : family}-${shade}-rgb\\) / <alpha-value>\\)['"]`),
        )
      }
    }
    expect(tw).toMatch(/DEFAULT:\s*'rgb\(var\(--accent-rgb\) \/ <alpha-value>\)'/)
  })

  it('§9 批 3: defines RGB-channel variables in both themes', () => {
    for (const theme of ['dark', 'light'] as const) {
      const vars = varsOf(theme)
      for (const family of ['sky', 'blue']) {
        for (const shade of [50, 100, 200, 300, 400, 500, 600, 700, 800, 900, 950]) {
          expect(vars.has(`--${family}-${shade}-rgb`), `${theme} --${family}-${shade}-rgb`).toBe(true)
        }
      }
      expect(vars.has('--accent-rgb'), `${theme} --accent-rgb`).toBe(true)
    }
  })
})

// 浮窗实底契约（回归防线）：codemod 曾把 !bg-slate-900/95 误迁为
// !bg-background/95——Tailwind 对 CSS 变量色不支持 /95 透明度修饰符，
// 类不生成 → .glass 的 4.5% 白透出 → 浮窗文字看不清。
describe('popover solid background (regression guard)', () => {
  it('defines --surface-overlay in both dark and light themes', () => {
    for (const theme of ['dark', 'light'] as const) {
      expect(varsOf(theme).has('--surface-overlay'), `${theme} --surface-overlay`).toBe(true)
    }
  })

  it('uses the semantic surface-overlay utility on all 4 popovers', () => {
    const solid = '!bg-surface-overlay'
    const count = (s: string) => s.split(solid).length - 1
    // 7 段明细浮窗 + persona / 模型 / 思考三个下拉菜单
    expect(count(composer)).toBe(1)
    expect(count(statusBar)).toBe(3)
    // 旧绕过写法与旧变量名不再存在（批 5）。字符串拼接避免 Tailwind
    // content 扫描把这个已废弃的任意值类重新生成进产物 CSS。
    const legacySolid = '!bg-[var(--surface-' + 'solid)]'
    expect(composer).not.toContain(legacySolid)
    expect(statusBar).not.toContain(legacySolid)
  })

  it('does not reintroduce variable-color opacity modifiers on popovers', () => {
    // !bg-background/95 这类写法无效（变量色 + /alpha）；一旦出现即回归
    expect(composer).not.toContain('!bg-background/')
    expect(statusBar).not.toContain('!bg-background/')
  })
})

// §9 批 2 契约：globals.css 的颜色只允许写在变量声明值域内；
// 选择器里直接写 hex/rgb(a)/hsl(a) 会让 theme.json 无法覆盖该细节。
describe('globals.css all colors come from variable declarations', () => {
  it('has no color literals outside variable declarations', () => {
    // 先去掉 CSS 注释与所有 `--var: ...;` 声明（含跨行值），再扫描剩余消费点。
    const withoutDecls = css
      .replace(/\/\*[\s\S]*?\*\//g, '')
      .replace(/--[\w-]+\s*:\s*[^;]+;/g, '')
    const colorRe = /#[0-9a-fA-F]{3,8}\b|rgba?\([^)]*\)|hsla?\([^)]*\)/g
    const offenders: string[] = []
    for (const line of withoutDecls.split('\n')) {
      const trimmed = line.trim()
      if (trimmed.startsWith('//')) continue
      for (const m of line.matchAll(colorRe)) offenders.push(`${trimmed}: ${m[0]}`)
    }
    expect(offenders, `globals.css 变量声明外仍有颜色字面量: ${offenders.join(' | ')}`).toEqual([])
  })

  it('declares chrome and badge tokens in both themes', () => {
    const required = [
      '--rf-control-shadow', '--rf-control-border', '--rf-button-bg',
      '--rf-button-fg', '--rf-minimap-border', '--rf-handle-border',
      '--badge-builtin-bg', '--badge-builtin-fg', '--badge-user-bg',
      '--badge-failed-bg', '--badge-neutral-fg', '--dark-mode-card-bg',
      '--wf-card-title-fg', '--wf-minimap-bg', '--wf-minimap-mask',
    ]
    for (const theme of ['dark', 'light'] as const) {
      const vars = varsOf(theme)
      for (const token of required) {
        expect(vars.has(token), `${theme} ${token}`).toBe(true)
      }
    }
  })
})

// §9 批 4：viz chrome 与 agent/node 身份色必须双主题声明，
// 且组件不得再写死图表轴/tooltip/身份色字面量。
describe('viz and identity colors come from theme variables', () => {
  it('declares viz chrome and identity tokens in both themes', () => {
    const required = [
      '--viz-grid', '--viz-axis', '--viz-axis-line', '--viz-tooltip-bg',
      '--viz-tooltip-border', '--viz-tooltip-label', '--viz-baseline',
      '--viz-series-fallback', '--glow-stream-color', '--code-bg',
      '--agent-1', '--agent-2', '--agent-3', '--agent-4', '--agent-5',
      '--wf-node-1', '--wf-node-2', '--wf-node-3', '--wf-node-4', '--wf-node-5', '--wf-node-6',
    ]
    for (const theme of ['dark', 'light'] as const) {
      const vars = varsOf(theme)
      for (const token of required) {
        expect(vars.has(token), `${theme} ${token}`).toBe(true)
      }
    }
  })
})

// §9 批 7：语义槽层——「角色+族」二级槽。
// theme.json 按色族独立控制（roles={"emerald": "green"}），
// 因此每个色族都要有自己的槽，Tailwind 每族指向自己的槽。
describe('semantic role slots drive palette families', () => {
  it('defines a per-family slot in both themes pointing at its own material', () => {
    for (const theme of ['dark', 'light'] as const) {
      const vars = varsOf(theme)
      for (const [role, families] of Object.entries(ROLE_FAMILIES)) {
        for (const family of families) {
          for (const shade of SHADES) {
            const slot = `--${role}-${family}-${shade}-rgb`
            expect(vars.has(slot), `${theme} ${slot}`).toBe(true)
          }
          // 槽默认指向自身材质（未配置 roles 时视觉零回归）
          expect(css, `${theme} --${role}-${family}-400-rgb 应指向 --${family}-400-rgb`)
            .toMatch(new RegExp(`--${role}-${family}-400-rgb:\\s*var\\(--${family}-400-rgb\\)`))
        }
      }
    }
  })

  it('binds every palette family to its own role slot in tailwind config', () => {
    for (const [role, families] of Object.entries(ROLE_FAMILIES)) {
      for (const family of families) {
        expect(tw, `${family} 族应指向 --${role}-${family}-* 语义槽`).toMatch(
          new RegExp(`${family}:\\s*\\{[\\s\\S]*?400:\\s*'rgb\\(var\\(--${role}-${family}-400-rgb\\) / <alpha-value>\\)'`),
        )
      }
    }
  })

  it('keeps every family on a distinct slot (no hue collision by default)', () => {
    // 每族有独立槽 → 默认时各族保持自身色相（red 错误红 ≠ rose 玫瑰红），
    // roles 里逐族指定时才改色相，不会互相撞色。
    for (const family of ALL_FAMILIES) {
      expect(tw, `${family} 应绑定独立槽`).toMatch(
        new RegExp(`${family}:\\s*\\{[\\s\\S]*?400:\\s*'rgb\\(var\\(--[a-z]+-${family}-400-rgb\\) / <alpha-value>\\)'`),
      )
    }
  })
})

describe('migrated color files use token references', () => {
  it('uses token references instead of hardcoded hex in migrated color files', () => {
    const agentsStore = readFileSync(resolve(__dirname, '../../src/stores/agents.ts'), 'utf-8')
    const nodeTypes = readFileSync(resolve(__dirname, '../../src/components/workflow/nodeTypes.ts'), 'utf-8')
    expect(agentsStore).toContain("'var(--agent-1)'")
    expect(agentsStore).not.toMatch(/'#[0-9a-fA-F]{6}'/)
    expect(nodeTypes).toContain("'var(--wf-node-1)'")
    expect(nodeTypes).not.toMatch(/'#[0-9a-fA-F]{6}'/)
  })
})

// §9 复评修复：chat-ui-config.json 以 `var(--${name})` 动态拼装头像渐变。
// 变量名不在 globals.css 声明时，整条 background 声明失效（头像透明），
// 而且不会报任何错——只能靠契约测试兜住。
describe('config-driven CSS variable references resolve', () => {
  it('every gradient stop in chat-ui-config.json maps to a declared CSS variable', () => {
    const declared = new Set([...css.matchAll(/(--[\w-]+)\s*:/g)].map((m) => m[1]))
    const stops = [
      ...chatUiConfig.assistant.avatar.gradient,
      ...chatUiConfig.userBubble.colors.gradient,
    ]
    expect(stops.length).toBeGreaterThan(0)
    for (const stop of stops) {
      expect(declared.has(`--${stop}`), `chat-ui-config 渐变色 ${stop} → var(--${stop}) 未在 globals.css 声明`).toBe(true)
    }
  })

  it('declares --accent-400 in both themes (avatar gradient stop)', () => {
    for (const theme of ['dark', 'light'] as const) {
      expect(varsOf(theme).has('--accent-400'), `${theme} --accent-400`).toBe(true)
    }
  })

  it('avatar gradient is assembled from the config (not hardcoded)', () => {
    expect(assistantMessage).toContain('var(--${chatConfig.avatar.gradient[0]})')
    expect(assistantMessage).toContain('var(--${chatConfig.avatar.gradient[1]})')
  })
})

describe('批 3：气泡/密度/字号令牌', () => {
  it('declares user bubble tokens in both themes', () => {
    for (const theme of ['dark', 'light'] as const) {
      const vars = varsOf(theme)
      expect(vars.has('--bubble-user-bg'), `${theme} --bubble-user-bg`).toBe(true)
      expect(vars.has('--bubble-user-border'), `${theme} --bubble-user-border`).toBe(true)
    }
  })

  it('declares density/font tokens, scale attributes and Chinese system font stack', () => {
    for (const token of ['--msg-y', '--msg-x', '--bubble-x', '--bubble-y', '--gap', '--card-p', '--control-h', '--row-y', '--line-height']) {
      expect(css).toContain(`${token}:`)
    }
    expect(css).toMatch(/html\[data-density='compact'\]/)
    expect(css).toMatch(/html\[data-density='comfortable'\]/)
    expect(css).toMatch(/html\[data-density='spacious'\]/)
    expect(css).toMatch(/html\[data-font-size='small'\]\s*\{\s*--font-scale:\s*0\.92/)
    expect(css).toMatch(/html\[data-font-size='medium'\]\s*\{\s*--font-scale:\s*1;/)
    expect(css).toMatch(/html\[data-font-size='large'\]\s*\{\s*--font-scale:\s*1\.08/)
    expect(css).toMatch(/--font-size-3xs:\s*10px/)
    expect(css).toMatch(/--font-size-2xs:\s*11px/)
    expect(css).toMatch(/--font-size-xs:\s*calc\(12px \* var\(--font-scale\)\)/)
    expect(css).toMatch(/--font-sans:[^;]*'PingFang SC'[^;]*'Microsoft YaHei'/)
    expect(tw).toMatch(/sans:\s*\['var\(--font-sans\)'\]/)
    expect(tw).toMatch(/'3xs':\s*\['var\(--font-size-3xs\)'/)
    expect(tw).toMatch(/'2xs':\s*\['var\(--font-size-2xs\)'/)
    expect(tw).toMatch(/sm:\s*\['var\(--font-size-sm\)'/)
  })

  it('batch 7: ConfirmDialog danger button and study/workflow components use semantic tokens only', () => {
    const confirmDialog = readFileSync(resolve(__dirname, '../../src/components/common/ConfirmDialog.tsx'), 'utf-8')
    expect(confirmDialog).toContain('bg-danger-solid')
    expect(confirmDialog).toContain('text-on-danger')
    expect(confirmDialog).toContain('hover:bg-danger-hover-solid')
    expect(confirmDialog).not.toMatch(/bg-red-600|hover:bg-red-700|text-white/)
    const studyFiles = [
      'src/components/study/constants.ts',
      'src/components/study/StudyAgentPalette.tsx',
      'src/components/study/StudyDAGComposer.tsx',
      'src/components/study/ContinueDialog.tsx',
      'src/components/workflow/DAGToolbar.tsx',
      'src/components/workflow/WorkflowEditor.tsx',
    ]
    for (const f of studyFiles) {
      const text = readFileSync(resolve(__dirname, '../..', f), 'utf-8')
      expect(text, f).not.toMatch(/(?:bg|text|border)-(?:slate|red|rose|sky|emerald|amber|indigo|orange|yellow|blue|green|violet|purple|cyan|pink)-\d+/)
    }
  })

  it('TraceViewer has no gray-* hardcoded classes (69 cleared)', () => {
    expect(traceViewer).not.toMatch(/gray-/)
  })
})

describe('批 7：颜色收尾令牌与原生色清零', () => {
  it('declares danger solid, JsonActionCard group and HTML frame tokens in both themes', () => {
    const required = [
      '--danger-solid', '--danger-solid-rgb',
      '--danger-hover-solid', '--danger-hover-solid-rgb',
      '--on-danger', '--on-danger-rgb',
      '--html-frame-bg',
      '--json-action-info-bg', '--json-action-info-fg', '--json-action-info-border',
      '--json-action-warning-bg', '--json-action-warning-fg', '--json-action-warning-border',
      '--json-action-success-bg', '--json-action-success-fg', '--json-action-success-border',
      '--json-action-danger-bg', '--json-action-danger-fg', '--json-action-danger-border',
      '--json-action-thinking-bg', '--json-action-thinking-fg', '--json-action-thinking-border',
    ]
    for (const theme of ['dark', 'light'] as const) {
      const vars = varsOf(theme)
      for (const token of required) {
        expect(vars.has(token), `${theme} ${token}`).toBe(true)
      }
    }
  })

  it('maps danger solid tokens at the top level in tailwind config', () => {
    // 必须在 colors 顶层（放进 accent 会生成 bg-accent-danger-solid，类名失效）
    expect(tw).toContain("'danger-solid': 'rgb(var(--danger-solid-rgb) / <alpha-value>)'")
    expect(tw).toContain("'danger-hover-solid': 'rgb(var(--danger-hover-solid-rgb) / <alpha-value>)'")
    expect(tw).toContain("'on-danger': 'rgb(var(--on-danger-rgb) / <alpha-value>)'")
    expect(tw).toMatch(/'danger-solid':\s*'rgb\(var\(--danger-solid-rgb\) \/ <alpha-value>\)'/)
    expect(tw).toMatch(/'danger-hover-solid':\s*'rgb\(var\(--danger-hover-solid-rgb\) \/ <alpha-value>\)'/)
    expect(tw).toMatch(/'on-danger':\s*'rgb\(var\(--on-danger-rgb\) \/ <alpha-value>\)'/)
    // 警告色 tonal 按钮的 hover 底色：globals.css 已有双主题 --warning-fill-hover 变量
    expect(tw).toContain("'warning-fill-hover': 'var(--warning-fill-hover)'")
  })

  it('uses semantic tokens everywhere outside tests (only inline-code emerald-300 kept by A3 decision)', () => {
    const srcRoot = resolve(__dirname, '../../src')
    const files: string[] = []
    const walk = (dir: string) => {
      for (const entry of readdirSync(dir)) {
        const full = resolve(dir, entry)
        const st = statSync(full)
        if (st.isDirectory()) {
          if (entry === 'test') continue
          walk(full)
        } else if (/\.(tsx?|jsx?)$/.test(entry) && !/\.(test|spec)\./.test(entry)) {
          files.push(full)
        }
      }
    }
    walk(srcRoot)
    const offenders: string[] = []
    for (const file of files) {
      const rel = relative(srcRoot, file).replace(/\\/g, '/')
      const content = readFileSync(file, 'utf-8')
        .replace(/\/\*[\s\S]*?\*\//g, '')
        .replace(/^\s*\/\/.*$/gm, '')
      const matches = content.match(NATIVE_PALETTE_CLASS_RE) ?? []
      for (let token of matches) {
        if (rel === 'components/chat/MarkdownRenderer.tsx' && token === 'text-emerald-300') continue
        offenders.push(`${rel}: ${token}`)
      }
    }
    expect(offenders, `仍有原生色类：${offenders.join(' | ')}`).toEqual([])
  })

  it('palette scanner catches placeholder-/ring-offset-/shadow- native color utilities', () => {
    const sample = 'placeholder-slate-500 ring-offset-slate-900 hover:shadow-black/40 placeholder:text-slate-500 bg-muted text-info-fg'
    expect(sample.match(NATIVE_PALETTE_CLASS_RE)).toEqual([
      'placeholder-slate-500',
      'ring-offset-slate-900',
      'hover:shadow-black/40',
      'placeholder:text-slate-500',
    ])
  })
})

describe('批 4：浮层与交互质感令牌 / 对比度 / 全局小项', () => {
  it('declares overlay + interaction tokens in both themes', () => {
    const required = [
      '--scrim', '--shadow-overlay',
      '--toast-success-bg', '--toast-error-bg', '--toast-warning-bg', '--toast-info-bg',
      '--hover-bg', '--selection-bg', '--scrollbar-thumb', '--scrollbar-thumb-hover',
      '--focus-ring', '--shadow-focus', '--shadow-sm-color',
    ]
    for (const theme of ['dark', 'light'] as const) {
      const vars = varsOf(theme)
      for (const token of required) {
        expect(vars.has(token), `${theme} ${token}`).toBe(true)
      }
      expect(vars.has('--success-fg-muted-rgb'), `${theme} --success-fg-muted-rgb`).toBe(true)
    }
    // 亮色 warning fg 加深、暗色 success-fg-muted 不透明（对比度修复）
    expect(css).toMatch(/--warning-foreground:\s*#92400e/)
    expect(css).toMatch(/--warning-foreground-rgb:\s*146 64 14/)
    expect(css).toMatch(/--success-fg-muted-rgb:\s*74 222 128; --success-fg-muted-alpha:\s*1;/)
  })

  it('derives --shadow-focus from configured focus color and wires global focus-visible', () => {
    expect(css).toMatch(/--shadow-focus:\s*0 0 0 3px color-mix\(in srgb, var\(--focus-ring-effective\) 35%, transparent\)/)
    expect(css).toMatch(/--shadow-focus:\s*0 0 0 3px color-mix\(in srgb, var\(--focus-ring-effective\) 28%, transparent\)/)
    expect(css).toMatch(/--focus-ring-width:\s*2px/)
    expect(css).toMatch(/--focus-ring-offset:\s*2px/)
    expect(css).toMatch(/--focus-ring-effective:\s*var\(--focus-ring\)/)
    expect(css).toMatch(/:focus-visible\s*\{[\s\S]*?outline:\s*var\(--focus-ring-width, 2px\) solid var\(--focus-ring-effective, var\(--focus-ring\)\)/)
    expect(css).toMatch(/:focus-visible\s*\{[\s\S]*?box-shadow:\s*var\(--shadow-focus\)/)
  })

  it('routes scrollbar, selection and hover backgrounds through tokens', () => {
    expect(css).toMatch(/scrollbar-color:\s*var\(--scrollbar-thumb\) transparent/)
    expect(css).toMatch(/::-webkit-scrollbar-thumb\s*\{[^}]*background:\s*var\(--scrollbar-thumb\)/)
    expect(css).toMatch(/::-webkit-scrollbar-thumb:hover\s*\{[^}]*background:\s*var\(--scrollbar-thumb-hover\)/)
    expect(css).toMatch(/::selection\s*\{[^}]*background:\s*var\(--selection-bg\)/)
    expect(tw).toMatch(/hover:\s*'var\(--hover-bg\)'/)
  })

  it('fixes page lang/title and TraceViewer muted opacity + ToolCallBlock warning opacity', () => {
    expect(indexHtml).toMatch(/<html lang="zh-CN">/)
    expect(indexHtml).toMatch(/<title>AgentNodes<\/title>/)
    expect(traceViewer).not.toContain('text-muted/70')
    expect(traceViewer).toContain('text-muted')
    expect(toolCallBlock).not.toContain('text-warning-fg/80')
  })
})

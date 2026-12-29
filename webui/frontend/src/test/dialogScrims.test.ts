/**
 * 批 4 复核三处小修的回归锁：
 * 1. ImageLightbox hover 不再写死 text-white；
 * 2. ContinueDialog 亮色 paused 徽标不再用 bg-warning（对比度 2.41:1），改用语义 token 组合；
 * 3. 其余弹窗遮罩统一走 --scrim。
 */
import { describe, it, expect } from 'vitest'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'

const src = (rel: string) => readFileSync(resolve(__dirname, '..', rel), 'utf-8')

describe('批 5：弹窗遮罩 / 徽标 / Lightbox 小修', () => {
  const scrimDialogs: Array<[string, string]> = [
    ['components/common/ConfirmDialog.tsx', 'ConfirmDialog'],
    ['components/common/CommandPalette.tsx', 'CommandPalette'],
    ['components/common/SearchModal.tsx', 'SearchModal'],
    ['components/workflow/ApprovalDialog.tsx', 'ApprovalDialog'],
    ['components/workflow/ImportDefinitionDialog.tsx', 'ImportDefinitionDialog'],
    ['components/study/ContinueDialog.tsx', 'ContinueDialog'],
    ['components/study/AgentApprovalDialog.tsx', 'AgentApprovalDialog'],
    ['components/study/EditObjectiveDialog.tsx', 'EditObjectiveDialog'],
    ['components/study/RoundDetailDrawer.tsx', 'RoundDetailDrawer'],
    ['components/common/ImageLightbox.tsx', 'ImageLightbox'],
  ]

  for (const [file, name] of scrimDialogs) {
    it(`${name} uses the scrim token instead of hardcoded black/slate overlay`, () => {
      const text = src(file)
      expect(text).toContain('bg-[var(--scrim)]')
      // 拆开字符串：避免 Tailwind content 扫描测试文件重新生成已废弃的类。
      expect(text).not.toContain('bg-black/' + '60')
      expect(text).not.toContain('bg-black/' + '80')
      expect(text).not.toContain('bg-slate-950/' + '70')
    })
  }

  it('ContinueDialog paused badge uses token pair (bg-warning-fill + text-warning-fg)', () => {
    const text = src('components/study/ContinueDialog.tsx')
    expect(text).not.toContain("paused: 'bg-warning " + 'text-warning-fg' + "'")
    expect(text).toContain("paused: 'bg-warning-fill " + 'text-warning-fg' + "'")
  })

  it('ImageLightbox close button hover uses foreground token, not hardcoded white', () => {
    const text = src('components/common/ImageLightbox.tsx')
    expect(text).not.toContain('hover:text-white')
    expect(text).toContain('hover:text-foreground')
  })

  it('study paused status badge uses the same token pair as ContinueDialog', () => {
    const text = src('components/study/constants.ts')
    expect(text).not.toContain("paused: 'bg-warning " + 'text-warning-fg' + "'")
    expect(text).toContain("paused: 'bg-warning-fill " + 'text-warning-fg' + "'")
  })
})

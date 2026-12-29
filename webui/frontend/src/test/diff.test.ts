import { describe, it, expect } from 'vitest'
import { computeDiff, computeDiffWithMeta, fileEditStats, parseUnifiedDiff } from '../utils/diff'

const stats = (oldContent: string, newContent: string) => {
  const lines = computeDiff(oldContent, newContent)
  return {
    added: lines.filter((l) => l.type === 'add').length,
    removed: lines.filter((l) => l.type === 'remove').length,
    types: lines.map((l) => l.type),
  }
}

describe('utils/diff — FileEdit 行统计（真实 LCS）', () => {
  it('inserting one line in the middle is +1 -0 (not +2 -1)', () => {
    const r = stats('a\nb', 'a\nx\nb')
    expect(r).toMatchObject({ added: 1, removed: 0 })
    expect(r.types).toEqual(['context', 'add', 'context'])
  })

  it('appending one line at the end is +1 -0', () => {
    const r = stats('a\nb', 'a\nb\nc')
    expect(r.added).toBe(1)
    expect(r.removed).toBe(0)
  })

  it('new file from empty content is +N -0 (empty text is 0 lines)', () => {
    const r = stats('', 'x\ny\nz')
    expect(r.added).toBe(3)
    expect(r.removed).toBe(0)
  })

  it('clearing a file to empty content is +0 -N', () => {
    const r = stats('x\ny', '')
    expect(r.added).toBe(0)
    expect(r.removed).toBe(2)
  })

  it('keeps equal-length replacement at +1 -1', () => {
    const r = stats('old line', 'new line')
    expect(r.added).toBe(1)
    expect(r.removed).toBe(1)
  })

  it('normalizes CRLF and a single trailing newline', () => {
    const r = stats('a\r\nb\r\n', 'a\nb\n')
    expect(r.added).toBe(0)
    expect(r.removed).toBe(0)
  })

  it('fileEditStats exposes the same counts for FileEditBlock / RightPanel', () => {
    expect(fileEditStats({ old_content: 'a\nb', new_content: 'a\nx\nb' })).toEqual({
      added: 1,
      removed: 0,
      approximate: false,
    })
    expect(fileEditStats({ old_content: '', new_content: 'x\ny\nz' })).toEqual({
      added: 3,
      removed: 0,
      approximate: false,
    })
  })
})

describe('utils/diff — unified diff 解析边界', () => {
  it('does not count the second file headers in concatenated diffs without diff --git', () => {
    const text = [
      '--- a/f1',
      '+++ b/f1',
      '@@ -1,1 +1,1 @@',
      '-old',
      '+new',
      '--- a/f2',
      '+++ b/f2',
      '@@ -0,0 +1,2 @@',
      '+x',
      '+y',
    ].join('\n')
    const parsed = parseUnifiedDiff(text)
    expect(parsed.added).toBe(3)
    expect(parsed.removed).toBe(1)
  })

  it('counts ---/+++ lines inside a hunk as content, not file headers', () => {
    const text = [
      '--- a/f1',
      '+++ b/f1',
      '@@ -1,1 +1,1 @@',
      '--- old content',
      '+++ new content',
    ].join('\n')
    const parsed = parseUnifiedDiff(text)
    expect(parsed.added).toBe(1)
    expect(parsed.removed).toBe(1)
  })

  it('parses multi-hunk counts correctly so inHunk exits after each hunk', () => {
    const text = [
      '--- a/f1',
      '+++ b/f1',
      '@@ -1,1 +1,2 @@',
      '-a',
      '+b',
      '+c',
      '@@ -5,2 +6,1 @@',
      '-d',
      '-e',
      '+f',
    ].join('\n')
    const parsed = parseUnifiedDiff(text)
    expect(parsed.added).toBe(3)
    expect(parsed.removed).toBe(3)
  })

  it('does not count the next file headers as content when a malformed hunk overstates its line counts', () => {
    // 批 7：hunk 声明 5,5 但实际只有 3 行 → 原实现把下一文件 ---/+++ 头当内容行（+3 -3）
    const text = [
      '--- a/f1',
      '+++ b/f1',
      '@@ -1,5 +1,5 @@',
      ' a',
      '-b',
      '+c',
      '--- a/f2',
      '+++ b/f2',
      '@@ -1,1 +1,1 @@',
      '-x',
      '+y',
    ].join('\n')
    const parsed = parseUnifiedDiff(text)
    expect(parsed.added).toBe(2)
    expect(parsed.removed).toBe(2)
    const secondHeaderLines = parsed.lines.filter(
      (l) => l.type !== 'meta' && /a\/f2|b\/f2/.test(l.content),
    )
    expect(secondHeaderLines).toEqual([])
  })

  it('exits an overstated hunk when the next hunk header appears', () => {
    const text = [
      '--- a/f1',
      '+++ b/f1',
      '@@ -1,5 +1,5 @@',
      ' a',
      '-b',
      '+c',
      '@@ -10,1 +10,1 @@',
      '-x',
      '+y',
    ].join('\n')
    const parsed = parseUnifiedDiff(text)
    expect(parsed.added).toBe(2)
    expect(parsed.removed).toBe(2)
  })

  it('renders binary diff declarations as meta (not context) without counting them', () => {
    const text = [
      'diff --git a/a.png b/a.png',
      'Binary files a/a.png and b/a.png differ',
    ].join('\n')
    const parsed = parseUnifiedDiff(text)
    expect(parsed.added).toBe(0)
    expect(parsed.removed).toBe(0)
    expect(parsed.lines.every((l) => l.type === 'meta')).toBe(true)
    expect(parsed.lines.some((l) => l.type === 'context')).toBe(false)
  })

  it('renders "Binary file …" as meta outside and inside a hunk (not context, not counted)', () => {
    const outside = parseUnifiedDiff([
      'diff --git a/a.bin b/a.bin',
      'Binary file a.bin matches',
    ].join('\n'))
    expect(outside.added).toBe(0)
    expect(outside.removed).toBe(0)
    expect(outside.lines).toEqual([
      { type: 'meta', content: 'diff --git a/a.bin b/a.bin' },
      { type: 'meta', content: 'Binary file a.bin matches' },
    ])

    const inside = parseUnifiedDiff([
      '--- a/a.bin',
      '+++ b/a.bin',
      '@@ -1,2 +1,2 @@',
      'Binary file a.bin matches',
    ].join('\n'))
    expect(inside.added).toBe(0)
    expect(inside.removed).toBe(0)
    expect(inside.lines.filter((l) => l.type === 'context')).toEqual([])
    expect(inside.lines[inside.lines.length - 1]).toEqual({
      type: 'meta',
      content: 'Binary file a.bin matches',
    })
  })

  it('renders "GIT binary patch" as meta outside and inside a hunk (not context, not counted)', () => {
    const outside = parseUnifiedDiff([
      'diff --git a/a.bin b/a.bin',
      'GIT binary patch',
    ].join('\n'))
    expect(outside.added).toBe(0)
    expect(outside.removed).toBe(0)
    expect(outside.lines).toEqual([
      { type: 'meta', content: 'diff --git a/a.bin b/a.bin' },
      { type: 'meta', content: 'GIT binary patch' },
    ])

    const inside = parseUnifiedDiff([
      '--- a/a.bin',
      '+++ b/a.bin',
      '@@ -1,2 +1,2 @@',
      'GIT binary patch',
    ].join('\n'))
    expect(inside.added).toBe(0)
    expect(inside.removed).toBe(0)
    expect(inside.lines.filter((l) => l.type === 'context')).toEqual([])
    expect(inside.lines[inside.lines.length - 1]).toEqual({
      type: 'meta',
      content: 'GIT binary patch',
    })
  })
})

describe('utils/diff — 超大文件近似值标记（批 7，不改算法）', () => {
  it('marks normal diffs as exact', () => {
    const meta = computeDiffWithMeta('a\nb', 'a\nx\nb')
    expect(meta.approximate).toBe(false)
    expect(meta.lines.filter((l) => l.type === 'add')).toHaveLength(1)
  })

  it('flags the oversized middle-section fallback as approximate', () => {
    // 复现失真场景：3000 行，首尾各改 1 行 + 中间插 1 行；
    // 中间段两侧都 > 2000 行且含共同行 → 触发逐行对齐兜底，应标记近似值。
    const base = Array.from({ length: 3000 }, (_, i) => `line ${i + 1}`)
    const oldContent = base.join('\n')
    const newContent = [
      'line 1 changed',
      ...base.slice(1, 1500),
      'inserted line',
      ...base.slice(1500, 2999),
      'line 3000 changed',
    ].join('\n')
    const meta = computeDiffWithMeta(oldContent, newContent)
    expect(meta.approximate).toBe(true)
    expect(meta.lines.length).toBeGreaterThan(0)
    const stats = fileEditStats({ old_content: oldContent, new_content: newContent })
    expect(stats.approximate).toBe(true)
  })
})

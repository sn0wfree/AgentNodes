import { describe, expect, it } from 'vitest'
import type { ChangeSetPart, FileEditPart, Message } from '../stores/chat'
import { collectSessionChangeItems, summarizeSessionChanges } from '../utils/sessionChanges'

const textPart = { type: 'text' as const, id: 't1', text: 'hello' }

const changeSetPart = (files: ChangeSetPart['files']): ChangeSetPart => ({
  type: 'change_set',
  set_id: 'cs1',
  source: 'patch',
  status: 'pending_review',
  files,
})

const fileEditPart = (path: string, oldContent: string, newContent: string): FileEditPart => ({
  type: 'file_edit',
  file_path: path,
  old_content: oldContent,
  new_content: newContent,
})

const msg = (
  id: string,
  created_at: number,
  parts: Message['parts'],
  session_id = 's1',
): Message => ({ id, session_id, role: 'assistant', parts, created_at }) as Message

describe('collectSessionChangeItems', () => {
  it('从 change_set 与 file_edit 收集变更，按会话过滤并按 created_at 排序', () => {
    const messages = [
      msg('m2', 20, [fileEditPart('b.ts', 'old b', 'new b')], 's1'),
      msg('other', 5, [fileEditPart('other.ts', 'x', 'y')], 's2'),
      msg('m1', 10, [
        changeSetPart([
          { path: 'a.ts', op: 'update', status: 'pending', diff_text: '--- a.ts\n+++ a.ts\n@@ -1,1 +1,2 @@\n-old\n+new\n+added\n' },
        ]),
        textPart,
      ], 's1'),
    ]
    const items = collectSessionChangeItems(messages, 's1')
    expect(items.map((i) => i.path)).toEqual(['a.ts', 'b.ts'])
    expect(items[0].added).toBe(2)
    expect(items[0].removed).toBe(1)
    expect(items[1].oldContent).toBe('old b')
    expect(items[1].newContent).toBe('new b')
  })

  it('按路径去重并保留最新一条（跨 change_set / file_edit 与同 part 重复路径）', () => {
    const messages = new Map<string, Message>([
      ['m2', msg('m2', 20, [fileEditPart('a.ts', 'old 2', 'new 2')], 's1')],
      ['m1', msg('m1', 10, [
        changeSetPart([
          { path: 'a.ts', op: 'update', status: 'pending', diff_text: '--- a.ts\n+++ a.ts\n@@ -1 +1 @@\n-old\n+first\n' },
          { path: 'b.ts', op: 'create', status: 'pending', diff_text: '--- b.ts\n+++ b.ts\n@@ -0,0 +1 @@\n+created\n' },
          { path: 'b.ts', op: 'update', status: 'pending', diff_text: '--- b.ts\n+++ b.ts\n@@ -1 +1,2 @@\n+created\n+more\n' },
        ]),
      ], 's1')],
    ])
    const items = collectSessionChangeItems(messages, 's1')
    expect(items.map((i) => i.path)).toEqual(['a.ts', 'b.ts'])
    const a = items.find((i) => i.path === 'a.ts')!
    expect(a.oldContent).toBe('old 2')
    expect(a.newContent).toBe('new 2')
    expect(a.diffText).toBeUndefined()
    const b = items.find((i) => i.path === 'b.ts')!
    expect(b.op).toBe('update')
    expect(b.added).toBe(2)
    expect(b.removed).toBe(0)
  })

  it('无变更时返回空数组；sessionId 为 null 时不过滤会话', () => {
    expect(collectSessionChangeItems([], 's1')).toEqual([])
    const all = collectSessionChangeItems([
      msg('m1', 1, [fileEditPart('a.ts', 'a', 'b')], 's1'),
      msg('m2', 2, [fileEditPart('b.ts', 'a', 'b')], 's2'),
    ], null)
    expect(all.map((i) => i.path)).toEqual(['a.ts', 'b.ts'])
  })
})

describe('summarizeSessionChanges', () => {
  it('返回文件数与增删汇总', () => {
    const items = collectSessionChangeItems([
      msg('m1', 1, [
        changeSetPart([{ path: 'a.ts', op: 'update', status: 'pending', diff_text: '--- a.ts\n+++ a.ts\n@@ -1 +1,2 @@\n-old\n+new\n+added\n' }]),
      ], 's1'),
      msg('m2', 2, [fileEditPart('b.ts', 'a\nb', 'a\nx\nb')], 's1'),
    ], 's1')
    expect(summarizeSessionChanges(items)).toEqual({
      fileCount: 2,
      added: 3,
      removed: 1,
      approximate: false,
    })
  })
})

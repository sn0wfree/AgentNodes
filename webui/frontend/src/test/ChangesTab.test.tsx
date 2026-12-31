import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { render, screen, fireEvent } from '@testing-library/react'
import { ChangesTab } from '../components/layout/right-panel/tabs/ChangesTab'
import { applyUiConfig } from '../config/uiConfig'
import { useChatStore, type ChangeSetPart, type FileEditPart, type Message } from '../stores/chat'

const changeSetPart = (files: ChangeSetPart['files']): ChangeSetPart => ({
  type: 'change_set',
  set_id: 'cs1',
  source: 'patch',
  status: 'applied',
  files,
})

const fileEditPart = (path: string, oldContent: string, newContent: string): FileEditPart => ({
  type: 'file_edit',
  file_path: path,
  old_content: oldContent,
  new_content: newContent,
})

const msg = (id: string, created_at: number, parts: Message['parts'], session_id = 's1'): Message =>
  ({ id, session_id, role: 'assistant', parts, created_at }) as Message

const seed = (messages: Message[]) => {
  useChatStore.setState({
    messages: new Map(messages.map((m) => [m.id, m])),
  } as never)
}

const defaultMessages = () => [
  msg('m1', 10, [
    changeSetPart([
      {
        path: 'a.txt',
        op: 'update',
        status: 'applied',
        diff_text: '--- a.txt\n+++ a.txt\n@@ -1,1 +1,2 @@\n-old\n+new\n+added\n',
      },
    ]),
  ]),
  msg('m2', 20, [fileEditPart('b.ts', 'old b', 'new b')]),
]

beforeEach(() => {
  applyUiConfig({})
  seed([])
})

afterEach(() => {
  applyUiConfig({})
})

describe('ChangesTab（只读变更页签）', () => {
  it('无变更时显示空态', () => {
    render(<ChangesTab sessionId="s1" />)
    expect(screen.getByTestId('changes-empty').textContent).toContain('本会话暂无变更')
    expect(screen.queryByTestId('changes-tab')).toBeNull()
  })

  it('列出来自 change_set / file_edit 的文件、行数与只读 diff，可切换选中文件', () => {
    seed(defaultMessages())
    render(<ChangesTab sessionId="s1" />)
    expect(screen.getByText('2 个文件')).toBeInTheDocument()
    expect(screen.getByTestId('changes-total-counts').textContent?.replace(/\s+/g, '')).toBe('+3-2')
    expect(screen.getByTestId('changes-file-counts-a.txt').textContent?.replace(/\s+/g, '')).toBe('+2-1')
    expect(screen.getByTestId('changes-file-counts-b.ts').textContent?.replace(/\s+/g, '')).toBe('+1-1')
    expect(screen.getByTestId('changes-file-a.txt')).toHaveAttribute('aria-pressed', 'true')
    expect(screen.getByTestId('changes-diff').textContent).toContain('new')
    expect(screen.getByTestId('changes-diff').textContent).toContain('added')

    fireEvent.click(screen.getByTestId('changes-file-b.ts'))
    expect(screen.getByTestId('changes-file-b.ts')).toHaveAttribute('aria-pressed', 'true')
    expect(screen.getByTestId('changes-file-a.txt')).toHaveAttribute('aria-pressed', 'false')
    expect(screen.getByTestId('changes-diff').textContent).toContain('new b')
    expect(screen.getByTestId('changes-diff').textContent).toContain('old b')
  })

  it('只读边界：无输入框、无提交/丢弃/审批按钮、无审阅状态文案', () => {
    seed(defaultMessages())
    const { container } = render(<ChangesTab sessionId="s1" />)
    expect(container.querySelector('input, textarea')).toBeNull()
    expect(screen.queryByText(/提交|丢弃|审批|批准|拒绝|回退|暂存/)).toBeNull()
    const forbidden = screen.getAllByRole('button').filter((b) =>
      /提交|丢弃|审批|批准|拒绝|回退|暂存/.test(b.textContent ?? ''),
    )
    expect(forbidden).toEqual([])
  })

  it('按会话隔离：其他会话的变更不显示', () => {
    seed(defaultMessages())
    render(<ChangesTab sessionId="s2" />)
    expect(screen.getByTestId('changes-empty')).toBeInTheDocument()
  })

  it.each([
    ['空字符串', ''],
    ['undefined', undefined],
  ])('无当前会话（%s）时不显示任何变更项，显示空态', (_label, sid) => {
    seed([
      ...defaultMessages(),
      msg('m3', 30, [fileEditPart('orphan.ts', 'old orphan', 'new orphan')], ''),
      msg('m4', 40, [fileEditPart('other.ts', 'old other', 'new other')], 's2'),
    ])
    const { container } = render(<ChangesTab sessionId={sid} />)
    expect(screen.getByTestId('changes-empty').textContent).toContain('本会话暂无变更')
    expect(screen.queryByTestId('changes-tab')).toBeNull()
    expect(screen.queryByTestId('changes-file-list')).toBeNull()
    expect(screen.queryByTestId('changes-file-a.txt')).toBeNull()
    expect(screen.queryByTestId('changes-file-b.ts')).toBeNull()
    expect(screen.queryByTestId('changes-file-orphan.ts')).toBeNull()
    expect(screen.queryByTestId('changes-diff')).toBeNull()
    expect(container.querySelectorAll('[data-testid="diff-viewer-file"]')).toHaveLength(0)
    expect(container.textContent).not.toContain('added')
    expect(container.textContent).not.toContain('new b')
    expect(container.textContent).not.toContain('new orphan')
  })

  it('showLineCounts=false 时隐藏汇总与逐文件增删行数及近似值提示', () => {
    applyUiConfig({ changeSet: { card: { showLineCounts: false } } })
    seed(defaultMessages())
    render(<ChangesTab sessionId="s1" />)
    expect(screen.queryByTestId('changes-total-counts')).toBeNull()
    expect(screen.queryByTestId('changes-file-counts-a.txt')).toBeNull()
    expect(screen.queryByTestId('changes-file-counts-b.ts')).toBeNull()
  })

  it('超大文件显示近似值提示', () => {
    const base = Array.from({ length: 3000 }, (_, i) => `line ${i + 1}`)
    const newContent = [
      'line 1 changed',
      ...base.slice(1, 1500),
      'inserted line',
      ...base.slice(1500, 2999),
      'line 3000 changed',
    ].join('\n')
    seed([msg('m1', 1, [fileEditPart('large.txt', base.join('\n'), newContent)])])
    render(<ChangesTab sessionId="s1" />)
    expect(screen.getByTestId('changes-total-approx').textContent).toContain('近似值')
    expect(screen.getByTestId('changes-file-approx-large.txt').textContent).toContain('近似值')
    expect(screen.getByTestId('diff-approx-notice').textContent).toContain('超大文件：增删行数为近似值')
  })

  it('大 diff 沿 MAX_DIFF_RENDER_LINES 截断并提示', () => {
    const oldContent = Array.from({ length: 800 }, (_, i) => `old ${i}`).join('\n')
    const newContent = Array.from({ length: 800 }, (_, i) => `new ${i}`).join('\n')
    seed([msg('m1', 1, [fileEditPart('huge.txt', oldContent, newContent)])])
    render(<ChangesTab sessionId="s1" />)
    expect(screen.getAllByTestId('diff-viewer-line').length).toBeLessThanOrEqual(500)
    expect(screen.getByTestId('diff-truncated-notice').textContent).toContain('前 500 行')
  })
})

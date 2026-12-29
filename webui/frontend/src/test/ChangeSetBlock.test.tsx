// ChangeSetBlock（G7 审阅 UI）契约。
//
// 锁住：落盘前逐文件批准/拒绝一次提交（未点的文件按拒绝，不做默许批准）、
// 终态只读 + 回退入口、以及提交流程把完整裁决集合交给 /respond。
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import type { ChangeSetPart } from '../stores/chat'

vi.mock('../api/client', () => ({
  api: {
    changeset: {
      respond: vi.fn(),
      revert: vi.fn(),
      list: vi.fn(),
      get: vi.fn(),
    },
  },
}))

import { api } from '../api/client'
import { ChangeSetBlock } from '../components/chat/ChangeSetBlock'
import { applyUiConfig } from '../config/uiConfig'

const respond = api.changeset.respond as unknown as ReturnType<typeof vi.fn>
const revert = api.changeset.revert as unknown as ReturnType<typeof vi.fn>

const part = (over: Partial<ChangeSetPart> = {}): ChangeSetPart => ({
  type: 'change_set',
  set_id: 'cs1',
  source: 'patch',
  status: 'pending_review',
  files: [
    { path: 'a.txt', op: 'update', status: 'pending', diff_text: '--- a\n+++ b\n' },
    { path: 'b.txt', op: 'update', status: 'pending' },
  ],
  ...over,
})

beforeEach(() => {
  applyUiConfig({})
  respond.mockReset()
  revert.mockReset()
  respond.mockResolvedValue({ status: 'ok', set_id: 'cs1' })
  revert.mockResolvedValue({
    status: 'ok',
    set_id: 'cs1',
    result: { reverted: ['a.txt'], conflicts: [], errors: [] },
  })
})

afterEach(() => {
  applyUiConfig({})
})

const diffPart = () =>
  part({
    files: [
      {
        path: 'a.txt',
        op: 'update',
        status: 'pending',
        diff_text: '--- a.txt\n+++ b.txt\n@@ -1,1 +1,2 @@\n-old\n+new\n+added\n',
      },
      { path: 'b.txt', op: 'update', status: 'pending', diff_text: null },
    ],
  })

describe('ChangeSetBlock — 待审阅', () => {
  it('lists every file with its status and the set status', () => {
    render(<ChangeSetBlock changeSet={part()} />)
    expect(screen.getByText('a.txt')).toBeTruthy()
    expect(screen.getByText('b.txt')).toBeTruthy()
    expect(screen.getByTestId('cs-status').textContent).toBe('待审阅')
  })

  it('submits approve + reject for every file in one request', async () => {
    render(<ChangeSetBlock changeSet={part()} />)
    fireEvent.click(screen.getByLabelText('批准 a.txt'))
    fireEvent.click(screen.getByLabelText('拒绝 b.txt'))
    fireEvent.click(screen.getByText(/提交裁决/))

    await waitFor(() => expect(respond).toHaveBeenCalledTimes(1))
    expect(respond).toHaveBeenCalledWith('cs1', [
      { path: 'a.txt', action: 'approve' },
      { path: 'b.txt', action: 'reject' },
    ])
  })

  it('treats untouched files as rejected instead of auto-approving', async () => {
    render(<ChangeSetBlock changeSet={part()} />)
    fireEvent.click(screen.getByText(/提交裁决/))

    await waitFor(() => expect(respond).toHaveBeenCalledTimes(1))
    expect(respond).toHaveBeenCalledWith('cs1', [
      { path: 'a.txt', action: 'reject' },
      { path: 'b.txt', action: 'reject' },
    ])
  })

  it('clicking the same verdict twice clears it', async () => {
    render(<ChangeSetBlock changeSet={part()} />)
    const approve = screen.getByLabelText('批准 a.txt')
    fireEvent.click(approve)
    expect(approve.getAttribute('aria-pressed')).toBe('true')
    fireEvent.click(approve)
    expect(approve.getAttribute('aria-pressed')).toBe('false')

    fireEvent.click(screen.getByText(/提交裁决/))
    await waitFor(() => expect(respond).toHaveBeenCalledTimes(1))
    expect(respond.mock.calls[0][1]).toEqual([
      { path: 'a.txt', action: 'reject' },
      { path: 'b.txt', action: 'reject' },
    ])
  })

  it('surfaces the gateway verdict instead of faking success', async () => {
    respond.mockResolvedValue({ status: 'expired', set_id: 'cs1' })
    render(<ChangeSetBlock changeSet={part()} />)
    fireEvent.click(screen.getByText(/提交裁决/))
    expect(await screen.findByTestId('cs-notice')).toBeTruthy()
    expect(screen.getByTestId('cs-notice').textContent).toContain('expired')
  })

  it('shows a submit error without crashing', async () => {
    respond.mockRejectedValue(new Error('network down'))
    render(<ChangeSetBlock changeSet={part()} />)
    fireEvent.click(screen.getByText(/提交裁决/))
    await waitFor(() =>
      expect(screen.getByTestId('cs-notice').textContent).toContain('network down'),
    )
  })
})

describe('ChangeSetBlock — 终态', () => {
  const decided = () =>
    part({
      status: 'applied',
      files: [
        { path: 'a.txt', op: 'update', status: 'applied' },
        { path: 'b.txt', op: 'update', status: 'rejected', error: 'not approved' },
      ],
    })

  it('is read-only: no verdict buttons, status shown', () => {
    render(<ChangeSetBlock changeSet={decided()} />)
    expect(screen.getByTestId('cs-status').textContent).toBe('已应用')
    expect(screen.queryByLabelText('批准 a.txt')).toBeNull()
    expect(screen.queryByText(/提交裁决/)).toBeNull()
  })

  it('offers revert and reports the per-file outcome', async () => {
    render(<ChangeSetBlock changeSet={decided()} />)
    fireEvent.click(screen.getByText('回退本变更集'))
    await waitFor(() => expect(revert).toHaveBeenCalledWith('cs1'))
    await waitFor(() =>
      expect(screen.getByTestId('cs-notice').textContent).toContain('已回退 1 个文件'),
    )
  })

  it('hides revert when nothing was applied', () => {
    render(
      <ChangeSetBlock
        changeSet={part({ status: 'rejected', files: [{ path: 'a.txt', op: 'update', status: 'rejected' }] })}
      />,
    )
    expect(screen.queryByText('回退本变更集')).toBeNull()
  })
})

describe('ChangeSetBlock — A-05 行数统计与只读 diff 入口', () => {
  it('shows total and per-file +added/-removed line counts by default', () => {
    render(<ChangeSetBlock changeSet={diffPart()} />)
    const total = screen.getByTestId('cs-line-counts')
    expect(total.textContent?.replace(/\s+/g, '')).toBe('+2-1')
    const fileA = screen.getByTestId('cs-file-counts-a.txt')
    expect(fileA.textContent?.replace(/\s+/g, '')).toBe('+2-1')
    const fileB = screen.getByTestId('cs-file-counts-b.txt')
    expect(fileB.textContent?.replace(/\s+/g, '')).toBe('+0-0')
  })

  it('hides line counts when changeSet.card.showLineCounts=false', () => {
    applyUiConfig({ changeSet: { card: { showLineCounts: false } } })
    render(<ChangeSetBlock changeSet={diffPart()} />)
    expect(screen.queryByTestId('cs-line-counts')).toBeNull()
    expect(screen.queryByTestId('cs-file-counts-a.txt')).toBeNull()
  })

  it('opens a read-only diff dialog from the card without review/comment controls', () => {
    render(<ChangeSetBlock changeSet={diffPart()} />)
    fireEvent.click(screen.getByTestId('cs-open-diff'))
    const dialog = screen.getByTestId('diff-viewer-dialog')
    expect(dialog).toBeTruthy()
    expect(screen.getByText('变更集 diff（只读）')).toBeTruthy()
    expect(dialog.textContent).toContain('a.txt')
    expect(dialog.textContent).toContain('new')
    expect(dialog.textContent).toContain('added')
    // 只读：无输入/评论框，且审阅按钮不会出现在查看器里
    expect(dialog.querySelector('input, textarea')).toBeNull()
    expect(screen.getByTestId('diff-total-counts').textContent?.replace(/\s+/g, '')).toBe('2个文件·+2-1')
    // 关闭按钮可关闭
    fireEvent.click(screen.getByTitle('关闭只读 diff'))
    expect(screen.queryByTestId('diff-viewer-dialog')).toBeNull()
  })

  it('caps huge diffs in both the inline preview and the read-only dialog (stats stay exact)', () => {
    const huge = Array.from({ length: 9000 }, (_, i) => `+line ${i}`).join('\n')
    const largePart = part({
      files: [
        {
          path: 'big.txt',
          op: 'update',
          status: 'pending',
          diff_text: `--- big.txt\n+++ big.txt\n@@ -0,0 +1,9000 @@\n${huge}\n`,
        },
      ],
    })
    render(<ChangeSetBlock changeSet={largePart} />)
    expect(screen.getByTestId('cs-line-counts').textContent?.replace(/\s+/g, '')).toBe('+9000-0')
    // 内联预览只渲染前 60 行
    const inlinePre = document.querySelector('[data-testid="cs-file-counts-big.txt"]')!.closest('.px-3')!.querySelector('pre')!
    expect(inlinePre.textContent!.split('\n')).toHaveLength(60)
    expect(screen.getByText(/仅预览前 60 行（共 \d+ 行）/)).toBeTruthy()

    fireEvent.click(screen.getByTestId('cs-open-diff'))
    const rendered = screen.getAllByTestId('diff-viewer-line')
    expect(rendered.length).toBeLessThanOrEqual(500)
    expect(screen.getByTestId('diff-truncated-notice').textContent).toContain('前 500 行')
  })
})
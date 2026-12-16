// ChangeSetBlock（G7 审阅 UI）契约。
//
// 锁住：落盘前逐文件批准/拒绝一次提交（未点的文件按拒绝，不做默许批准）、
// 终态只读 + 回退入口、以及提交流程把完整裁决集合交给 /respond。
import { describe, it, expect, vi, beforeEach } from 'vitest'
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
  respond.mockReset()
  revert.mockReset()
  respond.mockResolvedValue({ status: 'ok', set_id: 'cs1' })
  revert.mockResolvedValue({
    status: 'ok',
    set_id: 'cs1',
    result: { reverted: ['a.txt'], conflicts: [], errors: [] },
  })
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
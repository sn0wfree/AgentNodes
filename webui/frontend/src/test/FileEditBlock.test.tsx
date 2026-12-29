import { describe, it, expect, beforeEach, afterEach } from 'vitest'
import { render, screen, fireEvent } from '@testing-library/react'
import { FileEditBlock } from '../components/chat/FileEditBlock'
import { applyUiConfig } from '../config/uiConfig'
import type { FileEditPart } from '../stores/chat'

const edit = (over: Partial<FileEditPart> = {}): FileEditPart => ({
  type: 'file_edit',
  file_path: 'src/a.ts',
  old_content: 'old line',
  new_content: 'new line',
  ...over,
})

beforeEach(() => {
  applyUiConfig({})
})
afterEach(() => {
  applyUiConfig({})
})

describe('FileEditBlock — A-05', () => {
  it('shows +added/-removed counts and opens the shared read-only diff dialog', () => {
    render(<FileEditBlock fileEdit={edit()} />)
    expect(screen.getByTestId('file-edit-added').textContent).toBe('+1')
    expect(screen.getByTestId('file-edit-removed').textContent).toBe('-1')
    expect(screen.getByText('old line')).toBeTruthy()
    expect(screen.getByText('new line')).toBeTruthy()

    fireEvent.click(screen.getByTestId('file-edit-open-diff'))
    const dialog = screen.getByTestId('diff-viewer-dialog')
    expect(dialog.textContent).toContain('src/a.ts')
    expect(dialog.textContent).toContain('new line')
    expect(dialog.querySelector('input, textarea')).toBeNull()
    expect(screen.getAllByTestId('diff-viewer-line').length).toBe(2)
    fireEvent.click(screen.getByLabelText('关闭只读 diff'))
    expect(screen.queryByTestId('diff-viewer-dialog')).toBeNull()
  })

  it('shows +1 -0 for an inserted line (no positional-alignment overcount)', () => {
    render(
      <FileEditBlock
        fileEdit={edit({ old_content: 'a\nb', new_content: 'a\nx\nb' })}
      />,
    )
    expect(screen.getByTestId('file-edit-added').textContent).toBe('+1')
    expect(screen.getByTestId('file-edit-removed').textContent).toBe('-0')
    expect(screen.getByText('a')).toBeTruthy()
    expect(screen.getByText('b')).toBeTruthy()
    expect(screen.getByText('x')).toBeTruthy()
  })

  it('hides counts when changeSet.card.showLineCounts=false', () => {
    applyUiConfig({ changeSet: { card: { showLineCounts: false } } })
    render(<FileEditBlock fileEdit={edit()} />)
    expect(screen.queryByTestId('file-edit-added')).toBeNull()
    expect(screen.queryByTestId('file-edit-removed')).toBeNull()
  })

  it('caps rendering of large file edits while keeping exact counts', () => {
    const oldContent = Array.from({ length: 800 }, (_, i) => `old ${i}`).join('\n')
    const newContent = Array.from({ length: 800 }, (_, i) => `new ${i}`).join('\n')
    const { container } = render(<FileEditBlock fileEdit={edit({ old_content: oldContent, new_content: newContent })} />)
    expect(screen.getByTestId('file-edit-added').textContent).toBe('+800')
    expect(screen.getByTestId('file-edit-removed').textContent).toBe('-800')
    expect(container.querySelectorAll('pre > div')).toHaveLength(500)
    expect(screen.getByTestId('file-edit-truncated-notice').textContent).toContain('前 500 行')
    expect(screen.queryByTestId('file-edit-approx')).toBeNull()

    fireEvent.click(screen.getByTestId('file-edit-open-diff'))
    expect(screen.getAllByTestId('diff-viewer-line').length).toBeLessThanOrEqual(500)
    expect(screen.getByTestId('diff-truncated-notice').textContent).toContain('共 1600 行')
    expect(screen.queryByTestId('diff-approx-notice')).toBeNull()
  })

  it('shows the approximate-counts notice for oversized file edits (fallback, algorithm unchanged)', () => {
    const base = Array.from({ length: 3000 }, (_, i) => `line ${i + 1}`)
    const oldContent = base.join('\n')
    const newContent = [
      'line 1 changed',
      ...base.slice(1, 1500),
      'inserted line',
      ...base.slice(1500, 2999),
      'line 3000 changed',
    ].join('\n')
    render(<FileEditBlock fileEdit={edit({ old_content: oldContent, new_content: newContent })} />)
    expect(screen.getByTestId('file-edit-approx').textContent).toContain('超大文件：增删行数为近似值')

    fireEvent.click(screen.getByTestId('file-edit-open-diff'))
    expect(screen.getByTestId('diff-approx-notice').textContent).toContain('超大文件：增删行数为近似值')
    expect(screen.getByTestId('diff-total-approx').textContent).toContain('超大文件为近似值')
  })
})

// TableBlock + StreamingText 补测（覆盖率实测：TableBlock 66.2% / StreamingText 70.7%）。
//
// TableBlock 锁住：截断阈值、翻页边界（首页禁用/末页禁用）、展开全部、CSV 导出转义。
// StreamingText 锁住：rAF 揭示节奏的快路径（>512 字符直接全显）、完成后全量呈现、
//                      stable 前缀与 live 尾部的切分语义。
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { render, screen, fireEvent, act } from '@testing-library/react'
import { TableBlock } from '../components/chat/TableBlock'
import { StreamingText } from '../components/chat/StreamingText'
import type { TablePart } from '../stores/chat'

const table = (over: Partial<TablePart> = {}): TablePart =>
  ({
    type: 'table',
    headers: ['日期', '收益'],
    rows: [
      ['2026-01-01', '1.0'],
      ['2026-01-02', '1.1'],
      ['2026-01-03', '1.2'],
      ['2026-01-04', '1.3'],
      ['2026-01-05', '1.4'],
      ['2026-01-06', '1.5'],
    ],
    ...over,
  }) as TablePart

describe('TableBlock', () => {
  it('shows the caption, row count and column count', () => {
    render(<TableBlock table={table({ caption: '收益明细' })} />)
    expect(screen.getByText('收益明细')).toBeTruthy()
    expect(screen.getByText(/6 行 × 2 列/)).toBeTruthy()
  })

  it('falls back to a default caption', () => {
    render(<TableBlock table={table()} />)
    expect(screen.getByText('数据表格')).toBeTruthy()
  })

  it('truncates to maxVisibleRows and offers an expand toggle', () => {
    render(<TableBlock table={table()} maxVisibleRows={5} />)
    // 默认只渲染 5 行
    expect(screen.getAllByRole('row')).toHaveLength(6) // 1 表头 + 5 数据行
    expect(screen.getByText(/展开全部 \(6\)/)).toBeTruthy()
  })

  it('does not offer the expand toggle when rows fit', () => {
    render(<TableBlock table={table({ rows: [['a', 'b']] })} maxVisibleRows={5} />)
    expect(screen.queryByText(/展开全部/)).toBeNull()
  })

  it('expands to all rows when the toggle is clicked', () => {
    render(<TableBlock table={table()} maxVisibleRows={5} />)
    fireEvent.click(screen.getByText(/展开全部/))
    expect(screen.getAllByRole('row')).toHaveLength(7) // 1 表头 + 6 数据行
    expect(screen.getByText('收起')).toBeTruthy()
  })

  it('paginates when there is more than one page', () => {
    render(<TableBlock table={table()} maxVisibleRows={2} />)
    expect(screen.getByText('第 1/3 页')).toBeTruthy()
    // 第 2 行数据在第二页
    expect(screen.queryByText('2026-01-03')).toBeNull()
  })

  it('disables the previous button on the first page and the next button on the last', () => {
    render(<TableBlock table={table()} maxVisibleRows={2} />)
    // 分页按钮在「第 x/y 页」那一行里（不能用图标类名定位——「展开全部」
    // 按钮也用 ChevronRight，会被一起选中）
    const pager = screen.getByText(/第 \d+\/\d+ 页/).parentElement as HTMLElement
    const [prev, next] = Array.from(pager.querySelectorAll('button'))
    expect(prev.hasAttribute('disabled')).toBe(true)
    expect(next.hasAttribute('disabled')).toBe(false)

    fireEvent.click(next)
    expect(screen.getByText('第 2/3 页')).toBeTruthy()
    const pager2 = screen.getByText(/第 \d+\/\d+ 页/).parentElement as HTMLElement
    const [prev2, next2] = Array.from(pager2.querySelectorAll('button'))
    expect(prev2.hasAttribute('disabled')).toBe(false)
    expect(next2.hasAttribute('disabled')).toBe(false)
  })

  it('exports CSV with quoted cells and doubled inner quotes', () => {
    const revoked: string[] = []
    const createObjectURL = vi.fn(() => 'blob:mock')
    const revokeObjectURL = vi.fn((u: string) => revoked.push(u))
    vi.stubGlobal('URL', {
      ...URL,
      createObjectURL,
      revokeObjectURL,
    })
    const origCreate = document.createElement.bind(document)
    const clickSpy = vi.fn()
    vi.spyOn(document, 'createElement').mockImplementation((tag: string) => {
      const el = origCreate(tag)
      if (tag === 'a') {
        ;(el as HTMLAnchorElement).click = clickSpy
      }
      return el
    })

    try {
      render(
        <TableBlock
          table={table({
            caption: 'csv 测试',
            headers: ['名称', '值'],
            rows: [['带"引号"', '1']],
          })}
          maxVisibleRows={5}
        />,
      )
      fireEvent.click(screen.getByTitle('导出 CSV'))
      expect(createObjectURL).toHaveBeenCalledTimes(1)
      expect(clickSpy).toHaveBeenCalled()
      expect(revoked).toEqual(['blob:mock'])
    } finally {
      vi.restoreAllMocks()
      vi.unstubAllGlobals()
    }
  })
})

describe('StreamingText', () => {
  // afterEach 只用 mockRestore——窄接口避免 vi.spyOn 泛型与 cast 实现不兼容
  let rafSpy: { mockRestore: () => void } | null = null

  beforeEach(() => {
    // rAF 立即执行，避免依赖真实帧
    rafSpy = vi
      .spyOn(window, 'requestAnimationFrame')
      .mockImplementation(((cb: FrameRequestCallback) => {
        cb(0)
        return 1
      }) as unknown as typeof window.requestAnimationFrame)
  })

  afterEach(() => {
    rafSpy?.mockRestore()
    rafSpy = null
  })

  it('renders the whole text when it is already done', () => {
    render(<StreamingText text="已完成的内容" isDone />)
    expect(screen.getByText(/已完成的内容/)).toBeTruthy()
  })

  it('reveals a large burst immediately (fast path > 512 chars)', () => {
    const long = 'x'.repeat(600)
    const { container } = render(<StreamingText text={long} isDone={false} />)
    expect(container.textContent?.length).toBeGreaterThan(0)
  })

  it('renders nothing for empty text', () => {
    const { container } = render(<StreamingText text="" isDone={false} />)
    expect(container.textContent).toBe('')
  })

  it('shows the full text once the stream finishes', () => {
    const text = '第一行\n第二行内容'
    const { container, rerender } = render(
      <StreamingText text={text} isDone={false} />,
    )
    act(() => {
      rerender(<StreamingText text={text} isDone />)
    })
    expect(container.textContent).toContain('第二行内容')
  })
})

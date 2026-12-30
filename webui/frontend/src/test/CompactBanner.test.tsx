import { describe, it, expect, beforeEach, vi } from 'vitest'
import { render, screen, act } from '@testing-library/react'
import { CompactBanner } from '../components/chat/CompactBanner'
import { useChatStore } from '../stores/chat'
import { useSessionStore } from '../stores/session'

beforeEach(() => {
  useChatStore.setState({ lastCompaction: null } as any)
  useSessionStore.setState({ currentSessionId: null } as any)
})

describe('CompactBanner', () => {
  it('renders nothing when no compaction', () => {
    render(<CompactBanner />)
    expect(screen.queryByText('上下文已压缩')).toBeNull()
  })

  it('shows banner when lastCompaction is set', async () => {
    act(() => {
      useChatStore.setState({
        lastCompaction: { layer: 'llm_summarize(10->3)', timestamp: Date.now() },
      } as any)
    })
    render(<CompactBanner />)
    expect(screen.getByText('上下文已压缩: llm_summarize(10->3)')).toBeTruthy()
  })

  it('auto-dismisses after 5 seconds', async () => {
    vi.useFakeTimers()
    act(() => {
      useChatStore.setState({
        lastCompaction: { layer: 'microcompact(2)', timestamp: Date.now() },
      } as any)
    })
    render(<CompactBanner />)
    expect(screen.getByText('上下文已压缩: microcompact(2)')).toBeTruthy()

    act(() => {
      vi.advanceTimersByTime(5100)
    })

    expect(screen.queryByText('上下文已压缩: microcompact(2)')).toBeNull()
    vi.useRealTimers()
  })

  it('renders a danger banner when compaction failed and rolled back', () => {
    act(() => {
      useChatStore.setState({
        lastCompaction: {
          status: 'failed',
          layer: 'persist',
          error: 'RuntimeError: db down',
          timestamp: Date.now(),
        },
      } as any)
    })
    render(<CompactBanner />)
    expect(screen.getByTestId('compact-banner-failed')).toBeTruthy()
    expect(screen.getByText('上下文压缩失败，已保留完整历史：RuntimeError: db down')).toBeTruthy()
  })

  it('hides when the notice belongs to another session', () => {
    useSessionStore.setState({ currentSessionId: 's-b' } as any)
    act(() => {
      useChatStore.setState({
        lastCompaction: {
          status: 'success',
          layer: 'context',
          sessionId: 's-a',
          timestamp: Date.now(),
        },
      } as any)
    })
    render(<CompactBanner />)
    expect(screen.queryByTestId('compact-banner')).toBeNull()
  })
  it('shows the full long failure reason without single-line truncation', () => {
    const longError =
      'context_overflow: 上下文压缩后仍超出阈值 (195000 >= 186200 tokens)，本轮已截断 1 条超大工具结果（累计 1 条），仍无法容纳；已停止本轮，未丢弃历史消息'
    act(() => {
      useChatStore.setState({
        lastCompaction: {
          status: 'failed',
          layer: 'overflow',
          error: longError,
          timestamp: Date.now(),
        },
      } as any)
    })
    render(<CompactBanner />)
    const banner = screen.getByTestId('compact-banner-failed')
    const span = banner.querySelector('span') as HTMLElement
    expect(banner.className).toContain('items-start')
    expect(span.className).not.toContain('truncate')
    expect(span.className).toContain('break-words')
    expect(span.className).toContain('whitespace-pre-wrap')
    expect(span.textContent).toBe(
      `上下文压缩失败，已保留完整历史：${longError}`
    )
    expect(span.textContent).toContain('（累计 1 条）')
  })

  it('renders a warning banner when oversized tool results were truncated', () => {
    act(() => {
      useChatStore.setState({
        lastCompaction: {
          status: 'truncated',
          layer: 'tool_truncate',
          count: 2,
          tokensBefore: 195000,
          tokensAfter: 120000,
          threshold: 186200,
          error: '已截断 2 条超大工具结果；195000 → 120000 tokens；阈值 186200',
          timestamp: Date.now(),
        },
      } as any)
    })
    render(<CompactBanner />)
    expect(screen.getByTestId('compact-banner-truncated')).toBeTruthy()
    expect(screen.getByText('上下文超限：已截断 2 条超大工具结果（完整原文已保留）')).toBeTruthy()
  })

  it('renders truncated detail distinguishing estimate and conservative upper bound', () => {
    act(() => {
      useChatStore.setState({
        lastCompaction: {
          status: 'truncated',
          layer: 'tool_truncate',
          count: 1,
          tokensBefore: 195000,
          tokensAfter: 177552,
          tokensAfterUpper: 184298,
          threshold: 186200,
          error:
            '已截断 1 条超大工具结果；195000 → 估算 177552 / 保守上界 184298 tokens；阈值 186200',
          timestamp: Date.now(),
        },
      } as any)
    })
    render(<CompactBanner />)
    const detail = screen.getByTestId('compact-banner-truncated-detail')
    expect(detail.textContent).toContain('估算 177552')
    expect(detail.textContent).toContain('保守上界 184298')
    expect(screen.getByTestId('compact-banner-truncated').className).toContain('items-start')
  })
})

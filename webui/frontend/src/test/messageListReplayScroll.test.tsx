import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest'
import { render, act } from '@testing-library/react'

const scrollSpy = vi.hoisted(() => vi.fn())
const virtuosoProps = vi.hoisted(() => ({ followOutput: undefined as unknown }))
const sessionMock = vi.hoisted(() => ({ id: 'sess-1' as string | null }))

vi.mock('../contexts/ChatSessionContext', () => ({
  useChatSessionId: () => sessionMock.id,
}))

vi.mock('react-virtuoso', async () => {
  const React = await import('react')
  const Virtuoso = React.forwardRef((props: any, ref: any) => {
    React.useImperativeHandle(ref, () => ({ scrollToIndex: scrollSpy }))
    virtuosoProps.followOutput = props.followOutput
    return React.createElement(
      'div',
      { 'data-testid': 'virtuoso' },
      props.data.map((item: unknown, i: number) =>
        React.createElement('div', { key: i }, props.itemContent(i, item)),
      ),
    )
  })
  return { Virtuoso }
})

vi.mock('../components/chat/MessageBubble', () => ({
  MessageBubble: ({ message }: { message: { id: string } }) => <div>{message.id}</div>,
}))
vi.mock('../components/chat/AssistantMessage', () => ({
  AssistantMessage: ({ message }: { message: { id: string } }) => <div>{message.id}</div>,
}))
vi.mock('../components/chat/GoalMessage', () => ({
  GoalMessage: ({ message }: { message: { id: string } }) => <div>{message.id}</div>,
}))
vi.mock('../components/chat/QueuePauseBanner', () => ({ QueuePauseBanner: () => null }))
vi.mock('../components/chat/ContextUsageBar', () => ({ ContextUsageBar: () => null }))
vi.mock('../components/chat/CompactBanner', () => ({ CompactBanner: () => null }))
vi.mock('../components/chat/QuickStartChips', () => ({ QuickStartChips: () => null }))

import { MessageList } from '../components/chat/MessageList'
import { useChatStore, type Message } from '../stores/chat'
import { useLayoutStore } from '../stores/layout'
import { useSSEStore } from '../stores/sse'

const mk = (id: string, createdAt: number): Message => ({
  id,
  session_id: 'sess-1',
  role: 'user',
  parts: [],
  created_at: createdAt,
})

function seed(messages: Message[]) {
  useChatStore.setState({
    messages: new Map(messages.map((m) => [m.id, m])),
    streamingMessageId: null,
    queuePaused: new Map(),
    hasMore: new Map(),
    loadMoreMessages: vi.fn(),
  } as never)
}

beforeEach(() => {
  vi.useFakeTimers()
  scrollSpy.mockClear()
  virtuosoProps.followOutput = undefined
  sessionMock.id = 'sess-1'
  useLayoutStore.setState({ chatLayout: 'default' } as never)
  useSSEStore.setState({
    replayingSessions: new Set(),
    hydratingSessions: new Set(),
  })
  seed([])
})

afterEach(() => {
  vi.useRealTimers()
})

describe('MessageList replay scroll guard', () => {
  it('does not force-scroll when message list grows during replay', () => {
    useSSEStore.getState().setSessionReplaying('sess-1', true)
    render(<MessageList />)
    act(() => {
      seed([mk('m1', 1), mk('m2', 2), mk('m3', 3)])
    })
    act(() => {
      vi.advanceTimersByTime(100)
    })
    expect(scrollSpy).not.toHaveBeenCalled()
    expect(virtuosoProps.followOutput).toBe(false)
  })

  it('scrolls to bottom once replay finishes', () => {
    useSSEStore.getState().setSessionReplaying('sess-1', true)
    render(<MessageList />)
    act(() => {
      seed([mk('m1', 1), mk('m2', 2), mk('m3', 3)])
    })
    act(() => {
      vi.advanceTimersByTime(100)
    })
    expect(scrollSpy).not.toHaveBeenCalled()

    act(() => {
      useSSEStore.getState().setSessionReplaying('sess-1', false)
    })
    act(() => {
      vi.advanceTimersByTime(100)
    })
    expect(scrollSpy).toHaveBeenCalledWith({ index: 2, align: 'end' })
  })

  it('live list growth still scrolls to bottom', () => {
    render(<MessageList />)
    act(() => {
      seed([mk('m1', 1), mk('m2', 2)])
    })
    act(() => {
      vi.advanceTimersByTime(100)
    })
    expect(scrollSpy).toHaveBeenCalledWith({ index: 1, align: 'end' })
  })
})

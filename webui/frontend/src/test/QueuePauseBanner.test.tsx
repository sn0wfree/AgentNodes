import { describe, it, expect, beforeEach } from 'vitest'
import { render, screen } from '@testing-library/react'
import { QueuePauseBanner } from '../components/chat/QueuePauseBanner'
import { useChatStore } from '../stores/chat'
import { useSessionStore } from '../stores/session'
import { useComposerQueue } from '../stores/composerQueue'

describe('QueuePauseBanner', () => {
  beforeEach(() => {
    useChatStore.setState({
      queuePaused: new Map(),
      queueLengths: new Map(),
    })
    useSessionStore.setState({ currentSessionId: null })
    useComposerQueue.setState({ queues: new Map() })
  })

  it('renders the resume button', () => {
    render(<QueuePauseBanner />)
    expect(screen.getByTestId('queue-resume-btn')).toBeTruthy()
    expect(screen.getByText(/继续下一条/)).toBeTruthy()
  })

  it('shows pause label with pending count for the CURRENT session', () => {
    useChatStore.setState({
      queueLengths: new Map([['s1', 2], ['s2', 9]]),
    })
    useSessionStore.setState({ currentSessionId: 's1' })
    render(<QueuePauseBanner />)
    expect(screen.getByText(/剩余 2 条/)).toBeTruthy()
    // B12: must NOT show the max across sessions (9)
    expect(screen.queryByText(/剩余 9 条/)).toBeNull()
  })

  it('adds local A-04 queued messages to the paused count for the current session', () => {
    useChatStore.setState({
      queueLengths: new Map([['s1', 1]]),
    })
    useComposerQueue.setState({
      queues: new Map([
        ['s1', [{ id: 'q1', sessionId: 's1', content: 'queued', images: [], createdAt: 1 }]],
        ['s2', [{ id: 'q2', sessionId: 's2', content: 'other', images: [], createdAt: 1 }]],
      ]),
    })
    useSessionStore.setState({ currentSessionId: 's1' })
    render(<QueuePauseBanner />)
    expect(screen.getByText(/剩余 2 条/)).toBeTruthy()
    expect(screen.queryByText(/剩余 3 条/)).toBeNull()
  })
})
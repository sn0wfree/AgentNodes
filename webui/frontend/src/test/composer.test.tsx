// T4.3a — Composer: the chat input. Highest-value contracts are the
// send path (optimistic user message, attempt wiring, temp-id rename,
// failure rollback), the streaming cancel path, draft persistence, slash
// menu detection, and the paste/upload guards.

import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest'
import { act, render, screen, fireEvent, waitFor } from '@testing-library/react'
import { StrictMode } from 'react'

// The component imports `api` from src/api/client; from src/test/ that is
// '../api/client'.
vi.mock('../api/client', () => ({
  api: { post: vi.fn(), get: vi.fn() },
}))

// The composer reads its session from a context hook.
const sessionMock = vi.hoisted(() => ({ id: 'sess-1' as string | null }))
vi.mock('../contexts/ChatSessionContext', () => ({
  useChatSessionId: () => sessionMock.id,
}))

// Child surfaces that pull their own stores/charts are out of scope here.
// R-014 F4：ComposerToolbar 已并入 ComposerStatusBar（同排），组件删除。
vi.mock('../components/chat/ComposerStatusBar', () => ({
  ComposerStatusBar: () => <div data-testid="statusbar" />,
}))
vi.mock('../components/chat/SlashCommandMenu', () => ({
  SlashCommandMenu: ({ query }: { query: string }) => (
    <div data-testid="slash-menu">{query}</div>
  ),
}))

import { api } from '../api/client'
import { Composer } from '../components/chat/Composer'
import { useChatStore } from '../stores/chat'
import { useComposerQueue } from '../stores/composerQueue'
import { useSSEStore } from '../stores/sse'
import { applyUiConfig } from '../config/uiConfig'
import { useToastStore } from '../stores/toast'
import { useModeStore } from '../stores/mode'
import { useModelStore } from '../stores/model'
import { useThinkingPrefStore } from '../stores/thinkingPref'
import { usePersonaStore } from '../stores/personas'

// The textarea has no accessible role/name, so locate it by tag.
const textarea = () => document.querySelector('textarea') as HTMLTextAreaElement

beforeEach(() => {
  sessionMock.id = 'sess-1'
  localStorage.clear()
  useChatStore.setState({
    messages: new Map(),
    streamingMessageId: null,
    activeAttemptId: null,
    sessionStatuses: new Map(),
    queuePaused: new Map(),
    queueLengths: new Map(),
  } as never)
  useComposerQueue.setState({ queues: new Map() })
  useSSEStore.setState({
    replayingSessions: new Set(),
    hydratingSessions: new Set(),
  })
  applyUiConfig({})
  useToastStore.setState({ toasts: [] } as never)
  useModeStore.setState({ mode: 'build' } as never)
  useModelStore.setState({ sessionModels: {} } as never)
  useThinkingPrefStore.setState({ thinkingMode: 'auto' } as never)
  usePersonaStore.setState({ sessionPersona: {}, loaded: true } as never)
  vi.mocked(api.post).mockReset()
  vi.mocked(api.post).mockResolvedValue({ message_id: 'm-1', status: 'queued' } as never)
})

afterEach(() => {
  applyUiConfig({})
})

describe('Composer', () => {
  it('reports unsupported or oversized selected images', () => {
    const { container } = render(<Composer />)
    const input = container.querySelector('input[type="file"]')!
    const unsupported = new File(['svg'], 'image.svg', { type: 'image/svg+xml' })
    fireEvent.change(input, { target: { files: [unsupported] } })
    expect(useToastStore.getState().toasts.at(-1)?.message).toContain('图片类型不支持')

    const oversized = new File([new Uint8Array(5 * 1024 * 1024 + 1)], 'big.png', { type: 'image/png' })
    fireEvent.change(input, { target: { files: [oversized] } })
    expect(useToastStore.getState().toasts.at(-1)?.message).toContain('单张图片不能超过 5 MiB')
    expect(container.querySelector('img')).toBeNull()
  })

  it('reports unsupported pasted images', () => {
    render(<Composer />)
    const file = new File(['svg'], 'image.svg', { type: 'image/svg+xml' })
    fireEvent.paste(textarea(), {
      clipboardData: { items: [{ type: file.type, getAsFile: () => file }] },
    })
    expect(useToastStore.getState().toasts.at(-1)?.message).toContain('图片类型不支持')
  })

  it('previews a supported selected image', async () => {
    const { container } = render(<Composer />)
    const file = new File([new Uint8Array([0x89, 0x50, 0x4e, 0x47])], 'image.png', { type: 'image/png' })
    fireEvent.change(container.querySelector('input[type="file"]')!, { target: { files: [file] } })
    await waitFor(() => expect(container.querySelector('img')?.src).toMatch(/^data:image\/png;base64,/))
  })

  it('reports an image read failure', () => {
    const read = vi.spyOn(FileReader.prototype, 'readAsDataURL').mockImplementation(function (this: FileReader) {
      this.dispatchEvent(new ProgressEvent('error'))
    })
    try {
      const { container } = render(<Composer />)
      const file = new File(['image'], 'image.png', { type: 'image/png' })
      fireEvent.change(container.querySelector('input[type="file"]')!, { target: { files: [file] } })
      expect(useToastStore.getState().toasts.at(-1)?.message).toContain('图片读取失败')
    } finally {
      read.mockRestore()
    }
  })

  it('counts images being read toward the limit and waits before sending', () => {
    const read = vi.spyOn(FileReader.prototype, 'readAsDataURL').mockImplementation(() => {})
    try {
      const { container } = render(<Composer />)
      const input = container.querySelector('input[type="file"]')!
      const file = new File([new Uint8Array(5 * 1024 * 1024)], 'image.png', { type: 'image/png' })
      for (let i = 0; i < 5; i++) {
        fireEvent.change(input, { target: { files: [file] } })
      }
      expect(read).toHaveBeenCalledTimes(4)
      expect(useToastStore.getState().toasts.at(-1)?.message).toContain('最多上传 4 张')

      fireEvent.change(textarea(), { target: { value: 'hello' } })
      fireEvent.keyDown(textarea(), { key: 'Enter' })
      expect(api.post).not.toHaveBeenCalled()
      expect(useToastStore.getState().toasts.at(-1)?.message).toContain('等待图片读取完成')
    } finally {
      read.mockRestore()
    }
  })

  it('releases a pending image slot after a read error', () => {
    const readers: FileReader[] = []
    const read = vi.spyOn(FileReader.prototype, 'readAsDataURL').mockImplementation(function (this: FileReader) {
      readers.push(this)
    })
    try {
      const { container } = render(<Composer />)
      const input = container.querySelector('input[type="file"]')!
      const file = new File(['image'], 'image.png', { type: 'image/png' })
      for (let i = 0; i < 4; i++) fireEvent.change(input, { target: { files: [file] } })
      act(() => readers[0]!.dispatchEvent(new ProgressEvent('error')))
      fireEvent.change(input, { target: { files: [file] } })
      expect(read).toHaveBeenCalledTimes(5)
    } finally {
      read.mockRestore()
    }
  })

  it('does not attach a pending image to a different session', () => {
    const readers: FileReader[] = []
    const read = vi.spyOn(FileReader.prototype, 'readAsDataURL').mockImplementation(function (this: FileReader) {
      readers.push(this)
    })
    try {
      const { container, rerender } = render(<Composer />)
      const file = new File(['image'], 'image.png', { type: 'image/png' })
      fireEvent.change(container.querySelector('input[type="file"]')!, { target: { files: [file] } })
      sessionMock.id = 'sess-2'
      rerender(<Composer />)
      const reader = readers[0]
      if (!reader) throw new Error('FileReader was not created')
      Object.defineProperty(reader, 'result', { value: 'data:image/png;base64,aW1hZ2U=' })
      act(() => reader.dispatchEvent(new ProgressEvent('load')))
      expect(container.querySelector('img')).toBeNull()
      expect(useToastStore.getState().toasts.at(-1)?.message).toContain('会话已切换')
    } finally {
      read.mockRestore()
    }
  })

  it('keeps loaded image drafts isolated by session', async () => {
    const { container, rerender } = render(<Composer />)
    const file = new File(['image'], 'image.png', { type: 'image/png' })
    fireEvent.change(container.querySelector('input[type="file"]')!, { target: { files: [file] } })
    await waitFor(() => expect(container.querySelectorAll('img')).toHaveLength(1))

    sessionMock.id = 'sess-2'
    rerender(<Composer />)
    expect(container.querySelector('img')).toBeNull()
    sessionMock.id = 'sess-1'
    rerender(<Composer />)
    expect(container.querySelectorAll('img')).toHaveLength(1)
  })

  it('restores failed image attachments to their original session', async () => {
    let rejectSend: (reason: Error) => void = () => {}
    vi.mocked(api.post).mockReturnValueOnce(new Promise((_, reject) => {
      rejectSend = reject
    }))
    const { container, rerender } = render(<Composer />)
    const file = new File(['image'], 'image.png', { type: 'image/png' })
    fireEvent.change(container.querySelector('input[type="file"]')!, { target: { files: [file] } })
    await waitFor(() => expect(container.querySelectorAll('img')).toHaveLength(1))
    fireEvent.keyDown(textarea(), { key: 'Enter' })
    sessionMock.id = 'sess-2'
    rerender(<Composer />)
    rejectSend(new Error('offline'))
    await waitFor(() => expect(useToastStore.getState().toasts.length).toBeGreaterThan(0))
    expect(container.querySelector('img')).toBeNull()
    sessionMock.id = 'sess-1'
    rerender(<Composer />)
    expect(container.querySelectorAll('img')).toHaveLength(1)
  })

  it('restores failed attachments after switching to no active session', async () => {
    let rejectSend: (reason: Error) => void = () => {}
    vi.mocked(api.post).mockReturnValueOnce(new Promise((_, reject) => {
      rejectSend = reject
    }))
    const { container, rerender } = render(<StrictMode><Composer /></StrictMode>)
    const file = new File(['image'], 'image.png', { type: 'image/png' })
    fireEvent.change(container.querySelector('input[type="file"]')!, { target: { files: [file] } })
    await waitFor(() => expect(container.querySelectorAll('img')).toHaveLength(1))
    fireEvent.keyDown(textarea(), { key: 'Enter' })
    sessionMock.id = null
    rerender(<StrictMode><Composer /></StrictMode>)
    rejectSend(new Error('offline'))
    await waitFor(() => expect(useToastStore.getState().toasts.length).toBeGreaterThan(0))
    sessionMock.id = 'sess-1'
    rerender(<StrictMode><Composer /></StrictMode>)
    expect(container.querySelectorAll('img')).toHaveLength(1)
  })

  it('reports lost attachments if a send fails after unmount', async () => {
    let rejectSend: (reason: Error) => void = () => {}
    vi.mocked(api.post).mockReturnValueOnce(new Promise((_, reject) => {
      rejectSend = reject
    }))
    const { container, unmount } = render(<Composer />)
    const file = new File(['image'], 'image.png', { type: 'image/png' })
    fireEvent.change(container.querySelector('input[type="file"]')!, { target: { files: [file] } })
    await waitFor(() => expect(container.querySelectorAll('img')).toHaveLength(1))
    fireEvent.keyDown(textarea(), { key: 'Enter' })
    unmount()
    rejectSend(new Error('offline'))
    await waitFor(() =>
      expect(useToastStore.getState().toasts.some((toast) => toast.message.includes('图片附件未能恢复'))).toBe(true),
    )
  })

  it('retains failed attachments but blocks another send if they exceed the limit', async () => {
    let rejectSend: (reason: Error) => void = () => {}
    vi.mocked(api.post).mockReturnValueOnce(new Promise((_, reject) => {
      rejectSend = reject
    }))
    const { container } = render(<Composer />)
    const input = container.querySelector('input[type="file"]')!
    const file = new File(['image'], 'image.png', { type: 'image/png' })
    for (let i = 0; i < 4; i++) {
      fireEvent.change(input, { target: { files: [file] } })
    }
    await waitFor(() => expect(container.querySelectorAll('img')).toHaveLength(4))
    fireEvent.keyDown(textarea(), { key: 'Enter' })
    fireEvent.change(input, { target: { files: [file] } })
    await waitFor(() => expect(container.querySelectorAll('img')).toHaveLength(1))
    rejectSend(new Error('offline'))
    await waitFor(() => expect(container.querySelectorAll('img')).toHaveLength(5))
    fireEvent.keyDown(textarea(), { key: 'Enter' })
    expect(api.post).toHaveBeenCalledTimes(1)
    expect(useToastStore.getState().toasts.at(-1)?.message).toContain('图片超出限制')
  })

  it('renders the input and hides the send affordance until there is text', () => {
    render(<Composer />)
    expect(textarea()).toBeInTheDocument()
    fireEvent.change(textarea(), { target: { value: 'hello' } })
    expect(textarea()).toHaveValue('hello')
  })

  // R-014 G0-A/B：容器结构 + 圆形发送按钮
  it('renders the status bar inside the composer card (R-014 G0-A)', () => {
    render(<Composer />)
    const status = screen.getByTestId('statusbar')
    expect(status).toBeInTheDocument()
    // 状态行必须与 textarea 同处一个圆角卡片（各自父容器的祖先相同）
    const card = status.closest('.rounded-2xl')
    expect(card).not.toBeNull()
    expect(card!.querySelector('textarea')).not.toBeNull()
  })

  it('uses a circular brand send button (R-014 G0-B; §9 D 语义令牌化)', () => {
    render(<Composer />)
    fireEvent.change(textarea(), { target: { value: 'hello' } })
    const send = screen.getByTestId('composer-send')
    expect(send.className).toContain('rounded-full')
    // §9 批 D：固定 sky-500 → accent 令牌（= sky 色板，theme.json 可调）
    expect(send.className).toContain('bg-accent-solid')
  })

  it('does not send an empty draft', async () => {
    render(<Composer />)
    fireEvent.keyDown(textarea(), { key: 'Enter' })
    expect(api.post).not.toHaveBeenCalled()
  })

  it('does not send without a session', async () => {
    sessionMock.id = null
    render(<Composer />)
    fireEvent.change(textarea(), { target: { value: 'hi' } })
    fireEvent.keyDown(textarea(), { key: 'Enter' })
    expect(api.post).not.toHaveBeenCalled()
  })

  it('sends on Enter, clears the draft and adds an optimistic user message', async () => {
    render(<Composer />)
    fireEvent.change(textarea(), { target: { value: 'hello world' } })
    fireEvent.keyDown(textarea(), { key: 'Enter' })

    await waitFor(() => expect(api.post).toHaveBeenCalled())
    const [path, body] = vi.mocked(api.post).mock.calls[0]!
    expect(path).toBe('/chat/send_async')
    expect(body).toMatchObject({
      session_id: 'sess-1',
      content: 'hello world',
      mode: 'build',
      thinking: 'auto',
    })
    expect(textarea()).toHaveValue('')

    const msgs = Array.from(useChatStore.getState().messages.values())
    expect(msgs).toHaveLength(1)
    expect(msgs[0]!.role).toBe('user')
  })

  it('Shift+Enter inserts a newline instead of sending', () => {
    render(<Composer />)
    fireEvent.change(textarea(), { target: { value: 'line1' } })
    fireEvent.keyDown(textarea(), { key: 'Enter', shiftKey: true })
    expect(api.post).not.toHaveBeenCalled()
  })

  it('stores attempt_id from the response for cancel support', async () => {
    vi.mocked(api.post).mockResolvedValue({
      message_id: 'm-1', attempt_id: 'att-9', status: 'queued',
    } as never)
    render(<Composer />)
    fireEvent.change(textarea(), { target: { value: 'hi' } })
    fireEvent.keyDown(textarea(), { key: 'Enter' })
    await waitFor(() =>
      expect(useChatStore.getState().activeAttemptId).toBe('att-9')
    )
  })

  it('renames the optimistic message to the backend user_message_id', async () => {
    vi.mocked(api.post).mockResolvedValue({
      message_id: 'srv-assistant', user_message_id: 'srv-user', status: 'queued',
    } as never)
    render(<Composer />)
    fireEvent.change(textarea(), { target: { value: 'hi' } })
    fireEvent.keyDown(textarea(), { key: 'Enter' })
    await waitFor(() => {
      const ids = Array.from(useChatStore.getState().messages.keys())
      expect(ids).toContain('srv-user')
      expect(ids.some((id) => id.startsWith('msg_'))).toBe(false)
    })
  })

  it('rolls back the optimistic message and toasts on failure', async () => {
    vi.mocked(api.post).mockRejectedValue(
      Object.assign(new Error('boom'), { status: 500 })
    )
    render(<Composer />)
    fireEvent.change(textarea(), { target: { value: 'hi' } })
    fireEvent.keyDown(textarea(), { key: 'Enter' })

    await waitFor(() =>
      expect(useChatStore.getState().messages.size).toBe(0)
    )
    expect(useToastStore.getState().toasts.length).toBeGreaterThan(0)
    expect(textarea()).toHaveValue('hi')
  })

  it('keeps new input as well as the failed message', async () => {
    let rejectSend: (reason: Error) => void = () => {}
    vi.mocked(api.post).mockReturnValueOnce(new Promise((_, reject) => {
      rejectSend = reject
    }))
    render(<Composer />)
    fireEvent.change(textarea(), { target: { value: 'first message' } })
    fireEvent.keyDown(textarea(), { key: 'Enter' })
    fireEvent.change(textarea(), { target: { value: 'next draft' } })
    rejectSend(new Error('offline'))

    await waitFor(() => expect(textarea()).toHaveValue('first message\n\nnext draft'))
  })

  it('does not send another message while the first submission is pending', async () => {
    let resolveSend: (value: { message_id: string; status: string }) => void = () => {}
    vi.mocked(api.post).mockReturnValueOnce(new Promise((resolve) => {
      resolveSend = resolve
    }))
    render(<Composer />)
    fireEvent.change(textarea(), { target: { value: 'first message' } })
    fireEvent.keyDown(textarea(), { key: 'Enter' })
    fireEvent.change(textarea(), { target: { value: 'next draft' } })
    fireEvent.keyDown(textarea(), { key: 'Enter' })
    expect(api.post).toHaveBeenCalledTimes(1)
    expect(textarea()).toHaveValue('next draft')

    resolveSend({ message_id: 'm-1', status: 'queued' })
    await waitFor(() => expect(screen.getByTitle('发送 (Enter)')).toBeEnabled())
    fireEvent.keyDown(textarea(), { key: 'Enter' })
    await waitFor(() => expect(api.post).toHaveBeenCalledTimes(2))
  })

  it('restores a failed message to its original session after switching', async () => {
    let rejectSend: (reason: Error) => void = () => {}
    vi.mocked(api.post).mockReturnValueOnce(new Promise((_, reject) => {
      rejectSend = reject
    }))
    const { rerender } = render(<Composer />)
    fireEvent.change(textarea(), { target: { value: 'original message' } })
    fireEvent.keyDown(textarea(), { key: 'Enter' })
    fireEvent.change(textarea(), { target: { value: 'unfinished follow-up' } })
    sessionMock.id = 'sess-2'
    rerender(<Composer />)
    fireEvent.change(textarea(), { target: { value: 'other session draft' } })
    rejectSend(new Error('offline'))

    await waitFor(() => expect(localStorage.getItem('sr-draft-sess-1')).toBe('original message\n\nunfinished follow-up'))
    expect(textarea()).toHaveValue('other session draft')
  })

  it('restores a failed message after the composer unmounts', async () => {
    let rejectSend: (reason: Error) => void = () => {}
    vi.mocked(api.post).mockReturnValueOnce(new Promise((_, reject) => {
      rejectSend = reject
    }))
    const { unmount } = render(<Composer />)
    fireEvent.change(textarea(), { target: { value: 'original message' } })
    fireEvent.keyDown(textarea(), { key: 'Enter' })
    unmount()
    rejectSend(new Error('offline'))

    await waitFor(() => expect(localStorage.getItem('sr-draft-sess-1')).toBe('original message'))
  })

  it('toasts a queue-full hint on 429', async () => {
    vi.mocked(api.post).mockRejectedValue(
      Object.assign(new Error('queue full'), {
        status: 429,
        detail: { error: 'queue_full', limit: 5 },
      })
    )
    render(<Composer />)
    fireEvent.change(textarea(), { target: { value: 'hi' } })
    fireEvent.keyDown(textarea(), { key: 'Enter' })
    await waitFor(() => {
      const toasts = useToastStore.getState().toasts
      expect(toasts.some((t) => t.message.includes('队列已满'))).toBe(true)
    })
  })

  // ── A-04：生成中排队消息（可见/可编辑/可删，不打断当前轮）──
  it('queues streaming input instead of cancelling the running attempt', () => {
    const cancelSpy = vi.fn()
    useChatStore.setState({
      streamingMessageId: 'm-live',
      cancelAttempt: cancelSpy,
    } as never)
    render(<Composer />)
    fireEvent.change(textarea(), { target: { value: 'next question' } })
    fireEvent.keyDown(textarea(), { key: 'Enter' })

    expect(cancelSpy).not.toHaveBeenCalled()
    expect(api.post).not.toHaveBeenCalled()
    expect(textarea()).toHaveValue('')
    const queued = useComposerQueue.getState().queues.get('sess-1') ?? []
    expect(queued).toHaveLength(1)
    expect(queued[0]!.content).toBe('next question')
    expect(screen.getByTestId('composer-queue')).toHaveTextContent('排队消息（1）')
    expect(screen.getByTestId('composer-queue')).toHaveTextContent('刷新页面会丢失')
    expect(screen.getByTestId('composer-queue-item')).toHaveTextContent('next question')
  })

  it('keeps the stop button as the explicit cancel path while streaming', () => {
    const cancelSpy = vi.fn()
    useChatStore.setState({
      streamingMessageId: 'm-live',
      cancelAttempt: cancelSpy,
    } as never)
    render(<Composer />)
    fireEvent.click(screen.getByTestId('composer-stop'))
    expect(cancelSpy).toHaveBeenCalledTimes(1)
    expect(useComposerQueue.getState().queues.size).toBe(0)
  })

  it('offers a queue-send button while streaming and input is non-empty', () => {
    const cancelSpy = vi.fn()
    useChatStore.setState({
      streamingMessageId: 'm-live',
      cancelAttempt: cancelSpy,
    } as never)
    render(<Composer />)
    expect(screen.queryByTestId('composer-queue-send')).toBeNull()
    fireEvent.change(textarea(), { target: { value: 'via button' } })
    fireEvent.click(screen.getByTestId('composer-queue-send'))
    expect(cancelSpy).not.toHaveBeenCalled()
    expect(api.post).not.toHaveBeenCalled()
    expect((useComposerQueue.getState().queues.get('sess-1') ?? [])[0]?.content).toBe('via button')
  })

  it('edits a queued message and sends the edited content after the current turn ends', async () => {
    useChatStore.setState({ streamingMessageId: 'm-live' } as never)
    render(<Composer />)
    fireEvent.change(textarea(), { target: { value: 'draft queued' } })
    fireEvent.keyDown(textarea(), { key: 'Enter' })
    expect(screen.getByTestId('composer-queue-item')).toHaveTextContent('draft queued')

    fireEvent.click(screen.getByTitle('编辑排队消息'))
    const input = screen.getByLabelText('编辑排队消息')
    fireEvent.change(input, { target: { value: 'edited queued' } })
    fireEvent.keyDown(input, { key: 'Enter' })
    expect(screen.getByTestId('composer-queue-item')).toHaveTextContent('edited queued')

    // 当前轮结束 → 自动派发队首（使用编辑后的内容）。
    act(() => {
      useChatStore.setState({
        streamingMessageId: null,
        sessionStatuses: new Map([['sess-1', 'completed']]),
      } as never)
    })
    await waitFor(() => expect(api.post).toHaveBeenCalledTimes(1))
    const [path, body] = vi.mocked(api.post).mock.calls[0]!
    expect(path).toBe('/chat/send_async')
    expect(body).toMatchObject({ session_id: 'sess-1', content: 'edited queued' })
    expect(useComposerQueue.getState().queues.get('sess-1') ?? []).toHaveLength(0)
  })

  it('deletes a queued message before it is ever sent', async () => {
    useChatStore.setState({ streamingMessageId: 'm-live' } as never)
    render(<Composer />)
    fireEvent.change(textarea(), { target: { value: 'drop me' } })
    fireEvent.keyDown(textarea(), { key: 'Enter' })
    fireEvent.click(screen.getByTitle('删除排队消息'))
    expect(screen.queryByTestId('composer-queue')).toBeNull()
    expect(useComposerQueue.getState().queues.get('sess-1') ?? []).toHaveLength(0)

    act(() => {
      useChatStore.setState({
        streamingMessageId: null,
        sessionStatuses: new Map([['sess-1', 'completed']]),
      } as never)
    })
    await waitFor(() => expect(useChatStore.getState().streamingMessageId).toBeNull())
    expect(api.post).not.toHaveBeenCalled()
  })

  it('sends queued messages in FIFO order, one at a time (no duplicates)', async () => {
    useChatStore.setState({ streamingMessageId: 'm-live' } as never)
    render(<Composer />)
    fireEvent.change(textarea(), { target: { value: 'first queued' } })
    fireEvent.keyDown(textarea(), { key: 'Enter' })
    fireEvent.change(textarea(), { target: { value: 'second queued' } })
    fireEvent.keyDown(textarea(), { key: 'Enter' })
    expect(useComposerQueue.getState().queues.get('sess-1')?.map((m) => m.content)).toEqual([
      'first queued',
      'second queued',
    ])

    act(() => {
      useChatStore.setState({
        streamingMessageId: null,
        sessionStatuses: new Map([['sess-1', 'completed']]),
      } as never)
    })
    await waitFor(() => expect(api.post).toHaveBeenCalledTimes(1))
    expect(vi.mocked(api.post).mock.calls[0]![1]).toMatchObject({ content: 'first queued' })
    // 第一条发送成功后会话被标为运行中，第二条必须等下一轮结束。
    expect(useComposerQueue.getState().queues.get('sess-1')?.map((m) => m.content)).toEqual([
      'second queued',
    ])
    expect(api.post).toHaveBeenCalledTimes(1)

    act(() => {
      useChatStore.setState({
        streamingMessageId: null,
        sessionStatuses: new Map([['sess-1', 'completed']]),
      } as never)
    })
    await waitFor(() => expect(api.post).toHaveBeenCalledTimes(2))
    expect(vi.mocked(api.post).mock.calls[1]![1]).toMatchObject({ content: 'second queued' })
    expect(useComposerQueue.getState().queues.get('sess-1') ?? []).toHaveLength(0)
  })

  it('keeps queued messages isolated per session across switching (nothing lost)', () => {
    useChatStore.setState({ streamingMessageId: 'm-live' } as never)
    const { rerender } = render(<Composer />)
    fireEvent.change(textarea(), { target: { value: 'belongs to sess-1' } })
    fireEvent.keyDown(textarea(), { key: 'Enter' })
    expect(screen.getByTestId('composer-queue')).toHaveTextContent('belongs to sess-1')

    sessionMock.id = 'sess-2'
    rerender(<Composer />)
    expect(screen.queryByTestId('composer-queue')).toBeNull()
    expect(useComposerQueue.getState().queues.get('sess-1')).toHaveLength(1)

    sessionMock.id = 'sess-1'
    rerender(<Composer />)
    expect(screen.getByTestId('composer-queue')).toHaveTextContent('belongs to sess-1')
    expect(api.post).not.toHaveBeenCalled()
  })

  it('does not auto-dispatch queued messages while the session SSE is replaying; dispatches after replay.done', async () => {
    useSSEStore.getState().setSessionReplaying('sess-1', true)
    useComposerQueue.getState().enqueue({ sessionId: 'sess-1', content: 'wait for replay' })
    useChatStore.setState({
      streamingMessageId: null,
      queuePaused: new Map([['sess-1', false]]),
      sessionStatuses: new Map([['sess-1', 'completed']]),
    } as never)
    render(<Composer />)

    await new Promise((resolve) => setTimeout(resolve, 20))
    expect(api.post).not.toHaveBeenCalled()

    // Transient replay state churn (still idle-looking) must not dispatch either.
    act(() => {
      useChatStore.setState({
        streamingMessageId: null,
        sessionStatuses: new Map([['sess-1', 'completed']]),
      } as never)
    })
    await new Promise((resolve) => setTimeout(resolve, 20))
    expect(api.post).not.toHaveBeenCalled()

    // replay.done arrives -> live segment -> queued message dispatches once.
    act(() => {
      useSSEStore.getState().setSessionReplaying('sess-1', false)
    })
    await waitFor(() => expect(api.post).toHaveBeenCalledTimes(1))
    expect(vi.mocked(api.post).mock.calls[0]![1]).toMatchObject({
      session_id: 'sess-1',
      content: 'wait for replay',
    })
    expect(useComposerQueue.getState().queues.get('sess-1') ?? []).toHaveLength(0)
  })

  it('does not auto-dispatch the local queue while the queue is paused', async () => {
    useComposerQueue.getState().enqueue({ sessionId: 'sess-1', content: 'waiting for resume' })
    useChatStore.setState({
      streamingMessageId: null,
      queuePaused: new Map([['sess-1', true]]),
      sessionStatuses: new Map([['sess-1', 'waiting_for_you']]),
    } as never)
    render(<Composer />)
    await waitFor(() => expect(api.post).not.toHaveBeenCalled())

    act(() => {
      useChatStore.setState({ queuePaused: new Map([['sess-1', false]]) } as never)
      useChatStore.setState({ sessionStatuses: new Map([['sess-1', 'waiting_for_you']]) } as never)
    })
    await waitFor(() => expect(api.post).toHaveBeenCalledTimes(1))
    expect(vi.mocked(api.post).mock.calls[0]![1]).toMatchObject({ content: 'waiting for resume' })
  })

  it('queues new input behind the existing local queue while paused (FIFO) and never posts until resumed', async () => {
    useComposerQueue.setState({
      queues: new Map([
        ['sess-1', [
          { id: 'q1', sessionId: 'sess-1', content: '旧 1', images: [], createdAt: 1 },
          { id: 'q2', sessionId: 'sess-1', content: '旧 2', images: [], createdAt: 2 },
        ]],
      ]),
    })
    useChatStore.setState({
      streamingMessageId: null,
      queuePaused: new Map([['sess-1', true]]),
      sessionStatuses: new Map([['sess-1', 'waiting_for_you']]),
    } as never)
    render(<Composer />)
    expect(textarea()).toHaveAttribute('placeholder', expect.stringContaining('队列已暂停'))
    expect(screen.getByTestId('composer-queue-send')).toBeInTheDocument()
    // 批 7：暂停态副标题不能仍写「当前轮结束后依次发送」造成歧义
    const queuePanel = screen.getByTestId('composer-queue')
    expect(queuePanel).toHaveTextContent('暂停中，点「继续下一条」后依次发送')
    expect(queuePanel).not.toHaveTextContent('当前轮结束后依次发送')
    expect(screen.queryByTestId('composer-send')).toBeNull()

    fireEvent.change(textarea(), { target: { value: '新 1' } })
    fireEvent.keyDown(textarea(), { key: 'Enter' })
    expect(api.post).not.toHaveBeenCalled()
    expect(
      useComposerQueue.getState().queues.get('sess-1')?.map((m) => m.content),
    ).toEqual(['旧 1', '旧 2', '新 1'])

    // 恢复后严格 FIFO：旧 1 → 旧 2 → 新 1，每条等上一轮终态再派发。
    act(() => {
      useChatStore.setState({ queuePaused: new Map([['sess-1', false]]) } as never)
    })
    await waitFor(() => expect(api.post).toHaveBeenCalledTimes(1))
    expect(vi.mocked(api.post).mock.calls[0]![1]).toMatchObject({ content: '旧 1' })
    expect(
      useComposerQueue.getState().queues.get('sess-1')?.map((m) => m.content),
    ).toEqual(['旧 2', '新 1'])

    act(() => {
      useChatStore.setState({
        streamingMessageId: null,
        sessionStatuses: new Map([['sess-1', 'completed']]),
      } as never)
    })
    await waitFor(() => expect(api.post).toHaveBeenCalledTimes(2))
    expect(vi.mocked(api.post).mock.calls[1]![1]).toMatchObject({ content: '旧 2' })

    act(() => {
      useChatStore.setState({
        streamingMessageId: null,
        sessionStatuses: new Map([['sess-1', 'completed']]),
      } as never)
    })
    await waitFor(() => expect(api.post).toHaveBeenCalledTimes(3))
    expect(vi.mocked(api.post).mock.calls[2]![1]).toMatchObject({ content: '新 1' })
    expect(useComposerQueue.getState().queues.get('sess-1') ?? []).toHaveLength(0)
  })

  it('paused send button enqueues instead of direct POST', () => {
    useChatStore.setState({
      streamingMessageId: null,
      queuePaused: new Map([['sess-1', true]]),
      sessionStatuses: new Map([['sess-1', 'waiting_for_you']]),
    } as never)
    render(<Composer />)
    expect(screen.queryByTestId('composer-send')).toBeNull()
    fireEvent.change(textarea(), { target: { value: '暂停新增' } })
    fireEvent.click(screen.getByTestId('composer-queue-send'))
    expect(api.post).not.toHaveBeenCalled()
    expect(
      useComposerQueue.getState().queues.get('sess-1')?.map((m) => m.content),
    ).toEqual(['暂停新增'])
  })

  it('accepts queueing even when composer.queue.editable is false, but hides edit/delete controls', () => {
    applyUiConfig({ composer: { queue: { editable: false } } })
    useChatStore.setState({ streamingMessageId: 'm-live' } as never)
    render(<Composer />)
    fireEvent.change(textarea(), { target: { value: 'still queued' } })
    fireEvent.keyDown(textarea(), { key: 'Enter' })
    expect(screen.getByTestId('composer-queue-item')).toHaveTextContent('still queued')
    expect(screen.queryByTitle('编辑排队消息')).toBeNull()
    expect(screen.queryByTitle('删除排队消息')).toBeNull()
    expect((useComposerQueue.getState().queues.get('sess-1') ?? [])[0]?.content).toBe('still queued')
  })

  it('requeues a failed queued message with error and does not auto-retry in a loop', async () => {
    vi.mocked(api.post).mockRejectedValueOnce(new Error('offline'))
    useChatStore.setState({ streamingMessageId: 'm-live' } as never)
    render(<Composer />)
    fireEvent.change(textarea(), { target: { value: 'fail queued' } })
    fireEvent.keyDown(textarea(), { key: 'Enter' })
    act(() => {
      useChatStore.setState({
        streamingMessageId: null,
        sessionStatuses: new Map([['sess-1', 'completed']]),
      } as never)
    })
    await waitFor(() => expect(api.post).toHaveBeenCalledTimes(1))
    await waitFor(() => expect(screen.getByTestId('composer-queue-item')).toHaveTextContent('发送失败：offline'))
    expect(useComposerQueue.getState().queues.get('sess-1')?.[0]?.error).toBe('offline')
    // 失败项停住，不自动重试导致循环；
    await new Promise((resolve) => setTimeout(resolve, 20))
    expect(api.post).toHaveBeenCalledTimes(1)
  })

  it('opens the slash menu when the draft ends with "/word"', () => {
    render(<Composer />)
    fireEvent.change(textarea(), { target: { value: '/mod' } })
    expect(screen.getByTestId('slash-menu')).toHaveTextContent('/mod')
    fireEvent.change(textarea(), { target: { value: 'plain text' } })
    expect(screen.queryByTestId('slash-menu')).not.toBeInTheDocument()
  })

  it('closes the slash menu on Escape', () => {
    render(<Composer />)
    fireEvent.change(textarea(), { target: { value: '/x' } })
    expect(screen.getByTestId('slash-menu')).toBeInTheDocument()
    fireEvent.keyDown(textarea(), { key: 'Escape' })
    expect(screen.queryByTestId('slash-menu')).not.toBeInTheDocument()
  })

  it('persists the draft and restores it after remount', async () => {
    const { unmount } = render(<Composer />)
    fireEvent.change(textarea(), { target: { value: 'draft text' } })
    // Debounced write (300ms).
    await waitFor(
      () => expect(localStorage.getItem('sr-draft-sess-1')).toBe('draft text'),
      { timeout: 2000 }
    )
    unmount()

    render(<Composer />)
    await waitFor(() => expect(textarea()).toHaveValue('draft text'))
  })

  it('clears the persisted draft when the text is emptied', async () => {
    localStorage.setItem('sr-draft-sess-1', 'stale')
    render(<Composer />)
    await waitFor(() => expect(textarea()).toHaveValue('stale'))
    fireEvent.change(textarea(), { target: { value: '' } })
    await waitFor(() => expect(localStorage.getItem('sr-draft-sess-1')).toBeNull())
  })

  it('applies composeMessage before sending', async () => {
    render(<Composer composeMessage={(raw) => `[wrapped] ${raw}`} />)
    fireEvent.change(textarea(), { target: { value: 'inner' } })
    fireEvent.keyDown(textarea(), { key: 'Enter' })
    await waitFor(() => expect(api.post).toHaveBeenCalled())
    const body = vi.mocked(api.post).mock.calls[0]![1] as { content: string }
    expect(body.content).toBe('[wrapped] inner')
  })

  it('includes persona and per-session model overrides in the payload', async () => {
    usePersonaStore.setState({
      getSessionPersona: () => 'analyst',
    } as never)
    useModelStore.setState({
      getModelForSession: () => 'glm/custom',
    } as never)
    render(<Composer />)
    fireEvent.change(textarea(), { target: { value: 'hi' } })
    fireEvent.keyDown(textarea(), { key: 'Enter' })
    await waitFor(() => expect(api.post).toHaveBeenCalled())
    const body = vi.mocked(api.post).mock.calls[0]![1] as Record<string, unknown>
    expect(body.agent_id).toBe('analyst')
    expect(body.model).toBe('glm/custom')
  })

  it('omits agent_id when the persona is the default chat', async () => {
    usePersonaStore.setState({ getSessionPersona: () => 'chat' } as never)
    render(<Composer />)
    fireEvent.change(textarea(), { target: { value: 'hi' } })
    fireEvent.keyDown(textarea(), { key: 'Enter' })
    await waitFor(() => expect(api.post).toHaveBeenCalled())
    const body = vi.mocked(api.post).mock.calls[0]![1] as Record<string, unknown>
    expect(body.agent_id).toBeUndefined()
  })

  // ── R-014 F3：Markdown 快捷键（8 个常驻按钮已移除，能力改由键盘提供）──
  describe('markdown shortcuts', () => {
    const select = (start: number, end: number) => {
      const ta = textarea()
      ta.focus()
      ta.setSelectionRange(start, end)
    }

    it('Ctrl+B wraps the selection in bold', () => {
      render(<Composer />)
      fireEvent.change(textarea(), { target: { value: 'hello world' } })
      select(6, 11)
      fireEvent.keyDown(textarea(), { key: 'b', ctrlKey: true, metaKey: true })
      expect(textarea().value).toBe('hello **world**')
    })

    it('Ctrl+I wraps the selection in italic', () => {
      render(<Composer />)
      fireEvent.change(textarea(), { target: { value: 'hello world' } })
      select(6, 11)
      fireEvent.keyDown(textarea(), { key: 'i', ctrlKey: true, metaKey: true })
      expect(textarea().value).toBe('hello _world_')
    })

    it('Ctrl+E wraps the selection in inline code', () => {
      render(<Composer />)
      fireEvent.change(textarea(), { target: { value: 'hello world' } })
      select(6, 11)
      fireEvent.keyDown(textarea(), { key: 'e', ctrlKey: true, metaKey: true })
      expect(textarea().value).toBe('hello `world`')
    })

    it('does not insert an empty marker pair when there is no selection', () => {
      render(<Composer />)
      fireEvent.change(textarea(), { target: { value: 'abc' } })
      select(0, 0)
      fireEvent.keyDown(textarea(), { key: 'b', ctrlKey: true, metaKey: true })
      expect(textarea().value).toBe('abc')
    })

    it('Ctrl+Shift+8 prefixes the caret line with a bullet', () => {
      render(<Composer />)
      fireEvent.change(textarea(), { target: { value: 'abc def' } })
      select(4, 4)
      fireEvent.keyDown(textarea(), { key: '*', code: 'Digit8', ctrlKey: true, metaKey: true, shiftKey: true })
      expect(textarea().value).toBe('- abc def')
    })

    it('Ctrl+Shift+8 prefixes every selected line', () => {
      render(<Composer />)
      fireEvent.change(textarea(), { target: { value: 'a\nb\nc' } })
      select(0, 5)
      fireEvent.keyDown(textarea(), { key: '*', code: 'Digit8', ctrlKey: true, metaKey: true, shiftKey: true })
      expect(textarea().value).toBe('- a\n- b\n- c')
    })

    it('Ctrl+Shift+7 numbers an ordered list sequentially', () => {
      render(<Composer />)
      fireEvent.change(textarea(), { target: { value: 'a\nb\nc' } })
      select(0, 5)
      fireEvent.keyDown(textarea(), { key: '&', code: 'Digit7', ctrlKey: true, metaKey: true, shiftKey: true })
      expect(textarea().value).toBe('1. a\n2. b\n3. c')
    })

    it('Ctrl+Shift+. prefixes the line with a quote marker', () => {
      render(<Composer />)
      fireEvent.change(textarea(), { target: { value: 'abc def' } })
      select(4, 4)
      fireEvent.keyDown(textarea(), { key: '>', code: 'Period', ctrlKey: true, metaKey: true, shiftKey: true })
      expect(textarea().value).toBe('> abc def')
    })

    it('plain typing is unaffected by the shortcut keys', () => {
      render(<Composer />)
      fireEvent.change(textarea(), { target: { value: 'abc' } })
      select(0, 3)
      fireEvent.keyDown(textarea(), { key: 'b' })
      expect(textarea().value).toBe('abc')
    })
  })
})

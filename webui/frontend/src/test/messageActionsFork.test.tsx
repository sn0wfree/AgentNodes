// MessageActions fork 动作补测（覆盖率实测 80%；fork 三动作是 2026-11-28
// 新增代码，未测分支集中在 retryTurn / forkFromHere / allowFork 门控）。
//
// 锁住的契约：
//   * fork 由配置门控：allowFork=false 时两个 fork 按钮不渲染。
//   * retryTurn：fork(before) → 打开新会话 → 在**新会话**上重发原内容；
//     无前置用户消息时报错不调 fork。
//   * forkFromHere：fork(after) → 打开新会话；失败时报「分叉失败」。
//   * 复制为 Markdown：thinking 包 <details>、tool_call 折叠为引用行。
//   * 赞/踩写入 localStorage 且可再点取消。
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, fireEvent, waitFor } from '@testing-library/react'

const post = vi.hoisted(() => vi.fn())
const forkAt = vi.hoisted(() => vi.fn())
const openForkedSession = vi.hoisted(() => vi.fn())
const clipboard = vi.fn()

vi.mock('../api/client', () => ({ api: { post } }))
vi.mock('../components/chat/forkActions', () => ({
  forkAt,
  openForkedSession,
}))
// MessageActions 直接调 navigator.clipboard.writeText（不走 hook）。
Object.assign(navigator, { clipboard: { writeText: clipboard } })
// MessageActions 从 context 取当前会话 id —— 无 Provider 时返回 null
// 会让 fork 动作早退，测试里用可控 mock 提供固定会话。
const sessionMock = vi.hoisted(() => ({ id: 'sess-1' as string | null }))
vi.mock('../contexts/ChatSessionContext', () => ({
  useChatSessionId: () => sessionMock.id,
}))

import { MessageActions } from '../components/chat/MessageActions'
import { useChatStore } from '../stores/chat'
import { useToastStore } from '../stores/toast'
import { chatUiConfig } from '../components/chat/chatUiConfig'
import type { Message } from '../stores/chat'

const forkBackup = JSON.parse(JSON.stringify(chatUiConfig.fork))

function msg(over: Partial<Message> & { id: string; created_at: number }): Message {
  return {
    session_id: 'sess-1',
    role: 'assistant',
    parts: [],
    ...over,
  } as Message
}

function seedStore(assistant: Message, user?: Message): void {
  useChatStore.setState((s) => {
    const m = new Map(s.messages)
    if (user) m.set(user.id, user)
    m.set(assistant.id, assistant)
    return { messages: m }
  })
}

describe('MessageActions — fork 门控与动作', () => {
  beforeEach(() => {
    post.mockReset().mockResolvedValue({})
    forkAt.mockReset().mockResolvedValue({
      new_session_id: 'new-1',
      title: '分叉会话',
      at_seq: 5,
      copied_events: 10,
      forked_from: 'sess-1',
      message_count: 3,
    })
    openForkedSession.mockReset().mockResolvedValue(undefined)
    clipboard.mockReset().mockResolvedValue(undefined)
    localStorage.clear()
    useChatStore.setState({ messages: new Map(), streamingMessageId: null } as never)
    useToastStore.setState({ toasts: [] } as never)
    chatUiConfig.fork = JSON.parse(JSON.stringify(forkBackup))
  })

  const assistantMsg = msg({
    id: 'a1',
    created_at: 20,
    parts: [{ type: 'text', text: '回答内容' } as never],
  })
  const userMsg = msg({
    id: 'u1',
    role: 'user',
    created_at: 10,
    parts: [{ type: 'text', text: '原始提问' } as never],
  })

  it('allowFork=false hides both fork buttons (config gating)', () => {
    seedStore(assistantMsg, userMsg)
    chatUiConfig.fork!.visibility.allowFork = false
    render(<MessageActions message={assistantMsg} alwaysVisible />)
    expect(screen.queryByTitle('重试本回合（仅重发文本）')).toBeNull()
    expect(screen.queryByTitle('从此分叉')).toBeNull()
    // 非 fork 按钮不受影响
    expect(screen.getByTitle('重新生成')).toBeTruthy()
    expect(screen.getByTitle('复制为 Markdown')).toBeTruthy()
  })

  it('allowFork=true shows both fork buttons', () => {
    seedStore(assistantMsg, userMsg)
    render(<MessageActions message={assistantMsg} alwaysVisible />)
    expect(screen.getByTitle('重试本回合（仅重发文本）')).toBeTruthy()
    expect(screen.getByTitle('从此分叉')).toBeTruthy()
  })

  it('retryTurn forks "before", opens the new session and resends there', async () => {
    seedStore(assistantMsg, userMsg)
    render(<MessageActions message={assistantMsg} alwaysVisible />)
    fireEvent.click(screen.getByTitle('重试本回合（仅重发文本）'))
    await waitFor(() => expect(forkAt).toHaveBeenCalledTimes(1))
    expect(forkAt).toHaveBeenCalledWith('sess-1', 'a1', 'before')
    await waitFor(() => expect(openForkedSession).toHaveBeenCalledWith('new-1'))
    // 重发目标是**新会话**，不是原会话
    expect(post).toHaveBeenCalledWith('/chat/send_async', {
      session_id: 'new-1',
      content: '原始提问',
    })
    await waitFor(() =>
      expect(useToastStore.getState().toasts.some((t) => t.type === 'success')).toBe(true),
    )
  })

  it('retryTurn errors out without a preceding user message (no fork call)', async () => {
    seedStore(assistantMsg) // 没有用户消息
    render(<MessageActions message={assistantMsg} alwaysVisible />)
    fireEvent.click(screen.getByTitle('重试本回合（仅重发文本）'))
    await waitFor(() =>
      expect(
        useToastStore.getState().toasts.some((t) => t.message.includes('找不到可重发')),
      ).toBe(true),
    )
    expect(forkAt).not.toHaveBeenCalled()
    expect(post).not.toHaveBeenCalled()
  })

  it('forkFromHere forks "after" and opens the new session (no resend)', () => {
    seedStore(assistantMsg, userMsg)
    render(<MessageActions message={assistantMsg} alwaysVisible />)
    fireEvent.click(screen.getByTitle('从此分叉'))
    return waitFor(() => {
      expect(forkAt).toHaveBeenCalledWith('sess-1', 'a1', 'after')
      expect(openForkedSession).toHaveBeenCalledWith('new-1')
      expect(post).not.toHaveBeenCalled()
    })
  })

  it('forkFromHere surfaces a failure toast when the fork fails', async () => {
    seedStore(assistantMsg, userMsg)
    forkAt.mockRejectedValueOnce(new Error('busy'))
    render(<MessageActions message={assistantMsg} alwaysVisible />)
    fireEvent.click(screen.getByTitle('从此分叉'))
    await waitFor(() =>
      expect(
        useToastStore.getState().toasts.some((t) => t.message.includes('分叉失败')),
      ).toBe(true),
    )
    expect(openForkedSession).not.toHaveBeenCalled()
  })

  it('copies as Markdown: thinking wraps in details, tool_call collapses to a quote line', async () => {
    const rich = msg({
      id: 'a2',
      created_at: 30,
      parts: [
        { type: 'thinking', text: '内心独白' } as never,
        { type: 'text', text: '正文' } as never,
        { type: 'tool_call', name: 'alpha_calc' } as never,
      ],
    })
    seedStore(rich)
    render(<MessageActions message={rich} alwaysVisible />)
    fireEvent.click(screen.getByTitle('复制为 Markdown'))
    await waitFor(() => expect(clipboard).toHaveBeenCalledTimes(1))
    const md = clipboard.mock.calls[0][0] as string
    expect(md).toContain('<details><summary>Thinking</summary>')
    expect(md).toContain('内心独白')
    expect(md).toContain('正文')
    expect(md).toContain('> 🔧 alpha_calc')
  })

  it('vote persists to localStorage and a second click clears it', () => {
    seedStore(assistantMsg)
    render(<MessageActions message={assistantMsg} alwaysVisible />)
    fireEvent.click(screen.getByTitle('有帮助'))
    expect(localStorage.getItem('sr-msg-vote-a1')).toBe('up')
    expect(screen.getByTitle('有帮助').className).toContain('text-success-fg')
    // 再点一次取消
    fireEvent.click(screen.getByTitle('有帮助'))
    expect(localStorage.getItem('sr-msg-vote-a1')).toBeNull()
  })
})

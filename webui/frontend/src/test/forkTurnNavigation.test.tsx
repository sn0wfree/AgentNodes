// 分叉 / 回合导航（2026-11-28 B2）——配置回退 + 三动作接线。
// 配置是共享单例：改动用深拷贝备份还原（模式同 MessageBubble.test.tsx）。
import { describe, it, expect, afterEach, vi, beforeEach } from 'vitest'
import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import { MessageActions } from '../components/chat/MessageActions'
import { MessageBubble } from '../components/chat/MessageBubble'
import { ChatSessionProvider } from '../contexts/ChatSessionContext'
import { chatUiConfig, getForkConfig } from '../components/chat/chatUiConfig'
import { useChatStore } from '../stores/chat'
import { useToastStore } from '../stores/toast'
import type { Message } from '../stores/chat'

vi.mock('../api/client', () => ({
  api: { post: vi.fn().mockResolvedValue({}) },
}))

vi.mock('../components/chat/forkActions', () => ({
  forkAt: vi.fn(),
  openForkedSession: vi.fn().mockResolvedValue(undefined),
  prefillDraft: vi.fn(),
}))

import { api } from '../api/client'
import { forkAt, openForkedSession, prefillDraft } from '../components/chat/forkActions'

const userMsg: Message = {
  id: 'm0',
  session_id: 's1',
  role: 'user',
  parts: [{ type: 'text', id: 't0', text: '原问题' }],
  created_at: 1700000000,
}
const assistantMsg: Message = {
  id: 'm1',
  session_id: 's1',
  role: 'assistant',
  parts: [{ type: 'text', id: 't1', text: '原回答' }],
  created_at: 1700000001,
}

function renderActions() {
  return render(
    <ChatSessionProvider sessionId="s1">
      <MessageActions message={assistantMsg} alwaysVisible />
    </ChatSessionProvider>,
  )
}

function renderBubbleEditing() {
  return render(
    <ChatSessionProvider sessionId="s1">
      <MessageBubble message={userMsg} layout="bubble" />
    </ChatSessionProvider>,
  )
}

// ── 配置单例备份还原 ──
const forkBackup = JSON.parse(JSON.stringify(chatUiConfig.fork ?? null))
afterEach(() => {
  // 删除后恢复：直接 re-assign 会把备份别名到单例（泄漏）
  if (forkBackup === null) {
    delete (chatUiConfig as { fork?: unknown }).fork
  } else {
    chatUiConfig.fork = JSON.parse(JSON.stringify(forkBackup))
  }
  vi.clearAllMocks()
})

describe('getForkConfig', () => {
  it('JSON 缺 fork 段时回退代码内默认（allowFork=true）', () => {
    delete (chatUiConfig as { fork?: unknown }).fork
    const cfg = getForkConfig()
    expect(cfg.visibility.allowFork).toBe(true)
    expect(cfg.labels.retryTurn).toBe('重试本回合（仅重发文本）')
  })

  it('JSON 有 fork 段时原样返回', () => {
    chatUiConfig.fork = {
      labels: {
        forkFromHere: 'F',
        retryTurn: 'R',
        editAndFork: 'E',
        forkedToast: 'T',
        draftSaveFailed: 'D',
      },
      visibility: { allowFork: false },
    }
    expect(getForkConfig().visibility.allowFork).toBe(false)
    expect(getForkConfig().labels.retryTurn).toBe('R')
  })
})

describe('MessageActions — 分叉按钮', () => {
  beforeEach(() => {
    useChatStore.setState({
      messages: new Map([
        ['m0', userMsg],
        ['m1', assistantMsg],
      ]),
    })
  })

  it('allowFork=true 渲染重试本回合 + 从此分叉', () => {
    chatUiConfig.fork = {
      labels: {
        forkFromHere: '从此分叉', retryTurn: '重试本回合（仅重发文本）',
        editAndFork: '编辑并分叉', forkedToast: '已分叉',
        draftSaveFailed: '草稿保存失败',
      },
      visibility: { allowFork: true },
    }
    renderActions()
    expect(screen.getByTitle('重试本回合（仅重发文本）')).toBeTruthy()
    expect(screen.getByTitle('从此分叉')).toBeTruthy()
    expect(screen.getByTitle('重新生成')).toBeTruthy()
  })

  it('allowFork=false 隐藏分叉按钮、保留重新生成', () => {
    chatUiConfig.fork = {
      labels: {
        forkFromHere: '从此分叉', retryTurn: '重试本回合（仅重发文本）',
        editAndFork: '编辑并分叉', forkedToast: '已分叉',
        draftSaveFailed: '草稿保存失败',
      },
      visibility: { allowFork: false },
    }
    renderActions()
    expect(screen.queryByTitle('重试本回合（仅重发文本）')).toBeNull()
    expect(screen.queryByTitle('从此分叉')).toBeNull()
    expect(screen.getByTitle('重新生成')).toBeTruthy()
  })

  it('重试本回合：fork(before) → openSession → send_async 原内容', async () => {
    ;(forkAt as ReturnType<typeof vi.fn>).mockResolvedValue({
      new_session_id: 'new-1', title: '源 · 分叉1', at_seq: 2,
      copied_events: 2, forked_from: 's1', message_count: 1,
    })
    renderActions()
    fireEvent.click(screen.getByTitle('重试本回合（仅重发文本）'))
    await waitFor(() => {
      expect(forkAt).toHaveBeenCalledWith('s1', 'm1', 'before')
    })
    await waitFor(() => {
      expect(openForkedSession).toHaveBeenCalledWith('new-1')
    })
    await waitFor(() => {
      expect(api.post).toHaveBeenCalledWith('/chat/send_async', {
        session_id: 'new-1',
        content: '原问题',
      })
    })
  })

  it('从此分叉：fork(after) → openSession，不触发 send_async', async () => {
    ;(forkAt as ReturnType<typeof vi.fn>).mockResolvedValue({
      new_session_id: 'new-2', title: '源 · 分叉1', at_seq: 3,
      copied_events: 3, forked_from: 's1', message_count: 2,
    })
    renderActions()
    fireEvent.click(screen.getByTitle('从此分叉'))
    await waitFor(() => {
      expect(forkAt).toHaveBeenCalledWith('s1', 'm1', 'after')
    })
    await waitFor(() => {
      expect(openForkedSession).toHaveBeenCalledWith('new-2')
    })
    expect(api.post).not.toHaveBeenCalled()
  })

  it('forkAt 失败时不打开新会话', async () => {
    ;(forkAt as ReturnType<typeof vi.fn>).mockRejectedValue(new Error('会话正在运行'))
    renderActions()
    fireEvent.click(screen.getByTitle('从此分叉'))
    await waitFor(() => {
      expect(forkAt).toHaveBeenCalled()
    })
    expect(openForkedSession).not.toHaveBeenCalled()
  })
})

describe('MessageBubble — 编辑并分叉', () => {
  beforeEach(() => {
    useChatStore.setState({
      messages: new Map([['m0', userMsg]]),
    })
    // toast store 是全局单例——跨用例累积会污染断言
    useToastStore.setState({ toasts: [] })
  })

  function startEditing() {
    const { container, getByTitle, queryByTitle } = renderBubbleEditing()
    fireEvent.click(getByTitle('编辑'))
    return { container, getByTitle, queryByTitle }
  }

  it('编辑态出现「编辑并分叉」按钮（allowEdit+allowFork）', () => {
    const { getByTitle } = startEditing()
    expect(getByTitle('编辑并分叉')).toBeTruthy()
  })

  it('allowFork=false 时编辑态不出现分叉按钮', () => {
    chatUiConfig.fork = {
      labels: {
        forkFromHere: '从此分叉', retryTurn: '重试本回合（仅重发文本）',
        editAndFork: '编辑并分叉', forkedToast: '已分叉',
        draftSaveFailed: '草稿保存失败',
      },
      visibility: { allowFork: false },
    }
    const { queryByTitle } = startEditing()
    expect(queryByTitle('编辑并分叉')).toBeNull()
  })

  it('点击编辑并分叉：fork(before) → 草稿预填 → openSession，不 send_async', async () => {
    ;(forkAt as ReturnType<typeof vi.fn>).mockResolvedValue({
      new_session_id: 'new-3', title: '源 · 分叉1', at_seq: 1,
      copied_events: 1, forked_from: 's1', message_count: 0,
    })
    ;(prefillDraft as ReturnType<typeof vi.fn>).mockReturnValue(true)
    const { getByTitle, container } = startEditing()
    const textarea = container.querySelector('textarea') as HTMLTextAreaElement
    fireEvent.change(textarea, { target: { value: '改后的问题' } })
    fireEvent.click(getByTitle('编辑并分叉'))
    await waitFor(() => {
      expect(forkAt).toHaveBeenCalledWith('s1', 'm0', 'before')
    })
    await waitFor(() => {
      expect(prefillDraft).toHaveBeenCalledWith('new-3', '改后的问题')
    })
    await waitFor(() => {
      expect(openForkedSession).toHaveBeenCalledWith('new-3')
    })
    expect(api.post).not.toHaveBeenCalled()
  })

  // ── 2026-11-29 裁决：草稿保存失败必须可见，不得误报「已分叉」成功 ──

  it('草稿保存失败时不提示成功，改为可见的失败提示', async () => {
    ;(forkAt as ReturnType<typeof vi.fn>).mockResolvedValue({
      new_session_id: 'new-4', title: '源 · 分叉2', at_seq: 1,
      copied_events: 1, forked_from: 's1', message_count: 0,
    })
    ;(prefillDraft as ReturnType<typeof vi.fn>).mockReturnValue(false)
    const { getByTitle, container } = startEditing()
    const textarea = container.querySelector('textarea') as HTMLTextAreaElement
    fireEvent.change(textarea, { target: { value: '改后的问题' } })
    fireEvent.click(getByTitle('编辑并分叉'))
    await waitFor(() => {
      expect(useToastStore.getState().toasts.some((t) => t.type === 'error')).toBe(true)
    })
    expect(
      useToastStore.getState().toasts.some((t) => t.type === 'success'),
    ).toBe(false)
  })
})

describe('MessageBubble — 用户消息独立「从此分叉」（2026-11-29 裁决）', () => {
  beforeEach(() => {
    useChatStore.setState({
      messages: new Map([['m0', userMsg]]),
    })
    useToastStore.setState({ toasts: [] })
  })

  function renderBubble() {
    return render(
      <ChatSessionProvider sessionId="s1">
        <MessageBubble message={userMsg} layout="bubble" />
      </ChatSessionProvider>,
    )
  }

  it('非编辑态提供「从此分叉」入口', () => {
    const { getByTitle } = renderBubble()
    expect(getByTitle('从此分叉')).toBeTruthy()
  })

  it('allowFork=false 时不提供该入口', () => {
    chatUiConfig.fork = {
      labels: {
        forkFromHere: '从此分叉', retryTurn: '重试本回合（仅重发文本）',
        editAndFork: '编辑并分叉', forkedToast: '已分叉',
        draftSaveFailed: '草稿保存失败',
      },
      visibility: { allowFork: false },
    }
    const { queryByTitle } = renderBubble()
    expect(queryByTitle('从此分叉')).toBeNull()
  })

  it('点击后 fork(before) → openSession，不预填草稿、不 send_async', async () => {
    ;(forkAt as ReturnType<typeof vi.fn>).mockResolvedValue({
      new_session_id: 'new-5', title: '源 · 分叉3', at_seq: 1,
      copied_events: 1, forked_from: 's1', message_count: 0,
    })
    const { getByTitle } = renderBubble()
    fireEvent.click(getByTitle('从此分叉'))
    await waitFor(() => {
      // 用户消息的「从此分叉」= 回到该提问之前（before）
      expect(forkAt).toHaveBeenCalledWith('s1', 'm0', 'before')
    })
    await waitFor(() => {
      expect(openForkedSession).toHaveBeenCalledWith('new-5')
    })
    expect(prefillDraft).not.toHaveBeenCalled()
    expect(api.post).not.toHaveBeenCalled()
  })

  it('分叉失败时提示失败且不打开新会话', async () => {
    ;(forkAt as ReturnType<typeof vi.fn>).mockRejectedValue(new Error('busy'))
    const { getByTitle } = renderBubble()
    fireEvent.click(getByTitle('从此分叉'))
    await waitFor(() => {
      expect(
        useToastStore.getState().toasts.some((t) => t.message.includes('分叉失败')),
      ).toBe(true)
    })
    expect(openForkedSession).not.toHaveBeenCalled()
  })
})

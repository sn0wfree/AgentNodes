// 分叉 / 回合导航（2026-11-28 B2）——配置回退 + 三动作接线。
// 配置是共享单例：改动用深拷贝备份还原（模式同 MessageBubble.test.tsx）。
import { describe, it, expect, afterEach, vi, beforeEach } from 'vitest'
import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import { MessageActions } from '../components/chat/MessageActions'
import { MessageBubble } from '../components/chat/MessageBubble'
import { ChatSessionProvider } from '../contexts/ChatSessionContext'
import { chatUiConfig, getForkConfig } from '../components/chat/chatUiConfig'
import { useChatStore } from '../stores/chat'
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
    expect(cfg.labels.retryTurn).toBe('重试本回合')
  })

  it('JSON 有 fork 段时原样返回', () => {
    chatUiConfig.fork = {
      labels: {
        forkFromHere: 'F',
        retryTurn: 'R',
        editAndFork: 'E',
        forkedToast: 'T',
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
        forkFromHere: '从此分叉', retryTurn: '重试本回合',
        editAndFork: '编辑并分叉', forkedToast: '已分叉',
      },
      visibility: { allowFork: true },
    }
    renderActions()
    expect(screen.getByTitle('重试本回合')).toBeTruthy()
    expect(screen.getByTitle('从此分叉')).toBeTruthy()
    expect(screen.getByTitle('重新生成')).toBeTruthy()
  })

  it('allowFork=false 隐藏分叉按钮、保留重新生成', () => {
    chatUiConfig.fork = {
      labels: {
        forkFromHere: '从此分叉', retryTurn: '重试本回合',
        editAndFork: '编辑并分叉', forkedToast: '已分叉',
      },
      visibility: { allowFork: false },
    }
    renderActions()
    expect(screen.queryByTitle('重试本回合')).toBeNull()
    expect(screen.queryByTitle('从此分叉')).toBeNull()
    expect(screen.getByTitle('重新生成')).toBeTruthy()
  })

  it('重试本回合：fork(before) → openSession → send_async 原内容', async () => {
    ;(forkAt as ReturnType<typeof vi.fn>).mockResolvedValue({
      new_session_id: 'new-1', title: '源 · 分叉1', at_seq: 2,
      copied_events: 2, forked_from: 's1', message_count: 1,
    })
    renderActions()
    fireEvent.click(screen.getByTitle('重试本回合'))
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
        forkFromHere: '从此分叉', retryTurn: '重试本回合',
        editAndFork: '编辑并分叉', forkedToast: '已分叉',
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
})

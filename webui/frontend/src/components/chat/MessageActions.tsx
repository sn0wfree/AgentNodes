import { useCallback, useState } from 'react'
import { RefreshCw, Copy, ThumbsUp, ThumbsDown, GitFork, RotateCcw } from 'lucide-react'
import type { Message } from '../../stores/chat'
import { useChatStore } from '../../stores/chat'
import { useChatSessionId } from '../../contexts/ChatSessionContext'
import { useToastStore } from '../../stores/toast'
import { api } from '../../api/client'
import { getForkConfig } from './chatUiConfig'
import { forkAt, openForkedSession } from './forkActions'

const VOTE_KEY = 'sr-msg-vote'

interface MessageActionsProps {
  message: Message
  /** When true, the bar is always visible (flat layout); otherwise
   *  it fades in on group hover. */
  alwaysVisible?: boolean
}

function buildMarkdown(message: Message): string {
  const parts: string[] = []
  for (const p of message.parts) {
    if (p.type === 'text') {
      parts.push(p.text ?? '')
    } else if (p.type === 'thinking') {
      parts.push(`<details><summary>Thinking</summary>\n\n${p.text ?? ''}\n\n</details>`)
    } else if (p.type === 'tool_call') {
      const name = (p as { name?: string }).name ?? 'tool'
      parts.push(`> 🔧 ${name}`)
    }
  }
  return parts.filter(Boolean).join('\n\n')
}

/** 找到助手消息之前最近的用户消息文本（重新生成/重试本回合共用）。 */
function findPrecedingUserContent(
  messages: Map<string, Message>,
  assistantMessageId: string,
): string {
  const sorted = Array.from(messages.values()).sort(
    (a, b) => a.created_at - b.created_at,
  )
  let prevUser: Message | null = null
  for (const m of sorted) {
    if (m.id === assistantMessageId) break
    if (m.role === 'user') prevUser = m
  }
  return (prevUser?.parts ?? [])
    .filter((p) => p.type === 'text')
    .map((p) => (p as { text?: string }).text ?? '')
    .join('\n')
    .trim()
}

export function MessageActions({ message, alwaysVisible = false }: MessageActionsProps) {
  const addToast = useToastStore((s) => s.addToast)
  const currentSessionId = useChatSessionId()
  const messages = useChatStore((s) => s.messages)
  const [vote, setVote] = useState<string | null>(() => {
    if (typeof window === 'undefined') return null
    try {
      return localStorage.getItem(`${VOTE_KEY}-${message.id}`)
    } catch {
      return null
    }
  })
  const forkConfig = getForkConfig()
  const allowFork = forkConfig.visibility.allowFork

  const copyAsMarkdown = useCallback(async () => {
    const md = buildMarkdown(message)
    if (!md) return
    try {
      await navigator.clipboard.writeText(md)
      addToast('success', '已复制为 Markdown')
    } catch {
      addToast('error', '复制失败')
    }
  }, [message, addToast])

  const regenerate = useCallback(async () => {
    const content = findPrecedingUserContent(messages, message.id)
    if (!content) {
      addToast('error', '找不到可重发的上一条消息')
      return
    }
    if (!currentSessionId) return
    try {
      await api.post('/chat/send_async', {
        session_id: currentSessionId,
        content,
      })
      addToast('success', '已重发')
    } catch (err: any) {
      addToast('error', `重发失败：${err?.message ?? '未知错误'}`)
    }
  }, [messages, message.id, currentSessionId, addToast])

  /** 重试本回合：从本回合用户消息之前分叉，新会话内自动重发原内容。
   *
   * 语义边界（2026-11-29 裁决）：这是**仅重发文本**——请求体只有
   * session_id + content，不复制原请求的模型 / 模式 / 思考档 / 附件，
   * 前置用户消息也只在已加载的历史里回溯。文案已明说「仅重发文本」。
   */
  const retryTurn = useCallback(async () => {
    if (!currentSessionId) return
    const content = findPrecedingUserContent(messages, message.id)
    if (!content) {
      addToast('error', '找不到可重发的上一条消息')
      return
    }
    try {
      const result = await forkAt(currentSessionId, message.id, 'before')
      await openForkedSession(result.new_session_id)
      await api.post('/chat/send_async', {
        session_id: result.new_session_id,
        content,
      })
      addToast('success', `${forkConfig.labels.forkedToast}：${result.title}`)
    } catch (err: any) {
      addToast('error', `重试失败：${err?.message ?? '未知错误'}`)
    }
  }, [messages, message.id, currentSessionId, addToast, forkConfig.labels.forkedToast])

  /** 从此分叉：复制含本回合的前缀到新会话，打开即用。 */
  const forkFromHere = useCallback(async () => {
    if (!currentSessionId) return
    try {
      const result = await forkAt(currentSessionId, message.id, 'after')
      await openForkedSession(result.new_session_id)
      addToast('success', `${forkConfig.labels.forkedToast}：${result.title}`)
    } catch (err: any) {
      addToast('error', `分叉失败：${err?.message ?? '未知错误'}`)
    }
  }, [message.id, currentSessionId, addToast, forkConfig.labels.forkedToast])

  const setVoteFor = useCallback(
    (v: 'up' | 'down') => {
      const next = vote === v ? null : v
      setVote(next)
      if (typeof window !== 'undefined') {
        try {
          if (next) localStorage.setItem(`${VOTE_KEY}-${message.id}`, next)
          else localStorage.removeItem(`${VOTE_KEY}-${message.id}`)
        } catch {
          /* ignore */
        }
      }
    },
    [vote, message.id],
  )

  const btn =
    'flex h-6 w-6 items-center justify-center rounded-md border border-strong bg-surface-raised/80 text-muted opacity-0 shadow-lg backdrop-blur transition-all hover:text-foreground group-hover:opacity-100'
  const visibleBtn = btn.replace(' opacity-0', '')

  return (
    <div
      className={`flex items-center gap-0.5 ${alwaysVisible ? '' : 'opacity-0 group-hover:opacity-100'}`}
    >
      <button
        onClick={() => void regenerate()}
        className={alwaysVisible ? visibleBtn : btn}
        title="重新生成"
        aria-label="重新生成"
      >
        <RefreshCw className="h-3 w-3" />
      </button>
      {allowFork && (
        <>
          <button
            onClick={() => void retryTurn()}
            className={alwaysVisible ? visibleBtn : btn}
            title={forkConfig.labels.retryTurn}
            aria-label={forkConfig.labels.retryTurn}
          >
            <RotateCcw className="h-3 w-3" />
          </button>
          <button
            onClick={() => void forkFromHere()}
            className={alwaysVisible ? visibleBtn : btn}
            title={forkConfig.labels.forkFromHere}
            aria-label={forkConfig.labels.forkFromHere}
          >
            <GitFork className="h-3 w-3" />
          </button>
        </>
      )}
      <button
        onClick={() => void copyAsMarkdown()}
        className={alwaysVisible ? visibleBtn : btn}
        title="复制为 Markdown"
        aria-label="复制为 Markdown"
      >
        <Copy className="h-3 w-3" />
      </button>
      <button
        onClick={() => setVoteFor('up')}
        className={`${alwaysVisible ? visibleBtn : btn} ${vote === 'up' ? 'text-success-fg hover:text-success-fg' : ''}`}
        title="有帮助"
        aria-label="有帮助"
      >
        <ThumbsUp className="h-3 w-3" />
      </button>
      <button
        onClick={() => setVoteFor('down')}
        className={`${alwaysVisible ? visibleBtn : btn} ${vote === 'down' ? 'text-danger-fg hover:text-danger-fg' : ''}`}
        title="不准确"
        aria-label="不准确"
      >
        <ThumbsDown className="h-3 w-3" />
      </button>
    </div>
  )
}

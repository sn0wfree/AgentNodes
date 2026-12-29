import { useRef, useState } from 'react'
import { Pencil, Check, X, GitFork } from 'lucide-react'
import type { Message, MessagePart } from '../../stores/chat'
import type { ChatLayout } from '../../stores/layout'
import { useChatSessionId } from '../../contexts/ChatSessionContext'
import { useToastStore } from '../../stores/toast'
import { api } from '../../api/client'
import { formatTime } from '../../utils/time'
import { getForkConfig, getUserBubbleConfig } from './chatUiConfig'
import { useUiConfig } from '../../hooks/useUiConfig'
import { forkAt, openForkedSession, prefillDraft } from './forkActions'

interface MessageBubbleProps {
  message: Message
  layout: ChatLayout
  /** Hide a trailing fenced ```json ... ``` block (e.g. the canvas DAG
   *  snapshot the orchestrator appends to each user message). */
  hideCodeTail?: boolean
}

type TextLike = string

/** Strip a single trailing fenced code block (any language tag) from a
 *  multi-line text. Returns the input untouched when no fence is found. */
function trimTrailingCodeFence(s: string): string {
  // Match an optional fence opener at end, requiring a preceding newline
  // so an opening ``` in the middle of the body is not affected.
  return s.replace(/\n```[a-zA-Z0-9_+\-]*\n[\s\S]*?```\s*$/, '')
}

function PartContent({ part, hideCodeTail }: { part: MessagePart; hideCodeTail?: boolean }) {
  if (part.type === 'text') {
    const text = hideCodeTail ? trimTrailingCodeFence(part.text) : part.text
    return <span className="whitespace-pre-wrap">{text}</span>
  }
  if (part.type === 'image') {
    return (
      <img
        src={part.url}
        alt={part.alt || ''}
        className="mt-2 max-w-full rounded-lg"
      />
    )
  }
  return null
}

function textOf(parts: MessagePart[]): string {
  return parts
    .filter((p) => p.type === 'text')
    .map((p) => (p as { text: TextLike }).text ?? '')
    .join('\n')
}

export function MessageBubble({ message, layout, hideCodeTail }: MessageBubbleProps) {
  const [editing, setEditing] = useState(false)
  const [draft, setDraft] = useState<string>(textOf(message.parts))
  const [sending, setSending] = useState(false)
  const textareaRef = useRef<HTMLTextAreaElement>(null)
  const currentSessionId = useChatSessionId()
  const addToast = useToastStore((s) => s.addToast)
  const config = getUserBubbleConfig()
  const uiConfig = useUiConfig()
  const bubbleConfig = uiConfig.bubbles.user

  const allowEdit = config.visibility.allowEdit
  const forkConfig = getForkConfig()
  const allowFork = allowEdit && forkConfig.visibility.allowFork

  const startEdit = () => {
    setDraft(textOf(message.parts))
    setEditing(true)
    requestAnimationFrame(() => {
      textareaRef.current?.focus()
    })
  }

  const submitEdit = async () => {
    const content = draft.trim()
    if (!content || !currentSessionId) {
      setEditing(false)
      return
    }
    setSending(true)
    try {
      await api.post('/chat/send_async', {
        session_id: currentSessionId,
        content,
      })
      setEditing(false)
    } catch (err: any) {
      addToast('error', `发送失败：${err?.message ?? '未知错误'}`)
    } finally {
      setSending(false)
    }
  }

  /** 编辑并分叉：从本条之前分叉到新会话，编辑内容预填为草稿（不自动发送）。 */
  const submitEditAsFork = async () => {
    const content = draft.trim()
    if (!content || !currentSessionId) {
      setEditing(false)
      return
    }
    setSending(true)
    try {
      const result = await forkAt(currentSessionId, message.id, 'before')
      // 草稿持久化失败必须可见——否则用户以为草稿已预填、实际新会话是空的
      // （2026-11-29 A0 取证 F4）。
      const draftSaved = prefillDraft(result.new_session_id, content)
      await openForkedSession(result.new_session_id)
      setEditing(false)
      if (draftSaved) {
        addToast('success', `${forkConfig.labels.forkedToast}：${result.title}`)
      } else {
        addToast('error', `${forkConfig.labels.draftSaveFailed}：${result.title}`)
      }
    } catch (err: any) {
      addToast('error', `分叉失败：${err?.message ?? '未知错误'}`)
    } finally {
      setSending(false)
    }
  }

  /** 从此分叉（用户消息）：回到这条提问**之前**，新会话打开即用（不预填、不自动发送）。
   *
   * 与「编辑并分叉」的区别：边界相同（都是 before），但目的不同——本动作
   * 只是开一个不含本次提问的干净会话，由用户自己重新输入；「编辑并分叉」
   * 则把编辑后的内容预填为草稿（2026-11-29 裁决）。
   */
  const forkFromHere = async () => {
    if (!currentSessionId) return
    setSending(true)
    try {
      const result = await forkAt(currentSessionId, message.id, 'before')
      await openForkedSession(result.new_session_id)
      addToast('success', `${forkConfig.labels.forkedToast}：${result.title}`)
    } catch (err: any) {
      addToast('error', `分叉失败：${err?.message ?? '未知错误'}`)
    } finally {
      setSending(false)
    }
  }

  const editBtn = (
    <button
      onClick={startEdit}
      className="flex h-6 w-6 items-center justify-center rounded-md border border-strong bg-surface-raised/80 text-muted opacity-0 shadow-lg backdrop-blur transition-all hover:text-foreground focus:opacity-100 group-hover:opacity-100"
      title={config.labels.editLabel}
      aria-label={config.labels.editLabel}
    >
      <Pencil className="h-3 w-3" />
    </button>
  )

  /** 用户消息的「从此分叉」入口（2026-11-29 裁决：用户消息也需要独立分叉入口）。 */
  const forkBtn = allowFork ? (
    <button
      onClick={() => void forkFromHere()}
      disabled={sending}
      className="flex h-6 w-6 items-center justify-center rounded-md border border-strong bg-surface-raised/80 text-muted opacity-0 shadow-lg backdrop-blur transition-all hover:text-foreground focus:opacity-100 group-hover:opacity-100 disabled:opacity-40"
      title={forkConfig.labels.forkFromHere}
      aria-label={forkConfig.labels.forkFromHere}
    >
      <GitFork className="h-3 w-3" />
    </button>
  ) : null

  const editingArea = (
    <div className="flex flex-col gap-2">
      <textarea
        ref={textareaRef}
        value={draft}
        onChange={(e) => setDraft(e.target.value)}
        rows={2}
        className="w-full resize-none rounded-lg border border-strong bg-surface px-3 py-2 text-sm text-foreground outline-none focus:border-primary-500"
      />
      <div className="flex items-center gap-1">
        <button
          onClick={() => void submitEdit()}
          disabled={sending || !draft.trim()}
          className="flex items-center gap-1 rounded-md bg-accent-solid px-2 py-1 text-xs text-accent-foreground transition-colors hover:bg-accent-hover-solid disabled:opacity-40"
        >
          <Check className="h-3 w-3" />
          {config.labels.resendLabel}
        </button>
        {allowFork && (
          <button
            onClick={() => void submitEditAsFork()}
            disabled={sending || !draft.trim()}
            className="flex items-center gap-1 rounded-md border border-strong px-2 py-1 text-xs text-muted transition-colors hover:text-foreground disabled:opacity-40"
            title={forkConfig.labels.editAndFork}
          >
            <GitFork className="h-3 w-3" />
            {forkConfig.labels.editAndFork}
          </button>
        )}
        <button
          onClick={() => setEditing(false)}
          className="flex items-center gap-1 rounded-md px-2 py-1 text-xs text-muted transition-colors hover:bg-hover"
        >
          <X className="h-3 w-3" />
          {config.labels.cancelLabel}
        </button>
      </div>
    </div>
  )

  const msgAny = message as unknown as { content?: string }
  const parts = message.parts ?? (msgAny.content ? [{ type: 'text' as const, text: msgAny.content }] : [])

  if (layout === 'flat') {
    return (
      <div id={`msg-${message.id}`} className="group relative density-msg transition-all">
        <div className="mb-1 flex items-center gap-2 text-xs">
          <span className="font-medium text-primary-400">{config.labels.userLabel}</span>
          <span className="text-muted">{formatTime(message.created_at)}</span>
        </div>
        {editing ? (
          editingArea
        ) : (
          <div className="pr-8 text-sm text-foreground leading-relaxed">
            {parts.map((part, i) => (
              <PartContent key={i} part={part} hideCodeTail={hideCodeTail} />
            ))}
          </div>
        )}
        <div className="absolute right-2 top-2 flex items-center gap-1">
          {editing || !allowEdit ? null : forkBtn}
          {editing || !allowEdit ? null : editBtn}
        </div>
      </div>
    )
  }

  const userBubbleStyle = bubbleConfig.enabled
    ? {
        borderRadius: bubbleConfig.borderRadius,
        padding: `${bubbleConfig.paddingY} ${bubbleConfig.paddingX}`,
        backgroundColor: bubbleConfig.background,
        borderColor: bubbleConfig.borderColor,
        borderStyle: 'solid',
        borderWidth: '1px',
      }
    : {
        borderRadius: 0,
        padding: '2px 0',
        backgroundColor: 'transparent',
        borderWidth: 0,
      }

  return (
    <div id={`msg-${message.id}`} className="group flex justify-end density-msg transition-all">
      <div className="relative" style={{ maxWidth: bubbleConfig.maxWidth }}>
        {editing ? (
          <div className="density-card rounded-2xl border border-strong bg-surface">{editingArea}</div>
        ) : (
          <div className="user-message-bubble chat-copy text-sm" style={userBubbleStyle}>
            {parts.map((part, i) => (
              <PartContent key={i} part={part} hideCodeTail={hideCodeTail} />
            ))}
          </div>
        )}
        <div className="absolute -left-8 top-1.5 flex items-center gap-1">
          {editing || !allowEdit ? null : forkBtn}
          {editing || !allowEdit ? null : editBtn}
        </div>
      </div>
    </div>
  )
}
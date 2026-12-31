import { useState, useRef, useCallback, useEffect, useLayoutEffect } from 'react'
import { Send, Image as ImageIcon, X, Square, AlertTriangle, Pencil, Check, RotateCcw } from 'lucide-react'
import { useChatStore } from '../../stores/chat'
import { useSSEStore } from '../../stores/sse'
import { useComposerQueue, type QueuedMessage } from '../../stores/composerQueue'
import { useUiConfig } from '../../hooks/useUiConfig'
import { useChatSessionId } from '../../contexts/ChatSessionContext'
import { usePersonaStore } from '../../stores/personas'
import { useToastStore } from '../../stores/toast'
import { useModeStore } from '../../stores/mode'
import { useModelStore } from '../../stores/model'
import { useThinkingPrefStore } from '../../stores/thinkingPref'
import { api } from '../../api/client'
import { uuid } from '../../utils/uuid'
import {
  wrapSelection,
  applyLinePrefix,
  type WrapKind,
  type LinePrefixKind,
} from '../../utils/markdownShortcuts'
import { ComposerStatusBar } from './ComposerStatusBar'
import { SlashCommandMenu } from './SlashCommandMenu'
import { ContextRing, BreakdownList } from './ContextRing'
import { useContextUsage } from '../../hooks/useContextUsage'
import { useSystemStore } from '../../stores/system'
import { tokenTone } from '../../utils/tokenThresholds'
import { formatTokens } from '../../utils/contextUsage'

/** 稳定空对象：避免 zustand selector 每次返回新引用导致无限重渲染。 */
const EMPTY_SEGMENTS: Record<string, number> = {}
const IMAGE_TYPES = ['image/png', 'image/jpeg', 'image/gif', 'image/webp']
const MAX_IMAGES = 4
const MAX_IMAGE_BYTES = 5 * 1024 * 1024
const MAX_TOTAL_IMAGE_BYTES = 20 * 1024 * 1024
/** 稳定空队列引用：避免 selector 每次返回新数组导致重渲染。 */
const EMPTY_QUEUE: QueuedMessage[] = []

function imageBytes(dataUrl: string): number {
  const encoded = dataUrl.slice(dataUrl.indexOf(',') + 1)
  const padding = encoded.endsWith('==') ? 2 : encoded.endsWith('=') ? 1 : 0
  return encoded.length * 3 / 4 - padding
}

export interface ComposerProps {
  /** Transform the user-typed text before it is sent to the server.
   *  Used by the orchestrator panel to append a ```json snapshot of
   *  the current canvas DAG to every user message. */
  composeMessage?: (raw: string) => string
  /** Disable attachments / slash commands — orchestrator mode doesn't
   *  use them. Image attachments, slash-command menu and drag-drop
   *  upload are hidden. */
  readOnly?: 'image'
}

export function Composer({ composeMessage, readOnly }: ComposerProps = {}) {
  const [text, setText] = useState('')
  const [images, setImages] = useState<string[]>([])
  const [sending, setSending] = useState(false)
  const [slashQuery, setSlashQuery] = useState<string | null>(null)
  const [editingQueueId, setEditingQueueId] = useState<string | null>(null)
  const [queueEditText, setQueueEditText] = useState('')
  /**
   * When the user picks an ``autoSend: true`` slash command from the
   * menu, we set this flag and let the useEffect below pick it up
   * once the textarea has actually been updated to the new text.
   * Driving the send through useEffect (rather than a
   * requestAnimationFrame) keeps handleSend reading the latest
   * committed state — same model as Enter-key send.
   */
  const [pendingAutoSend, setPendingAutoSend] = useState(false)
  const textareaRef = useRef<HTMLTextAreaElement>(null)
  const fileInputRef = useRef<HTMLInputElement>(null)
  const imagesRef = useRef<string[]>([])
  const sendingRef = useRef(false)
  const dispatchLockRef = useRef<string | null>(null)
  const imageDraftsRef = useRef(new Map<string | null, string[]>())
  const pendingImagesRef = useRef(new Map<symbol, { size: number; sessionId: string | null }>())
  const currentSessionId = useChatSessionId()
  const activeSessionRef = useRef(currentSessionId)
  const mountedRef = useRef(false)
  // 设计定稿 2026-11-25：用量环移到卡片右上角（hover 向上弹明细）。
  const usage = useContextUsage(currentSessionId)
  const modelInfo = useSystemStore((s) => s.modelInfo)
  const breakdown = useChatStore((s) =>
    currentSessionId ? s.contextBreakdown.get(currentSessionId) ?? EMPTY_SEGMENTS : EMPTY_SEGMENTS,
  )
  const addMessage = useChatStore((s) => s.addMessage)
  const streamingMessageId = useChatStore((s) => s.streamingMessageId)
  const setActiveAttempt = useChatStore((s) => s.setActiveAttempt)
  const cancelAttempt = useChatStore((s) => s.cancelAttempt)
  const addToast = useToastStore((s) => s.addToast)
  const getSessionPersona = usePersonaStore((s) => s.getSessionPersona)
  const mode = useModeStore((s) => s.mode)
  const loadSessionMode = useModeStore((s) => s.loadSessionMode)
  const getModelForSession = useModelStore((s) => s.getModelForSession)
  const thinkingMode = useThinkingPrefStore((s) => s.thinkingMode)
  const uiConfig = useUiConfig()
  const queueEditable = uiConfig.composer.queue.editable
  const queues = useComposerQueue((s) => s.queues)
  const currentQueue = currentSessionId
    ? queues.get(currentSessionId) ?? EMPTY_QUEUE
    : EMPTY_QUEUE
  const sessionStatus = useChatStore((s) =>
    currentSessionId ? s.sessionStatuses.get(currentSessionId) ?? null : null,
  )
  const queuePaused = useChatStore((s) =>
    currentSessionId ? !!s.queuePaused.get(currentSessionId) : false,
  )
  // 回放期（replay.done 哨兵到达前）历史事件可能短暂造出「空闲」状态，
  // 本地排队消息必须等回放结束再派发，避免提前/重复发 /chat/send_async。
  const isReplaying = useSSEStore((s) =>
    currentSessionId ? s.replayingSessions.has(currentSessionId) : false,
  )
  const setSessionStatus = useChatStore((s) => s.setSessionStatus)

  const isStreaming = streamingMessageId !== null

  const draftKey = currentSessionId ? `sr-draft-${currentSessionId}` : null

  const updateImages = useCallback((update: (previous: string[]) => string[]) => {
    const next = update(imagesRef.current)
    imagesRef.current = next
    imageDraftsRef.current.set(activeSessionRef.current, next)
    setImages(next)
  }, [])

  useLayoutEffect(() => {
    mountedRef.current = true
    return () => {
      mountedRef.current = false
    }
  }, [])

  useLayoutEffect(() => {
    activeSessionRef.current = currentSessionId
    const draft = imageDraftsRef.current.get(currentSessionId) ?? []
    imagesRef.current = draft
    setImages(draft)
    return () => {
      activeSessionRef.current = null
    }
  }, [currentSessionId])

  // Load persisted mode when switching sessions
  useEffect(() => {
    if (currentSessionId) {
      loadSessionMode(currentSessionId)
    }
  }, [currentSessionId, loadSessionMode])

  // Restore draft when switching sessions
  useEffect(() => {
    if (!draftKey) {
      setText('')
      return
    }
    setText(localStorage.getItem(draftKey) ?? '')
  }, [draftKey])

  // Persist draft (debounced); empty text clears the draft
  useEffect(() => {
    if (!draftKey) return
    if (!text.trim()) {
      localStorage.removeItem(draftKey)
      return
    }
    const t = setTimeout(() => localStorage.setItem(draftKey, text), 300)
    return () => {
      clearTimeout(t)
      if (activeSessionRef.current !== currentSessionId) {
        localStorage.setItem(draftKey, text)
      }
    }
  }, [text, draftKey, currentSessionId])

  // Auto-resize textarea
  useEffect(() => {
    const ta = textareaRef.current
    if (ta) {
      ta.style.height = 'auto'
      ta.style.height = Math.min(ta.scrollHeight, 200) + 'px'
    }
  }, [text])

  /**
   * 统一发送入口（正常发送 / 队列派发共用）：
   * - 乐观用户消息 + attempt_id + temp id 重命名；
   * - 成功后乐观标记本会话「运行中」，避免下一次队列派发抢在 SSE 到达前；
   * - rollback='composer' 失败时把内容退回输入框（既有契约）；
   * - rollback='queue' 失败时把队列项放回队首并标记 error（不自动重试，避免循环）。
   */
  const postMessage = useCallback(async (args: {
    sessionId: string
    rawText: string
    images: string[]
    rollback: 'composer' | 'queue'
    queuedItem?: QueuedMessage
  }) => {
    const { sessionId, rawText, images: messageImages, rollback, queuedItem } = args
    const content = (composeMessage ?? ((s) => s))(rawText.trim())
    const persona = getSessionPersona(sessionId)
    const sessionDraftKey = `sr-draft-${sessionId}`
    sendingRef.current = true
    setSending(true)

    const tempUserId = uuid('msg')
    addMessage({
      id: tempUserId,
      session_id: sessionId,
      role: 'user',
      parts: [
        ...(content ? [{ type: 'text' as const, id: `seed-${tempUserId}`, text: content }] : []),
        ...messageImages.map((url) => ({ type: 'image' as const, url })),
      ],
      created_at: Date.now() / 1000,
    })

    try {
      const res = await api.post<{
        message_id: string
        user_message_id?: string
        assistant_message_id?: string
        attempt_id?: string
        status: string
      }>('/chat/send_async', {
        session_id: sessionId,
        content,
        images: messageImages.length > 0 ? messageImages : undefined,
        agent_id: persona && persona !== 'chat' ? persona : undefined,
        mode,
        model: getModelForSession(sessionId),
        thinking: thinkingMode,
      })

      // Store attempt_id for cancel support
      if (res.attempt_id) {
        setActiveAttempt(res.attempt_id)
      }
      // 请求已受理：无论 processing/queued，本会话都处于运行中（直到 SSE 终态覆盖）。
      setSessionStatus(sessionId, 'running')

      // Rename optimistic user message → backend's user_message_id.
      // If the message_received SSE already delivered the backend
      // message (with authoritative created_at/parts), keep THAT one —
      // overwriting it with the local optimistic copy would clobber
      // server data and can flip the user/assistant sort order (B9).
      const userMsgId = res.user_message_id || res.message_id
      if (userMsgId && userMsgId !== tempUserId) {
        useChatStore.setState((state) => {
          const local = state.messages.get(tempUserId)
          if (local && !state.messages.has(userMsgId)) {
            state.messages.delete(tempUserId)
            state.messages.set(userMsgId, { ...local, id: userMsgId })
          } else if (local && state.messages.has(userMsgId)) {
            // Backend copy already present — drop the temp placeholder
            state.messages.delete(tempUserId)
          }
        })
      }
    } catch (err: any) {
      console.error('Send failed:', err)
      if (rollback === 'queue' && queuedItem) {
        useComposerQueue.getState().requeueFront({
          ...queuedItem,
          error: err?.message || '发送失败',
        })
      } else if (activeSessionRef.current === sessionId) {
        setText((draft) => [rawText, draft].filter(Boolean).join('\n\n'))
        updateImages((draft) => [...messageImages, ...draft])
      } else {
        if (rawText) {
          const draft = localStorage.getItem(sessionDraftKey) ?? ''
          localStorage.setItem(sessionDraftKey, [rawText, draft].filter(Boolean).join('\n\n'))
        }
        if (messageImages.length > 0) {
          if (!mountedRef.current) {
            addToast('error', '图片附件未能恢复，请返回原会话重新上传。')
          } else {
            const draft = imageDraftsRef.current.get(sessionId) ?? []
            imageDraftsRef.current.set(sessionId, [...messageImages, ...draft])
          }
        }
      }
      const status = err?.status
      const detail = err?.detail
      if (status === 429 && detail?.error === 'queue_full') {
        addToast(
          'error',
          `队列已满（上限 ${detail.limit} 条），请等待完成或取消当前轮次`,
        )
      } else if (err?.message) {
        addToast('error', `发送失败：${err.message}`)
      }
      useChatStore.setState((state) => {
        state.messages.delete(tempUserId)
      })
    } finally {
      sendingRef.current = false
      setSending(false)
    }
  }, [composeMessage, addMessage, setActiveAttempt, setSessionStatus, getSessionPersona, addToast, mode, getModelForSession, thinkingMode, updateImages])

  const handleSend = useCallback(async () => {
    if (sending || sendingRef.current) return
    if (Array.from(pendingImagesRef.current.values()).some((image) => image.sessionId === currentSessionId)) {
      addToast('error', '请等待图片读取完成再发送。')
      return
    }
    if (!text.trim() && imagesRef.current.length === 0) return
    if (!currentSessionId) return
    if (
      imagesRef.current.length > MAX_IMAGES ||
      imagesRef.current.reduce((total, image) => total + imageBytes(image), 0) > MAX_TOTAL_IMAGE_BYTES
    ) {
      addToast('error', '图片超出限制：最多 4 张，总计不能超过 20 MiB，请移除部分图片。')
      return
    }

    const rawText = text
    const messageImages = [...imagesRef.current]
    if (draftKey) localStorage.removeItem(draftKey)
    setText('')
    updateImages(() => [])
    setSlashQuery(null)
    await postMessage({
      sessionId: currentSessionId,
      rawText,
      images: messageImages,
      rollback: 'composer',
    })
  }, [text, currentSessionId, draftKey, sending, addToast, postMessage, updateImages])

  /** A-04：生成中继续输入 → 进入本会话队列，不打断当前轮、不立即 POST。 */
  const enqueueCurrent = useCallback(() => {
    if (!currentSessionId) return
    if (Array.from(pendingImagesRef.current.values()).some((image) => image.sessionId === currentSessionId)) {
      addToast('error', '请等待图片读取完成再发送。')
      return
    }
    const content = text.trim()
    const messageImages = [...imagesRef.current]
    if (!content && messageImages.length === 0) return
    if (
      messageImages.length > MAX_IMAGES ||
      messageImages.reduce((total, image) => total + imageBytes(image), 0) > MAX_TOTAL_IMAGE_BYTES
    ) {
      addToast('error', '图片超出限制：最多 4 张，总计不能超过 20 MiB，请移除部分图片。')
      return
    }
    useComposerQueue.getState().enqueue({
      sessionId: currentSessionId,
      content,
      images: messageImages,
    })
    if (draftKey) localStorage.removeItem(draftKey)
    setText('')
    updateImages(() => [])
    setSlashQuery(null)
  }, [currentSessionId, text, draftKey, addToast, updateImages])

  /**
   * A-04 返工：生成中、队列暂停中、或本地已有排队消息时，新输入必须继续入队，
   * 不能直发到后端 mailbox 插到旧队列之前（否则恢复后顺序变成 新→旧 而非 FIFO）。
   */
  const queueDraftMode = isStreaming || queuePaused || currentQueue.length > 0

  const submitDraft = useCallback(() => {
    if (queueDraftMode) enqueueCurrent()
    else void handleSend()
  }, [queueDraftMode, enqueueCurrent, handleSend])

  // 切会话时退出编辑态（队列本身按 sessionId 保留，不丢）。
  useEffect(() => {
    setEditingQueueId(null)
    setQueueEditText('')
  }, [currentSessionId])

  // A-04：当前轮结束后按 FIFO 自动派发队首；暂停 / 正在编辑 / 失败项不自动重试。
  useEffect(() => {
    if (!currentSessionId) return
    if (isReplaying) return
    if (currentQueue.length === 0) return
    if (sending || sendingRef.current) return
    if (isStreaming) return
    if (sessionStatus === 'running' || sessionStatus === 'needs_input') return
    if (queuePaused) return
    if (editingQueueId) return
    if (dispatchLockRef.current) return
    const head = currentQueue[0]
    if (!head || head.error) return
    dispatchLockRef.current = head.id
    const shifted = useComposerQueue.getState().shift(currentSessionId)
    if (!shifted || shifted.id !== head.id) {
      if (shifted) useComposerQueue.getState().requeueFront(shifted)
      dispatchLockRef.current = null
      return
    }
    void postMessage({
      sessionId: currentSessionId,
      rawText: shifted.content,
      images: shifted.images,
      rollback: 'queue',
      queuedItem: shifted,
    }).finally(() => {
      dispatchLockRef.current = null
    })
  }, [currentSessionId, currentQueue, sending, isStreaming, sessionStatus, queuePaused, editingQueueId, isReplaying, postMessage])

  const startEditQueued = useCallback((item: QueuedMessage) => {
    setEditingQueueId(item.id)
    setQueueEditText(item.content)
  }, [])

  const cancelEditQueued = useCallback(() => {
    setEditingQueueId(null)
    setQueueEditText('')
  }, [])

  const saveEditQueued = useCallback((item: QueuedMessage) => {
    const content = queueEditText.trim()
    if (!content && item.images.length === 0) return
    useComposerQueue.getState().updateContent(item.sessionId, item.id, content)
    setEditingQueueId(null)
    setQueueEditText('')
  }, [queueEditText])

  const handleCancel = useCallback(() => {
    cancelAttempt()
  }, [cancelAttempt])

  const applyMarkdown = useCallback((kind: WrapKind) => {
    const ta = textareaRef.current
    if (!ta) return
    const r = wrapSelection(text, ta.selectionStart, ta.selectionEnd, kind)
    setText(r.text)
    setSlashQuery(null)
    // Restore focus + selection after state update
    requestAnimationFrame(() => {
      ta.focus()
      ta.setSelectionRange(r.selectionStart, r.selectionEnd)
    })
  }, [text])

  /** 行前缀型（列表 / 引用）——前缀落在整行行首，多行选中逐行加。 */
  const applyLinePrefixTo = useCallback((kind: LinePrefixKind) => {
    const ta = textareaRef.current
    if (!ta) return
    const r = applyLinePrefix(text, ta.selectionStart, ta.selectionEnd, kind)
    setText(r.text)
    setSlashQuery(null)
    requestAnimationFrame(() => {
      ta.focus()
      ta.setSelectionRange(r.selectionStart, r.selectionEnd)
    })
  }, [text])

  const handleKeyDown = (e: React.KeyboardEvent) => {
    // Markdown 快捷键（R-014 F3）：只在输入框内生效。
    // 包裹型必须有选区才触发（无选区不插空标记，避免「****」噪音）；
    // 行前缀型无选区也生效（给当前行加前缀是明确意图）。
    // 注意 Cmd/Ctrl+B 在输入框内让位给「粗体」，输入框外仍是全局「切换右侧面板」。
    const mod = e.metaKey || e.ctrlKey
    if (mod && !e.altKey) {
      const key = e.key.toLowerCase()
      const hasSelection = textareaRef.current
        ? textareaRef.current.selectionStart !== textareaRef.current.selectionEnd
        : false
      const wrapMap: Record<string, WrapKind> = {
        b: 'bold',
        i: 'italic',
        e: 'code',
      }
      if (hasSelection && wrapMap[key]) {
        e.preventDefault()
        e.stopPropagation()
        applyMarkdown(wrapMap[key])
        return
      }
      if (e.shiftKey) {
        // 行前缀型用 e.code（物理键位）判定：Shift+8 的 e.key 是 "*"、
        // Shift+7 是 "&"（美式键盘），按 e.key 匹配会漏。
        const lineMap: Record<string, LinePrefixKind> = {
          Digit7: 'ol',
          Digit8: 'ul',
          Period: 'quote',
        }
        const lineKind = lineMap[e.code]
        if (lineKind) {
          e.preventDefault()
          e.stopPropagation()
          applyLinePrefixTo(lineKind)
          return
        }
      }
    }

    // Slash command menu navigation
    if (slashQuery !== null) {
      if (e.key === 'ArrowDown') {
        e.preventDefault()
        window.dispatchEvent(new CustomEvent('sr:slash-nav', { detail: 1 }))
        return
      }
      if (e.key === 'ArrowUp') {
        e.preventDefault()
        window.dispatchEvent(new CustomEvent('sr:slash-nav', { detail: -1 }))
        return
      }
      if (e.key === 'Escape') {
        e.preventDefault()
        setSlashQuery(null)
        return
      }
      if (e.key === 'Enter') {
        e.preventDefault()
        window.dispatchEvent(new CustomEvent('sr:slash-enter'))
        return
      }
    }

    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault()
      // A-04：生成中 / 队列暂停 / 已有本地队列 → 入队，不直发、不插队。
      submitDraft()
    }
  }

  // Track typing to open/close the slash command menu
  const handleChange = (v: string) => {
    setText(v)
    if (readOnly) return
    const ta = textareaRef.current
    if (ta) {
      const caret = ta.selectionStart ?? v.length
      // Find the extent of the current "word" being typed after the last
      // whitespace to decide whether to show the menu.
      const before = v.slice(0, caret)
      const m = /(\/[\w]*)$/.exec(before)
      if (m && m[1].startsWith('/')) {
        setSlashQuery(m[1])
      } else {
        setSlashQuery(null)
      }
    }
  }

  const selectSlashCommand = useCallback((command: string, autoSend?: boolean) => {
    // Replace the partial `/xxx` token with the full command
    setText((prev) => {
      const m = /(\/[\w]*)$/.exec(prev)
      if (m) return prev.slice(0, m.index) + command + ' '
      return prev + command + ' '
    })
    setSlashQuery(null)
    if (autoSend) {
      // Flag the intent — the useEffect below fires handleSend once
      // `text` has actually been committed by React. Reading `text`
      // from the next render (vs the closure here) avoids a race
      // where handleSend still sees the pre-command draft.
      setPendingAutoSend(true)
      return
    }
    textareaRef.current?.focus()
  }, [])

  // Drain the pendingAutoSend flag once the new draft has been
  // committed to state. Mirrors the Enter-key send path: the effect
  // runs after `text` settles, then calls handleSend exactly once.
  useEffect(() => {
    if (!pendingAutoSend) return
    if (sending) return
    if (!currentSessionId) {
      setPendingAutoSend(false)
      return
    }
    setPendingAutoSend(false)
    submitDraft()
  }, [pendingAutoSend, text, sending, currentSessionId, submitDraft])

  const addImage = useCallback((file: File) => {
    if (!IMAGE_TYPES.includes(file.type)) {
      addToast('error', '图片类型不支持，请选择 PNG、JPEG、GIF 或 WebP。')
      return
    }
    if (file.size > MAX_IMAGE_BYTES) {
      addToast('error', '单张图片不能超过 5 MiB。')
      return
    }
    const sessionId = activeSessionRef.current
    const pending = Array.from(pendingImagesRef.current.values()).filter((image) => image.sessionId === sessionId)
    if (imagesRef.current.length + pending.length >= MAX_IMAGES) {
      addToast('error', '每次最多上传 4 张图片。')
      return
    }
    const total = imagesRef.current.reduce((sum, image) => sum + imageBytes(image), 0)
      + pending.reduce((sum, image) => sum + image.size, 0)
    if (total + file.size > MAX_TOTAL_IMAGE_BYTES) {
      addToast('error', '图片总大小不能超过 20 MiB。')
      return
    }
    const id = Symbol()
    pendingImagesRef.current.set(id, { size: file.size, sessionId })
    const reader = new FileReader()
    reader.onload = () => {
      pendingImagesRef.current.delete(id)
      const result = reader.result
      if (typeof result !== 'string') {
        addToast('error', '图片读取失败，请重试。')
        return
      }
      if (!mountedRef.current || activeSessionRef.current !== sessionId) {
        addToast('error', '会话已切换或编辑器已关闭，图片未附加，请重新上传。')
        return
      }
      updateImages((prev) => [...prev, result])
    }
    reader.onerror = () => {
      pendingImagesRef.current.delete(id)
      addToast('error', '图片读取失败，请重试。')
    }
    reader.onabort = reader.onerror
    reader.readAsDataURL(file)
  }, [addToast, updateImages])

  const handlePaste = useCallback((e: React.ClipboardEvent) => {
    const items = Array.from(e.clipboardData.items)
    for (const item of items) {
      if (item.type.startsWith('image/')) {
        e.preventDefault()
        const blob = item.getAsFile()
        if (blob) addImage(blob)
        else addToast('error', '图片读取失败，请重试。')
      }
    }
  }, [addImage, addToast])

  const handleFileSelect = useCallback(() => {
    fileInputRef.current?.click()
  }, [])

  const handleFileChange = useCallback((e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0]
    if (file) addImage(file)
    e.target.value = ''
  }, [addImage])

  return (
    <div className="density-card border-t border-subtle bg-surface-raised">
      {/* Hidden file input reused for image attachments */}
      {!readOnly && (
        <input
          ref={fileInputRef}
          type="file"
          accept="image/png,image/jpeg,image/gif,image/webp"
          onChange={handleFileChange}
          className="hidden"
        />
      )}
      {/* Image previews */}
      {images.length > 0 && (
        <div className="mb-2 flex gap-2">
          {images.map((src, i) => (
            <div key={i} className="relative h-16 w-16">
              <img src={src} alt="" className="h-full w-full rounded-lg object-cover" />
              <button
                onClick={() => updateImages((prev) => prev.filter((_, j) => j !== i))}
                className="absolute -right-1.5 -top-1.5 rounded-full bg-surface-raised p-0.5 text-secondary hover:text-foreground"
              >
                <X className="h-3 w-3" />
              </button>
            </div>
          ))}
        </div>
      )}

      {/* A-04：生成中排队消息（可见 / 可编辑 / 可删，默认开启） */}
      {currentQueue.length > 0 && (
        <div
          className="mb-2 rounded-xl border border-subtle bg-surface px-2.5 py-2 text-xs"
          data-testid="composer-queue"
          role="region"
          aria-label="排队消息"
        >
          <div className="mb-1 flex items-center justify-between px-1 text-[10px] uppercase tracking-wider text-muted">
            <span>排队消息（{currentQueue.length}）</span>
            <span>
              {queuePaused ? '暂停中，点「继续下一条」后依次发送' : '当前轮结束后依次发送'}
            </span>
          </div>
          <p className="mb-1.5 px-1 text-[10px] text-muted">
            未发送的排队消息仅保存在当前页面，刷新页面会丢失
          </p>
          <ul className="flex flex-col gap-1">
            {currentQueue.map((item, index) => (
              <li
                key={item.id}
                data-testid="composer-queue-item"
                className="rounded-md border border-subtle bg-surface-raised px-2 py-1"
              >
                {editingQueueId === item.id ? (
                  <div className="flex items-center gap-1">
                    <input
                      value={queueEditText}
                      onChange={(e) => setQueueEditText(e.target.value)}
                      onKeyDown={(e) => {
                        if (e.key === 'Enter') {
                          e.preventDefault()
                          saveEditQueued(item)
                        } else if (e.key === 'Escape') {
                          e.preventDefault()
                          cancelEditQueued()
                        }
                      }}
                      aria-label="编辑排队消息"
                      className="min-w-0 flex-1 rounded border border-primary-500 bg-surface px-1.5 py-0.5 text-xs text-foreground outline-none"
                    />
                    <button
                      type="button"
                      onClick={() => saveEditQueued(item)}
                      title="保存排队消息"
                      className="rounded p-1 text-muted hover:text-success-fg"
                    >
                      <Check className="h-3 w-3" />
                    </button>
                    <button
                      type="button"
                      onClick={cancelEditQueued}
                      title="取消编辑"
                      className="rounded p-1 text-muted hover:text-foreground"
                    >
                      <X className="h-3 w-3" />
                    </button>
                  </div>
                ) : (
                  <div className="flex items-center gap-1.5">
                    <span className="w-4 shrink-0 text-right text-[10px] text-muted">
                      {index + 1}.
                    </span>
                    <span
                      className="min-w-0 flex-1 truncate text-secondary"
                      title={item.content}
                    >
                      {item.content || '（仅图片）'}
                    </span>
                    {item.images.length > 0 && (
                      <span className="shrink-0 text-[10px] text-muted">
                        {item.images.length} 张图
                      </span>
                    )}
                    {item.error && (
                      <button
                        type="button"
                        onClick={() =>
                          useComposerQueue
                            .getState()
                            .setError(item.sessionId, item.id, null)
                        }
                        title="重试发送排队消息"
                        className="flex shrink-0 items-center gap-0.5 rounded px-1 text-danger-fg hover:underline"
                      >
                        <RotateCcw className="h-3 w-3" />
                        重试
                      </button>
                    )}
                    {queueEditable && (
                      <>
                        <button
                          type="button"
                          onClick={() => startEditQueued(item)}
                          title="编辑排队消息"
                          className="rounded p-0.5 text-muted hover:text-foreground"
                        >
                          <Pencil className="h-3 w-3" />
                        </button>
                        <button
                          type="button"
                          onClick={() =>
                            useComposerQueue.getState().remove(item.sessionId, item.id)
                          }
                          title="删除排队消息"
                          className="rounded p-0.5 text-muted hover:text-danger-fg"
                        >
                          <X className="h-3 w-3" />
                        </button>
                      </>
                    )}
                  </div>
                )}
                {item.error && (
                  <p className="mt-1 pl-5 text-[10px] text-danger-fg">
                    发送失败：{item.error}
                  </p>
                )}
              </li>
            ))}
          </ul>
        </div>
      )}

      {/* Slash command menu (anchored above the toolbar row) */}
      <div className="relative">
        {!readOnly && slashQuery !== null && (
          <SlashCommandMenu query={slashQuery} onSelect={selectSlashCommand} />
        )}
      </div>

      {/* Composer 卡片（R-014 G0-A）：对齐 ZCode data-composer-layout ——
          一个大圆角容器包住「编辑器行 + 工具条行（状态行移入框内）」。
          §9 视觉对齐：focus 边框换 accent(brand)、背景微升 surface-raised、
          亮色主题带柔和投影（shadow-composer，dark 无阴影），squircle 渐进增强。 */}
      <div
        className="glass composer-shell relative flex flex-col gap-2 rounded-2xl border-[0.5px] border-subtle bg-surface shadow-composer transition-colors hover:border-strong focus-within:border-accent focus-within:bg-surface-raised"
        data-composer-leading-content
      >
        {/* 上下文用量环：卡片右上角绝对定位（hover 向上弹七段明细） */}
        {usage.hasLimit && modelInfo && (
          <div className="group/usage absolute right-4 top-2 z-10" data-testid="composer-context-ring-wrap">
            <div aria-hidden="true" data-testid="composer-context-ring" className="relative">
              {/* 2026-11-27 回退：分段环（segments=breakdown）经真机评估退回——
                  20px 下 7 段 viz 色读不出"用量状态"，且 system_prompt 恒占主导
                  → 环恒为紫色，丢失原单色 tone（绿/黄/红）的状态语义。
                  ZCode 同场景即单色 tone 环，分段只在 hover 面板呈现。 */}
              <ContextRing segments={EMPTY_SEGMENTS} percent={usage.percent} tone={tokenTone(usage.percent)} size={20} />
              {usage.isStale && (
                <span
                  className="absolute -right-1 -top-1 text-warning-fg"
                  title="模型信息来自内置/fallback 数据，非最新抓取"
                  data-testid="composer-context-stale"
                >
                  <AlertTriangle className="h-2.5 w-2.5" />
                </span>
              )}
            </div>
            <div className="glass invisible absolute bottom-full right-0 z-50 mb-2 w-72 rounded-xl border border-subtle !bg-surface-overlay p-3 opacity-0 shadow-2xl transition-opacity group-hover/usage:visible group-hover/usage:opacity-100" data-testid="context-breakdown-popover">
              <div className="mb-2 flex items-center justify-between text-[11px]">
                <span className="font-medium text-foreground">上下文用量</span>
                <span className="font-mono text-muted">
                  {formatTokens(usage.usedTokens)} / {formatTokens(usage.limitTokens)} ({usage.percent.toFixed(1)}%)
                </span>
              </div>
              <BreakdownList segments={breakdown} />
              <div className="mt-2 border-t border-subtle pt-2 text-[10px] text-muted">
                剩余可用 {formatTokens(usage.remainingTokens)} · {usage.source === 'measured' ? '后端实测' : '后端估算'}
              </div>
            </div>
          </div>
        )}
        {/* 编辑器行：上传按钮在 textarea 左侧同一行（普通 flex 流，不 absolute），
            发送按钮绝对定位卡片右下角。状态栏在下一行，三者互不重叠。 */}
        <div className="flex items-end gap-2" data-composer-trailing-actions>
          {!readOnly && (
            <button
              onClick={handleFileSelect}
              disabled={isStreaming}
              className="composer-action shrink-0 rounded-lg text-muted hover:bg-hover hover:text-foreground transition-colors disabled:opacity-30"
              title="上传图片"
            >
              <ImageIcon className="h-4 w-4" />
            </button>
          )}
          <textarea
            ref={textareaRef}
            value={text}
            onChange={(e) => handleChange(e.target.value)}
            onKeyDown={handleKeyDown}
            onPaste={readOnly ? undefined : handlePaste}
            placeholder={
              isStreaming
                ? '正在生成中… (Enter 加入队列)'
                : queuePaused
                  ? `队列已暂停${currentQueue.length > 0 ? `（剩余 ${currentQueue.length} 条）` : ''}… (Enter 加入队列)`
                  : currentQueue.length > 0
                    ? `有 ${currentQueue.length} 条排队消息尚未发送… (Enter 加入队列)`
                    : currentSessionId
                      ? '输入消息... (Shift+Enter 换行)'
                      : '选择或创建会话'
            }
            disabled={!currentSessionId}
            rows={1}
            className="min-w-0 flex-1 resize-none bg-transparent pr-10 text-sm text-foreground placeholder:text-muted outline-none disabled:opacity-50"
          />
          {/* 发送/停止绝对定位卡片右下角（trailing），不占 DOM 行空间 */}
          {isStreaming ? (
            <div className="absolute bottom-3 right-4 flex items-center gap-1">
              {(text.trim() || images.length > 0) && (
                <button
                  type="button"
                  onClick={enqueueCurrent}
                  className="composer-action rounded-full bg-accent-solid text-accent-foreground transition-colors hover:bg-accent-hover-solid"
                  title="加入队列 (Enter)"
                  aria-label="加入队列"
                  data-testid="composer-queue-send"
                >
                  <Send className="h-4 w-4" />
                </button>
              )}
              <button
                type="button"
                onClick={handleCancel}
                className="composer-action rounded-full bg-danger-surface text-danger-fg border border-danger-border hover:bg-danger/20 transition-colors"
                title="停止生成"
                aria-label="停止生成"
                data-testid="composer-stop"
              >
                <Square className="h-4 w-4" />
              </button>
            </div>
          ) : queueDraftMode ? (
            <button
              type="button"
              onClick={enqueueCurrent}
              disabled={(!text.trim() && images.length === 0) || !currentSessionId}
              className="composer-action absolute bottom-3 right-4 rounded-full bg-accent-solid text-accent-foreground transition-colors hover:bg-accent-hover-solid disabled:opacity-30"
              title="加入队列 (Enter)"
              aria-label="加入队列"
              data-testid="composer-queue-send"
            >
              <Send className="h-4 w-4" />
            </button>
          ) : (
            <button
              onClick={handleSend}
              disabled={sending || (!text.trim() && images.length === 0) || !currentSessionId}
              className="composer-action absolute bottom-3 right-4 rounded-full bg-accent-solid text-accent-foreground transition-colors hover:bg-accent-hover-solid disabled:opacity-30"
              title="发送 (Enter)"
              data-testid="composer-send"
            >
              <Send className="h-4 w-4" />
            </button>
          )}
        </div>

        {/* 工具条行（框内底部）*/}
        <ComposerStatusBar sessionId={currentSessionId} queuedCount={currentQueue.length} />
      </div>
    </div>
  )
}

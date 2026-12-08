import { useState, useRef, useCallback, useEffect, useLayoutEffect } from 'react'
import { Send, Image as ImageIcon, X, Square, AlertTriangle } from 'lucide-react'
import { useChatStore } from '../../stores/chat'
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

  const handleSend = useCallback(async () => {
    if (sending) return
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

    const content = (composeMessage ?? ((s) => s))(text.trim())
    const messageImages = [...imagesRef.current]
    const persona = currentSessionId ? getSessionPersona(currentSessionId) : undefined
    if (draftKey) localStorage.removeItem(draftKey)
    setText('')
    updateImages(() => [])
    setSending(true)
    setSlashQuery(null)

    // Optimistic: add user message to store immediately with a local temp id.
    const tempUserId = uuid('msg')
    addMessage({
      id: tempUserId,
      session_id: currentSessionId,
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
        session_id: currentSessionId,
        content,
        images: messageImages.length > 0 ? messageImages : undefined,
        agent_id: persona && persona !== 'chat' ? persona : undefined,
        mode,
        model: currentSessionId ? getModelForSession(currentSessionId) : undefined,
        thinking: thinkingMode,
      })

      // Store attempt_id for cancel support
      if (res.attempt_id) {
        setActiveAttempt(res.attempt_id)
      }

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
      if (activeSessionRef.current === currentSessionId) {
        setText((draft) => [text, draft].filter(Boolean).join('\n\n'))
        updateImages((draft) => [...messageImages, ...draft])
      } else {
        if (text && draftKey) {
          const draft = localStorage.getItem(draftKey) ?? ''
          localStorage.setItem(draftKey, [text, draft].filter(Boolean).join('\n\n'))
        }
        if (messageImages.length > 0) {
          if (!mountedRef.current) {
            addToast('error', '图片附件未能恢复，请返回原会话重新上传。')
          } else {
            const draft = imageDraftsRef.current.get(currentSessionId) ?? []
            imageDraftsRef.current.set(currentSessionId, [...messageImages, ...draft])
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
      setSending(false)
    }
  }, [text, currentSessionId, draftKey, composeMessage, sending, addMessage, setActiveAttempt, getSessionPersona, addToast, mode, getModelForSession, thinkingMode, updateImages])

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
      if (isStreaming) {
        handleCancel()
      } else {
        handleSend()
      }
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
    void handleSend()
  }, [pendingAutoSend, text, sending, currentSessionId, handleSend])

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
    <div className="border-t border-subtle bg-surface-raised p-4">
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
                className="absolute -right-1.5 -top-1.5 rounded-full bg-surface-raised p-0.5 text-secondary hover:text-white"
              >
                <X className="h-3 w-3" />
              </button>
            </div>
          ))}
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
        className="glass composer-shell relative flex flex-col gap-2 rounded-2xl border-[0.5px] border-subtle bg-surface px-4 py-3 shadow-composer transition-colors hover:border focus-within:border-accent focus-within:bg-surface-raised"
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
            <div className="glass invisible absolute bottom-full right-0 z-50 mb-2 w-72 rounded-xl border border-subtle !bg-[var(--surface-solid)] p-3 opacity-0 shadow-2xl transition-opacity group-hover/usage:visible group-hover/usage:opacity-100" data-testid="context-breakdown-popover">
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
              className="shrink-0 rounded-lg p-1.5 text-muted hover:bg-surface hover:text-foreground transition-colors disabled:opacity-30"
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
                ? '正在生成中... (Enter 停止)'
                : currentSessionId
                  ? '输入消息... (Shift+Enter 换行)'
                  : '选择或创建会话'
            }
            disabled={!currentSessionId}
            rows={1}
            className="min-w-0 flex-1 resize-none bg-transparent pr-10 text-sm text-foreground placeholder-slate-500 outline-none disabled:opacity-50"
          />
          {/* 发送/停止绝对定位卡片右下角（trailing），不占 DOM 行空间 */}
          <div className="flex items-center gap-1">
            {isStreaming ? (
              <button
                onClick={handleCancel}
                className="absolute bottom-3 right-4 rounded-full bg-red-600 p-2 text-white hover:bg-red-700 transition-colors"
                title="停止生成"
                aria-label="停止生成"
              >
                <Square className="h-4 w-4" />
              </button>
            ) : (
              <button
                onClick={handleSend}
                disabled={sending || (!text.trim() && images.length === 0) || !currentSessionId}
                className="absolute bottom-3 right-4 rounded-full bg-accent-500 p-2 text-white transition-colors hover:bg-accent-400 disabled:opacity-30"
                title="发送 (Enter)"
                data-testid="composer-send"
              >
                <Send className="h-4 w-4" />
              </button>
            )}
          </div>
        </div>

        {/* 工具条行（框内底部）*/}
        <ComposerStatusBar sessionId={currentSessionId} />
      </div>
    </div>
  )
}

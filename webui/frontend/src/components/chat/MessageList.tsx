import { useRef, useEffect, useMemo, useState } from 'react'
import { Virtuoso } from 'react-virtuoso'
import type { VirtuosoHandle } from 'react-virtuoso'
import { useChatStore, type Message } from '../../stores/chat'
import { useLayoutStore } from '../../stores/layout'
import { useSSEStore } from '../../stores/sse'
import { useSessionStore } from '../../stores/session'
import { useChatSessionId } from '../../contexts/ChatSessionContext'
import { MessageBubble } from './MessageBubble'
import { AssistantMessage } from './AssistantMessage'
import { GoalMessage } from './GoalMessage'
import { EmptyState } from '../common/EmptyState'
import { QueuePauseBanner } from './QueuePauseBanner'
import { ContextUsageBar } from './ContextUsageBar'
import { CompactBanner } from './CompactBanner'
import { QuickStartChips } from './QuickStartChips'
import { MessageSquare, ChevronDown, Loader2 } from 'lucide-react'
import { formatTime, dayLabel } from '../../utils/time'
import { getMessageListConfig } from './chatUiConfig'

// ── Separator support ─────────────────────────────────────────

interface SeparatorItem {
  _type: 'separator'
  _key: string
  round: number
}

type ListItem = Message | SeparatorItem

function isSeparator(item: ListItem): item is SeparatorItem {
  return (item as SeparatorItem)._type === 'separator'
}

/**
 * Inject round separator items into a sorted message list.
 * Inserts a separator before the first message of each new round.
 */
function injectSeparators(messages: Message[], keyFn: (m: Message) => string | null): ListItem[] {
  const items: ListItem[] = []
  let lastKey: string | null = null
  for (const msg of messages) {
    const key = keyFn(msg)
    if (key != null && key !== lastKey) {
      items.push({ _type: 'separator', _key: `sep-${key}`, round: parseInt(key.replace(/\D/g, ''), 10) || 0 })
      lastKey = key
    }
    items.push(msg)
  }
  return items
}

// ── Round separator component ─────────────────────────────────

function RoundSeparator({ round }: { round: number }) {
  const config = getMessageListConfig()
  const label = config.labels.roundSeparator.replace('{n}', String(round))
  return (
    <div className="flex items-center gap-3 px-4 pt-4 pb-1">
      <div className={`h-px flex-1 bg-${config.colors.separatorLine}`} />
      <span className={`rounded-full bg-${config.colors.separatorPill} px-2.5 py-0.5 text-[11px] font-medium text-${config.colors.separatorText}`}>
        {label}
      </span>
      <div className={`h-px flex-1 bg-${config.colors.separatorLine}`} />
    </div>
  )
}

export interface MessageListProps {
  /**
   * When provided, round separator dividers are injected between messages
   * whose key changes. The key is derived from the message metadata
   * (e.g. metadata.round). Messages with a null key get no separator.
   */
  separatorKey?: (msg: Message) => string | null
  /**
   * When this string changes, scroll the list to the top.
   * Used by callers (e.g. StudyChat) to jump to a new round's messages.
   */
  scrollKey?: string
}


export function MessageList({ separatorKey, scrollKey }: MessageListProps = {}) {
  const messages = useChatStore((s) => s.messages)
  const streamingMessageId = useChatStore((s) => s.streamingMessageId)
  const chatLayout = useLayoutStore((s) => s.chatLayout)
  const queuePaused = useChatStore((s) => s.queuePaused)
  const hasMore = useChatStore((s) => s.hasMore)
  const loadMoreMessages = useChatStore((s) => s.loadMoreMessages)
  const currentSessionId = useChatSessionId()
  const storeCurrentSessionId = useSessionStore((s) => s.currentSessionId)
  const loadingSessionId = useSessionStore((s) => s.loadingSessionId)
  const sessionLoadError = useSessionStore((s) => s.sessionLoadError)
  const switchSession = useSessionStore((s) => s.switchSession)
  const isReplaying = useSSEStore((s) =>
    currentSessionId ? s.replayingSessions.has(currentSessionId) : false,
  )
  const virtuosoRef = useRef<VirtuosoHandle>(null)
  const [atBottom, setAtBottom] = useState(true)
  // P0-3: single config source for all labels/visibility in this component.
  const config = getMessageListConfig()

  // P0-1: messages is a stable Map reference between updates (Zustand/immer
  // only replaces it on an actual message mutation), so useMemo here avoids
  // re-filtering/re-sorting on every unrelated render (e.g. atBottom change).
  const rawMessages = useMemo(
    () => Array.from(messages.values())
      .filter((m) => !currentSessionId || m.session_id === currentSessionId)
      .sort((a, b) => a.created_at - b.created_at),
    [messages, currentSessionId],
  )

  const messageList: ListItem[] = useMemo(
    () => separatorKey ? injectSeparators(rawMessages, separatorKey) : rawMessages,
    [rawMessages, separatorKey],
  )

  const isQueuePaused = currentSessionId
    ? queuePaused.get(currentSessionId) ?? false
    : false
  const showLoadMore = currentSessionId
    ? hasMore.get(currentSessionId) ?? false
    : false

  useEffect(() => {
    // 回放期历史事件不断改变长度时不要强制把用户拽到底部；
    // replay.done 后 isReplaying 翻转，会在此时再滚一次到底。
    if (isReplaying) return
    if (messageList.length > 0) {
      const timer = setTimeout(() => {
        virtuosoRef.current?.scrollToIndex({
          index: messageList.length - 1,
          align: 'end',
        })
      }, 50)
      return () => clearTimeout(timer)
    }
  }, [messageList.length, isReplaying])

  // Scroll to top when scrollKey changes (e.g. round switch)
  useEffect(() => {
    if (scrollKey === undefined) return
    const timer = setTimeout(() => {
      virtuosoRef.current?.scrollToIndex({ index: 0, align: 'start' })
    }, 50)
    return () => clearTimeout(timer)
  }, [scrollKey])

  // Listen for global "focus chat" event (from sidebar chat icon)
  useEffect(() => {
    const handler = () => {
      virtuosoRef.current?.scrollToIndex({
        index: messageList.length - 1,
        align: 'end',
      })
    }
    window.addEventListener('sr:focus-chat', handler)
    return () => window.removeEventListener('sr:focus-chat', handler)
  }, [messageList.length])

  // Session switch loading/error state only applies to the main chat's
  // current session (never leak into StudyChat / OrchestratorChat, whose
  // ChatSessionProvider supplies a different sessionId).
  const isMainSession =
    currentSessionId != null && currentSessionId === storeCurrentSessionId
  const isSessionLoading =
    isMainSession && loadingSessionId === currentSessionId
  const activeLoadError =
    isMainSession && sessionLoadError?.sessionId === currentSessionId
      ? sessionLoadError
      : null

  const banner = isQueuePaused ? <QueuePauseBanner /> : null
  const compactBanner = config.visibility.showCompactBanner ? <CompactBanner /> : null
  const usageBar = config.visibility.showContextBar ? <ContextUsageBar /> : null

  if (isSessionLoading) {
    return (
      <div
        className="flex h-full flex-col items-center justify-center gap-3 text-muted"
        role="status"
        aria-live="polite"
        data-testid="session-loading"
      >
        <Loader2 className="h-5 w-5 animate-spin text-primary-400" />
        <span className="text-sm">正在加载会话…</span>
      </div>
    )
  }

  if (activeLoadError && messageList.length === 0) {
    return (
      <div
        className="flex h-full flex-col items-center justify-center p-6"
        role="alert"
        data-testid="session-load-error"
      >
        <div className="flex max-w-md flex-col items-center gap-2 rounded-xl border border-danger-fg-muted bg-surface px-4 py-4 text-center">
          <p className="text-sm font-medium text-danger-fg">会话加载失败</p>
          <p className="break-all text-xs text-muted">{activeLoadError.message}</p>
          <button
            type="button"
            onClick={() => {
              void switchSession(activeLoadError.sessionId, { force: true })
            }}
            className="mt-1 rounded-lg border border-strong px-3 py-1.5 text-xs text-foreground transition-colors hover:bg-hover"
          >
            重试
          </button>
        </div>
      </div>
    )
  }

  const loadErrorBanner = activeLoadError ? (
    <div
      role="alert"
      data-testid="session-load-error-banner"
      className="mx-4 mb-2 flex items-center justify-between gap-3 rounded-lg border border-danger-fg-muted bg-danger-surface px-3 py-2 text-xs text-danger-fg"
    >
      <span className="min-w-0 break-all">会话加载失败：{activeLoadError.message}</span>
      <button
        type="button"
        onClick={() => {
          void switchSession(activeLoadError.sessionId, { force: true })
        }}
        className="shrink-0 rounded border border-strong px-2 py-0.5 text-foreground transition-colors hover:bg-hover"
      >
        重试
      </button>
    </div>
  ) : null

  if (messageList.length === 0) {
    return (
      <div className="flex h-full flex-col">
        {banner}
        {compactBanner}
        {usageBar}
        <div className="flex flex-1 items-center justify-center">
          <EmptyState
            icon={<MessageSquare className="h-12 w-12" />}
            title={config.labels.emptyTitle}
            description={config.labels.emptyDescription}
          />
        </div>
        {config.visibility.showQuickStartChips && (
          <div className="flex flex-col items-center pb-6">
            <QuickStartChips />
          </div>
        )}
      </div>
    )
  }

  return (
    <div className="flex h-full flex-col">
      {banner}
      {compactBanner}
      {usageBar}
      {loadErrorBanner}
      <Virtuoso
        ref={virtuosoRef}
        data={messageList}
        totalCount={messageList.length}
        atBottomStateChange={setAtBottom}
        components={{
          Header: showLoadMore
            ? () => (
                <div className="flex justify-center py-2">
                  <button
                    onClick={() => currentSessionId && loadMoreMessages(currentSessionId)}
                    className="rounded-full border border-strong px-3 py-1 text-xs text-muted transition-colors hover:border-strong hover:text-foreground"
                  >
                    {config.labels.loadMore}
                  </button>
                </div>
              )
            : undefined,
        }}
        itemContent={(_index, item) => {
          // Round separator items
          if (isSeparator(item)) {
            return <RoundSeparator round={item.round} />
          }

          const message = item as Message

          // Day separator: show a date divider when the calendar day
          // changes from the previous message.
          const prev = _index > 0 ? messageList[_index - 1] : null
          const showDay =
            config.visibility.showDaySeparators &&
            (_index === 0 ||
              (prev && !isSeparator(prev) && dayLabel((prev as Message).created_at) !== dayLabel(message.created_at)))
          const daySeparator = showDay ? (
            <div className="flex items-center gap-3 px-4 pt-3">
              <div className="h-px flex-1 bg-surface" />
              <span className="text-[11px] text-muted">{dayLabel(message.created_at)}</span>
              <div className="h-px flex-1 bg-surface" />
            </div>
          ) : null

          // Tool messages are persisted to DB for history reconstruction
          // (see _convert_messages_to_history in backend) but should NOT
          // render as Agent cards in the UI. Each tool result is already
          // shown inline inside the assistant message's ToolCallGroup.
          // Previously these 13+ tool records were rendered as empty Agent
          // cards, polluting the chat view.
          if (message.role === 'tool') return null

          // Error messages: show as warning bubble with collapsible detail
          if (message.message_type === 'error') {
            return (
              <>
                {daySeparator}
              <div className="px-4 py-3 transition-all">
                <div className="flex gap-3">
                  <div className="mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-danger-surface text-danger-fg">
                    ⚠
                  </div>
                  <div className="min-w-0 flex-1">
                    <div className="mb-1 flex items-center gap-2 text-xs">
                      <span className="font-medium text-danger-fg">{config.labels.errorLabel}</span>
                      <span className="text-muted">{formatTime(message.created_at)}</span>
                    </div>
                    <div className="rounded-lg border border-danger-fg-muted bg-danger-surface px-3 py-2 text-sm text-danger-fg">
                      {message.parts?.map((part, i) => (
                        <span key={i}>{part.type === 'text' ? part.text : ''}</span>
                      ))}
                      {message.metadata?.details && (
                        <details className="mt-2">
                          <summary className="cursor-pointer text-xs text-danger-fg hover:text-danger-fg">
                          {config.labels.errorDetail}
                          </summary>
                          <pre className="mt-2 overflow-x-auto whitespace-pre-wrap break-all rounded bg-danger-surface p-2 text-xs text-danger-fg">
                            {message.metadata.details}
                          </pre>
                        </details>
                      )}
                    </div>
                  </div>
                </div>
              </div>
              </>
            )
          }

          // Compaction messages: show as historical summary card
          if (message.message_type === 'compaction') {
            return (
              <>
                {daySeparator}
              <div className="px-4 py-3 transition-all">
                <div className="rounded-lg border border-subtle bg-surface-raised/30 px-3 py-2.5">
                  <div className="mb-1 flex items-center gap-2 text-xs">
                    <span className="font-medium text-muted">{config.labels.compactionLabel}</span>
                    <span className="text-muted">{formatTime(message.created_at)}</span>
                  </div>
                  <div className="text-sm text-muted leading-relaxed">
                    {message.parts?.map((part, i) => (
                      <span key={i}>{part.type === 'text' ? part.text : ''}</span>
                    ))}
                  </div>
                </div>
              </div>
              </>
            )
          }

          // Goal messages: system state snapshot card (change type +
          // progress, collapsible criteria / evidence audit).
          if (message.message_type === 'goal') {
            return (
              <>
                {daySeparator}
                <GoalMessage message={message} />
              </>
            )
          }

          const isStreaming = message.id === streamingMessageId
          // Queued: assistant placeholder with no parts and not currently streaming.
          const isQueued =
            message.role === 'assistant' &&
            message.metadata?.queue_status === 'queued' &&
            !isStreaming
          if (message.role === 'user') {
            return (
              <>
                {daySeparator}
                <MessageBubble
                  message={message}
                  layout={chatLayout}
                  hideCodeTail={message.session_id.startsWith('dag:')}
                />
              </>
            )
          }
          return (
            <>
              {daySeparator}
              {/* Defense-in-depth (F1): a part-less non-streaming
                  message is a header-only empty card — skip it here
                  (AssistantMessage can't early-return; it calls hooks
                  after this point). */}
              {message.parts.length === 0 && !isStreaming && !isQueued ? null : (
                <AssistantMessage
                  message={message}
                  isStreaming={isStreaming}
                  isQueued={isQueued}
                  layout={chatLayout}
                />
              )}
            </>
          )
        }}
        followOutput={isReplaying ? false : 'smooth'}
        overscan={200}
        style={{ height: '100%' }}
      />

      {/* Floating scroll-to-bottom arrow (DeepSeek-style).
          Visible only when user has scrolled away from the latest message. */}
      {!atBottom && messageList.length > 0 && (
        <button
          type="button"
          onClick={() =>
            virtuosoRef.current?.scrollToIndex({
              index: messageList.length - 1,
              align: 'end',
            })
          }
          className="absolute bottom-3 right-3 z-20 flex h-8 w-8 items-center justify-center rounded-full border border-strong bg-surface-raised/90 text-secondary shadow-lg backdrop-blur transition-all hover:border-primary-500 hover:bg-hover hover:text-primary-300 active:scale-95"
          title={config.labels.scrollToBottom}
          aria-label={config.labels.scrollToBottom}
        >
          <ChevronDown className="h-4 w-4" />
        </button>
      )}
    </div>
  )
}
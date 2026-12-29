import { useMemo } from 'react'
import { X, Star } from 'lucide-react'
import { useSessionStore, type Session } from '../../stores/session'
import { useChatStore } from '../../stores/chat'
import { useUiConfig } from '../../hooks/useUiConfig'
import { SESSION_STATUS_META, resolveSessionStatus } from '../../utils/status'

export function SessionTabs() {
  const openSessionIds = useSessionStore((s) => s.openSessionIds)
  const currentSessionId = useSessionStore((s) => s.currentSessionId)
  const sessions = useSessionStore((s) => s.sessions)
  const switchSession = useSessionStore((s) => s.switchSession)
  const closeSession = useSessionStore((s) => s.closeSession)
  const uiConfig = useUiConfig()
  const badgeEnabled = uiConfig.sessionList.statusBadge.enabled
  const lockedReadOnlyEnabled = uiConfig.sessionList.lockedReadOnly
  const statusMap = useChatStore((s) => s.sessionStatuses)
  const pendingPermission = useChatStore((s) => s.pendingPermission)
  const askedUserSessions = useChatStore((s) => s.askedUserSessions)
  const queueLengths = useChatStore((s) => s.queueLengths)
  const queuePaused = useChatStore((s) => s.queuePaused)
  const streamingMessageId = useChatStore((s) => s.streamingMessageId)

  // Build open sessions in order; if metadata missing, skip
  const openSessions = useMemo(
    () =>
      (openSessionIds ?? [])
        .map((id) => (sessions ?? []).find((sess) => sess.id === id))
        .filter((s): s is Session => Boolean(s)),
    [openSessionIds, sessions]
  )

  return (
    <div className="flex h-10 items-center gap-1 border-b border-subtle bg-surface px-2 overflow-x-auto flex-shrink-0">
      {openSessions.map((sess) => {
        const isActive = sess.id === currentSessionId
        const status = resolveSessionStatus(sess.id, {
          statuses: statusMap,
          pendingPermission,
          askedUserSessions,
          queueLengths,
          queuePaused,
          streamingMessageId,
          currentSessionId,
        })
        const locked = lockedReadOnlyEnabled && status === 'running'
        const statusLabel = status ? SESSION_STATUS_META[status].label : null
        const statusHint = statusLabel
          ? isActive
            ? statusLabel
            : `${statusLabel}（最近已知，切回该会话后更新）`
          : null
        return (
          <div
            key={sess.id}
            data-locked={locked ? 'true' : undefined}
            className={`group relative flex h-7 items-center gap-1.5 rounded-t-md border-b-2 px-2.5 text-xs transition-colors cursor-pointer flex-shrink-0
              ${isActive
                ? 'border-info-fg bg-surface-raised text-foreground'
                : 'border-transparent text-muted hover:bg-hover hover:text-foreground'
              } ${locked ? 'opacity-60' : ''}
            `}
            onClick={() => void switchSession(sess.id)}
            title={
              statusHint
                ? isActive
                  ? `${sess.title}（${statusLabel}）`
                  : `${sess.title} · ${statusHint}`
                : sess.title
            }
          >
            {badgeEnabled && status && (
              <span
                className={`h-1.5 w-1.5 flex-shrink-0 rounded-full ${SESSION_STATUS_META[status].dotClass}`}
                data-testid={`session-tab-status-${sess.id}`}
                data-status={status}
                title={statusHint ?? undefined}
                aria-label={`状态：${statusHint ?? statusLabel}`}
              />
            )}
            {sess.starred && (
              <Star className="h-3 w-3 fill-slate-300 text-secondary flex-shrink-0" />
            )}
            <span className="max-w-[160px] truncate" title={sess.title}>{sess.title}</span>
            <button
              onClick={(e) => {
                e.stopPropagation()
                closeSession(sess.id)
              }}
              className="flex h-4 w-4 items-center justify-center rounded text-muted hover:bg-hover hover:text-foreground opacity-0 group-hover:opacity-100 transition-opacity"
              title="关闭（保留历史）"
            >
              <X className="h-3 w-3" />
            </button>
          </div>
        )
      })}

      {/* Spacer pushes search button right */}
      <div className="flex-1" />
    </div>
  )
}

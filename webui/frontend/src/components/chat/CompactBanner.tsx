import { useEffect, useState } from 'react'
import { AlertTriangle, Check } from 'lucide-react'
import { useChatStore } from '../../stores/chat'
import { useChatSessionId } from '../../contexts/ChatSessionContext'
import { getCompactBannerLabels } from './chatUiConfig'

/**
 * 非消息流提示条：显示在消息列表顶部，告知本轮/本次自动压缩结果。
 * - 成功：上下文已压缩（带压缩层）
 * - 失败/回滚：压缩失败，已保留完整历史（带原因）
 * 自动消失（5 秒）。只对当前会话的最近一次事件生效。
 */
export function CompactBanner() {
  const lastCompaction = useChatStore((s) => s.lastCompaction)
  const sessionId = useChatSessionId()
  const [visible, setVisible] = useState(false)

  const mismatch =
    !!lastCompaction?.sessionId &&
    !!sessionId &&
    lastCompaction.sessionId !== sessionId

  useEffect(() => {
    if (!lastCompaction || mismatch) {
      setVisible(false)
      return
    }
    setVisible(true)
    const timer = setTimeout(() => setVisible(false), 5000)
    return () => clearTimeout(timer)
  }, [lastCompaction, mismatch])

  if (!visible || !lastCompaction || mismatch) return null

  const labels = getCompactBannerLabels()
  const failed = lastCompaction.status === 'failed'
  const truncated = lastCompaction.status === 'truncated'

  if (truncated) {
    const count = lastCompaction.count ?? 0
    const text = labels.compactTruncated.replace('{count}', String(count))
    const detail = lastCompaction.error
    return (
      <div
        className="flex items-start gap-2 border-b border-warning-border bg-warning-fill px-4 py-2 text-xs text-warning-fg"
        role="status"
        aria-live="polite"
        data-testid="compact-banner-truncated"
        title={detail || text}
      >
        <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
        <div className="min-w-0 flex-1 break-words">
          <span className="block">{text}</span>
          {detail && (
            <span
              className="mt-0.5 block text-[11px] opacity-80"
              data-testid="compact-banner-truncated-detail"
            >
              {detail}
            </span>
          )}
        </div>
      </div>
    )
  }

  if (failed) {
    const detail = lastCompaction.error || '未知错误'
    const text = labels.compactFailed.replace('{error}', detail)
    return (
      <div
        className="flex items-start gap-2 border-b border-danger-fg-muted bg-danger-surface px-4 py-2 text-xs text-danger-fg"
        role="alert"
        aria-live="assertive"
        data-testid="compact-banner-failed"
      >
        <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
        {/* 失败原因必须完整可见：允许换行，不再单行 truncate（此前尾部如（累计 1 条）被省略） */}
        <span className="min-w-0 flex-1 break-words whitespace-pre-wrap" title={text}>{text}</span>
      </div>
    )
  }

  const layer = lastCompaction.layer || 'unknown'
  return (
    <div
      className="flex items-center gap-2 border-b border-success-border bg-success-surface px-4 py-2 text-xs text-success-fg"
      role="status"
      aria-live="polite"
      data-testid="compact-banner"
    >
      <Check className="h-3.5 w-3.5 shrink-0" />
      <span className="min-w-0 truncate">{labels.compactSuccess.replace('{layer}', layer)}</span>
    </div>
  )
}

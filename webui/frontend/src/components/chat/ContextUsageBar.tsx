import { AlertTriangle } from 'lucide-react'
import { useChatSessionId } from '../../contexts/ChatSessionContext'
import { useContextUsage } from '../../hooks/useContextUsage'
import { tokenTone, toneFillClass } from '../../utils/tokenThresholds'
import { formatTokens } from '../../utils/contextUsage'

/**
 * 上下文用量顶条 —— 纯展示组件。
 *
 * 自动压缩只由后端对话循环负责（循环每轮开始时调用 compactor）；前端不再
 * 观测阈值并 POST /chat/send_async('/compact')，避免既触发第二套压缩、又在
 * 对话里落一条假的 /compact 用户消息与助手回复。用户手动 /compact 仍走
 * Composer → 后端 slash 拦截，行为不变。
 */
export function ContextUsageBar() {
  const sessionId = useChatSessionId()
  // R-014 F4-b：统一口径 —— 实测优先、无实测用字符估算；阈值统一到
  // `utils/tokenThresholds.ts`（此前本文件另有一份 tierFor，两处事实源）。
  const usage = useContextUsage(sessionId)

  const limit = usage.limitTokens
  const pct = usage.percent
  const tone = tokenTone(pct)
  const barClass = toneFillClass(tone)
  const textClass =
    tone === 'danger' ? 'text-danger-fg' : tone === 'warn' ? 'text-warning-fg' : 'text-success-fg'

  if (limit <= 0) return null

  return (
    <div className="flex items-center gap-2 border-b border-subtle bg-surface px-4 py-1.5 text-[11px]">
      <div className="flex-1">
        <div className="h-1.5 w-full overflow-hidden rounded-full bg-surface-raised">
          <div
            className={`h-full transition-all duration-300 ${barClass}`}
            style={{ width: `${pct}%` }}
            data-testid="context-progress-bar"
          />
        </div>
      </div>
      <div className={`flex items-center gap-1 font-mono ${textClass}`}>
        <span data-testid="context-usage-text">
          {usage.source === 'estimated' ? '~' : ''}
          {formatTokens(usage.usedTokens)} / {formatTokens(limit)} ({pct.toFixed(1)}%)
        </span>
        {usage.isStale && (
          <span
            className="ml-1 inline-flex items-center text-warning-fg"
            title="模型信息来自内置/fallback 数据，非最新"
            data-testid="context-stale-hint"
          >
            <AlertTriangle className="h-3 w-3" />
          </span>
        )}
      </div>
    </div>
  )
}

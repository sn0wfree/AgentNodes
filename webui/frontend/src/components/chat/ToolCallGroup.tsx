import { useEffect, useMemo, useState } from 'react'
import { ChevronRight, Wrench, Clock } from 'lucide-react'
import type { ToolCallPart } from '../../stores/chat'
import { useChatStore } from '../../stores/chat'
import { useLayoutStore } from '../../stores/layout'
import { ToolCallBlock } from './ToolCallBlock'
import { formatDuration } from '../../utils/time'
import { useUiConfig } from '../../hooks/useUiConfig'

interface ToolCallGroupProps {
  toolCalls: ToolCallPart[]
  startTimes?: Record<string, number>
  onRetry?: (toolCall: ToolCallPart) => void
}

export function ToolCallGroup({ toolCalls, startTimes, onRetry }: ToolCallGroupProps) {
  const appConfig = useUiConfig()
  const density = useLayoutStore((s) => s.density)
  const pendingPermissionId = useChatStore((s) => s.pendingPermission?.tool_call_id ?? null)
  const toolVisibility = appConfig.density.toolVisibility[density]
  const [tick, setTick] = useState(0)

  const isPendingLike = (tc: ToolCallPart) =>
    tc.status === 'pending' || (pendingPermissionId !== null && tc.id === pendingPermissionId)
  const hasFailure = toolCalls.some((tc) => tc.status === 'error')
  const hasPending = toolCalls.some(isPendingLike)
  const autoExpand =
    toolVisibility === 'detailed' ||
    (appConfig.toolCalls.expandOnFailure && hasFailure) ||
    (appConfig.toolCalls.expandOnPending && hasPending)
  const summaryLineEnabled = appConfig.toolCalls.summaryLine
  const [expanded, setExpanded] = useState(() => !summaryLineEnabled || autoExpand)

  const running = toolCalls.some((tc) => tc.status === 'running')

  useEffect(() => {
    if (autoExpand) setExpanded(true)
  }, [autoExpand])

  useEffect(() => {
    if (!running) return
    const id = setInterval(() => setTick(Date.now()), 500)
    return () => clearInterval(id)
  }, [running])

  const actionSummary = useMemo(() => {
    const counts = new Map<string, number>()
    for (const tc of toolCalls) counts.set(tc.name, (counts.get(tc.name) ?? 0) + 1)
    const entries = Array.from(counts.entries())
    const shown = entries.slice(0, 3).map(([name, n]) => (n > 1 ? `${name} ×${n}` : name))
    if (entries.length > 3) shown.push(`+${entries.length - 3}`)
    return shown.join(', ')
  }, [toolCalls])

  const computeGroupDuration = () => {
    if (toolCalls.length === 0) return null
    const now = tick || Date.now()
    const timed = toolCalls.map((tc) => ({
      startedAt: tc.startedAt ?? startTimes?.[tc.id],
      endedAt: tc.endedAt,
    }))
    if (timed.every((t) => t.startedAt !== undefined && t.endedAt !== undefined)) {
      return timed.reduce((sum, t) => sum + Math.max(0, (t.endedAt as number) - (t.startedAt as number)), 0)
    }
    if (running) {
      const starts = timed.map((t) => t.startedAt).filter((n): n is number => n !== undefined)
      if (starts.length > 0) return Math.max(0, now - Math.min(...starts))
    }
    return null
  }
  const groupDuration = computeGroupDuration()

  if (toolCalls.length === 0) return null
  if (toolCalls.length === 1) {
    return (
      <ToolCallBlock
        toolCall={toolCalls[0]}
        startTime={startTimes?.[toolCalls[0].id]}
        onRetry={onRetry}
      />
    )
  }

  if (!summaryLineEnabled) {
    return (
      <div className="density-gap flex flex-col">
        {toolCalls.map((tc) => (
          <ToolCallBlock
            key={tc.id}
            toolCall={tc}
            startTime={startTimes?.[tc.id]}
            onRetry={onRetry}
          />
        ))}
      </div>
    )
  }

  const pendingCount = toolCalls.filter(isPendingLike).length
  const runningCount = toolCalls.filter((tc) => tc.status === 'running' && !isPendingLike(tc)).length
  const done = toolCalls.filter((tc) => tc.status === 'done').length
  const error = toolCalls.filter((tc) => tc.status === 'error').length

  return (
    <div
      className="my-1 overflow-hidden rounded-lg border border-subtle bg-surface-raised/40 transition-colors duration-300"
      data-tool-visibility={toolVisibility}
      data-has-failure={hasFailure ? 'true' : undefined}
      data-has-pending={hasPending ? 'true' : undefined}
    >
      {/* Single-line collapsed summary (A-01): count + actions + status + duration */}
      <div
        role="button"
        tabIndex={0}
        aria-expanded={expanded}
        onClick={() => setExpanded(!expanded)}
        onKeyDown={(e) => {
          if (e.key === 'Enter' || e.key === ' ') {
            e.preventDefault()
            setExpanded((v) => !v)
          }
        }}
        className="group flex w-full cursor-pointer items-center gap-2 density-row px-2 text-left text-xs hover:bg-hover transition-colors"
      >
        <ChevronRight
          className={`h-3 w-3 shrink-0 text-muted transition-transform duration-200 ${
            expanded ? 'rotate-90' : ''
          }`}
        />
        <Wrench className="h-3.5 w-3.5 shrink-0 text-muted" />
        <span className="shrink-0 font-medium text-secondary">
          {toolCalls.length} tool calls
        </span>
        {toolVisibility !== 'compact' && actionSummary && (
          <span
            data-testid="tool-group-actions"
            className="truncate font-mono text-2xs text-muted"
            title={actionSummary}
          >
            · {actionSummary}
          </span>
        )}
        <span className="ml-auto flex shrink-0 items-center gap-2 text-3xs">
          {groupDuration !== null && (
            <span
              data-testid="tool-group-duration"
              className="flex items-center gap-0.5 font-mono text-muted"
            >
              <Clock className="h-2.5 w-2.5" />
              {formatDuration(groupDuration)}
            </span>
          )}
          {pendingCount > 0 && (
            <span className="text-info-fg">{pendingCount} pending</span>
          )}
          {runningCount > 0 && (
            <span className="flex items-center gap-1 text-warning-fg">
              <span className="h-1.5 w-1.5 rounded-full bg-warning animate-pulse" />
              {runningCount} running
            </span>
          )}
          {done > 0 && <span className="text-success-fg">{done} done</span>}
          {error > 0 && <span className="text-danger-fg">{error} failed</span>}
        </span>
      </div>

      {/* Expanded: list of individual tool calls */}
      {expanded && (
        <div className="density-card border-t border-subtle space-y-1">
          {toolCalls.map((tc) => (
            <ToolCallBlock
              key={tc.id}
              toolCall={tc}
              startTime={startTimes?.[tc.id]}
              onRetry={onRetry}
            />
          ))}
        </div>
      )}
    </div>
  )
}

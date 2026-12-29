import { useMemo, useState } from 'react'
import { useGoalStore } from '../../stores/goal'
import { useSessionStore } from '../../stores/session'
import { useChatStore } from '../../stores/chat'
import {
  extractEquityCurve,
  extractLatestBacktestMetrics,
  extractLatestPanelItem,
} from '../../utils/equityCurve'
import { TokenCard } from '../context/TokenCard'
import { GoalCard } from '../goal/GoalCard'
import { PanelRenderCard } from './PanelRenderCard'
import { DiffViewerDialog } from '../chat/DiffViewerDialog'
import { useUiConfig } from '../../hooks/useUiConfig'
import {
  changeSetToViewerItems,
  fileEditToViewerItem,
  summarizeDiffItems,
  type DiffViewerItem,
} from '../../utils/diff'
import type { ChangeSetPart, FileEditPart } from '../../stores/chat'
import type { GoalTabGoal } from '../goal/GoalTab'

/**
 * Merged single right panel: a scrollable column of cards —
 * token usage, goal & progress (passive tracking), and the
 * agent-driven performance card.
 */
export function RightPanel() {
  // Goal state is SSE-driven (full-snapshot goal_updated events) plus
  // loadSessionState recovery on session switch / page load — no
  // polling (docs/goal-events-panel-link.md).
  const currentGoal = useGoalStore((s) => s.currentGoal)

  // Session / messages
  const currentSessionId = useSessionStore((s) => s.currentSessionId)
  const messages = useChatStore((s) => s.messages)
  const uiConfig = useUiConfig()
  const showLineCounts = uiConfig.changeSet.card.showLineCounts
  const [viewerOpen, setViewerOpen] = useState(false)

  const sessionMessages = useMemo(() => {
    return Array.from(messages.values())
      .filter((m) => !currentSessionId || m.session_id === currentSessionId)
      .sort((a, b) => a.created_at - b.created_at)
  }, [messages, currentSessionId])

  // Latest agent-driven renderable (show_chart / show_report).
  const panelItem = useMemo(
    () => extractLatestPanelItem(sessionMessages),
    [sessionMessages],
  )

  // Full equity curve decoded from line chart parts — PanelRenderCard
  // renders it directly (recharts) when present, before the metrics
  // fallback (Tier B P7).
  const curve = useMemo(
    () => extractEquityCurve(sessionMessages),
    [sessionMessages],
  )

  // Metrics fallback for the performance card (Tier B P7): before any
  // renderable exists, the most recent run_backtest tool_call result
  // still gives total_return / sharpe / max_drawdown.
  const metrics = useMemo(
    () => extractLatestBacktestMetrics(sessionMessages),
    [sessionMessages],
  )

  // A-05 返工：右栏只展示「最新一条」变更——按消息顺序与 part 顺序取
  // 最近出现的 change_set 或 file_edit（不再无条件优先 change_set）。
  const changeItems = useMemo<DiffViewerItem[]>(() => {
    let latest:
      | { kind: 'change_set'; part: ChangeSetPart }
      | { kind: 'file_edit'; part: FileEditPart }
      | null = null
    for (const message of sessionMessages) {
      for (const part of message.parts) {
        if (part.type === 'change_set') latest = { kind: 'change_set', part }
        else if (part.type === 'file_edit') latest = { kind: 'file_edit', part }
      }
    }
    if (!latest) return []
    if (latest.kind === 'change_set') {
      return changeSetToViewerItems(latest.part.files ?? [])
    }
    return [fileEditToViewerItem(latest.part)]
  }, [sessionMessages])
  const changeTotals = useMemo(() => summarizeDiffItems(changeItems), [changeItems])

  // Map GoalStore goal to the display model used by GoalTab
  const goalTabGoal: GoalTabGoal | null = currentGoal ? {
    id: currentGoal.goal_id,
    title: currentGoal.objective,
    description: '',
    status: currentGoal.status === 'complete' ? 'completed' as const
      : currentGoal.status === 'cancelled' ? 'failed' as const
      : 'active' as const,
    criteria: currentGoal.criteria.map((c) => ({
      id: c.criterion_id,
      description: c.text,
      status: c.status === 'covered' ? 'completed' as const
        : c.status === 'pending' ? 'pending' as const
        : 'in_progress' as const,
      evidence_count: c.evidence_count ?? 0,
    })),
    timeline: [],
  } : null

  return (
    <div className="flex h-full w-full flex-col gap-3 overflow-y-auto bg-background p-3">
      <TokenCard />
      {/* A-05：变更入口 — 最新变更集/文件编辑的只读 diff 入口（无变更时不渲染）。 */}
      {changeItems.length > 0 && (
        <section
          className="rounded-xl border border-subtle bg-surface p-3 text-xs"
          data-testid="right-changes-card"
          aria-label="最新变更"
        >
          <div className="flex items-center justify-between gap-2">
            <span className="font-medium text-secondary">最新变更</span>
            <span className="flex items-center gap-2 text-[10px] text-muted">
              {showLineCounts && (
                <span
                  className="flex items-center gap-1 font-mono"
                  data-testid="right-changes-counts"
                >
                  <span className="text-success-fg">+{changeTotals.added}</span>
                  <span className="text-danger-fg">-{changeTotals.removed}</span>
                  {changeTotals.approximate && (
                    <span className="font-sans text-warning-fg" data-testid="right-changes-approx">
                      近似值
                    </span>
                  )}
                </span>
              )}
              <span>{changeItems.length} 个文件</span>
            </span>
          </div>
          <div className="mt-1.5 flex items-center justify-between gap-2">
            <span
              className="min-w-0 flex-1 truncate font-mono text-[11px] text-muted"
              title={changeItems.map((item) => item.path).join(', ')}
            >
              {changeItems
                .slice(0, 2)
                .map((item) => `${item.op ? item.op + ' ' : ''}${item.path}`)
                .join(' · ')}
              {changeItems.length > 2 ? ' 等' : ''}
            </span>
            <button
              type="button"
              onClick={() => setViewerOpen(true)}
              className="shrink-0 rounded border border-subtle px-2 py-1 text-[11px] text-secondary hover:bg-hover"
              title="只读查看 diff"
              data-testid="right-open-diff"
            >
              查看 diff
            </button>
          </div>
        </section>
      )}
      <DiffViewerDialog
        open={viewerOpen}
        onClose={() => setViewerOpen(false)}
        items={changeItems}
        title="变更 diff（只读）"
        note="只读预览；行内评论回传不在界面 A 范围内"
        showLineCounts={showLineCounts}
      />
      {/* 目标 & 进度 — 被动跟踪本 session goal 执行情况（仅 GoalTab）。
          P6 空态诚实：无活跃 goal 时不渲染卡片（业界调研
          ux-side-panel-industry-survey-20261123 §3-P5/P6）。 */}
      {goalTabGoal && <GoalCard goal={goalTabGoal} />}
      {/* 表现曲线 — 由 chat agent 决定显示什么 (show_chart / show_report)；
          PanelRenderCard 自身在无数据时返回 null */}
      <PanelRenderCard item={panelItem} metrics={metrics} curve={curve} />
    </div>
  )
}

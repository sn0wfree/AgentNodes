/**
 * Shared status → label / badge-class mapping.
 *
 * The 中文 labels and pill colors for agent / DAG / goal / tool status
 * were previously duplicated in 5 components (DAGNode, DAGNodeDetail,
 * AgentItem, GoalTab, ToolCallBlock). This is the single source of
 * truth; components that need icons keep their own icon mapping.
 */

export const STATUS_LABELS: Record<string, string> = {
  pending: '等待中',
  running: '运行中',
  completed: '已完成',
  failed: '失败',
  skipped: '已跳过',
  aborted: '已中止',
  done: '已完成',
  error: '失败',
  active: '进行中',
  success: '成功',
}

/** Human-readable label for a status key (falls back to the raw key). */
export function statusLabel(status: string): string {
  return STATUS_LABELS[status] ?? status
}

const BADGE_CLASSES: Record<string, string> = {
  pending: 'bg-slate-500/20 text-slate-400',
  running: 'bg-info-surface text-info-fg',
  completed: 'bg-success-surface text-success-fg',
  done: 'bg-success-surface text-success-fg',
  success: 'bg-success-surface text-success-fg',
  failed: 'bg-danger-surface text-danger-fg',
  error: 'bg-danger-surface text-danger-fg',
  skipped: 'bg-slate-600/20 text-slate-500',
  aborted: 'bg-warning-fill text-warning-fg',
  active: 'bg-success-surface text-success-fg',
}

/** Tailwind pill classes for a status key. */
export function statusBadgeClass(status: string): string {
  return BADGE_CLASSES[status] ?? 'bg-slate-500/20 text-slate-400'
}

/**
 * A-03 会话任务状态：四态一一对应既有 SSE / 会话状态，不新增语义状态。
 * - running          ← streaming / queued / active attempt
 * - needs_input      ← pendingPermission（permission_request，等待工具审批）
 * - waiting_for_you  ← askedUserSessions（agent_done.asked_user）/ queuePaused
 * - completed        ← agent_done（非 asked_user）
 */
export type SessionStatus = 'running' | 'waiting_for_you' | 'needs_input' | 'completed'

export const SESSION_STATUS_META: Record<SessionStatus, { label: string; dotClass: string }> = {
  running: { label: '运行中', dotClass: 'bg-info-fg' },
  waiting_for_you: { label: '等待你', dotClass: 'bg-warning-fg' },
  needs_input: { label: '需输入', dotClass: 'bg-danger-fg' },
  completed: { label: '已完成', dotClass: 'bg-success-fg' },
}

export interface SessionStatusSources {
  /** 由既有 SSE 事件写入的 per-session 状态（唯一派生源）。 */
  statuses?: ReadonlyMap<string, SessionStatus>
  pendingPermission?: { session_id?: string | null } | null
  askedUserSessions?: ReadonlyMap<string, boolean>
  queueLengths?: ReadonlyMap<string, number>
  queuePaused?: ReadonlyMap<string, boolean>
  streamingMessageId?: string | null
  currentSessionId?: string | null
}

/**
 * 仅从既有 store/SSE 状态派生会话状态；未知时返回 null（不显示状态点，不猜）。
 */
export function resolveSessionStatus(
  sessionId: string,
  sources: SessionStatusSources,
): SessionStatus | null {
  if (sources.pendingPermission?.session_id === sessionId) return 'needs_input'
  const mapped = sources.statuses?.get(sessionId)
  if (mapped) return mapped
  if (sources.askedUserSessions?.get(sessionId)) return 'waiting_for_you'
  if (sources.queuePaused?.get(sessionId)) return 'waiting_for_you'
  if (
    (sources.currentSessionId === sessionId && sources.streamingMessageId != null) ||
    (sources.queueLengths?.get(sessionId) ?? 0) > 0
  ) {
    return 'running'
  }
  return null
}

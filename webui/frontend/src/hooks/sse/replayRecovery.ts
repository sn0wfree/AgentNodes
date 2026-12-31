import { api, type PermissionHistoryItem } from '../../api/client'
import { useChatStore } from '../../stores/chat'
import { useStudyStore } from '../../stores/study'
import { CHANGESET_REVIEW_PREFIX, type PermissionRequest } from './permissionHandlers'
import { agentApprovalRequested } from './studyHandlers'
import type { SSEContext } from './types'

/**
 * Replay/reload recovery after the backend's `replay.done` sentinel.
 *
 * Historical permission_request / agent_approval_requested events are
 * suppressed during replay, so a page refresh must ask the server once for
 * whatever is *still* pending right now. Results are applied idempotently:
 * - empty / unavailable responses do nothing;
 * - an already-open live request is not overwritten by a stale recovery;
 * - repeated replays / reconnects reuse the same single slots, never stacking.
 */

function pendingPermissionFromHistory(
  item: PermissionHistoryItem | null | undefined,
  sessionId: string,
): PermissionRequest | null {
  if (!item || typeof item !== 'object') return null
  const toolCallId = typeof item.tool_call_id === 'string' ? item.tool_call_id : ''
  const toolName = typeof item.tool_name === 'string' ? item.tool_name : ''
  if (!toolCallId || !toolName) return null
  if (toolCallId.startsWith(CHANGESET_REVIEW_PREFIX)) return null
  if (item.status !== undefined && item.status !== 'pending') return null
  const args =
    item.args && typeof item.args === 'object' && !Array.isArray(item.args)
      ? item.args
      : {}
  return {
    tool_call_id: toolCallId,
    tool_name: toolName,
    args,
    pattern: typeof item.pattern === 'string' ? item.pattern : '',
    target: typeof item.target === 'string' ? item.target : '',
    session_id: sessionId,
  }
}

export async function recoverPendingPermission(
  sessionId: string,
  isActive: () => boolean,
): Promise<void> {
  try {
    const res = await api.permission.pending(sessionId)
    if (!isActive()) return
    const items = Array.isArray(res?.items) ? res.items : []
    let request: PermissionRequest | null = null
    for (const item of items) {
      request = pendingPermissionFromHistory(item, sessionId)
      if (request) break
    }
    if (!request) return
    const chat = useChatStore.getState()
    const existing = chat.pendingPermission
    if (existing) {
      if (existing.tool_call_id === request.tool_call_id) return
      // 同会话已有更新的实时请求（或旧式无 session_id 的本地请求）：不覆盖。
      if (!existing.session_id || existing.session_id === sessionId) return
    }
    useChatStore.setState({ pendingPermission: request })
    chat.setSessionStatus(sessionId, 'needs_input')
  } catch {
    // 接口不可用 / 返回异常：保持现状，不弹任何东西。
  }
}

export async function recoverPendingAgentApproval(
  sessionId: string,
  isActive: () => boolean,
): Promise<void> {
  try {
    const res = await api.agentApproval.pending(sessionId)
    if (!isActive()) return
    const approval = res?.approval
    if (!approval || typeof approval !== 'object') return
    const rawStudyId =
      typeof approval.study_id === 'string' && approval.study_id
        ? approval.study_id
        : typeof res.session_id === 'string' && res.session_id
          ? res.session_id
          : sessionId
    if (!rawStudyId) return
    const role = typeof approval.role === 'string' ? approval.role : null
    const iteration =
      typeof approval.iteration === 'number' && Number.isFinite(approval.iteration)
        ? approval.iteration
        : 0
    // Already restored / open: same keyed slot, never stack dialogs.
    const exists = Object.values(useStudyStore.getState().agentApprovals).some(
      (a) => a.study_id === rawStudyId && (a.role ?? null) === role && a.iteration === iteration,
    )
    if (exists) return
    agentApprovalRequested(
      { ...approval, study_id: rawStudyId },
      { isReplay: () => false } as SSEContext,
    )
  } catch {
    // 接口不可用 / 返回异常：保持现状，不弹任何东西。
  }
}

export async function recoverPendingApprovals(
  sessionId: string,
  isActive: () => boolean,
): Promise<void> {
  if (!sessionId) return
  await Promise.allSettled([
    recoverPendingPermission(sessionId, isActive),
    recoverPendingAgentApproval(sessionId, isActive),
  ])
}

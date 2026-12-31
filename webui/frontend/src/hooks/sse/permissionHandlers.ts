import type { SSEHandler } from './types'

/**
 * Tier 1 A1: payload for a backend `permission_request` SSE event.
 *
 * The fields mirror `core.permission.schema.PermissionDecision`:
 * - `tool_call_id`   — opaque key used by the gateway to pair
 *                       request/response and to scope audit history.
 * - `tool_name`      — the BaseTool being gated.
 * - `args`           — the kwargs the agent would invoke with
 *                       (after internal markers are filtered).
 * - `pattern`        — the rule pattern the evaluator matched (for
 *                       display in the dialog).
 * - `target`         — the path / command target the pattern was
 *                       applied to (for the always-persist breadcrumb).
 */
export interface PermissionRequest {
  tool_call_id: string
  tool_name: string
  args: Record<string, unknown>
  pattern: string
  target: string
  /** A-03：请求所属会话（用于侧栏「需输入」状态点与单槽归属判断）。 */
  session_id?: string | null
}

/**
 * Payload for the `permission_result` event — emitted by the gateway
 * after the user (or default) makes a decision, so the front-end can
 * close the dialog optimistically. The persistent rule is appended
 * server-side if permanent=true.
 */
export interface PermissionResult {
  tool_call_id: string
  action: 'allow' | 'deny'
  permanent: boolean
  reason?: string
}

/**
 * G7 change-set review requests reuse the permission gateway under the key
 * `changeset:<set_id>` (see `kernel/agent/changeset/gate.py`), but they are
 * per-file reviews rendered by `ChangeSetBlock` — not tool-call permissions.
 * The generic dialog must not pick them up: its single "allow once" carries no
 * per-file decisions, and the backend treats that as "nothing approved"
 * (fail-closed), so opening it would only offer a button that rejects the batch.
 */
export const CHANGESET_REVIEW_PREFIX = 'changeset:'

function isChangeSetReview(toolCallId: string): boolean {
  return toolCallId.startsWith(CHANGESET_REVIEW_PREFIX)
}

export const permissionRequest: SSEHandler = (data, ctx) => {
  // 回放期（replay.done 哨兵到达前）的历史请求不弹全屏审批框，也不改会话状态。
  if (ctx.isReplay?.()) return
  const payload = data as unknown as Partial<PermissionRequest>
  if (!payload || !payload.tool_call_id || !payload.tool_name) return
  if (isChangeSetReview(payload.tool_call_id)) return
  const request: PermissionRequest = {
    tool_call_id: payload.tool_call_id,
    tool_name: payload.tool_name,
    args: payload.args ?? {},
    pattern: payload.pattern ?? '',
    target: payload.target ?? '',
  }
  if (ctx.sessionId) {
    request.session_id = ctx.sessionId
    ctx.setSessionStatus?.(ctx.sessionId, 'needs_input')
  }
  ctx.setPendingPermission(request)
}

export const permissionResult: SSEHandler = (data, ctx) => {
  const payload = data as unknown as Partial<PermissionResult>
  if (!payload || !payload.tool_call_id) return
  if (isChangeSetReview(payload.tool_call_id)) return
  ctx.clearPendingPermission(payload.tool_call_id)
  // 回放期的历史结果只做清理，不能把会话状态写回 running。
  if (!ctx.isReplay?.() && ctx.sessionId) ctx.setSessionStatus?.(ctx.sessionId, 'running')
}
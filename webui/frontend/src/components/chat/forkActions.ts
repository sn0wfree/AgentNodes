/**
 * 分叉 / 回合导航动作（2026-11-28 分叉实施 B2）。
 *
 * 语义见 GLOSSARY「分叉 / 回合导航」：
 * - fork = 复制事件前缀到新会话（后端 POST /chat/session/{id}/fork）；
 * - 重试本回合 / 编辑并分叉由前端在新会话上继续编排（auto_send 不在
 *   API 面——保持 fork 端点纯净）；
 * - 草稿预填复用 Composer 的 `sr-draft-{sessionId}` localStorage 约定。
 */
import { api } from '../../api/client'
import { useSessionStore } from '../../stores/session'

export interface ForkResult {
  new_session_id: string
  title: string
  at_seq: number
  copied_events: number
  forked_from: string
  message_count: number
}

const DRAFT_PREFIX = 'sr-draft-'

/** 在消息边界处分叉会话。boundary: "before"（不含该消息）| "after"（含整个回合）。 */
export async function forkAt(
  sessionId: string,
  atMessageId: string,
  boundary: 'before' | 'after',
): Promise<ForkResult> {
  return api.post<ForkResult>(`/chat/session/${sessionId}/fork`, {
    at_message_id: atMessageId,
    boundary,
  })
}

/** 把草稿预填到目标会话（Composer 打开时恢复）。
 *
 * 返回是否成功写入——**保存失败必须让调用方看见**，否则用户会以为草稿已
 * 预填、实际新会话是空的（2026-11-29 A0 取证 F4）。
 */
export function prefillDraft(sessionId: string, text: string): boolean {
  try {
    localStorage.setItem(`${DRAFT_PREFIX}${sessionId}`, text)
    return true
  } catch {
    // localStorage 不可用（隐私模式等）——放弃预填，不影响分叉本身
    return false
  }
}

/** 打开分叉产生的新会话（新标签）。 */
export async function openForkedSession(newSessionId: string): Promise<void> {
  await useSessionStore.getState().openSession(newSessionId)
}

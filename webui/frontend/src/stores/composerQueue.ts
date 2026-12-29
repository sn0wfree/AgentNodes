import { create } from 'zustand'
import { uuid } from '../utils/uuid'

/**
 * A-04：生成中继续输入的本地排队消息（per-session FIFO）。
 *
 * 为什么放前端：
 * - 后端 /chat/send_async 只有会话级 FIFO mailbox，没有队列项编辑/删除端点；
 * - 本地队列在当前轮生成期间收集消息，可见/可编辑/可删除；当前轮结束后
 *   按 FIFO 逐条调用既有 /chat/send_async（不打断当前轮、不重复发送）。
 * - 队列按 sessionId 隔离，切会话不丢；组件卸载/重建仍保留在 store。
 */
export interface QueuedMessage {
  id: string
  sessionId: string
  content: string
  images: string[]
  createdAt: number
  /** 发送失败时的错误文本；非空时自动派发暂停，等待用户编辑/重试/删除。 */
  error?: string
}

interface ComposerQueueState {
  queues: Map<string, QueuedMessage[]>
  enqueue: (input: { sessionId: string; content: string; images?: string[] }) => QueuedMessage
  updateContent: (sessionId: string, id: string, content: string) => void
  setError: (sessionId: string, id: string, error: string | null) => void
  remove: (sessionId: string, id: string) => void
  /** 原子取出队首（发送前调用；失败时用 requeueFront 放回队首保证顺序）。 */
  shift: (sessionId: string) => QueuedMessage | undefined
  requeueFront: (message: QueuedMessage) => void
  clear: (sessionId: string) => void
}

function replaceQueue(
  state: ComposerQueueState,
  sessionId: string,
  list: QueuedMessage[],
): Map<string, QueuedMessage[]> {
  const next = new Map(state.queues)
  if (list.length) next.set(sessionId, list)
  else next.delete(sessionId)
  return next
}

export const useComposerQueue = create<ComposerQueueState>((set, get) => ({
  queues: new Map(),
  enqueue: (input) => {
    const message: QueuedMessage = {
      id: `q_${uuid()}`,
      sessionId: input.sessionId,
      content: input.content,
      images: [...(input.images ?? [])],
      createdAt: Date.now(),
    }
    set((state) => {
      const list = state.queues.get(input.sessionId) ?? []
      return { queues: replaceQueue(state, input.sessionId, [...list, message]) }
    })
    return message
  },
  updateContent: (sessionId, id, content) =>
    set((state) => {
      const list = state.queues.get(sessionId)
      if (!list) return {}
      const next = list.map((item) =>
        item.id === id ? { ...item, content, error: undefined } : item,
      )
      return { queues: replaceQueue(state, sessionId, next) }
    }),
  setError: (sessionId, id, error) =>
    set((state) => {
      const list = state.queues.get(sessionId)
      if (!list) return {}
      const next = list.map((item) =>
        item.id === id ? { ...item, error: error ?? undefined } : item,
      )
      return { queues: replaceQueue(state, sessionId, next) }
    }),
  remove: (sessionId, id) =>
    set((state) => {
      const list = state.queues.get(sessionId)
      if (!list) return {}
      return {
        queues: replaceQueue(
          state,
          sessionId,
          list.filter((item) => item.id !== id),
        ),
      }
    }),
  shift: (sessionId) => {
    const list = get().queues.get(sessionId)
    if (!list || list.length === 0) return undefined
    const [head, ...rest] = list
    set((state) => ({ queues: replaceQueue(state, sessionId, rest) }))
    return head
  },
  requeueFront: (message) =>
    set((state) => {
      const list = state.queues.get(message.sessionId) ?? []
      const without = list.filter((item) => item.id !== message.id)
      return {
        queues: replaceQueue(state, message.sessionId, [message, ...without]),
      }
    }),
  clear: (sessionId) =>
    set((state) => ({ queues: replaceQueue(state, sessionId, []) })),
}))

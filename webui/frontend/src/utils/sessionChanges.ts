import type { Message } from '../stores/chat'
import {
  changeSetFileToViewerItem,
  fileEditToViewerItem,
  summarizeDiffItems,
  type DiffViewerItem,
} from './diff'

export type SessionMessagesInput = ReadonlyMap<string, Message> | Iterable<Message>

function messageListOf(messages: SessionMessagesInput): Message[] {
  if (Array.isArray(messages)) return messages
  if (typeof (messages as ReadonlyMap<string, Message>).values === 'function') {
    return Array.from((messages as ReadonlyMap<string, Message>).values())
  }
  return Array.from(messages as Iterable<Message>)
}

/**
 * 仅从当前会话的消息 parts 收集只读变更：change_set 与 file_edit。
 * 按 created_at（同时间按输入顺序）遍历，按路径去重并保留最新一条。
 */
export function collectSessionChangeItems(
  messages: SessionMessagesInput,
  sessionId: string | null | undefined,
): DiffViewerItem[] {
  const ordered = messageListOf(messages)
    .map((message, index) => ({ message, index }))
    .filter(({ message }) => !sessionId || message.session_id === sessionId)
    .sort((a, b) => a.message.created_at - b.message.created_at || a.index - b.index)

  const byPath = new Map<string, DiffViewerItem>()
  for (const { message } of ordered) {
    for (const part of message.parts ?? []) {
      if (part.type === 'change_set') {
        for (const file of part.files ?? []) {
          const item = changeSetFileToViewerItem(file)
          byPath.set(item.path, item)
        }
      } else if (part.type === 'file_edit') {
        const item = fileEditToViewerItem(part)
        byPath.set(item.path, item)
      }
    }
  }
  return Array.from(byPath.values())
}

export function summarizeSessionChanges(items: DiffViewerItem[]): {
  fileCount: number
  added: number
  removed: number
  approximate: boolean
} {
  const totals = summarizeDiffItems(items)
  return { fileCount: items.length, ...totals }
}

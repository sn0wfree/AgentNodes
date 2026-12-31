import { useMemo, useState } from 'react'
import { FileEdit } from 'lucide-react'
import { useUiConfig } from '../../../../hooks/useUiConfig'
import { useChatStore } from '../../../../stores/chat'
import { summarizeDiffItems } from '../../../../utils/diff'
import { collectSessionChangeItems } from '../../../../utils/sessionChanges'
import { DiffViewer } from '../../../chat/DiffViewer'

/** 只读「变更」页签：仅展示当前会话消息 part 中的 change_set / file_edit diff，不改审阅状态。 */
export function ChangesTab({ sessionId }: { sessionId?: string }) {
  const messages = useChatStore((s) => s.messages)
  const uiConfig = useUiConfig()
  const showLineCounts = uiConfig.changeSet.card.showLineCounts
  const activeSessionId = sessionId?.trim() ?? ''
  const items = useMemo(
    () => (activeSessionId ? collectSessionChangeItems(messages, activeSessionId) : []),
    [messages, activeSessionId],
  )
  const totals = useMemo(() => summarizeDiffItems(items), [items])
  const [selectedPath, setSelectedPath] = useState<string | null>(null)
  const selected = items.find((item) => item.path === selectedPath) ?? items[0] ?? null

  if (items.length === 0) {
    return (
      <div
        className="flex h-full flex-col items-center justify-center gap-2 text-center"
        data-testid="changes-empty"
      >
        <FileEdit className="h-8 w-8 text-muted" />
        <p className="text-sm text-secondary">本会话暂无变更</p>
      </div>
    )
  }

  return (
    <div className="flex h-full min-h-0 flex-col gap-2" data-testid="changes-tab">
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
        <span className="font-medium text-secondary">变更文件</span>
        <span className="flex items-center gap-2 text-[10px] text-muted">
          {showLineCounts && (
            <span className="flex items-center gap-1 font-mono" data-testid="changes-total-counts">
              <span className="text-success-fg">+{totals.added}</span>
              <span className="text-danger-fg">-{totals.removed}</span>
              {totals.approximate && (
                <span className="font-sans text-warning-fg" data-testid="changes-total-approx">
                  近似值
                </span>
              )}
            </span>
          )}
          <span>{items.length} 个文件</span>
        </span>
      </div>
      <div className="flex flex-col gap-1" data-testid="changes-file-list">
        {items.map((item) => {
          const active = selected?.path === item.path
          return (
            <button
              key={item.path}
              type="button"
              onClick={() => setSelectedPath(item.path)}
              aria-pressed={active}
              data-testid={`changes-file-${item.path}`}
              className={`flex w-full items-center gap-2 rounded-md border px-2 py-1.5 text-left text-xs transition-colors ${
                active
                  ? 'border-primary-500 bg-surface text-foreground'
                  : 'border-subtle text-secondary hover:bg-hover'
              }`}
            >
              <span className="min-w-0 flex-1 truncate font-mono text-secondary" title={item.path}>
                {item.path}
              </span>
              <span className="flex shrink-0 items-center gap-1.5 text-[10px] text-muted">
                {item.op && <span>{item.op}</span>}
                {item.status && <span>{item.status}</span>}
                {showLineCounts && (
                  <span
                    className="flex items-center gap-1 font-mono"
                    data-testid={`changes-file-counts-${item.path}`}
                  >
                    <span className="text-success-fg">+{item.added ?? 0}</span>
                    <span className="text-danger-fg">-{item.removed ?? 0}</span>
                    {item.approximate && (
                      <span
                        className="font-sans text-warning-fg"
                        data-testid={`changes-file-approx-${item.path}`}
                      >
                        近似值
                      </span>
                    )}
                  </span>
                )}
              </span>
            </button>
          )
        })}
      </div>
      {selected && (
        <div className="min-h-0 flex-1 overflow-auto" data-testid="changes-diff">
          <DiffViewer items={[selected]} showLineCounts={showLineCounts} />
        </div>
      )}
      <p className="text-[10px] text-muted">只读视图，不改变审阅状态</p>
    </div>
  )
}


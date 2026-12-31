import { useEffect, useMemo } from 'react'
import { X } from 'lucide-react'
import { summarizeDiffItems, type DiffViewerItem } from '../../utils/diff'
import { DiffViewer } from './DiffViewer'

interface DiffViewerDialogProps {
  open: boolean
  onClose: () => void
  items: DiffViewerItem[]
  title?: string
  note?: string
  /** 与 changeSet.card.showLineCounts 对齐；默认显示。 */
  showLineCounts?: boolean
}

/**
 * A-05：变更卡的最小只读 diff 入口。
 * 只读浏览（不提供编辑/行内评论/审阅裁决按钮）；审阅闸仍由消息流中的
 * ChangeSetBlock 卡片负责。正文复用 DiffViewer。
 */
export function DiffViewerDialog({
  open,
  onClose,
  items,
  title,
  note,
  showLineCounts = true,
}: DiffViewerDialogProps) {
  useEffect(() => {
    if (!open) return
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [open, onClose])

  const totals = useMemo(() => summarizeDiffItems(items), [items])
  if (!open) return null

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-[var(--scrim)] p-4 backdrop-blur-sm"
      onClick={onClose}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-label={title ?? '只读 diff'}
        data-testid="diff-viewer-dialog"
        className="flex max-h-[82vh] w-full max-w-4xl flex-col overflow-hidden rounded-xl border border-subtle !bg-surface-overlay shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        <header className="flex items-start justify-between gap-3 border-b border-subtle px-4 py-2.5">
          <div className="min-w-0">
            <h2 className="truncate text-sm font-medium text-foreground">{title ?? '只读 diff'}</h2>
            {note && <p className="mt-0.5 text-[11px] text-muted">{note}</p>}
            {showLineCounts && (
              <p className="mt-1 text-[11px] text-muted" data-testid="diff-total-counts">
                {items.length} 个文件 · <span className="text-success-fg">+{totals.added}</span>{' '}
                <span className="text-danger-fg">-{totals.removed}</span>
                {totals.approximate && (
                  <span className="ml-1 text-warning-fg" data-testid="diff-total-approx">
                    （超大文件为近似值）
                  </span>
                )}
              </p>
            )}
          </div>
          <button
            type="button"
            onClick={onClose}
            title="关闭只读 diff"
            aria-label="关闭只读 diff"
            className="rounded p-1 text-muted hover:bg-hover hover:text-foreground"
          >
            <X className="h-4 w-4" />
          </button>
        </header>
        <div className="flex-1 overflow-auto p-3">
          <DiffViewer items={items} showLineCounts={showLineCounts} />
        </div>
      </div>
    </div>
  )
}

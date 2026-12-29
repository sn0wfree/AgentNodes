import { useEffect, useMemo } from 'react'
import { X } from 'lucide-react'
import {
  MAX_DIFF_RENDER_LINES,
  computeDiff,
  parseUnifiedDiff,
  summarizeDiffItems,
  type DiffViewerItem,
} from '../../utils/diff'

interface DiffViewerDialogProps {
  open: boolean
  onClose: () => void
  items: DiffViewerItem[]
  title?: string
  note?: string
  /** 与 changeSet.card.showLineCounts 对齐；默认显示。 */
  showLineCounts?: boolean
}

interface RenderLine {
  type: 'add' | 'remove' | 'context' | 'meta'
  content: string
  lineNum?: number
}

const LINE_STYLES: Record<RenderLine['type'], string> = {
  add: 'bg-success-surface text-success-fg',
  remove: 'bg-danger-surface text-danger-fg',
  context: 'text-secondary',
  meta: 'text-muted',
}

function buildLines(item: DiffViewerItem): RenderLine[] {
  if (item.diffText != null) {
    return parseUnifiedDiff(item.diffText).lines.map((line) => ({
      type: line.type,
      content: line.content,
    }))
  }
  if (item.oldContent != null || item.newContent != null) {
    return computeDiff(item.oldContent ?? '', item.newContent ?? '').map((line) => ({
      type: line.type,
      content: line.content,
      lineNum: line.lineNum,
    }))
  }
  return []
}

function DiffItemView({ item, showLineCounts }: { item: DiffViewerItem; showLineCounts: boolean }) {
  const lines = useMemo(() => buildLines(item), [item])
  const truncated = lines.length > MAX_DIFF_RENDER_LINES
  const visible = truncated ? lines.slice(0, MAX_DIFF_RENDER_LINES) : lines
  const stats = useMemo(
    () => summarizeDiffItems([item]),
    [item],
  )
  return (
    <section
      className="mb-3 overflow-hidden rounded-lg border border-subtle last:mb-0"
      data-testid="diff-viewer-file"
    >
      <header className="flex flex-wrap items-center gap-2 border-b border-subtle bg-surface px-3 py-1.5 text-xs">
        <span className="min-w-0 flex-1 truncate font-mono text-secondary" title={item.path}>
          {item.path}
        </span>
        {item.op && <span className="text-[10px] text-muted">{item.op}</span>}
        {item.status && <span className="text-[10px] text-muted">{item.status}</span>}
        {showLineCounts && (
          <span className="flex items-center gap-1.5 text-[10px]">
            <span className="text-success-fg">+{stats.added}</span>
            <span className="text-danger-fg">-{stats.removed}</span>
          </span>
        )}
      </header>
      {item.approximate && (
        <p
          className="border-b border-subtle bg-warning-fill px-3 py-1.5 text-[11px] text-warning-fg"
          data-testid="diff-approx-notice"
        >
          超大文件：增删行数为近似值（LCS 兜底，算法未改）
        </p>
      )}
      {item.error && (
        <p className="border-b border-subtle px-3 py-1.5 text-[11px] text-danger-fg">{item.error}</p>
      )}
      {visible.length === 0 ? (
        <p className="px-3 py-2 text-[11px] text-muted">（无差异内容）</p>
      ) : (
        <div className="overflow-x-auto">
          <pre className="min-w-max font-mono text-[11px] leading-5">
            {visible.map((line, i) => (
              <div
                key={i}
                data-testid="diff-viewer-line"
                data-line-type={line.type}
                className={`px-3 ${LINE_STYLES[line.type]}`}
              >
                {line.lineNum != null && (
                  <span className="mr-2 inline-block w-8 select-none text-right text-muted">
                    {line.lineNum}
                  </span>
                )}
                <span className="select-none">
                  {line.type === 'add' ? '+' : line.type === 'remove' ? '-' : line.type === 'meta' ? '' : ' '}
                </span>
                {line.type === 'meta' ? line.content : ` ${line.content}`}
              </div>
            ))}
          </pre>
        </div>
      )}
      {truncated && (
        <p
          className="border-t border-subtle bg-surface-raised px-3 py-1.5 text-[11px] text-muted"
          data-testid="diff-truncated-notice"
        >
          diff 较大，仅渲染前 {MAX_DIFF_RENDER_LINES} 行（共 {lines.length} 行）；统计按全文计算。
        </p>
      )}
    </section>
  )
}

/**
 * A-05：变更卡的最小只读 diff 入口。
 * 只读浏览（不提供编辑/行内评论/审阅裁决按钮）；审阅闸仍由消息流中的
 * ChangeSetBlock 卡片负责。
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
          {items.length === 0 ? (
            <p className="text-xs text-muted">没有可显示的变更</p>
          ) : (
            items.map((item, i) => (
              <DiffItemView
                key={`${item.path}-${i}`}
                item={item}
                showLineCounts={showLineCounts}
              />
            ))
          )}
        </div>
      </div>
    </div>
  )
}

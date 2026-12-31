import { useMemo } from 'react'
import {
  MAX_DIFF_RENDER_LINES,
  computeDiff,
  parseUnifiedDiff,
  summarizeDiffItems,
  type DiffViewerItem,
} from '../../utils/diff'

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
  const stats = useMemo(() => summarizeDiffItems([item]), [item])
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

/** 只读 diff 主体：供 DiffViewerDialog 与右栏「变更」页签共用。 */
export function DiffViewer({
  items,
  showLineCounts = true,
}: {
  items: DiffViewerItem[]
  showLineCounts?: boolean
}) {
  if (items.length === 0) {
    return <p className="text-xs text-muted">没有可显示的变更</p>
  }
  return (
    <>
      {items.map((item, i) => (
        <DiffItemView key={`${item.path}-${i}`} item={item} showLineCounts={showLineCounts} />
      ))}
    </>
  )
}

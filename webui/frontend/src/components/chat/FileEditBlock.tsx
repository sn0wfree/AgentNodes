import { useMemo, useState } from 'react'
import { FileEdit, ChevronDown, ChevronRight, Copy, Check } from 'lucide-react'
import type { FileEditPart } from '../../stores/chat'
import { useCopyToClipboard } from '../../hooks/useCopyToClipboard'
import { useUiConfig } from '../../hooks/useUiConfig'
import { DiffViewerDialog } from './DiffViewerDialog'
import {
  MAX_DIFF_RENDER_LINES,
  computeDiffWithMeta,
  fileEditToViewerItem,
} from '../../utils/diff'

interface FileEditBlockProps {
  fileEdit: FileEditPart
}

const LINE_STYLES = {
  add: 'bg-success-surface text-success-fg border-l-2 border-success-fg',
  remove: 'bg-danger-surface text-danger-fg border-l-2 border-danger-fg',
  context: 'text-muted',
}

export function FileEditBlock({ fileEdit }: FileEditBlockProps) {
  const [expanded, setExpanded] = useState(true)
  const [viewerOpen, setViewerOpen] = useState(false)
  const [copied, copy] = useCopyToClipboard()
  const uiConfig = useUiConfig()
  const showLineCounts = uiConfig.changeSet.card.showLineCounts

  const { lines: diffLines, approximate } = useMemo(
    () => computeDiffWithMeta(fileEdit.old_content ?? '', fileEdit.new_content ?? ''),
    [fileEdit.old_content, fileEdit.new_content],
  )
  const added = useMemo(
    () => diffLines.filter((l) => l.type === 'add').length,
    [diffLines],
  )
  const removed = useMemo(
    () => diffLines.filter((l) => l.type === 'remove').length,
    [diffLines],
  )
  const truncated = diffLines.length > MAX_DIFF_RENDER_LINES
  const visibleLines = truncated ? diffLines.slice(0, MAX_DIFF_RENDER_LINES) : diffLines
  const viewerItems = useMemo(
    () => [fileEditToViewerItem(fileEdit)],
    [fileEdit],
  )

  const allContent = useMemo(
    () =>
      diffLines
        .map((l) => {
          if (l.type === 'add') return `+ ${l.content}`
          if (l.type === 'remove') return `- ${l.content}`
          return `  ${l.content}`
        })
        .join('\n'),
    [diffLines],
  )

  const handleCopy = () => {
    copy(allContent)
  }

  return (
    <>
      <div className="my-2 rounded-lg border border-subtle overflow-hidden">
        {/* Header */}
        <div className="flex w-full items-center gap-2 bg-surface px-3 py-2 text-left text-xs">
          <button
            type="button"
            onClick={() => setExpanded(!expanded)}
            className="flex min-w-0 flex-1 items-center gap-2 text-left transition-colors hover:text-secondary"
            aria-label={expanded ? '收起文件变更' : '展开文件变更'}
          >
            {expanded ? (
              <ChevronDown className="h-3 w-3 shrink-0 text-muted" />
            ) : (
              <ChevronRight className="h-3 w-3 shrink-0 text-muted" />
            )}
            <FileEdit className="h-3.5 w-3.5 shrink-0 text-primary-400" />
            <span className="truncate font-mono text-secondary">{fileEdit.file_path}</span>
          </button>
          <span className="ml-auto flex shrink-0 items-center gap-2 text-[10px]">
            {showLineCounts && (
              <>
                <span className="text-success-fg" data-testid="file-edit-added">
                  +{added}
                </span>
                <span className="text-danger-fg" data-testid="file-edit-removed">
                  -{removed}
                </span>
              </>
            )}
            <button
              type="button"
              onClick={handleCopy}
              className="text-muted hover:text-secondary"
              title="复制 diff"
              aria-label="复制 diff"
            >
              {copied ? <Check className="h-3 w-3" /> : <Copy className="h-3 w-3" />}
            </button>
            <button
              type="button"
              onClick={() => setViewerOpen(true)}
              className="rounded border border-subtle px-1.5 py-0.5 text-muted hover:bg-hover hover:text-secondary"
              title="只读查看 diff"
              data-testid="file-edit-open-diff"
            >
              查看 diff
            </button>
          </span>
        </div>

        {approximate && (
          <p
            className="border-t border-subtle bg-warning-fill px-3 py-1.5 text-[11px] text-warning-fg"
            data-testid="file-edit-approx"
          >
            超大文件：增删行数为近似值（LCS 兜底，算法未改）
          </p>
        )}

        {/* Diff content */}
        {expanded && (
          <div className="overflow-x-auto">
            <pre className="text-xs font-mono">
              {visibleLines.map((line, i) => (
                <div key={i} className={`px-3 py-0.5 ${LINE_STYLES[line.type]}`}>
                  <span className="inline-block w-8 text-right text-muted select-none mr-2">
                    {line.lineNum}
                  </span>
                  {line.content}
                </div>
              ))}
            </pre>
            {truncated && (
              <p
                className="border-t border-subtle bg-surface-raised px-3 py-1.5 text-[11px] text-muted"
                data-testid="file-edit-truncated-notice"
              >
                diff 较大，仅渲染前 {MAX_DIFF_RENDER_LINES} 行（共 {diffLines.length} 行）；统计按全文计算，点击「查看 diff」查看只读详情。
              </p>
            )}
          </div>
        )}
      </div>
      <DiffViewerDialog
        open={viewerOpen}
        onClose={() => setViewerOpen(false)}
        items={viewerItems}
        title={`文件 diff（只读）· ${fileEdit.file_path}`}
        note="只读预览，不可编辑或添加行内评论"
        showLineCounts={showLineCounts}
      />
    </>
  )
}

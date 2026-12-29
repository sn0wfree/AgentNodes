import { useMemo, useState } from 'react'
import {
  Check,
  ChevronDown,
  ChevronRight,
  FileEdit,
  Undo2,
  X,
} from 'lucide-react'
import type { ChangeSetPart } from '../../stores/chat'
import { api } from '../../api/client'
import { useUiConfig } from '../../hooks/useUiConfig'
import { DiffViewerDialog } from './DiffViewerDialog'
import {
  INLINE_DIFF_PREVIEW_LINES,
  changeSetToViewerItems,
  parseUnifiedDiff,
  summarizeDiffItems,
} from '../../utils/diff'

interface ChangeSetBlockProps {
  changeSet: ChangeSetPart
}

type Verdict = 'approve' | 'reject'

const SET_STATUS_LABEL: Record<string, string> = {
  draft: '草稿',
  pending_review: '待审阅',
  applied: '已应用',
  partial: '部分应用',
  rejected: '已拒绝',
  failed: '失败',
}

const FILE_STATUS_LABEL: Record<string, string> = {
  pending: '待批准',
  approved: '已批准',
  rejected: '已拒绝',
  applied: '已写入',
  failed: '写入失败',
}

const setStatusLabel = (status: string) => SET_STATUS_LABEL[status] ?? status
const fileStatusLabel = (status: string) => FILE_STATUS_LABEL[status] ?? status

/**
 * G7 变更集审阅块。
 *
 * 两种形态由 part 的 status 决定（同一 part，SSE 终态就地更新）：
 * - pending_review：逐文件批准 / 拒绝 + 一次提交（Q2：一次审批带全部文件，
 *   逐个裁决；未点过的文件按拒绝处理 —— 不做「默许批准」的推断）；
 * - 终态（applied / partial / rejected / failed）：只读结论 + 回退入口
 *   （回退本身会再产生一个 source=restore 的变更集）。
 *
 * 不弹模态框：审阅入口是消息流里的一块卡片，与其他 block part 一致。
 */
export function ChangeSetBlock({ changeSet }: ChangeSetBlockProps) {
  const [expanded, setExpanded] = useState(true)
  const [verdicts, setVerdicts] = useState<Record<string, Verdict>>({})
  const [busy, setBusy] = useState(false)
  const [notice, setNotice] = useState<string | null>(null)
  const [viewerOpen, setViewerOpen] = useState(false)
  const uiConfig = useUiConfig()
  const showLineCounts = uiConfig.changeSet.card.showLineCounts

  const files = useMemo(() => changeSet.files ?? [], [changeSet.files])
  const viewerItems = useMemo(() => changeSetToViewerItems(files), [files])
  const totalStats = useMemo(() => summarizeDiffItems(viewerItems), [viewerItems])
  const parsedByPath = useMemo(
    () => new Map(files.map((f) => [f.path, parseUnifiedDiff(f.diff_text)])),
    [files],
  )
  const pending = changeSet.status === 'pending_review'
  const revertable = files.some((f) => f.status === 'applied')
  const approvedCount = useMemo(
    () => files.filter((f) => verdicts[f.path] === 'approve').length,
    [files, verdicts],
  )

  const toggle = (path: string, verdict: Verdict) =>
    setVerdicts((prev) => {
      const next = { ...prev }
      if (next[path] === verdict) delete next[path]
      else next[path] = verdict
      return next
    })

  const submit = async () => {
    setBusy(true)
    setNotice(null)
    try {
      const decisions = files.map((f) => ({
        path: f.path,
        action: (verdicts[f.path] === 'approve' ? 'approve' : 'reject') as Verdict,
      }))
      const res = await api.changeset.respond(changeSet.set_id, decisions)
      setNotice(
        res.status === 'ok'
          ? '已提交，写入结果以本卡片终态为准'
          : '审阅已失效（' + res.status + '），以 SSE 终态为准',
      )
    } catch (err) {
      setNotice('提交失败：' + (err as Error).message)
    } finally {
      setBusy(false)
    }
  }

  const revert = async () => {
    setBusy(true)
    setNotice(null)
    try {
      const res = await api.changeset.revert(changeSet.set_id)
      const result = (res.result ?? {}) as {
        reverted?: string[]
        conflicts?: Array<{ path: string; reason: string }>
        errors?: Array<{ path: string }>
      }
      const reverted = result.reverted?.length ?? 0
      const conflicts = result.conflicts?.length ?? 0
      const errors = result.errors?.length ?? 0
      setNotice(
        '已回退 ' + reverted + ' 个文件' +
          (conflicts ? '，' + conflicts + ' 个冲突未回退' : '') +
          (errors ? '，' + errors + ' 个写入失败' : ''),
      )
    } catch (err) {
      setNotice('回退失败：' + (err as Error).message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <>
    <div className="my-2 rounded-lg border border-subtle overflow-hidden">
      <div className="flex w-full items-center gap-2 bg-surface px-3 py-2 text-left text-xs">
        <button
          onClick={() => setExpanded(!expanded)}
          className="flex items-center gap-2 hover:text-secondary"
          aria-label={expanded ? '收起变更集' : '展开变更集'}
        >
          {expanded ? (
            <ChevronDown className="h-3 w-3 text-muted" />
          ) : (
            <ChevronRight className="h-3 w-3 text-muted" />
          )}
          <FileEdit className="h-3.5 w-3.5 text-primary-400" />
          <span className="text-secondary">变更集</span>
          <span className="font-mono text-muted">{changeSet.set_id.slice(0, 8)}</span>
        </button>
        <span className="ml-auto flex items-center gap-2 text-[10px] text-muted">
          {showLineCounts && (
            <span
              className="flex items-center gap-1 font-mono"
              data-testid="cs-line-counts"
            >
              <span className="text-success-fg">+{totalStats.added}</span>
              <span className="text-danger-fg">-{totalStats.removed}</span>
            </span>
          )}
          <span>{files.length} 个文件</span>
          <span data-testid="cs-status" className="text-secondary">
            {setStatusLabel(changeSet.status)}
          </span>
          <button
            type="button"
            onClick={() => setViewerOpen(true)}
            className="rounded border border-subtle px-1.5 py-0.5 text-muted hover:bg-hover hover:text-secondary"
            title="只读查看 diff"
            data-testid="cs-open-diff"
          >
            查看 diff
          </button>
        </span>
      </div>

      {expanded && (
        <div className="divide-y divide-subtle">
          {files.map((file) => {
            const parsed = parsedByPath.get(file.path)
            return (
            <div key={file.path} className="px-3 py-2 text-xs">
              <div className="flex items-center gap-2">
                <span className="font-mono text-secondary">{file.path}</span>
                <span className="text-muted">{file.op}</span>
                {showLineCounts && (
                  <span
                    className="flex items-center gap-1 font-mono text-[10px]"
                    data-testid={`cs-file-counts-${file.path}`}
                  >
                    <span className="text-success-fg">+{parsed?.added ?? 0}</span>
                    <span className="text-danger-fg">-{parsed?.removed ?? 0}</span>
                  </span>
                )}
                <span className="ml-auto text-muted">
                  {fileStatusLabel(file.status)}
                </span>
                {pending && (
                  <span className="flex items-center gap-1">
                    <button
                      onClick={() => toggle(file.path, 'approve')}
                      aria-label={'批准 ' + file.path}
                      aria-pressed={verdicts[file.path] === 'approve'}
                      className={
                        'rounded border border-subtle px-1 ' +
                        (verdicts[file.path] === 'approve'
                          ? 'bg-success-surface text-success-fg'
                          : 'text-muted hover:text-secondary')
                      }
                    >
                      <Check className="h-3 w-3" />
                    </button>
                    <button
                      onClick={() => toggle(file.path, 'reject')}
                      aria-label={'拒绝 ' + file.path}
                      aria-pressed={verdicts[file.path] === 'reject'}
                      className={
                        'rounded border border-subtle px-1 ' +
                        (verdicts[file.path] === 'reject'
                          ? 'bg-danger-surface text-danger-fg'
                          : 'text-muted hover:text-secondary')
                      }
                    >
                      <X className="h-3 w-3" />
                    </button>
                  </span>
                )}
              </div>
              {file.error && (
                <p className="mt-1 text-danger-fg">{file.error}</p>
              )}
              {file.diff_text && (
                <div
                  role="button"
                  tabIndex={0}
                  onClick={() => setViewerOpen(true)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' || e.key === ' ') {
                      e.preventDefault()
                      setViewerOpen(true)
                    }
                  }}
                  title="点击打开只读 diff"
                  className="mt-1 cursor-pointer rounded bg-surface-raised/60 p-2 font-mono text-[11px] text-muted hover:bg-hover"
                >
                  <pre className="max-h-64 overflow-auto whitespace-pre-wrap break-words">
                    {file.diff_text
                      .split(/\r?\n/)
                      .slice(0, INLINE_DIFF_PREVIEW_LINES)
                      .join('\n')}
                  </pre>
                  {parsed && parsed.lines.length > INLINE_DIFF_PREVIEW_LINES && (
                    <p className="mt-1 text-[10px] text-muted">
                      仅预览前 {INLINE_DIFF_PREVIEW_LINES} 行（共 {parsed.lines.length} 行），点击查看只读 diff
                    </p>
                  )}
                </div>
              )}
            </div>
            )
          })}

          <div className="flex items-center gap-2 px-3 py-2 text-[11px]">
            {pending && (
              <button
                onClick={submit}
                disabled={busy}
                className="rounded border border-subtle px-2 py-1 text-secondary hover:bg-hover disabled:opacity-50"
              >
                {'提交裁决（批准 ' + approvedCount + ' / 共 ' + files.length + '）'}
              </button>
            )}
            {!pending && revertable && (
              <button
                onClick={revert}
                disabled={busy}
                className="flex items-center gap-1 rounded border border-subtle px-2 py-1 text-secondary hover:bg-hover disabled:opacity-50"
              >
                <Undo2 className="h-3 w-3" />
                回退本变更集
              </button>
            )}
            {notice && (
              <span className="text-muted" data-testid="cs-notice">
                {notice}
              </span>
            )}
          </div>
        </div>
      )}
    </div>
    <DiffViewerDialog
      open={viewerOpen}
      onClose={() => setViewerOpen(false)}
      items={viewerItems}
      title="变更集 diff（只读）"
      note="只读预览，不改变审阅状态；批准/拒绝仍在消息卡片操作"
      showLineCounts={showLineCounts}
    />
    </>
  )
}
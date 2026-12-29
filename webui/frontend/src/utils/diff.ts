import type { ChangeSetFileEntry, FileEditPart } from '../stores/chat'

/** 单行 diff（FileEdit 用）：与原 FileEditBlock.computeDiff 同语义。 */
export interface DiffLine {
  type: 'add' | 'remove' | 'context'
  lineNum: number
  content: string
}

/** 空文本按 0 行处理；统一换行；末尾单个换行不额外算一行。 */
function splitDiffLines(content: string): string[] {
  if (!content) return []
  const normalized = content.replace(/\r\n?/g, '\n')
  const lines = normalized.split('\n')
  if (lines.length > 0 && lines[lines.length - 1] === '') lines.pop()
  return lines
}

interface MiddleOp {
  type: 'context' | 'remove' | 'add'
  content: string
  oldIdx?: number
  newIdx?: number
}

interface MiddleDiff {
  ops: MiddleOp[]
  /** True when the oversized middle section fell back to positional alignment (approximate counts). */
  approximate: boolean
}

/** LCS 对齐后的中间段编辑序列（前缀/后缀相同行已在外层裁掉）。 */
function diffMiddle(oldLines: string[], newLines: string[]): MiddleDiff {
  const n = oldLines.length
  const m = newLines.length
  if (n === 0) {
    return {
      ops: newLines.map((content, newIdx) => ({ type: 'add', content, newIdx })),
      approximate: false,
    }
  }
  if (m === 0) {
    return {
      ops: oldLines.map((content, oldIdx) => ({ type: 'remove', content, oldIdx })),
      approximate: false,
    }
  }
  // 中间段没有共同行（整段替换/新文件/清空）直接按全部删除+全部新增输出，
  // 避免大文件全改时建 n*m 表（例如 800×800 全改）。
  const oldSet = new Set(oldLines)
  if (!newLines.some((line) => oldSet.has(line))) {
    return {
      ops: [
        ...oldLines.map((content, oldIdx) => ({ type: 'remove' as const, content, oldIdx })),
        ...newLines.map((content, newIdx) => ({ type: 'add' as const, content, newIdx })),
      ],
      approximate: false,
    }
  }
  // 极端大且大量分散改动：退回逐行对齐，避免 DP 表内存/时间爆掉（正常大小走真实 LCS）。
  // 该兜底会让增删行数退化为近似值（界面用 approximate 标记提示用户）。
  if ((n + 1) * (m + 1) > 4_000_000) {
    const ops: MiddleOp[] = []
    let i = 0
    let j = 0
    while (i < n || j < m) {
      if (i >= n) {
        ops.push({ type: 'add', content: newLines[j], newIdx: j })
        j++
      } else if (j >= m) {
        ops.push({ type: 'remove', content: oldLines[i], oldIdx: i })
        i++
      } else if (oldLines[i] === newLines[j]) {
        ops.push({ type: 'context', content: oldLines[i], oldIdx: i, newIdx: j })
        i++
        j++
      } else {
        ops.push({ type: 'remove', content: oldLines[i], oldIdx: i })
        ops.push({ type: 'add', content: newLines[j], newIdx: j })
        i++
        j++
      }
    }
    return { ops, approximate: true }
  }
  const width = m + 1
  const dp = new Uint32Array((n + 1) * width)
  for (let i = 1; i <= n; i++) {
    for (let j = 1; j <= m; j++) {
      const idx = i * width + j
      if (oldLines[i - 1] === newLines[j - 1]) {
        dp[idx] = dp[(i - 1) * width + (j - 1)] + 1
      } else {
        dp[idx] = Math.max(dp[(i - 1) * width + j], dp[i * width + (j - 1)])
      }
    }
  }
  const rev: MiddleOp[] = []
  let i = n
  let j = m
  while (i > 0 && j > 0) {
    if (oldLines[i - 1] === newLines[j - 1]) {
      rev.push({
        type: 'context',
        content: oldLines[i - 1],
        oldIdx: i - 1,
        newIdx: j - 1,
      })
      i--
      j--
    } else if (dp[(i - 1) * width + j] > dp[i * width + (j - 1)]) {
      rev.push({ type: 'remove', content: oldLines[i - 1], oldIdx: i - 1 })
      i--
    } else {
      // 平手时先回溯 add（反过来后为 remove 在 add 之前，更符合 diff 阅读顺序）。
      rev.push({ type: 'add', content: newLines[j - 1], newIdx: j - 1 })
      j--
    }
  }
  while (i > 0) {
    rev.push({ type: 'remove', content: oldLines[i - 1], oldIdx: i - 1 })
    i--
  }
  while (j > 0) {
    rev.push({ type: 'add', content: newLines[j - 1], newIdx: j - 1 })
    j--
  }
  return { ops: rev.reverse(), approximate: false }
}

export interface ComputeDiffResult {
  lines: DiffLine[]
  /**
   * True when the oversized middle section (> ~2000 lines on both sides after
   * trimming the common prefix/suffix, with shared lines) fell back to
   * positional alignment: rendered lines still work, but added/removed counts
   * are approximate (not exact LCS).
   */
  approximate: boolean
}

/**
 * FileEdit 逐行 diff（真实 LCS，不是按下标对齐）：
 * 插入/删除/新文件/清空/末尾插行都给出正确的 +x -y；空文本按 0 行。
 * 超大文件触发 DP 兜底时 approximate=true（算法不变，只把近似态暴露给界面）。
 */
export function computeDiffWithMeta(oldContent: string, newContent: string): ComputeDiffResult {
  const oldLines = splitDiffLines(oldContent ?? '')
  const newLines = splitDiffLines(newContent ?? '')
  let prefix = 0
  while (
    prefix < oldLines.length &&
    prefix < newLines.length &&
    oldLines[prefix] === newLines[prefix]
  ) {
    prefix++
  }
  let suffix = 0
  while (
    suffix < oldLines.length - prefix &&
    suffix < newLines.length - prefix &&
    oldLines[oldLines.length - 1 - suffix] === newLines[newLines.length - 1 - suffix]
  ) {
    suffix++
  }
  const oldMid = oldLines.slice(prefix, oldLines.length - suffix)
  const newMid = newLines.slice(prefix, newLines.length - suffix)
  const result: DiffLine[] = []
  for (let k = 0; k < prefix; k++) {
    result.push({ type: 'context', lineNum: k + 1, content: oldLines[k] })
  }
  const { ops, approximate } = diffMiddle(oldMid, newMid)
  for (const op of ops) {
    if (op.type === 'context') {
      result.push({
        type: 'context',
        lineNum: prefix + (op.newIdx ?? 0) + 1,
        content: op.content,
      })
    } else if (op.type === 'add') {
      result.push({
        type: 'add',
        lineNum: prefix + (op.newIdx ?? 0) + 1,
        content: op.content,
      })
    } else {
      result.push({
        type: 'remove',
        lineNum: prefix + (op.oldIdx ?? 0) + 1,
        content: op.content,
      })
    }
  }
  for (let k = 0; k < suffix; k++) {
    const oldIdx = oldLines.length - suffix + k
    const newIdx = newLines.length - suffix + k
    result.push({ type: 'context', lineNum: newIdx + 1, content: oldLines[oldIdx] })
  }
  return { lines: result, approximate }
}

export function computeDiff(oldContent: string, newContent: string): DiffLine[] {
  return computeDiffWithMeta(oldContent, newContent).lines
}

export interface ParsedDiffLine {
  type: 'add' | 'remove' | 'context' | 'meta'
  content: string
}

export interface UnifiedDiffParse {
  lines: ParsedDiffLine[]
  added: number
  removed: number
}

/**
 * 解析统一 diff 文本（ChangeSet 的 diff_text）：统计 +/- 行并产出只读
 * 渲染行。纯文本行扫描，O(行数)，不构建 DOM；大 diff 的渲染截断由调用方控制。
 */
export function parseUnifiedDiff(diffText: string | null | undefined): UnifiedDiffParse {
  if (!diffText) return { lines: [], added: 0, removed: 0 }
  const out: ParsedDiffLine[] = []
  let added = 0
  let removed = 0
  // 用 @@ -a,b +c,d @@ 的行数计数判断 hunk 边界：hunk 内的 ---/+++ 是内容行，
  // hunk 外的 ---/+++ 才是文件头；没有 diff --git 的多文件拼接因此在第二个
  // 文件头处自然退出 hunk，不会把文件头算进 +x -y。
  let inHunk = false
  let oldRemain = 0
  let newRemain = 0
  const rawLines = diffText.split(/\r?\n/)
  const isFileHeaderPair = (lines: string[], idx: number): boolean => {
    // 批 7 畸形 diff 头（hunk 声明的行数比实际多）兜底：仍在 hunk 内却遇到
    // 下一文件的「--- / +++」头，且其后紧跟 hunk/元信息时，把当前行当文件头，
    // 不再误计为 hunk 内容行。正常的 hunk 内容行（---/+++）后面不会紧跟 @@。
    if (!lines[idx].startsWith('--- ')) return false
    if (!lines[idx + 1]?.startsWith('+++ ')) return false
    const after = lines[idx + 2]
    if (after === undefined) return false
    return (
      after.startsWith('@@') ||
      after.startsWith('diff ') ||
      after.startsWith('index ') ||
      after.startsWith('new file') ||
      after.startsWith('deleted file') ||
      after.startsWith('similarity index') ||
      after.startsWith('rename ') ||
      after.startsWith('Binary files ') ||
      after.startsWith('Binary file ') ||
      after.startsWith('GIT binary patch')
    )
  }
  for (let i = 0; i < rawLines.length; i++) {
    const raw = rawLines[i]
    if (inHunk) {
      if (raw.startsWith('\\')) {
        out.push({ type: 'meta', content: raw })
        continue
      }
      // 畸形 hunk 头（声明行数大于实际内容）：在 hunk 内遇到新 hunk / 新文件
      // 头 / 二进制声明时提前结束当前 hunk，交回外层按元信息解析。
      if (
        raw.startsWith('@@') ||
        raw.startsWith('diff ') ||
        raw.startsWith('Binary files ') ||
        raw.startsWith('Binary file ') ||
        raw.startsWith('GIT binary patch') ||
        isFileHeaderPair(rawLines, i)
      ) {
        inHunk = false
      } else {
        if (raw.startsWith('+')) {
          added++
          newRemain--
          out.push({ type: 'add', content: raw.slice(1) })
        } else if (raw.startsWith('-')) {
          removed++
          oldRemain--
          out.push({ type: 'remove', content: raw.slice(1) })
        } else {
          oldRemain--
          newRemain--
          out.push({ type: 'context', content: raw.startsWith(' ') ? raw.slice(1) : raw })
        }
        if (oldRemain <= 0 && newRemain <= 0) inHunk = false
        continue
      }
    }
    if (raw.startsWith('diff ')) {
      out.push({ type: 'meta', content: raw })
      continue
    }
    if (raw.startsWith('@@')) {
      const m = /^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@/.exec(raw)
      oldRemain = m && m[2] !== undefined ? Number(m[2]) : 1
      newRemain = m && m[4] !== undefined ? Number(m[4]) : 1
      inHunk = oldRemain > 0 || newRemain > 0
      out.push({ type: 'meta', content: raw })
      continue
    }
    if (
      raw.startsWith('--- ') ||
      raw.startsWith('+++ ') ||
      raw.startsWith('index ') ||
      raw.startsWith('new file') ||
      raw.startsWith('deleted file') ||
      raw.startsWith('similarity index') ||
      raw.startsWith('rename ') ||
      raw.startsWith('Binary files ') ||
      raw.startsWith('Binary file ') ||
      raw.startsWith('GIT binary patch') ||
      raw.startsWith('\\ No newline')
    ) {
      out.push({ type: 'meta', content: raw })
    } else if (raw === '') {
      // 末尾换行产生的空行，忽略。
      continue
    } else if (raw.startsWith('+')) {
      added++
      out.push({ type: 'add', content: raw.slice(1) })
    } else if (raw.startsWith('-')) {
      removed++
      out.push({ type: 'remove', content: raw.slice(1) })
    } else {
      out.push({ type: 'context', content: raw.startsWith(' ') ? raw.slice(1) : raw })
    }
  }
  return { lines: out, added, removed }
}

export function unifiedDiffStats(diffText?: string | null): { added: number; removed: number } {
  const parsed = parseUnifiedDiff(diffText)
  return { added: parsed.added, removed: parsed.removed }
}

export function fileEditStats(edit: Pick<FileEditPart, 'old_content' | 'new_content'>): {
  added: number
  removed: number
  approximate: boolean
} {
  const { lines, approximate } = computeDiffWithMeta(
    edit.old_content ?? '',
    edit.new_content ?? '',
  )
  let added = 0
  let removed = 0
  for (const line of lines) {
    if (line.type === 'add') added++
    else if (line.type === 'remove') removed++
  }
  return { added, removed, approximate }
}

/** 只读 diff 查看器的统一数据模型（ChangeSet / FileEdit 共用）。 */
export interface DiffViewerItem {
  path: string
  op?: string
  status?: string
  /** ChangeSet 统一 diff 文本。 */
  diffText?: string | null
  /** FileEdit 原文/新文（无 diffText 时逐行计算）。 */
  oldContent?: string
  newContent?: string
  added?: number
  removed?: number
  /** 超大文件 LCS 兜底：增删行数为近似值（算法未改，仅用于界面提示）。 */
  approximate?: boolean
  error?: string | null
}

export function changeSetFileToViewerItem(file: ChangeSetFileEntry): DiffViewerItem {
  const parsed = parseUnifiedDiff(file.diff_text)
  return {
    path: file.path,
    op: file.op,
    status: file.status,
    diffText: file.diff_text,
    added: parsed.added,
    removed: parsed.removed,
    error: file.error,
  }
}

export function changeSetToViewerItems(files: ChangeSetFileEntry[]): DiffViewerItem[] {
  return files.map(changeSetFileToViewerItem)
}

export function fileEditToViewerItem(edit: FileEditPart): DiffViewerItem {
  const stats = fileEditStats(edit)
  return {
    path: edit.file_path,
    op: 'edit',
    oldContent: edit.old_content ?? '',
    newContent: edit.new_content ?? '',
    added: stats.added,
    removed: stats.removed,
    approximate: stats.approximate,
  }
}

export function summarizeDiffItems(items: DiffViewerItem[]): {
  added: number
  removed: number
  approximate: boolean
} {
  let added = 0
  let removed = 0
  let approximate = false
  for (const item of items) {
    let a = item.added
    let r = item.removed
    let itemApprox = item.approximate ?? false
    if (a == null || r == null) {
      if (item.diffText != null) {
        const stats = unifiedDiffStats(item.diffText)
        a = stats.added
        r = stats.removed
      } else if (item.oldContent != null || item.newContent != null) {
        const stats = fileEditStats({
          old_content: item.oldContent ?? '',
          new_content: item.newContent ?? '',
        })
        a = stats.added
        r = stats.removed
        itemApprox = stats.approximate
      } else {
        a = 0
        r = 0
      }
    }
    added += a
    removed += r
    approximate = approximate || itemApprox
  }
  return { added, removed, approximate }
}

/** 只读查看器单文件最多渲染行数；超出时截断并提示（统计仍按全文）。 */
export const MAX_DIFF_RENDER_LINES = 500

/** 消息流卡片内联 diff 预览最多显示行数；点击打开只读查看器看其余部分。 */
export const INLINE_DIFF_PREVIEW_LINES = 60

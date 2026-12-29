import { useState, useEffect, useRef } from 'react'
import { MarkdownRenderer } from './MarkdownRenderer'

interface StreamingTextProps {
  text: string
  isDone: boolean
  /**
   * Optional override for the part id — feeds the `cacheKey` of the
   * MarkdownRenderer so a previous render of the same content skips
   * re-parsing. Defaults to content-only keys.
   */
  partId?: string
}

const CJK_RE = /[\u3400-\u9fff\uf900-\ufaff]/

interface GraphemeSegment {
  index: number
  segment: string
}

interface GraphemeSegmenter {
  segment(input: string): Iterable<GraphemeSegment>
}

function createGraphemeSegmenter(): GraphemeSegmenter | null {
  try {
    const IntlAny = Intl as unknown as {
      Segmenter?: new (
        locales?: string | string[],
        options?: { granularity: 'grapheme' | 'word' | 'sentence' },
      ) => GraphemeSegmenter
    }
    if (typeof IntlAny.Segmenter !== 'function') return null
    return new IntlAny.Segmenter(undefined, { granularity: 'grapheme' })
  } catch {
    return null
  }
}

const graphemeSegmenter = createGraphemeSegmenter()

function isHighSurrogate(code: number): boolean {
  return code >= 0xd800 && code <= 0xdbff
}

/**
 * Effective reveal ceiling: never reveal a lone trailing high surrogate
 * (an SSE chunk can split a surrogate pair mid-code-point). The last
 * code unit is revealed once its low surrogate arrives.
 */
function effectiveTarget(text: string): number {
  let target = text.length
  while (target > 0 && isHighSurrogate(text.charCodeAt(target - 1))) target -= 1
  return target
}

function isJoinerOrModifier(code: number, ch: string): boolean {
  return (
    /\p{M}/u.test(ch) ||
    code === 0x200d ||
    code === 0xfe0e ||
    code === 0xfe0f ||
    (code >= 0x1f3fb && code <= 0x1f3ff) ||
    (code >= 0xe0020 && code <= 0xe007f)
  )
}

/** Fallback grapheme snap when Intl.Segmenter is unavailable (old engines / tests). */
function snapGraphemeFallback(
  text: string,
  from: number,
  pos: number,
  target: number,
): number {
  let p = Math.min(pos, target)
  if (p <= from) return from
  while (p < target) {
    const prevCode = text.codePointAt(p - 1)
    const nextCode = text.codePointAt(p)
    if (nextCode === undefined) break
    const nextChar = String.fromCodePoint(nextCode)
    if (isJoinerOrModifier(nextCode, nextChar)) {
      p += nextChar.length
      continue
    }
    if (
      prevCode === 0x200d ||
      (prevCode !== undefined && prevCode >= 0x1f3fb && prevCode <= 0x1f3ff)
    ) {
      p += nextChar.length
      continue
    }
    // Regional-indicator pairs (flags): include the second half if the
    // preceding run of regional indicators has odd length.
    if (nextCode >= 0x1f1e6 && nextCode <= 0x1f1ff) {
      let run = 0
      let i = p
      while (i > from) {
        const c = text.codePointAt(i - 1)
        if (c !== undefined && c >= 0x1f1e6 && c <= 0x1f1ff) {
          run += 1
          i -= c > 0xffff ? 2 : 1
        } else break
      }
      if (run % 2 === 1) {
        p += nextChar.length
        continue
      }
    }
    break
  }
  if (p > from && p < target && isHighSurrogate(text.charCodeAt(p - 1))) p += 1
  return Math.max(from, Math.min(p, target))
}

/**
 * Snap a candidate reveal length to a grapheme-cluster boundary so emoji
 * (ZWJ sequences, skin-tone modifiers), combining marks and flags are
 * never cut in half between frames.
 */
function snapToGraphemeBoundary(
  text: string,
  from: number,
  pos: number,
  target: number,
): number {
  if (pos <= from) return from
  const clamped = Math.min(pos, target)
  if (!graphemeSegmenter) {
    return snapGraphemeFallback(text, from, clamped, target)
  }
  const slice = text.slice(from, target)
  let boundary = from
  for (const seg of graphemeSegmenter.segment(slice)) {
    const start = from + seg.index
    const end = start + seg.segment.length
    if (end <= clamped) {
      boundary = end
      if (end === clamped) return clamped
      continue
    }
    if (start < clamped && clamped < end) {
      // Candidate lands inside a cluster: reveal the whole cluster when
      // it fits in target, otherwise hold back at its start.
      return end <= target ? end : start
    }
    return clamped === start ? start : boundary
  }
  return boundary
}

/**
 * Compute next reveal length, preferring word boundaries for Latin
 * text while keeping CJK reveals progressive.
 *
 * Adopted from opencode's createPacedValue: a slow 8%-per-tick reveal
 * gives the eye time to track the text; the 512-character fast-path
 * kicks in when the LLM dumps a big batch (e.g. 2000 tokens at once
 * from a non-streaming-flush) so we don't fall further and further
 * behind — better to show the full batch immediately than to render
 * a perpetually-stale prefix.
 *
 * Important for Chinese: the word-boundary snap only looks ahead a few
 * characters and is skipped for CJK; the final length is always aligned
 * to a grapheme boundary (surrogate pairs, combining marks, ZWJ/emoji
 * sequences).
 */
function nextRevealLen(text: string, lastLen: number): number {
  const target = effectiveTarget(text)
  if (target <= lastLen) return lastLen

  const diff = target - lastLen
  let candidate: number
  if (diff > 512) {
    candidate = target
  } else if (diff <= 2) {
    candidate = target
  } else {
    const want = Math.max(1, Math.ceil(diff * 0.08))
    candidate = Math.min(target, lastLen + want)
    if (candidate < target) {
      const slice = text.slice(lastLen, candidate)
      if (!CJK_RE.test(slice)) {
        let look = candidate
        const limit = Math.min(target, candidate + 8)
        while (look < limit && !/[\s\n]/.test(text[look])) look += 1
        if (look < target && /[\s\n]/.test(text[look])) candidate = look + 1
      }
    }
  }

  return snapToGraphemeBoundary(text, lastLen, candidate, target)
}

type BlockKind = 'other' | 'list' | 'quote' | 'indented' | 'fence'

interface FenceState {
  char: '`' | '~'
  len: number
}

const LIST_RE = /^ {0,3}(?:[-*+]|\d{1,9}[.)])(?:[ \t]+|$)/
const QUOTE_RE = /^ {0,3}>/
const INDENTED_RE = /^(?: {4}|\t)/

function matchFenceOpen(line: string, allowIndented: boolean): FenceState | null {
  // Outside a list/quote container, CommonMark only allows ≤3 leading
  // spaces. Inside a list item, fence lines are indented to the item's
  // content column (2 / 3 / 4+ spaces), so allow arbitrary leading
  // whitespace while a list/quote context is active.
  const re = allowIndented
    ? /^[ \t]*(`{3,}|~{3,})(.*)$/
    : /^ {0,3}(`{3,}|~{3,})(.*)$/
  const m = re.exec(line)
  if (!m) return null
  const marker = m[1]
  if (marker[0] === '`' && m[2].includes('`')) return null
  return { char: marker[0] as '`' | '~', len: marker.length }
}

function matchFenceClose(line: string, fence: FenceState, allowIndented: boolean): boolean {
  const re = allowIndented
    ? /^[ \t]*(`{3,}|~{3,})[ \t]*$/
    : /^ {0,3}(`{3,}|~{3,})[ \t]*$/
  const m = re.exec(line)
  if (!m) return false
  const marker = m[1]
  return marker[0] === fence.char && marker.length >= fence.len
}

function classifyLine(line: string): BlockKind {
  if (QUOTE_RE.test(line)) return 'quote'
  if (LIST_RE.test(line)) return 'list'
  if (INDENTED_RE.test(line)) return 'indented'
  return 'other'
}

function mergeBlockKind(current: BlockKind | null, next: BlockKind): BlockKind {
  if (current === null || current === 'fence') return next
  if (current === next) return current
  if (current === 'list' || next === 'list') return 'list'
  if (current === 'quote' || next === 'quote') return 'quote'
  if (current === 'indented' || next === 'indented') return 'indented'
  return 'other'
}

/**
 * Can a blank-line boundary between `prevKind` and `nextKind` be used
 * as the stable-prefix / live-tail cut? Conservative: never split a
 * loose list (blank line between items), a blockquote run, an indented
 * code block, or anything inside an unclosed fence. The scanner that
 * calls this never emits candidates inside a fence.
 */
function canCutAtBlank(
  prevKind: BlockKind,
  nextKind: BlockKind,
  nextLine: string,
): boolean {
  if (prevKind === 'fence') return true
  if (prevKind === 'list') return nextKind !== 'list' && !/^[ \t]/.test(nextLine)
  if (prevKind === 'quote') return nextKind !== 'quote' && !/^[ \t]/.test(nextLine)
  if (prevKind === 'indented') return nextKind !== 'indented' && !/^[ \t]/.test(nextLine)
  return true
}

/**
 * Split `displayed` into:
 *   - stablePrefix: complete top-level markdown blocks ending at a
 *     blank line that is safe to cut (outside fences; not in the middle
 *     of a loose list / quote / indented code block).
 *   - liveTail: the still-growing last block(s).
 *
 * The scanner is a small line-state machine: fenced code blocks are
 * tracked so blank lines inside a fence never become cut points, and
 * loose list items / blockquote lines are kept together until a truly
 * different top-level block starts.
 */
function splitStableTail(displayed: string): {
  stablePrefix: string
  liveTail: string
  tailStart: number
} {
  if (!displayed) return { stablePrefix: '', liveTail: '', tailStart: 0 }

  let pos = 0
  let inFence: FenceState | null = null
  // Outer container kind to restore when a nested fence closes (e.g. a
  // fenced code block inside a list item or blockquote). Keeping this
  // context is what stops a cut between two list items after the fence.
  let fenceOuterKind: BlockKind | null = null
  let blockKind: BlockKind | null = null
  let blankSeen = false
  let lastSafeCut = 0

  while (pos < displayed.length) {
    const nl = displayed.indexOf('\n', pos)
    const lineEnd = nl === -1 ? displayed.length : nl
    const rawLine = displayed.slice(pos, lineEnd)
    const line = rawLine.endsWith('\r') ? rawLine.slice(0, -1) : rawLine
    const lineStart = pos
    pos = nl === -1 ? displayed.length : nl + 1

    if (inFence) {
      // Nested fences (list / quote context) can be indented arbitrarily;
      // top-level fences keep the strict ≤3-space closing rule.
      if (matchFenceClose(line, inFence, fenceOuterKind !== null)) {
        inFence = null
        // Restore the outer container kind instead of staying on 'fence',
        // otherwise the blank line after a list-item fence would look like
        // a safe top-level cut and split one <ol>/<ul> into two.
        blockKind = fenceOuterKind ?? 'fence'
        fenceOuterKind = null
      }
      continue
    }

    if (line.trim() === '') {
      if (blockKind !== null) blankSeen = true
      continue
    }

    const allowIndentedFence: boolean = blockKind === 'list' || blockKind === 'quote'
    const fenceOpen = matchFenceOpen(line, allowIndentedFence)
    if (blankSeen && blockKind !== null) {
      const nextKind: BlockKind = fenceOpen ? 'fence' : classifyLine(line)
      if (canCutAtBlank(blockKind, nextKind, line)) lastSafeCut = lineStart
      blankSeen = false
    }

    if (fenceOpen) {
      // An indented fence while inside a list/quote belongs to that
      // container; an unindented fence starts a new top-level block.
      const nested: boolean = allowIndentedFence && /^[ \t]/.test(line)
      fenceOuterKind = nested ? blockKind : null
      inFence = fenceOpen
      blockKind = fenceOuterKind ?? 'fence'
      continue
    }

    blockKind = mergeBlockKind(blockKind, classifyLine(line))
  }

  if (lastSafeCut <= 0) {
    return { stablePrefix: '', liveTail: displayed, tailStart: 0 }
  }
  return {
    stablePrefix: displayed.slice(0, lastSafeCut),
    liveTail: displayed.slice(lastSafeCut),
    tailStart: lastSafeCut,
  }
}

export function StreamingText({ text, isDone, partId }: StreamingTextProps) {
  // Track how many characters of `text` are visible. Storing a length
  // (instead of a sliced string snapshot) guarantees every render is
  // a prefix of the *current* text: a replaced/shrunk buffer can never
  // leave stale characters on screen, and growing text never drops or
  // duplicates a character.
  const [shownLen, setShownLen] = useState(0)
  const rafRef = useRef<number>(0)
  const lastLenRef = useRef(0)
  const prevTextRef = useRef('')
  const prevPartIdRef = useRef<string | undefined>(partId)

  useEffect(() => {
    if (isDone) {
      // Snap to final on done. Skip the paced reveal.
      setShownLen(text.length)
      lastLenRef.current = text.length
      prevTextRef.current = text
      prevPartIdRef.current = partId
      return
    }

    // Content replaced (different part, or buffer no longer extends the
    // previous snapshot): restart from 0 instead of showing a stale
    // prefix that no longer matches.
    const prevText = prevTextRef.current
    if (partId !== prevPartIdRef.current || !text.startsWith(prevText)) {
      lastLenRef.current = 0
      setShownLen(0)
    }
    prevTextRef.current = text
    prevPartIdRef.current = partId

    const tick = () => {
      const target = effectiveTarget(text)
      const current = Math.min(lastLenRef.current, target)
      const newLen = nextRevealLen(text, current)
      if (newLen !== current) {
        setShownLen(newLen)
        lastLenRef.current = newLen
      }
      // Stop when caught up, or when no boundary is available yet
      // (a lone surrogate / incomplete grapheme at the end waits for
      // the next text prop update instead of spinning rAF forever).
      if (newLen > current && newLen < target) {
        rafRef.current = requestAnimationFrame(tick)
      }
    }

    rafRef.current = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(rafRef.current)
  }, [text, isDone, partId])

  // If the incoming text is no longer an extension of what we rendered
  // before (part swap / buffer replacement), render nothing for this
  // pass and let the effect restart the reveal — avoids one frame of
  // stale new-prefix text before the reset effect runs.
  const isContinuation =
    prevPartIdRef.current === partId && text.startsWith(prevTextRef.current)
  const safeLen = isContinuation ? Math.min(shownLen, text.length) : 0
  const isStreaming = !isDone && safeLen < text.length

  // When done, always show the complete final text (even before the
  // effect runs). During streaming, show exactly the revealed prefix.
  const finalText = isDone ? text : text.slice(0, safeLen)

  const { stablePrefix, liveTail, tailStart } = splitStableTail(finalText)
  const prefixCacheKey = partId
    ? `prefix-${partId}-${stablePrefix.length}`
    : stablePrefix.length
  // Include tailStart: moving the cut across a blank line can leave the
  // new tail with the same length as the previous tail but different
  // content (e.g. "A段\n" → "B段\n"). The MarkdownRenderer comparator
  // also compares content, so a key collision can never show stale text.
  const tailCacheKey = partId
    ? `tail-${partId}-${tailStart}-${liveTail.length}`
    : `tail-${tailStart}-${liveTail.length}`

  return (
    <div
      className="relative rounded-lg transition-shadow duration-500"
      style={
        isStreaming
          ? {
              boxShadow:
                '0 0 24px -4px rgb(var(--glow-stream-color) / 0.12), 0 0 8px -2px rgb(var(--glow-stream-color) / 0.06)',
            }
          : undefined
      }
    >
      {isDone ? (
        // Final snapshot: one MarkdownRenderer over the whole text so the
        // result is structurally identical to one-shot rendering.
        <MarkdownRenderer
          content={finalText}
          streaming={false}
          cacheKey={partId ? `done-${partId}-${finalText.length}` : `done-${finalText.length}`}
        />
      ) : (
        <>
          {/* Stable prefix — memoised by content/key, always rendered in
              streaming mode (plain pre, no mid-stream Prism jump). */}
          {stablePrefix && (
            <MarkdownRenderer
              content={stablePrefix}
              streaming
              cacheKey={prefixCacheKey}
            />
          )}
          {/* Live tail — re-renders per frame so the cursor chases. */}
          {liveTail && (
            <MarkdownRenderer
              content={liveTail}
              streaming
              cacheKey={tailCacheKey}
            />
          )}
          {isStreaming && (
            <span
              className="streaming-cursor ml-0.5"
              aria-label="streaming"
            />
          )}
        </>
      )}
    </div>
  )
}

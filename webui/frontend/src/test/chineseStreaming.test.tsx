/**
 * 批 5：中文流式渐进显示回归测试。
 *
 * 锁住三件事：
 * 1. 纯中文（无空格/换行/标点）在流式期间必须逐步可见 —— 不能像批 4 之前
 *    那样被 smoothBuffer 扣在 tail 里等到结束才一次性出现。
 * 2. 每个中间帧的可见文本都是最终文本的前缀，长度单调不减：不丢字、不重复、
 *    不回退闪烁（文本替换/缩容时重置而不是残留旧前缀）。
 * 3. 流式结束后的最终文本与一次性静态渲染完全一致（含 Markdown）。
 */
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest'
import { render, act } from '@testing-library/react'
import { StreamingText } from '../components/chat/StreamingText'
import { MarkdownRenderer } from '../components/chat/MarkdownRenderer'
import { AssistantMessage } from '../components/chat/AssistantMessage'
import { useChatStore, type Message } from '../stores/chat'
import { useSystemStore } from '../stores/system'
import { applyUiConfig } from '../config/uiConfig'

/** Deterministic rAF queue so tests can step frames one by one. */
let frameId = 1
let frames = new Map<number, FrameRequestCallback>()
let rafSpy: { mockRestore: () => void } | null = null
let cafSpy: { mockRestore: () => void } | null = null

function flushFrame() {
  const pending = Array.from(frames.entries())
  frames = new Map()
  act(() => {
    for (const [, cb] of pending) cb(0)
  })
}

function flushFrames(max = 400) {
  let n = 0
  while (frames.size > 0 && n < max) {
    flushFrame()
    n++
  }
}

beforeEach(() => {
  frames = new Map()
  frameId = 1
  rafSpy = vi
    .spyOn(window, 'requestAnimationFrame')
    .mockImplementation(((cb: FrameRequestCallback) => {
      const id = frameId++
      frames.set(id, cb)
      return id
    }) as unknown as typeof window.requestAnimationFrame)
  cafSpy = vi
    .spyOn(window, 'cancelAnimationFrame')
    .mockImplementation(((id: number) => {
      frames.delete(id)
    }) as unknown as typeof window.cancelAnimationFrame)
  useChatStore.setState({ partTextAccumDelta: {} })
  useSystemStore.setState({
    llm: { provider: '', model: '', configured: false, max_retries: 3 },
  })
  applyUiConfig({})
})

afterEach(() => {
  rafSpy?.mockRestore()
  cafSpy?.mockRestore()
  rafSpy = null
  cafSpy = null
  applyUiConfig({})
})

function makeStreamingMessage(text: string, isStreaming: boolean): Message {
  return {
    id: 'm1',
    session_id: 's1',
    role: 'assistant',
    parts: [{ type: 'text', id: 't1', text, isStreaming }],
    created_at: 1700000000,
    metadata: {},
  } as Message
}

describe('StreamingText — 中文渐进显示与防闪烁', () => {
  it('reveals pure Chinese progressively (no whitespace/punctuation needed) and never drops or duplicates', () => {
    const full = '中文流式输出测试我们逐字显示不能丢字也不能重复出现更不能闪烁'
    const { container, rerender } = render(
      <StreamingText text="" isDone={false} partId="p1" />,
    )
    const snapshots: string[] = []
    const record = () => {
      snapshots.push(container.textContent ?? '')
    }

    // A 24-char burst (e.g. non-streaming flush): must reveal incrementally,
    // not jump to full in the first frame.
    const firstBurst = full.slice(0, 24)
    rerender(<StreamingText text={firstBurst} isDone={false} partId="p1" />)
    for (let i = 0; i < 6; i++) {
      flushFrame()
      record()
    }
    const firstNonEmpty = snapshots.find((s) => s.length > 0)
    expect(firstNonEmpty).toBeTruthy()
    expect(firstNonEmpty!.length).toBeLessThan(firstBurst.length)
    expect(snapshots.some((s) => s.length > 2 && s.length < firstBurst.length)).toBe(true)

    // Remaining chunks arrive 2-3 chars at a time while frames continue.
    for (let end = 24 + 3; end <= full.length; end += 3) {
      const raw = full.slice(0, Math.min(end, full.length))
      rerender(<StreamingText text={raw} isDone={false} partId="p1" />)
      flushFrame()
      record()
    }
    // Flush remaining paced frames.
    flushFrames()
    record()

    // Every snapshot must be a prefix of the final string, monotonic in length.
    let prevLen = 0
    for (const s of snapshots) {
      expect(full.startsWith(s)).toBe(true)
      expect(s.length).toBeGreaterThanOrEqual(prevLen)
      prevLen = s.length
    }
    expect(prevLen).toBeGreaterThan(0)

    // Snapshot after done shows the full final text with no loss/duplication.
    rerender(<StreamingText text={full} isDone partId="p1" />)
    expect(container.textContent).toBe(full)
  })

  it('resets instead of showing a stale prefix when text is replaced', () => {
    const first = '旧的一段内容'
    const second = '新的中文内容需要重新动画显示'
    const { container, rerender } = render(
      <StreamingText text={first} isDone={false} partId="p1" />,
    )
    flushFrames()
    expect(container.textContent).toBe(first)

    rerender(<StreamingText text={second} isDone={false} partId="p2" />)
    // Immediately after switch the old text must be gone (never flashes stale chars).
    expect(container.textContent ?? '').toBe('')
    const snaps: string[] = []
    let guard = 0
    while (frames.size > 0 && guard++ < 100) {
      flushFrame()
      snaps.push(container.textContent ?? '')
    }
    for (const s of snaps) {
      expect(second.startsWith(s)).toBe(true)
      expect(s.includes('旧')).toBe(false)
    }
    expect(container.textContent).toBe(second)
  })

  it('final streamed output equals one-shot MarkdownRenderer output', () => {
    const full = '**结论**：中文流式渲染完成。\n\n- 第一项\n- 第二项'
    const { container, rerender } = render(
      <StreamingText text="" isDone={false} partId="p9" />,
    )
    let raw = ''
    for (const ch of full) {
      raw += ch
      rerender(<StreamingText text={raw} isDone={false} partId="p9" />)
      if (frames.size > 0) flushFrame()
    }
    flushFrames()
    rerender(<StreamingText text={full} isDone partId="p9" />)
    const streamedText = container.textContent

    const { container: oneShot } = render(<MarkdownRenderer content={full} />)
    expect(streamedText).toBe(oneShot.textContent)
  })
})

describe('AssistantMessage — 中文流式（smoothBuffer 集成）', () => {
  it('shows pure Chinese while still streaming and matches static render after done', () => {
    const full = '中文流式输出测试：我们逐字显示，不能丢字，也不能重复出现，更不能闪烁。'
    const { container, rerender } = render(
      <AssistantMessage message={makeStreamingMessage('', true)} isStreaming layout="bubble" />,
    )
    const bubbleText = () =>
      container.querySelector('[data-testid="assistant-bubble"]')?.textContent ?? ''

    // Pure Chinese without spaces/punctuation must be visible while streaming.
    const firstChunk = full.slice(0, 24)
    act(() => {
      useChatStore.setState({ partTextAccumDelta: { t1: firstChunk } })
    })
    rerender(
      <AssistantMessage message={makeStreamingMessage(firstChunk, true)} isStreaming layout="bubble" />,
    )
    flushFrames()
    const shown = bubbleText()
    expect(shown.length).toBeGreaterThan(0)
    expect(full.startsWith(shown)).toBe(true)

    // Stream remainder in chunks; snapshot each frame: always a prefix of full.
    const snapshots: string[] = [shown]
    for (let end = 27; end <= full.length; end += 3) {
      const raw = full.slice(0, Math.min(end, full.length))
      act(() => {
        useChatStore.setState({ partTextAccumDelta: { t1: raw } })
      })
      rerender(
        <AssistantMessage message={makeStreamingMessage(raw, true)} isStreaming layout="bubble" />,
      )
      let guard = 0
      while (frames.size > 0 && guard++ < 20) {
        flushFrame()
        snapshots.push(bubbleText())
      }
    }
    let prevLen = 0
    for (const s of snapshots) {
      expect(full.startsWith(s)).toBe(true)
      expect(s.length).toBeGreaterThanOrEqual(prevLen)
      prevLen = s.length
    }

    // text.ended: authoritative final text, streaming flag off, buffer cleared.
    act(() => {
      useChatStore.setState({ partTextAccumDelta: {} })
    })
    rerender(
      <AssistantMessage message={makeStreamingMessage(full, false)} isStreaming={false} layout="bubble" />,
    )
    flushFrames()
    const streamedFinal = bubbleText()
    expect(streamedFinal).toBe(full)

    // One-shot static render of the same message must produce identical text.
    const { container: staticContainer } = render(
      <AssistantMessage message={makeStreamingMessage(full, false)} layout="bubble" />,
    )
    expect(staticContainer.querySelector('[data-testid="assistant-bubble"]')?.textContent).toBe(streamedFinal)
  })

  it('never renders a repeated character while streaming a long Chinese sentence', () => {
    const full = '春江潮水连海平海上明月共潮生滟滟随波千万里何处春江无月明江流宛转绕芳甸月照花林皆似霰'
    const { container, rerender } = render(
      <AssistantMessage message={makeStreamingMessage('', true)} isStreaming layout="bubble" />,
    )
    const bubbleText = () =>
      container.querySelector('[data-testid="assistant-bubble"]')?.textContent ?? ''
    const seen: string[] = []
    for (let i = 1; i <= full.length; i += 2) {
      const raw = full.slice(0, i)
      act(() => {
        useChatStore.setState({ partTextAccumDelta: { t1: raw } })
      })
      rerender(
        <AssistantMessage message={makeStreamingMessage(raw, true)} isStreaming layout="bubble" />,
      )
      while (frames.size > 0) {
        flushFrame()
        seen.push(bubbleText())
      }
    }
    for (const s of seen) {
      expect(full.startsWith(s)).toBe(true)
      // No duplicated adjacent pair that isn't in the source at that position.
      expect(s).toBe(full.slice(0, s.length))
    }
  })
})

function compact(s: string): string {
  return s.replace(/\s+/g, '')
}

describe('批 5 返工：tail 同长不同内容 / Markdown memo / 字素边界', () => {
  it('MarkdownRenderer re-renders when content changes even if cacheKey is identical', () => {
    const { container, rerender } = render(
      <MarkdownRenderer content={'A段\n'} streaming cacheKey="tail-p1-3" />,
    )
    expect(container.textContent).toContain('A段')
    rerender(<MarkdownRenderer content={'B段\n'} streaming cacheKey="tail-p1-3" />)
    expect(container.textContent).toContain('B段')
    expect(container.textContent).not.toContain('A段')
  })

  it('does not keep a stale tail when the blank-line cut moves across same-length tails (A段\\n -> B段\\n)', () => {
    const before = '首先给出结论。\n\nA段\n'
    const after = '首先给出结论。\n\nA段\n\nB段\n'
    const full = '首先给出结论。\n\nA段\n\nB段\n\nC段，接着展开更多说明文字然后收尾。'
    const { container, rerender } = render(
      <StreamingText text="" isDone={false} partId="p1" />,
    )
    const snapshots: string[] = []
    rerender(<StreamingText text={before} isDone={false} partId="p1" />)
    flushFrames()
    snapshots.push(compact(container.textContent ?? ''))

    // Old tail "A段\n" and new tail "B段\n" both have length 3 while the
    // stable prefix grows by one block. A key-only memo skipped the redraw
    // and showed "…A段\n\n" + stale "A段\n" (duplicate A, missing B).
    rerender(<StreamingText text={after} isDone={false} partId="p1" />)
    let guard = 0
    while (frames.size > 0 && guard++ < 50) {
      flushFrame()
      snapshots.push(compact(container.textContent ?? ''))
    }
    snapshots.push(compact(container.textContent ?? ''))

    for (const s of snapshots) {
      expect(compact(full).startsWith(s)).toBe(true)
    }
    expect(snapshots.some((s) => s.includes('A段A段'))).toBe(false)

    // Full document then done: identical to one-shot rendering.
    rerender(<StreamingText text={full} isDone={false} partId="p1" />)
    flushFrames()
    rerender(<StreamingText text={full} isDone partId="p1" />)
    expect(compact(container.textContent ?? '')).toBe(compact(full))
  })

  it('never splits grapheme clusters (ZWJ, skin tone, combining mark, flag)', () => {
    const clusters = [
      '开', '始', '👨‍👩‍👧‍👦', '家', '庭', '👍🏽', '点', '赞', 'e\u0301',
      '组', '合', '字', '🇨🇳', '旗', '帜', '结', '尾',
    ]
    const full = clusters.join('')
    const validPrefixes = new Set<string>([''])
    let acc = ''
    for (const c of clusters) {
      acc += c
      validPrefixes.add(acc)
    }
    const { container, rerender } = render(
      <StreamingText text="" isDone={false} partId="p-emoji" />,
    )
    const snapshots: string[] = []
    rerender(<StreamingText text={full} isDone={false} partId="p-emoji" />)
    let guard = 0
    while (frames.size > 0 && guard++ < 200) {
      flushFrame()
      snapshots.push(container.textContent ?? '')
    }
    expect(snapshots.some((s) => s.length > 0 && s !== full)).toBe(true)
    for (const s of snapshots) {
      expect(validPrefixes.has(s), 'snapshot cut inside a grapheme cluster: ' + JSON.stringify(s)).toBe(true)
    }
    rerender(<StreamingText text={full} isDone partId="p-emoji" />)
    expect(container.textContent).toBe(full)
  })

  it('holds back a lone trailing high surrogate until its low surrogate arrives', () => {
    const base = '前缀'
    const emoji = '😀'
    const partial = base + emoji[0]
    const full = base + emoji + '结尾'
    const { container, rerender } = render(
      <StreamingText text="" isDone={false} partId="p-sur" />,
    )
    rerender(<StreamingText text={partial} isDone={false} partId="p-sur" />)
    flushFrames()
    expect(container.textContent).toBe(base)
    expect(container.textContent).not.toContain('\uFFFD')
    rerender(<StreamingText text={full} isDone={false} partId="p-sur" />)
    flushFrames()
    expect(container.textContent).toBe(full)
  })
})

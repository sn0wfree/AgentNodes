/**
 * 批 5 返工：流式中段 Markdown 结构不被切坏。
 *
 * 每个前缀都把 StreamingText 揭示完后的 DOM 结构与一次性
 * MarkdownRenderer(streaming=true) 的结构比对：fenced code（含空行 /
 * 无空行结尾）、松散有序/无序列表、引用块。另断言未闭合 fence 内不切、流式
 * 代码块不提前高亮、结束态与一次性静态渲染一致。
 */
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest'
import { render, act } from '@testing-library/react'
import { StreamingText } from '../components/chat/StreamingText'
import { MarkdownRenderer } from '../components/chat/MarkdownRenderer'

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
})

afterEach(() => {
  rafSpy?.mockRestore()
  cafSpy?.mockRestore()
  rafSpy = null
  cafSpy = null
})

function domSignature(node: Node): string {
  if (node.nodeType === Node.TEXT_NODE) {
    const text = node.textContent ?? ''
    if (!text.trim()) return ''
    return '#' + text
  }
  if (node.nodeType !== Node.ELEMENT_NODE) return ''
  const el = node as Element
  const cls = el.getAttribute('class')
  const children = Array.from(el.childNodes).map(domSignature).join('')
  return el.tagName.toLowerCase() + (cls ? '.' + cls : '') + '{' + children + '}'
}

function nodesSignature(nodes: ArrayLike<Node>): string {
  return Array.from(nodes).map(domSignature).join('')
}

function streamingSignature(container: HTMLElement): string {
  const root = container.firstElementChild
  if (!root) return ''
  return nodesSignature(root.childNodes)
}

function reveal(content: string) {
  const result = render(<StreamingText text="" isDone={false} partId="s1" />)
  result.rerender(<StreamingText text={content} isDone={false} partId="s1" />)
  flushFrames()
  return result
}

function expectPrefixMatchesOneShot(prefix: string) {
  const streamed = reveal(prefix)
  const streamedSig = streamingSignature(streamed.container)
  const streamedText = streamed.container.textContent ?? ''
  streamed.unmount()

  const oneShot = render(<MarkdownRenderer content={prefix} streaming />)
  const oneShotSig = nodesSignature(oneShot.container.childNodes)
  const oneShotText = oneShot.container.textContent ?? ''
  oneShot.unmount()

  expect(streamedSig, 'DOM structure differs at prefix: ' + JSON.stringify(prefix)).toBe(oneShotSig)
  // Separate markdown roots don't emit the whitespace-only newline text node
  // between top-level blocks that a single root emits; compare visible text
  // ignoring inter-block whitespace (structure equality is asserted above).
  expect(
    streamedText.replace(/\s+/g, ''),
    'text differs at prefix: ' + JSON.stringify(prefix),
  ).toBe(oneShotText.replace(/\s+/g, ''))
}

describe('批 5 返工：Markdown 结构感知切分', () => {
  it('fenced code block containing a blank line stays one code block (no unclosed-fence split)', () => {
    const full = '```python\na = 1\n\nb = 2\n```\n\n结尾段落'
    // Every prefix while the fence is open / closed matches one-shot.
    for (let len = 1; len <= full.length; len++) {
      expectPrefixMatchesOneShot(full.slice(0, len))
    }
    const mid = reveal('```python\na = 1\n\nb = 2')
    // react-markdown wraps the custom CodeBlock in an outer <pre>; the
    // inner plain <pre> is the single code block holding the whole fence.
    const innerPre = mid.container.querySelector('pre pre')
    expect(innerPre).toBeTruthy()
    expect(innerPre?.textContent).toContain('a = 1')
    expect(innerPre?.textContent).toContain('b = 2')
    expect(mid.container.querySelectorAll('pre pre')).toHaveLength(1)
    expect(mid.container.textContent).not.toContain('```')
    // No paragraph holding the rest of the code outside the code block.
    expect(mid.container.querySelector('p')).toBeNull()
    mid.unmount()
  })

  it('completed fenced code block stays plain pre while streaming (no mid-stream Prism color jump)', () => {
    const text = '```js\nconst a = 1\n```\n\n下一段'
    const r = reveal(text)
    // Code block was moved into stablePrefix by the blank-line cut, but
    // streaming mode still renders it as plain <pre> (no highlight spans).
    expect(r.container.querySelector('pre')).toBeTruthy()
    // react-markdown wraps the custom CodeBlock in an outer <pre>; the
    // inner plain <pre> from streaming CodeBlock must contain no Prism spans.
    expect(r.container.querySelectorAll('pre pre span')).toHaveLength(0)
    const sig = streamingSignature(r.container)
    r.unmount()
    const oneShot = render(<MarkdownRenderer content={text} streaming />)
    expect(sig).toBe(nodesSignature(oneShot.container.childNodes))
    oneShot.unmount()
  })

  it('loose unordered list stays one <ul> (never split at blank lines between items)', () => {
    const full = '- a\n\n- b\n\n- c'
    for (const len of [3, 4, 6, 7, 8, 10, 11, 12, full.length]) {
      expectPrefixMatchesOneShot(full.slice(0, len))
    }
    const r = reveal(full)
    expect(r.container.querySelectorAll('ul')).toHaveLength(1)
    expect(r.container.querySelectorAll('li')).toHaveLength(3)
    r.unmount()

    const withTail = '- a\n\n- b\n\n- c\n\n结尾'
    const r2 = reveal(withTail)
    expect(r2.container.querySelectorAll('ul')).toHaveLength(1)
    expect(r2.container.querySelectorAll('li')).toHaveLength(3)
    expect(r2.container.textContent).toContain('结尾')
    const sig2 = streamingSignature(r2.container)
    r2.unmount()
    const one = render(<MarkdownRenderer content={withTail} streaming />)
    expect(sig2).toBe(nodesSignature(one.container.childNodes))
    one.unmount()
  })

  it('loose ordered list stays one <ol> with all items (numbering not reset mid-stream)', () => {
    const full = '1. a\n\n1. b\n\n1. c'
    for (const len of [4, 5, 7, 8, 9, 12, 14, full.length]) {
      expectPrefixMatchesOneShot(full.slice(0, len))
    }
    const r = reveal(full)
    expect(r.container.querySelectorAll('ol')).toHaveLength(1)
    expect(r.container.querySelectorAll('li')).toHaveLength(3)
    r.unmount()

    const withTail = '1. a\n\n1. b\n\n1. c\n\n结尾'
    const r2 = reveal(withTail)
    expect(r2.container.querySelectorAll('ol')).toHaveLength(1)
    expect(r2.container.querySelectorAll('ol')[0]?.querySelectorAll('li')).toHaveLength(3)
    const sig2 = streamingSignature(r2.container)
    r2.unmount()
    const one = render(<MarkdownRenderer content={withTail} streaming />)
    expect(sig2).toBe(nodesSignature(one.container.childNodes))
    one.unmount()
  })

  it('blockquote with multiple paragraphs stays one blockquote during streaming', () => {
    const quoted = '> 第一段\n>\n> 第二段'
    for (const len of [2, 4, 6, 8, 10, quoted.length]) {
      expectPrefixMatchesOneShot(quoted.slice(0, len))
    }
    const r = reveal(quoted)
    expect(r.container.querySelectorAll('blockquote')).toHaveLength(1)
    expect(r.container.querySelector('blockquote')?.textContent).toContain('第一段')
    expect(r.container.querySelector('blockquote')?.textContent).toContain('第二段')
    r.unmount()

    const withTail = '> 第一段\n>\n> 第二段\n\n普通段落'
    for (const len of [quoted.length + 2, withTail.length]) {
      expectPrefixMatchesOneShot(withTail.slice(0, len))
    }
    const r2 = reveal(withTail)
    expect(r2.container.querySelectorAll('blockquote')).toHaveLength(1)
    r2.unmount()
  })

  it('two quote paragraphs separated by blank line are not cut apart', () => {
    const twoQuotes = '> 引用一\n\n> 引用二\n\n普通段落'
    for (const len of [3, 6, 8, 10, 12, 16, twoQuotes.length]) {
      expectPrefixMatchesOneShot(twoQuotes.slice(0, len))
    }
  })

  it('ordered list item with a 3-space indented fenced code block stays one <ol> (no numbering reset)', () => {
    const doc = '1. 项一\n   ```js\n   x\n   ```\n\n2. 项二'
    for (let len = 1; len <= doc.length; len++) {
      expectPrefixMatchesOneShot(doc.slice(0, len))
    }
    const r = reveal(doc)
    expect(r.container.querySelectorAll('ol')).toHaveLength(1)
    expect(r.container.querySelectorAll('ul')).toHaveLength(0)
    expect(r.container.querySelectorAll('ol')[0]?.querySelectorAll('li')).toHaveLength(2)
    expect(r.container.querySelectorAll('li')[1]?.textContent).toContain('项二')
    expect(r.container.querySelectorAll('ol')[1]).toBeUndefined()
    r.unmount()
  })

  it('unordered list item with a 2-space indented fenced code block stays one <ul>, including blank lines inside the fence', () => {
    const docs = [
      '- 项一\n  ```js\n  x\n  ```\n\n- 项二',
      '- 项一\n  ```js\n  a\n\n  b\n  ```\n\n- 项二',
    ]
    for (const doc of docs) {
      for (let len = 1; len <= doc.length; len++) {
        expectPrefixMatchesOneShot(doc.slice(0, len))
      }
      const r = reveal(doc)
      expect(r.container.querySelectorAll('ul')).toHaveLength(1)
      expect(r.container.querySelectorAll('ol')).toHaveLength(0)
      expect(r.container.querySelectorAll('ul')[0]?.querySelectorAll('li')).toHaveLength(2)
      expect(r.container.querySelectorAll('li')[1]?.textContent).toContain('项二')
      r.unmount()
    }
  })

  it('list continuation after a multi-paragraph fenced code block stays inside the <li>', () => {
    const doc = '- 步骤\n\n  ```bash\n  echo hi\n\n  echo bye\n  ```\n\n  继续说明'
    for (let len = 1; len <= doc.length; len++) {
      expectPrefixMatchesOneShot(doc.slice(0, len))
    }
    const r = reveal(doc)
    expect(r.container.querySelectorAll('ul')).toHaveLength(1)
    expect(r.container.querySelectorAll('ul')[0]?.querySelectorAll('li')).toHaveLength(1)
    const li = r.container.querySelector('li')
    expect(li?.textContent).toContain('步骤')
    expect(li?.textContent).toContain('继续说明')
    expect(li?.querySelector('pre')).toBeTruthy()
    // No paragraph dropped outside the list item.
    const paragraphs = Array.from(r.container.querySelectorAll('p'))
    expect(paragraphs.length).toBeGreaterThan(0)
    for (const p of paragraphs) {
      expect(p.closest('li')).toBe(li)
    }
    r.unmount()
  })

  it('blockquote containing a fenced code block with blank quoted lines stays one blockquote', () => {
    const doc = '> 说明\n> ```js\n> x\n>\n> y\n> ```\n>\n> 结束\n\n尾段'
    for (let len = 1; len <= doc.length; len++) {
      expectPrefixMatchesOneShot(doc.slice(0, len))
    }
    const r = reveal(doc)
    expect(r.container.querySelectorAll('blockquote')).toHaveLength(1)
    expect(r.container.querySelector('blockquote pre')).toBeTruthy()
    expect(r.container.querySelector('blockquote')?.textContent).toContain('结束')
    r.unmount()
  })

  it('final done state equals one-shot static rendering for code block and lists', () => {
    const docs = [
      '```python\na = 1\n\nb = 2\n```\n\n结尾',
      '- a\n\n- b\n\n- c\n\n结尾',
      '1. a\n\n1. b\n\n1. c\n\n结尾',
      '> 第一段\n>\n> 第二段\n\n普通段落',
    ]
    for (const doc of docs) {
      const r = reveal(doc)
      r.rerender(<StreamingText text={doc} isDone partId="s1" />)
      const finalText = r.container.textContent
      const finalSig = streamingSignature(r.container)
      r.unmount()
      const oneShot = render(<MarkdownRenderer content={doc} />)
      expect(finalText).toBe(oneShot.container.textContent)
      expect(finalSig).toBe(nodesSignature(oneShot.container.childNodes))
      oneShot.unmount()
    }
  })
})

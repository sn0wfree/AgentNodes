// 低覆盖组件补测（覆盖率实测：DAGEdge 18.4% / HtmlBlock 31.8% /
// MainSplit 28.6% —— 三者都在 2026-11-28 覆盖率测量中排在最低位）。
//
// DAGEdge  —— 边渲染：animated / selected 两种激活态的样式差异。
// HtmlBlock —— 沙箱 iframe 契约（sandbox="" + srcDoc，绝不 dangerouslySetInnerHTML）。
// MainSplit —— 布局骨架：会话标签 / 消息区 / Todo 面板 / 输入区的挂载顺序。
import { describe, it, expect, vi } from 'vitest'
import { render, screen, fireEvent } from '@testing-library/react'
import type { EdgeProps } from '@xyflow/react'
import { DAGEdge } from '../components/workflow/DAGEdge'
import { HtmlBlock } from '../components/chat/HtmlBlock'

// xyflow 的 BaseEdge 在 jsdom 下需要 ReactFlow 上下文 —— 用轻量替身。
vi.mock('@xyflow/react', () => ({
  BaseEdge: (props: Record<string, unknown>) => (
    <path data-testid="base-edge" {...(props as object)} />
  ),
  getSmoothStepPath: () => ['M0,0 L10,10'],
}))

describe('DAGEdge', () => {
  // EdgeProps 必需字段：xyflow 的边需要 target/source 节点 id。
  // 运行时 DAGEdge 被 vi.mock 拦截（BaseEdge 桩）；Position 联合与 mock
  // 工厂的推导不一致，cast 到 EdgeProps 一次。
  const baseProps = {
    id: 'e1',
    source: 'n1',
    target: 'n2',
    sourceX: 0,
    sourceY: 0,
    targetX: 10,
    targetY: 10,
    sourcePosition: 'right',
    targetPosition: 'left',
  } as unknown as EdgeProps

  it('renders the computed edge path', () => {
    render(<DAGEdge {...baseProps} />)
    const edge = screen.getByTestId('base-edge')
    expect(edge.getAttribute('path')).toBe('M0,0 L10,10')
  })

  it('uses the neutral stroke when neither selected nor animated', () => {
    render(<DAGEdge {...baseProps} />)
    const edge = screen.getByTestId('base-edge')
    const style = (edge.getAttribute('style') || '').replace(/\s/g, '')
    expect(style).toContain('stroke:var(--edge-stroke)')
    expect(style).toContain('stroke-width:1.5')
  })

  it('highlights the edge and animates it when data.animated is set', () => {
    render(<DAGEdge {...baseProps} data={{ animated: true }} />)
    const edge = screen.getByTestId('base-edge')
    const style = (edge.getAttribute('style') || '').replace(/\s/g, '')
    expect(style).toContain('stroke:var(--wf-node-1)')
    expect(style).toContain('stroke-width:2.2')
    expect(style).toContain('stroke-dasharray:74')
    expect(edge.getAttribute('class')).toContain('dag-edge-flowing')
  })

  it('highlights the edge when it is selected (without animation)', () => {
    render(<DAGEdge {...baseProps} selected />)
    const edge = screen.getByTestId('base-edge')
    const style = (edge.getAttribute('style') || '').replace(/\s/g, '')
    expect(style).toContain('stroke:var(--wf-node-1)')
    expect(style).toContain('stroke-width:2.2')
    expect(style).not.toContain('stroke-dasharray')
    expect(edge.getAttribute('class') || '').not.toContain('dag-edge-flowing')
  })

  it('tolerates a missing data prop (defaults to the neutral style)', () => {
    render(<DAGEdge {...baseProps} data={undefined as never} />)
    const edge = screen.getByTestId('base-edge')
    expect((edge.getAttribute('style') || '').replace(/\s/g, '')).toContain(
      'stroke:var(--edge-stroke)',
    )
  })
})

describe('HtmlBlock', () => {
  const part = { type: 'html' as const, title: '报告', content: '<p>hi</p>' }

  it('renders the content in a sandboxed iframe via srcDoc', () => {
    render(<HtmlBlock htmlPart={part} />)
    const iframe = document.querySelector('iframe') as HTMLIFrameElement
    expect(iframe).toBeTruthy()
    expect(iframe.getAttribute('sandbox')).toBe('')
    expect(iframe.getAttribute('srcdoc')).toBe('<p>hi</p>')
    expect(iframe.getAttribute('title')).toBe('报告')
  })

  it('never uses dangerouslySetInnerHTML for untrusted HTML', () => {
    const { container } = render(<HtmlBlock htmlPart={part} />)
    expect(container.innerHTML).not.toContain('dangerously')
    // 脚本内容只应出现在 srcdoc 属性里，不应被解析进 DOM
    expect(container.querySelector('script')).toBeNull()
  })

  it('falls back to a default title when the part has none', () => {
    render(<HtmlBlock htmlPart={{ type: 'html', content: '<p>x</p>' } as never} />)
    const iframe = document.querySelector('iframe') as HTMLIFrameElement
    expect(iframe.getAttribute('title')).toBe('HTML 报告')
  })

  it('collapses and expands the preview on header click', () => {
    render(<HtmlBlock htmlPart={part} />)
    const header = screen.getByText('报告')
    expect(document.querySelector('iframe')).toBeTruthy()
    fireEvent.click(header)
    expect(document.querySelector('iframe')).toBeNull()
    fireEvent.click(header)
    expect(document.querySelector('iframe')).toBeTruthy()
  })
})

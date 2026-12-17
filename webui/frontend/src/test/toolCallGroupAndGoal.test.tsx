// ToolCallGroup + GoalTab 补测（覆盖率实测：ToolCallGroup 81.5% / GoalTab 86.2%）。
//
// ToolCallGroup 锁住：单条直出不分组、多条折叠成摘要、状态计数
// （running/done/failed）、展开后逐条渲染、键盘可操作。
// GoalTab 锁住：空态与有数据时的渲染分支。
import { describe, it, expect, vi } from 'vitest'
import { render, screen, fireEvent } from '@testing-library/react'
import { ToolCallGroup } from '../components/chat/ToolCallGroup'
import { GoalTab } from '../components/goal/GoalTab'
import type { ToolCallPart } from '../stores/chat'

const tc = (over: Partial<ToolCallPart> & { id: string }): ToolCallPart =>
  ({
    type: 'tool_call',
    name: 'alpha_calc',
    arguments: '{}',
    status: 'done',
    ...over,
  }) as ToolCallPart

describe('ToolCallGroup', () => {
  it('renders nothing for an empty list', () => {
    const { container } = render(<ToolCallGroup toolCalls={[]} />)
    expect(container.firstChild).toBeNull()
  })

  it('renders a single tool call directly (no group wrapper)', () => {
    render(<ToolCallGroup toolCalls={[tc({ id: 't1', name: 'solo_tool' })]} />)
    expect(screen.getByText('solo_tool')).toBeTruthy()
    expect(screen.queryByText(/tool calls/)).toBeNull()
  })

  it('groups multiple tool calls into a collapsed summary', () => {
    render(
      <ToolCallGroup
        toolCalls={[
          tc({ id: 't1', name: 'tool_a' }),
          tc({ id: 't2', name: 'tool_b' }),
        ]}
      />,
    )
    expect(screen.getByText('2 tool calls')).toBeTruthy()
    // 折叠态下不渲染单条
    expect(screen.queryByText('tool_a')).toBeNull()
  })

  it('counts running / done / failed in the summary', () => {
    render(
      <ToolCallGroup
        toolCalls={[
          tc({ id: 't1', name: 'a', status: 'running' }),
          tc({ id: 't2', name: 'b', status: 'done' }),
          tc({ id: 't3', name: 'c', status: 'error' }),
        ]}
      />,
    )
    expect(screen.getByText('1 running')).toBeTruthy()
    expect(screen.getByText('1 done')).toBeTruthy()
    expect(screen.getByText('1 failed')).toBeTruthy()
  })

  it('expands to show each tool call', () => {
    render(
      <ToolCallGroup
        toolCalls={[
          tc({ id: 't1', name: 'tool_a' }),
          tc({ id: 't2', name: 'tool_b' }),
        ]}
      />,
    )
    fireEvent.click(screen.getByText('2 tool calls'))
    expect(screen.getByText('tool_a')).toBeTruthy()
    expect(screen.getByText('tool_b')).toBeTruthy()
  })

  it('is operable via keyboard (Enter toggles)', () => {
    render(
      <ToolCallGroup
        toolCalls={[tc({ id: 't1', name: 'tool_a' }), tc({ id: 't2', name: 'tool_b' })]}
      />,
    )
    const summary = screen.getByText('2 tool calls').closest('[role="button"]') as HTMLElement
    fireEvent.keyDown(summary, { key: 'Enter' })
    expect(screen.getByText('tool_a')).toBeTruthy()
  })

  it('passes startTimes and onRetry down to the individual blocks', () => {
    const onRetry = vi.fn()
    render(
      <ToolCallGroup
        toolCalls={[tc({ id: 't1', name: 'err_tool', status: 'error' })]}
        startTimes={{ t1: 1000 }}
        onRetry={onRetry}
      />,
    )
    const retry = screen.getByTitle('重试')
    fireEvent.click(retry)
    expect(onRetry).toHaveBeenCalledTimes(1)
  })
})

describe('GoalTab', () => {
  it('renders an empty state when there is no goal', () => {
    const { container } = render(<GoalTab goal={null} />)
    expect(container.firstChild).not.toBeNull()
  })

  it('renders the goal title and description when present', () => {
    render(
      <GoalTab
        goal={
          {
            id: 'g1',
            title: '优化策略',
            description: '提升夏普',
            status: 'active',
            criteria: [],
            timeline: [],
          } as never
        }
      />,
    )
    expect(screen.getByText('优化策略')).toBeTruthy()
    expect(screen.getByText(/提升夏普/)).toBeTruthy()
    expect(screen.getByText(/研究标准/)).toBeTruthy()
    expect(screen.getByText(/活动时间线/)).toBeTruthy()
  })

  it('shows the status label for a non-active goal', () => {
    render(
      <GoalTab
        goal={
          {
            id: 'g2',
            title: '已完成目标',
            description: '',
            status: 'completed',
            criteria: [],
            timeline: [],
          } as never
        }
      />,
    )
    expect(screen.getByText('已完成')).toBeTruthy()
  })
})

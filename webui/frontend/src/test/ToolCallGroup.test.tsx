import { describe, it, expect, afterEach } from 'vitest'
import { render, screen } from '@testing-library/react'
import { ToolCallGroup } from '../components/chat/ToolCallGroup'
import type { ToolCallPart } from '../stores/chat'
import { useLayoutStore } from '../stores/layout'
import { useChatStore } from '../stores/chat'
import { applyUiConfig } from '../config/uiConfig'

const mockToolCall = (id: string, status: ToolCallPart['status']): ToolCallPart => ({
  type: 'tool_call',
  id,
  name: `tool_${id}`,
  arguments: '{"path":"/tmp/test.txt"}',
  status,
})

describe('ToolCallGroup', () => {
  it('renders single tool call directly without group header', () => {
    render(<ToolCallGroup toolCalls={[mockToolCall('1', 'done')]} />)
    // Single tool call should not show the "N tool calls" group header
    expect(screen.queryByText(/tool calls/)).not.toBeInTheDocument()
  })

  it('renders group header for multiple tool calls', () => {
    render(
      <ToolCallGroup
        toolCalls={[
          mockToolCall('1', 'done'),
          mockToolCall('2', 'done'),
          mockToolCall('3', 'running'),
        ]}
      />
    )
    // Group header should show count
    expect(screen.getByText(/3 tool calls/)).toBeInTheDocument()
  })

  it('returns null for empty tool calls', () => {
    const { container } = render(<ToolCallGroup toolCalls={[]} />)
    expect(container.firstChild).toBeNull()
  })

  it('shows summary stats for running/done/error counts', () => {
    render(
      <ToolCallGroup
        toolCalls={[
          mockToolCall('1', 'done'),
          mockToolCall('2', 'done'),
          mockToolCall('3', 'running'),
          mockToolCall('4', 'error'),
        ]}
      />
    )
    expect(screen.getByText('2 done')).toBeInTheDocument()
    expect(screen.getByText(/running/)).toBeInTheDocument()
    expect(screen.getByText('1 failed')).toBeInTheDocument()
  })
})
afterEach(() => {
  applyUiConfig({})
  useLayoutStore.setState({ density: 'comfortable' })
  useChatStore.setState({ pendingPermission: null })
})

describe('ToolCallGroup — 批 3 A-01 摘要/A-02 可见度', () => {
  it('summary line includes action breakdown and duration', () => {
    const calls: ToolCallPart[] = [
      { ...mockToolCall('1', 'done'), name: 'read_file', startedAt: 1000, endedAt: 1800 },
      { ...mockToolCall('2', 'done'), name: 'read_file', startedAt: 2000, endedAt: 2700 },
      { ...mockToolCall('3', 'done'), name: 'web_search', startedAt: 3000, endedAt: 3500 },
    ]
    render(<ToolCallGroup toolCalls={calls} />)
    expect(screen.getByText('3 tool calls')).toBeInTheDocument()
    expect(screen.getByTestId('tool-group-actions').textContent).toContain('read_file ×2, web_search')
    expect(screen.getByTestId('tool-group-duration').textContent).toContain('2.0s')
  })

  it('default-expands a group that contains a failed or pending call', () => {
    const failed = render(
      <ToolCallGroup toolCalls={[mockToolCall('1', 'done'), mockToolCall('2', 'error')]} />,
    )
    expect(failed.getByText('tool_1')).toBeInTheDocument()
    expect(failed.getByText('tool_2')).toBeInTheDocument()
    failed.unmount()

    const pending = render(
      <ToolCallGroup toolCalls={[mockToolCall('1', 'done'), mockToolCall('2', 'pending')]} />,
    )
    expect(pending.getByText('tool_2')).toBeInTheDocument()
  })

  it('default-expands when live pendingPermission matches a tool in the group', () => {
    useChatStore.setState({
      pendingPermission: {
        tool_call_id: '2',
        tool_name: 'tool_2',
        args: {},
        pattern: '',
        target: '',
      },
    })
    render(<ToolCallGroup toolCalls={[mockToolCall('1', 'done'), mockToolCall('2', 'running')]} />)
    expect(screen.getByText('tool_1')).toBeInTheDocument()
  })

  it('maps density: compact keeps collapsed, spacious (detailed) expands all', () => {
    useLayoutStore.getState().setDensity('compact')
    const compact = render(
      <ToolCallGroup toolCalls={[mockToolCall('1', 'done'), mockToolCall('2', 'done')]} />,
    )
    expect(compact.queryByText('tool_1')).toBeNull()
    compact.unmount()

    useLayoutStore.getState().setDensity('spacious')
    render(<ToolCallGroup toolCalls={[mockToolCall('1', 'done'), mockToolCall('2', 'done')]} />)
    expect(screen.getByText('tool_1')).toBeInTheDocument()
    expect(screen.getByText('tool_2')).toBeInTheDocument()
  })

  it('summaryLine=false falls back to showing each tool call directly', () => {
    applyUiConfig({ toolCalls: { summaryLine: false } })
    render(<ToolCallGroup toolCalls={[mockToolCall('1', 'done'), mockToolCall('2', 'done')]} />)
    expect(screen.queryByText('2 tool calls')).toBeNull()
    expect(screen.getByText('tool_1')).toBeInTheDocument()
    expect(screen.getByText('tool_2')).toBeInTheDocument()
  })
})

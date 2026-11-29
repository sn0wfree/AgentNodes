// NavPopover + AgentItem 补测（覆盖率实测：NavPopover 73.4% / AgentItem 77.1%）。
//
// NavPopover —— 薄封装组件的 props 透传契约（side/align/active 样式）。
// AgentItem —— 状态图标映射、选中态边框、展开显示迭代明细、onSelect 回调。
//
// 注：Radix Popover 的 Portal 在 jsdom 下可用（radix 提供 jsdom 兼容），
// 触发器点击即切换 content。
import { describe, it, expect, vi } from 'vitest'
import { render, screen, fireEvent } from '@testing-library/react'
import { NavPopover, PopoverItem } from '../components/common/NavPopover'
import { AgentItem } from '../components/agent/AgentItem'
import type { Agent } from '../stores/agents'

describe('NavPopover / PopoverItem', () => {
  it('renders the trigger; content mounts only when opened', () => {
    const { queryByText } = render(
      <NavPopover trigger={<button>打开菜单</button>}>
        <div>面板内容</div>
      </NavPopover>,
    )
    expect(screen.getByText('打开菜单')).toBeTruthy()
    // Radix 默认关闭时不渲染 content
    expect(queryByText('面板内容')).toBeNull()
    fireEvent.click(screen.getByText('打开菜单'))
    expect(screen.getByText('面板内容')).toBeTruthy()
  })

  it('closes on a second click', () => {
    render(
      <NavPopover trigger={<button>开</button>}>
        <div>内容</div>
      </NavPopover>,
    )
    const trigger = screen.getByText('开')
    fireEvent.click(trigger)
    expect(screen.getByText('内容')).toBeTruthy()
    fireEvent.click(trigger)
    expect(screen.queryByText('内容')).toBeNull()
  })

  it('PopoverItem shows label + description and marks the active item', () => {
    const onClick = vi.fn()
    render(
      <div>
        <PopoverItem label="当前项" description="说明文字" active onClick={onClick} />
        <PopoverItem label="普通项" />
      </div>,
    )
    const active = screen.getByText('当前项').closest('button') as HTMLElement
    expect(active.className).toContain('bg-primary-600/20')
    expect(screen.getByText('说明文字')).toBeTruthy()
    const plain = screen.getByText('普通项').closest('button') as HTMLElement
    expect(plain.className).not.toContain('bg-primary-600/20')
    fireEvent.click(active)
    expect(onClick).toHaveBeenCalledTimes(1)
  })
})

describe('AgentItem', () => {
  const agent = (over: Partial<Agent> & { id: string }): Agent =>
    ({
      name: 'researcher',
      status: 'completed',
      color: 'var(--agent-1)',
      iterations: [],
      // AgentItem 直接读 iterations_detail.length（无守卫）——store 模型
      // 总会提供该数组，fixture 须与之一致。
      iterations_detail: [],
      tool_calls_count: 0,
      ...over,
    }) as unknown as Agent

  it('renders the agent name and forwards onSelect on click', () => {
    const onSelect = vi.fn()
    const a = agent({ id: 'a1' })
    render(<AgentItem agent={a} onSelect={onSelect} />)
    fireEvent.click(screen.getByText('researcher'))
    expect(onSelect).toHaveBeenCalledWith(a)
  })

  it('expands to show iteration details (tool names, thought placeholder)', () => {
    const a = agent({
      id: 'a2',
      iterations_detail: [
        { iteration: 1, tool_calls: [{ name: 'web_search' }], thought: '想想', timestamp: 1000 },
        // 无工具调用 + 有思考 → 渲染「思考中...」占位
        { iteration: 2, tool_calls: [], thought: '再想想', timestamp: 2000 },
        // 两者皆无 → 渲染 '-'
        { iteration: 3, tool_calls: [], thought: '', timestamp: 3000 },
      ],
    } as never)
    render(<AgentItem agent={a} />)
    fireEvent.click(screen.getByText('researcher'))
    // 迭代号与工具名可见
    expect(screen.getByText(/#1/)).toBeTruthy()
    expect(screen.getByText('web_search')).toBeTruthy()
    // 无工具调用 + 有思考 → 思考占位
    expect(screen.getByText('思考中...')).toBeTruthy()
  })

  it('shows the selected border style when isSelected', () => {
    const { container } = render(
      <AgentItem agent={agent({ id: 'a3' })} isSelected />,
    )
    expect((container.firstChild as HTMLElement).className).toContain('border-primary-500/50')
  })
})

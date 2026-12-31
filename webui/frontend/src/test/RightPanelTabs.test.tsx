import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { render, screen, fireEvent } from '@testing-library/react'
import { RightPanelTabs } from '../components/layout/right-panel/RightPanelTabs'
import { applyUiConfig } from '../config/uiConfig'
import { useRightPanelStore } from '../stores/rightPanel'

const reset = () => {
  applyUiConfig({})
  useRightPanelStore.setState({ isOpen: true, widthPx: 640, maximized: false, bySession: {} })
}

beforeEach(() => {
  localStorage.clear()
  reset()
})

afterEach(() => {
  applyUiConfig({})
})

describe('RightPanelTabs（3A 外壳）', () => {
  it('默认按固定顺序渲染启用的页签，并带 role/aria 属性', () => {
    render(<RightPanelTabs sessionId="s1" />)
    const tabs = screen.getAllByRole('tab')
    expect(tabs.map((t) => t.textContent)).toEqual(['概览', '变更'])
    expect(tabs[0]).toHaveAttribute('aria-selected', 'true')
    expect(tabs[1]).toHaveAttribute('aria-selected', 'false')
    expect(tabs[0]).toHaveAttribute('aria-controls', 'rp-panel-overview')
    expect(screen.getByTestId('right-tabpanel-overview')).toHaveAttribute('role', 'tabpanel')
    expect(screen.getByTestId('right-tabpanel-overview')).toHaveAttribute('aria-labelledby', 'rp-tab-overview')
    expect(screen.getByTestId('right-panel-tabbar').className).toContain('h-[var(--rp-tabbar-h)]')
    expect(screen.getByTestId('right-tabpanel-overview').className).toContain('p-[var(--rp-padding)]')
  })

  it('点击页签切换 active，关闭页签移除；关闭最后一个页签收起面板', () => {
    render(<RightPanelTabs sessionId="s1" />)
    fireEvent.click(screen.getByRole('tab', { name: '变更' }))
    expect(screen.getByRole('tab', { name: '变更' })).toHaveAttribute('aria-selected', 'true')
    expect(screen.getByTestId('right-tabpanel-changes')).toBeInTheDocument()

    fireEvent.click(screen.getByLabelText('关闭变更页签'))
    expect(screen.queryByRole('tab', { name: '变更' })).toBeNull()
    expect(useRightPanelStore.getState().bySession.s1).toEqual({
      openTabs: ['overview'],
      activeTab: 'overview',
    })

    fireEvent.click(screen.getByLabelText('关闭概览页签'))
    expect(useRightPanelStore.getState().isOpen).toBe(false)
    expect(useRightPanelStore.getState().bySession.s1).toEqual({ openTabs: [], activeTab: null })
  })

  it('添加标签页菜单只列出启用且未打开的页签，点击可打开', () => {
    useRightPanelStore.setState({
      bySession: { s1: { openTabs: ['overview'], activeTab: 'overview' } },
    })
    render(<RightPanelTabs sessionId="s1" />)
    fireEvent.click(screen.getByLabelText('添加标签页'))
    expect(screen.getByRole('menu', { name: '添加标签页' })).toBeInTheDocument()
    const items = screen.getAllByRole('menuitem')
    expect(items.map((i) => i.textContent)).toEqual(['变更'])
    fireEvent.click(items[0])
    expect(screen.getByRole('tab', { name: '变更' })).toHaveAttribute('aria-selected', 'true')
    expect(useRightPanelStore.getState().bySession.s1).toEqual({
      openTabs: ['overview', 'changes'],
      activeTab: 'changes',
    })
  })

  it('showAddMenu=false 隐藏添加按钮；tabs.overview.enabled=false 不显示概览', () => {
    applyUiConfig({
      rightPanel: {
        tabBar: { showAddMenu: false },
        tabs: { overview: { enabled: false } },
      },
    })
    render(<RightPanelTabs sessionId="s1" />)
    expect(screen.queryByLabelText('添加标签页')).toBeNull()
    expect(screen.queryByRole('tab', { name: '概览' })).toBeNull()
    expect(screen.getAllByRole('tab').map((t) => t.textContent)).toEqual(['变更'])
  })

  it('maximizable=false 隐藏最大化按钮；默认可最大化/还原', () => {
    applyUiConfig({ rightPanel: { tabBar: { maximizable: false } } })
    const first = render(<RightPanelTabs sessionId="s1" />)
    expect(screen.queryByLabelText('最大化右侧面板')).toBeNull()
    first.unmount()

    applyUiConfig({})
    useRightPanelStore.setState({ maximized: false })
    render(<RightPanelTabs sessionId="s1" />)
    fireEvent.click(screen.getByLabelText('最大化右侧面板'))
    expect(useRightPanelStore.getState().maximized).toBe(true)
    expect(screen.getByLabelText('还原右侧面板')).toBeInTheDocument()
    fireEvent.click(screen.getByLabelText('还原右侧面板'))
    expect(useRightPanelStore.getState().maximized).toBe(false)
  })

  it('无打开页签时显示空态；关闭面板按钮收起右栏', () => {
    useRightPanelStore.setState({
      bySession: { s1: { openTabs: [], activeTab: null } },
    })
    render(<RightPanelTabs sessionId="s1" />)
    expect(screen.getByTestId('right-panel-empty')).toBeInTheDocument()
    expect(screen.getByText(/点击顶部「添加标签页」/)).toBeInTheDocument()
    expect(screen.queryByRole('tab')).toBeNull()
    fireEvent.click(screen.getByLabelText('隐藏右侧面板'))
    expect(useRightPanelStore.getState().isOpen).toBe(false)
  })
})

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import { RightPanelHost } from '../components/layout/right-panel/RightPanelHost'
import { applyUiConfig } from '../config/uiConfig'
import { useLayoutStore } from '../stores/layout'
import { useRightPanelStore } from '../stores/rightPanel'

beforeEach(() => {
  localStorage.clear()
  applyUiConfig({})
  useLayoutStore.setState({ navWidth: 64, sidebarOpen: true, narrowViewport: false, desktopSidebarOpen: true })
  useRightPanelStore.setState({ isOpen: true, widthPx: 640, maximized: false, bySession: {} })
})

afterEach(() => {
  vi.unstubAllGlobals()
  applyUiConfig({})
  localStorage.clear()
})

describe('RightPanelHost（3A 槽位）', () => {
  it('关闭时不渲染槽位', () => {
    useRightPanelStore.setState({ isOpen: false })
    render(<RightPanelHost />)
    expect(screen.queryByTestId('right-panel')).toBeNull()
    expect(screen.queryByTestId('split-divider')).toBeNull()
  })

  it('展开时渲染分隔条与右栏，宽度夹取到可用区间并消费 --rp-* 样式变量', () => {
    vi.stubGlobal('innerWidth', 1400)
    render(<RightPanelHost />)
    const panel = screen.getByTestId('right-panel')
    // left=64+256=320; max=1400-320-460=620; 640 → clamped 620
    expect(panel.style.width).toBe('620px')
    expect(panel.className).toContain('bg-[var(--rp-bg)]')
    expect(panel.className).toContain('border-[var(--rp-border)]')
    expect(panel.className).toContain('rounded-[var(--rp-radius)]')
    expect(screen.getByTestId('split-divider')).toBeInTheDocument()
    expect(screen.getByRole('tablist')).toBeInTheDocument()
  })

  it('窄屏使用 width.narrow 覆盖层，不渲染分隔条', () => {
    useLayoutStore.setState({ narrowViewport: true, sidebarOpen: false })
    render(<RightPanelHost />)
    const panel = screen.getByTestId('right-panel')
    expect(panel.className).toContain('w-[var(--rp-width-narrow)]')
    expect(panel.className).toContain('max-w-full')
    expect(panel.style.width).toBe('')
    expect(panel.className).toContain('max-md:absolute')
    expect(screen.queryByTestId('split-divider')).toBeNull()
  })

  it('最大化时宽度采用可用上限', () => {
    vi.stubGlobal('innerWidth', 1600)
    useLayoutStore.setState({ navWidth: 64, sidebarOpen: false })
    useRightPanelStore.setState({ maximized: true })
    render(<RightPanelHost />)
    // max = 1600 - 64 - 460 = 1076
    expect(screen.getByTestId('right-panel').style.width).toBe('1076px')
  })
})

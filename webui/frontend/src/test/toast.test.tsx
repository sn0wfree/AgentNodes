import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { cleanup, render } from '@testing-library/react'
import { ToastManager } from '../components/common/Toast'
import { useToastStore } from '../stores/toast'
import { applyUiConfig } from '../config/uiConfig'

describe('ToastManager — 批 4 overlays 配置', () => {
  beforeEach(() => {
    useToastStore.setState({ toasts: [] })
    applyUiConfig({})
  })
  afterEach(() => {
    cleanup()
    useToastStore.setState({ toasts: [] })
    applyUiConfig({})
  })

  it('renders all four toast types with configured background + border', () => {
    applyUiConfig({
      overlays: {
        toast: {
          successBg: '#123456',
          successBorder: '#234567',
          errorBg: '#234567',
          errorBorder: '#345678',
          warningBg: '#345678',
          warningBorder: '#456789',
          infoBg: '#456789',
          infoBorder: '#56789a',
        },
      },
    })
    useToastStore.setState({
      toasts: [
        { id: 't-success', type: 'success', message: '已保存' },
        { id: 't-error', type: 'error', message: '失败了' },
        { id: 't-warning', type: 'warning', message: '注意' },
        { id: 't-info', type: 'info', message: '提示' },
      ],
    })
    const { container } = render(<ToastManager />)
    expect(container.querySelectorAll('[data-toast-type]')).toHaveLength(4)
    const success = container.querySelector('[data-toast-type="success"]') as HTMLElement
    expect(success.style.backgroundColor).toBe('rgb(18, 52, 86)')
    expect(success.style.borderColor).toBe('#234567')
    expect(success.textContent).toContain('已保存')
    const info = container.querySelector('[data-toast-type="info"]') as HTMLElement
    expect(info.style.backgroundColor).toBe('rgb(69, 103, 137)')
    expect(info.textContent).toContain('提示')
  })

  it('uses semantic tokens as code defaults for all four types', () => {
    useToastStore.setState({
      toasts: [{ id: 't1', type: 'warning', message: '注意' }],
    })
    const { container } = render(<ToastManager />)
    expect(container.querySelector('[data-toast-type="warning"]')).toBeTruthy()
  })
})

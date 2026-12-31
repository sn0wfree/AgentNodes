// layout store — covers setNavWidth, setWorkMode (workMode only, no
// right-panel linkage), setSettingsOpen, and chatLayout persistence.

import { describe, it, expect, beforeEach } from 'vitest'
import { useLayoutStore } from '../stores/layout'

const rawState = () => useLayoutStore.getState() as unknown as Record<string, unknown>

beforeEach(() => {
  localStorage.clear()
  useLayoutStore.setState({
    navWidth: 64,
    sidebarOpen: true,
    narrowViewport: false,
    desktopSidebarOpen: true,
    workMode: 'monitor',
    density: 'comfortable',
    fontSize: 'medium',
    settingsOpen: false,
    chatLayout: 'bubble',
  })
})

describe('useLayoutStore', () => {
  it('setNavWidth updates navWidth', () => {
    useLayoutStore.getState().setNavWidth(96)
    expect(useLayoutStore.getState().navWidth).toBe(96)
  })

  it('setWorkMode updates workMode without reviving right-panel state', () => {
    expect('rightPanelVisible' in rawState()).toBe(false)
    expect('rightRatio' in rawState()).toBe(false)

    useLayoutStore.getState().setWorkMode('monitor')
    expect(useLayoutStore.getState().workMode).toBe('monitor')
    useLayoutStore.getState().setWorkMode('chat')
    expect(useLayoutStore.getState().workMode).toBe('chat')
    useLayoutStore.getState().setWorkMode('focus')
    expect(useLayoutStore.getState().workMode).toBe('focus')

    expect('rightPanelVisible' in rawState()).toBe(false)
    expect('rightRatio' in rawState()).toBe(false)
    expect(localStorage.getItem('sr-right-visible')).toBeNull()
    expect(localStorage.getItem('sr-right-ratio')).toBeNull()
  })

  it('setSettingsOpen flips settingsOpen', () => {
    useLayoutStore.getState().setSettingsOpen(true)
    expect(useLayoutStore.getState().settingsOpen).toBe(true)
    useLayoutStore.getState().setSettingsOpen(false)
    expect(useLayoutStore.getState().settingsOpen).toBe(false)
  })

  it('setChatLayout persists to localStorage', () => {
    useLayoutStore.getState().setChatLayout('flat')
    expect(useLayoutStore.getState().chatLayout).toBe('flat')
    expect(localStorage.getItem('sr-chat-layout')).toBe('flat')
  })
})

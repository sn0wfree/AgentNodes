import { useCallback, useEffect, useState } from 'react'
import { SplitDivider } from '../SplitDivider'
import { useUiConfig } from '../../../hooks/useUiConfig'
import { useSessionStore } from '../../../stores/session'
import { useLayoutStore } from '../../../stores/layout'
import { leftColumnWidth, useRightPanelStore } from '../../../stores/rightPanel'
import { RightPanelTabs } from './RightPanelTabs'

function viewportWidthNow(): number {
  if (typeof window === 'undefined') return 1280
  const w = window.innerWidth
  return Number.isFinite(w) && w > 0 ? w : 1280
}

/** 新右栏槽位：宽度（含拖拽夹取/最大化）+ 窄屏覆盖层 + 标签页外壳。 */
export function RightPanelHost() {
  const isOpen = useRightPanelStore((s) => s.isOpen)
  const widthPx = useRightPanelStore((s) => s.widthPx)
  const maximized = useRightPanelStore((s) => s.maximized)
  const setWidth = useRightPanelStore((s) => s.setWidth)
  const setMaximized = useRightPanelStore((s) => s.setMaximized)
  const currentSessionId = useSessionStore((s) => s.currentSessionId)
  const narrowViewport = useLayoutStore((s) => s.narrowViewport)
  const navWidth = useLayoutStore((s) => s.navWidth)
  const sidebarOpen = useLayoutStore((s) => s.sidebarOpen)
  const widthConfig = useUiConfig().rightPanel.width
  const [viewportWidth, setViewportWidth] = useState(viewportWidthNow)

  useEffect(() => {
    const onResize = () => setViewportWidth(viewportWidthNow())
    window.addEventListener('resize', onResize)
    return () => window.removeEventListener('resize', onResize)
  }, [])

  const leftOccupied = leftColumnWidth(navWidth, sidebarOpen)
  const maxWidth = Math.max(widthConfig.min, viewportWidth - leftOccupied - widthConfig.reservedMain)
  const effectiveWidth = maximized
    ? maxWidth
    : Math.max(widthConfig.min, Math.min(maxWidth, Math.round(widthPx)))
  const rowWidth = Math.max(1, viewportWidth - leftOccupied)

  const onDrag = useCallback(
    (deltaRatio: number) => {
      const current = useRightPanelStore.getState()
      const currentEffective = current.maximized
        ? maxWidth
        : Math.max(widthConfig.min, Math.min(maxWidth, Math.round(current.widthPx)))
      if (current.maximized) setMaximized(false)
      setWidth(currentEffective - deltaRatio * rowWidth)
    },
    [maxWidth, widthConfig.min, rowWidth, setMaximized, setWidth],
  )

  if (!isOpen) return null

  return (
    <>
      {!narrowViewport && <SplitDivider onDrag={onDrag} />}
      <aside
        data-testid="right-panel"
        aria-label="右侧面板"
        className={`flex h-full flex-shrink-0 flex-col overflow-hidden border-l border-[var(--rp-border)] bg-[var(--rp-bg)] rounded-[var(--rp-radius)] max-md:absolute max-md:bottom-0 max-md:right-0 max-md:top-0 max-md:z-20 ${
          narrowViewport ? 'w-[var(--rp-width-narrow)] max-w-full' : ''
        }`}
        style={narrowViewport ? undefined : { width: `${effectiveWidth}px` }}
      >
        <RightPanelTabs sessionId={currentSessionId ?? ''} />
      </aside>
    </>
  )
}


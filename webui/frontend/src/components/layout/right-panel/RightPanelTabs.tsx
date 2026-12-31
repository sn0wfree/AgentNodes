import { useState } from 'react'
import { Maximize2, Minimize2, Plus, X } from 'lucide-react'
import { useUiConfig } from '../../../hooks/useUiConfig'
import {
  RIGHT_TAB_IDS,
  defaultSessionState,
  isRightTabEnabled,
  useRightPanelStore,
  type RightTabId,
} from '../../../stores/rightPanel'
import { RightPanelEmpty } from './RightPanelEmpty'
import { ChangesTab } from './tabs/ChangesTab'
import { OverviewTab } from './tabs/OverviewTab'

const TAB_LABELS: Record<RightTabId, string> = {
  overview: '概览',
  changes: '变更',
}

/** 新右栏标签页外壳：标签条 + 添加菜单 + 最大化/关闭 + 内容槽。 */
export function RightPanelTabs({ sessionId }: { sessionId: string }) {
  const uiConfig = useUiConfig()
  const bySession = useRightPanelStore((s) => s.bySession)
  const maximized = useRightPanelStore((s) => s.maximized)
  const setActiveTab = useRightPanelStore((s) => s.setActiveTab)
  const closeTab = useRightPanelStore((s) => s.closeTab)
  const openTab = useRightPanelStore((s) => s.openTab)
  const toggleMaximized = useRightPanelStore((s) => s.toggleMaximized)
  const setOpen = useRightPanelStore((s) => s.setOpen)
  const [addMenuOpen, setAddMenuOpen] = useState(false)

  const fallback = defaultSessionState(uiConfig)
  const stored = bySession[sessionId]
  const openTabs = (stored ? stored.openTabs : fallback.openTabs).filter((id) =>
    isRightTabEnabled(id, uiConfig),
  )
  const storedActive = stored ? stored.activeTab : fallback.activeTab
  const activeTab = storedActive && openTabs.includes(storedActive) ? storedActive : openTabs[0] ?? null
  const addableTabs = RIGHT_TAB_IDS.filter((id) => isRightTabEnabled(id, uiConfig) && !openTabs.includes(id))
  const { maximizable, showAddMenu } = uiConfig.rightPanel.tabBar

  const renderContent = (tabId: RightTabId) => {
    if (tabId === 'changes') return <ChangesTab sessionId={sessionId} />
    return <OverviewTab />
  }

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div
        className="flex h-[var(--rp-tabbar-h)] shrink-0 items-center gap-1 border-b border-[var(--rp-border)]"
        data-testid="right-panel-tabbar"
      >
        <div
          role="tablist"
          aria-label="右侧面板页签"
          className="flex min-w-0 flex-1 items-center gap-1 overflow-x-auto px-1"
        >
          {openTabs.map((id) => {
            const selected = activeTab === id
            return (
              <div key={id} className={`flex shrink-0 items-center rounded-md ${selected ? 'bg-hover' : ''}`}>
                <button
                  type="button"
                  role="tab"
                  id={`rp-tab-${id}`}
                  aria-selected={selected}
                  aria-controls={`rp-panel-${id}`}
                  onClick={() => setActiveTab(sessionId, id)}
                  className={`h-7 px-2 text-xs ${selected ? 'text-foreground' : 'text-muted hover:text-secondary'}`}
                >
                  {TAB_LABELS[id]}
                </button>
                <button
                  type="button"
                  aria-label={`关闭${TAB_LABELS[id]}页签`}
                  title={`关闭${TAB_LABELS[id]}页签`}
                  onClick={() => closeTab(sessionId, id)}
                  className="flex h-6 w-6 items-center justify-center rounded text-muted hover:bg-hover hover:text-foreground"
                >
                  <X className="h-3 w-3" />
                </button>
              </div>
            )
          })}
        </div>
        <div className="flex shrink-0 items-center gap-0.5 pr-1">
          {showAddMenu && (
            <div className="relative">
              <button
                type="button"
                title="添加标签页"
                aria-label="添加标签页"
                aria-expanded={addMenuOpen}
                onClick={() => setAddMenuOpen((v) => !v)}
                className="flex h-7 w-7 items-center justify-center rounded text-muted hover:bg-hover hover:text-foreground"
              >
                <Plus className="h-4 w-4" />
              </button>
              {addMenuOpen && (
                <div
                  role="menu"
                  aria-label="添加标签页"
                  className="absolute right-0 top-8 z-30 w-36 rounded-lg border border-subtle !bg-surface-overlay p-1 shadow-2xl"
                >
                  {addableTabs.length === 0 ? (
                    <div className="px-2 py-1 text-[11px] text-muted">没有可添加的页签</div>
                  ) : (
                    addableTabs.map((id) => (
                      <button
                        key={id}
                        type="button"
                        role="menuitem"
                        onClick={() => {
                          openTab(sessionId, id)
                          setAddMenuOpen(false)
                        }}
                        className="flex w-full items-center rounded px-2 py-1 text-left text-xs text-secondary hover:bg-hover"
                      >
                        {TAB_LABELS[id]}
                      </button>
                    ))
                  )}
                </div>
              )}
            </div>
          )}
          {maximizable && (
            <button
              type="button"
              title={maximized ? '还原右侧面板' : '最大化右侧面板'}
              aria-label={maximized ? '还原右侧面板' : '最大化右侧面板'}
              onClick={toggleMaximized}
              className="flex h-7 w-7 items-center justify-center rounded text-muted hover:bg-hover hover:text-foreground"
            >
              {maximized ? <Minimize2 className="h-3.5 w-3.5" /> : <Maximize2 className="h-3.5 w-3.5" />}
            </button>
          )}
          <button
            type="button"
            title="隐藏右侧面板"
            aria-label="隐藏右侧面板"
            onClick={() => setOpen(false)}
            className="flex h-7 w-7 items-center justify-center rounded text-muted hover:bg-hover hover:text-foreground"
          >
            <X className="h-4 w-4" />
          </button>
        </div>
      </div>
      {activeTab ? (
        <div
          id={`rp-panel-${activeTab}`}
          role="tabpanel"
          aria-labelledby={`rp-tab-${activeTab}`}
          className="min-h-0 flex-1 overflow-y-auto p-[var(--rp-padding)]"
          data-testid={`right-tabpanel-${activeTab}`}
        >
          {renderContent(activeTab)}
        </div>
      ) : (
        <div className="min-h-0 flex-1 overflow-y-auto p-[var(--rp-padding)]">
          <RightPanelEmpty />
        </div>
      )}
    </div>
  )
}


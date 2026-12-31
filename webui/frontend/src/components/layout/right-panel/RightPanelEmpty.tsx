import { PanelRight } from 'lucide-react'

export function RightPanelEmpty() {
  return (
    <div
      className="flex h-full flex-col items-center justify-center gap-2 text-center"
      data-testid="right-panel-empty"
    >
      <PanelRight className="h-8 w-8 text-muted" />
      <p className="text-sm text-secondary">暂无打开的页签</p>
      <p className="max-w-xs text-xs text-muted">
        点击顶部「添加标签页」或从对话中的变更/目标入口打开
      </p>
    </div>
  )
}


export const STUDY_STATUS_LABELS: Record<string, string> = {
  queued: '排队中',
  running: '运行中',
  paused: '已暂停',
  interrupted: '已中断',
  error: '错误',
  complete: '已完成',
  cancelled: '已取消',
  budget_limited: '预算受限',
  monitoring: '监控中',
  needs_refresh: '需刷新证据',
  early_stopped: '提前停止',
  archived: '已归档',
}

export const STUDY_STATUS_COLORS: Record<string, string> = {
  queued: 'bg-muted text-secondary',
  running: 'bg-info-surface text-info-fg',
  paused: 'bg-warning-fill text-warning-fg',
  interrupted: 'bg-warning-fill text-warning-fg',
  error: 'bg-danger-surface text-danger-fg',
  complete: 'bg-success-surface text-success-fg',
  cancelled: 'bg-muted text-secondary',
  budget_limited: 'bg-warning-fill text-warning-fg',
  monitoring: 'bg-thinking-surface text-thinking-fg',
  needs_refresh: 'bg-danger-surface text-danger-fg',
  early_stopped: 'bg-danger-surface text-danger-fg',
  archived: 'bg-surface-raised text-muted line-through',
}

import { useMemo } from 'react'
import { GoalCard } from '../../../goal/GoalCard'
import type { GoalTabGoal } from '../../../goal/GoalTab'
import { useGoalStore } from '../../../../stores/goal'
import { useTodoStore, type TodoItem } from '../../../../stores/todo'

function pickActiveTodo(todos: TodoItem[]): TodoItem | undefined {
  return (
    todos.find((t) => t.status === 'in_progress') ??
    todos.find((t) => t.status === 'pending') ??
    [...todos].reverse().find((t) => t.status === 'completed' || t.status === 'cancelled') ??
    todos[0]
  )
}

/** 概览页签：Goal + 待办（均来自现有 store；无数据时不渲染空卡）。 */
export function OverviewTab() {
  const currentGoal = useGoalStore((s) => s.currentGoal)
  const todos = useTodoStore((s) => s.todos)

  const goalTabGoal = useMemo<GoalTabGoal | null>(() => {
    if (!currentGoal) return null
    return {
      id: currentGoal.goal_id,
      title: currentGoal.objective,
      description: '',
      status: currentGoal.status === 'complete' ? 'completed'
        : currentGoal.status === 'cancelled' ? 'failed'
        : 'active',
      criteria: (currentGoal.criteria ?? []).map((c) => ({
        id: c.criterion_id,
        description: c.text,
        status: c.status === 'covered' ? 'completed'
          : c.status === 'pending' ? 'pending'
          : 'in_progress',
        evidence_count: c.evidence_count ?? 0,
      })),
      timeline: [],
    }
  }, [currentGoal])

  const total = todos.length
  const done = todos.filter((t) => t.status === 'completed' || t.status === 'cancelled').length
  const activeTodo = total > 0 ? pickActiveTodo(todos) : undefined
  const pct = total > 0 ? Math.round((done / total) * 100) : 0

  if (!goalTabGoal && total === 0) {
    return (
      <div
        className="flex h-full flex-col items-center justify-center gap-2 text-center"
        data-testid="overview-empty"
      >
        <p className="text-sm text-secondary">暂无目标或待办</p>
      </div>
    )
  }

  return (
    <div className="flex flex-col gap-3" data-testid="overview-tab">
      {goalTabGoal && (
        <div data-testid="overview-goal">
          <GoalCard goal={goalTabGoal} />
        </div>
      )}
      {total > 0 && (
        <section
          className="rounded-lg border border-subtle bg-background/30 p-3"
          data-testid="overview-todos"
        >
          <div className="mb-2 flex items-center justify-between gap-2 text-[10px] font-medium uppercase tracking-wider text-muted">
            <span>待办</span>
            <span className="font-mono normal-case">已完成 {done} / {total}</span>
          </div>
          <div className="mb-2 h-1 w-full overflow-hidden rounded-full bg-surface-raised">
            <div
              className="h-full bg-primary-500 transition-all"
              style={{ width: `${pct}%` }}
              data-testid="overview-todo-progress"
            />
          </div>
          {activeTodo && (
            <p
              className="truncate text-xs text-secondary"
              title={activeTodo.content}
              data-testid="overview-todo-current"
            >
              当前：{activeTodo.content}
            </p>
          )}
        </section>
      )}
    </div>
  )
}


import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { render, screen } from '@testing-library/react'
import { OverviewTab } from '../components/layout/right-panel/tabs/OverviewTab'
import { useGoalStore, type Goal } from '../stores/goal'
import { useTodoStore, type TodoItem } from '../stores/todo'

const goalFixture = (): Goal => ({
  goal_id: 'g1',
  session_id: 's1',
  status: 'active',
  objective: 'find alpha',
  progress_percent: 40,
  criteria: [
    { criterion_id: 'c1', text: 'Sharpe > 1', status: 'covered', required: true, evidence_count: 2 },
    { criterion_id: 'c2', text: 'Drawdown < 10%', status: 'pending', required: true, evidence_count: 0 },
  ],
  evidence_count: 2,
})

const todo = (id: string, content: string, status: TodoItem['status']): TodoItem => ({ id, content, status })

beforeEach(() => {
  useGoalStore.setState({ currentGoal: null })
  useTodoStore.setState({ todos: [] })
})

afterEach(() => {
  useGoalStore.setState({ currentGoal: null })
  useTodoStore.setState({ todos: [] })
})

describe('OverviewTab（概览页签）', () => {
  it('无 goal 与无 todo 时不渲染空卡，只显示空态', () => {
    render(<OverviewTab />)
    expect(screen.getByTestId('overview-empty').textContent).toContain('暂无目标或待办')
    expect(screen.queryByTestId('overview-goal')).toBeNull()
    expect(screen.queryByTestId('overview-todos')).toBeNull()
    expect(screen.queryByText('目标 & 进度')).toBeNull()
    expect(screen.queryByText('暂无活跃目标')).toBeNull()
  })

  it('有 goal 时复用 GoalCard 展示目标与标准，不渲染 todo 块', () => {
    useGoalStore.setState({ currentGoal: goalFixture() })
    render(<OverviewTab />)
    expect(screen.getByTestId('overview-goal')).toBeInTheDocument()
    expect(screen.getByText('find alpha')).toBeInTheDocument()
    expect(screen.getByText('Sharpe > 1')).toBeInTheDocument()
    expect(screen.queryByTestId('overview-todos')).toBeNull()
    expect(screen.queryByTestId('overview-empty')).toBeNull()
  })

  it('有 todo 时显示总数/完成/当前任务紧凑块，不渲染空 goal 卡', () => {
    useTodoStore.setState({
      todos: [
        todo('t1', 'done task', 'completed'),
        todo('t2', 'active task', 'in_progress'),
        todo('t3', 'pending task', 'pending'),
      ],
    })
    render(<OverviewTab />)
    const block = screen.getByTestId('overview-todos')
    expect(block.textContent).toContain('已完成 1 / 3')
    expect(screen.getByTestId('overview-todo-current').textContent).toContain('active task')
    expect(screen.getByTestId('overview-todo-progress').style.width).toBe('33%')
    expect(screen.queryByTestId('overview-goal')).toBeNull()
    expect(screen.queryByText('目标 & 进度')).toBeNull()
    expect(screen.queryByText('暂无活跃目标')).toBeNull()
  })

  it('goal 与 todo 同时存在时都渲染', () => {
    useGoalStore.setState({ currentGoal: goalFixture() })
    useTodoStore.setState({ todos: [todo('t1', 'only task', 'pending')] })
    render(<OverviewTab />)
    expect(screen.getByTestId('overview-goal')).toBeInTheDocument()
    expect(screen.getByTestId('overview-todos')).toBeInTheDocument()
    expect(screen.getByTestId('overview-todo-current').textContent).toContain('only task')
    expect(screen.queryByTestId('overview-empty')).toBeNull()
  })
})

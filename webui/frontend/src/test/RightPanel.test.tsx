// RightPanel — merged single panel renders 3 cards: token usage,
// performance curve, goal & study.

import { describe, it, expect, beforeEach, vi } from 'vitest'
import { render, screen, fireEvent } from '@testing-library/react'

vi.mock('../api/client', async () => {
  return {
    api: {
      goal: { getStatus: vi.fn() },
      study: { start: vi.fn(), status: vi.fn(), list: vi.fn() },
    },
    ApiError: class extends Error {},
  }
})


import { RightPanel } from '../components/layout/RightPanel'
import { useLayoutStore } from '../stores/layout'
import { useGoalStore, type Goal } from '../stores/goal'
import { useStudyStore } from '../stores/study'
import { useSystemStore } from '../stores/system'
import { useSessionStore } from '../stores/session'
import { useChatStore } from '../stores/chat'
import { applyUiConfig } from '../config/uiConfig'

function makeGoal(): Goal {
  return {
    goal_id: 'g-1',
    session_id: 's-1',
    status: 'active',
    objective: '分析 20 日动量因子 IC',
    progress_percent: 40,
    criteria: [
      { criterion_id: 'c-1', text: '计算 IC 序列', status: 'covered', required: true, evidence_count: 2 },
      { criterion_id: 'c-2', text: '保存结果', status: 'pending', required: true, evidence_count: 0 },
    ],
    evidence_count: 2,
  }
}

function setupStores() {
  useLayoutStore.setState({ rightPanelVisible: false })
  useGoalStore.setState({ currentGoal: makeGoal() })
  useStudyStore.setState({ current: null, list: [], busy: false, error: '' })
  useSystemStore.setState({
    workspacePath: '/workspace',
    modelInfo: { context_tokens: 1_000_000, source: 'fetched' } as never,
  } as never)
  useSessionStore.setState({ currentSessionId: 's-1' } as never)
  useChatStore.setState({
    messages: new Map(),
    tokensUsed: new Map([['s-1', 120_000]]),
  } as never)
}

describe('RightPanel (merged panel)', () => {
  beforeEach(() => {
    setupStores()
  })

  it('renders token + goal cards; performance card absent without data (P6)', () => {
    render(<RightPanel />)
    expect(screen.getByText('Token 使用情况')).toBeTruthy()
    expect(screen.getByText('目标 & 进度')).toBeTruthy()
    // P6 空态诚实：无 renderable/metrics/curve 时表现曲线卡不渲染
    expect(screen.queryByText('表现曲线')).toBeNull()
  })

  it('token card shows usage percent and message count', () => {
    render(<RightPanel />)
    expect(screen.getByText(/12\.0%/)).toBeTruthy()
    expect(screen.getByText('消息')).toBeTruthy()
  })

  it('goal section shows the active goal and its criteria', () => {
    render(<RightPanel />)
    expect(screen.getByText('分析 20 日动量因子 IC')).toBeTruthy()
    expect(screen.getByText('研究标准')).toBeTruthy()
    expect(screen.getByText('计算 IC 序列')).toBeTruthy()
  })

  it('hides the goal card entirely when no goal exists (P6)', () => {
    useGoalStore.setState({ currentGoal: null })
    render(<RightPanel />)
    expect(screen.queryByText('目标 & 进度')).toBeNull()
    expect(screen.queryByText('暂无活跃目标')).toBeNull()
  })

  // ── A-05：右栏变更只读入口 ──
  it('shows the latest change-set entry with line counts and opens the read-only diff', () => {
    applyUiConfig({})
    useChatStore.setState({
      messages: new Map([
        [
          'm-1',
          {
            id: 'm-1',
            session_id: 's-1',
            role: 'assistant',
            created_at: 1,
            parts: [
              {
                type: 'change_set',
                set_id: 'cs-1',
                source: 'patch',
                status: 'applied',
                files: [
                  {
                    path: 'src/x.py',
                    op: 'update',
                    status: 'applied',
                    diff_text: '--- a\n+++ b\n@@ -1 +1,2 @@\n-old\n+new\n+added\n',
                  },
                ],
              },
            ],
          },
        ],
      ]),
    } as never)
    render(<RightPanel />)
    expect(screen.getByTestId('right-changes-card')).toBeTruthy()
    expect(screen.getByTestId('right-changes-counts').textContent?.replace(/\s+/g, '')).toBe('+2-1')
    fireEvent.click(screen.getByTestId('right-open-diff'))
    const dialog = screen.getByTestId('diff-viewer-dialog')
    expect(dialog.textContent).toContain('src/x.py')
    expect(dialog.querySelector('input, textarea')).toBeNull()
    fireEvent.click(screen.getByLabelText('关闭只读 diff'))
    expect(screen.queryByTestId('diff-viewer-dialog')).toBeNull()
    useChatStore.setState({ messages: new Map() } as never)
  })

  it('hides right-panel change counts when changeSet.card.showLineCounts=false and hides entry with no changes', () => {
    applyUiConfig({ changeSet: { card: { showLineCounts: false } } })
    useChatStore.setState({
      messages: new Map([
        [
          'm-1',
          {
            id: 'm-1',
            session_id: 's-1',
            role: 'assistant',
            created_at: 1,
            parts: [
              {
                type: 'change_set',
                set_id: 'cs-1',
                source: 'patch',
                status: 'applied',
                files: [{ path: 'src/x.py', op: 'update', status: 'applied', diff_text: '+a\n' }],
              },
            ],
          },
        ],
      ]),
    } as never)
    render(<RightPanel />)
    expect(screen.getByTestId('right-changes-card')).toBeTruthy()
    expect(screen.queryByTestId('right-changes-counts')).toBeNull()
    useChatStore.setState({ messages: new Map() } as never)
    applyUiConfig({})
  })

  it('shows the truly latest change (file_edit after change_set) and labels the card 最新变更', () => {
    applyUiConfig({})
    useChatStore.setState({
      messages: new Map([
        [
          'm-1',
          {
            id: 'm-1',
            session_id: 's-1',
            role: 'assistant',
            created_at: 1,
            parts: [
              {
                type: 'change_set',
                set_id: 'cs-1',
                source: 'patch',
                status: 'applied',
                files: [{ path: 'src/old.py', op: 'update', status: 'applied', diff_text: '+old\n' }],
              },
            ],
          },
        ],
        [
          'm-2',
          {
            id: 'm-2',
            session_id: 's-1',
            role: 'assistant',
            created_at: 2,
            parts: [
              {
                type: 'file_edit',
                file_path: 'src/latest.ts',
                old_content: 'a\nb',
                new_content: 'a\nx\nb',
              },
            ],
          },
        ],
      ]),
    } as never)
    render(<RightPanel />)
    expect(screen.getByText('最新变更')).toBeTruthy()
    const card = screen.getByTestId('right-changes-card')
    expect(card.textContent).toContain('src/latest.ts')
    expect(card.textContent).not.toContain('src/old.py')
    // 插行统计走真实 LCS：+1 -0
    expect(screen.getByTestId('right-changes-counts').textContent?.replace(/\s+/g, '')).toBe('+1-0')
    fireEvent.click(screen.getByTestId('right-open-diff'))
    expect(screen.getByTestId('diff-viewer-dialog').textContent).toContain('src/latest.ts')
    expect(screen.getByTestId('diff-viewer-dialog').textContent).not.toContain('src/old.py')
    fireEvent.click(screen.getByLabelText('关闭只读 diff'))
    useChatStore.setState({ messages: new Map() } as never)
  })

  it('shows the approximate-counts hint when the latest file edit triggers the oversized fallback', () => {
    applyUiConfig({})
    const base = Array.from({ length: 3000 }, (_, i) => `line ${i + 1}`)
    const oldContent = base.join('\n')
    const newContent = [
      'line 1 changed',
      ...base.slice(1, 1500),
      'inserted line',
      ...base.slice(1500, 2999),
      'line 3000 changed',
    ].join('\n')
    useChatStore.setState({
      messages: new Map([
        [
          'm-cs',
          {
            id: 'm-cs',
            session_id: 's-1',
            role: 'assistant',
            created_at: 1,
            parts: [
              {
                type: 'change_set',
                set_id: 'cs-1',
                source: 'patch',
                status: 'applied',
                files: [{ path: 'src/old.py', op: 'update', status: 'applied', diff_text: '+old\n' }],
              },
            ],
          },
        ],
        [
          'm-fe',
          {
            id: 'm-fe',
            session_id: 's-1',
            role: 'assistant',
            created_at: 2,
            parts: [
              {
                type: 'file_edit',
                file_path: 'src/huge.ts',
                old_content: oldContent,
                new_content: newContent,
              },
            ],
          },
        ],
      ]),
    } as never)
    render(<RightPanel />)
    expect(screen.getByTestId('right-changes-approx').textContent).toContain('近似值')
    fireEvent.click(screen.getByTestId('right-open-diff'))
    expect(screen.getByTestId('diff-approx-notice').textContent).toContain('超大文件：增删行数为近似值')
    fireEvent.click(screen.getByLabelText('关闭只读 diff'))
    useChatStore.setState({ messages: new Map() } as never)
  })
})

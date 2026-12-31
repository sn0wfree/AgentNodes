// Replay recovery: per-session authoritative pending query after replay.done
// restores at most one permission dialog and one agent-approval dialog.

import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest'
import { render, screen, cleanup } from '@testing-library/react'
import { api } from '../api/client'
import { PermissionRequestDialog } from '../components/chat/PermissionRequestDialog'
import { AgentApprovalDialog } from '../components/study/AgentApprovalDialog'
import {
  recoverPendingApprovals,
  recoverPendingPermission,
  recoverPendingAgentApproval,
} from '../hooks/sse/replayRecovery'
import { useChatStore } from '../stores/chat'
import { useStudyStore } from '../stores/study'
import { applyUiConfig } from '../config/uiConfig'

function ApprovalHarness() {
  const pending = useChatStore((s) => s.pendingPermission)
  const approvals = useStudyStore((s) => s.agentApprovals)
  return (
    <>
      {pending ? (
        <PermissionRequestDialog request={pending} onRespond={() => {}} />
      ) : null}
      {Object.keys(approvals).length > 0 ? <AgentApprovalDialog /> : null}
    </>
  )
}

const pendingPermissionResponse = {
  status: 'ok',
  session_id: 'sess-1',
  items: [
    { tool_call_id: 'tc-old', tool_name: 'write_file', status: 'resolved' },
    {
      tool_call_id: 'tc-pending',
      tool_name: 'write_file',
      args: { path: '/tmp/x.py' },
      pattern: '*.py',
      target: '/tmp/x.py',
      status: 'pending',
    },
  ],
}

const pendingApprovalResponse = {
  status: 'ok',
  session_id: 'sess-1',
  approval: {
    study_id: 'sess-1',
    role: 'researcher',
    tool_hash: 'hash-1',
    window: 3,
    iteration: 2,
    timeout_s: 1800,
    on_timeout: 'continue',
    message: '连续相同工具调用',
  },
}

beforeEach(() => {
  cleanup()
  applyUiConfig({})
  useChatStore.setState({ pendingPermission: null })
  useChatStore.getState().setSessionStatus('sess-1', null)
  useStudyStore.getState().reset()
  vi.spyOn(api.permission, 'pending').mockResolvedValue({
    status: 'ok',
    session_id: 'sess-1',
    items: [],
  })
  vi.spyOn(api.agentApproval, 'pending').mockResolvedValue({
    status: 'ok',
    session_id: 'sess-1',
    approval: null,
  })
})

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
  applyUiConfig({})
})

describe('replay approval recovery', () => {
  it('restores the still-pending permission and agent approval dialogs after replay', async () => {
    vi.mocked(api.permission.pending).mockResolvedValue(pendingPermissionResponse as never)
    vi.mocked(api.agentApproval.pending).mockResolvedValue(pendingApprovalResponse as never)

    await recoverPendingApprovals('sess-1', () => true)
    render(<ApprovalHarness />)

    expect(screen.getAllByTestId('permission-request-dialog')).toHaveLength(1)
    expect(screen.getByRole('dialog', { name: 'Agent 循环检测' })).toBeInTheDocument()
    expect(screen.getByText('write_file')).toBeInTheDocument()
    expect(useChatStore.getState().sessionStatuses.get('sess-1')).toBe('needs_input')
  })

  it('never restores already-resolved history rows or changeset review rows', async () => {
    vi.mocked(api.permission.pending).mockResolvedValue({
      status: 'ok',
      session_id: 'sess-1',
      items: [
        { tool_call_id: 'tc-resolved', tool_name: 'write_file', status: 'resolved' },
        { tool_call_id: 'changeset:cs-1', tool_name: 'edit', status: 'pending' },
        {
          tool_call_id: 'tc-pending',
          tool_name: 'read_file',
          status: 'pending',
          args: {},
        },
      ],
    } as never)

    await recoverPendingPermission('sess-1', () => true)
    expect(useChatStore.getState().pendingPermission?.tool_call_id).toBe('tc-pending')
  })

  it('does not pop any dialog when the server has no pending approvals', async () => {
    await recoverPendingApprovals('sess-1', () => true)
    render(<ApprovalHarness />)
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(useChatStore.getState().pendingPermission).toBeNull()
    expect(Object.keys(useStudyStore.getState().agentApprovals)).toHaveLength(0)
    expect(useChatStore.getState().sessionStatuses.get('sess-1')).toBeUndefined()
  })

  it('stays silent when the recovery APIs are unavailable or error', async () => {
    vi.mocked(api.permission.pending).mockRejectedValue(new Error('offline'))
    vi.mocked(api.agentApproval.pending).mockRejectedValue(new Error('404'))
    await expect(recoverPendingApprovals('sess-1', () => true)).resolves.toBeUndefined()
    render(<ApprovalHarness />)
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(useChatStore.getState().pendingPermission).toBeNull()
  })

  it('does not stack dialogs on repeated recovery for the same session', async () => {
    vi.mocked(api.permission.pending).mockResolvedValue(pendingPermissionResponse as never)
    vi.mocked(api.agentApproval.pending).mockResolvedValue(pendingApprovalResponse as never)

    await recoverPendingApprovals('sess-1', () => true)
    await recoverPendingApprovals('sess-1', () => true)
    await recoverPendingAgentApproval('sess-1', () => true)
    render(<ApprovalHarness />)

    expect(screen.getAllByTestId('permission-request-dialog')).toHaveLength(1)
    expect(screen.getAllByRole('dialog', { name: 'Agent 循环检测' })).toHaveLength(1)
    expect(Object.keys(useStudyStore.getState().agentApprovals)).toHaveLength(1)
  })

  it('ignores a stale recovery snapshot when a live request already opened', async () => {
    useChatStore.setState({
      pendingPermission: {
        tool_call_id: 'tc-live',
        tool_name: 'read_file',
        args: {},
        pattern: '*',
        target: 'x',
        session_id: 'sess-1',
      },
    })
    vi.mocked(api.permission.pending).mockResolvedValue(pendingPermissionResponse as never)
    await recoverPendingPermission('sess-1', () => true)
    expect(useChatStore.getState().pendingPermission?.tool_call_id).toBe('tc-live')
  })

  it('keys restored agent approval by the frontend session/study id', async () => {
    vi.mocked(api.agentApproval.pending).mockResolvedValue({
      status: 'ok',
      session_id: 'study-route',
      approval: {
        study_id: 'loop-session-id',
        role: 'researcher',
        tool_hash: 'h',
        window: 3,
        iteration: 4,
        timeout_s: 1800,
        on_timeout: 'continue',
        message: 'm',
      },
    } as never)
    await recoverPendingAgentApproval('study-route', () => true)
    const restored = Object.values(useStudyStore.getState().agentApprovals)[0]!
    expect(restored.study_id).toBe('study-route')
    expect(restored.iteration).toBe(4)
  })

  it('ignores the result when the connection guard is inactive (disconnected)', async () => {
    vi.mocked(api.permission.pending).mockResolvedValue(pendingPermissionResponse as never)
    vi.mocked(api.agentApproval.pending).mockResolvedValue(pendingApprovalResponse as never)
    await recoverPendingApprovals('sess-1', () => false)
    expect(useChatStore.getState().pendingPermission).toBeNull()
    expect(Object.keys(useStudyStore.getState().agentApprovals)).toHaveLength(0)
  })
})

import { describe, it, expect, vi } from 'vitest'
import {
  permissionRequest,
  permissionResult,
} from '../hooks/sse/permissionHandlers'

function makeCtx(overrides: Record<string, unknown> = {}) {
  return {
    setPendingPermission: vi.fn(),
    clearPendingPermission: vi.fn(),
    setSessionStatus: vi.fn(),
    ...overrides,
  }
}

describe('permissionRequest handler', () => {
  it('forwards a valid payload to setPendingPermission', () => {
    const ctx = makeCtx()
    permissionRequest(
      {
        tool_call_id: 'tc-1',
        tool_name: 'write_file',
        args: { path: '/tmp/x.py' },
        pattern: '*.py',
        target: '/tmp/x.py',
      },
      ctx as never,
    )
    expect(ctx.setPendingPermission).toHaveBeenCalledWith({
      tool_call_id: 'tc-1',
      tool_name: 'write_file',
      args: { path: '/tmp/x.py' },
      pattern: '*.py',
      target: '/tmp/x.py',
    })
  })

  it('drops payloads missing tool_call_id (silent ignore)', () => {
    const ctx = makeCtx()
    permissionRequest({ tool_name: 'write_file', args: {} }, ctx as never)
    expect(ctx.setPendingPermission).not.toHaveBeenCalled()
  })

  it('drops payloads missing tool_name (silent ignore)', () => {
    const ctx = makeCtx()
    permissionRequest({ tool_call_id: 'tc-1', args: {} }, ctx as never)
    expect(ctx.setPendingPermission).not.toHaveBeenCalled()
  })

  it('handles missing optional fields by defaulting', () => {
    const ctx = makeCtx()
    permissionRequest(
      { tool_call_id: 'tc-2', tool_name: 'read_file' },
      ctx as never,
    )
    expect(ctx.setPendingPermission).toHaveBeenCalledWith({
      tool_call_id: 'tc-2',
      tool_name: 'read_file',
      args: {},
      pattern: '',
      target: '',
    })
  })

  it('tolerates empty payload object', () => {
    const ctx = makeCtx()
    permissionRequest({} as Record<string, unknown>, ctx as never)
    expect(ctx.setPendingPermission).not.toHaveBeenCalled()
  })

  it('suppresses historical permission requests during replay (no modal, no status)', () => {
    const ctx = makeCtx({
      sessionId: 'sess-1',
      isReplay: () => true,
    })
    permissionRequest(
      {
        tool_call_id: 'tc-old',
        tool_name: 'write_file',
        args: { path: '/tmp/old.py' },
        pattern: '*.py',
        target: '/tmp/old.py',
      },
      ctx as never,
    )
    expect(ctx.setPendingPermission).not.toHaveBeenCalled()
    expect(ctx.setSessionStatus).not.toHaveBeenCalled()
  })

  it('still opens the permission request live (after replay.done)', () => {
    const ctx = makeCtx({
      sessionId: 'sess-1',
      isReplay: () => false,
    })
    permissionRequest(
      { tool_call_id: 'tc-live', tool_name: 'write_file', args: {} },
      ctx as never,
    )
    expect(ctx.setPendingPermission).toHaveBeenCalledWith(expect.objectContaining({
      tool_call_id: 'tc-live',
      session_id: 'sess-1',
    }))
    expect(ctx.setSessionStatus).toHaveBeenCalledWith('sess-1', 'needs_input')
  })

  it('ignores change-set review requests (changeset: key)', () => {
    // G7：逐文件审阅走 ChangeSetBlock，通用模态的「允许一次」不带逐文件裁决
    const ctx = makeCtx()
    permissionRequest(
      {
        tool_call_id: 'changeset:abc123',
        tool_name: 'edit',
        args: { change_set_id: "abc123", files: [{ path: "a.txt", op: "update" }] },
        pattern: '',
        target: 'a.txt',
      },
      ctx as never,
    )
    expect(ctx.setPendingPermission).not.toHaveBeenCalled()
  })
})

describe('permissionResult handler', () => {
  it('clears the pending permission for the matching tool_call_id', () => {
    const ctx = makeCtx()
    permissionResult(
      { tool_call_id: 'tc-1', action: 'allow', permanent: true },
      ctx as never,
    )
    expect(ctx.clearPendingPermission).toHaveBeenCalledWith('tc-1')
  })

  it('still clears even for deny results (so the dialog dismisses)', () => {
    const ctx = makeCtx()
    permissionResult(
      { tool_call_id: 'tc-2', action: 'deny', permanent: false, reason: 'no' },
      ctx as never,
    )
    expect(ctx.clearPendingPermission).toHaveBeenCalledWith('tc-2')
  })

  it('drops payloads missing tool_call_id (silent ignore)', () => {
    const ctx = makeCtx()
    permissionResult({ action: 'allow' }, ctx as never)
    expect(ctx.clearPendingPermission).not.toHaveBeenCalled()
  })

  it('tolerates empty payload object', () => {
    const ctx = makeCtx()
    permissionResult({} as Record<string, unknown>, ctx as never)
    expect(ctx.clearPendingPermission).not.toHaveBeenCalled()
  })

  it('clears pending but does not mark the session running for replayed results', () => {
    const ctx = makeCtx({
      sessionId: 'sess-1',
      isReplay: () => true,
    })
    permissionResult(
      { tool_call_id: 'tc-old', action: 'allow', permanent: false },
      ctx as never,
    )
    expect(ctx.clearPendingPermission).toHaveBeenCalledWith('tc-old')
    expect(ctx.setSessionStatus).not.toHaveBeenCalled()
  })

  it('marks the session running for live permission results', () => {
    const ctx = makeCtx({
      sessionId: 'sess-1',
      isReplay: () => false,
    })
    permissionResult(
      { tool_call_id: 'tc-live', action: 'allow', permanent: false },
      ctx as never,
    )
    expect(ctx.clearPendingPermission).toHaveBeenCalledWith('tc-live')
    expect(ctx.setSessionStatus).toHaveBeenCalledWith('sess-1', 'running')
  })

  it('ignores change-set review results (changeset: key)', () => {
    const ctx = makeCtx()
    permissionResult(
      { tool_call_id: 'changeset:abc123', action: 'allow', permanent: false },
      ctx as never,
    )
    expect(ctx.clearPendingPermission).not.toHaveBeenCalled()
  })
})
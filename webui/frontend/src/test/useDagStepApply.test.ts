import { describe, expect, it, vi, beforeEach, afterEach } from 'vitest'
import { renderHook } from '@testing-library/react'
import { useDagStepApply } from '../hooks/useDagStepApply'
import { useChatStore } from '../stores/chat'
import { useSSEStore } from '../stores/sse'
import type { Message, ToolCallPart } from '../stores/chat'

function makeMessage(sessionId: string, parts: Message['parts']): Message {
  return {
    id: `m-${Math.random().toString(36).slice(2, 8)}`,
    session_id: sessionId,
    role: 'assistant',
    parts,
    created_at: Date.now() / 1000,
  }
}

function makeToolCall(name: string, args: unknown, result?: unknown, status: 'running' | 'done' | 'error' = 'done'): ToolCallPart {
  return {
    type: 'tool_call',
    id: `call_${Math.random().toString(36).slice(2, 8)}`,
    name,
    arguments: JSON.stringify(args),
    result: result === undefined ? undefined : JSON.stringify(result),
    status,
  }
}

beforeEach(() => {
  useChatStore.setState({ messages: new Map() })
  useSSEStore.setState({
    replayingSessions: new Set(),
    hydratingSessions: new Set(),
  })
})

afterEach(() => {
  useChatStore.setState({ messages: new Map() })
  useSSEStore.setState({
    replayingSessions: new Set(),
    hydratingSessions: new Set(),
  })
})

describe('useDagStepApply', () => {
  it('applies submit_dag_step tool completions in dag: sessions', async () => {
    const onApplyDag = vi.fn()
    renderHook(() => useDagStepApply(onApplyDag))

    const dag = {
      nodes: [{ id: 'a', type: 'llm_agent', label: 'A', config: { role: 'researcher' } }],
      edges: [],
    }
    const tc = makeToolCall('submit_dag_step', { dag }, { applied: true, nodes: 1, edges: 0 })
    const msg = makeMessage('dag:alpha_research', [tc])
    useChatStore.getState().addMessage(msg)

    // subscribe fires synchronously
    await Promise.resolve()

    expect(onApplyDag).toHaveBeenCalledTimes(1)
    const spec = onApplyDag.mock.calls[0][0]
    expect(spec.nodes).toHaveLength(1)
    expect(spec.nodes[0].id).toBe('a')
    expect(spec.nodes[0].type).toBe('llm_agent')
    expect(spec.nodes[0].config.role).toBe('researcher')
  })

  it('does not apply historical submit_dag_step events while the session SSE is replaying', async () => {
    const onApplyDag = vi.fn()
    useSSEStore.getState().setSessionReplaying('dag:alpha_research', true)
    renderHook(() => useDagStepApply(onApplyDag))

    const dag = { nodes: [{ id: 'a', type: 'llm_agent', label: 'A', config: {} }], edges: [] }
    const tc = makeToolCall('submit_dag_step', { dag }, { applied: true })
    useChatStore.getState().addMessage(makeMessage('dag:alpha_research', [tc]))
    await Promise.resolve()
    expect(onApplyDag).not.toHaveBeenCalled()

    // Replay ends; the already-recorded historical step must stay suppressed.
    useSSEStore.getState().setSessionReplaying('dag:alpha_research', false)
    useChatStore.getState().addMessage(makeMessage('dag:alpha_research', []))
    await Promise.resolve()
    expect(onApplyDag).not.toHaveBeenCalled()

    // A genuinely new live completion still applies.
    const liveTc = makeToolCall('submit_dag_step', { dag }, { applied: true })
    useChatStore.getState().addMessage(makeMessage('dag:alpha_research', [liveTc]))
    await Promise.resolve()
    expect(onApplyDag).toHaveBeenCalledTimes(1)
  })

  it('does not apply submit_dag_step from a history load (hydrating snapshot)', async () => {
    const onApplyDag = vi.fn()
    useSSEStore.getState().setSessionHydrating('dag:beta', true)
    renderHook(() => useDagStepApply(onApplyDag))

    const dag = { nodes: [{ id: 'b', type: 'llm_agent', label: 'B', config: {} }], edges: [] }
    const tc = makeToolCall('submit_dag_step', { dag }, { applied: true })
    useChatStore.getState().addMessage(makeMessage('dag:beta', [tc]))
    await Promise.resolve()
    expect(onApplyDag).not.toHaveBeenCalled()

    useSSEStore.getState().setSessionHydrating('dag:beta', false)
    useChatStore.getState().addMessage(makeMessage('dag:beta', []))
    await Promise.resolve()
    expect(onApplyDag).not.toHaveBeenCalled()

    const liveTc = makeToolCall('submit_dag_step', { dag }, { applied: true })
    useChatStore.getState().addMessage(makeMessage('dag:beta', [liveTc]))
    await Promise.resolve()
    expect(onApplyDag).toHaveBeenCalledTimes(1)
  })

  it('treats messages present at mount as historical baseline (no apply on later store updates)', async () => {
    const onApplyDag = vi.fn()
    const dag = { nodes: [{ id: 'c', type: 'llm_agent', label: 'C', config: {} }], edges: [] }
    const tc = makeToolCall('submit_dag_step', { dag }, { applied: true })
    useChatStore.getState().addMessage(makeMessage('dag:gamma', [tc]))

    renderHook(() => useDagStepApply(onApplyDag))
    useChatStore.getState().addMessage(makeMessage('dag:gamma', []))
    await Promise.resolve()
    expect(onApplyDag).not.toHaveBeenCalled()
  })

  it('does not apply submit_dag_step from a loadMessages history snapshot; live still applies', async () => {
    const onApplyDag = vi.fn()
    const { api } = await import('../api/client')
    const dag = { nodes: [{ id: 'd', type: 'llm_agent', label: 'D', config: {} }], edges: [] }
    const historical = makeMessage('dag:delta', [
      makeToolCall('submit_dag_step', { dag }, { applied: true }),
    ])
    const getSpy = vi.spyOn(api, 'get').mockImplementation((async (url: string) => {
      if (url.includes('/messages')) return { messages: [historical], has_more: false }
      if (url.includes('/attempts')) return { attempts: [] }
      return {}
    }) as never)
    try {
      renderHook(() => useDagStepApply(onApplyDag))
      await useChatStore.getState().loadMessages('dag:delta')
      await Promise.resolve()
      expect(onApplyDag).not.toHaveBeenCalled()

      // Later unrelated store updates must not resurrect the historical tool call.
      useChatStore.getState().addMessage(makeMessage('dag:delta', []))
      await Promise.resolve()
      expect(onApplyDag).not.toHaveBeenCalled()

      // A genuinely live completion still applies.
      useChatStore.getState().addMessage(
        makeMessage('dag:delta', [makeToolCall('submit_dag_step', { dag }, { applied: true })]),
      )
      await Promise.resolve()
      expect(onApplyDag).toHaveBeenCalledTimes(1)
    } finally {
      getSpy.mockRestore()
    }
  })

  it('ignores submit_dag_step in non-dag sessions', async () => {
    const onApplyDag = vi.fn()
    renderHook(() => useDagStepApply(onApplyDag))

    const tc = makeToolCall('submit_dag_step', { dag: { nodes: [], edges: [] } }, { applied: true })
    const msg = makeMessage('sess-other', [tc])
    useChatStore.getState().addMessage(msg)

    await Promise.resolve()
    expect(onApplyDag).not.toHaveBeenCalled()
  })

  it('ignores submit_dag_step with applied=false', async () => {
    const onApplyDag = vi.fn()
    renderHook(() => useDagStepApply(onApplyDag))

    const tc = makeToolCall(
      'submit_dag_step',
      { dag: { nodes: [], edges: [] } },
      { applied: false, errors: ['bad id'] },
    )
    const msg = makeMessage('dag:foo', [tc])
    useChatStore.getState().addMessage(msg)

    await Promise.resolve()
    expect(onApplyDag).not.toHaveBeenCalled()
  })

  it('ignores submit_dag_step while status=running', async () => {
    const onApplyDag = vi.fn()
    renderHook(() => useDagStepApply(onApplyDag))

    const tc = makeToolCall(
      'submit_dag_step',
      { dag: { nodes: [], edges: [] } },
      { applied: true },
      'running',
    )
    const msg = makeMessage('dag:foo', [tc])
    useChatStore.getState().addMessage(msg)

    await Promise.resolve()
    expect(onApplyDag).not.toHaveBeenCalled()
  })

  it('ignores other tool names', async () => {
    const onApplyDag = vi.fn()
    renderHook(() => useDagStepApply(onApplyDag))

    const tc = makeToolCall('read_file', { path: 'x.md' }, { status: 'ok' })
    const msg = makeMessage('dag:foo', [tc])
    useChatStore.getState().addMessage(msg)

    await Promise.resolve()
    expect(onApplyDag).not.toHaveBeenCalled()
  })

  it('is idempotent: a second event for the same tool_call id does not re-apply', async () => {
    const onApplyDag = vi.fn()
    renderHook(() => useDagStepApply(onApplyDag))

    const tc = makeToolCall('submit_dag_step', { dag: { nodes: [], edges: [] } }, { applied: true })
    const msg = makeMessage('dag:foo', [tc])
    useChatStore.getState().addMessage(msg)
    await Promise.resolve()
    expect(onApplyDag).toHaveBeenCalledTimes(1)

    // Re-emit the same store state — the Set must block the second apply.
    useChatStore.getState().addMessage({ ...msg, id: msg.id + '-v2' })
    await Promise.resolve()
    expect(onApplyDag).toHaveBeenCalledTimes(1)
  })

  it('skips malformed result JSON without throwing', async () => {
    const onApplyDag = vi.fn()
    renderHook(() => useDagStepApply(onApplyDag))

    const tc: ToolCallPart = {
      type: 'tool_call',
      id: 'call_bad',
      name: 'submit_dag_step',
      arguments: JSON.stringify({ dag: { nodes: [], edges: [] } }),
      result: 'not-json-at-all',
      status: 'done',
    }
    const msg = makeMessage('dag:foo', [tc])
    useChatStore.getState().addMessage(msg)

    await Promise.resolve()
    expect(onApplyDag).not.toHaveBeenCalled()
  })

  it('does not crash when arguments is not a string', async () => {
    const onApplyDag = vi.fn()
    renderHook(() => useDagStepApply(onApplyDag))

    const tc: ToolCallPart = {
      type: 'tool_call',
      id: 'call_obj_args',
      name: 'submit_dag_step',
      arguments: { dag: { nodes: [{ id: 'a', type: 'llm_agent', label: 'A', config: { role: 'r' } }], edges: [] } } as unknown as string,
      result: JSON.stringify({ applied: true }),
      status: 'done',
    }
    const msg = makeMessage('dag:foo', [tc])
    useChatStore.getState().addMessage(msg)

    await Promise.resolve()
    expect(onApplyDag).toHaveBeenCalledTimes(1)
  })
})
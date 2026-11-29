// forkActions — 会话分叉动作（2026-11-28 并行 session 引入，此前仅 60% 覆盖）。
//
// 锁住三条契约：
//   1. forkAt 把 session/message/boundary 原样交给 fork 端点；
//   2. prefillDraft 写入 ``sr-draft-{sessionId}``，且 localStorage 抛错时不炸；
//   3. openForkedSession 走 session store 的 openSession。
import { describe, it, expect, vi, beforeEach } from 'vitest'

const post = vi.hoisted(() => vi.fn())
const get = vi.hoisted(() => vi.fn())
vi.mock('../api/client', () => ({
  api: { post, get },
}))

import { forkAt, prefillDraft, openForkedSession } from '../components/chat/forkActions'
import { useSessionStore } from '../stores/session'

describe('forkActions', () => {
  beforeEach(() => {
    post.mockReset()
    get.mockReset()
    post.mockResolvedValue({
      new_session_id: 'new-1',
      title: 'forked',
      at_seq: 12,
      copied_events: 30,
      forked_from: 'old-1',
      message_count: 5,
    })
    // 用 mockRejectedValue 会在没有 await 的场景产生 unhandled rejection，
    // 这里用 mockImplementation 返回「已处理的 rejected promise」。
    get.mockImplementation(() => Promise.reject(new Error('metadata unavailable')))
    localStorage.clear()
    useSessionStore.setState({
      openSessionIds: [],
      currentSessionId: null,
      sessions: [],
    } as never)
  })

  it('forkAt posts to the fork endpoint with the message boundary', async () => {
    const result = await forkAt('old-1', 'msg-9', 'before')
    expect(post).toHaveBeenCalledTimes(1)
    expect(post).toHaveBeenCalledWith('/chat/session/old-1/fork', {
      at_message_id: 'msg-9',
      boundary: 'before',
    })
    expect(result.new_session_id).toBe('new-1')
    expect(result.at_seq).toBe(12)
  })

  it('forkAt passes the "after" boundary through unchanged', async () => {
    await forkAt('old-1', 'msg-9', 'after')
    expect(post).toHaveBeenCalledWith('/chat/session/old-1/fork', {
      at_message_id: 'msg-9',
      boundary: 'after',
    })
  })

  it('forkAt surfaces API failures to the caller (no silent swallow)', async () => {
    post.mockRejectedValueOnce(new Error('boom'))
    await expect(forkAt('old-1', 'msg-9', 'before')).rejects.toThrow('boom')
  })

  it('prefillDraft stores the draft under the sr-draft-{sessionId} key', () => {
    prefillDraft('sess-7', 'hello draft')
    expect(localStorage.getItem('sr-draft-sess-7')).toBe('hello draft')
  })

  it('prefillDraft returns true when the draft was persisted', () => {
    expect(prefillDraft('sess-8', 'x')).toBe(true)
  })

  it('prefillDraft returns false when localStorage is unavailable', () => {
    // 2026-11-29 裁决 F4：保存失败必须让调用方看见，不得静默失败
    const original = Storage.prototype.setItem
    Storage.prototype.setItem = () => {
      throw new Error('QuotaExceededError')
    }
    try {
      expect(prefillDraft('sess-7', 'x')).toBe(false)
    } finally {
      Storage.prototype.setItem = original
    }
  })

  it('prefillDraft survives a localStorage failure (privacy mode)', () => {
    const original = Storage.prototype.setItem
    Storage.prototype.setItem = () => {
      throw new Error('QuotaExceededError')
    }
    try {
      expect(() => prefillDraft('sess-7', 'x')).not.toThrow()
    } finally {
      Storage.prototype.setItem = original
    }
  })

  it('openForkedSession propagates a metadata-fetch failure (store contract)', async () => {
    // session store 的 openSession 在元数据拉取失败时**显式 rethrow**
    // （session.ts:331-334）——「打开失败要报错」，不是静默吞掉。
    await expect(openForkedSession('new-1')).rejects.toThrow('metadata unavailable')
  })

  it('openForkedSession registers the fetched session metadata when available', async () => {
    get.mockResolvedValueOnce({
      id: 'new-1',
      title: 'forked',
      created_at: 1,
      updated_at: 2,
      message_count: 5,
    })
    await openForkedSession('new-1')
    const state = useSessionStore.getState()
    expect(state.sessions.some((s) => s.id === 'new-1')).toBe(true)
  })
})

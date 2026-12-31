import { create } from 'zustand'

export type SSEConnectionStatus = 'connecting' | 'connected' | 'disconnected'

interface SSEState {
  status: SSEConnectionStatus
  /** Sessions whose SSE connection is still in the replay segment (before
   *  the backend's replay.done sentinel). Components with live-only side
   *  effects (e.g. Composer auto-dispatch) must stay idle while true. */
  replayingSessions: Set<string>
  /** Sessions whose chat history is being (re)loaded to the message store;
   *  handlers that react to store changes must not treat that snapshot as
   *  live tool results. */
  hydratingSessions: Set<string>
  setStatus: (status: SSEConnectionStatus) => void
  setSessionReplaying: (sessionId: string, replaying: boolean) => void
  setSessionHydrating: (sessionId: string, hydrating: boolean) => void
}

function withMembership(set: Set<string>, id: string, present: boolean): Set<string> {
  if (set.has(id) === present) return set
  const next = new Set(set)
  if (present) next.add(id)
  else next.delete(id)
  return next
}

export const useSSEStore = create<SSEState>()((set) => ({
  status: 'disconnected',
  replayingSessions: new Set<string>(),
  hydratingSessions: new Set<string>(),
  setStatus: (status) => set({ status }),
  setSessionReplaying: (sessionId, replaying) =>
    set((state) => {
      const next = withMembership(state.replayingSessions, sessionId, replaying)
      return next === state.replayingSessions ? {} : { replayingSessions: next }
    }),
  setSessionHydrating: (sessionId, hydrating) =>
    set((state) => {
      const next = withMembership(state.hydratingSessions, sessionId, hydrating)
      return next === state.hydratingSessions ? {} : { hydratingSessions: next }
    }),
}))

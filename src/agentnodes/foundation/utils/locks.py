"""Per-key asyncio.Lock map — shared implementation.

Why this lives in L4 `foundation/utils/`: two kernel modules need the exact
same thing and **cannot** share it inside kernel.

- `kernel/session/state/cache.py::SessionLockMap`
- `kernel/agent/compact/core.py::_CompactLockMap`

A kernel-internal sharing direction does not exist: `kernel.agent.compact.core`
importing `kernel.session.state.cache` would create a **module-level import
cycle** — `agent.compact.core` → `kernel.session` (package `__init__`) →
`session.service` → `agent.compact.core` (`session/service.py` imports
`_compact_locks`). `scripts/arch/check_kernel_scc.py` hard-fails such cycles.
Both directions therefore point **down** to L4, which is cycle-free.

The implementation is deliberately generic (**keyed**, not session-specific) so
L4 carries no domain semantics — cf. `foundation/utils/ids.py`, which already
defines `SessionId`.
"""

from __future__ import annotations

import asyncio


class KeyedLockMap:
    """One `asyncio.Lock` per key, created lazily, guarded by a meta lock.

    Guarantees:
    - `get(key)` always returns **the same** lock for the same key;
    - different keys never block each other;
    - `clear(key)` drops the lock (the next `get` creates a fresh one).
    """

    def __init__(self) -> None:
        self._locks: dict[str, asyncio.Lock] = {}
        self._meta_lock = asyncio.Lock()

    async def get(self, session_id: str) -> asyncio.Lock:
        """Return the lock for `session_id`, creating it on first use."""
        async with self._meta_lock:
            if session_id not in self._locks:
                self._locks[session_id] = asyncio.Lock()
            return self._locks[session_id]

    async def clear(self, session_id: str) -> None:
        """Drop the lock for `session_id` (no-op if absent)."""
        async with self._meta_lock:
            self._locks.pop(session_id, None)


__all__ = ["KeyedLockMap"]

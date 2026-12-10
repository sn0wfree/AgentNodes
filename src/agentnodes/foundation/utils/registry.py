"""Generic typed Registry — a typed base for registries.

DSH-inspired: provides lookup, iteration, filtering, and size queries on a
generic ``dict[str, T]`` backing store.

**Adoption status (2026-12-10, AST 实测)**: this base class currently has
**0 production consumers** in `src/` — the 12 hand-rolled registries that
carry domain state (instance caches, secondary indexes, dependency
topologies) were *not* migrated, because folding that state into a generic
container is a net loss. Migrating them is a separate decision, not a
mechanical cleanup; see `docs/design/code-factory-registry-reuse-20261210.md`
§2.2. The class is kept as a usable building block for *new* registries.

Usage::

    from agentnodes.foundation.utils.registry import Registry

    class ToolRegistry(Registry[BaseTool]):
        def register(self, tool):
            super().register(tool.name, tool)
"""

from __future__ import annotations

import copy
from typing import Callable, Generic, Iterator, Optional, TypeVar

T = TypeVar("T")


class Registry(Generic[T]):
    """Generic typed registry with lookup, iteration, and filtering.

    Subclass and override ``register()`` for custom registration logic
    (e.g. collecting briefs, validating names).
    """

    def __init__(self) -> None:
        self._items: dict[str, T] = {}

    def register(self, key: str, item: T) -> None:
        """Register an item under the given key."""
        self._items[key] = item

    def get(self, key: str) -> Optional[T]:
        """Retrieve an item by key."""
        return self._items.get(key)

    def remove(self, key: str) -> Optional[T]:
        """Remove and return an item by key."""
        return self._items.pop(key, None)

    def all_items(self) -> list[T]:
        """All registered items (stable order)."""
        return list(self._items.values())

    def keys(self) -> list[str]:
        """All registered keys (stable order)."""
        return list(self._items.keys())

    def items(self) -> Iterator[tuple[str, T]]:
        """Iterate over (key, item) pairs."""
        return iter(self._items.items())

    def filter(self, predicate: Callable[[str, T], bool]) -> dict[str, T]:
        """Return items matching the predicate."""
        return {k: v for k, v in self._items.items() if predicate(k, v)}

    def restricted(
        self,
        *,
        deny: set[str] | None = None,
        allow: set[str] | None = None,
    ) -> Registry[T]:
        """Return a new registry with items filtered (immutable variant).

        The result is **the same concrete class** as `self` — the previous
        implementation hard-coded `Registry()`, which silently dropped a
        subclass's custom methods.

        **状态是拷贝，不是共享**：实例壳浅拷贝后，每个**容器属性**
        （`dict` / `list` / `set`）都拿到自己的副本，
        所以改副本（如子类的二级索引）不会漏回原对象。注册进去的
        **item 本身按引用共享** —— 它们是登记值，不是注册表状态。
        """
        new = copy.copy(self)
        for key, value in list(new.__dict__.items()):
            if isinstance(value, (dict, list, set)):
                new.__dict__[key] = copy.copy(value)
        new._items = dict(self._items)
        if deny:
            for k in deny:
                new._items.pop(k, None)
        if allow:
            allowed = set(allow)
            new._items = {k: v for k, v in new._items.items() if k in allowed}
        return new

    def __len__(self) -> int:
        return len(self._items)

    def __contains__(self, key: str) -> bool:
        return key in self._items

    def __iter__(self) -> Iterator[str]:
        return iter(self._items)

    def __repr__(self) -> str:
        return f"{type(self).__name__}({len(self._items)} items)"


__all__ = ["Registry"]

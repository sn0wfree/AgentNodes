"""活跃基因组版本链的持有位（kernel 侧）。

**为什么需要这个模块**：`apps.evolution.skill_memory.resolve()` 的
`source` 参数决定它读到什么——不传 `source` 时它返回空配置
（"未启用 RSI"的默认路径）。装配根把 `GenomeVersionStore` 建出来之后，
resolver 必须能找到**同一个实例**，否则版本链是死的：

    validation_gate.activate() → 升版
    skill_memory.resolve()     → 读到空配置（因为没人给它 source）

这正是本轮接线的第二个断点——第一版只把 store 挂到 Gateway 上，
resolver 依旧拿不到它，链路看着通了、实际空转。

**方向**：apps 主动 import kernel（L2→L3，合法）。kernel 不认识 apps。

**按 workspace 隔离**（2026-12-06 修 F16）：基因组的**存储**是按 workspace
建的（`interfaces/gateway_wiring.py` 按
`<workspace>/<profile-home>/genome` 建 store），持有位却曾是**进程级单槽**：
同进程注册第二个 workspace 会把第一个挤出全局槽，读侧于是可能串用别的工作区
的生效配置（A 工作区读到 B 工作区的配置）。现在持有位按 workspace 键分槽，
各 workspace 各读各的，后注册者不再挤掉先注册者。
"""

from __future__ import annotations

import logging
import os
import threading
from typing import Any

logger = logging.getLogger(__name__)

_lock = threading.RLock()

#: workspace 键 → 生效的版本链。**`None` 键 = 默认槽**
#: （没有 workspace 上下文的调用方走这里）。
_slots: dict[str | None, Any] = {}

#: "多 workspace 时无归属读取"只告警一次——否则每次装配都刷一条。
_ambiguous_warned = False


def _workspace_key(workspace: Any) -> str | None:
    """把 workspace 归一成槽键。

    **规范化规则**（同一 workspace 的不同写法必须落进同一个槽）：

    - `None` / 空串 / 纯空白 → `None`（默认槽）。
    - `str` / `os.PathLike` → `os.path.normcase(os.path.abspath(...))`：
      相对路径按**调用时刻的工作目录**展开成绝对路径；Windows 上大小写
      不敏感（`normcase` 折叠大小写并统一分隔符）；**不**解析符号链接
      （同一目录的两个链接算两个 workspace——链接目标变了槽位不该跟着漂）。
    - 其他类型 → `TypeError`（显式失败，不静默塞进默认槽）。

    :param workspace: workspace 根（`str` / `Path` / `None`）。
    """
    if workspace is None:
        return None
    if isinstance(workspace, (str, os.PathLike)):
        text = os.fspath(workspace)
    else:
        raise TypeError(
            "workspace must be str | PathLike | None, got "
            f"{type(workspace).__name__}"
        )
    text = text.strip()
    if not text:
        return None
    return os.path.normcase(os.path.abspath(text))


def set_active_genome(
    store: Any | None, *, workspace: str | os.PathLike[str] | None = None
) -> None:
    """登记（/ 撤销）某个 workspace 的基因组版本链。

    :param store: 版本链；`None` = **撤销**该 workspace 的登记。
    :param workspace: 归属 workspace；`None` / 空串 = **默认槽**
        （没有 workspace 上下文的调用方）。

    **同名不互踩**：登记 workspace A 不会挤掉 workspace B——两个 workspace
    各自一槽，各读各的。
    """
    key = _workspace_key(workspace)
    with _lock:
        if store is None:
            _slots.pop(key, None)
        else:
            _slots[key] = store


def get_active_genome(
    workspace: str | os.PathLike[str] | None = None,
) -> Any | None:
    """返回生效的版本链；未登记 / 无法归属时为 `None`。

    **归属规则**（不得静默串用）：

    1. 给了 workspace → **只**读那个 workspace 的槽。没登记就是 `None`
       （=「未启用 RSI」的默认路径），**绝不**回落到别的 workspace 的槽。
    2. 没给 workspace（默认槽）→ ① 默认槽有登记就读它；② 否则进程内
       **恰好只有**一个 workspace 槽时读它（单 workspace 进程的既有行为
       不变）；③ 两个及以上 workspace 槽时返回 `None`——归属判不出来，
       宁可空配置也不猜一个（宁可少生效，不可串用）。
    """
    global _ambiguous_warned
    key = _workspace_key(workspace)
    with _lock:
        if key is not None:
            return _slots.get(key)
        default = _slots.get(None)
        if default is not None:
            return default
        scoped = [v for k, v in _slots.items() if k is not None]
        if len(scoped) == 1:
            return scoped[0]
        if scoped and not _ambiguous_warned:
            _ambiguous_warned = True
            logger.warning(
                "genome_runtime: %d workspaces registered; unscoped read is "
                "ambiguous -> None (callers must pass workspace)",
                len(scoped),
            )
        return None


def reset_active_genome() -> None:
    """清空全部登记（测试用）。"""
    global _ambiguous_warned
    with _lock:
        _slots.clear()
        _ambiguous_warned = False


__all__ = ["get_active_genome", "reset_active_genome", "set_active_genome"]

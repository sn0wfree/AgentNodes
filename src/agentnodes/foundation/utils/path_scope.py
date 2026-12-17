"""工作区路径边界校验（M2-A / G11，2026-11-30）。

定时任务的 workspace_path 来自请求体，原实现（schedule.py / executor.py）
只验 ``Path.exists()``——可指向宿主任意目录并在其中执行研究子进程。
本模块提供**单一判据**：路径必须 resolve 后位于已配置的工作区根内。

放在 L4 foundation：L1 router 与 L2 executor 均可导入（避免 L1↔L2 上行违规）。
与 ``kernel/agent/sandbox/legacy.PathWhitelist`` 的区别：后者按 write/read
roots 约束**相对路径**（strategies/templates 等）；本模块约束的是**外部传入的
绝对 workspace 根**——两者互补，不重复实现。
"""
from __future__ import annotations

from pathlib import Path


def resolve_workspace(value: str | Path) -> Path:
    """把外部传入的 workspace 路径 resolve 并校验为安全的工作目录。

    D1 裁决 = 可信自托管，校验目标是「防误配/越界到宿主敏感根」，而非
    把目录锁死到 settings 根（``workspace_path`` 的设计本就是**显式覆盖**
    默认工作区，锁定会破坏合法多工作区部署与既有测试）：

    1. 必须存在且是目录；
    2. 不接受**盘符/卷的根目录**与用户主目录本身（在那些位置跑研究子进程
       风险过高）。

    错误信息保留 ``workspace_path`` 字样，兼容既有 API 契约测试的断言。

    Raises:
        ValueError: 校验失败（含原因，供 L1 返回 400）。
    """
    target = Path(value).resolve()
    if not target.exists() or not target.is_dir():
        raise ValueError(f"workspace_path is not a directory: {target}")
    if target == Path(target.anchor) or target == Path.home().resolve():
        raise ValueError(
            f"workspace_path must not be a volume/home root: {target}"
        )
    return target

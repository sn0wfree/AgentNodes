"""变更集审阅闸（L3）：工具内阻塞等待**逐文件**裁决。

Q3 拍板：审阅闸在工具内阻塞等待，**复用** ``PermissionGateway`` 的异步
future + SSE，不在同步路径等；超时即拒绝（网关既有语义）；同步执行路径
fail-closed（拒绝而不是静默放行）。

与权限闸的分工：权限闸判「这个工具能不能碰这些路径」（规则/模式），审阅闸
让用户**逐文件**批准或拒绝这一批改动。两者共用同一个 gateway，但键不同：

- 权限闸：``ctx.tool_call_id``（工具调用级，规则裁决）
- 审阅闸：``changeset:<set_id>``（变更集级，逐文件裁决）

逐文件裁决经 ``PermissionResponse.extra["decisions"]`` 回来
（``{path: "approve" | "reject"}``）——``PermissionResponse.extra`` 就是为此
类附加载荷预留的字段，不新增 wire 字段。
"""
from __future__ import annotations

import logging
from typing import Any, Iterable

from agentnodes.kernel.agent.changeset.model import ChangeSet

logger = logging.getLogger(__name__)

#: 审阅闸在网关里的键前缀（与真实 tool_call_id 区分，respond 端点按约定反推）。
REVIEW_KEY_PREFIX = "changeset:"

#: 需要审阅的最小文件数：单文件改动由权限闸覆盖，不再单独弹审阅。
MIN_REVIEW_FILES = 2

DECISION_APPROVE = "approve"
DECISION_REJECT = "reject"


def review_request_id(set_id: str) -> str:
    """审阅闸的网关键：``changeset:<set_id>``。"""
    return f"{REVIEW_KEY_PREFIX}{set_id}"


def set_id_from_review_id(review_id: str) -> str | None:
    """``changeset:<set_id>`` → set_id；不是审阅键则 None。"""
    if not isinstance(review_id, str) or not review_id.startswith(REVIEW_KEY_PREFIX):
        return None
    set_id = review_id[len(REVIEW_KEY_PREFIX):]
    return set_id or None


def review_gateway(ctx: Any) -> Any | None:
    """取审批网关（无 → None）。审阅闸的唯一依赖。"""
    gateway = getattr(ctx, "permission_gateway", None)
    if gateway is None or not callable(getattr(gateway, "request", None)):
        return None
    return gateway


def review_required(ctx: Any, file_count: int) -> bool:
    """多文件 + 有审批通道 ⇒ 必须走审阅闸。"""
    return review_gateway(ctx) is not None and file_count >= MIN_REVIEW_FILES


def review_args(change_set: ChangeSet) -> dict[str, Any]:
    """审阅请求的 args（小载荷：只带路径/op/状态，diff 走变更集 API）。

    ``PermissionGateway.request`` 会把 args 落库并随 SSE 下发；diff 全文可以
    很大（每文件最多 64k），因此这里只给``change_set_id`` 与文件清单，前端
    据 id 拉 ``GET /api/chat/changeset/{set_id}`` 取逐文件 diff。
    """
    return {
        "change_set_id": change_set.set_id,
        "files": [
            {"path": change.path, "op": change.op}
            for change in change_set.changes
        ],
    }


def _decisions_from_response(response: Any) -> dict[str, str] | None:
    """从 ``PermissionResponse.extra["decisions"]`` 取逐文件裁决。"""
    extra = getattr(response, "extra", None)
    if not isinstance(extra, dict):
        return None
    raw = extra.get("decisions")
    if not isinstance(raw, dict):
        return None
    out: dict[str, str] = {}
    for path, action in raw.items():
        if not isinstance(path, str) or not path:
            continue
        value = str(action or "").strip().lower()
        if value in (DECISION_APPROVE, DECISION_REJECT):
            out[path] = value
    return out or None


def approved_paths(
    change_set: ChangeSet,
    response: Any,
) -> frozenset[str]:
    """把网关响应折算成**完整**的批准集合。

    口径（Q2 连带语义 + 2026-12-14 复核修正）：

    - 逐文件裁决存在 ⇒ 只批准 explicitly approve 的文件（其余全部拒绝）；
    - **无逐文件裁决 ⇒ 空集合**（零落盘，fail-closed）；
    - 整体 deny ⇒ 空集合（零落盘）。

    为什么不再把「无裁决 + allow」折算成全批准：通用
    ``PermissionRequestDialog`` 的「允许一次」只表达「放行这个工具调用」，
    **不携带逐文件裁决**，也没有 diff 上下文（args 里只有路径清单）⇒ 推定
    「逐文件全批准」等于让绕开审阅 UI 的通用模态一键批准整批改动（复核缺陷 ②）。
    要批准就得走变更集 UI 的逐文件裁决（``POST /api/chat/changeset/{id}/respond``）。

    **返回的是完整集合**：调用方必须把它整体传给落盘段（``approved_paths=``），
    不能再用 ``None``——``None`` 在落盘段等于「不按文件过滤 ⇒ 全批准」，
    部分批准会退化成全批准（批次 ② 留下的接缝约束）。
    """
    all_paths = frozenset(change.path for change in change_set.changes)
    decisions = _decisions_from_response(response)
    if decisions is None:
        return frozenset()  # 无逐文件裁决 ⇒ 零落盘（不信任整体 allow）
    return frozenset(
        path for path, action in decisions.items()
        if action == DECISION_APPROVE and path in all_paths
    )


async def request_review(
    ctx: Any,
    change_set: ChangeSet,
) -> tuple[frozenset[str] | None, str | None]:
    """阻塞等待逐文件裁决。返回 ``(approved, error)``。

    - 无审阅通道（同步路径 / 单测直调）⇒ ``(None, None)``：调用方走自己的
      默认口径，且**必须**在需要审阅时自行 fail-closed（见 ``review_required``）；
    - 超时 / 整体拒绝 ⇒ ``(frozenset(), None)``：零落盘，不是异常；
    - 网关本身不可用（无 ``tool_call_id`` 契约等）⇒ ``(None, error)``。
    """
    gateway = review_gateway(ctx)
    if gateway is None:
        return None, None

    from agentnodes.kernel.permission.schema import (
        PermissionAction,
        PermissionDecision,
    )

    paths = [change.path for change in change_set.changes]
    decision = PermissionDecision(
        action=PermissionAction.ASK,
        target=", ".join(paths),
    )
    args = review_args(change_set)
    args["__session_id__"] = getattr(ctx, "session_id", "") or ""
    try:
        response = await gateway.request(
            tool_call_id=review_request_id(change_set.set_id),
            tool_name="edit",
            args=args,
            decision=decision,
        )
    except Exception as exc:  # noqa: BLE001 — 审阅通道故障必须上报，不能静默放行
        logger.warning("change set review failed for %s", change_set.set_id, exc_info=True)
        return None, f"review channel error: {type(exc).__name__}: {exc}"
    return approved_paths(change_set, response), None


def format_review_verdict(
    change_set: ChangeSet,
    approved: Iterable[str],
) -> str:
    """人类可读的一行裁决摘要（工具结果/错误文案共用）。"""
    approved_set = set(approved)
    kept = [c.path for c in change_set.changes if c.path in approved_set]
    dropped = [c.path for c in change_set.changes if c.path not in approved_set]
    parts = []
    if kept:
        parts.append("approved: " + ", ".join(kept))
    if dropped:
        parts.append("rejected: " + ", ".join(dropped))
    return "; ".join(parts) or "no files"

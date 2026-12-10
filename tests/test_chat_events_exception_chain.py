# -*- coding: utf-8 -*-
"""chat_events 内层重试失败的异常链回归网（routers/chat.py:668）。

缺陷形态：内层 except 未绑定变量，处理体却是 raise exc from exc —— 该 exc 来自
外层 404，于是「重试为什么失败」被整个丢弃，且 __cause__ 指向自身。
修法：except Exception as inner + raise exc from inner。

本文件钉三件事：
1. 重试失败时，对外抛出的仍是外层那个 404（HTTP 行为不变）；
2. 内层真实异常出现在 __cause__ 链上；
3. 链上除起点外不得再出现外层异常本身（不自指）。

把实现改回 raise exc from exc 会让第 2、3 条变红。
"""

from __future__ import annotations

import pytest
from fastapi import HTTPException


def _cause_chain(exc: BaseException) -> list[BaseException]:
    """沿 __cause__ 走到底；用 id 去重，防止自指链把遍历带进死循环。"""
    chain: list[BaseException] = []
    seen: set[int] = set()
    node: BaseException | None = exc
    while node is not None and id(node) not in seen:
        seen.add(id(node))
        chain.append(node)
        node = node.__cause__
    return chain


@pytest.mark.parametrize("fail_at", ["ensure_session_row", "second_enforce"])
async def test_retry_failure_is_chained_to_outer_404(monkeypatch, fail_at):
    """study_ 前缀 404 的重试失败时：外层仍抛同一个 404，内层挂成 __cause__。"""
    import agentnodes.interfaces.api.authz as authz
    import agentnodes.kernel.session.db as session_db
    from agentnodes.interfaces.api.routers import chat as chat_router

    outer = HTTPException(status_code=404, detail="session not found")
    inner = RuntimeError(f"{fail_at} boom")
    calls = {"enforce": 0, "ensure": 0}

    def _enforce(request, session_id):
        calls["enforce"] += 1
        if calls["enforce"] == 1:
            raise outer
        if fail_at == "second_enforce":
            raise inner
        return None

    def _ensure(db_path, session_id, title):
        calls["ensure"] += 1
        if fail_at == "ensure_session_row":
            raise inner

    monkeypatch.setattr(session_db, "_get_db_path", lambda: "unused.db")
    monkeypatch.setattr(authz, "enforce_session_owned", _enforce)
    monkeypatch.setattr(session_db, "ensure_session_row", _ensure)

    with pytest.raises(HTTPException) as excinfo:
        await chat_router.chat_events(session_id="study_abc", request=object())

    # 正向前提：真的进了重试分支（否则下面的链断言是空集合）
    assert calls["ensure"] == 1, "重试分支必须真的被进入"
    assert calls["enforce"] == (1 if fail_at == "ensure_session_row" else 2)

    raised = excinfo.value
    assert raised is outer, "对外抛出的必须还是外层那个 404"
    assert raised.status_code == 404

    assert raised.__cause__ is inner, "重试失败的真实原因必须挂到 __cause__"
    chain = _cause_chain(raised)
    assert inner in chain
    assert all(node is not raised for node in chain[1:]), "异常链上不得自指"


@pytest.mark.parametrize(
    ("session_id", "status_code"),
    [("plain_abc", 404), ("study_abc", 403)],
)
async def test_non_retryable_http_error_propagates_unchained(
    monkeypatch, session_id, status_code,
):
    """不进重试分支（非 study_ / 非 404）时原样裸抛，__cause__ 保持 None。"""
    import agentnodes.interfaces.api.authz as authz
    import agentnodes.kernel.session.db as session_db
    from agentnodes.interfaces.api.routers import chat as chat_router

    outer = HTTPException(status_code=status_code, detail="denied")

    def _enforce(request, sid):
        raise outer

    def _ensure(*args, **kwargs):
        raise AssertionError("不该进入重试分支")

    monkeypatch.setattr(session_db, "_get_db_path", lambda: "unused.db")
    monkeypatch.setattr(authz, "enforce_session_owned", _enforce)
    monkeypatch.setattr(session_db, "ensure_session_row", _ensure)

    with pytest.raises(HTTPException) as excinfo:
        await chat_router.chat_events(session_id=session_id, request=object())

    assert excinfo.value is outer
    assert excinfo.value.__cause__ is None

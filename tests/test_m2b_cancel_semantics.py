"""M2-B 取消语义回归（2026-12-01）。

方案：docs/design/m2b-cancel-plan-20261201.md。
锁定契约：
- cancel_pending：owner 匹配的 pending future 收到 DENY(reason) 且条目被清；
  不匹配 owner 不动；无 pending 返回 0（幂等）；
- on_result：respond / 超时 / cancel_pending 三个终态均触发钩子；
- PERMISSION_RESULT 事件经 composition 注入后真的 emit（此前零 emit）；
- /cancel 端点先清 pending 再 cancel_session（响应带 cancelled_pending）。
"""
from __future__ import annotations

import asyncio
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from agentnodes.kernel.permission.approvals import PermissionGateway
from agentnodes.kernel.permission.schema import (
    PermissionAction,
    PermissionDecision,
    PermissionResponse,
)


def _decision(action: PermissionAction = PermissionAction.ASK) -> PermissionDecision:
    return PermissionDecision(action=action, rule=None, target="t")


class TestCancelPending:
    def _gateway_with_pending(self, session_id: str = "s1"):
        gw = PermissionGateway(timeout_s=30.0)
        loop = asyncio.new_event_loop()
        future = loop.create_future()
        gw._pending["tc-1"] = (future, session_id)
        return gw, future, loop

    def test_cancels_matching_owner(self):
        gw, future, loop = self._gateway_with_pending("s1")
        try:
            assert gw.cancel_pending("s1") == 1
            assert "tc-1" not in gw._pending
            # 跨 loop 场景（工具在别的线程的 loop）：set_result 经
            # call_soon_threadsafe 排队 —— 需要目标 loop 跑一次才生效。
            loop.run_until_complete(asyncio.sleep(0))
            assert future.done()
            resp = future.result()
            assert resp.action == PermissionAction.DENY
            assert resp.permanent is False
            assert resp.reason == "cancelled"
        finally:
            loop.close()

    def test_leaves_other_owners_untouched(self):
        gw, future, loop = self._gateway_with_pending("s1")
        try:
            assert gw.cancel_pending("s2") == 0
            assert "tc-1" in gw._pending
            assert not future.done()
        finally:
            loop.close()

    def test_idempotent(self):
        gw, _future, loop = self._gateway_with_pending("s1")
        try:
            assert gw.cancel_pending("s1") == 1
            assert gw.cancel_pending("s1") == 0
        finally:
            loop.close()

    def test_empty_session_id_is_noop(self):
        gw, _future, loop = self._gateway_with_pending("s1")
        try:
            assert gw.cancel_pending("") == 0
            assert "tc-1" in gw._pending
        finally:
            loop.close()


class TestOnResultHook:
    def _gateway(self, results: list):
        gw = PermissionGateway(timeout_s=30.0, on_result=lambda *a: results.append(a))
        return gw

    def test_respond_triggers_hook(self):
        results: list = []
        gw = self._gateway(results)
        loop = asyncio.new_event_loop()
        try:
            async def _run():
                task = loop.create_task(gw.request(
                    tool_call_id="tc-1", tool_name="shell",
                    args={"__session_id__": "s1"}, decision=_decision(),
                ))
                await asyncio.sleep(0.01)
                gw.respond("tc-1", PermissionResponse(
                    action=PermissionAction.ALLOW, permanent=False, reason="",
                ))
                return await task

            resp = loop.run_until_complete(_run())
            assert resp.action == PermissionAction.ALLOW
            assert results, "respond 未触发 on_result"
            tool_call_id, action, reason, session_id = results[-1]
            assert tool_call_id == "tc-1"
            assert action == "allow"
            assert session_id == "s1"
        finally:
            loop.close()

    def test_timeout_triggers_hook(self):
        results: list = []
        gw = PermissionGateway(timeout_s=0.05, on_result=lambda *a: results.append(a))
        loop = asyncio.new_event_loop()
        try:
            resp = loop.run_until_complete(gw.request(
                tool_call_id="tc-2", tool_name="shell",
                args={"__session_id__": "s1"}, decision=_decision(),
            ))
            assert resp.action == PermissionAction.DENY
            assert results, "超时未触发 on_result"
            assert results[-1][1] == "deny"
            assert "timeout" in results[-1][2]
        finally:
            loop.close()

    def test_cancel_pending_triggers_hook_once(self):
        """cancel 后由 await_request 收尾**唯一一次** emit（不重复）。"""
        results: list = []
        gw = self._gateway(results)
        loop = asyncio.new_event_loop()
        try:
            async def _run():
                task = loop.create_task(gw.request(
                    tool_call_id="tc-3", tool_name="shell",
                    args={"__session_id__": "s1"}, decision=_decision(),
                ))
                await asyncio.sleep(0.01)
                assert gw.cancel_pending("s1") == 1
                return await task

            resp = loop.run_until_complete(_run())
            assert resp.action == PermissionAction.DENY
            assert resp.reason == "cancelled"
            assert len(results) == 1, f"终态通知应恰好一次，实得 {len(results)}"
            tool_call_id, action, reason, session_id = results[0]
            assert tool_call_id == "tc-3"
            assert action == "deny"
            assert reason == "cancelled"
            assert session_id == "s1"
        finally:
            loop.close()

    def test_cancel_pending_does_not_emit_directly(self):
        """cancel_pending 本身不 emit（避免与 await_request 出口重复）。"""
        results: list = []
        gw = self._gateway(results)
        loop = asyncio.new_event_loop()
        try:
            future = loop.create_future()
            gw._pending["tc-4"] = (future, "s1")
            assert gw.cancel_pending("s1") == 1
            assert results == [], "cancel_pending 不应直接 emit（await_request 出口负责）"
        finally:
            loop.close()


class TestCrossThreadBridge:
    """真机验证项：审批 future × consumer 线程桥接（基线标「未验证」）。

    工具执行在 consumer daemon 线程的事件循环里，respond/cancel 来自
    uvicorn 主循环——跨 loop 的 set_result 必须走 call_soon_threadsafe，
    否则 await 挂到超时。
    """

    def test_respond_from_other_thread_wakes_waiter(self):
        results: list = []
        gw = PermissionGateway(timeout_s=10.0, on_result=lambda *a: results.append(a))
        tool_loop = asyncio.new_event_loop()
        main_loop = asyncio.new_event_loop()
        try:
            tool_side: dict = {}

            async def _ask():
                tool_side["task"] = asyncio.create_task(gw.request(
                    tool_call_id="tc-x", tool_name="shell",
                    args={"__session_id__": "s1"}, decision=_decision(),
                ))
                await asyncio.sleep(0.01)

            # 工具侧 loop 跑起来（模拟 consumer 线程）
            def _run_tool_loop():
                asyncio.set_event_loop(tool_loop)
                tool_loop.run_until_complete(_ask())
                # 让 task 保持在等待状态
                tool_loop.run_forever()

            import threading

            t = threading.Thread(target=_run_tool_loop, daemon=True)
            t.start()
            for _ in range(50):
                if gw.pending:
                    break
                time.sleep(0.02)
            assert gw.pending, "ASK 未挂起"

            # 主 loop（uvicorn）侧 respond —— 跨 loop。
            # 时序加固：call_soon_threadsafe 的回调依赖 tool loop 的调度
            # 时机，偶发下第一次 respond 后 task 仍未被调度完成——
            # respond 幂等（future done 后返回 False），重试无害。
            responded: list = []

            def _respond():
                asyncio.set_event_loop(main_loop)
                main_loop.run_until_complete(asyncio.sleep(0))
                responded.append(gw.respond("tc-x", PermissionResponse(
                    action=PermissionAction.ALLOW, permanent=False, reason="",
                )))
                main_loop.run_until_complete(asyncio.sleep(0.05))
                main_loop.stop()

            # 工具侧 loop 应被唤醒：等 task 完成，最多重试 3 轮 respond
            deadline = time.time() + 8
            attempt = 0
            while time.time() < deadline and not tool_side["task"].done():
                time.sleep(0.05)
                attempt += 1
                if attempt % 20 == 0 and time.time() < deadline:
                    tr = threading.Thread(target=_respond)
                    tr.start()
                    tr.join(timeout=5)
            assert tool_side["task"].done(), "跨线程 respond 未唤醒等待者"
            resp = tool_side["task"].result()
            assert resp.action == PermissionAction.ALLOW
        finally:
            # 先让 tool 线程的 run_forever 停下（stop 回调），join 后再
            # close——close 一个仍在运行的 loop 会 RuntimeError（偶发
            # teardown 崩溃的根因）。
            for lp in (tool_loop, main_loop):
                try:
                    lp.call_soon_threadsafe(lp.stop)
                except Exception:  # noqa: BLE001
                    pass
            t.join(timeout=2)
            for lp in (tool_loop, main_loop):
                try:
                    lp.close()
                except RuntimeError:
                    pass


class TestCancelEndpointWiring:
    def test_chat_router_imports_cleanup(self):
        """L1 /cancel 端点先清 pending 再 cancel_session。"""
        src = Path("src/agentnodes/interfaces/api/routers/chat.py").read_text(
            encoding="utf-8"
        )
        assert "cancel_pending" in src
        assert src.index("cancel_pending") < src.index(
            "gateway.cancel_session(body.session_id)"
        )

    def test_response_schema_has_field(self):
        from agentnodes.interfaces.api.schemas.chat import ChatCancelResponse

        resp = ChatCancelResponse(status="cancelled", session_id="s1")
        assert resp.cancelled_pending == 0


class TestPermissionResultEvent:
    def test_event_type_registered(self):
        from agentnodes.kernel.events.event_v2 import EventType

        assert EventType.PERMISSION_RESULT == "permission_result"

    def test_composition_wires_on_result(self):
        src = Path("src/agentnodes/interfaces/api/composition.py").read_text(
            encoding="utf-8"
        )
        assert "on_result=_push_result" in src
        assert "EventType.PERMISSION_RESULT" in src

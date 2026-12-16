"""MCP client —— 面向**外部** MCP server 的协议客户端。

职责边界（刻意很窄）：

* **协议层**：`initialize` 握手、`tools/list` 列工具、`tools/call` 调工具；
* **传输层**：把上面的请求交给 :class:`MCPTransport`（stdio / http）；
* **不做**：不管理 server 生命周期之外的任何东西——**不沙箱、不审计、
  不限制 server 内部行为**（信任边界见 `foundation/config/mcp.py`）。

**握手容错**：MCP 规范要求 `initialize` 握手；但现实中存在不实现握手的
非合规 server（本仓自己的 `interfaces/mcp/server.py` 就是一个）。本 client
在握手**超时**时降级为「直接列工具」模式（:attr:`degraded`），并把这件事
**如实记日志**——不是静默假装成功。

**响应匹配**：请求按 id 匹配响应；服务端主动推的通知（无 id）被跳过。
"""
from __future__ import annotations

import itertools
import logging
import time
from typing import Any

from agentnodes.foundation.mcp.protocol import (
    MCP_PROTOCOL_VERSION,
    METHOD_INITIALIZE,
    METHOD_INITIALIZED,
    METHOD_TOOLS_CALL,
    METHOD_TOOLS_LIST,
    MCPProtocolError,
    MCPTimeoutError,
    MCPTransportError,
    make_notification,
    make_request,
)
from agentnodes.foundation.mcp.transport import MCPTransport

logger = logging.getLogger(__name__)

__all__ = ["MCPClient"]


class MCPClient:
    """一个外部 MCP server 的客户端会话。"""

    def __init__(
        self,
        transport: MCPTransport,
        *,
        client_name: str = "agentnodes",
        client_version: str = "0.7.0",
        timeout_s: float = 30.0,
        handshake_timeout_s: float = 5.0,
    ) -> None:
        self.transport = transport
        self.client_name = client_name
        self.client_version = client_version
        self.timeout_s = float(timeout_s)
        self.handshake_timeout_s = float(handshake_timeout_s)
        self._ids = itertools.count(1)
        self._initialized = False
        #: 握手降级（服务端不实现 initialize）时为 True。
        self.degraded = False
        #: 服务端在 initialize 响应里自报的版本 / 身份（如实保留）。
        self.server_info: dict[str, Any] = {}

    # ── 生命周期 ────────────────────────────────────────────────

    def initialize(self) -> dict[str, Any]:
        """握手。返回服务端信息；服务端不实现握手时降级（返回空 dict）。"""
        if self._initialized:
            return self.server_info
        self.transport.start()
        params = {
            "protocolVersion": MCP_PROTOCOL_VERSION,
            "capabilities": {},
            "clientInfo": {"name": self.client_name, "version": self.client_version},
        }
        try:
            result = self._rpc(METHOD_INITIALIZE, params, timeout_s=self.handshake_timeout_s)
        except MCPTimeoutError:
            self.degraded = True
            self._initialized = True
            logger.warning(
                "MCP server did not answer initialize within %.1fs — "
                "continuing in degraded mode (tools/list still attempted)",
                self.handshake_timeout_s,
            )
            return {}
        except MCPProtocolError as exc:
            self.degraded = True
            self._initialized = True
            logger.warning("MCP server rejected initialize (%s) — degraded mode", exc)
            return {}
        self._initialized = True
        self.server_info = dict(result) if isinstance(result, dict) else {}
        try:
            self.transport.send(make_notification(METHOD_INITIALIZED))
        except MCPTransportError:
            logger.debug("sending initialized notification failed", exc_info=True)
        return self.server_info

    def close(self) -> None:
        """关闭传输（幂等）。"""
        self.transport.close()

    # ── 工具面 ──────────────────────────────────────────────────

    def list_tools(self) -> list[dict[str, Any]]:
        """列出服务端提供的工具（原始 MCP 定义）。"""
        self.initialize()
        result = self._rpc(METHOD_TOOLS_LIST, {})
        tools = result.get("tools") if isinstance(result, dict) else None
        if not isinstance(tools, list):
            return []
        return [t for t in tools if isinstance(t, dict)]

    def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        """调用一个远程工具，返回原始 MCP 结果。"""
        self.initialize()
        result = self._rpc(
            METHOD_TOOLS_CALL,
            {"name": name, "arguments": dict(arguments or {})},
        )
        return result if isinstance(result, dict) else {"content": [{"type": "text", "text": str(result)}]}

    # ── 内部 ────────────────────────────────────────────────────

    def _rpc(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        timeout_s: float | None = None,
    ) -> Any:
        """发一条请求并等它的响应（按 id 匹配）。"""
        request_id = next(self._ids)
        self.transport.send(make_request(request_id, method, params))
        deadline = time.monotonic() + (self.timeout_s if timeout_s is None else timeout_s)
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise MCPTimeoutError(f"MCP request {method} timed out")
            message = self.transport.receive(timeout_s=remaining)
            if message is None:
                raise MCPTimeoutError(f"MCP request {method} timed out")
            if message.get("id") != request_id:
                # 服务端通知 / 迟到的响应：跳过，继续等自己的那条。
                logger.debug("ignoring unrelated MCP message: %s", str(message)[:120])
                continue
            if "error" in message:
                error = message.get("error")
                raise MCPProtocolError(f"MCP {method} failed: {error}")
            return message.get("result")

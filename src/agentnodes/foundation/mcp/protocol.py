"""MCP wire primitives — JSON-RPC 2.0 message layer（client 侧）。

**为什么自己写而不引第三方 SDK**：`foundation` 是 L4 基础设施层，仓内既有
依赖里没有 MCP SDK（`pyproject.toml` 无 `mcp`）；引入 SDK 会把
「协议版本 / 传输细节 / 依赖升级」三件事绑死在外部包的版本节奏上，而本仓
真正需要的 MCP 面很小（`initialize` / `tools/list` / `tools/call`）。
本模块只依赖标准库，协议面收敛到**能证明的那部分**。

**协议口径**：MCP 走 JSON-RPC 2.0；`stdio` 传输的帧是**换行分隔的 JSON**
（不是 LSP 的 `Content-Length` 头）；`streamable HTTP` 传输是
`POST` + JSON-RPC body，响应可能是 `application/json` 或
`text/event-stream`（SSE 帧）。

**非 JSON-RPC 消息的容错**：服务端偶尔会往 stdout 打印横幅 / 日志行。
本层把「不是 JSON-RPC 的行」当作**噪声**丢弃（:func:`is_rpc_message`
判定），而不是让整条连接崩掉——真实 MCP server 的 stdout 是协议通道，
但现实中混进非协议输出是常态。
"""

from __future__ import annotations

import json
from typing import Any

__all__ = [
    "JSONRPC_VERSION",
    "MCP_PROTOCOL_VERSION",
    "METHOD_INITIALIZE",
    "METHOD_INITIALIZED",
    "METHOD_TOOLS_CALL",
    "METHOD_TOOLS_LIST",
    "MCPError",
    "MCPProtocolError",
    "MCPTimeoutError",
    "MCPTransportError",
    "decode_message",
    "encode_message",
    "is_rpc_message",
    "make_notification",
    "make_request",
]


#: JSON-RPC 2.0 —— MCP 规定的版本号。
JSONRPC_VERSION = "2.0"

#: 本客户端声明的 MCP 协议版本（2025-06-18 = streamable HTTP 时代）。
#: 服务端返回的版本若不同，client **不强制**（MCP 允许服务端回落到更早
#: 版本），但会在 initialize 结果里如实保留服务端版本。
MCP_PROTOCOL_VERSION = "2025-06-18"

METHOD_INITIALIZE = "initialize"
METHOD_INITIALIZED = "notifications/initialized"
METHOD_TOOLS_LIST = "tools/list"
METHOD_TOOLS_CALL = "tools/call"


class MCPError(RuntimeError):
    """MCP client 侧错误基类。"""


class MCPProtocolError(MCPError):
    """协议层错误：消息不合法 / 服务端返回 JSON-RPC error。"""


class MCPTimeoutError(MCPError):
    """等待服务端响应超时。"""


class MCPTransportError(MCPError):
    """传输层错误：进程退出 / 连接断开 / HTTP 失败。"""


def make_request(request_id, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    """构造一条 JSON-RPC 请求。"""
    msg: dict[str, Any] = {"jsonrpc": JSONRPC_VERSION, "id": request_id, "method": method}
    if params is not None:
        msg["params"] = params
    return msg


def make_notification(method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    """构造一条 JSON-RPC 通知（无 id，服务端不回复）。"""
    msg: dict[str, Any] = {"jsonrpc": JSONRPC_VERSION, "method": method}
    if params is not None:
        msg["params"] = params
    return msg


def encode_message(message: dict[str, Any]) -> str:
    """把消息编码成一行 JSON（`stdio` 传输的帧格式）。"""
    return json.dumps(message, ensure_ascii=False)


def decode_message(raw: str) -> dict[str, Any]:
    """解析一行 JSON。

    Raises:
        MCPProtocolError: 不是合法 JSON，或顶层不是对象。
    """
    text = raw.strip()
    if not text:
        raise MCPProtocolError("empty message")
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise MCPProtocolError(f"invalid JSON message: {exc}") from exc
    if not isinstance(data, dict):
        raise MCPProtocolError("JSON-RPC message must be an object")
    return data


def is_rpc_message(message: Any) -> bool:
    """是否是 JSON-RPC 消息。

    **宽松判定**：规范要求每条消息带 `jsonrpc: "2.0"`，但现实中不少
    server（含本仓自己的 `interfaces/mcp/server.py`）回的响应只有
    `{"id": .., "result": ..}`。因此判定放宽为「带 `jsonrpc`，或带
    `id` / `method` / `result` / `error` 之一」。

    非 JSON-RPC 的对象（服务端横幅、日志行）返回 False——调用方据此
    **丢弃**而不是报错。
    """
    if not isinstance(message, dict):
        return False
    if "jsonrpc" in message:
        return True
    return any(key in message for key in ("id", "method", "result", "error"))

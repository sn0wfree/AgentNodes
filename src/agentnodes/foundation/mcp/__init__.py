"""MCP client 侧基础设施（L4 foundation）：协议 + 传输 + 客户端。

**只做客户端**。server 侧在 `interfaces/mcp/`（L1）——两半互不依赖：
foundation 不知道 `agentnodes` 有 server 侧，server 侧也不 import 本包。

模块：
    protocol.py   JSON-RPC 2.0 消息原语（MCP 线协议）
    transport.py  stdio（子进程管道）/ streamable HTTP 传输
    client.py     `MCPClient`：握手、列工具、调工具

信任边界见 `foundation/config/mcp.py`。
"""

from agentnodes.foundation.mcp.client import MCPClient
from agentnodes.foundation.mcp.protocol import (
    MCPError,
    MCPProtocolError,
    MCPTimeoutError,
    MCPTransportError,
)
from agentnodes.foundation.mcp.transport import HttpTransport, MCPTransport, StdioTransport

__all__ = [
    "HttpTransport",
    "MCPClient",
    "MCPError",
    "MCPProtocolError",
    "MCPTimeoutError",
    "MCPTransport",
    "MCPTransportError",
    "StdioTransport",
]

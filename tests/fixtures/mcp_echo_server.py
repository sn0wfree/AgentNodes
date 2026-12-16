#!/usr/bin/env python
"""测试用的**合规** MCP server（stdio 传输，换行分隔 JSON-RPC 2.0）。

它实现了本仓 MCP client 用到的最小协议面：

* `initialize` —— 返回 protocolVersion / capabilities / serverInfo；
* `notifications/initialized` —— 忽略；
* `tools/list` —— 返回三个工具：`echo` / `add` / `boom`；
* `tools/call` —— 按名字分派。

**它是独立进程**：用
`python tests/fixtures/mcp_echo_server.py` 启动，
`stdin` 收请求、`stdout` 回响应（stdout 只走协议帧，日志走 stderr）。
"""

from __future__ import annotations

import json
import sys

TOOLS = [
    {
        "name": "echo",
        "description": "回显传入的文本",
        "inputSchema": {
            "type": "object",
            "properties": {"text": {"type": "string", "description": "要回显的文本"}},
            "required": ["text"],
        },
    },
    {
        "name": "add",
        "description": "两数相加",
        "inputSchema": {
            "type": "object",
            "properties": {
                "a": {"type": "number", "description": "加数"},
                "b": {"type": "number", "description": "被加数"},
            },
            "required": ["a", "b"],
        },
    },
    {
        "name": "boom",
        "description": "总是返回错误（测错误路径）",
        "inputSchema": {"type": "object", "properties": {}},
    },
]


def _handle_tool_call(params: dict) -> dict:
    name = params.get("name", "")
    args = params.get("arguments") or {}
    if name == "echo":
        return {"content": [{"type": "text", "text": str(args.get("text", ""))}]}
    if name == "add":
        total = float(args.get("a", 0)) + float(args.get("b", 0))
        return {"content": [{"type": "text", "text": str(total)}]}
    if name == "boom":
        return {"content": [{"type": "text", "text": "tool exploded"}], "isError": True}
    return {"content": [{"type": "text", "text": f"unknown tool: {name}"}], "isError": True}


def main() -> int:
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            request = json.loads(line)
        except json.JSONDecodeError:
            continue
        method = request.get("method", "")
        request_id = request.get("id")
        if request_id is None:
            # 通知：无响应
            continue
        params = request.get("params") or {}
        if method == "initialize":
            result = {
                "protocolVersion": params.get("protocolVersion", "2025-06-18"),
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "mcp-echo-fixture", "version": "1.0.0"},
            }
        elif method == "tools/list":
            result = {"tools": TOOLS}
        elif method == "tools/call":
            result = _handle_tool_call(params)
        elif method == "ping":
            result = {}
        else:
            response = {
                "jsonrpc": "2.0",
                "id": request_id,
                "error": {"code": -32601, "message": f"method not found: {method}"},
            }
            print(json.dumps(response), flush=True)
            continue
        print(json.dumps({"jsonrpc": "2.0", "id": request_id, "result": result}), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

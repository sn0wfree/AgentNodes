"""MCP **client** 侧测试：协议原语 + stdio 传输 + streamable HTTP 传输。

真实子进程 / 真实 HTTP 服务端——不 mock 传输层（mock 掉就测不出协议问题）。
"""

from __future__ import annotations

import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from agentnodes.foundation.mcp.client import MCPClient
from agentnodes.foundation.mcp.protocol import (
    MCPProtocolError,
    decode_message,
    encode_message,
    is_rpc_message,
    make_notification,
    make_request,
)
from agentnodes.foundation.mcp.transport import HttpTransport, StdioTransport

FIXTURE_SERVER = Path(__file__).parent / "fixtures" / "mcp_echo_server.py"


# ── 协议原语 ────────────────────────────────────────────────────────


class TestProtocolPrimitives:
    def test_request_shape(self):
        msg = make_request(7, "tools/list", {})
        assert msg["jsonrpc"] == "2.0"
        assert msg["id"] == 7
        assert msg["method"] == "tools/list"

    def test_notification_has_no_id(self):
        msg = make_notification("notifications/initialized")
        assert "id" not in msg

    def test_encode_decode_roundtrip(self):
        msg = make_request(1, "tools/call", {"name": "x", "arguments": {}})
        assert decode_message(encode_message(msg)) == msg

    def test_decode_invalid_json_raises(self):
        with pytest.raises(MCPProtocolError):
            decode_message("{not json")

    def test_is_rpc_message_accepts_spec_and_legacy_shapes(self):
        assert is_rpc_message({"jsonrpc": "2.0", "id": 1, "result": {}})
        # 非合规 server（本仓 interfaces/mcp/server.py 就是）回的响应没有 jsonrpc
        assert is_rpc_message({"id": 1, "result": {}})
        # 横幅 / 日志行不是协议消息
        assert not is_rpc_message({"server": "x", "tools": []})
        assert not is_rpc_message("plain text")


# ── stdio 传输（真实子进程）────────────────────────────────────────


class TestStdioTransport:
    def test_lists_and_calls_tools(self):
        transport = StdioTransport(
            sys.executable, [str(FIXTURE_SERVER)], timeout_s=20
        )
        client = MCPClient(transport, timeout_s=20)
        try:
            info = client.initialize()
            assert info["serverInfo"]["name"] == "mcp-echo-fixture"
            assert client.degraded is False
            names = [t["name"] for t in client.list_tools()]
            assert names == ["echo", "add", "boom"]
            result = client.call_tool("add", {"a": 2, "b": 3})
            assert result["content"][0]["text"] == "5.0"
        finally:
            client.close()

    def test_error_result_is_reported_as_iserror(self):
        transport = StdioTransport(sys.executable, [str(FIXTURE_SERVER)], timeout_s=20)
        client = MCPClient(transport, timeout_s=20)
        try:
            result = client.call_tool("boom", {})
            assert result["isError"] is True
        finally:
            client.close()

    def test_server_without_handshake_degrades_but_still_lists_tools(self, tmp_path):
        """不实现 initialize 的 server 走降级模式——仍能列工具。"""
        script = tmp_path / "no_handshake_server.py"
        script.write_text(
            "import json, sys\n"
            "for line in sys.stdin:\n"
            "    line = line.strip()\n"
            "    if not line:\n"
            "        continue\n"
            "    req = json.loads(line)\n"
            "    if req.get('id') is None:\n"
            "        continue\n"
            "    if req.get('method') == 'initialize':\n"
            "        continue\n"
            "    if req.get('method') == 'tools/list':\n"
            "        result = {'tools': [{'name': 'ping_tool', 'description': 'd',"
            " 'inputSchema': {'type': 'object', 'properties': {}}}]}\n"
            "    else:\n"
            "        result = {}\n"
            "    print(json.dumps({'id': req['id'], 'result': result}), flush=True)\n",
            encoding="utf-8",
        )
        transport = StdioTransport(sys.executable, [str(script)], timeout_s=20)
        client = MCPClient(transport, timeout_s=20, handshake_timeout_s=1.0)
        try:
            client.initialize()
            assert client.degraded is True
            assert [t["name"] for t in client.list_tools()] == ["ping_tool"]
        finally:
            client.close()

    def test_send_before_start_raises(self):
        transport = StdioTransport(sys.executable, [str(FIXTURE_SERVER)])
        with pytest.raises(Exception):
            transport.send(make_request(1, "tools/list"))

    def test_close_is_idempotent(self):
        transport = StdioTransport(sys.executable, [str(FIXTURE_SERVER)], timeout_s=20)
        transport.start()
        transport.close()
        transport.close()


# ── streamable HTTP 传输（真实 HTTP 服务端）─────────────────────────


class _MCPHTTPHandler(BaseHTTPRequestHandler):
    """最小 streamable HTTP MCP 端点（测试用）。"""

    sse_mode = False
    session_seen: list[str | None] = []

    def log_message(self, *args):  # noqa: ANN002 —— 静音测试服务端日志
        return

    def do_POST(self):  # noqa: N802 —— BaseHTTPRequestHandler 约定
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            message = json.loads(raw.decode("utf-8") or "{}")
        except json.JSONDecodeError:
            message = {}
        type(self).session_seen.append(self.headers.get("Mcp-Session-Id"))
        if "id" not in message:
            # 通知：202 + 空 body
            self.send_response(202)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        method = message.get("method")
        if method == "initialize":
            result = {
                "protocolVersion": "2025-06-18",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "http-fixture", "version": "1.0.0"},
            }
        elif method == "tools/list":
            result = {
                "tools": [
                    {
                        "name": "http_echo",
                        "description": "http 回显",
                        "inputSchema": {
                            "type": "object",
                            "properties": {"text": {"type": "string"}},
                            "required": ["text"],
                        },
                    }
                ]
            }
        elif method == "tools/call":
            args = (message.get("params") or {}).get("arguments") or {}
            result = {"content": [{"type": "text", "text": str(args.get("text", ""))}]}
        else:
            result = {}
        payload = {"jsonrpc": "2.0", "id": message["id"], "result": result}
        if type(self).sse_mode:
            body = ("event: message\ndata: " + json.dumps(payload) + "\n\n").encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
        else:
            body = json.dumps(payload).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        if method == "initialize":
            self.send_header("Mcp-Session-Id", "session-123")
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture
def http_server():
    servers = []
    def _start(sse: bool):
        handler = type("H", (_MCPHTTPHandler,), {"sse_mode": sse, "session_seen": []})
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        servers.append((server, handler))
        return server, handler
    yield _start
    for server, _ in servers:
        server.shutdown()
        server.server_close()


class TestHttpTransport:
    def test_json_response_lists_and_calls_tools(self, http_server):
        server, _ = http_server(False)
        url = f"http://127.0.0.1:{server.server_address[1]}/mcp"
        client = MCPClient(HttpTransport(url, timeout_s=10), timeout_s=10)
        try:
            info = client.initialize()
            assert info["serverInfo"]["name"] == "http-fixture"
            names = [t["name"] for t in client.list_tools()]
            assert names == ["http_echo"]
            result = client.call_tool("http_echo", {"text": "over-http"})
            assert result["content"][0]["text"] == "over-http"
        finally:
            client.close()

    def test_sse_response_is_parsed(self, http_server):
        server, _ = http_server(True)
        url = f"http://127.0.0.1:{server.server_address[1]}/mcp"
        client = MCPClient(HttpTransport(url, timeout_s=10), timeout_s=10)
        try:
            client.initialize()
            names = [t["name"] for t in client.list_tools()]
            assert names == ["http_echo"]
        finally:
            client.close()

    def test_session_id_from_initialize_is_replayed(self, http_server):
        server, handler = http_server(False)
        url = f"http://127.0.0.1:{server.server_address[1]}/mcp"
        transport = HttpTransport(url, timeout_s=10)
        client = MCPClient(transport, timeout_s=10)
        try:
            client.initialize()
            client.list_tools()
            assert "session-123" in handler.session_seen
        finally:
            client.close()

"""MCP 传输层 — stdio（子进程管道）与 streamable HTTP。

两种传输都实现同一个极小接口 :class:`MCPTransport`：

    start()              建立连接（stdio = 拉起子进程）
    send(message)        发一条 JSON-RPC 消息
    receive(timeout_s)   收一条 JSON-RPC 消息（超时返回 None）
    close()              关闭连接（stdio = 终止子进程）

**stdio 帧格式**：换行分隔的 JSON（MCP 规范；不是 LSP 的 Content-Length 头）。
子进程的 stderr **不并入协议通道**——它被读进日志，避免污染 stdout 的帧流。

**streamable HTTP 帧格式**：`POST` 一条 JSON-RPC 消息；响应可能是
`application/json`（一条消息）或 `text/event-stream`（SSE 帧里裹着一条
消息）。会话 id 由服务端在 `initialize` 响应的 `Mcp-Session-Id` 头给出，
后续请求必须带上——本层负责保存与回填。
"""

from __future__ import annotations

import json
import logging
import os
import queue
import subprocess
import sys
import threading
from abc import ABC, abstractmethod
from typing import Any

from agentnodes.foundation.mcp.protocol import (
    MCPTransportError,
    decode_message,
    encode_message,
    is_rpc_message,
)

logger = logging.getLogger(__name__)

__all__ = ["HttpTransport", "MCPTransport", "StdioTransport"]


class MCPTransport(ABC):
    """MCP 传输接口。"""

    @abstractmethod
    def start(self) -> None:
        """建立连接。"""

    @abstractmethod
    def send(self, message: dict[str, Any]) -> None:
        """发送一条 JSON-RPC 消息。"""

    @abstractmethod
    def receive(self, timeout_s: float | None = None) -> dict[str, Any] | None:
        """接收一条 JSON-RPC 消息；超时返回 None。"""

    @abstractmethod
    def close(self) -> None:
        """关闭连接（幂等）。"""


class StdioTransport(MCPTransport):
    """以子进程方式跑一个 MCP server，走 stdin/stdout 的换行分隔 JSON。

    **stderr 不进协议通道**：单独线程读进日志（debug 级）。stdout 上的
    非 JSON-RPC 行（横幅 / 日志）被丢弃（见 :func:`is_rpc_message`）。
    """

    def __init__(
        self,
        command: str,
        args: list[str] | tuple[str, ...] = (),
        *,
        env: dict[str, str] | None = None,
        cwd: str | os.PathLike[str] | None = None,
        timeout_s: float = 30.0,
    ) -> None:
        self.command = command
        self.args = list(args)
        self.env = dict(env or {})
        self.cwd = cwd
        self.timeout_s = float(timeout_s)
        self._proc: subprocess.Popen[str] | None = None
        self._queue: "queue.Queue[dict[str, Any]]" = queue.Queue()
        self._closed = False
        self._stderr_lines: list[str] = []

    # ── 生命周期 ────────────────────────────────────────────────

    def start(self) -> None:
        """拉起子进程。"""
        if self._proc is not None:
            return
        env = os.environ.copy()
        env.update(self.env)
        kwargs: dict[str, Any] = {}
        if sys.platform == "win32":
            # 不弹新控制台窗口（TUI / 桌面端下尤其明显）。
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            self._proc = subprocess.Popen(
                [self.command, *self.args],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=env,
                cwd=self.cwd,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                **kwargs,
            )
        except OSError as exc:
            raise MCPTransportError(
                f"cannot start MCP server {self.command!r}: {exc}"
            ) from exc
        threading.Thread(target=self._pump_stdout, daemon=True).start()
        threading.Thread(target=self._pump_stderr, daemon=True).start()

    def close(self) -> None:
        """终止子进程（幂等）。"""
        self._closed = True
        proc = self._proc
        self._proc = None
        if proc is None:
            return
        try:
            if proc.stdin is not None:
                try:
                    proc.stdin.close()
                except OSError:
                    pass
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        logger.warning("MCP server %s did not exit after kill", self.command)
        except Exception:  # noqa: BLE001 —— transport 关闭失败只 debug：不得打断调用方收尾
            logger.debug("closing MCP server %s failed", self.command, exc_info=True)

    # ── 收发 ────────────────────────────────────────────────────

    def send(self, message: dict[str, Any]) -> None:
        proc = self._proc
        if proc is None or proc.stdin is None:
            raise MCPTransportError("MCP stdio transport is not started")
        payload = encode_message(message) + "\n"
        try:
            proc.stdin.write(payload)
            proc.stdin.flush()
        except (OSError, ValueError) as exc:
            raise MCPTransportError(f"cannot write to MCP server: {exc}") from exc

    def receive(self, timeout_s: float | None = None) -> dict[str, Any] | None:
        wait = self.timeout_s if timeout_s is None else timeout_s
        try:
            return self._queue.get(timeout=wait)
        except queue.Empty:
            return None

    # ── 内部 ────────────────────────────────────────────────────

    def _pump_stdout(self) -> None:
        proc = self._proc
        if proc is None or proc.stdout is None:
            return
        try:
            for line in proc.stdout:
                text = line.strip()
                if not text:
                    continue
                try:
                    message = decode_message(text)
                except Exception:  # noqa: BLE001 —— 非 JSON 行是噪声，丢弃
                    logger.debug("MCP server emitted non-JSON line: %s", text[:200])
                    continue
                if not is_rpc_message(message):
                    logger.debug("MCP server emitted non-RPC object: %s", text[:200])
                    continue
                self._queue.put(message)
        except Exception:  # noqa: BLE001 —— stdout 管道关闭是正常收尾：只记录 debug 不向外抛
            logger.debug("MCP stdout pump ended", exc_info=True)

    def _pump_stderr(self) -> None:
        proc = self._proc
        if proc is None or proc.stderr is None:
            return
        try:
            for line in proc.stderr:
                text = line.rstrip()
                if not text:
                    continue
                self._stderr_lines.append(text)
                if len(self._stderr_lines) > 50:
                    del self._stderr_lines[:-50]
                logger.debug("MCP server stderr: %s", text)
        except Exception:  # noqa: BLE001 —— stderr 泵读取异常只 debug：管道关闭即结束采集
            logger.debug("MCP stderr pump ended", exc_info=True)

    @property
    def stderr_tail(self) -> list[str]:
        """最近若干行 stderr（诊断用）。"""
        return list(self._stderr_lines)


class HttpTransport(MCPTransport):
    """MCP streamable HTTP 传输。

    每次 :meth:`send` 之后的一次 :meth:`receive` 触发一次 `POST`
    （HTTP 传输天然是请求/响应模型，与 stdio 的「发一条收一条」语义对齐）。

    响应解析两种形态：
      * `application/json` —— 顶层就是一条 JSON-RPC 消息；
      * `text/event-stream` —— SSE 帧，`data:` 行里裹着 JSON-RPC 消息。

    **会话 id**：`initialize` 响应头里的 `Mcp-Session-Id` 会被保存，
    后续请求自动带上（服务端据此关联会话）。
    """

    def __init__(
        self,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        timeout_s: float = 30.0,
    ) -> None:
        self.url = url
        self.headers = dict(headers or {})
        self.timeout_s = float(timeout_s)
        self.session_id: str | None = None
        self._pending: dict[str, Any] | None = None
        self._client: Any = None

    def start(self) -> None:
        """建立 HTTP 客户端（惰性真正建连）。"""
        if self._client is not None:
            return
        try:
            import httpx
        except ImportError as exc:  # pragma: no cover —— httpx 是既有依赖
            raise MCPTransportError("httpx is required for MCP http transport") from exc
        self._client = httpx.Client(timeout=self.timeout_s)

    def close(self) -> None:
        """关闭 HTTP 客户端（幂等）。"""
        client = self._client
        self._client = None
        if client is not None:
            try:
                client.close()
            except Exception:  # noqa: BLE001 —— 关闭 HTTP 客户端失败只 debug：close 幂等且不得阻断收尾
                logger.debug("closing MCP http client failed", exc_info=True)

    def send(self, message: dict[str, Any]) -> None:
        """通知立即 POST；请求暂存（真正的 POST 发生在 :meth:`receive`）。

        通知（无 `id`）没有响应体——若也等 receive 才发，通知就永远发不出去。
        """
        if "id" not in message:
            self._post(message)
            return
        self._pending = message

    def receive(self, timeout_s: float | None = None) -> dict[str, Any] | None:
        """执行一次 POST 并返回其中的 JSON-RPC 消息。

        通知（无 id）没有响应体 ⇒ 返回 None。
        """
        message = self._pending
        self._pending = None
        if message is None:
            return None
        return self._post(message)

    def _post(self, message: dict[str, Any]) -> dict[str, Any] | None:
        """POST 一条消息并解析响应。"""
        self.start()
        client = self._client
        if client is None:  # pragma: no cover —— start() 失败即抛
            raise MCPTransportError("MCP http transport is not started")
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            **self.headers,
        }
        if self.session_id:
            headers["Mcp-Session-Id"] = self.session_id
        try:
            response = client.post(
                self.url,
                content=json.dumps(message, ensure_ascii=False).encode("utf-8"),
                headers=headers,
            )
        except Exception as exc:  # noqa: BLE001 —— httpx 的异常族较杂
            raise MCPTransportError(f"MCP http request failed: {exc}") from exc
        if response.status_code >= 400:
            raise MCPTransportError(
                f"MCP http {response.status_code}: {response.text[:200]}"
            )
        session_id = response.headers.get("Mcp-Session-Id")
        if session_id:
            self.session_id = session_id
        content_type = response.headers.get("content-type", "")
        if "text/event-stream" in content_type:
            return self._parse_sse(response)
        body = response.text.strip()
        if not body:
            return None
        try:
            data = json.loads(body)
        except json.JSONDecodeError as exc:
            raise MCPTransportError(f"MCP http returned invalid JSON: {exc}") from exc
        if isinstance(data, list):
            # 批量响应：取第一条 JSON-RPC 消息。
            for item in data:
                if is_rpc_message(item):
                    return item
            return None
        if not is_rpc_message(data):
            return None
        return data

    @staticmethod
    def _parse_sse(response: Any) -> dict[str, Any] | None:
        """从 SSE 响应里取第一条 JSON-RPC 消息。"""
        for line in response.text.splitlines():
            stripped = line.strip()
            if not stripped.startswith("data:"):
                continue
            payload = stripped[len("data:"):].strip()
            if not payload or payload == "[DONE]":
                continue
            try:
                data = json.loads(payload)
            except json.JSONDecodeError:
                continue
            if isinstance(data, list):
                for item in data:
                    if is_rpc_message(item):
                        return item
                continue
            if is_rpc_message(data):
                return data
        return None

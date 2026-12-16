"""外部 MCP 工具 → agent 工具的**动态注册桥**。

## 这一层解决什么

框架以前只能**被** MCP 调用（`interfaces/mcp/server.py` 是 server 侧），
任何外部能力都得改写成内置工具或插件、每次都要动内核。本模块补上另一半：
**作为客户端**连接外部 MCP server，把它们的工具**在运行期**注册进
`ToolRegistry`，于是 agent 的可用工具表里就出现了这些工具。

## 命名空间与权限（用户已拍板的口径）

外部工具的注册名是 `<server>_<tool>`（例如 server `weather` 的
`get_forecast` → `weather_get_forecast`）。这个名字**直接进入既有权限层**：

* 权限判定走 `kernel/permission/evaluator.py` 的「last-match-wins 字符串
  glob」，规则里的 `permission` 字段是**工具名精确匹配**（或 `*`），
  `pattern` 字段对**非文件/非命令类工具**取工具名本身 ⇒
  `permission: "weather_get_forecast"` 与 `permission: "*" +
  pattern: "weather_*"` **两种写法都能命中**；
* 新接入的外部工具**没有任何预置规则** ⇒ 走兜底 `ASK`（默认需审批）；
  用户显式 `deny` 时调用被拒（`PermissionDeniedError`）。

⇒ **本模块不改权限层**，只是让外部工具带上一个可被 glob 命中的名字。

## 信任边界

外部 MCP server 是**用户自己引入的可执行程序 / 远程服务**。框架**不做**
沙箱、不做代码审计、不限制 server 内部行为；框架提供的只有「能不能调这个
工具」这一层判定。详见 `foundation/config/mcp.py` 的信任边界章节。

## 连接复用

同一 server 声明（按指纹）在进程内**复用同一条连接**（`_CLIENT_CACHE`），
避免每次建注册表都拉起新进程；进程退出时 `atexit` 统一关闭。
"""

from __future__ import annotations

import atexit
import json
import logging
import re
from pathlib import Path
from typing import Any, Callable, Iterable

from agentnodes.foundation.config.mcp import (
    TRANSPORT_HTTP,
    MCPConfig,
    MCPResolution,
    MCPServerSpec,
)
from agentnodes.foundation.mcp.client import MCPClient
from agentnodes.foundation.mcp.transport import HttpTransport, StdioTransport
from agentnodes.kernel.agent.tools.core import BaseTool, ToolRegistry

logger = logging.getLogger(__name__)

__all__ = [
    "MCPClientFactory",
    "MCPToolAdapter",
    "close_mcp_clients",
    "mcp_server_status",
    "namespace_tool_name",
    "register_mcp_tools",
]

#: 框架注入到工具 kwargs 的键——**不得**转发给远程 server。
#: 口径对齐 `kernel/agent/tools/isolation_admission.py::ISO_INJECTED_KWARGS`
#: （那是一份同类清单；此处多带 `ctx`）。
FRAMEWORK_KEYS = frozenset({
    "ctx",
    "workspace",
    "session_id",
    "emit_event",
    "message_id",
    "_progress_callback",
    "_subagent_count_ref",
    "_parent_registry",
})

#: OpenAI function 名约束：`^[a-zA-Z0-9_-]{1,64}$`。
_NAME_SAFE = re.compile(r"[^a-z0-9_-]+")

#: 注册名最大长度（OpenAI function 名上限）。
MAX_TOOL_NAME_LEN = 64


def _sanitize(part: str) -> str:
    """把一段名字压成安全的标识符片段。"""
    cleaned = _NAME_SAFE.sub("_", str(part or "").strip().lower()).strip("_")
    return cleaned or "tool"


def namespace_tool_name(server: str, tool: str) -> str:
    """外部工具的注册名：`<server>_<tool>`。

    规范化：转小写、非法字符换 `_`、总长截到 64（OpenAI function 名约束）。
    **截断可能撞名**——撞名时注册环节**跳过后者并 warn**（不静默覆盖）。
    """
    name = f"{_sanitize(server)}_{_sanitize(tool)}"
    return name[:MAX_TOOL_NAME_LEN]


class MCPToolAdapter(BaseTool):
    """把一个远程 MCP 工具包装成 agent 工具。

    Attributes:
        server: 所属 server 名（命名空间前缀）。
        remote_name: 远端工具的原始名（调用时用）。
    """

    category = "mcp"
    #: 外部调用 = 网络副作用面（`net`）⇒ 不会被隔离执行（隔离准入拒绝
    #: 含 net 的工具声明 isolatable，见 isolation_admission）。
    effects = frozenset({"net"})

    def __init__(
        self,
        *,
        server: str,
        remote_name: str,
        description: str = "",
        schema: dict[str, Any] | None = None,
        client: MCPClient,
    ) -> None:
        self.server = server
        self.remote_name = remote_name
        self.name = namespace_tool_name(server, remote_name)
        self.description = description or f"MCP tool {remote_name} on server {server}"
        self.parameters = dict(schema or {"type": "object", "properties": {}, "required": []})
        self._client = client
        declared = self.parameters.get("properties")
        self._declared = set(declared.keys()) if isinstance(declared, dict) else set()
        # 实例级 docstring —— brief 与 tool_help 都读它（core._doc_first_line
        # 明确支持「实例有动态 __doc__」）。
        self.__doc__ = (
            f"{self.description}\n\n"
            f"外部 MCP 工具（server={server}, tool={remote_name}）。\n"
            f"调用方式：由 agentnodes MCP client 转发到外部 server，"
            f"参数遵循远端声明的 inputSchema。\n"
            f"信任边界：外部 server 的行为不在框架控制内，安全责任在用户侧。"
        )

    def execute(self, **kwargs: Any) -> str:
        """转发一次远程调用，返回 JSON 字符串（agent 的标准工具输出）。"""
        args = {k: v for k, v in kwargs.items() if k not in FRAMEWORK_KEYS}
        if self._declared:
            # 只转发远端声明过的参数——框架注入项与多余键都不外泄。
            args = {k: v for k, v in args.items() if k in self._declared}
        result = self._client.call_tool(self.remote_name, args)
        is_error = bool(result.get("isError"))
        content = result.get("content")
        if not isinstance(content, list):
            content = []
        payload: dict[str, Any] = {
            "status": "error" if is_error else "ok",
            "server": self.server,
            "tool": self.remote_name,
            "content": content,
        }
        structured = result.get("structuredContent")
        if structured is not None:
            payload["structured_content"] = structured
        if is_error:
            payload["error"] = _content_text(content) or "MCP tool reported an error"
        return json.dumps(payload, ensure_ascii=False)


def _content_text(content: Iterable[Any]) -> str:
    """把 MCP content 数组拼成纯文本（错误摘要用）。"""
    parts: list[str] = []
    for item in content:
        if isinstance(item, dict):
            text = item.get("text")
            if isinstance(text, str):
                parts.append(text)
        elif isinstance(item, str):
            parts.append(item)
    return "\n".join(parts)


#: 进程级连接缓存：指纹 → 客户端。
_CLIENT_CACHE: dict[str, MCPClient] = {}

#: 客户端工厂签名（测试可注入假客户端）。
MCPClientFactory = Callable[[MCPServerSpec], MCPClient]


def _make_transport(spec: MCPServerSpec) -> StdioTransport | HttpTransport:
    """按声明建传输。"""
    if spec.transport == TRANSPORT_HTTP:
        return HttpTransport(
            spec.url,
            headers=dict(spec.headers),
            timeout_s=spec.timeout_s,
        )
    return StdioTransport(
        spec.command,
        list(spec.args),
        env=dict(spec.env),
        cwd=spec.cwd,
        timeout_s=spec.timeout_s,
    )


def _client_for(spec: MCPServerSpec, factory: MCPClientFactory | None = None) -> MCPClient:
    """取（或建）一个 server 的客户端连接——同指纹复用。"""
    if factory is not None:
        return factory(spec)
    key = spec.fingerprint()
    client = _CLIENT_CACHE.get(key)
    if client is None:
        client = MCPClient(
            _make_transport(spec),
            timeout_s=spec.timeout_s,
            handshake_timeout_s=min(spec.timeout_s, 5.0),
        )
        _CLIENT_CACHE[key] = client
    return client


def close_mcp_clients() -> None:
    """关闭全部缓存连接（幂等；进程退出时自动调用）。"""
    for client in list(_CLIENT_CACHE.values()):
        try:
            client.close()
        except Exception:  # noqa: BLE001 —— 退出时关闭缓存 MCP client 失败只 debug：不影响进程退出
            logger.debug("closing MCP client failed", exc_info=True)
    _CLIENT_CACHE.clear()


atexit.register(close_mcp_clients)


def register_mcp_tools(
    registry: ToolRegistry,
    *,
    workspace: Path | str | None = None,
    resolution: MCPResolution | None = None,
    client_factory: MCPClientFactory | None = None,
) -> list[str]:
    """把配置的外部 MCP server 的工具**注册进** registry。

    返回新注册的工具名列表。

    **单个 server 失败不影响其余**：连不上 / 握手失败 / 列表失败都只记
    warning 并跳过该 server——外部能力是**可选增强**，不该让 agent 起不来。
    """
    if resolution is None:
        resolution = MCPConfig.current().resolve(workspace=workspace)
    registered: list[str] = []
    for spec in resolution.enabled_servers():
        try:
            client = _client_for(spec, client_factory)
            tools = client.list_tools()
        except Exception as exc:  # noqa: BLE001 —— 外部 server 不可用不该阻断
            logger.warning("MCP server %s unavailable (%s) — skipped", spec.name, exc)
            continue
        for raw in tools:
            remote_name = str(raw.get("name") or "").strip()
            if not remote_name:
                continue
            adapter = MCPToolAdapter(
                server=spec.name,
                remote_name=remote_name,
                description=str(raw.get("description") or ""),
                schema=raw.get("inputSchema") or {},
                client=client,
            )
            if adapter.name in registry:
                logger.warning(
                    "MCP tool name collision on %r — %s.%s skipped",
                    adapter.name, spec.name, remote_name,
                )
                continue
            registry.register(adapter)
            registered.append(adapter.name)
    if registered:
        logger.info("registered %d external MCP tool(s): %s", len(registered), registered)
    return registered


def mcp_server_status(
    *,
    workspace: Path | str | None = None,
    resolution: MCPResolution | None = None,
    client_factory: MCPClientFactory | None = None,
) -> list[dict[str, Any]]:
    """逐个 server 探活并列出其工具（CLI / 诊断用）。

    返回 [{name, transport, target, ok, tools, error}, ...]。
    """
    if resolution is None:
        resolution = MCPConfig.current().resolve(workspace=workspace)
    out: list[dict[str, Any]] = []
    for spec in resolution.servers:
        entry: dict[str, Any] = {
            "name": spec.name,
            "transport": spec.transport,
            "target": spec.url if spec.transport == TRANSPORT_HTTP else spec.command,
            "enabled": spec.enabled,
            "ok": False,
            "tools": [],
            "error": "",
        }
        if not spec.enabled:
            entry["error"] = "disabled"
            out.append(entry)
            continue
        try:
            client = _client_for(spec, client_factory)
            tools = client.list_tools()
        except Exception as exc:  # noqa: BLE001 —— 建立 MCP 连接或 list_tools 失败记入 entry.error 并继续其它 server
            entry["error"] = f"{type(exc).__name__}: {exc}"
            out.append(entry)
            continue
        entry["ok"] = True
        entry["tools"] = [
            namespace_tool_name(spec.name, str(t.get("name") or ""))
            for t in tools
            if isinstance(t, dict)
        ]
        out.append(entry)
    return out

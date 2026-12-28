"""外部 MCP server 配置域（`MCPConfig`）——用户侧「接哪些外部服务」的唯一声明点。

## 这个域承载什么

一份 YAML 清单，声明**要作为客户端连接的外部 MCP server**：

.. code-block:: yaml

    # ~/.agentnodes/mcp.yaml（用户级）
    allow_workspace_servers: false
    servers:
      - name: demo
        transport: stdio
        command: python
        args: ["my_mcp_server.py"]
        env: {}
        cwd: null
        enabled: true
        timeout_s: 30
      - name: remote
        transport: http
        url: https://example.internal/mcp
        headers: {}
        timeout_s: 30

工作区级文件 `<workspace>/.agentnodes/mcp.yaml` 用**同样的 `servers:` 结构**，
按 server 名覆盖用户级同名项。

## 信任边界（**重要**：这一段不是免责声明，是能力边界说明）

外部 MCP server 是**用户自己引入的可执行程序或远程服务**。本框架：

* **不做**沙箱隔离——stdio server 以子进程方式运行，能读写文件、联网、
  访问凭据，**它的行为边界完全等于它被授予的操作系统权限**；
* **不做**代码审计、签名校验或来源可信度判断；
* **不做**对 server 返回内容的信任分级——远程工具的输出会被当作工具结果
  进入模型上下文，与内置工具的输出**同权**。

框架**唯一**提供的是「**能不能调这个工具**」这一层判定：外部工具按
`<server>_<tool>` 命名空间进入既有权限层（见
`kernel/permission/evaluator.py`），默认 **ASK（需审批）**，
可用 `permissions.yaml` 的 `<server>_<tool>` / `<server>_*` 规则放行或拒绝。

⇒ **安全责任在用户侧**：把哪个 server 接进来、它能做什么，取决于用户的
配置与信任判断。配置示例与用户文档里必须写清这一点。

## 为什么工作区级配置默认不生效

「不得默认信任项目携带的服务器配置」——否则任何人把一个仓库 clone 下来，
`agentnodes` 就会替他拉起任意进程。默认 **不加载**工作区级清单；要让它
生效，用户必须在自己的用户级配置里显式写 `allow_workspace_servers: true`
（或调用方显式传 `allow_workspace=True`）。

## 与 `ConfigHub` facade 的关系

本域是**独立配置域**（与 `EnvConfig` / `PathsConfig` / `CompactConfig` /
`LLMConfig` / `PlatformConfig` 同形：值对象 + 读取入口）。S6 的
`ConfigHub` facade（`foundation/config/hub.py`）由**另一个任务**实现，
本模块**不依赖它、也不实现它**——facade 落地后只需在 facade 里组合本域
（形如 `hub.mcp`），调用点继续用 `MCPConfig.current().resolve(...)` 即可。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, ClassVar, Mapping

logger = logging.getLogger(__name__)

__all__ = [
    "MCPConfig",
    "MCPResolution",
    "MCPServerSpec",
    "TRANSPORT_HTTP",
    "TRANSPORT_STDIO",
]

TRANSPORT_STDIO = "stdio"
TRANSPORT_HTTP = "http"

#: 配置文件名（用户级与工作区级同名）。
CONFIG_FILENAME = "mcp.yaml"

#: 工作区级配置的相对路径（放在工作区的 .agentnodes/ 下——它属于
#: 「agent 自己的配置」，与 `permissions.yaml` 同类，agent 不该改它）。
WORKSPACE_CONFIG_RELPATH = Path(".agentnodes") / CONFIG_FILENAME


@dataclass(frozen=True)
class MCPServerSpec:
    """一个外部 MCP server 的声明。

    Attributes:
        name: server 名（工具命名空间的**前缀**）。
        transport: `stdio`（本地子进程）或 `http`（streamable HTTP）。
        command: stdio 的可执行命令。
        args: stdio 的命令行参数。
        env: 追加给子进程的环境变量（覆盖父进程同名变量）。
        cwd: 子进程工作目录。
        url: http 传输的服务端地址。
        headers: http 传输的附加请求头。
        enabled: 是否启用（False = 声明存在但不连接）。
        timeout_s: 单次请求超时（秒）。
    """

    name: str
    transport: str = TRANSPORT_STDIO
    command: str = ""
    args: tuple[str, ...] = ()
    env: Mapping[str, str] = field(default_factory=dict)
    cwd: str | None = None
    url: str = ""
    headers: Mapping[str, str] = field(default_factory=dict)
    enabled: bool = True
    timeout_s: float = 30.0

    def fingerprint(self) -> str:
        """连接身份指纹——同一指纹复用同一条连接（进程级）。"""
        return "|".join(
            [
                self.name,
                self.transport,
                self.command,
                " ".join(self.args),
                self.url,
                str(sorted(self.env.items())),
                str(sorted(self.headers.items())),
                self.cwd or "",
                f"{self.timeout_s:g}",
            ]
        )

    def describe(self) -> str:
        """一行人类可读描述（CLI / 日志用）。"""
        if self.transport == TRANSPORT_HTTP:
            return f"{self.name} [http] {self.url}"
        return f"{self.name} [stdio] {self.command} {' '.join(self.args)}".rstrip()

    def to_dict(self) -> dict[str, Any]:
        """转成可序列化 dict（诊断 / CLI 输出用）。"""
        return {
            "name": self.name,
            "transport": self.transport,
            "command": self.command,
            "args": list(self.args),
            "env": dict(self.env),
            "cwd": self.cwd,
            "url": self.url,
            "headers": dict(self.headers),
            "enabled": self.enabled,
            "timeout_s": self.timeout_s,
        }


@dataclass(frozen=True)
class MCPResolution:
    """一次配置解析的结果。"""

    servers: tuple[MCPServerSpec, ...] = ()
    sources: tuple[Path, ...] = ()
    allow_workspace: bool = False

    def enabled_servers(self) -> tuple[MCPServerSpec, ...]:
        """只返回 enabled=True 的 server。"""
        return tuple(s for s in self.servers if s.enabled)


class MCPConfig:
    """外部 MCP server 配置域（读入口：`MCPConfig.current()`）。

    **读取语义零缓存**：`resolve()` 每次调用都重新读盘——用户改完
    `mcp.yaml` 立刻生效（与 `EnvConfig` / `PathsConfig` 的「调用时重读」
    范式一致）。
    """

    #: 三层配置归属（批 0）：MCP 配置域归宿主/平台层（用户级与工作区级同层）。
    LAYER: ClassVar[str] = "platform"
    #: 顶层 YAML 键（盘点口径：servers 按顶层键算 1 项列表，与容器只算一次一致）。
    TOP_LEVEL_KEYS: ClassVar[tuple[str, ...]] = ("allow_workspace_servers", "servers")

    _instance: ClassVar["MCPConfig | None"] = None

    @classmethod
    def current(cls) -> "MCPConfig":
        """进程级共享实例（唯一推荐入口）。"""
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    # ── 路径 ────────────────────────────────────────────────────

    def user_config_path(self) -> Path:
        """用户级配置路径（`<data_dir>/mcp.yaml`）。"""
        from agentnodes.foundation.config.paths import PathsConfig

        return PathsConfig.current().data_dir() / CONFIG_FILENAME

    def workspace_config_path(self, workspace: Path | str) -> Path:
        """工作区级配置路径（`<workspace>/.agentnodes/mcp.yaml`）。"""
        return Path(workspace) / WORKSPACE_CONFIG_RELPATH

    # ── 解析 ────────────────────────────────────────────────────

    def resolve(
        self,
        *,
        workspace: Path | str | None = None,
        allow_workspace: bool | None = None,
    ) -> MCPResolution:
        """读配置并解析成 server 清单。

        优先级：用户级 < 工作区级（**按 server 名覆盖**）。

        Args:
            workspace: 工作区目录（None = 只读用户级）。
            allow_workspace: 是否允许工作区级配置生效。
                None = 取用户级配置里的 `allow_workspace_servers`（默认 False）。
        """
        user_path = self.user_config_path()
        user_data = _read_yaml(user_path)
        user_servers = self._parse_servers(user_data.get("servers"), user_path)
        if allow_workspace is None:
            allow_workspace = bool(user_data.get("allow_workspace_servers", False))

        sources: list[Path] = []
        merged: dict[str, MCPServerSpec] = {}
        if user_data:
            sources.append(user_path)
        for spec in user_servers:
            merged[spec.name] = spec

        if workspace is not None and allow_workspace:
            ws_path = self.workspace_config_path(workspace)
            ws_data = _read_yaml(ws_path)
            if ws_data:
                sources.append(ws_path)
                for spec in self._parse_servers(ws_data.get("servers"), ws_path):
                    merged[spec.name] = spec
        elif workspace is not None:
            ws_path = self.workspace_config_path(workspace)
            if ws_path.exists():
                logger.info(
                    "workspace MCP config %s ignored (allow_workspace_servers is off)",
                    ws_path,
                )

        return MCPResolution(
            servers=tuple(merged.values()),
            sources=tuple(sources),
            allow_workspace=bool(allow_workspace),
        )

    @staticmethod
    def _parse_servers(raw: Any, source: Path | None) -> tuple[MCPServerSpec, ...]:
        """把 YAML 的 `servers:` 列表解析成 `MCPServerSpec` 列表。

        **坏条目跳过而不是整体失败**：一个写错的 server 不该让其余
        server 全部失联（但会 warn）。
        """
        if raw is None:
            return ()
        if not isinstance(raw, list):
            logger.warning("MCP config %s: 'servers' must be a list", source)
            return ()
        out: list[MCPServerSpec] = []
        for item in raw:
            if not isinstance(item, dict):
                logger.warning("MCP config %s: server entry must be a mapping", source)
                continue
            spec = _spec_from_dict(item, source)
            if spec is not None:
                out.append(spec)
        return tuple(out)


def _spec_from_dict(data: dict[str, Any], source: Path | None) -> MCPServerSpec | None:
    """从一条 dict 解析出 `MCPServerSpec`；非法返回 None（并 warn）。"""
    name = str(data.get("name") or "").strip()
    if not name:
        logger.warning("MCP config %s: server entry without 'name' ignored", source)
        return None
    transport = str(data.get("transport") or TRANSPORT_STDIO).strip().lower()
    if transport not in (TRANSPORT_STDIO, TRANSPORT_HTTP):
        logger.warning(
            "MCP config %s: server %r has unknown transport %r (ignored)",
            source, name, transport,
        )
        return None
    command = str(data.get("command") or "").strip()
    url = str(data.get("url") or "").strip()
    if transport == TRANSPORT_STDIO and not command:
        logger.warning("MCP config %s: stdio server %r without 'command' ignored", source, name)
        return None
    if transport == TRANSPORT_HTTP and not url:
        logger.warning("MCP config %s: http server %r without 'url' ignored", source, name)
        return None
    args_raw = data.get("args") or []
    if not isinstance(args_raw, list):
        logger.warning("MCP config %s: server %r 'args' must be a list (ignored)", source, name)
        return None
    timeout_raw = data.get("timeout_s", 30.0)
    try:
        timeout_s = float(timeout_raw)
    except (TypeError, ValueError):
        logger.warning("MCP config %s: server %r has invalid timeout_s (using default)", source, name)
        timeout_s = 30.0
    return MCPServerSpec(
        name=name,
        transport=transport,
        command=command,
        args=tuple(str(a) for a in args_raw),
        env={str(k): str(v) for k, v in dict(data.get("env") or {}).items()},
        cwd=(str(data["cwd"]) if data.get("cwd") else None),
        url=url,
        headers={str(k): str(v) for k, v in dict(data.get("headers") or {}).items()},
        enabled=bool(data.get("enabled", True)),
        timeout_s=timeout_s,
    )


def _read_yaml(path: Path) -> dict[str, Any]:
    """读一个 YAML 配置（缺失 / 坏文件 → 空 dict + warn）。"""
    if not path.exists():
        return {}
    try:
        import yaml

        with open(path, encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
    except Exception as exc:  # noqa: BLE001 —— 坏文件不应让 agent 起不来
        logger.warning("MCP config %s unreadable (%s) — ignored", path, exc)
        return {}
    if not isinstance(data, dict):
        logger.warning("MCP config %s must be a mapping — ignored", path)
        return {}
    return data

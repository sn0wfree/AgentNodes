"""Extracted from cli.py — server and tool commands.

Contains:
- cmd_webui_serve
- cmd_api_serve
- cmd_mcp_serve
- cmd_mcp_list_tools
"""

from __future__ import annotations

from pathlib import Path
from typing import Any


def _start_gateway_consumer() -> Any | None:
    """R2.1b：宿主启动常驻消费者（E1=C receipt 契约的执行主体）。

    仅真实服务入口调用——测试经 create_app/TestClient 走同步回落路径。
    惰性构造 Gateway；LLM 未配置等失败只降级（/chat/send 回落同步语义），
    不阻断服务启动。--reload 开发模式不启动（app 在 reloader 子进程重建）。
    """
    try:
        # 阶段一/二/三：先 import 组装根——它注册「Gateway 构造后接线」
        # 钩子（Ticket/Assignment、容量闸、基因组版本链）。必须在
        # get_gateway() **之前**，否则首个 Gateway 构造时钩子还没挂上，
        # 那个实例将永远没有 Ticket 持久化（本轮发现的成因之一）。
        import agentnodes.interfaces.gateway_wiring  # noqa: F401
        from agentnodes.kernel.gateway import get_gateway
        from agentnodes.kernel.orchestration import WorkKind

        gw = get_gateway()
        # B2：先恢复状态（fold），再启动消费者——「恢复状态，不恢复执行」。
        try:
            stats = gw.recover()
            print(
                f"✓ 事件流恢复：{stats.get('sessions', 0)} 个 session、"
                f"{stats.get('turns', 0)} 个 turn 计数、"
                f"{stats.get('interrupted', 0)} 个中断 run 已标记"
            )
        except Exception as exc:  # noqa: BLE001  事件流恢复失败打印警告并继续启动：恢复是启动增强，不阻断网关
            print(f"⚠ 事件流恢复失败（继续启动）: {exc}")
        # E2：配置指纹进事件流（audit 对账；失败只降级）
        fp = gw.emit_config_fingerprint()
        if fp:
            print(f"✓ 配置指纹：{fp}")
        gw.start_consumer(kinds={WorkKind.CHAT})
        print("✓ Gateway 常驻消费者已启动（/chat/send 走 receipt 契约）")
        return gw
    except Exception as exc:  # noqa: BLE001  Gateway 消费者未启动时打印警告并返回 None：/chat/send 回落同步语义
        print(f"⚠ Gateway 消费者未启动（/chat/send 回落同步语义）: {exc}")
        return None


def cmd_webui_serve(args) -> int:
    """启动 Web UI 服务器。"""
    import os

    import uvicorn

    from agentnodes.interfaces.api.app import configure_from_env, create_app
    from agentnodes.interfaces.cli.llm_config_check import (
        DOTENV_PATH,
        LLM_JSON_PATH,
        check_llm_config,
        display_data_file,
    )

    # Read env config (AGENTNODES_CORS_ORIGINS, AGENTNODES_JWT_SECRET,
    # AGENTNODES_STATIC_DIR)
    env_config = configure_from_env()

    workspace = Path(args.workspace)
    static_dir = getattr(args, "static_dir", None) or env_config.get("static_dir")

    # ── Startup banner ──────────────────────────────────────────────
    print(f"🌐 Strategy Research Web UI starting at http://{args.host}:{args.port}")
    print(f"   Workspace: {workspace}")
    if static_dir:
        print(f"   Static files: {static_dir}")
    print(f"   Docs:         http://{args.host}:{args.port}/docs")

    # ── LLM 配置状态检测 ──────────────────────────────────────────
    try:
        llm_status = check_llm_config()
        if llm_status["configured"]:
            print(
                f"✓ LLM 配置：{llm_status['provider']} / {llm_status['model']} "
                f"(api_key={llm_status['api_key_source']})"
            )
        else:
            print("⚠ LLM 配置未完成（聊天 API 会返回 503）：")
            print(
                f"   - 缺少 {display_data_file(LLM_JSON_PATH)}"
                f" 或 {display_data_file(DOTENV_PATH)}"
            )
            print("   - 运行：agentnodes init")
            print("   - 或设置：export OPENAI_API_KEY='sk-...'")
    except Exception as exc:  # noqa: BLE001  LLM 配置检测失败只打印警告：检测是提示，不阻断 webui 启动
        print(f"⚠ LLM 配置检测失败: {exc}")

    # ── Server start ──────────────────────────────────────────────
    # A5 (评审 F10): ``--goal-db`` must reach EVERY consumer (API routes,
    # agent tools, ticket store, scheduler, hanging-events), not just
    # ``app.state.goal_db_path``. The canonical env var is
    # ``AGENTNODES_GOAL_DB_PATH`` — set it for both the reload and the
    # in-process branch so the whole server process shares one ledger.
    if getattr(args, "goal_db", None):
        os.environ["AGENTNODES_GOAL_DB_PATH"] = args.goal_db
    # M2-A / A3-G2：consumer 启动权收归 create_app 的 lifespan，显式参数传入
    # （不用 env——直接赋值 os.environ 会污染后续 create_app 测试的真机踩坑）。
    if getattr(args, "reload", False):
        # Push CLI args into env so create_app() picks them up on each reload.
        # **批 E-2**：写规范名——读取层只认 canonical（写旧名会被静默忽略，
        # `--workspace` 就成了摆设）。
        os.environ["AGENTNODES_WORKSPACE"] = str(workspace.resolve())
        if getattr(args, "hypotheses_path", None):
            os.environ["AGENTNODES_HYPOTHESES_PATH"] = args.hypotheses_path
        if static_dir:
            os.environ["AGENTNODES_STATIC_DIR"] = str(Path(static_dir).resolve())

        from functools import partial

        uvicorn.run(
            partial(create_app, start_gateway_consumer=True),
            factory=True,
            host=args.host,
            port=args.port,
            reload=True, timeout_graceful_shutdown=5,
        )
    else:
        app = create_app(
            workspace_path=workspace if workspace.exists() else None,
            goal_db_path=getattr(args, "goal_db", None),
            hypotheses_path=getattr(args, "hypotheses_path", None),
            static_dir=static_dir,
            cors_origins=env_config.get("cors_origins"),
            start_gateway_consumer=True,
        )
        uvicorn.run(app, host=args.host, port=args.port, timeout_graceful_shutdown=5)

    return 0


def cmd_api_serve(args) -> int:
    """启动 HTTP API 服务器。"""
    import os

    import uvicorn

    from agentnodes.interfaces.api.app import create_app

    workspace = Path(args.workspace)

    print(f"🚀 Strategy Research API starting at http://{args.host}:{args.port}")
    print(f"   Workspace: {workspace}")
    print(f"   Docs:      http://{args.host}:{args.port}/docs")

    # A5 (评审 F10): same env-var contract as cmd_webui_serve — the flag
    # must reach the agent tools / ticket / scheduler consumers too.
    if getattr(args, "goal_db", None):
        os.environ["AGENTNODES_GOAL_DB_PATH"] = args.goal_db
    if getattr(args, "reload", False):
        os.environ["AGENTNODES_WORKSPACE"] = str(workspace.resolve())
        if getattr(args, "hypotheses_path", None):
            os.environ["AGENTNODES_HYPOTHESES_PATH"] = args.hypotheses_path

        from functools import partial

        uvicorn.run(
            partial(create_app, start_gateway_consumer=True),
            factory=True,
            host=args.host,
            port=args.port,
            reload=True, timeout_graceful_shutdown=5,
        )
    else:
        app = create_app(
            workspace_path=workspace if workspace.exists() else None,
            goal_db_path=getattr(args, "goal_db", None),
            hypotheses_path=getattr(args, "hypotheses_path", None),
            start_gateway_consumer=True,
        )
        uvicorn.run(app, host=args.host, port=args.port, timeout_graceful_shutdown=5)

    return 0


def cmd_mcp_serve(args) -> int:
    """启动 MCP 服务器。"""
    from agentnodes.interfaces.mcp import MCPServer

    server = MCPServer()
    server.register_default_tools()

    if args.transport == "stdio":
        server.serve_stdio()
    else:
        print(f"MCP SSE server not yet implemented (port {args.port})")
        return 1

    return 0


def cmd_mcp_list_tools(args) -> int:
    """列出所有 MCP 工具。"""
    from agentnodes.interfaces.mcp import MCPServer

    server = MCPServer()
    server.register_default_tools()

    tools = server.list_tools()
    print(f"=== MCP Tools (共 {len(tools)} 个) ===")
    for t in tools:
        params = t.get("inputSchema", {}).get("properties", {})
        param_str = ", ".join(params.keys()) if params else "no params"
        print(f"  {t['name']:30s}  {param_str:30s}  {t['description'][:40]}")

    return 0


def cmd_mcp_servers(args) -> int:
    """列出已配置的外部 MCP server 及其工具（client 侧）。

    与 ``mcp list-tools``（server 侧列出本仓暴露的工具）**不是一回事**：
    这里列的是「本仓作为**客户端**接进来的外部 server」。

    输出里的工具名就是注册进 agent 工具表里的名字（`<server>_<tool>`），
    可直接照着写 ``permissions.yaml`` 规则。
    """
    from pathlib import Path

    from agentnodes.kernel.agent.tools.mcp_bridge import (
        close_mcp_clients,
        mcp_server_status,
    )

    workspace = getattr(args, "workspace", None)
    status = mcp_server_status(workspace=Path(workspace) if workspace else None)
    try:
        if not status:
            print("未配置外部 MCP server。")
            print("用户级配置文件：~/.agentnodes/mcp.yaml")
            print("工作区级配置文件：<workspace>/.agentnodes/mcp.yaml（需用户显式放行）")
            return 0
        print(f"=== 外部 MCP Server (共 {len(status)} 个) ===")
        for entry in status:
            mark = "OK " if entry["ok"] else "ERR"
            print(f"  [{mark}] {entry['name']} ({entry['transport']}) -> {entry['target']}")
            if entry["error"]:
                print(f"         错误：{entry['error']}")
            for tool in entry["tools"]:
                print(f"         - {tool}")
        return 0
    finally:
        close_mcp_clients()

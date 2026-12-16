# 外部 MCP server 接入（MCP client 侧）

> 面向使用者与二次开发者。AgentNodes 一直**能当 MCP server**（被别的工具调用，
> 见 [MCP 服务端](../../src/agentnodes/interfaces/mcp/server.py)）；本篇讲的是
> 另一半：**作为 MCP client 调用外部 MCP server**，把外部工具接进 agent 的
> 可用工具表。

## 0. 三分钟上手

1. **写配置**（用户级）`~/.agentnodes/mcp.yaml`：

   .. code-block:: yaml

       servers:
         - name: demo
           transport: stdio
           command: python
           args: ["my_mcp_server.py"]

2. **验证能连上**：

   .. code-block:: bash

       agentnodes mcp servers

   输出里的工具名（`demo_echo` 这样）就是接进 agent 工具表的名字。

3. **授权**（可选，但建议）：外部工具**默认每次都要审批**。想放行就在
   `~/.agentnodes/permissions.yaml` 里加规则（见 [`3](#3-工具命名与权限)）。

## 1. 配置放在哪

| 层级 | 路径 | 默认是否生效 |
|---|---|---|
| 用户级 | `~/.agentnodes/mcp.yaml` | **生效** |
| 工作区级 | `<workspace>/.agentnodes/mcp.yaml` | **不生效** |

工作区级默认不生效，理由是「**不得默认信任项目携带的服务器配置**」——
否则 clone 一个仓库就等于让本机替他拉起任意进程。要让它生效，用户必须在自己的
用户级配置里显式写：

.. code-block:: yaml

    allow_workspace_servers: true

工作区级条目与用户级**同名时覆盖**（按 server 名合并），因此项目可以只声明
自己新增的 server，不必复述用户已有的。

## 2. 配置 schema

顶层字段：

| 字段 | 类型 | 默认 | 含义 |
|---|---|---|---|
| `allow_workspace_servers` | bool | `false` | 是否允许工作区级 `.agentnodes/mcp.yaml` 生效 |
| `servers` | list | `[]` | 外部 MCP server 清单 |

`servers[]` 每条：

| 字段 | 类型 | 默认 | 含义 |
|---|---|---|---|
| `name` | str | **必填** | server 名（工具命名空间的前缀） |
| `transport` | `stdio` / `http` | `stdio` | 传输方式 |
| `command` | str | stdio 必填 | stdio 的可执行命令 |
| `args` | list[str] | `[]` | stdio 的命令行参数 |
| `env` | dict[str,str] | `{}` | 追加给子进程的环境变量（覆盖父进程同名变量） |
| `cwd` | str | null | 子进程工作目录 |
| `url` | str | http 必填 | streamable HTTP 的服务端地址 |
| `headers` | dict[str,str] | `{}` | HTTP 附加请求头（如 `Authorization`） |
| `enabled` | bool | `true` | `false` = 声明存在但不连接 |
| `timeout_s` | float | `30` | 单次请求超时（秒） |

两条完整示例（`examples/mcp_servers.example.yaml` 有可直接抄的版本）：

.. code-block:: yaml

    # 本地 stdio server（子进程）
    servers:
      - name: demo
        transport: stdio
        command: python
        args: ["my_mcp_server.py"]
        env:
          DEMO_MODE: "1"
        timeout_s: 30

    # 远程 streamable HTTP server
      - name: remote
        transport: http
        url: https://example.internal/mcp
        headers:
          Authorization: "Bearer YOUR_TOKEN"
        timeout_s: 30

## 3. 工具命名与权限

外部工具注册进工具表的名字是 **`<server>_<tool>`**：

.. code-block:: text

    server demo 的工具 echo  →  demo_echo
    server demo 的工具 add   →  demo_add

这个名字**直接进入既有权限层**（不需要新增任何权限机制）：

* 新接入的外部工具**没有任何预置规则** ⇒ 走兜底 **ASK（每次需审批）**；
* 用户在 `~/.agentnodes/permissions.yaml` 里可以按三种写法命中：

  .. code-block:: yaml

      # ① 单个工具（permission 字段是工具名精确匹配）
      - permission: demo_echo
        pattern: "*"
        action: allow

      # ② 整个 server（pattern 对非文件/非命令类工具取工具名本身）
      - permission: "*"
        pattern: "demo_*"
        action: deny

      # ③ 兜底（不写任何外部工具规则时的默认行为）
      - permission: "*"
        pattern: "*"
        action: ask

* `deny` 命中时调用**被拒**，且**根本不会打到远端 server**（拒绝发生在调用
  之前）；判定顺序仍是 `last-match-wins`——把更具体的规则写在后面。

## 4. 信任边界（**必读**）

外部 MCP server 是**你自己引入的可执行程序或远程服务**。框架提供的能力边界
只有一条：**「能不能调这个工具」**。除此之外，框架**不做**下列任何事：

| 框架**不**做 | 后果 |
|---|---|
| 不做沙箱隔离 | stdio server 以子进程运行，能力边界 = 它被授予的操作系统权限（可读写文件、联网、读凭据） |
| 不做代码审计 / 签名校验 / 来源判断 | 你接入的 server 是不是「安全的」，框架不知道 |
| 不限制 server 内部行为 | server 内部做什么，框架管不着 |
| 不给远端输出分级 | 远程工具的返回值与内置工具输出**同权**进入模型上下文 |

⇒ **安全责任在用户侧**：接哪个 server、它能做什么，取决于你的配置与信任判断。
把不认识的 server 接进来，等于把一段陌生代码的执行权交给它。

另外两条与信任相关的既定设计：

* **工作区级配置默认不生效**（见 `1`）——仓库不能替你启动进程；
* 外部工具一律 **ASK 起步**，不会因为「接进来了」就自动放行。

## 5. 已知限制

| 限制 | 说明 |
|---|---|
| 工具集白名单会过滤外部工具 | 用了命名 toolset（`minimal` / `coder` 等）或显式 `allowed_tools` 时，外部工具不在白名单里 → 看不到。需要把 `<server>_<tool>` 显式加进白名单 |
| 只支持 streamable HTTP | 旧的「HTTP + SSE」传输（`GET /sse` + `POST /messages`）**不支持** |
| 非合规 server 走降级模式 | 服务端不实现 `initialize` 握手时，client 会在握手超时后降级（仍尝试 `tools/list`），并在日志里 warn——不是静默假装成功 |
| 隔离 worker 不接外部 server | 隔离执行子进程里不再拉起外部 server（外部工具有网络副作用，本就不走隔离路径） |
| 没有 OAuth / 远程鉴权托管 | HTTP server 的鉴权靠你自己在 `headers` 里放 token；框架不跑 OAuth 流程 |
| 外部工具不算内置工具 | 内置工具表与内置工具数量**不变**（内置工具是刻意收敛的），外部工具是运行期动态追加 |

## 6. 与 `ConfigHub` facade 的关系（本实现的假设）

外部 MCP server 配置是一个**独立配置域**（`MCPConfig`），形态与既有配置域一致：
值对象 + 唯一读取入口（`MCPConfig.current()`）+ **调用时重读**（改配置立刻生效）。

S6 的 `ConfigHub` facade（`foundation/config/hub.py`，类名 `ConfigHub`，组合
`env` / `paths` / `llm` / `compact` / `platform` 五域、不 re-export、不缓存
llm/compact）由**另一个任务并行实现**。本实现**没有**写 facade，也**不依赖**它——
facade 落地后，只需在其中组合本域（形如 `hub.mcp`），调用点继续走
`MCPConfig.current().resolve(...)` 即可对齐。**当前假设**：MCP 配置域将成为
facade 的**第六个域**（若 facade 所有者另有决定，改动面是 facade 一处 + 调用点一处）。

## 7. 自检命令

.. code-block:: bash

    # 列出已配置的外部 server 及其工具（名字即注册名）
    agentnodes mcp servers

如果输出是「未配置外部 MCP server」，说明用户级 `~/.agentnodes/mcp.yaml` 不存在
或没有可用条目；连接失败会显示 `[ERR]` 与错误原因（server 不存在、握手超时等）。

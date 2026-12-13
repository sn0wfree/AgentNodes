"""配置域（原 foundation 顶层 3 文件，2026-11-18 归簇）。

文件布局：
    settings.py       原 ``foundation/settings.py`` —— 进程级配置唯一声明表
                      2026-12-10 批次 5 值对象 class 化：``EnvConfig`` 类承载
                      ENV_TABLE / 读取 / 旧名诊断 / 审计快照，唯一推荐入口是
                      共享实例 ``EnvConfig.current()``（R-002 唯一 env 入口；
                      旧的模块级 ``get_*`` 已彻底删除，不留转发壳）
    paths.py          原 ``foundation/paths.py`` —— 数据路径唯一来源
                      （PROFILES / data_dir / session_db_filename，R-005）
    config_loader.py  原 ``foundation/config_loader.py`` —— 通用四层配置加载器
    mcp.py            外部 MCP server 配置域（`MCPConfig`：用户级
                      `~/.agentnodes/mcp.yaml` + 工作区级
                      `<workspace>/.agentnodes/mcp.yaml`；S6 `ConfigHub` facade
                      由并行任务实现，本模块不依赖它）
    config_hub.py    原 ``kernel/orchestration/config_hub.py`` —— 宿主/平台侧参数域
                      （PlatformConfig / GatewayConfig / MailboxConfig；
                      装载与指纹已收进类内：``PlatformConfig.load()`` /
                      ``PlatformConfig.fingerprint()``）
                      2026-12-07 裁决 5 由 kernel 下沉至此（kernel→foundation 合法向下依赖）；
                      2026-12-08 值对象 class 化，旧的模块级 ``load_platform_config`` /
                      ``config_fingerprint`` 已彻底删除（写入口唯一）

簇内依赖：``paths`` 惰性依赖 ``settings``（避免导入期成环）；其余互不依赖。

**本包不做 re-export**（R-014 / agent-dir-structuring-plan §3.3）：
所有引用必须指向具体子模块（``agentnodes.foundation.config.settings`` 等）。
"""

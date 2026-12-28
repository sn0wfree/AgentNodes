# 宽泛 `except Exception` 分类表（目标二 · 第 0 步交付物）

> **性质**：**分类 + 动机**（逐处读 try 块与处理体得出），**不改代码**。
> **基线**：HEAD `2efd6978`，AST 实测 **176 处未标注** `except Exception`（67 个文件）。
> **配套**：`broad-except-contract-plan-20261210.md` §4 排期、§3 门禁、§5 验收。
> （配套计划文件尚未入库，此处按文本引用；文件入库后可恢复为链接。）
> **动机列的口径**：写「这里为什么必须宽 / 宽是否合理」，不写「忽略」「兜底」这类无效理由。

---

## 0. 修法分布（176 处）

| 修法 | 处数 | 说明 |
|---|---:|---|
| **补 `noqa: BLE001` + 可判定理由** | 136 | 宽是合理设计，只是动机没写下来 |
| **收窄到具体异常** | 26 | try 块调用的异常集合可枚举且都是「预期内失败」 |
| **补 `from`**（当前丢链） | 7 | 边界转译，`raise HTTPException(...)` 缺 `from e` |
| **仅补 `noqa`**（理由已在处理体内） | 6 | **口径修正**：这 6 处理由其实已写，只是没标在 `except` 行 |
| **缺陷，需修** | 1 | 见 §2 |

---

## 1. 逐处分类表

| # | 位置 | 形态 | 动机（读代码得出） | 建议修法 |
|---:|---|---|---|---|
| 1 | `apps/chat/send_turn.py:704` | 清理+裸抛 | 提交失败时必须先退订事件桥再原样重抛（保 traceback） | 补 noqa+理由；或把 `_unsub()` 移入 finally |
| 2 | `apps/goal/checkpoint_store.py:147` | 2_log | 读 checkpoint 三个 JSON 失败 → 降级为「无 checkpoint」，不阻断恢复 | 收窄 `(OSError, json.JSONDecodeError, KeyError)` |
| 3 | `apps/goal/checkpoint_store.py:187` | 1_pass | 单个坏 meta.json 不应让列表整体失败 | 收窄 `(OSError, json.JSONDecodeError)` |
| 4 | `apps/goal/store.py:354` | 3_return_default | 跨库归属解析是 best-effort 增强，失败退回「无归属」 | 收窄 `(sqlite3.Error, OSError)` |
| 5 | `apps/goal/workflow.py:223` | 2_log | 单 agent 证据收集失败不阻断 workflow 继续 | 补 noqa+理由 |
| 6 | `apps/goal/workflow.py:463` | 2_log | 后台监控循环单次检查失败不能终止循环 | 补 noqa+理由（后台 best-effort） |
| 7 | `apps/goal/workflow.py:488` | 2_log | 监控回测是可选能力，缺工具包不该报错 | 补 noqa+理由 |
| 8 | `apps/goal/workflow.py:552` | 5_other | 失败转 error 状态 + workflow_failed 事件 + 返回 goal_id（错误作为状态值） | 补 noqa+理由 |
| 9 | `apps/goal/workflow.py:647` | 5_other | 同 8（runtime.execute 路径） | 补 noqa+理由 |
| 10 | `apps/goal/workflow.py:794` | 5_other | 恢复路径失败也要落 error 态 + 事件 | 补 noqa+理由 |
| 11 | `apps/goal/workflow.py:899` | 5_other | 子 workflow 失败落 error 态 | 补 noqa+理由 |
| 12 | `apps/goal/workflow_config.py:251` | 2_log | 列举时单个坏 YAML 不让整个列表失败 | 收窄 `(OSError, yaml.YAMLError)` |
| 13 | `apps/goal/workflow_config.py:264` | 2_log | 同 12（第二个循环） | 收窄 `(OSError, yaml.YAMLError)` |
| 14 | `apps/goal/workflow_config.py:463` | 清理+裸抛 | 原子写失败必须从 .bak 恢复再抛 | 补 noqa+理由（清理后重抛） |
| 15 | `apps/goal/workflow_hook.py:266` | 2_log | hook 写盘失败不阻断主流程 | 补 noqa+理由（best-effort hook） |
| 16 | `apps/goal/workflow_hook.py:409` | 2_log | 单 agent 证据失败不影响其他 | 补 noqa+理由 |
| 17 | `apps/goal/workflow_hook.py:464` | 2_log | 自动完成失败要可见但 hook 内不抛 | 补 noqa+理由 |
| 18 | `apps/goal_tools.py:144` | 2_log+err_actionable | 工具错误作为值返回给 LLM（Result 模式） | 补 noqa+理由 |
| 19 | `apps/goal_tools.py:284` | 2_log+err_actionable | 同 18（add_evidence） | 补 noqa+理由 |
| 20 | `apps/goal_tools.py:366` | 2_log+err_actionable | 同 18（complete_goal，且用 exc 文本分支判断） | 补 noqa+理由 |
| 21 | `apps/goal_tools.py:463` | 2_log+err_actionable | 同 18（get_goal_status） | 补 noqa+理由 |
| 22 | `apps/goal_tools.py:554` | 2_log+err_actionable | 同 18（list_goals） | 补 noqa+理由 |
| 23 | `apps/workspace_setup.py:72` | 5_other | 脚手架失败汇总成 errors 列表返回，不抛 | 收窄 `OSError` |
| 24 | `apps/workspace_setup.py:145` | 5_other | 逐条脚手架，mkdir 失败记 msg 继续 | 收窄 `OSError` |
| 25 | `apps/workspace_setup.py:162` | 5_other | 同 24（copy2） | 收窄 `OSError` |
| 26 | `foundation/llm/config.py:609` | 3_return_default | 目录查询是可选增强，失败＝窗口未知 | 收窄 `(KeyError, OSError)` |
| 27 | `foundation/llm/config.py:746` | 5_other | provider 解析失败退回渠道默认，不阻断配置解析 | 补 noqa+理由 |
| 28 | `foundation/observability/hanging_events.py:371` | 1_pass | 观测写入绝不阻断主流程 | 补 noqa+理由（best-effort 观测） |
| 29 | `foundation/observability/logging_setup.py:265` | log+裸抛 | 计时包装器必须先记耗时再原样抛 | 补 noqa+理由；属 log+raise 重复记录候选（需确认调用方） |
| 30 | `foundation/storage/event_schema.py:268` | 清理+裸抛 | DDL 迁移失败必须回滚事务再抛 | 补 noqa+理由 |
| 31 | `foundation/storage/sqlite.py:251` | 清理+裸抛 | 事务体失败必须 rollback | 补 noqa+理由 |
| 32 | `foundation/utils/io_utils.py:50` | 清理+裸抛 | 原子写失败必须清理临时文件再抛 | 补 noqa+理由 |
| 33 | `foundation/web/fetch.py:125` | 2_log+值 | web 工具错误作为值返回 | 收窄 `(httpx.HTTPError, OSError)` |
| 34 | `foundation/web/minimax_search.py:123` | 1_pass | 错误响应体摘要是可选诊断，读不到不影响主错误路径 | 收窄 `(AttributeError, UnicodeDecodeError)` |
| 35 | `foundation/web/pdf.py:112` | 2_log+值 | 工具错误作为值返回 | 补 noqa+理由 |
| 36 | `foundation/web/search.py:123` | 2_log+值 | 工具错误作为值返回 | 补 noqa+理由 |
| 37 | `interfaces/api/app.py:219` | 1_pass | lifespan 收尾时取消/失败都不应让关闭流程炸 | 补 noqa+理由（`CancelledError` 3.8+ 已是 BaseException，显式列出冗余但无害） |
| 38 | `interfaces/api/app.py:267` | 2_log | 启动期脚手架 best-effort | 补 noqa+理由 |
| 39 | `interfaces/api/app.py:468` | 2_log | 后台刷新模型目录 best-effort | 补 noqa+理由 |
| 40 | `interfaces/api/auth_tokens.py:182` | 3_return_default | 鉴权失败一律 None（调用方 401），不区分原因 | 收窄 `(ValueError, json.JSONDecodeError, TypeError)` |
| 41 | `interfaces/api/auth_tokens.py:192` | 3_return_default | 版本号解析失败退回 0（最保守） | 收窄同上 |
| 42 | `interfaces/api/middleware.py:160` | 3_return_default | fail closed：用户状态查询失败视为不活跃 | 补 noqa+理由 |
| 43 | `interfaces/api/middleware.py:191` | 2_log | **处理体内已有 4 行注释说明 fail closed** | 仅补 noqa（理由已在，不必重新论证） |
| 44 | `interfaces/api/routers/admin_users.py:263` | 5_other | 管理页统计可选，失败置 None | 收窄 `sqlite3.Error` |
| 45 | `interfaces/api/routers/admin_users.py:280` | 5_other | 同 44（tickets/assignments） | 收窄 `sqlite3.Error` |
| 46 | `interfaces/api/routers/chat.py:583` | 5_other | 按 error_map 做 isinstance 分派，未命中原样抛 | **收窄为 error_map 的键元组**（本批最值得收窄的一处） |
| 47 | `interfaces/api/routers/chat.py:668` | 4_raise_wrap | 内层 `except Exception:` **未绑定**，而 `raise exc from exc` 的 `exc` 来自**外层** `_HTTPExc` ⇒ 内层异常丢失、`__cause__` 自指 | **缺陷**：改 `except Exception as inner: raise exc from inner` |
| 48 | `interfaces/api/routers/chat.py:809` | 2_log | 主投影失败降级到 trace 文件 | 补 noqa+理由 |
| 49 | `interfaces/api/routers/chat.py:832` | 2_log+值 | trace 读取失败作为值返回 | 补 noqa+理由 |
| 50 | `interfaces/api/routers/goal.py:87` | 4_raise_wrap | router 边界把任意领域异常转 500 | 补 `from e`（当前丢链）+ 理由 |
| 51 | `interfaces/api/routers/goal.py:128` | 4_raise_wrap | 同 50（goal_status） | 补 `from e` + 理由 |
| 52 | `interfaces/api/routers/goal.py:166` | 4_raise_wrap | 同 50（goal_list） | 补 `from e` + 理由 |
| 53 | `interfaces/api/routers/goal.py:208` | 4_raise_wrap | 同 50（goal_evidence） | 补 `from e` + 理由 |
| 54 | `interfaces/api/routers/goal.py:254` | 4_raise_wrap | 同 50（goal_complete） | 补 `from e` + 理由 |
| 55 | `interfaces/api/routers/slash_common.py:127` | 2_log | slash 命令错误作为回复文本 | 补 noqa+理由 |
| 56 | `interfaces/api/routers/slash_common.py:164` | 2_log | 同 55（clear） | 补 noqa+理由 |
| 57 | `interfaces/api/routers/web_session.py:179` | 2_log | 消息落库失败要可见但不阻断请求 | 补 noqa+理由 |
| 58 | `interfaces/api/routers/web_session.py:350` | 2_log | 同 57（delete_messages） | 补 noqa+理由 |
| 59 | `interfaces/api/routers/workflow.py:38` | 5_other | 取进度失败按「已结束」处理（清理 runner） | 补 noqa+理由 |
| 60 | `interfaces/api/routers/workflow.py:128` | 4_raise_wrap | 转 500 | 补 `from e` + 理由 |
| 61 | `interfaces/api/routers/workflow.py:466` | 4_raise_wrap | 转 500（session error） | 补 `from e` + 理由 |
| 62 | `interfaces/cli/__init__.py:210` | 2_log(print) | status 展示 best-effort | 补 noqa+理由 |
| 63 | `interfaces/cli/__main__.py:105` | 1_pass | dotenv 重载可选，失败用已有环境变量 | 收窄 `(ImportError, OSError)` |
| 64 | `interfaces/cli/__main__.py:114` | 3_return_default | 无可用 LLM 时降级提示 | 补 noqa+理由 |
| 65 | `interfaces/cli/_auto_onboard.py:121` | 1_pass | 同 63 | 收窄 `(ImportError, OSError)` |
| 66 | `interfaces/cli/commands/compact_show.py:77` | 3_return_default | **处理体内已有注释说明回退默认** | 仅补 noqa |
| 67 | `interfaces/cli/commands/compact_show.py:89` | 3_return_default | 模型上下文未知返回 None 让上层判断 | 补 noqa+理由 |
| 68 | `interfaces/cli/commands/registry.py:139` | 2_log | 单命令注册失败不应让整个 CLI 起不来 | 补 noqa+理由 |
| 69 | `interfaces/cli/commands/registry.py:144` | 2_log | 同 68（legacy 命令） | 补 noqa+理由 |
| 70 | `interfaces/cli/llm_config_check.py:140` | 1_pass | 探测不到配置时用已解析的 profile 值 | 补 noqa+理由 |
| 71 | `interfaces/cli/llm_streaming.py:181` | 1_pass | TUI 回调失败不得影响流式主流程（start_thinking） | 补 noqa+理由 |
| 72 | `interfaces/cli/llm_streaming.py:188` | 1_pass | 同 71（stop_thinking） | 补 noqa+理由 |
| 73 | `interfaces/cli/llm_streaming.py:195` | 1_pass | 同 71（start_streaming） | 补 noqa+理由 |
| 74 | `interfaces/cli/llm_streaming.py:202` | 1_pass | 同 71（update_streaming） | 补 noqa+理由 |
| 75 | `interfaces/cli/llm_streaming.py:209` | 1_pass | 同 71（end_streaming） | 补 noqa+理由 |
| 76 | `interfaces/cli/llm_streaming.py:224` | 3_return_default | TUI 组件未就绪静默跳过 | 补 noqa+理由 |
| 77 | `interfaces/cli/onboard.py:314` | 清理+裸抛 | 原子写失败清理临时文件再抛 | 补 noqa+理由 |
| 78 | `interfaces/cli/tui/app.py:169（on_mount）` | 1_pass | TUI 组件未就绪 / UI 回调失败 → 静默跳过（不得影响事件路由主流程） | 补 noqa+理由（34 处可共用一条） |
| 79 | `interfaces/cli/tui/app.py:234（_resolve_session_identity）` | 1_pass | TUI 组件未就绪 / UI 回调失败 → 静默跳过（不得影响事件路由主流程） | 补 noqa+理由（34 处可共用一条） |
| 80 | `interfaces/cli/tui/app.py:243（_resolve_session_identity）` | 5_other | TUI 组件未就绪 / UI 回调失败 → 静默跳过（不得影响事件路由主流程） | 补 noqa+理由（34 处可共用一条） |
| 81 | `interfaces/cli/tui/app.py:261（_probe_latest_session_title）` | 3_return_default | TUI 组件未就绪 / UI 回调失败 → 静默跳过（不得影响事件路由主流程） | 补 noqa+理由（34 处可共用一条） |
| 82 | `interfaces/cli/tui/app.py:299（_resume_most_recent_session）` | 5_other | TUI 组件未就绪 / UI 回调失败 → 静默跳过（不得影响事件路由主流程） | 补 noqa+理由（34 处可共用一条） |
| 83 | `interfaces/cli/tui/app.py:319（_resume_most_recent_session）` | 5_other | TUI 组件未就绪 / UI 回调失败 → 静默跳过（不得影响事件路由主流程） | 补 noqa+理由（34 处可共用一条） |
| 84 | `interfaces/cli/tui/app.py:332（write_transcript）` | 3_return_default | TUI 组件未就绪 / UI 回调失败 → 静默跳过（不得影响事件路由主流程） | 补 noqa+理由（34 处可共用一条） |
| 85 | `interfaces/cli/tui/app.py:349（write_rail）` | 3_return_default | TUI 组件未就绪 / UI 回调失败 → 静默跳过（不得影响事件路由主流程） | 补 noqa+理由（34 处可共用一条） |
| 86 | `interfaces/cli/tui/app.py:357（update_header）` | 3_return_default | TUI 组件未就绪 / UI 回调失败 → 静默跳过（不得影响事件路由主流程） | 补 noqa+理由（34 处可共用一条） |
| 87 | `interfaces/cli/tui/app.py:365（update_tools_rail_goal）` | 3_return_default | TUI 组件未就绪 / UI 回调失败 → 静默跳过（不得影响事件路由主流程） | 补 noqa+理由（34 处可共用一条） |
| 88 | `interfaces/cli/tui/app.py:414（route_agent_event）` | 1_pass | TUI 组件未就绪 / UI 回调失败 → 静默跳过（不得影响事件路由主流程） | 补 noqa+理由（34 处可共用一条） |
| 89 | `interfaces/cli/tui/app.py:446（_route_assistant_message）` | 1_pass | TUI 组件未就绪 / UI 回调失败 → 静默跳过（不得影响事件路由主流程） | 补 noqa+理由（34 处可共用一条） |
| 90 | `interfaces/cli/tui/app.py:459（_route_iter_start）` | 1_pass | TUI 组件未就绪 / UI 回调失败 → 静默跳过（不得影响事件路由主流程） | 补 noqa+理由（34 处可共用一条） |
| 91 | `interfaces/cli/tui/app.py:473（_route_error_event）` | 1_pass | TUI 组件未就绪 / UI 回调失败 → 静默跳过（不得影响事件路由主流程） | 补 noqa+理由（34 处可共用一条） |
| 92 | `interfaces/cli/tui/app.py:480（_route_tool_event）` | 3_return_default | TUI 组件未就绪 / UI 回调失败 → 静默跳过（不得影响事件路由主流程） | 补 noqa+理由（34 处可共用一条） |
| 93 | `interfaces/cli/tui/app.py:503（_record_tool_start）` | 1_pass | TUI 组件未就绪 / UI 回调失败 → 静默跳过（不得影响事件路由主流程） | 补 noqa+理由（34 处可共用一条） |
| 94 | `interfaces/cli/tui/app.py:515（_record_tool_result）` | 1_pass | TUI 组件未就绪 / UI 回调失败 → 静默跳过（不得影响事件路由主流程） | 补 noqa+理由（34 处可共用一条） |
| 95 | `interfaces/cli/tui/app.py:522（start_thinking）` | 1_pass | TUI 组件未就绪 / UI 回调失败 → 静默跳过（不得影响事件路由主流程） | 补 noqa+理由（34 处可共用一条） |
| 96 | `interfaces/cli/tui/app.py:529（stop_thinking）` | 1_pass | TUI 组件未就绪 / UI 回调失败 → 静默跳过（不得影响事件路由主流程） | 补 noqa+理由（34 处可共用一条） |
| 97 | `interfaces/cli/tui/app.py:536（start_streaming）` | 1_pass | TUI 组件未就绪 / UI 回调失败 → 静默跳过（不得影响事件路由主流程） | 补 noqa+理由（34 处可共用一条） |
| 98 | `interfaces/cli/tui/app.py:541（start_streaming）` | 1_pass | TUI 组件未就绪 / UI 回调失败 → 静默跳过（不得影响事件路由主流程） | 补 noqa+理由（34 处可共用一条） |
| 99 | `interfaces/cli/tui/app.py:548（update_streaming）` | 1_pass | TUI 组件未就绪 / UI 回调失败 → 静默跳过（不得影响事件路由主流程） | 补 noqa+理由（34 处可共用一条） |
| 100 | `interfaces/cli/tui/app.py:566（update_streaming_delta）` | 1_pass | TUI 组件未就绪 / UI 回调失败 → 静默跳过（不得影响事件路由主流程） | 补 noqa+理由（34 处可共用一条） |
| 101 | `interfaces/cli/tui/app.py:573（end_streaming）` | 3_return_default | TUI 组件未就绪 / UI 回调失败 → 静默跳过（不得影响事件路由主流程） | 补 noqa+理由（34 处可共用一条） |
| 102 | `interfaces/cli/tui/app.py:600（begin_streaming_session）` | 1_pass | TUI 组件未就绪 / UI 回调失败 → 静默跳过（不得影响事件路由主流程） | 补 noqa+理由（34 处可共用一条） |
| 103 | `interfaces/cli/tui/app.py:620（end_streaming_session）` | 1_pass | TUI 组件未就绪 / UI 回调失败 → 静默跳过（不得影响事件路由主流程） | 补 noqa+理由（34 处可共用一条） |
| 104 | `interfaces/cli/tui/app.py:642（action_halt）` | 5_other | TUI 组件未就绪 / UI 回调失败 → 静默跳过（不得影响事件路由主流程） | 补 noqa+理由（34 处可共用一条） |
| 105 | `interfaces/cli/tui/app.py:676（action_show_help）` | 5_other | TUI 组件未就绪 / UI 回调失败 → 静默跳过（不得影响事件路由主流程） | 补 noqa+理由（34 处可共用一条） |
| 106 | `interfaces/cli/tui/app.py:684（action_clear_transcript）` | 1_pass | TUI 组件未就绪 / UI 回调失败 → 静默跳过（不得影响事件路由主流程） | 补 noqa+理由（34 处可共用一条） |
| 107 | `interfaces/cli/tui/app.py:702（action_toggle_sidebar）` | 1_pass | TUI 组件未就绪 / UI 回调失败 → 静默跳过（不得影响事件路由主流程） | 补 noqa+理由（34 处可共用一条） |
| 108 | `interfaces/cli/tui/app.py:713（action_toggle_tools_rail）` | 1_pass | TUI 组件未就绪 / UI 回调失败 → 静默跳过（不得影响事件路由主流程） | 补 noqa+理由（34 处可共用一条） |
| 109 | `interfaces/cli/tui/app.py:721（action_toggle_fold）` | 1_pass | TUI 组件未就绪 / UI 回调失败 → 静默跳过（不得影响事件路由主流程） | 补 noqa+理由（34 处可共用一条） |
| 110 | `interfaces/cli/tui/app.py:735（action_toggle_mode）` | 1_pass | TUI 组件未就绪 / UI 回调失败 → 静默跳过（不得影响事件路由主流程） | 补 noqa+理由（34 处可共用一条） |
| 111 | `interfaces/cli/tui/app.py:797（update_goal_panel）` | 3_return_default | TUI 组件未就绪 / UI 回调失败 → 静默跳过（不得影响事件路由主流程） | 补 noqa+理由（34 处可共用一条） |
| 112 | `interfaces/cli/tui/session.py:136` | 1_pass | 同 TUI（dispatch 后刷新 goal 面板） | 补 noqa+理由 |
| 113 | `interfaces/cli/tui/session.py:293` | 1_pass | 同 TUI（ModeBar 未就绪） | 补 noqa+理由 |
| 114 | `interfaces/cli/tui/session.py:382` | 1_pass | 同 TUI（toggle 后刷新面板） | 补 noqa+理由 |
| 115 | `interfaces/cli/tui/widgets/dag_view.py:165` | 3_return_default | 渲染器未就绪 → return | 补 noqa+理由 |
| 116 | `interfaces/cli/tui/widgets/transcript.py:148` | 5_other | rich 标记渲染失败退回纯文本 | 补 noqa+理由 |
| 117 | `interfaces/cli/tui/widgets/transcript.py:179` | 1_pass | 取选区样式失败跳过（仅影响高亮） | 补 noqa+理由 |
| 118 | `interfaces/cli/tui/workers/workflow_worker.py:192` | 5_other | panel 未就绪 → None（后续判断） | 补 noqa+理由 |
| 119 | `interfaces/mcp/server.py:316` | 3_return_default+值 | MCP 工具错误作为 JSON 值返回 | 补 noqa+理由 |
| 120 | `interfaces/mcp/server.py:330` | 3_return_default+值 | 同 119（add_memory） | 补 noqa+理由 |
| 121 | `interfaces/mcp/server.py:480` | 3_return_default+值 | 同 119（run_swarm） | 补 noqa+理由 |
| 122 | `kernel/agent/builtin_tools/__init__.py:139` | 1_pass | 可选工具包缺失/导入失败不阻断默认注册表 | **收窄 `ImportError`** |
| 123 | `kernel/agent/builtin_tools/__init__.py:145` | 1_pass | 同 122（display_tools） | **收窄 `ImportError`** |
| 124 | `kernel/agent/builtin_tools/__init__.py:151` | 1_pass | 同 122（shell_tools） | **收窄 `ImportError`** |
| 125 | `kernel/agent/builtin_tools/__init__.py:157` | 1_pass | 同 122（bg_tools） | **收窄 `ImportError`** |
| 126 | `kernel/agent/builtin_tools/shell_tools.py:149` | 3_return_default+值 | 工具错误作为值（err_actionable） | 补 noqa+理由 |
| 127 | `kernel/agent/builtin_tools/subagent_tool.py:288` | 2_log+值 | 子 agent 失败转事件 + JSON | 补 noqa+理由 |
| 128 | `kernel/agent/compact/core.py:297` | 1_pass | 非 JSON 工具结果按原文本处理 | 收窄 `json.JSONDecodeError` |
| 129 | `kernel/agent/compact/core.py:378` | 1_pass | 同 128（打分路径） | 收窄 `json.JSONDecodeError` |
| 130 | `kernel/agent/compact/loop_compaction.py:249` | log+裸抛 | **处理体内已有注释：必须带完整 traceback 传播** | 仅补 noqa |
| 131 | `kernel/agent/compact/runtime.py:83` | 2_log+降级 | 压缩失败必须退回未压缩（不丢历史） | 补 noqa+理由 |
| 132 | `kernel/agent/compact/runtime.py:94` | 2_log+降级 | 持久化失败回滚到原历史 | 补 noqa+理由 |
| 133 | `kernel/agent/factory/chat_loop.py:168` | 5_other | 默认注册表构建失败 → None（后续按无工具处理） | 补 noqa+理由 |
| 134 | `kernel/agent/factory/role_factory.py:82` | 3_return_default | 探测失败视为「无 LLM」 | 补 noqa+理由 |
| 135 | `kernel/agent/plugins/combo.py:98` | 5_other | 单工具 schema 提取失败 → None | 补 noqa+理由 |
| 136 | `kernel/agent/prompt/schema_extractor.py:389` | 2_log+值 | 读 prompt 文件失败 → None | 补 noqa+理由 |
| 137 | `kernel/agent/signals/progress.py:80` | 1_pass | **处理体内已有注释：回调失败不得崩心跳线程** | 仅补 noqa |
| 138 | `kernel/agent/tools/core.py:996` | 5_other | 需区分 PermissionDeniedError 与其它错误 | 改为两段 except（权限拒绝单独一段） |
| 139 | `kernel/gateway/singleton.py:207` | 3_return_default | 配置读取失败退回默认 50 | 补 noqa+理由 |
| 140 | `kernel/hooks/composite.py:113` | 2_log | 扇出单 hook 失败不影响其它 hook | 补 noqa+理由 |
| 141 | `kernel/hooks/composite.py:128` | log+裸抛 | pipeline 中 hook 失败必须中断（与 140 语义相反） | 补 noqa+理由（两处对比写清） |
| 142 | `kernel/memory/fts5.py:118` | 2_log+值 | FTS5 搜索失败 → []（无结果） | 补 noqa+理由 |
| 143 | `kernel/session/db.py:811` | 2_log | 确保 session 行存在是 best-effort | 补 noqa+理由 |
| 144 | `kernel/session/db.py:838` | 1_pass | conn.close() 失败无影响 | 收窄 `sqlite3.Error` |
| 145 | `kernel/session/loop_events.py:154` | 5_other | 取 db_path 失败 → 不外移大字段 | 补 noqa+理由 |
| 146 | `kernel/session/loop_events.py:196` | 2_log(debug) | blob_refs 记录失败不影响已外移数据 | 补 noqa+理由 |
| 147 | `kernel/session/projection_handlers.py:85` | 2_log | 单个投影 handler 失败不阻断事件流 | 补 noqa+理由 |
| 148 | `kernel/session/projection_store.py:297` | 清理+裸抛 | 事务失败必须 ROLLBACK 再抛 | 补 noqa+理由 |
| 149 | `kernel/session/projection_store.py:300` | 1_pass | 回滚本身失败已无补救 | 补 noqa+理由 |
| 150 | `kernel/session/service.py:194` | 2_log | 自动标题是可选增强 | 补 noqa+理由 |
| 151 | `kernel/session/service_queue.py:384` | 2_log | 队列单条 attempt 失败不终止消费 | 补 noqa+理由 |
| 152 | `kernel/session/service_attempt.py:212` | 2_log+状态 | AgentLoop 失败转 attempt failed 状态 + 事件 | 补 noqa+理由 |
| 153 | `kernel/session/service_runner.py:182` | 2_log+转译 | 转译 RuntimeError（**已有 from**） | 补 noqa+理由 |
| 154 | `kernel/session/service_history.py:61` | 1_pass | parts_json 解析失败跳过该条 | 补 noqa+理由 |
| 155 | `kernel/session/service.py:296` | 1_pass | 无 LLM 时跳过压缩 | 补 noqa+理由 |
| 156 | `kernel/session/service.py:363` | 2_log | 观测事件 emit 失败不阻断压缩 | 补 noqa+理由 |
| 157 | `kernel/session/service.py:443` | 2_log+值 | 标题生成失败 → None | 补 noqa+理由 |
| 158 | `kernel/session/state/cache.py:151` | 2_log | Layer 1 估算失败降级到下一层 | 补 noqa+理由 |
| 159 | `kernel/session/state/cache.py:331` | 5_other | 估算器逐层降级 + 记失败计数 | 补 noqa+理由 |
| 160 | `kernel/session/state/event_store.py:268` | log+裸抛 | 持久化失败必须可见并传播 | 补 noqa+理由；**log+raise 重复记录候选** |
| 161 | `kernel/session/state/event_store.py:387` | 2_log | SSE 推送失败不阻断事件落库 | 补 noqa+理由 |
| 162 | `kernel/session/state/event_store.py:439` | 2_log | publish 路径 persist 失败记录但不抛 | 补 noqa+理由 |
| 163 | `kernel/session/state/event_store.py:445` | 1_pass | SSE 推送失败 pass | 补 noqa+理由 |
| 164 | `kernel/session/state/event_store.py:484` | 2_log+降级 | tail replay 失败降级到缓存 | 补 noqa+理由 |
| 165 | `kernel/session/state/event_store.py:713` | 2_log+值 | 计数失败 → 0 | 补 noqa+理由 |
| 166 | `kernel/session/state/event_store.py:792` | 2_log+值 | **处理体内已有 5 行注释说明 [] 契约** | 仅补 noqa |
| 167 | `kernel/session/state/event_store.py:813` | 3_return_default | seq 预览失败从 1 开始 | 补 noqa+理由 |
| 168 | `kernel/session/state/memory_manager.py:261` | 5_other | p86 统计失败退回 mean | 补 noqa+理由 |
| 169 | `kernel/session/state/memory_manager.py:441` | 5_other | 严格读失败自动从 event_log 修复 | 补 noqa+理由 |
| 170 | `kernel/session/state/memory_manager.py:459` | 2_log+值 | 降级读失败 → [] | 补 noqa+理由 |
| 171 | `kernel/session/state/memory_manager.py:480` | 4_raise_wrap | 转 HistoryReadError（**已有 from**） | 补 noqa+理由 |
| 172 | `kernel/session/state/memory_manager.py:564` | 3_return_default | 列会话失败 → [] | 补 noqa+理由 |
| 173 | `kernel/session/store.py:190` | 5_other | 转 HistoryReadError（**已有 from**） | 补 noqa+理由 |
| 174 | `kernel/swarm/runtime.py:630` | 3_return_default | swarm 分支失败不连坐（错误作为值） | 补 noqa+理由 |
| 175 | `kernel/swarm/runtime.py:679` | 3_return_default | 同 174（evaluator） | 补 noqa+理由 |
| 176 | `kernel/workflow/definition.py:302` | 4_raise_wrap | **行内已有注释 + 已有 from**（dag 模块抛 ValueError） | 仅补 noqa |

---

## 2. 逐处阅读时发现的真缺陷（1 处 · 已修）

**`interfaces/api/routers/chat.py:668`** —— `except Exception:` **没有绑定**异常变量，
而处理体写的是 `raise exc from exc`；该 `exc` 来自**外层** `except _HTTPExc as exc`（`chat_events` 的 404 分支）。

后果有两层：

1. **内层异常被完全丢弃** —— 真正失败的原因（`ensure_session_row` 或第二次 `enforce_session_owned` 抛出的东西）
   既没被记录也没进异常链；
2. **`__cause__` 指向自己** —— `raise exc from exc` 让外层 `HTTPException` 的 `__cause__` 指向自身，
   打印 traceback 时是一条自指链，读者无法分辨「重试失败」还是「原始 404」。

最小修法：`except Exception as inner: raise exc from inner`（保留外层 404 作为被抛出的异常，把内层挂成 cause）。
这一处**不在**「补理由」的范畴内，属于真实行为缺陷，建议单独一个 commit。

### 2.1 修复记录（2026-12-10）

- **状态**：已修（**未提交**，提交时机由维护者决定）。
- **改动**：`chat.py:668-669` 改为 `except Exception as inner:` + `raise exc from inner`。
  只动这一处 handler；同文件其它 except 分支、`ensure_session_row` / `enforce_session_owned` 的签名、
  SSE 端点的对外 HTTP 行为（仍抛同一个 404）均未变，未新增异常类型。
- **回归网**：`tests/test_chat_events_exception_chain.py` —— 内层失败的两种来源
  （`ensure_session_row` / 第二次 `enforce_session_owned`）各一条，断言内层异常在 `__cause__` 链上
  且链上无自指；另钉非重试分支（非 `study_` 前缀 / 非 404）仍原样裸抛、`__cause__` 为 `None`。
  把实现改回 `raise exc from exc` 会红。
- **口径说明**：§0 的「缺陷，需修 1 处」与 §1 第 47 行仍是基线快照（HEAD `2efd6978`）的记录，
  本次不回改——它们描述的是分类当时的代码状态，修复状态以本节为准。

---

## 3. 口径修正：6 处「未标注」其实是假阳性

探针判「未标注」的口径是「`except` 行或下一行没有 `noqa`」。但以下 6 处的**理由已经写在处理体内部**，
只是没标在 `except` 行上 —— 它们不需要重新论证动机，**只需把 `noqa: BLE001` 补到行首**：

| # | 位置 | 已有的理由 |
|---:|---|---|
| 43 | `interfaces/api/middleware.py:191` | 处理体内已有 4 行注释说明 fail closed |
| 66 | `interfaces/cli/commands/compact_show.py:77` | 处理体内已有注释说明回退默认 |
| 130 | `kernel/agent/compact/loop_compaction.py:249` | 处理体内已有注释：必须带完整 traceback 传播 |
| 137 | `kernel/agent/signals/progress.py:80` | 处理体内已有注释：回调失败不得崩心跳线程 |
| 166 | `kernel/session/state/event_store.py:792` | 处理体内已有 5 行注释说明 [] 契约 |
| 176 | `kernel/workflow/definition.py:302` | 行内已有注释 + 已有 from（dag 模块抛 ValueError） |

⇒ 真实「完全没写动机」的处数是 **170**，不是 176。

---

## 4. 与计划文档的衔接

- 本表是计划 §4 排期**第 0 步**的交付物；下一步按 §4 顺序执行（先 `from` 7 处 → `tui/app.py` 34 处 → …）。
- 修法列的「补 noqa+理由」不等于「必须宽」：其中 26 处已判定**可以收窄**，只是优先级排在机械项之后。
- 全部 176 处**无一处**覆盖控制流信号（`GraphInterrupt` / `RunCancelled` / `PauseTimeout` 已是 `BaseException`），
  与 [python-idiom-survey-20261210.md](./python-idiom-survey-20261210.md) §3.2 的收口结论一致。

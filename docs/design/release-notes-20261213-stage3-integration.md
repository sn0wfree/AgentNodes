# 阶段 3 四分支合流发布说明（2026-12-13）

> **状态**：合流分支 `integration/20261213-stage3-merge` 已完成全量门禁；
> **未推送、未并入主分支**。主分支 `refactor/session-lifecycle-kernel` 仍停在 `e5154089`。

## 1. 范围与拓扑

| 项 | 值 |
|---|---|
| 基线 | `e5154089`（`refactor/session-lifecycle-kernel`） |
| 合流分支 | `integration/20261213-stage3-merge` |
| 隔离工作树 | `D:\Github\AgentNodes\.worktrees\m3`（路径 38 字符，避开 Rich 折行假红） |
| 合流拓扑 | 4 个 `--no-ff` 合并提交，依次并入 mcp-client → fallback-chain → s6-config-hub → defect-tail |

## 2. 四条来源分支（15 个提交，逐条核对均在合流分支内）

| 分支 | tip | 提交数 | 贡献 |
|---|---|---:|---|
| `feat/auto-20261213-mcp-client` | `83420764` | 3 | 外部 MCP server 接入（client 侧）：协议/传输/客户端 + 外部 server 配置域 + 运行期动态注册桥；外部工具按 `<server>_<tool>` 命名，直接走既有权限层，默认需审批 |
| `feat/auto-20261213-fallback-chain` | `69706f6c` | 4 | LLM provider 失败回退链：回退链解析（上限 3）、失败自动换下一家、可观测 |
| `feat/auto-20261213-s6-config-hub` | `dc43cb95` | 3 | 组合式 `ConfigHub` facade（三层配置体系 S6）：五域组合，llm / compact **不缓存** |
| `feat/auto-20261213-defect-tail` | `7a51b758` | 5 | 缺陷收尾批 4 项：调度 store 退出时显式关闭、isolation worker 非法 JSON 不退出、用户库规范名、llm timeout 小数不再截断 |

## 3. 冲突逐处清单（11 处内容冲突 + 4 处自动合并需核对）

### 3.1 内容冲突（git 报 CONFLICT）

| # | 文件 | 两侧意图 | 合并取舍 |
|---|---|---|---|
| 1 | `docs/architecture-diagram.html` | mcp-client 侧体量 497 文件 / 111,151 行；fallback-chain 侧 492 文件 / 110,533 行 | **两侧数字都是各自树上的快照**，一律不手改：先取一侧，再由官方脚本 `sync_architecture_diagram.py --write` 按合流树实测重算回填 |
| 2 | `docs/design/framework-and-principles-v1.2.md` | 同上（层体量表 L1/L2/L3/L4 + 合计） | 同上，由 `check_framework_numbers.py --write` 重算回填 |
| 3 | `docs/框架与理念 · v1.2.html` | 同上，另含跨层边数（L1→L3 154/153、L3→L4 131/127） | 同上，由 `check_framework_numbers.py --write` 重算回填 |
| 4 | `docs/architecture-diagram.html` | s6 侧体量再变（+1 文件） | 同 #1 |
| 5 | `docs/design/framework-and-principles-v1.2.md` | 同 #2 | 同 #2 |
| 6 | `docs/框架与理念 · v1.2.html` | 同 #3 | 同 #3 |
| 7 | `docs/architecture-diagram.html` | defect-tail 侧体量再变 | 同 #1 |
| 8 | `docs/design/framework-param-remaining-work-plan-20261210.md` | M1 行引用 `llm/config.py:543`（fallback-chain 树）vs `:481`（defect-tail 树） | 两侧行号都是**各自树**的锚点，合并后 `build_compact_config` 落在 `foundation/llm/config.py:546` —— 取**合并树实测值 546**（不是任何一侧的原值） |
| 9 | `docs/design/framework-and-principles-v1.2.md` | 同 #2 | 同 #2 |
| 10 | `docs/design/llm-config-audit-c4-defaults-20261207.md` | fallback-chain 侧写「`coerce_int`、行号 774」；defect-tail 侧写「`coerce_float`、行号 425」+「已修」 | **语义取 defect-tail 侧**（合流后桥接层确实走 `coerce_float`），**行号取合并树实测 490**（`coerce_float` 调用点）。另外 fallback-chain 侧的 `774` 在它自己的树上就已是**错值**（真实锚点 488），本已在合流中订正 |
| 11 | `docs/框架与理念 · v1.2.html` | 同 #3 | 同 #3 |

### 3.2 自动合并但必须逐处核对（git 未报冲突）

| 文件 | 两侧意图 | 核对结论 |
|---|---|---|
| `src/agentnodes/foundation/llm/config.py` | fallback-chain 加回退链解析；defect-tail 把 timeout 改走 `coerce_float` | **两侧都保留**：回退链解析在 `foundation/llm/config.py:652`（`parse_fallback_chain`），timeout 小数保留在 `foundation/llm/config.py:490`（`coerce_float` 调用点），`coerce_int` 仍用于 `max_retries` / `max_tokens` 等真整数字段 |
| `src/agentnodes/kernel/agent/tools/_isolation_worker.py` | mcp-client 加 `include_mcp=False`；defect-tail 加非法 JSON 不退出 | **两侧都保留**：`kernel/agent/tools/_isolation_worker.py:112` 的 `build_default_registry(include_mcp=False)` 建表；`kernel/agent/tools/_isolation_worker.py:124` 的 `_parse_task_line` 对非法 JSON 返回结构化错误行而非抛异常退出 |
| `tests/test_isolation_worker_protocol.py` | mcp-client 调 worker 替身签名；defect-tail 加非法 JSON 协议测试 | **两侧都保留**：替身与真实签名一致（worker 用 `include_mcp=False` 建表），非法 JSON / 非对象 JSON / 非法审批响应三组测试俱在 |
| `src/agentnodes/foundation/config/__init__.py` | mcp-client 加 `mcp.py` 配置域说明；s6 加 `hub.py` facade 说明 | **两侧都保留**：该文件只有 docstring，**没有 re-export**——包属性上既没有 `ConfigHub` 也没有 `MCPConfig`（R-014：re-export 会让 monkeypatch 静默失效） |

### 3.3 合流后由门禁脚本发现并修掉的漂移

| 文件 | 问题 | 处理 |
|---|---|---|
| `docs/design/code-quality-audit-20261204.md` | 引用行号 262 符号漂移（`load` 实际落在 263） | 按合并树实测订正为 263；`check_doc_code_refs.py` 复跑通过 |

## 4. 三处行为交汇（合并后行为 + 验证方式）

| # | 交汇点 | 合并后行为 | 验证 |
|---|---|---|---|
| ① | 回退链解析 × timeout 小数保留 | `LLMConfig.parse_fallback_chain` 正常解析回退链；桥接层 timeout 走 `coerce_float`，`0.5` 秒不被截断为 0；非法值记 warning 后保留默认值；`coerce_int` 仍服务真整数字段 | `tests/test_llm_fallback_chain.py` + `tests/test_llm_timeout_coercion.py`；探针 `tmp/probe_intersections.py` 断言 1a–1e |
| ② | 非法 JSON 不退出 × `include_mcp=False` | worker 收到脏行回结构化错误行并继续服务；建表固定 `include_mcp=False`（外部 MCP 只在父进程侧连接） | `tests/test_isolation_worker_protocol.py`（含 `test_invalid_json_does_not_kill_worker`）；探针断言 2a–2d |
| ③ | MCP 配置域 × ConfigHub facade 并存 | `foundation/config/mcp.py` 与 `foundation/config/hub.py` 共存；**两侧都不 re-export**，只能走完整路径导入 | `tests/test_config_hub_facade.py` §4；探针断言 3a–3e |

## 5. 体量数字回填（全部由官方脚本重算，无手改数字）

| 脚本 | 回填对象 | 合流后实测 |
|---|---|---|
| `scripts/arch/check_framework_numbers.py --write` | `docs/design/framework-and-principles-v1.2.md` + `docs/框架与理念 · v1.2.html` | L1 123/24,218 · L2 51/12,037 · L3 242/59,581 · L4 84/16,532 · 合计 500/112,368 |
| `scripts/arch/sync_architecture_diagram.py --write` | `docs/architecture-diagram.html` | 同上 + 跨层边 L1→L2 77 · L1→L3 154 · L1→L4 92 · L2→L3 49 · L2→L4 24 · L3→L4 132 · 上行违规 0 |
| `scripts/arch/check_cluster_counts.py --write` | 架构图簇内计数 | L3 三子带与 L4 六桶计数全部一致 |

## 6. 验收

见 CHANGELOG 与本合流分支的验收记录；**门禁在最终干净树上跑**。

# P0 权限边界收敛

> 性质：实施设计

## 现状实测

- `SubAgentTool` 构造 `AgentExecutor` 时只传工具 registry 与 LLM 配置；`AgentExecutor` 从 context 转发的 loop 参数不含 `spec`，子 `AgentLoop` 因而没有父级权限 evaluator / gateway。
- `Tool.ainvoke` 仅在 `ToolContext.permission_evaluator` 非空时执行权限闸；缺少 evaluator 时工具会继续执行。
- `grep` 被 evaluator 作为 R0 自动放行；目标提取没有读取其 `path` 参数。`GrepTool` 将请求路径直接 resolve 后遍历，既未确认搜索根在 workspace 内，也未对候选文件做凭据权限检查。
- 当前 hard-deny 已定义 `.ssh`、`.aws`、`.kube`、`.env` 与 `.env.*` 路径规则；修复复用该规则源，不另建凭据名清单。

## 设计

1. 子 Agent 从调用 `task` 工具的 `ToolContext` 取得父 evaluator 与 gateway，通过 `LoopSpec.permission` 传给子 loop。缺少 evaluator 时，子 Agent 失败关闭；不得沿用低级 `AgentLoop` 的无 evaluator 兼容行为。
2. `AgentExecutor` 接受 context 中明确传入的 `spec`，并将它转发给 `AgentLoop`，不把它渲染进提示词。嵌套 `task` 工具仍由子 registry 排除。
3. evaluator 对 `grep` 以其 `path` 为目标执行现有 hard-deny / 规则匹配；`GrepTool` 在根目录和每个候选文件处校验 real path 位于 workspace 内，并对文件执行 `read` 权限判定。凭据规则继续由现有 hard-deny 提供；需要审批的候选文件不通过同步 grep 扫描。

不采用“只检查 grep 的搜索根”：搜索 `.` 时凭据文件是根目录下的候选目标，单检根目录不能阻止其泄露。也不在 grep 内复制凭据文件名规则，以免与 evaluator 漂移。

## 验收

- 真实父 loop → `task` → 子 loop 的测试证明父级拒绝规则对子 Agent 生效，拒绝结果不包含文件内容；无 evaluator 时拒绝启动。
- grep 测试覆盖凭据文件、工作区外根路径、指向工作区外的 symlink，以及 evaluator 对显式凭据路径的拒绝。
- 既有正常 grep、真实委派、子 Agent 工具集（不含 `task`）行为保持通过。

## 回滚与范围

- 回滚本批权限改动时，按测试 / 实现变更整体回滚；本设计文档随后同步撤销，避免留下失真的安全状态。
- 不改变普通 `AgentLoop` 无 evaluator 的既有低级构造语义；只要求委派边界失败关闭。
- 不扩展到其他路径型工具，也不处理 shell 沙箱、审批系统重构或本设计之外的安全问题。

## 实测结果

- 同步权限回归：95 passed、1 skipped、8 deselected；跳过项是 Windows 缺少创建 symlink 的权限（WinError 1314）。`ruff check` 对本次源码与测试文件通过。
- 真实父 loop → 子 loop 的异步权限拒绝测试已补，但本沙箱在 pytest setup 创建 Windows asyncio loopback `socketpair` 时卡住，超时发生在测试体运行前；因此该端到端用例尚未实测。
- `batch_gate.cmd` 收集 11,070 项（锚点下限 9,469），结构门禁与最终 Ruff 步骤通过。框架 / 架构图统计因 `src/` 在途改动分别多 103 行（kernel 66,142 vs 66,039）及簇统计漂移；官方 `--write` 工具拒绝在 source 未提交时刷新，故保留未同步状态，不绕过保护。覆盖率门禁读到 A 92.6%（锚 93.2%）、C 91.7%（锚 92.7%）；本次未生成新覆盖率报告，不能据此归因到本批改动。

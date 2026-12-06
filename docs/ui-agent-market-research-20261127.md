# 主流 Agent 前端设计调研

> **性质**：调研，不是实施方案。  
> **日期**：2026-11-27。  
> **范围**：编程和工作区 Agent，作为 AgentNodes Chat 工作台的参考；不代表整个 Agent 市场。

## 1. 方法与结论

本次调研 Cursor、Claude Code 的 VS Code 扩展、VS Code 中的 GitHub Copilot、Codex 桌面应用及 OpenCode V2 TUI。依据各家的官方文档和发布文章，对照 [AgentNodes 与 ZCode 调研](./ui-zcode-comparison-20261127.md)及本项目源码。

**未安装或实测上述竞品**：其行为为官方文档描述，可能受产品版本、平台、权限、配置和发布范围影响；Codex 主要依据 2026 年发布文章，不代表现版本全部行为。OpenCode TUI 是终端界面，不应与图形页面的视觉效果直接比较。本次无竞品同条件性能数据，也未对竞品截图进行统一视觉测量。

总体方向：

1. 输入区不仅是文本框，还负责**上下文引用、模式与消息发送策略**。
2. Agent 工作台重视**执行可见性、权限边界、变更审核和会话切换**，而不仅是消息气泡。
3. AgentNodes 已有审批、命令面板、简单 diff 和 Trace，适宜先完善现有能力，再决定是否引入复杂工作流。
4. 上次发现的窄屏遮挡、布局拥挤和键盘可达性问题应优先于新功能；不能用竞品功能清单替代这些已实测问题。

## 2. 各产品设计

### Cursor Agent

- **布局与执行**：官方将 Agent 放在侧面板；可搜索、编辑文件和运行命令。[Agent 概览](https://cursor.com/docs/agent/overview)
- **输入与上下文**：`@` 可引用文件、文件夹、终端、聊天、Git diff 和浏览器；支持图片和语音。输入区上下文环可点击展开分类用量明细。[输入文档](https://cursor.com/docs/agent/prompting)
- **长任务交互**：文档描述排队消息、运行中引导及会话搜索；不同客户端入口和推出状态有差异。checkpoint 可预览并恢复文件，但不删除会话消息，且不代替 Git。[Agent 概览](https://cursor.com/docs/agent/overview)
- **启发**：把“已附加什么上下文”和“消息会立即引导还是排队”明确呈现；不要把文件恢复描述成撤销所有外部操作。

### Claude Code：VS Code 扩展

- **布局**：活动栏入口打开会话列表；聊天面板可在编辑器中调整位置，并支持多会话标签或窗口。[扩展文档](https://code.claude.com/docs/en/vs-code)
- **输入**：可引用当前选区或文件行范围，底部显示模型和权限模式；Plan 模式可在完整 Markdown 视图审核计划。[扩展文档](https://code.claude.com/docs/en/vs-code)
- **变更审核**：Manual 模式下，文件编辑展示原始与建议内容的并排 diff，并提供接受、拒绝及反馈；逐项审核要求 v2.1.275 或以上，超过 100 处变化时按整文件审核。[扩展文档](https://code.claude.com/docs/en/vs-code)
- **启发**：计划、实际操作和修改结果应可互相追踪；审核界面要明确一次变更的范围和生效时机。

### GitHub Copilot：VS Code

- **布局和输入**：有 Chat 视图、编辑器标签、Agents 窗口及轻量 inline chat；`#` 可引用文件、符号、终端选区等上下文，`/` 提供命令。[Chat 文档](https://code.visualstudio.com/docs/chat/chat-overview)
- **运行中消息**：官方区分排队、引导和停止后发送；停止请求不撤销已完成的文件编辑或其他操作。[Chat 文档](https://code.visualstudio.com/docs/chat/chat-overview)
- **权限**：可按 harness 和配置提供单次、会话或持久范围的审批；审批不等于扩大沙箱访问范围。[审批文档](https://code.visualstudio.com/docs/agents/run/approvals)
- **审核**：依 harness 和窗口提供工作集或 diff 审核；工作集不涵盖终端、脚本等所有修改，需另行检查。[审核文档](https://code.visualstudio.com/docs/agents/run/review-code-edits)
- **可访问性**：VS Code 官方记录键盘导航、屏幕阅读器、高对比度主题及 Accessible Diff Viewer；这只证明 VS Code 文档所述能力，不构成其他产品的无障碍排名。[可访问性](https://code.visualstudio.com/docs/configure/accessibility/accessibility)

### Codex 桌面应用

- **工作台**：2026 年发布文章描述按项目组织线程、并行运行 Agent、在线程内审核和评论 diff，以及使用 worktree 隔离并行任务。[官方发布文章](https://openai.com/index/introducing-the-codex-app/)
- **任务与结果**：文章描述后台定时任务完成后进入审核队列，以及管理 skills 的专用界面。这是发布时的产品描述，不等于本次验证了每项功能。
- **平台边界**：文章首发介绍 macOS，2026-03-04 更新说明 Windows 已可用；不据此推断其他平台或当前功能细节。
- **启发**：并行任务需要清楚标记项目、运行状态、产物及隔离范围；worktree 等隔离能力要有实际后端契约，不能只做前端外观。

### OpenCode V2 TUI

- **输入**：官方描述 `@` 搜索文件及行范围、`/` 命令、模型与 Agent 选择；运行中可引导当前任务或排队后续消息。[TUI 文档](https://opencode.ai/docs/cli/tui)
- **会话和撤销**：提供会话列表、标签切换、`/undo` 与 `/redo`；这些语义属于 OpenCode，不应假设与其他产品相同。[TUI 文档](https://opencode.ai/docs/cli/tui)
- **适配与偏好**：侧栏可在空间允许时显示；diff 可按可用宽度选择并排或统一布局，也可选择比较范围。主题、动画和消息呈现有相应设置。[CLI 设置](https://opencode.ai/docs/cli/config)
- **启发**：窄屏应优先保护任务主体，辅助区及 diff 布局按空间调整；不同尺寸下功能入口仍应可发现。

## 3. 按交互维度对照 AgentNodes

| 维度 | 竞品可借鉴设计 | AgentNodes 当前证据与差距 |
|---|---|---|
| 工作台布局 | Claude Code 面板可重定位；Codex 按项目组织线程；OpenCode 侧栏按空间显示。 | 已有会话侧栏、标签、主区域和右面板；375px 与 768px 问题已在[前次实测](./ui-zcode-comparison-20261127.md)记录。优先解决实际空间分配，而非直接复制 IDE 布局。 |
| 输入与上下文 | Cursor 的 `@`、VS Code 的 `#` 可显式附加上下文，Cursor 上下文环可点击明细。 | [Composer](../webui/frontend/src/components/chat/Composer.tsx) 已支持图片、斜杠命令和草稿；上下文明细目前依赖 hover。可先补键盘和触屏入口；统一引用入口须核对后端对象、权限与数据契约。 |
| 会话控制 | Cursor、VS Code 和 OpenCode 区分运行中引导与排队；各产品的按键和时机并不相同。 | 先核对 [Composer](../webui/frontend/src/components/chat/Composer.tsx) 与后端现有消息/取消契约，再设计清晰状态与操作；不把竞品的快捷键直接照搬。 |
| 审批与风险 | VS Code 明确区分审批范围与沙箱；Claude 可在编辑前审核 diff。 | [审批对话框](../webui/frontend/src/components/chat/PermissionRequestDialog.tsx) 已有参数预览、允许/拒绝一次及始终选项、拒绝原因和错误提示；尚未在本次做端到端验收。可改善范围解释和高风险操作提示，不能仅靠 UI 声称沙箱安全。 |
| 变更审阅 | Claude 支持逐项审核；VS Code 明确区分受支持工具的工作集与其他修改；Codex 描述线程内 diff 评论。 | [FileEditBlock](../webui/frontend/src/components/chat/FileEditBlock.tsx) 已有简单逐行 diff，但不等同完整审核、回滚或覆盖全部修改。应先确认变更来源、基线与持久化语义，再考虑文件级审核。 |
| 过程可见性 | 多产品提供计划、工具调用、线程与结果的关联。 | 已有[工具调用组](../webui/frontend/src/components/chat/ToolCallGroup.tsx)及 [Trace 时间线](../webui/frontend/src/components/chat/TraceViewer.tsx)。可强化运行、失败、等待审批、完成之间的可见状态和跳转；需验证真实事件契约。 |
| 快捷键与可访问性 | VS Code 提供可访问 diff、键盘与读屏支持；OpenCode 提供命令面板及主题和动画设置。 | [命令面板](../webui/frontend/src/components/common/CommandPalette.tsx) 已有搜索、会话和面板操作；此前实测模型菜单 Escape 和上下文明细仍有缺口。先补完整键盘流程，再做读屏和对比度验证。 |
| 视觉与性能 | 官方文档显示多种面板和显示模式，但未形成同条件视觉或性能测试。 | [MessageList](../webui/frontend/src/components/chat/MessageList.tsx) 已使用虚拟化。无依据宣称任一产品更快或更易用；应先测长会话、流式渲染、滚动及内存。 |

## 4. 建议推进顺序

1. **先修已有体验缺陷**：按前次调研处理 375px 菜单遮挡、768px 三栏拥挤、Escape、上下文明细触屏/键盘入口和空态反馈。上下文小环保留已决策的单色状态语义。
2. **增强可理解性**：在现有审批与工具调用组件上明确操作对象、审批范围、运行/失败状态和可用的下一步；先验收后端事件和权限语义。
3. **完善审阅**：核实已有 diff 的来源、基线和覆盖范围，再评估文件级审核、评论和回退；明确哪些终端或外部副作用不可撤销。
4. **按需求扩展输入**：在确认文件、会话和插件等引用契约后，评估统一上下文入口；区分排队、引导和停止的实际后端语义。
5. **最后评估多任务工作台**：确认用户是否需要并行 Agent、独立工作区和结果队列，再决定是否引入 worktree 等基础设施。

## 5. 后续验证

- 对选定竞品进行同版本、同平台真机操作，记录入口、状态转换、窄屏表现及截图；本次文档声明不能替代运行验收。
- 对 AgentNodes 验证暗/亮主题、键盘、触屏、读屏、错误态、审批和真实文件变更；区分前端呈现与后端实际行为。
- 性能比较统一硬件、场景、会话长度、缓存和网络条件，多次采样首屏、长列表滚动、流式输出和内存；不以 bundle 大小或一次加载时间推断体验。

本次未修改业务代码，也未提交或发送业务消息。

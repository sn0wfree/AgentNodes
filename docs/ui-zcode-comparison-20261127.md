# ZCode 与 AgentNodes 前端设计对比

> **性质**：调研，不是实施方案或已批准的功能范围。  
> **日期**：2026-11-27。  
> **对象**：本机 AgentNodes Chat 页面和本机 ZCode 安装资料。

## 1. 结论

AgentNodes 已具备会话管理、模型切换、工具调用折叠、上下文用量和消息虚拟化，基础能力并不空白。当前应优先改善中小屏布局、输入区可用性和键盘交互，而不是照搬 ZCode 的组件或动画。

## 2. 范围和证据边界

- **AgentNodes 实测**：登录本地 Chat，观察空态、已有会话、模型菜单、暗/亮主题，使用 375×812、768×900 和约 1270×1272 视口。未发送消息；交互测试后恢复主题、视口并关闭打开的会话标签。
- **AgentNodes 源码**：以本次工作区代码为依据，相关组件见下文链接。静态代码可证明实现方式，不能单独证明所有运行场景。
- **本机 ZCode**：可读取的版本元数据显示 `4.0.0.10870`。`D:\Software\ZCode\resources\app.asar` 读取被沙箱策略拒绝，未绕过限制；未启动 ZCode 验证界面。若需核验当前版本，需调整该路径的沙箱访问策略。
- **随包文档**：`D:\Software\ZCode\resources\glm\packages\design-plugin\README.md` 的 Usage 描述 HTML 草稿预览卡片及内置 Browser 侧栏；这仅是特定设计预览流程的文档声明，不证明通用工具调用的 UI 或实际运行效果。其设计令牌属于项目设计系统文件，不能当作 ZCode 应用主题令牌。
- **历史 ZCode 证据**：[ZCode 3.18.2 源码研究](./ui-zcode-source-research-20261114.md)与 [Composer 研究及回退记录](./design/composer-zcode-inspired-plan-20261125.md)是历史快照，不能当作当前 4.0 版本的实测。bundle 字符串、静态文件和特性名称也不等于功能可用。
- 既有参考还有[工作台设计](./design/ui-workbench-design-20261115.md)和 [Grok Bot 源码研究](./ui-grok-bot-source-research-20261116.md)；后者只是主题设计的辅助参考，并非本次主要对照对象。

## 3. 已观察到的问题和优化方向

优先级仅表达本次调研的建议，非已批准实施顺序。

| 优先级 | 证据 | 影响与建议 |
|---|---|---|
| P0 | **375px 模型菜单遮挡**：菜单左边界约 19px，导航栏占 0–64px；菜单左侧被挡住，窄屏重新打开仍复现。[ComposerStatusBar](../webui/frontend/src/components/chat/ComposerStatusBar.tsx) 使用固定宽度菜单。 | 内容与点击区域受遮挡。按可用视口定位并限制宽度，验证遮挡、滚动和触控。 |
| P0 | **768px 三栏拥挤**：侧栏和右面板同时占位，输入文本区域约 194px，右侧 Token 卡片文字挤成竖排。[AppShell](../webui/frontend/src/components/layout/AppShell.tsx) 在 767px 以下才启用窄屏状态。 | 平板临界宽度下可读性差。根据实际可用内容宽度折叠侧栏或将面板改为覆盖层，不只依赖单个视口断点。 |
| P1 | **思考模式入口消失**：短名/图标折叠档直接隐藏该选择器，见 [ComposerStatusBar](../webui/frontend/src/components/chat/ComposerStatusBar.tsx)。 | 已选择的模式不易发现和调整；可将入口移入“更多”菜单。保留现有宽度驱动折叠，不把历史状态栏膨胀问题当作当前缺陷。 |
| P1 | **模型菜单键盘关闭**：实测打开菜单后按 Escape，菜单仍在；源码主要处理点击外部关闭。 | 补齐 Escape、焦点返回、展开状态和键盘导航。历史 ZCode 研究记录了 Radix 类组件，但未验证当前版本具体交互。 |
| P1 | **上下文明细依赖 hover**：[Composer](../webui/frontend/src/components/chat/Composer.tsx) 的小环被 `aria-hidden`，明细通过 hover 显示。 | 触屏及键盘用户难以打开明细；提供可聚焦、可点击的入口并标注数据来源。保留已决策的**单色小环**，分段信息放在明细中，不恢复多色小环；原因见 [圆环回退记录](./design/composer-zcode-inspired-plan-20261125.md)。 |
| P1 | **空态建议无反馈**：无活动会话时建议按钮仍可点击，实测点击无变化；[QuickStartChips](../webui/frontend/src/components/chat/QuickStartChips.tsx) 遇到无会话直接返回。 | 明确提示先选择或创建会话，或提供明确的新会话流程，避免看似可用却无动作。 |
| P2 | **消息与工具呈现**：实测有思考与工具调用折叠、成功/失败摘要；[ToolCallGroup](../webui/frontend/src/components/chat/ToolCallGroup.tsx) 已有状态分组。 | 保留已有能力，优化失败原因、下一步操作及中英文术语一致性；不要以历史 ZCode 字符串数量判断功能差距。 |
| P2 | **可访问性和视觉密度**：已有主题切换、焦点样式及 reduced-motion 基础；部分辅助文字为 10–11px，见 [ThinkingBlock](../webui/frontend/src/components/chat/ThinkingBlock.tsx) 和 [全局样式](../webui/frontend/src/styles/globals.css)。 | 统一双主题字号、层级和状态色，逐项测对比度、触控目标、焦点顺序及减少动画；本次未完成 WCAG 合规测量。 |

## 4. 与 ZCode 的差距和借鉴

### 输入与功能

历史 [Composer 研究](./design/composer-zcode-inspired-plan-20261125.md)记录了 ZCode 的 `@` 聚合文件、会话和插件，以及 `+` 聚合操作。AgentNodes 已有图片、斜杠命令和按会话保存草稿；统一提及入口是可选方向，应先核对后端契约和实际使用需求，而非只为视觉对齐新增功能。本次无法确认 ZCode 4.0 的当前行为。

AgentNodes 现有工具调用状态、思考折叠及消息操作可作为改进基础。历史研究提及回合导航、终端和其他工作区能力，但本次没有做两款产品的同条件功能验收，不能仅凭静态特征断言当前完整差距。

### 视觉和交互

历史 ZCode 3.18.2 研究描述了中性骨架、语义色、分层令牌和功能性动画；AgentNodes 已有双主题，并在输入区向类似原则收敛。建议继续统一小字号、面板密度和状态层级，不因视觉对齐而迁移 CSS 框架或复刻全部动效。

现有 [工作台设计](./design/ui-workbench-design-20261115.md)和圆环回退记录仍是项目约束：颜色应承载语义，小环保持状态清晰，浅色和暗色需要分别验证。可访问性能力应以实际键盘、触屏和辅助技术操作验证，不以组件库名称推断。

### 性能

[MessageList](../webui/frontend/src/components/chat/MessageList.tsx) 已使用 `react-virtuoso` 消息虚拟化并提供加载更早消息的入口。但渲染时仍会构造、过滤和排序消息列表，可以作为长会话性能剖析候选；**尚未证明其为性能瓶颈**。

本次单次导航观察：`domInteractive` 约 374ms、`load` 约 573ms、12 个资源传输合计约 2.58MB。缓存、服务模式和样本量未控制，仅作现场参考，不是可靠基准。没有同条件 ZCode 运行数据，不能判断哪一方更快。

## 5. 建议验证顺序

1. 先处理 P0 的窄屏菜单遮挡和 768px 栏宽问题，再处理 P1 的入口、键盘与空态反馈。
2. 在 375px、768px 和桌面视口验证两种主题、键盘操作和触屏操作，并检查不同侧栏开关状态。
3. 以真实长会话、工具调用和流式消息测滚动、渲染耗时与内存；先测量再优化。
4. 若要与 ZCode 做性能比较，在相同硬件、相同内容、冷/热缓存和多次采样条件下测首屏、长列表滚动、流式渲染与内存。
5. 如获准读取当前 ZCode 渲染层或可进行同条件真机验收，再更新当前版本的 Composer、上下文环、模型选择、工具呈现、快捷键、动画及主题对比；不要将历史结论自动升级为当前事实。

本次仅调研，未修改项目代码或业务数据。

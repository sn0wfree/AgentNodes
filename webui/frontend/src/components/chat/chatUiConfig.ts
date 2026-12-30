/**
 * Chat UI Config — 从配置文件加载聊天界面视觉样式
 *
 * 配置文件: public/chat-ui-config.json
 * 修改该文件即可改变聊天界面的外观，无需改代码。
 */
import chatUiConfigRaw from '../../../public/chat-ui-config.json'

// ── 类型定义 ───────────────────────────────────────────────────

export interface AssistantConfig {
  avatar: {
    icon: string
    size: number
    gradient: string[]
  }
  labels: {
    modelPrefix: string
    modelSeparator: string
    queuedLabel: string
    toolCountFormat: string
    tokenCountFormat: string
  }
  colors: {
    streamingDot: string
    flatLabel: string
    bubbleLabel: string
    timestamp: string
  }
  visibility: {
    showVerifiabilityBadge: boolean
    showStreamingStatus: boolean
  }
}

export interface UserBubbleConfig {
  labels: {
    userLabel: string
    editLabel: string
    resendLabel: string
    cancelLabel: string
  }
  colors: {
    label: string
    timestamp: string
    gradient: string[]
  }
  // 气泡尺寸（maxWidth / borderRadius / padding）已统一到
  // src/config/uiConfig.ts 的 DEFAULT_UI_CONFIG.bubbles.user（唯一默认值来源）；
  // 本文件不再保留重复的 sizing 默认值。
  visibility: {
    allowEdit: boolean
  }
}

export interface ToolCallConfig {
  icons: {
    default: string
    status: Record<string, string>
  }
  colors: {
    running: { border: string; bg: string }
    error: { border: string; bg: string }
    done: { border: string; bg: string }
    pending: { border: string; bg: string }
  }
  labels: {
    dangerousBadge: string
    dangerousTooltip: string
  }
  dangerousTools: string[]
  visibility: {
    showArgsPreview: boolean
    showResultSummary: boolean
    showDuration: boolean
    showCopy: boolean
    showRetry: boolean
    showDangerousBadge: boolean
  }
}

export interface ThinkingConfig {
  icons: {
    header: string
  }
  colors: {
    border: string
    background: string
    headerText: string
    contentText: string
    accent: string
  }
  labels: {
    streamingFormat: string
    doneFormat: string
    charCountSuffix: string
  }
  sizing: {
    maxHeight: number
    charThreshold: number
  }
  visibility: {
    showCopy: boolean
    showCharCount: boolean
  }
}

export interface MessageListConfig {
  labels: {
    roundSeparator: string
    emptyTitle: string
    emptyDescription: string
    loadMore: string
    errorLabel: string
    errorDetail: string
    compactionLabel: string
    /** 压缩成功横幅文案，支持 {layer} 占位符 */
    compactSuccess: string
    /** 压缩失败/回滚横幅文案，支持 {error} 占位符 */
    compactFailed: string
    /** 压不动后截断超大工具结果的横幅文案，支持 {count} 占位符 */
    compactTruncated: string
    scrollToBottom: string
  }
  colors: {
    separatorLine: string
    separatorPill: string
    separatorText: string
  }
  visibility: {
    showDaySeparators: boolean
    showQuickStartChips: boolean
    showContextBar: boolean
    showCompactBanner: boolean
  }
}

export interface PageShellConfig {
  layout: {
    headerHeight: number
    contentMaxWidth: number
    contentPadding: { x: number; y: number }
  }
  labels: {
    themeLightLabel: string
    themeDarkLabel: string
    /** 跟随系统主题标签（缺省时组件回退「跟随系统」） */
    themeSystemLabel?: string
  }
  visibility: {
    showThemeToggle: boolean
  }
}

/** §9 复核批：上下文分段聚合行（后端细拆 → 前端配置聚合）。 */
export interface ContextUsageGroup {
  /** 聚合后的展示 key（如 messages / tool_traffic） */
  key: string
  label: string
  colorVar: string
  /** 聚合哪些后端细粒度段 */
  source: string[]
}

export interface ContextUsageConfig {
  groups: ContextUsageGroup[]
}

/** 分叉 / 回合导航（2026-11-28 分叉实施 B2）。语义见 GLOSSARY「分叉」。 */
export interface ForkConfig {
  labels: {
    /** 助手消息：复制含本回合的前缀到新会话 */
    forkFromHere: string
    /** 助手消息：从本回合用户消息之前分叉并自动重发原内容（仅文本重发） */
    retryTurn: string
    /** 用户消息编辑态：从本条之前分叉，草稿预填到新会话 */
    editAndFork: string
    forkedToast: string
    /** 草稿持久化失败时的提示（2026-11-29 裁决：不得静默失败） */
    draftSaveFailed: string
  }
  visibility: {
    allowFork: boolean
  }
}

export interface ChatUiConfig {
  assistant: AssistantConfig
  userBubble: UserBubbleConfig
  toolCall: ToolCallConfig
  thinking: ThinkingConfig
  messageList: MessageListConfig
  pageShell: PageShellConfig
  contextUsage?: ContextUsageConfig
  fork?: ForkConfig
}

// ── 导出配置 ───────────────────────────────────────────────────

export const chatUiConfig: ChatUiConfig = chatUiConfigRaw as ChatUiConfig

// ── 公共 API ───────────────────────────────────────────────────

/**
 * 获取完整的聊天界面配置
 */
export function getChatConfig(): ChatUiConfig {
  return chatUiConfig
}

/**
 * 获取特定部分的配置
 */
export function getAssistantConfig(): AssistantConfig {
  return chatUiConfig.assistant
}

export function getUserBubbleConfig(): UserBubbleConfig {
  return chatUiConfig.userBubble
}

export function getToolCallConfig(): ToolCallConfig {
  return chatUiConfig.toolCall
}

export function getThinkingConfig(): ThinkingConfig {
  return chatUiConfig.thinking
}

export function getMessageListConfig(): MessageListConfig {
  return chatUiConfig.messageList
}

/** CompactBanner 文案的代码内兜底（与 chat-ui-config.json 的 messageList.labels 一致）。 */
export const DEFAULT_COMPACT_BANNER_LABELS = {
  compactSuccess: '上下文已压缩: {layer}',
  compactFailed: '上下文压缩失败，已保留完整历史：{error}',
  compactTruncated: '上下文超限：已截断 {count} 条超大工具结果（完整原文已保留）',
}

/** 读取 CompactBanner 文案；配置缺字段/空字符串时回退代码默认值。 */
export function getCompactBannerLabels(): {
  compactSuccess: string
  compactFailed: string
  compactTruncated: string
} {
  const labels = chatUiConfig.messageList?.labels
  return {
    compactSuccess: labels?.compactSuccess || DEFAULT_COMPACT_BANNER_LABELS.compactSuccess,
    compactFailed: labels?.compactFailed || DEFAULT_COMPACT_BANNER_LABELS.compactFailed,
    compactTruncated: labels?.compactTruncated || DEFAULT_COMPACT_BANNER_LABELS.compactTruncated,
  }
}

export function getPageShellConfig(): PageShellConfig {
  return chatUiConfig.pageShell
}

/** 上下文分段聚合配置（后端细拆 11 段 → 前端配置聚合）。
 *  JSON 缺 contextUsage 段或配置非法时回退代码内默认，保证弹层永远可渲染。 */
export function getContextUsageConfig(): ContextUsageConfig {
  const groups = chatUiConfig.contextUsage?.groups
  if (Array.isArray(groups) && groups.length > 0) return { groups }
  return { groups: DEFAULT_CONTEXT_USAGE_GROUPS }
}

/** 代码内兜底（与 chat-ui-config.json 的 fork 段保持一致）。 */
export const DEFAULT_FORK_CONFIG: ForkConfig = {
  labels: {
    forkFromHere: '从此分叉',
    retryTurn: '重试本回合（仅重发文本）',
    editAndFork: '编辑并分叉',
    forkedToast: '已分叉',
    draftSaveFailed: '已分叉，但草稿保存失败，请在新会话中手动重新输入',
  },
  visibility: {
    allowFork: true,
  },
}

/** 分叉配置。JSON 缺 fork 段时回退代码内默认（模式同 contextUsage）。 */
export function getForkConfig(): ForkConfig {
  const fork = chatUiConfig.fork
  if (
    fork &&
    fork.labels &&
    typeof fork.visibility?.allowFork === 'boolean'
  ) {
    return fork
  }
  return DEFAULT_FORK_CONFIG
}

/** 代码内兜底分组（与 chat-ui-config.json 的 contextUsage.groups 保持一致）。 */
export const DEFAULT_CONTEXT_USAGE_GROUPS: ContextUsageGroup[] = [
  { key: 'messages', label: '历史消息', colorVar: '--viz-1', source: ['user_text', 'assistant_text'] },
  { key: 'images', label: '图片（估算）', colorVar: '--viz-2', source: ['images'] },
  { key: 'tool_traffic', label: '工具流量', colorVar: '--viz-8', source: ['tool_calls', 'tool_results'] },
  { key: 'system_prompt', label: '系统提示', colorVar: '--viz-3', source: ['system_prompt'] },
  { key: 'meta_user_context', label: '用户上下文', colorVar: '--viz-5', source: ['meta_user_context'] },
  { key: 'skills', label: '技能', colorVar: '--viz-2', source: ['skills'] },
  { key: 'tool_prompt', label: '工具说明', colorVar: '--viz-4', source: ['tool_prompt'] },
  { key: 'system_tool_schemas', label: '工具 Schema', colorVar: '--viz-6', source: ['system_tool_schemas'] },
  { key: 'mcp_tool_schemas', label: 'MCP Schema', colorVar: '--viz-7', source: ['mcp_tool_schemas'] },
  // 「其他」兜底行：后端新增细段而前端未配置时，未被引用的段归到这里，
  // 保证展示合计 == 后端总量（占比不失真）。
  { key: 'other', label: '其他', colorVar: '--viz-8', source: [] },
]

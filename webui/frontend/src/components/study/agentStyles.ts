/**
 * Agent Styles — 从配置文件加载 agent 视觉样式
 *
 * 配置文件: public/agent-styles.json
 * 修改该文件即可改变 agent 的颜色、图标、标签，无需改代码。
 */
import agentStylesConfig from '../../../public/agent-styles.json'

// ── 类型定义 ───────────────────────────────────────────────────

export interface AgentStyleConfig {
  name: string
  icon: string
  color: string
  category: string
  description?: string
}

export interface CategoryConfig {
  label: string
  color: string
}

export interface AgentStylesConfig {
  agents: Record<string, AgentStyleConfig>
  categories: Record<string, CategoryConfig>
  default: AgentStyleConfig
}

export interface AgentStyle extends AgentStyleConfig {
  text: string      // Tailwind text color class
  bg: string        // Tailwind background color class
  border: string    // Tailwind border color class
}

// ── 颜色映射 ───────────────────────────────────────────────────

const COLOR_MAP: Record<string, { text: string; bg: string; border: string }> = {
  blue:    { text: 'text-info-fg',     bg: 'bg-info-surface',     border: 'border-info-border' },
  violet:  { text: 'text-thinking-fg', bg: 'bg-thinking-surface', border: 'border-thinking-border' },
  emerald: { text: 'text-success-fg',  bg: 'bg-success-surface',  border: 'border-success-border' },
  cyan:    { text: 'text-info-fg',     bg: 'bg-info-surface',     border: 'border-info-border' },
  amber:   { text: 'text-warning-fg',  bg: 'bg-warning-fill',     border: 'border-warning-border' },
  red:     { text: 'text-danger-fg',   bg: 'bg-danger-surface',   border: 'border-danger-border' },
  yellow:  { text: 'text-warning-fg',  bg: 'bg-warning-fill',     border: 'border-warning-border' },
  pink:    { text: 'text-danger-fg',   bg: 'bg-danger-surface',   border: 'border-danger-border' },
  orange:  { text: 'text-warning-fg',  bg: 'bg-warning-fill',     border: 'border-warning-border' },
  slate:   { text: 'text-muted',       bg: 'bg-surface-raised',   border: 'border-strong' },
}

// ── 导出配置 ───────────────────────────────────────────────────

export const agentStyles: AgentStylesConfig = agentStylesConfig as AgentStylesConfig

// ── 公共 API ───────────────────────────────────────────────────

/**
 * 获取 agent 的完整样式配置
 * @param agentId - agent ID（如 "researcher", "strategist"）
 * @returns AgentStyle 对象，包含颜色、图标、标签等
 */
export function getAgentStyle(agentId: string): AgentStyle {
  const config = agentStyles.agents[agentId] || agentStyles.default
  const colors = COLOR_MAP[config.color] || COLOR_MAP.slate
  return {
    ...config,
    ...colors,
  }
}

/**
 * 获取 category 的样式配置
 * @param category - 分类名（如 "research", "execution"）
 */
export function getCategoryStyle(category: string) {
  return agentStyles.categories[category] || { label: category, color: 'slate' }
}

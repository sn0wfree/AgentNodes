import { type ReactNode } from 'react'

interface BadgeProps {
  children: ReactNode
  variant?: 'default' | 'success' | 'warning' | 'error' | 'info'
  size?: 'sm' | 'md'
}

const VARIANT_CLASSES = {
  default: 'bg-surface-raised text-foreground',
  success: 'bg-success-surface text-success-fg',
  warning: 'bg-warning-fill text-warning-fg',
  error: 'bg-danger-surface text-danger-fg',
  info: 'bg-info-surface text-info-fg',
}

export function Badge({ children, variant = 'default', size = 'sm' }: BadgeProps) {
  return (
    <span
      className={`inline-flex items-center rounded-full font-medium
        ${VARIANT_CLASSES[variant]}
        ${size === 'sm' ? 'px-2 py-0.5 text-xs' : 'px-2.5 py-1 text-sm'}
      `}
    >
      {children}
    </span>
  )
}

import { useSyncExternalStore } from 'react'
import { getUiConfig, subscribeUiConfig, type UiConfig } from '../config/uiConfig'

/**
 * 订阅 ui-config.json 生效配置（启动加载完成后触发重渲染）。
 * 组件只读配置；配置加载失败保持代码默认值，不阻塞首屏。
 */
export function useUiConfig(): UiConfig {
  return useSyncExternalStore(
    (onStoreChange) => subscribeUiConfig(() => onStoreChange()),
    getUiConfig,
    getUiConfig,
  )
}

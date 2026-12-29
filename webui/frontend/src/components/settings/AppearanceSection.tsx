import { Palette } from 'lucide-react'
import { Section, ThemeBtn, SizeBtn } from './shared'
import { useThemeStore, type ThemeSetting } from '../../stores/theme'
import { useLayoutStore, type FontSize } from '../../stores/layout'

/**
 * Appearance settings.
 *
 * Theme is wired to the real theme store (the same one the top-bar toggle
 * uses), so choosing 暗色/亮色 here takes effect immediately and persists.
 *
 * Font size now maps to the layout store's data-font-size attribute; the
 * actual scale is applied by CSS tokens (--font-scale) and the two smallest
 * HUD sizes (3xs/2xs) intentionally stay unscaled.
 */
export function AppearanceSection() {
  const themeSetting = useThemeStore((s) => s.themeSetting)
  const setTheme = useThemeStore((s) => s.setTheme)
  const fontSize = useLayoutStore((s) => s.fontSize)
  const setFontSize = useLayoutStore((s) => s.setFontSize)

  const themeOptions: Array<{ label: string; value: ThemeSetting }> = [
    { label: '暗色', value: 'dark' },
    { label: '亮色', value: 'light' },
    { label: '跟随系统', value: 'system' },
  ]
  const fontOptions: Array<{ label: string; value: FontSize }> = [
    { label: '小', value: 'small' },
    { label: '中', value: 'medium' },
    { label: '大', value: 'large' },
  ]

  return (
    <Section icon={Palette} title="外观设置">
      <div className="space-y-3 text-sm">
        <div>
          <p className="mb-2 text-muted">主题</p>
          <div className="flex gap-2">
            {themeOptions.map((opt) => (
              <ThemeBtn
                key={opt.value}
                label={opt.label}
                active={themeSetting === opt.value}
                onClick={() => setTheme(opt.value)}
              />
            ))}
          </div>
        </div>
        <div>
          <p className="mb-2 text-muted">字体大小</p>
          <div className="flex gap-2">
            {fontOptions.map((opt) => (
              <SizeBtn
                key={opt.value}
                label={opt.label}
                active={fontSize === opt.value}
                onClick={() => setFontSize(opt.value)}
              />
            ))}
          </div>
        </div>
      </div>
    </Section>
  )
}

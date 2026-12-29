import { describe, it, expect, afterEach } from 'vitest'
import { render, screen } from '@testing-library/react'
import { MessageBubble } from '../components/chat/MessageBubble'
import { chatUiConfig } from '../components/chat/chatUiConfig'
import { applyUiConfig } from '../config/uiConfig'
import type { Message } from '../stores/chat'

const baseMsg: Message = {
  id: 'm1',
  session_id: 's1',
  role: 'user',
  parts: [{ type: 'text', id: 'test-1', text: '你好' }],
  created_at: 1700000000,
}

describe('MessageBubble', () => {
  it('renders right-aligned bubble in bubble mode', () => {
    const { container } = render(<MessageBubble message={baseMsg} layout="bubble" />)
    const wrapper = container.firstChild as HTMLElement
    // Outer wrapper: flex justify-end
    expect(wrapper.className).toContain('justify-end')
    expect(container.querySelector('.user-message-bubble')).toBeTruthy()
    expect(screen.getByText('你好')).toBeTruthy()
  })

  it('renders left-aligned flat layout in flat mode', () => {
    const { container } = render(<MessageBubble message={baseMsg} layout="flat" />)
    const wrapper = container.firstChild as HTMLElement
    // No justify-end in flat mode
    expect(wrapper.className).not.toContain('justify-end')
    // "You" label visible
    expect(screen.getByText('You')).toBeTruthy()
    // Text content visible
    expect(screen.getByText('你好')).toBeTruthy()
  })
})

// ── P0-3: userBubble config drives labels + edit visibility ──
// The config is a shared singleton; mutations are restored per test.

const userBubbleBackup = JSON.parse(JSON.stringify(chatUiConfig.userBubble))
afterEach(() => {
  // Fresh clone each time: a direct re-assign would alias the backup to the
  // singleton after the first restore, letting mutations leak across tests.
  chatUiConfig.userBubble = JSON.parse(JSON.stringify(userBubbleBackup))
  applyUiConfig({})
})

describe('MessageBubble — P0-3 config wiring', () => {
  it('allowEdit=false hides the edit button in both layouts', () => {
    chatUiConfig.userBubble.visibility.allowEdit = false
    const bubble = render(<MessageBubble message={baseMsg} layout="bubble" />)
    expect(bubble.queryByTitle('编辑')).toBeNull()
    bubble.unmount()
    const flat = render(<MessageBubble message={baseMsg} layout="flat" />)
    expect(flat.queryByTitle('编辑')).toBeNull()
  })

  it('allowEdit=true (default) keeps the edit button', () => {
    chatUiConfig.userBubble.visibility.allowEdit = true
    const { queryByTitle } = render(<MessageBubble message={baseMsg} layout="bubble" />)
    expect(queryByTitle('编辑')).toBeTruthy()
  })

  it('labels.userLabel drives the flat-mode author label', () => {
    chatUiConfig.userBubble.labels.userLabel = '测试者'
    render(<MessageBubble message={baseMsg} layout="flat" />)
    expect(screen.getByText('测试者')).toBeTruthy()
    expect(screen.queryByText('You')).toBeNull()
  })

  it('labels.editLabel drives the edit button title', () => {
    chatUiConfig.userBubble.labels.editLabel = '改这条'
    const { getByTitle } = render(<MessageBubble message={baseMsg} layout="bubble" />)
    expect(getByTitle('改这条')).toBeTruthy()
    expect(document.querySelector('[title="编辑"]')).toBeNull()
  })
})
describe('MessageBubble — 批 3 气泡配置', () => {
  it('uses 70% max width + configured radius/padding by default', () => {
    const { container } = render(<MessageBubble message={baseMsg} layout="bubble" />)
    const wrapper = container.firstElementChild as HTMLElement
    expect(wrapper.className).toContain('justify-end')
    const holder = wrapper.firstElementChild as HTMLElement
    expect(holder.style.maxWidth).toBe('70%')
    const bubble = container.querySelector('.user-message-bubble') as HTMLElement
    expect(bubble.style.borderRadius).toBe('16px 16px 6px 16px')
    expect(bubble.className).toContain('chat-copy')
  })

  it('applies custom user bubble config from ui-config', () => {
    applyUiConfig({
      bubbles: {
        user: {
          maxWidth: '82%',
          borderRadius: '10px',
          paddingX: '18px',
          paddingY: '6px',
          background: '#223344',
          borderColor: '#556677',
        },
      },
    })
    const { container } = render(<MessageBubble message={baseMsg} layout="bubble" />)
    const holder = container.firstElementChild!.firstElementChild as HTMLElement
    expect(holder.style.maxWidth).toBe('82%')
    const bubble = container.querySelector('.user-message-bubble') as HTMLElement
    expect(bubble.style.borderRadius).toBe('10px')
    expect(bubble.style.padding).toBe('6px 18px')
    expect(bubble.style.borderColor).toBeTruthy()
    expect(bubble.style.backgroundColor || bubble.style.background).toBeTruthy()
  })

  it('removes the user bubble surface decoration when enabled=false', () => {
    applyUiConfig({ bubbles: { user: { enabled: false } } })
    const { container } = render(<MessageBubble message={baseMsg} layout="bubble" />)
    const bubble = container.querySelector('.user-message-bubble') as HTMLElement
    expect(bubble.style.backgroundColor).toBe('transparent')
    expect(bubble.style.borderWidth).toBe('0px')
  })
})

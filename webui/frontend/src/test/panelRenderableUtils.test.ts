// 纯函数工具补测（覆盖率实测偏低的两处）：
//   - components/study/utils.ts   73.3%（formatDateTime / formatTime / clampRound）
//   - utils/equityCurve.ts        （面板可渲染物 + 回测指标解码）
//
// 锁住的契约：
//   * 时间格式化对空值/非法值回落 "—"，且按本地时区输出。
//   * clampRound 把 0 也抬到 1（``??`` 只挡 null/undefined，不挡 0）。
//   * 面板取**最新**的可渲染物；图表要非空 data，HTML 要有 content。
//   * run_backtest 指标解码：围栏 JSON 容错、ann_return→total_return 映射、
//     非有限数字被丢弃、解析失败返回 null 而非崩溃。
import { describe, it, expect } from 'vitest'
import { formatDateTime, formatTime, clampRound } from '../components/study/utils'
import {
  extractLatestPanelItem,
  extractLatestBacktestMetrics,
  extractEquityCurve,
} from '../utils/equityCurve'
import type { Message } from '../stores/chat'

function msg(over: Partial<Message> & { id: string; created_at: number }): Message {
  return {
    session_id: 's1',
    role: 'assistant',
    parts: [],
    ...over,
  } as Message
}

describe('study/utils — formatDateTime', () => {
  it('formats an ISO timestamp as YYYY-MM-DD HH:mm', () => {
    // 用本地时区构造，避开时区偏移带来的断言脆弱性
    const d = new Date(2026, 0, 2, 3, 4)
    expect(formatDateTime(d.toISOString())).toBe('2026-01-02 03:04')
  })

  it('pads single-digit month/day/hour/minute', () => {
    const d = new Date(2026, 8, 7, 9, 5)
    expect(formatDateTime(d.toISOString())).toBe('2026-09-07 09:05')
  })

  it('falls back to "—" for missing input', () => {
    expect(formatDateTime(undefined)).toBe('—')
    expect(formatDateTime(null)).toBe('—')
    expect(formatDateTime('')).toBe('—')
  })

  it('falls back to "—" for an unparseable timestamp', () => {
    expect(formatDateTime('not-a-date')).toBe('—')
  })
})

describe('study/utils — formatTime', () => {
  it('formats an ISO timestamp as HH:mm:ss', () => {
    const d = new Date(2026, 0, 2, 3, 4, 5)
    expect(formatTime(d.toISOString())).toBe('03:04:05')
  })

  it('falls back to "—" for missing or invalid input', () => {
    expect(formatTime(undefined)).toBe('—')
    expect(formatTime('nope')).toBe('—')
  })
})

describe('study/utils — clampRound', () => {
  it('raises 0 to 1 (?? does not guard falsy values)', () => {
    expect(clampRound(0)).toBe(1)
  })

  it('keeps a positive round as-is', () => {
    expect(clampRound(7)).toBe(7)
  })

  it('treats null/undefined as round 1', () => {
    expect(clampRound(null)).toBe(1)
    expect(clampRound(undefined)).toBe(1)
  })
})

describe('equityCurve — extractLatestPanelItem', () => {
  it('returns null when there is no renderable', () => {
    expect(extractLatestPanelItem([msg({ id: 'm1', created_at: 1 })])).toBeNull()
  })

  it('picks the newest chart part', () => {
    const result = extractLatestPanelItem([
      msg({
        id: 'm1',
        created_at: 10,
        parts: [
          { type: 'chart', chart_type: 'line', title: 'old', data: [{ x: 1, y: 2 }] } as never,
        ],
      }),
      msg({
        id: 'm2',
        created_at: 20,
        parts: [
          { type: 'chart', chart_type: 'bar', title: 'new', data: [{ x: 3, y: 4 }] } as never,
        ],
      }),
    ])
    expect(result?.kind).toBe('chart')
    expect(result?.chart?.title).toBe('new')
    expect(result?.message_id).toBe('m2')
  })

  it('ignores a chart with empty data', () => {
    const result = extractLatestPanelItem([
      msg({
        id: 'm1',
        created_at: 10,
        parts: [{ type: 'chart', chart_type: 'line', data: [] } as never],
      }),
    ])
    expect(result).toBeNull()
  })

  it('picks an HTML part when it is the newest renderable', () => {
    const result = extractLatestPanelItem([
      msg({
        id: 'm1',
        created_at: 5,
        parts: [{ type: 'chart', chart_type: 'line', data: [{ x: 1, y: 2 }] } as never],
      }),
      msg({
        id: 'm2',
        created_at: 15,
        parts: [{ type: 'html', title: '报告', content: '<p>x</p>' } as never],
      }),
    ])
    expect(result?.kind).toBe('html')
    expect(result?.html?.content).toBe('<p>x</p>')
  })

  it('ignores an HTML part with empty content', () => {
    const result = extractLatestPanelItem([
      msg({
        id: 'm1',
        created_at: 10,
        parts: [{ type: 'html', content: '' } as never],
      }),
    ])
    expect(result).toBeNull()
  })
})

describe('equityCurve — extractLatestBacktestMetrics', () => {
  it('returns null when there is no run_backtest result', () => {
    expect(extractLatestBacktestMetrics([msg({ id: 'm1', created_at: 1 })])).toBeNull()
  })

  it('decodes metrics from a plain JSON result', () => {
    const result = extractLatestBacktestMetrics([
      msg({
        id: 'm1',
        created_at: 10,
        parts: [
          {
            type: 'tool_call',
            name: 'run_backtest',
            result: JSON.stringify({
              run: 'run_1',
              strategy: 'mom',
              metrics: { ann_return: 0.12, sharpe: 0.9, max_drawdown: -0.14, win_rate: 0.6 },
            }),
          } as never,
        ],
      }),
    ])
    expect(result?.total_return).toBe(0.12)
    expect(result?.annual_return).toBe(0.12)
    expect(result?.sharpe).toBe(0.9)
    expect(result?.run).toBe('run_1')
    expect(result?.strategy).toBe('mom')
  })

  it('parses a ```json fenced result', () => {
    const result = extractLatestBacktestMetrics([
      msg({
        id: 'm1',
        created_at: 10,
        parts: [
          {
            type: 'tool_call',
            name: 'run_backtest',
            result: '```json\n{"metrics": {"sharpe": 0.5}}\n```',
          } as never,
        ],
      }),
    ])
    expect(result?.sharpe).toBe(0.5)
  })

  it('drops non-finite metric values instead of propagating them', () => {
    const result = extractLatestBacktestMetrics([
      msg({
        id: 'm1',
        created_at: 10,
        parts: [
          {
            type: 'tool_call',
            name: 'run_backtest',
            result: JSON.stringify({ metrics: { sharpe: null, win_rate: 'x' } }),
          } as never,
        ],
      }),
    ])
    expect(result?.sharpe).toBeUndefined()
    expect(result?.win_rate).toBeUndefined()
  })

  it('returns null for an unparseable result (no crash)', () => {
    const result = extractLatestBacktestMetrics([
      msg({
        id: 'm1',
        created_at: 10,
        parts: [
          { type: 'tool_call', name: 'run_backtest', result: 'not json at all' } as never,
        ],
      }),
    ])
    expect(result).toBeNull()
  })

  it('ignores tool calls other than run_backtest', () => {
    const result = extractLatestBacktestMetrics([
      msg({
        id: 'm1',
        created_at: 10,
        parts: [
          {
            type: 'tool_call',
            name: 'list_history',
            result: JSON.stringify({ metrics: { sharpe: 9 } }),
          } as never,
        ],
      }),
    ])
    expect(result).toBeNull()
  })
})

describe('equityCurve — extractEquityCurve', () => {
  it('returns null when no line chart matches the equity title patterns', () => {
    const result = extractEquityCurve([
      msg({
        id: 'm1',
        created_at: 10,
        parts: [
          { type: 'chart', chart_type: 'bar', title: '成交量', data: [{ x: 1, y: 2 }] } as never,
        ],
      }),
    ])
    expect(result).toBeNull()
  })

  it('decodes points from a matching line chart', () => {
    const result = extractEquityCurve([
      msg({
        id: 'm1',
        created_at: 10,
        parts: [
          {
            type: 'chart',
            chart_type: 'line',
            title: '净值曲线',
            data: [{ d: '2026-01-01', v: 1.0 }, { d: '2026-01-02', v: 1.1 }],
          } as never,
        ],
      }),
    ])
    expect(result?.title).toBe('净值曲线')
    expect(result?.points).toHaveLength(2)
    expect(result?.points[0]).toEqual({ label: '2026-01-01', value: 1.0 })
  })

  it('picks the newest matching curve', () => {
    const result = extractEquityCurve([
      msg({
        id: 'm1',
        created_at: 10,
        parts: [
          { type: 'chart', chart_type: 'line', title: 'nav', data: [{ v: 1 }] } as never,
        ],
      }),
      msg({
        id: 'm2',
        created_at: 20,
        parts: [
          { type: 'chart', chart_type: 'line', title: 'nav', data: [{ v: 2 }] } as never,
        ],
      }),
    ])
    expect(result?.timestamp).toBe(20)
    expect(result?.points[0].value).toBe(2)
  })
})

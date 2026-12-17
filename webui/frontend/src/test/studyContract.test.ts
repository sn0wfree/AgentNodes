/**
 * Study API 契约一致性测试（现在守护「后端已移除该路由」这一侧）。
 *
 * 事实来源：后端 `/api/study` 路由已随 apps/study 在 2026-11-05 批次 3
 * 移除 —— 见 `src/agentnodes/interfaces/api/app.py` 路由挂载段的注释
 * （「study / slash_commands 两个 router 已随 apps/study 移除」）。
 * `webui/frontend/openapi.json` 于 2026-12-08 按真实代码重建后，
 * 不再包含任何 `/api/study` 路径，也不再导出 study 专属 schema。
 *
 * 所以本文件不再断言「后端存在 study 契约」，改为断言「后端已不再宣称
 * 这些路由」—— 若将来把 study router 重新挂回，快照会重新长出这些路径与
 * schema，本守卫即转红。
 *
 * 前端侧仍保留整套 study 表面：`src/api/client.ts` 的 study 调用、
 * `App.tsx` 的 `/study` 与 `/study/:studyId` 路由、`src/components/study/*`、
 * `src/pages/StudyPage.tsx`、`src/stores/study.ts`、
 * `src/hooks/sse/studyHandlers.ts` —— 它们指向已删除的后端路由，属于孤儿面，
 * 待单独清理（`docs/guides/code-map.md` §6 记为「P2 前端 Study API 死端点
 * 16 个」）。本测试只负责守住后端那一侧。
 *
 * 下方两条 client.ts 手写类型断言与 openapi.json 无关：它们校验
 * `src/api/client.ts` 里 study 手写类型自身的形状，保留不动。
 */
import { describe, expect, it } from 'vitest'
import fs from 'node:fs'
import path from 'node:path'

import type {
  StudyStartResponse,
  StudyStatusResponse,
  StudyListResponse,
  StudySummaryResponse,
  StudyControlResponse,
  StudyDirectivesResponse,
  StudyRoundSummary,
  MetricTarget,
  StudySummary,
  LeverScoreSummary,
  StudyDirectiveItem,
} from '../api/client'

// eslint-disable-next-line @typescript-eslint/no-require-imports
const openapi = JSON.parse(
  fs.readFileSync(path.resolve(__dirname, '../../openapi.json'), 'utf-8')
)

describe('study API contract (openapi.json ↔ client.ts)', () => {
  it('openapi.json no longer advertises study routes or schemas', () => {
    // 路径侧：后端 study router 已删除，快照里不应再出现任何 /api/study 路径。
    const studyPaths = Object.keys(openapi.paths ?? {}).filter((p: string) =>
      p.startsWith('/api/study')
    )
    expect(studyPaths).toEqual([])

    // schema 侧：study 专属 schema 不应再被导出。
    const schemas = openapi.components?.schemas ?? {}
    const studySchemas = Object.keys(schemas).filter((s: string) =>
      s.startsWith('Study')
    )
    expect(studySchemas).toEqual([])
    expect(schemas['StudyRoundModel']).toBeUndefined()
    expect(schemas['StudySummaryResponse']).toBeUndefined()
  })

  it('client.ts hand-written types cover the core fields', () => {
    // Compile-time checks: accessing a missing key errors (ts-expect-error
    // would fire if the key did not exist).
    const status = {} as StudyStatusResponse
    status.study_id satisfies string | undefined
    status.execution_status satisfies string | undefined
    status.metric_targets satisfies MetricTarget[] | undefined
    status.goal_snapshot satisfies unknown

    const start = {} as StudyStartResponse
    start.study_id satisfies string
    start.execution_status satisfies string

    const list = {} as StudyListResponse
    list.studies satisfies StudySummary[]

    const summary = {} as StudySummaryResponse
    summary.recent_rounds satisfies StudyRoundSummary[]
    summary.scoreboard satisfies LeverScoreSummary[]

    const ctrl = {} as StudyControlResponse
    ctrl.action satisfies string

    const dirs = {} as StudyDirectivesResponse
    dirs.directives satisfies StudyDirectiveItem[]
  })

  it('client.ts round summary uses round_num (never round)', () => {
    const r = {} as StudyRoundSummary
    r.round_num satisfies number
    // @ts-expect-error — round must NOT exist on the wire type
    r.round satisfies number
  })
})

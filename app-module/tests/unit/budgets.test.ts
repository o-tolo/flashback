import { expect, it } from 'vitest'
import { effectiveUsage } from '../../src/domain/budgets'
import { pageSchema } from '../../src/api/dto'
import type { ArchivedOutcome, OutboxEntry, ReplicaMeta } from '../../src/domain/models'
import examples from '../../../core-module/docs/test-results/mobile-api-examples.json'
const page = pageSchema.parse(examples.bootstrap_pages[0])
const meta: ReplicaMeta = { id:'replica', serverId:'s', activeGeneration:'g', cursor:'opaque', protocol_version:1, parameters:page.parameters, daily_usage:{...page.daily_usage,local_date:'2026-03-29',reviews_today:2,new_answered_today:1,daily_budget_remaining:48,new_budget_remaining:19}, generated_at:'2026-03-29T12:00:00Z',syncedAt:'2026-03-29T12:00:00Z' }
function pending(id = '1', instant = '2026-03-29T12:01:00Z'): OutboxEntry { return {id,serverId:'s',sessionId:'session',questionId:'q',payload:{id,question_id:'q',correct:true,elapsed_ms:50,reviewed_at:instant},wasNew:true,state:'pending',attempts:0} }
function ack(reconciled: boolean): ArchivedOutcome { return {...pending(),state:'acknowledged',outcome:{review_id:'1',status:'applied',acknowledged:true,retryable:false,reason:null},archivedAt:'2026-03-29T12:02:00Z',countsInUsage:reconciled,reconciledAt:reconciled ? '2026-03-29T12:02:01Z' : undefined} }
it('sums pending presentations; counts first new UUID question only once', () => {
  const result = effectiveUsage(meta,[pending(),pending('2')],[],new Date('2026-03-29T12:05:00Z'))
  expect(result.reviews).toBe(4); expect(result.newQuestions).toBe(2); expect(result.dailyRemaining).toBe(46)
})
it('keeps acknowledged reviews provisional until the terminal delta proves reconciliation', () => {
  expect(effectiveUsage(meta,[],[ack(false)],new Date('2026-03-29T12:05:00Z')).reviews).toBe(3)
  expect(effectiveUsage(meta,[],[ack(true)],new Date('2026-03-29T12:05:00Z')).reviews).toBe(2)
})
it('new local day never reuses old canonical counts', () => {
  const result = effectiveUsage(meta,[pending('2','2026-03-29T22:01:00Z')],[],new Date('2026-03-29T22:05:00Z'))
  expect(result.today).toBe('2026-03-30'); expect(result.reviews).toBe(1); expect(result.dailyRemaining).toBe(49); expect(result.provisional).toBe(true)
})
it.each(['2026-03-29T00:30:00Z','2026-03-29T01:30:00Z','2026-10-25T00:30:00Z','2026-10-25T01:30:00Z'])('uses Madrid local calendar across DST: %s', instant => {
  const current = {...meta,daily_usage:{...meta.daily_usage,local_date:instant.slice(0,10)}}
  expect(effectiveUsage(current,[pending('1',instant)],[],new Date(instant)).reviews).toBe(3)
})
it('late upload preserves answer day and ignores another server', () => {
  const p = pending(); p.serverId = 'other'
  const result = effectiveUsage(meta,[p,pending('3','2026-03-28T10:00:00Z')],[],new Date('2026-03-29T12:05:00Z'))
  expect(result.reviews).toBe(2); expect(result.newQuestions).toBe(1)
})
it('never grants negative quota and separates reviews from distinct questions', () => {
  const exhausted = {...meta,parameters:{...meta.parameters,daily_question_budget:1,new_questions_per_day:0}}
  expect(effectiveUsage(exhausted,[pending(),pending('2')],[],new Date('2026-03-29T12:05:00Z')).dailyRemaining).toBe(0)
})

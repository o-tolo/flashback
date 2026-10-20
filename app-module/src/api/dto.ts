import { z } from 'zod'

const count = z.number().int().nonnegative().safe()
const instant = z.string().datetime({ offset: true })
const day = z.string().regex(/^\d{4}-\d{2}-\d{2}$/)
const identity = z.number().int().positive().safe()
export const courseSchema = z.object({ id: identity, slug: z.string().min(1), name: z.string(), description: z.string(), review_group_id: identity, tags: z.array(z.string()), created_at: instant, updated_at: instant })
export const groupSchema = z.object({ id: identity, name: z.string(), weight: z.number().finite().positive(), enabled: z.boolean(), created_at: instant, updated_at: instant })
export const questionSchema = z.object({
  id: z.string().uuid(), course_id: identity, type: z.literal('mcq'), status: z.literal('active'),
  payload: z.object({ statement: z.string(), answer: z.string(), distractors: z.array(z.string()), explanation: z.string() }),
  state: z.object({ stability: z.number().finite().nonnegative(), difficulty: z.number().finite().min(0).max(10), due: instant.nullable(), state: z.enum(['new', 'learning', 'review', 'relearning']), reps: count, lapses: count, last_review: instant.nullable() }).refine(s => s.lapses <= s.reps)
})
export const parametersSchema = z.object({ scheduler_version: z.literal('bitacora-fsrs-5-v1'), weights: z.array(z.number().finite()).length(19), desired_retention: z.number().min(0).max(1), user_timezone: z.string().refine(v => { try { new Intl.DateTimeFormat('en', { timeZone: v }); return true } catch { return false } }), new_questions_per_day: count, daily_question_budget: count, daily_review_goal: count, distractors_shown: z.number().int().positive().max(100), selection_version: z.literal('weighted-finish-v1'), offline_rescheduling: z.literal(false) })
export const usageSchema = z.object({ local_date: day, reviews_today: count, new_answered_today: count, daily_budget_remaining: count, new_budget_remaining: count })
const base = { id: z.string().min(1), revision: count, deleted: z.boolean() }
export const recordSchema = z.discriminatedUnion('entity', [
  z.object({ ...base, entity: z.literal('course'), data: courseSchema.nullable() }),
  z.object({ ...base, entity: z.literal('review_group'), data: groupSchema.nullable() }),
  z.object({ ...base, entity: z.literal('question'), data: questionSchema.nullable() })
]).refine(r => r.deleted ? r.data === null : r.data !== null && String(r.data.id) === r.id, 'Identidad o tombstone inválido')
export const pageSchema = z.object({ protocol_version: z.literal(1), records: z.array(recordSchema).max(500), next_cursor: z.string().min(1).max(2048), has_more: z.boolean(), changes_cursor: z.string().min(1).max(2048).nullable().optional(), parameters: parametersSchema, daily_usage: usageSchema, generated_at: instant })
export const outcomeSchema = z.object({ review_id: z.string().uuid(), status: z.enum(['applied', 'duplicate', 'unknown_question', 'conflict']), acknowledged: z.boolean(), retryable: z.boolean(), reason: z.string().nullable() }).refine(v => v.acknowledged === (v.status !== 'conflict'))
export const outcomesSchema = z.object({ outcomes: z.array(outcomeSchema) })
const counts = z.object({ active: count, suspended: count, stale: count, reviewable: count, new: count, due: count, reviews_today: count, questions_reviewed_today: count, states: z.record(count), coverage: z.object({ total_chunks: count, covered_chunks: count, uncovered_chunks: count, ratio: z.number().min(0).max(1) }) })
export const overviewSchema = z.object({ calculated_at: instant, local_date: day, timezone: z.string(), global: counts, courses: z.array(counts.extend({ id: identity, slug: z.string(), group_id: identity })), groups: z.array(counts.extend({ id: identity, name: z.string(), enabled: z.boolean() })), daily_usage: usageSchema })
export const streakSchema = z.object({ streak: count, active_days_streak: count, timezone: z.string(), goal: count, today_reviews: count, goal_met_today: z.boolean(), local_date: day, calculated_at: instant })
export type Course = z.infer<typeof courseSchema>
export type Group = z.infer<typeof groupSchema>
export type Question = z.infer<typeof questionSchema>
export type Parameters = z.infer<typeof parametersSchema>
export type DailyUsage = z.infer<typeof usageSchema>
export type SyncRecord = z.infer<typeof recordSchema>
export type SyncPage = z.infer<typeof pageSchema>
export type Outcome = z.infer<typeof outcomeSchema>
export type Overview = z.infer<typeof overviewSchema>
export type Streak = z.infer<typeof streakSchema>
export interface ReviewPayload { id: string; question_id: string; correct: boolean; elapsed_ms: number; reviewed_at: string }

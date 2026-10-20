import type { ArchivedOutcome, OutboxEntry, ReplicaMeta } from './models'
import { localDate } from './planning'
export function effectiveUsage(meta: ReplicaMeta, pending: OutboxEntry[], history: ArchivedOutcome[], now: Date) {
  const today = localDate(now, meta.parameters.user_timezone)
  const sameDay = today === meta.daily_usage.local_date
  const local = [...pending, ...history.filter(e => e.outcome?.status !== 'unknown_question' && (!e.countsInUsage || !sameDay))].filter(e => e.serverId === meta.serverId && localDate(new Date(e.payload.reviewed_at), meta.parameters.user_timezone) === today)
  const reviews = (sameDay ? meta.daily_usage.reviews_today : 0) + local.length
  const newQuestions = (sameDay ? meta.daily_usage.new_answered_today : 0) + new Set(local.filter(e => e.wasNew).map(e => e.questionId)).size
  return { today, reviews, newQuestions, dailyRemaining: Math.max(0, Math.min(sameDay ? meta.daily_usage.daily_budget_remaining : Infinity, meta.parameters.daily_question_budget - reviews)), newRemaining: Math.max(0, Math.min(sameDay ? meta.daily_usage.new_budget_remaining : Infinity, meta.parameters.new_questions_per_day - newQuestions)), provisional: !sameDay || local.length > 0, localReviews: local.length }
}

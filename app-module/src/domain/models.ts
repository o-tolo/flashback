import type { DailyUsage, Outcome, Parameters, Question, ReviewPayload, SyncRecord, Overview, Streak } from '../api/dto'
import type { Connection } from '../api/client'
export type ReplicaRecord = SyncRecord & { generation: string; courseId: number; groupId: number }
export interface ReplicaMeta { id: 'replica'; serverId: string; activeGeneration: string; cursor: string; protocol_version: 1; parameters: Parameters; daily_usage: DailyUsage; generated_at: string; syncedAt: string }
export interface BootstrapState { id: 'bootstrap'; serverId: string; generation: string; phase: 'bootstrap' | 'changes'; cursor?: string; pages: number; records: number }
export interface Option { id: string; text: string }
export interface SessionItem {
  question: Question; revision: number; courseName: string; groupName: string; groupId: number;
  options: Option[]; correctOptionId: string; isNew: boolean;
  selectedOptionId?: string; reviewId?: string; correct?: boolean; elapsedMs: number; skipped?: string
}
export interface SessionCriteria { mode: 'auto' | 'manual'; courseSlugs: string[]; groupIds: number[]; limit: number }
export interface ReviewSession { id: string; serverId: string; criteria: SessionCriteria; items: SessionItem[]; current: number; state: 'active' | 'paused' | 'completed'; createdAt: string; updatedAt: string }
export interface OutboxEntry { id: string; serverId: string; sessionId: string; questionId: string; payload: ReviewPayload; wasNew: boolean; state: 'pending' | 'sending' | 'needs_attention'; attempts: number; lastAttempt?: string; error?: string; sentAt?: number }
export interface ArchivedOutcome extends Omit<OutboxEntry, 'state'> { state: 'acknowledged' | 'archived'; outcome: Outcome | null; archivedAt: string; reconciledAt?: string; countsInUsage: boolean }
export interface Lease { id: string; owner: string; expiresAt: number }
export interface Preference { id: string; value: unknown }
export interface Preferences { theme: 'system' | 'light' | 'dark'; sessionSize: number; courseSlugs: string[]; groupIds: number[]; reducedMotion: boolean }
export interface Dashboard { connection?: Connection; meta?: ReplicaMeta; bootstrap?: BootstrapState; courses: import('../api/dto').Course[]; groups: import('../api/dto').Group[]; questionCounts: Record<number, number>; pending: number; sending: number; attention: number; confirmed: number; rejected: number; sessions: ReviewSession[]; outbox: OutboxEntry[]; history: ArchivedOutcome[]; overview?: Overview; streak?: Streak; preferences: Preferences }

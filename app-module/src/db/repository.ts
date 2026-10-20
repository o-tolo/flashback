import { ApiClient, normalizeEndpoint, type Connection } from '../api/client'
import { overviewSchema, type Course, type Group } from '../api/dto'
import type { BitacoraDB } from './database'
import type { Dashboard, Preferences, ReviewSession, SessionCriteria, SessionItem } from '../domain/models'
import { makeOptions, validMCQ } from '../domain/mcq'
import { effectiveUsage } from '../domain/budgets'
import { localDate, ordinal, retrievability, selectCandidates, type Candidate } from '../domain/planning'
import { withSyncLock } from '../sync/lock'

export const defaultPreferences: Preferences = { theme: 'system', sessionSize: 20, courseSlugs: [], groupIds: [], reducedMotion: false }
export async function getConnection(db: BitacoraDB) { return (await db.preferences.get('connection'))?.value as Connection | undefined }
export async function hasActiveCatalog(db: BitacoraDB) { return !!await db.replicaMeta.get('replica') }
export async function savePreferences(db: BitacoraDB, value: Preferences) {
  const plain: Preferences = { theme: value.theme, sessionSize: value.sessionSize, reducedMotion: value.reducedMotion, courseSlugs: [...value.courseSlugs], groupIds: [...value.groupIds] }
  await db.preferences.put({ id: 'ui', value: plain })
}
export async function connect(db: BitacoraDB, endpoint: string, token: string, transport: typeof fetch = fetch): Promise<number> {
  const normalized = normalizeEndpoint(endpoint)
  if (!token.trim()) throw new Error('Introduce el token review.')
  const connection: Connection = { endpoint: normalized, token: token.trim(), serverId: normalized }
  const started = performance.now()
  await new ApiClient(connection, transport).parsed('/stats/overview', overviewSchema)
  const result = await withSyncLock(db, async lock => {
    await db.transaction('rw', [db.preferences, db.replicaMeta, db.bootstrapState, db.replicaRecords, db.reviewOutbox, db.reviewSessions, db.archivedOutcomes, db.leases], async () => {
      await lock.assert()
      const old = await getConnection(db)
      const existingServer = old?.serverId || (await db.replicaMeta.get('replica'))?.serverId || (await db.bootstrapState.get('bootstrap'))?.serverId
      if (existingServer && existingServer !== connection.serverId) {
        if (await db.reviewOutbox.count()) throw new Error('Hay respuestas pendientes o conflictos. Expórtalos y resuélvelos antes de cambiar de servidor.')
        await db.replicaRecords.clear(); await db.replicaMeta.clear(); await db.bootstrapState.clear()
        await db.reviewSessions.clear(); await db.archivedOutcomes.clear()
        await db.preferences.delete('overview'); await db.preferences.delete('streak')
      }
      await db.preferences.put({ id: 'connection', value: connection })
      await db.preferences.delete('syncPause')
    })
    return true
  })
  if (!result) throw new Error('Otra pestaña está sincronizando. Reintenta al terminar.')
  return Math.round(performance.now() - started)
}
export async function resetCatalog(db: BitacoraDB) {
  const result = await withSyncLock(db, async lock => {
    await db.transaction('rw', [db.replicaRecords, db.replicaMeta, db.bootstrapState, db.leases], async () => { await lock.assert(); await db.replicaRecords.clear(); await db.replicaMeta.clear(); await db.bootstrapState.clear() })
    return true
  })
  if (!result) throw new Error('Espera a que termine la sincronización de la otra pestaña.')
}
export async function disconnect(db: BitacoraDB) {
  const result = await withSyncLock(db, async lock => {
    await db.transaction('rw', [db.preferences, db.reviewOutbox, db.leases], async () => {
      await lock.assert()
      if (await db.reviewOutbox.count()) throw new Error('Exporta y resuelve los pendientes antes de borrar la conexión.')
      await db.preferences.delete('connection')
    })
    return true
  })
  if (!result) throw new Error('Otra pestaña está sincronizando.')
}
export async function exportPending(db: BitacoraDB): Promise<string> {
  return JSON.stringify({ format: 'bitacora-review-backup-v1', exported_at: new Date().toISOString(), reviews: (await db.reviewOutbox.toArray()).map(({ payload, state, error, wasNew, sessionId, serverId }) => ({ server: serverId, payload, state, error, was_new: wasNew, session_id: sessionId })), archived: (await db.archivedOutcomes.toArray()).filter(e => e.state === 'archived' || e.outcome?.status === 'unknown_question').map(e => ({ payload: e.payload, outcome: e.outcome, archived_at: e.archivedAt })) }, null, 2)
}
export async function archiveConflict(db: BitacoraDB, id: string) {
  await db.transaction('rw', db.reviewOutbox, db.archivedOutcomes, async () => {
    const entry = await db.reviewOutbox.get(id)
    if (!entry || entry.state !== 'needs_attention') throw new Error('Solo se pueden archivar respuestas que requieren atención.')
    await db.archivedOutcomes.put({ ...entry, state: 'archived', outcome: null, archivedAt: new Date().toISOString(), countsInUsage: false })
    await db.reviewOutbox.delete(id)
  })
}
export async function discardPending(db: BitacoraDB, confirmation: string) {
  if (confirmation !== 'BORRAR RESPUESTAS') throw new Error('Escribe BORRAR RESPUESTAS para confirmar la pérdida irreversible.')
  const result = await withSyncLock(db, async lock => { await db.transaction('rw', db.reviewOutbox, db.leases, async () => { await lock.assert(); await db.reviewOutbox.clear() }); return true })
  if (!result) throw new Error('Otra pestaña está sincronizando.')
}

interface Planned extends Candidate { item: SessionItem }
export async function planSession(db: BitacoraDB, criteria: SessionCriteria, now = new Date(), random = Math.random) {
  const meta = await db.replicaMeta.get('replica')
  if (!meta) throw new Error('Descarga primero un catálogo completo del Core.')
  if (criteria.mode === 'manual' && !criteria.courseSlugs.length && !criteria.groupIds.length) throw new Error('Selecciona al menos una asignatura o grupo.')
  const records = await db.replicaRecords.where('generation').equals(meta.activeGeneration).toArray()
  const courses = records.filter(r => r.entity === 'course' && !r.deleted).map(r => r.data as Course)
  const groups = records.filter(r => r.entity === 'review_group' && !r.deleted).map(r => r.data as Group)
  const groupMap = new Map(groups.map(g => [g.id, g]))
  const eligible = new Map(courses.filter(c => (criteria.mode === 'manual' || groupMap.get(c.review_group_id)?.enabled) && (!criteria.courseSlugs.length || criteria.courseSlugs.includes(c.slug)) && (!criteria.groupIds.length || criteria.groupIds.includes(c.review_group_id))).map(c => [c.id, c]))
  const pending = await db.reviewOutbox.where('serverId').equals(meta.serverId).toArray()
  const history = await db.archivedOutcomes.where('serverId').equals(meta.serverId).toArray()
  const blocked = new Set([...pending, ...history.filter(e => !e.reconciledAt)].map(e => e.questionId))
  const sessions = await db.reviewSessions.where('serverId').equals(meta.serverId).filter(s => s.state !== 'completed').toArray()
  for (const session of sessions) for (const item of session.items) if (!item.skipped) blocked.add(item.question.id)
  const candidates: Planned[] = []
  let invalid = 0
  for (const record of records) {
    if (record.entity !== 'question' || record.deleted || !record.data || blocked.has(record.id)) continue
    const q = record.data
    const course = eligible.get(q.course_id)
    if (!course) continue
    if (!validMCQ(q, meta.parameters.distractors_shown)) { invalid++; continue }
    const s = q.state
    if (s.due && Date.parse(s.due) > now.getTime()) continue
    const isNew = s.state === 'new' && s.reps === 0 && s.last_review === null
    if (!isNew && (!s.due || Date.parse(s.due) > now.getTime())) continue
    const elapsed = s.last_review ? Math.max(0, (now.getTime() - Date.parse(s.last_review)) / 86400000) : 0
    candidates.push({ id: q.id, course_id: q.course_id, group_id: course.review_group_id, due: s.due, is_new: isNew, retrievability: isNew ? null : retrievability(s.stability, elapsed), item: { question: q, revision: record.revision, courseName: course.name, groupName: groupMap.get(course.review_group_id)?.name || '', groupId: course.review_group_id, options: [], correctOptionId: '', isNew, elapsedMs: 0 } })
  }
  const usage = effectiveUsage(meta, pending, history, now)
  const limit = Math.min(500, Math.max(1, Math.floor(criteria.limit)), usage.dailyRemaining)
  const chosen = selectCandidates(candidates, groups, limit, usage.newRemaining, ordinal(localDate(now, meta.parameters.user_timezone)) + usage.reviews)
  const items = chosen.map(c => ({ ...c.item, ...makeOptions(c.item.question, meta.parameters.distractors_shown, random) }))
  return { items, usage, invalid, due: chosen.filter(c => !c.is_new).length, fresh: chosen.filter(c => c.is_new).length, meta }
}
export async function createSession(db: BitacoraDB, criteria: SessionCriteria): Promise<ReviewSession> {
  return db.transaction('rw', [db.replicaMeta, db.replicaRecords, db.reviewOutbox, db.archivedOutcomes, db.reviewSessions], async () => {
    const existing = await db.reviewSessions.filter(s => s.state !== 'completed').first()
    if (existing) return existing
    const plan = await planSession(db, criteria)
    if (!plan.items.length) throw new Error('No hay preguntas disponibles según el último estado. Sincroniza para actualizar el catálogo.')
    const now = new Date().toISOString()
    const session: ReviewSession = { id: crypto.randomUUID(), serverId: plan.meta.serverId, criteria: { ...criteria, courseSlugs: [...criteria.courseSlugs], groupIds: [...criteria.groupIds] }, items: plan.items, current: 0, state: 'active', createdAt: now, updatedAt: now }
    await db.reviewSessions.add(session)
    return session
  })
}

let catalogCache: Pick<Dashboard, 'courses' | 'groups' | 'questionCounts'> | undefined
let catalogKey = ''
export async function dashboard(db: BitacoraDB): Promise<Dashboard> {
  const meta = await db.replicaMeta.get('replica')
  const key = `${db.name}:${meta?.activeGeneration}:${meta?.cursor}`
  if (key !== catalogKey || !catalogCache) {
    const records = meta ? await db.replicaRecords.where('generation').equals(meta.activeGeneration).toArray() : []
    const questionCounts: Record<number, number> = {}
    for (const r of records) if (r.entity === 'question' && !r.deleted && r.data) questionCounts[r.data.course_id] = (questionCounts[r.data.course_id] || 0) + 1
    catalogCache = { courses: records.flatMap(r => r.entity === 'course' && !r.deleted && r.data ? [r.data] : []), groups: records.flatMap(r => r.entity === 'review_group' && !r.deleted && r.data ? [r.data] : []), questionCounts }
    catalogKey = key
  }
  const outbox = await db.reviewOutbox.toArray(), history = await db.archivedOutcomes.toArray()
  return { ...catalogCache, meta, connection: await getConnection(db), bootstrap: await db.bootstrapState.get('bootstrap'), outbox, history, pending: outbox.filter(e => e.state === 'pending').length, sending: outbox.filter(e => e.state === 'sending').length, attention: outbox.filter(e => e.state === 'needs_attention').length, confirmed: history.filter(e => ['applied','duplicate'].includes(e.outcome?.status || '')).length, rejected: history.filter(e => e.outcome?.status === 'unknown_question').length, sessions: await db.reviewSessions.orderBy('updatedAt').reverse().limit(50).toArray(), preferences: { ...defaultPreferences, ...((await db.preferences.get('ui'))?.value as Partial<Preferences> || {}) }, overview: (await db.preferences.get('overview'))?.value as Dashboard['overview'], streak: (await db.preferences.get('streak'))?.value as Dashboard['streak'] }
}

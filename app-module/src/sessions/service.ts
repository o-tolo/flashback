import type { BitacoraDB } from '../db/database'
import type { ReviewSession } from '../domain/models'
import { liveQuery } from 'dexie'

export function observeSession(db: BitacoraDB, id: string, observer: { next: (session: ReviewSession | undefined) => void; error: (error: unknown) => void }) {
  return liveQuery(async () => { await db.replicaMeta.get('replica'); return db.reviewSessions.get(id) }).subscribe(observer)
}

export async function answer(db: BitacoraDB, sessionId: string, index: number, selectedOptionId: string, elapsedMs: number, now = new Date()) {
  return db.transaction('rw', [db.reviewSessions, db.reviewOutbox, db.replicaRecords, db.replicaMeta], async () => {
    const session = await db.reviewSessions.get(sessionId)
    if (!session || session.state === 'completed' || session.current !== index) throw new Error('La sesión avanzó en otra pestaña. Se ha actualizado el progreso.')
    const item = session.items[index]
    if (!item || item.skipped) throw new Error('Esta pregunta fue omitida o retirada. Pasa a la siguiente.')
    if (item.reviewId) return session
    if (!item.options.some(o => o.id === selectedOptionId)) throw new Error('Selecciona una respuesta válida.')
    const meta = await db.replicaMeta.get('replica')
    const current = meta && await db.replicaRecords.get([meta.activeGeneration, 'question', item.question.id])
    if (meta && (!current || current.deleted)) throw new Error('El Core retiró esta pregunta. Pasa a la siguiente.')
    if (!Number.isFinite(elapsedMs)) throw new Error('No se pudo medir el tiempo. Reabre la sesión.')
    const id = crypto.randomUUID()
    const duration = Math.min(86400000, Math.max(0, Math.round(elapsedMs)))
    const correct = selectedOptionId === item.correctOptionId
    await db.reviewOutbox.add({ id, serverId: session.serverId, sessionId, questionId: item.question.id, payload: { id, question_id: item.question.id, correct, elapsed_ms: duration, reviewed_at: now.toISOString() }, wasNew: item.isNew, state: 'pending', attempts: 0 })
    item.selectedOptionId = selectedOptionId; item.reviewId = id; item.correct = correct; item.elapsedMs = duration
    session.updatedAt = now.toISOString()
    await db.reviewSessions.put(session)
    return session
  })
}
export async function updateTimer(db: BitacoraDB, id: string, index: number, elapsedMs: number) {
  await db.transaction('rw', db.reviewSessions, async () => {
    const session = await db.reviewSessions.get(id)
    if (session && session.items[index] && session.current === index && !session.items[index].reviewId && !session.items[index].skipped) {
      session.items[index].elapsedMs = Math.max(session.items[index].elapsedMs, Math.min(86400000, Math.round(elapsedMs)))
      await db.reviewSessions.put(session)
    }
  })
}
export async function advance(db: BitacoraDB, id: string, expectedIndex: number) {
  return db.transaction('rw', db.reviewSessions, async () => {
    const session = await db.reviewSessions.get(id)
    if (!session) throw new Error('Sesión no encontrada.')
    if (session.current !== expectedIndex) return session
    if (!session.items[expectedIndex].reviewId && !session.items[expectedIndex].skipped) throw new Error('Confirma la respuesta antes de continuar.')
    session.current++
    if (session.current >= session.items.length) session.state = 'completed'
    session.updatedAt = new Date().toISOString()
    await db.reviewSessions.put(session)
    return session
  })
}
export async function skipWithdrawn(db: BitacoraDB, id: string): Promise<ReviewSession | undefined> {
  return db.transaction('rw', [db.reviewSessions, db.replicaMeta, db.replicaRecords], async () => {
    const session = await db.reviewSessions.get(id)
    const meta = await db.replicaMeta.get('replica')
    if (!session || !meta) return session
    let changed = false
    for (const item of session.items) {
      if (item.reviewId || item.skipped) continue
      const record = await db.replicaRecords.get([meta.activeGeneration, 'question', item.question.id])
      if (!record || record.deleted) { item.skipped = 'Pregunta retirada o suspendida por el Core.'; changed = true }
    }
    if (changed) await db.reviewSessions.put(session)
    return session
  })
}
export async function pauseSession(db: BitacoraDB, id: string) { await db.reviewSessions.update(id, { state: 'paused', updatedAt: new Date().toISOString() }) }

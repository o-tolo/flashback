import type { BitacoraDB } from './database'
import type { SyncPage, SyncRecord } from '../api/dto'
import type { BootstrapState, ReplicaMeta, ReplicaRecord } from '../domain/models'
import type { LockContext } from '../sync/lock'
export function materialize(record: SyncRecord, generation: string): ReplicaRecord {
  return { ...record, generation, courseId: record.entity === 'question' && record.data ? record.data.course_id : 0, groupId: record.entity === 'course' && record.data ? record.data.review_group_id : 0 }
}
export async function applyRecords(db: BitacoraDB, generation: string, records: SyncRecord[]) {
  for (const record of records) {
    const old = await db.replicaRecords.get([generation, record.entity, record.id])
    if (!old || record.revision > old.revision) await db.replicaRecords.put(materialize(record, generation))
  }
}
export async function beginBootstrap(db: BitacoraDB, serverId: string, lock: LockContext) {
  await db.transaction('rw', db.bootstrapState, db.leases, async () => {
    await lock.assert()
    await db.bootstrapState.put({ id: 'bootstrap', serverId, generation: crypto.randomUUID(), phase: 'bootstrap', pages: 0, records: 0 })
  })
}
export async function applyBootstrapPage(db: BitacoraDB, state: BootstrapState, page: SyncPage, lock: LockContext, acknowledgedIds: string[]) {
  await db.transaction('rw', [db.replicaRecords, db.bootstrapState, db.replicaMeta, db.archivedOutcomes, db.leases], async () => {
    await lock.assert()
    const current = await db.bootstrapState.get('bootstrap')
    if (!current || current.generation !== state.generation || current.cursor !== state.cursor) throw new Error('La descarga cambió en otra pestaña.')
    await applyRecords(db, state.generation, page.records)
    const next: BootstrapState = { ...state, pages: state.pages + 1, records: state.records + page.records.length, cursor: page.next_cursor }
    if (state.phase === 'bootstrap' && !page.has_more) {
      if (!page.changes_cursor) throw new Error('El Core no entregó changes_cursor; descarga sin activar.')
      next.phase = 'changes'; next.cursor = page.changes_cursor
    }
    if (state.phase === 'changes' && !page.has_more) {
      await db.replicaMeta.put(metaFromPage(state.serverId, state.generation, page))
      await reconcileAcknowledged(db, acknowledgedIds, page.generated_at)
      await db.bootstrapState.delete('bootstrap')
    } else await db.bootstrapState.put(next)
  })
}
export async function applyDeltaPage(db: BitacoraDB, meta: ReplicaMeta, page: SyncPage, lock: LockContext, acknowledgedIds: string[]) {
  await db.transaction('rw', [db.replicaRecords, db.replicaMeta, db.archivedOutcomes, db.leases], async () => {
    await lock.assert()
    const current = await db.replicaMeta.get('replica')
    if (!current || current.activeGeneration !== meta.activeGeneration || current.cursor !== meta.cursor) throw new Error('El cursor cambió en otra pestaña.')
    await applyRecords(db, meta.activeGeneration, page.records)
    await db.replicaMeta.put({ ...metaFromPage(meta.serverId, meta.activeGeneration, page), syncedAt: page.has_more ? meta.syncedAt : new Date().toISOString() })
    if (!page.has_more) await reconcileAcknowledged(db, acknowledgedIds, page.generated_at)
  })
}
function metaFromPage(serverId: string, generation: string, page: SyncPage): ReplicaMeta {
  return { id: 'replica', serverId, activeGeneration: generation, cursor: page.next_cursor, protocol_version: page.protocol_version, parameters: page.parameters, daily_usage: page.daily_usage, generated_at: page.generated_at, syncedAt: new Date().toISOString() }
}
async function reconcileAcknowledged(db: BitacoraDB, ids: string[], instant: string) {
  for (const id of ids) {
    const entry = await db.archivedOutcomes.get(id)
    if (entry && (entry.outcome?.acknowledged || entry.state === 'archived')) await db.archivedOutcomes.update(id, { countsInUsage: !!entry.outcome?.acknowledged && entry.outcome.status !== 'unknown_question', reconciledAt: instant })
  }
}
export async function cleanGenerations(db: BitacoraDB, lock: LockContext) {
  await db.transaction('rw', [db.replicaMeta, db.bootstrapState, db.replicaRecords, db.leases], async () => {
    await lock.assert()
    const meta = await db.replicaMeta.get('replica')
    const staging = await db.bootstrapState.get('bootstrap')
    const generations = await db.replicaRecords.orderBy('generation').uniqueKeys()
    for (const generation of generations) if (generation !== meta?.activeGeneration && generation !== staging?.generation) await db.replicaRecords.where('generation').equals(generation).delete()
  })
}

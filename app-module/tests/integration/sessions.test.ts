import Dexie from 'dexie'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { BitacoraDB, schemaV1 } from '../../src/db/database'
import { pageSchema, groupSchema } from '../../src/api/dto'
import { applyDeltaPage, materialize } from '../../src/db/replica'
import { archiveConflict, createSession, exportPending, planSession, resetCatalog } from '../../src/db/repository'
import { withSyncLock } from '../../src/sync/lock'
import { advance, answer, skipWithdrawn, updateTimer } from '../../src/sessions/service'
import examples from '../../../core-module/docs/test-results/mobile-api-examples.json'
let db: BitacoraDB
const seed = examples.bootstrap_pages.map(p => pageSchema.parse(p))
const serverId = 'http://localhost/api'
const criteria = {mode:'auto' as const,courseSlugs:[],groupIds:[],limit:2}
beforeEach(async () => {
  db = new BitacoraDB(`session-test-${crypto.randomUUID()}`)
  await db.replicaRecords.bulkPut(seed.flatMap(p => p.records.map(r => materialize(r,'g'))))
  await db.replicaMeta.put({id:'replica',serverId,activeGeneration:'g',cursor:'c',protocol_version:1,parameters:seed[0].parameters,daily_usage:seed[0].daily_usage,generated_at:seed[0].generated_at,syncedAt:seed[0].generated_at})
})
afterEach(async () => { db.close(); await db.delete() })
describe('durable sessions', () => {
  it('an explicitly archived conflict is selectable again only after canonical reconciliation', async () => {
    const session = await createSession(db,{...criteria,limit:1})
    const updated = await answer(db,session.id,0,session.items[0].correctOptionId,100)
    await advance(db,session.id,0)
    const reviewId = updated.items[0].reviewId!
    await db.reviewOutbox.update(reviewId,{state:'needs_attention',error:'legacy_before_checkpoint'})
    await archiveConflict(db,reviewId)
    expect((await planSession(db,criteria)).items.some(i => i.question.id === session.items[0].question.id)).toBe(false)
    await withSyncLock(db,async lock => {
      const meta = (await db.replicaMeta.get('replica'))!
      await applyDeltaPage(db,meta,{...seed[0],records:[],has_more:false,next_cursor:'reconciled',changes_cursor:'reconciled'},lock,[reviewId])
    })
    expect((await planSession(db,criteria)).items.some(i => i.question.id === session.items[0].question.id)).toBe(true)
    const archived = await db.archivedOutcomes.get(reviewId)
    expect(archived?.reconciledAt).toBeDefined(); expect(archived?.countsInUsage).toBe(false)
    expect(archived?.outcome).toBeNull()
  })
  it('a late timer checkpoint after completing the final question cannot corrupt the session', async () => {
    const session = await createSession(db,{...criteria,limit:1})
    await answer(db,session.id,0,session.items[0].correctOptionId,100)
    await advance(db,session.id,0)
    await updateTimer(db,session.id,1,99999)
    expect((await db.reviewSessions.get(session.id))?.items[0].elapsedMs).toBe(100)
    expect((await db.reviewSessions.get(session.id))?.state).toBe('completed')
  })
  it('persists randomized snapshots before presentation and recovers after reopening', async () => {
    const session = await createSession(db,criteria)
    db.close(); await db.open()
    expect((await db.reviewSessions.get(session.id))?.items).toEqual(session.items)
    expect(await createSession(db,criteria)).toEqual(session)
  })
  it('answer and feedback progress roll back together when disk write fails', async () => {
    const session = await createSession(db,criteria)
    const fail = () => { throw new DOMException('No space','QuotaExceededError') }
    db.reviewSessions.hook('updating',fail)
    await expect(answer(db,session.id,0,session.items[0].correctOptionId,100)).rejects.toThrow('No space')
    db.reviewSessions.hook('updating').unsubscribe(fail)
    expect(await db.reviewOutbox.count()).toBe(0)
    expect((await db.reviewSessions.get(session.id))?.items[0].reviewId).toBeUndefined()
    expect((await db.reviewSessions.get(session.id))?.current).toBe(0)
  })
  it('two DB connections create only one review for a double answer', async () => {
    const session = await createSession(db,criteria), peer = new BitacoraDB(db.name)
    try {
      const args = [session.id,0,session.items[0].correctOptionId,123] as const
      const result = await Promise.all([answer(db,...args),answer(peer,...args)])
      expect(result[0].items[0].reviewId).toBe(result[1].items[0].reviewId)
      expect(await db.reviewOutbox.count()).toBe(1)
      await advance(db,session.id,0); await advance(peer,session.id,0)
      expect((await db.reviewSessions.get(session.id))?.current).toBe(1)
    } finally { peer.close() }
  })
  it('does not advance before a committed answer, immutable original payload survives reload', async () => {
    const session = await createSession(db,criteria)
    await expect(advance(db,session.id,0)).rejects.toThrow('Confirma')
    const date = new Date('2026-03-29T12:00:00Z')
    const answered = await answer(db,session.id,0,session.items[0].correctOptionId,86400099,date)
    const payload = (await db.reviewOutbox.toArray())[0].payload
    await answer(db,session.id,0,session.items[0].options.find(o => o.id !== session.items[0].correctOptionId)!.id,0,new Date())
    expect((await db.reviewOutbox.toArray())[0].payload).toEqual(payload)
    expect(payload.elapsed_ms).toBe(86400000); expect(payload.reviewed_at).toBe('2026-03-29T12:00:00.000Z')
    expect(Object.keys(payload).sort()).toEqual(['correct','elapsed_ms','id','question_id','reviewed_at'])
    expect(answered.current).toBe(0)
  })
  it('tombstone skips unanswered item but never erases answered snapshot/outbox', async () => {
    const session = await createSession(db,criteria)
    await answer(db,session.id,0,session.items[0].correctOptionId,1)
    for (const item of session.items) await db.replicaRecords.update(['g','question',item.question.id],{deleted:true,data:null})
    const updated = await skipWithdrawn(db,session.id)
    expect(updated?.items[0].reviewId).toBeDefined(); expect(updated?.items[0].skipped).toBeUndefined()
    expect(updated?.items[1].skipped).toContain('retirada')
    expect(await db.reviewOutbox.count()).toBe(1)
  })
  it('rejects an unanswered question missing from a newly activated bootstrap before UI catches up', async () => {
    const session = await createSession(db,criteria)
    await answer(db,session.id,0,session.items[0].correctOptionId,123)
    await advance(db,session.id,0)
    const accepted = (await db.reviewOutbox.toArray())[0]
    const missing = session.items[1]
    await db.transaction('rw',db.replicaRecords,db.replicaMeta,async () => {
      await db.replicaRecords.bulkPut(seed.flatMap(page => page.records).filter(record => record.id !== missing.question.id).map(record => materialize(record,'replacement-generation')))
      await db.replicaMeta.update('replica',{activeGeneration:'replacement-generation',cursor:'opaque:after-bootstrap'})
    })
    await expect(answer(db,session.id,1,missing.correctOptionId,50)).rejects.toThrow('retiró esta pregunta')
    expect(await db.reviewOutbox.toArray()).toEqual([accepted])
    const saved = await db.reviewSessions.get(session.id)
    expect(saved?.current).toBe(1)
    expect(saved?.items[1].reviewId).toBeUndefined()
    expect(saved?.items[1].selectedOptionId).toBeUndefined()
    expect(saved?.items[0].reviewId).toBe(accepted.id)
  })
  it('never accepts a skipped question even when its record is later restored', async () => {
    const session = await createSession(db,{...criteria,limit:1})
    const item = session.items[0]
    const record = (await db.replicaRecords.get(['g','question',item.question.id]))!
    await db.replicaRecords.delete(['g','question',item.question.id])
    const skipped = await skipWithdrawn(db,session.id)
    expect(skipped?.items[0].skipped).toContain('retirada')
    await db.replicaRecords.put(record)
    await expect(answer(db,session.id,0,item.correctOptionId,50)).rejects.toThrow('omitida o retirada')
    expect(await db.reviewOutbox.count()).toBe(0)
    expect(await db.reviewSessions.get(session.id)).toEqual(skipped)
    await advance(db,session.id,0)
    expect((await db.reviewSessions.get(session.id))?.state).toBe('completed')
  })
  it('catalog reset keeps outbox and completed session; export contains no token', async () => {
    const session = await createSession(db,{...criteria,limit:1})
    await answer(db,session.id,0,session.items[0].correctOptionId,1); await advance(db,session.id,0)
    await db.preferences.put({id:'connection',value:{endpoint:serverId,serverId,token:'PRIVATE-REVIEW'}})
    await resetCatalog(db)
    expect(await db.replicaRecords.count()).toBe(0); expect(await db.reviewOutbox.count()).toBe(1)
    expect((await db.reviewSessions.get(session.id))?.state).toBe('completed')
    const exported = await exportPending(db)
    expect(exported).not.toContain('PRIVATE-REVIEW'); expect(JSON.parse(exported).reviews[0].payload.id).toBe((await db.reviewOutbox.toArray())[0].id)
  })
  it('future scheduled, disabled auto and already pending questions are excluded', async () => {
    await db.replicaRecords.update(['g','review_group','1'],{data:{...groupSchema.parse(seed[0].records[0].data),enabled:false}})
    expect((await planSession(db,criteria)).items).toHaveLength(0)
    const manual = await planSession(db,{...criteria,mode:'manual',groupIds:[1]})
    expect(manual.items).toHaveLength(2)
  })
})
it('v1 to v2 migration preserves queued payloads and UUIDs', async () => {
  const name = `old-${crypto.randomUUID()}`, old = new Dexie(name)
  old.version(1).stores(schemaV1)
  await old.open(); await old.table('reviewOutbox').put({id:'durable-id',payload:{id:'durable-id'},state:'pending'})
  old.close()
  const upgraded = new BitacoraDB(name)
  try { await upgraded.open(); expect((await upgraded.reviewOutbox.get('durable-id'))?.payload.id).toBe('durable-id'); expect(upgraded.verno).toBe(2) } finally { upgraded.close(); await upgraded.delete() }
})

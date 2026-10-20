import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import examples from '../../../core-module/docs/test-results/mobile-api-examples.json'
import { pageSchema, questionSchema, type SyncPage, type SyncRecord } from '../../src/api/dto'
import type { Connection } from '../../src/api/client'
import { BitacoraDB } from '../../src/db/database'
import { applyBootstrapPage, applyDeltaPage, beginBootstrap, cleanGenerations, materialize } from '../../src/db/replica'
import { connect, disconnect, getConnection } from '../../src/db/repository'
import type { OutboxEntry, ReplicaMeta, ReviewSession } from '../../src/domain/models'
import { SyncCoordinator, type SyncStatus } from '../../src/sync/coordinator'
import { withSyncLock } from '../../src/sync/lock'

const connection: Connection = { endpoint: 'https://bitacora.test/api', token: 'test-review-token', serverId: 'test-core' }
const initialRecords = examples.bootstrap_pages.flatMap((page) => pageSchema.parse(page).records)
const firstQuestion = initialRecords.find((record) => record.entity === 'question')!
const updatedQuestion = pageSchema.parse(examples.review_changes[0]).records[0]!

function page(overrides: Partial<SyncPage> = {}): SyncPage {
  return pageSchema.parse({ ...examples.bootstrap_pages[0], records: [], next_cursor: 'opaque:next', has_more: false, changes_cursor: 'opaque:watermark', ...overrides })
}

function pending(): OutboxEntry {
  const payload = { ...examples.review_request.reviews[0]! }
  return { id: payload.id, payload, questionId: payload.question_id, serverId: connection.serverId, sessionId: 'saved-session', wasNew: true, state: 'pending', attempts: 0 }
}

function completedSession(): ReviewSession {
  const question = questionSchema.parse(firstQuestion.data)
  return {
    id: 'saved-session', serverId: connection.serverId, criteria: { mode: 'auto', courseSlugs: [], groupIds: [], limit: 1 }, current: 1, state: 'completed',
    createdAt: '2026-03-30T09:00:00Z', updatedAt: '2026-03-30T09:50:00Z',
    items: [{ question, revision: firstQuestion.revision, courseName: 'Grafos', groupName: 'General', groupId: 1, options: [{ id: 'right', text: question.payload.answer }], correctOptionId: 'right', isNew: true, selectedOptionId: 'right', reviewId: pending().id, correct: true, elapsedMs: 6000 }],
  }
}

interface Step { path: string; cursor?: string | null; body?: unknown; status?: number; before?: () => Promise<void>; disconnect?: boolean }
function scripted(steps: Step[]) {
  const remaining = [...steps]
  const transport = vi.fn<typeof fetch>(async (input, init) => {
    const request = new URL(String(input))
    const step = remaining.shift()
    expect(step, `Unexpected request ${request.pathname}`).toBeDefined()
    expect(request.pathname).toBe(`/api${step!.path}`)
    if ('cursor' in step!) expect(request.searchParams.get('cursor')).toBe(step!.cursor)
    expect(new Headers(init?.headers).get('X-Device-Token')).toBe(connection.token)
    expect(init?.cache).toBe('no-store')
    await step!.before?.()
    if (step!.disconnect) throw new TypeError('Network connection lost')
    return new Response(JSON.stringify(step!.body), { status: step!.status ?? 200, headers: { 'Content-Type': 'application/json' } })
  })
  return { transport, remaining }
}
function stats(): Step[] {
  return [{ path: '/stats/overview', body: examples.overview }, { path: '/stats/streak', body: examples.streak }]
}

describe('durable replica and HTTP synchronization', () => {
  let db: BitacoraDB
  const coordinators: SyncCoordinator[] = []
  beforeEach(() => { db = new BitacoraDB(`replica-test-${crypto.randomUUID()}`) })
  afterEach(async () => {
    for (const coordinator of coordinators.splice(0)) coordinator.dispose()
    vi.restoreAllMocks()
    await db.delete()
  })
  function coordinator(transport: typeof fetch) {
    const statuses: SyncStatus[] = []
    const instance = new SyncCoordinator(db, async () => connection, (status) => statuses.push(status), transport)
    coordinators.push(instance)
    return { instance, statuses }
  }
  async function seedActive() {
    const base = page()
    const meta: ReplicaMeta = { id: 'replica', serverId: connection.serverId, activeGeneration: 'active-generation', cursor: 'opaque:active', protocol_version: 1, parameters: base.parameters, daily_usage: base.daily_usage, generated_at: base.generated_at, syncedAt: base.generated_at }
    await db.replicaMeta.put(meta)
    await db.replicaRecords.bulkPut(initialRecords.map((record) => materialize(record, meta.activeGeneration)))
    return meta
  }

  it('downloads empty pages and late references, then reconciles watermark changes before activation', async () => {
    const oldMeta = await seedActive()
    const saved = completedSession()
    await db.reviewSessions.put(saved)
    await withSyncLock(db, async (lock) => beginBootstrap(db, connection.serverId, lock))
    const stage = (await db.bootstrapState.get('bootstrap'))!
    const assertOldActive = async () => {
      expect((await db.replicaMeta.get('replica'))?.activeGeneration).toBe(oldMeta.activeGeneration)
      expect(await db.reviewSessions.get(saved.id)).toEqual(saved)
    }
    const lateReferences = initialRecords.filter((record) => record.entity !== 'question')
    const { transport, remaining } = scripted([
      { path: '/sync/bootstrap', cursor: null, body: page({ records: [firstQuestion], has_more: true, next_cursor: 'opaque:b1', changes_cursor: null }), before: assertOldActive },
      { path: '/sync/bootstrap', cursor: 'opaque:b1', body: page({ records: [], has_more: true, next_cursor: 'opaque:b2', changes_cursor: null }), before: async () => {
        await assertOldActive()
        expect(await db.replicaRecords.get([stage.generation, 'question', firstQuestion.id])).toBeDefined()
        expect(await db.replicaRecords.get([stage.generation, 'course', '1'])).toBeUndefined()
      } },
      { path: '/sync/bootstrap', cursor: 'opaque:b2', body: page({ records: lateReferences, next_cursor: 'opaque:bootstrap-end', changes_cursor: 'opaque:watermark' }), before: assertOldActive },
      { path: '/sync/changes', cursor: 'opaque:watermark', body: page({ records: [updatedQuestion], has_more: true, next_cursor: 'opaque:d1' }), before: assertOldActive },
      { path: '/sync/changes', cursor: 'opaque:d1', body: page({ next_cursor: 'opaque:d2' }), before: assertOldActive },
      ...stats(),
    ])
    const { instance, statuses } = coordinator(transport)
    await instance.sync(true)
    expect(remaining).toEqual([])
    expect(statuses.at(-1)?.phase).toBe('complete')
    expect((await db.replicaMeta.get('replica'))).toMatchObject({ activeGeneration: stage.generation, cursor: 'opaque:d2' })
    expect(await db.bootstrapState.get('bootstrap')).toBeUndefined()
    expect(await db.replicaRecords.get([stage.generation, 'question', firstQuestion.id])).toMatchObject(updatedQuestion)
    expect(await db.replicaRecords.where('generation').equals(oldMeta.activeGeneration).count()).toBe(0)
    expect(await db.reviewSessions.get(saved.id)).toEqual(saved)
  })

  it('reopens IndexedDB and resumes the persisted bootstrap cursor without restarting', async () => {
    await withSyncLock(db, async (lock) => {
      await beginBootstrap(db, connection.serverId, lock)
      await applyBootstrapPage(db, (await db.bootstrapState.get('bootstrap'))!, page({ records: [firstQuestion], has_more: true, next_cursor: 'opaque:resume', changes_cursor: null }), lock, [])
    })
    const generation = (await db.bootstrapState.get('bootstrap'))!.generation
    const name = db.name
    db.close()
    db = new BitacoraDB(name)
    const { transport, remaining } = scripted([
      { path: '/sync/bootstrap', cursor: 'opaque:resume', body: page({ records: initialRecords.filter((record) => record.id !== firstQuestion.id), changes_cursor: 'opaque:after-snapshot' }) },
      { path: '/sync/changes', cursor: 'opaque:after-snapshot', body: page({ next_cursor: 'opaque:caught-up' }) },
      ...stats(),
    ])
    const { instance, statuses } = coordinator(transport)
    await instance.sync(true)
    expect(remaining).toHaveLength(0)
    expect(statuses.at(-1)?.phase).toBe('complete')
    expect((await db.replicaMeta.get('replica'))?.activeGeneration).toBe(generation)
    expect(await db.replicaRecords.where('generation').equals(generation).count()).toBe(initialRecords.length)
  })

  it('keeps an interrupted reconciliation staged and the previous catalog usable', async () => {
    const oldMeta = await seedActive()
    await withSyncLock(db, async (lock) => beginBootstrap(db, connection.serverId, lock))
    const failed = scripted([
      { path: '/sync/bootstrap', body: page({ records: initialRecords, changes_cursor: 'opaque:watermark' }) },
      { path: '/sync/changes', cursor: 'opaque:watermark', disconnect: true },
    ])
    const first = coordinator(failed.transport)
    await first.instance.sync(true)
    first.instance.dispose()
    expect(first.statuses.at(-1)?.phase).toBe('error')
    expect(await db.bootstrapState.get('bootstrap')).toMatchObject({ phase: 'changes', cursor: 'opaque:watermark' })
    expect(await db.replicaMeta.get('replica')).toEqual(oldMeta)
    const generation = (await db.bootstrapState.get('bootstrap'))!.generation
    const name = db.name
    db.close()
    db = new BitacoraDB(name)
    const resumed = scripted([{ path: '/sync/changes', cursor: 'opaque:watermark', body: page({ records: [updatedQuestion], next_cursor: 'opaque:after-reconnect' }) }, ...stats()])
    const second = coordinator(resumed.transport)
    await second.instance.sync(true)
    expect(second.statuses.at(-1)?.phase).toBe('complete')
    expect((await db.replicaMeta.get('replica'))?.activeGeneration).toBe(generation)
    expect(await db.replicaRecords.get([generation, 'question', firstQuestion.id])).toMatchObject(updatedQuestion)
  })

  it('rolls back bootstrap records and cursor together when storing progress exceeds quota', async () => {
    const active = await seedActive()
    const fail = () => { throw new DOMException('Simulated storage quota exhaustion', 'QuotaExceededError') }
    await withSyncLock(db, async (lock) => {
      await beginBootstrap(db, connection.serverId, lock)
      const stage = (await db.bootstrapState.get('bootstrap'))!
      db.bootstrapState.hook('updating', fail)
      try {
        await expect(applyBootstrapPage(db, stage, page({ records: [firstQuestion], has_more: true, next_cursor: 'opaque:must-not-commit' }), lock, [])).rejects.toMatchObject({ name: 'QuotaExceededError' })
      } finally { db.bootstrapState.hook('updating').unsubscribe(fail) }
      expect(await db.bootstrapState.get('bootstrap')).toEqual(stage)
      expect(await db.replicaRecords.where('generation').equals(stage.generation).count()).toBe(0)
      expect(await db.replicaMeta.get('replica')).toEqual(active)
      await applyBootstrapPage(db, stage, page({ records: [firstQuestion], has_more: true, next_cursor: 'opaque:retry' }), lock, [])
      expect(await db.bootstrapState.get('bootstrap')).toMatchObject({ cursor: 'opaque:retry', pages: 1, records: 1 })
    })
  })

  it('rolls back a delta record if persisting its cursor fails', async () => {
    const meta = await seedActive()
    const fail = () => { throw new Error('Simulated close before cursor commit') }
    await withSyncLock(db, async (lock) => {
      db.replicaMeta.hook('updating', fail)
      try {
        await expect(applyDeltaPage(db, meta, page({ records: [updatedQuestion], next_cursor: 'opaque:uncommitted' }), lock, [])).rejects.toThrow('before cursor commit')
      } finally { db.replicaMeta.hook('updating').unsubscribe(fail) }
      expect(await db.replicaMeta.get('replica')).toEqual(meta)
      expect(await db.replicaRecords.get([meta.activeGeneration, 'question', firstQuestion.id])).toMatchObject(firstQuestion)
    })
  })

  it('ignores equal and older revisions, applies tombstones and restores the same UUID', async () => {
    let meta = await seedActive()
    const entry = pending()
    const session = completedSession()
    await db.reviewOutbox.put(entry)
    await db.reviewSessions.put(session)
    await withSyncLock(db, async (lock) => {
      const apply = async (records: SyncRecord[], cursor: string) => {
        await applyDeltaPage(db, meta, page({ records, next_cursor: cursor }), lock, [])
        meta = (await db.replicaMeta.get('replica'))!
      }
      await apply([updatedQuestion], 'opaque:v8')
      const changed = structuredClone(updatedQuestion)
      if (changed.entity !== 'question' || !changed.data) throw new Error('Question fixture missing')
      changed.data.payload.statement = 'Must never replace the current revision'
      await apply([changed, { ...changed, revision: updatedQuestion.revision - 1 }], 'opaque:repeated')
      expect(await db.replicaRecords.get([meta.activeGeneration, 'question', firstQuestion.id])).toMatchObject(updatedQuestion)
      const tombstone: SyncRecord = { entity: 'question', id: firstQuestion.id, revision: updatedQuestion.revision + 1, deleted: true, data: null }
      await apply([tombstone], 'opaque:deleted')
      expect(await db.replicaRecords.get([meta.activeGeneration, 'question', firstQuestion.id])).toMatchObject({ deleted: true, data: null })
      await apply([{ ...updatedQuestion, revision: tombstone.revision + 1 }], 'opaque:restored')
      expect(await db.replicaRecords.get([meta.activeGeneration, 'question', firstQuestion.id])).toMatchObject({ deleted: false, id: firstQuestion.id, revision: tombstone.revision + 1 })
      expect(await db.reviewOutbox.get(entry.id)).toEqual(entry)
      expect(await db.reviewSessions.get(session.id)).toEqual(session)
    })
  })

  it('rejects a stale writer without overwriting a newer cursor', async () => {
    const meta = await seedActive()
    await withSyncLock(db, async (lock) => {
      await applyDeltaPage(db, meta, page({ next_cursor: 'opaque:newer' }), lock, [])
      await expect(applyDeltaPage(db, meta, page({ records: [updatedQuestion], next_cursor: 'opaque:stale' }), lock, [])).rejects.toThrow('cursor cambió')
      expect((await db.replicaMeta.get('replica'))?.cursor).toBe('opaque:newer')
      expect(await db.replicaRecords.get([meta.activeGeneration, 'question', firstQuestion.id])).toMatchObject(firstQuestion)
    })
  })

  it('rejects a final bootstrap page without changes_cursor and rolls back its records', async () => {
    await withSyncLock(db, async (lock) => {
      await beginBootstrap(db, connection.serverId, lock)
      const stage = (await db.bootstrapState.get('bootstrap'))!
      await expect(applyBootstrapPage(db, stage, page({ records: initialRecords, changes_cursor: null }), lock, [])).rejects.toThrow('changes_cursor')
      expect(await db.bootstrapState.get('bootstrap')).toEqual(stage)
      expect(await db.replicaRecords.count()).toBe(0)
      expect(await db.replicaMeta.get('replica')).toBeUndefined()
    })
  })

  it.each([[400, 'invalid_cursor'], [410, 'cursor_obsolete']] as const)('recovers HTTP %i by replacing staging while preserving UUIDs and completed sessions', async (status, code) => {
    const meta = await seedActive()
    const entry = pending()
    const session = completedSession()
    await db.reviewOutbox.put(entry)
    await db.reviewSessions.put(session)
    const { transport, remaining } = scripted([
      { path: '/reviews', body: { outcomes: [{ review_id: entry.id, status: 'conflict', acknowledged: false, retryable: false, reason: 'legacy_before_checkpoint' }] } },
      { path: '/sync/changes', cursor: meta.cursor, status, body: { detail: { code, bootstrap_required: true } } },
      { path: '/sync/bootstrap', cursor: null, body: page({ records: initialRecords, changes_cursor: 'opaque:new-epoch' }), before: async () => { expect(await db.replicaMeta.get('replica')).toEqual(meta) } },
      { path: '/sync/changes', cursor: 'opaque:new-epoch', body: page({ records: [updatedQuestion], next_cursor: 'opaque:new-active' }) },
      ...stats(),
    ])
    const { instance, statuses } = coordinator(transport)
    await instance.sync(true)
    expect(remaining).toHaveLength(0)
    expect(statuses.at(-1)?.phase).toBe('complete')
    const replacement = (await db.replicaMeta.get('replica'))!
    expect(replacement.activeGeneration).not.toBe(meta.activeGeneration)
    expect(replacement.cursor).toBe('opaque:new-active')
    expect(await db.reviewOutbox.get(entry.id)).toMatchObject({ id: entry.id, payload: entry.payload, state: 'needs_attention', error: 'legacy_before_checkpoint' })
    expect(await db.reviewSessions.get(session.id)).toEqual(session)
  })

  it.each([401, 403, 422])('preserves cursor and catalog on HTTP %i without starting a bootstrap', async (status) => {
    const meta = await seedActive()
    const { transport, remaining } = scripted([{ path: '/sync/changes', cursor: meta.cursor, status, body: { detail: 'Request rejected' } }])
    const { instance, statuses } = coordinator(transport)
    await instance.sync(true)
    expect(remaining).toHaveLength(0)
    expect(transport).toHaveBeenCalledTimes(1)
    expect(statuses.at(-1)?.phase).toBe('error')
    expect(await db.replicaMeta.get('replica')).toEqual(meta)
    expect(await db.bootstrapState.get('bootstrap')).toBeUndefined()
    expect(await db.replicaRecords.count()).toBe(initialRecords.length)
  })

  it('rejects incompatible selection versions without applying records or advancing the cursor', async () => {
    const meta = await seedActive()
    const incompatible = page({ records: [updatedQuestion] })
    const { transport } = scripted([{ path: '/sync/changes', cursor: meta.cursor, body: { ...incompatible, parameters: { ...incompatible.parameters, selection_version: 'future-selection-v2' } } }])
    const { instance, statuses } = coordinator(transport)
    await instance.sync(true)
    expect(statuses.at(-1)).toMatchObject({ phase: 'error' })
    expect(await db.replicaMeta.get('replica')).toEqual(meta)
    expect(await db.replicaRecords.get([meta.activeGeneration, 'question', firstQuestion.id])).toMatchObject(firstQuestion)
  })

  it('drains each delta round and reconciles acknowledged usage only after its last page', async () => {
    const meta = await seedActive()
    const entry = pending()
    await db.archivedOutcomes.put({ ...entry, state: 'acknowledged', outcome: { review_id: entry.id, status: 'applied', acknowledged: true, retryable: false, reason: null }, countsInUsage: false, archivedAt: new Date().toISOString() })
    const { transport, remaining } = scripted([
      { path: '/sync/changes', cursor: meta.cursor, body: page({ records: [updatedQuestion], next_cursor: 'opaque:more', has_more: true }) },
      { path: '/sync/changes', cursor: 'opaque:more', body: page({ next_cursor: 'opaque:done' }), before: async () => {
        expect(await db.archivedOutcomes.get(entry.id)).toMatchObject({ countsInUsage: false })
        expect((await db.archivedOutcomes.get(entry.id))?.reconciledAt).toBeUndefined()
      } },
      ...stats(),
    ])
    const { instance, statuses } = coordinator(transport)
    await instance.sync(true)
    expect(remaining).toHaveLength(0)
    expect(statuses.at(-1)?.phase).toBe('complete')
    expect(await db.archivedOutcomes.get(entry.id)).toMatchObject({ countsInUsage: true, reconciledAt: page().generated_at })
    expect((await db.replicaMeta.get('replica'))?.cursor).toBe('opaque:done')
  })

  it('cleans abandoned generations without deleting pending work, sessions or active data', async () => {
    const meta = await seedActive()
    const entry = pending()
    const session = completedSession()
    await db.reviewOutbox.put(entry)
    await db.reviewSessions.put(session)
    await withSyncLock(db, async (lock) => {
      await beginBootstrap(db, connection.serverId, lock)
      const abandoned = (await db.bootstrapState.get('bootstrap'))!.generation
      await applyBootstrapPage(db, (await db.bootstrapState.get('bootstrap'))!, page({ records: [firstQuestion], has_more: true }), lock, [])
      await beginBootstrap(db, connection.serverId, lock)
      const current = (await db.bootstrapState.get('bootstrap'))!.generation
      await cleanGenerations(db, lock)
      expect(current).not.toBe(abandoned)
      expect(await db.replicaRecords.where('generation').equals(abandoned).count()).toBe(0)
      expect(await db.replicaRecords.where('generation').equals(meta.activeGeneration).count()).toBe(initialRecords.length)
      expect(await db.reviewOutbox.get(entry.id)).toEqual(entry)
      expect(await db.reviewSessions.get(session.id)).toEqual(session)
    })
  })

  it('does not let a stale cleanup owner delete the newly active generation after lease replacement', async () => {
    const meta = await seedActive()
    const peer = new BitacoraDB(db.name)
    const saved = pending()
    await db.reviewOutbox.put(saved)
    try {
      await withSyncLock(db, async (oldLock) => {
        await peer.transaction('rw', [peer.leases, peer.replicaMeta, peer.replicaRecords], async () => {
          await peer.leases.put({ id: 'installation-writer', owner: 'new-tab', expiresAt: Date.now() + 60000 })
          await peer.replicaRecords.bulkPut(initialRecords.map((record) => materialize(record, 'new-active-generation')))
          await peer.replicaMeta.put({ ...meta, activeGeneration: 'new-active-generation', cursor: 'opaque:new-generation' })
        })
        await expect(cleanGenerations(db, oldLock)).rejects.toThrow('perdió su bloqueo')
        expect((await peer.replicaMeta.get('replica'))?.activeGeneration).toBe('new-active-generation')
        expect(await peer.replicaRecords.where('generation').equals('new-active-generation').count()).toBe(initialRecords.length)
        expect(await peer.replicaRecords.where('generation').equals(meta.activeGeneration).count()).toBe(initialRecords.length)
        expect(await db.reviewOutbox.get(saved.id)).toEqual(saved)
      })
      expect((await peer.leases.get('installation-writer'))?.owner).toBe('new-tab')
    } finally { peer.close() }
  })

  it('rolls back all generation cleanup deletions if a later deletion fails', async () => {
    const meta = await seedActive()
    await db.replicaRecords.bulkPut([materialize(firstQuestion, 'orphan-a'), materialize(firstQuestion, 'orphan-b')])
    const fail = (key: [string, string, string]) => {
      if (key[0] === 'orphan-b') throw new Error('Simulated storage failure during cleanup')
    }
    await withSyncLock(db, async (lock) => {
      db.replicaRecords.hook('deleting', fail)
      try {
        await expect(cleanGenerations(db, lock)).rejects.toThrow('storage failure during cleanup')
      } finally { db.replicaRecords.hook('deleting').unsubscribe(fail) }
      expect(await db.replicaRecords.where('generation').equals('orphan-a').count()).toBe(1)
      expect(await db.replicaRecords.where('generation').equals('orphan-b').count()).toBe(1)
      expect(await db.replicaRecords.where('generation').equals(meta.activeGeneration).count()).toBe(initialRecords.length)
      await cleanGenerations(db, lock)
      expect(await db.replicaRecords.where('generation').equals('orphan-a').count()).toBe(0)
      expect(await db.replicaRecords.where('generation').equals('orphan-b').count()).toBe(0)
    })
  })

  it('recovers a crashed installation lease after the device clock moves backwards', async () => {
    const saved = pending()
    await db.reviewOutbox.put(saved)
    await db.leases.put({ id: 'installation-writer', owner: 'closed-tab-before-clock-change', expiresAt: Date.now() + 86400000 })
    let recovered = false
    const result = await withSyncLock(db, async (lock) => {
      await lock.assert()
      recovered = true
      expect((await db.leases.get('installation-writer'))?.owner).not.toBe('closed-tab-before-clock-change')
      expect(await db.reviewOutbox.get(saved.id)).toEqual(saved)
      return 'recovered'
    })
    expect(recovered).toBe(true)
    expect(result).toBe('recovered')
    expect(await db.leases.count()).toBe(0)
  })

  it('reclaims an unexpired crashed-tab lease when the browser grants its exclusive Web Lock', async () => {
    await db.leases.put({ id: 'installation-writer', owner: 'tab-closed-during-send', expiresAt: Date.now() + 59000 })
    const descriptor = Object.getOwnPropertyDescriptor(navigator, 'locks')
    const request = vi.fn(async (_name: string, _options: unknown, callback: (lock: object) => Promise<unknown>) => callback({}))
    Object.defineProperty(navigator, 'locks', { configurable: true, value: { request } })
    try {
      const result = await withSyncLock(db, async lock => { await lock.assert(); return 'recovered immediately' })
      expect(result).toBe('recovered immediately')
      expect(request).toHaveBeenCalledOnce()
      expect(await db.leases.count()).toBe(0)
    } finally {
      if (descriptor) Object.defineProperty(navigator, 'locks', descriptor)
      else Reflect.deleteProperty(navigator, 'locks')
    }
  })

  it('fences a live owner whose lease becomes impossible after a backward clock change', async () => {
    const instant = Date.now()
    const clock = vi.spyOn(Date, 'now').mockReturnValue(instant)
    await withSyncLock(db, async (lock) => {
      await lock.assert()
      clock.mockReturnValue(instant - 86400000)
      await expect(lock.assert()).rejects.toThrow('perdió su bloqueo')
    })
    expect(await db.leases.count()).toBe(0)
  })

  it('can connect to a different server after forgetting the token while retaining the previous catalog', async () => {
    const meta = await seedActive()
    const previousEndpoint = 'https://previous-core.test/api'
    const nextEndpoint = 'https://next-core.test/api'
    await db.replicaMeta.put({ ...meta, serverId: previousEndpoint })
    await db.preferences.put({ id: 'connection', value: { endpoint: previousEndpoint, serverId: previousEndpoint, token: 'old-test-token' } })
    await disconnect(db)
    expect(await getConnection(db)).toBeUndefined()
    expect(await db.replicaRecords.count()).toBe(initialRecords.length)
    const transport = vi.fn<typeof fetch>(async (input, init) => {
      expect(String(input)).toBe(`${nextEndpoint}/stats/overview`)
      expect(new Headers(init?.headers).get('X-Device-Token')).toBe('new-test-token')
      return new Response(JSON.stringify(examples.overview), { headers: { 'Content-Type': 'application/json' } })
    })
    await connect(db, nextEndpoint, 'new-test-token', transport)
    expect(transport).toHaveBeenCalledTimes(1)
    expect(await getConnection(db)).toEqual({ endpoint: nextEndpoint, serverId: nextEndpoint, token: 'new-test-token' })
    expect(await db.replicaMeta.get('replica')).toBeUndefined()
    expect(await db.bootstrapState.get('bootstrap')).toBeUndefined()
    expect(await db.replicaRecords.count()).toBe(0)
  })

  it('blocks a server change if a preserved offline session created pending work after disconnect', async () => {
    const meta = await seedActive()
    const previousEndpoint = 'https://previous-core.test/api'
    await db.replicaMeta.put({ ...meta, serverId: previousEndpoint })
    await db.preferences.put({ id: 'connection', value: { endpoint: previousEndpoint, serverId: previousEndpoint, token: 'old-test-token' } })
    await disconnect(db)
    const saved = { ...pending(), serverId: previousEndpoint }
    await db.reviewOutbox.put(saved)
    const transport = vi.fn<typeof fetch>(async () => new Response(JSON.stringify(examples.overview)))
    await expect(connect(db, 'https://next-core.test/api', 'new-test-token', transport)).rejects.toThrow('pendientes o conflictos')
    expect(await getConnection(db)).toBeUndefined()
    expect((await db.replicaMeta.get('replica'))?.serverId).toBe(previousEndpoint)
    expect(await db.replicaRecords.count()).toBe(initialRecords.length)
    expect(await db.reviewOutbox.get(saved.id)).toEqual(saved)
  })
})

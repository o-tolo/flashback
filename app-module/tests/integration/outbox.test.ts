import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import examples from '../../../core-module/docs/test-results/mobile-api-examples.json'
import { ApiClient, type Connection } from '../../src/api/client'
import type { Outcome, ReviewPayload } from '../../src/api/dto'
import { BitacoraDB } from '../../src/db/database'
import type { OutboxEntry } from '../../src/domain/models'
import { withSyncLock } from '../../src/sync/lock'
import { uploadOutbox } from '../../src/sync/outbox'

const connection: Connection = { endpoint: 'https://bitacora.test/api', token: 'test-review-token', serverId: 'test-core' }
function entry(overrides: Partial<OutboxEntry> = {}): OutboxEntry {
  const payload = { ...examples.review_request.reviews[0]!, id: crypto.randomUUID() }
  return { id: payload.id, questionId: payload.question_id, serverId: connection.serverId, sessionId: 'saved-session', payload, wasNew: true, state: 'pending', attempts: 0, ...overrides }
}
function outcome(id: string, status: Outcome['status'] = 'applied', reason: string | null = null): Outcome {
  return { review_id: id, status, acknowledged: status !== 'conflict', retryable: false, reason }
}
function response(body: unknown, status = 200, headers: Record<string, string> = {}) {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json', ...headers } })
}
function sentPayloads(init?: RequestInit): ReviewPayload[] {
  expect(typeof init?.body).toBe('string')
  return (JSON.parse(String(init!.body)) as { reviews: ReviewPayload[] }).reviews
}
function deferred<T>() {
  let resolve!: (value: T) => void
  const promise = new Promise<T>((fulfill) => { resolve = fulfill })
  return { promise, resolve }
}

describe('durable review outbox against authenticated HTTP', () => {
  let db: BitacoraDB
  const otherConnections: BitacoraDB[] = []
  beforeEach(() => { db = new BitacoraDB(`outbox-test-${crypto.randomUUID()}`) })
  afterEach(async () => {
    for (const other of otherConnections.splice(0)) other.close()
    vi.restoreAllMocks()
    await db.delete()
  })
  async function upload(transport: typeof fetch) {
    return withSyncLock(db, (lock) => uploadOutbox(db, new ApiClient(connection, transport), lock))
  }

  it.each(['applied', 'duplicate', 'unknown_question'] as const)('archives %s only after acknowledgement and sends exactly the Core payload', async (status) => {
    const saved = entry()
    await db.reviewOutbox.put(saved)
    const transport = vi.fn<typeof fetch>(async (input, init) => {
      expect(String(input)).toBe(`${connection.endpoint}/reviews`)
      expect(init?.method).toBe('POST')
      expect(new Headers(init?.headers).get('X-Device-Token')).toBe(connection.token)
      expect(init?.cache).toBe('no-store')
      expect(sentPayloads(init)).toEqual([saved.payload])
      expect(Object.keys(sentPayloads(init)[0]!).sort()).toEqual(['correct', 'elapsed_ms', 'id', 'question_id', 'reviewed_at'])
      expect((await db.reviewOutbox.get(saved.id))?.state).toBe('sending')
      return response({ outcomes: [outcome(saved.id, status)] })
    })
    await upload(transport)
    expect(transport).toHaveBeenCalledTimes(1)
    expect(await db.reviewOutbox.get(saved.id)).toBeUndefined()
    expect(await db.archivedOutcomes.get(saved.id)).toMatchObject({ id: saved.id, payload: saved.payload, state: 'acknowledged', outcome: { status, acknowledged: true }, countsInUsage: false })
    expect((await db.archivedOutcomes.get(saved.id))?.reconciledAt).toBeUndefined()
  })

  it.each(['uuid_payload_mismatch', 'legacy_before_checkpoint'])('keeps conflict %s visible and never changes or blindly resends its payload', async (reason) => {
    const saved = entry()
    await db.reviewOutbox.put(saved)
    const transport = vi.fn<typeof fetch>(async () => response({ outcomes: [outcome(saved.id, 'conflict', reason)] }))
    await upload(transport)
    expect(await db.reviewOutbox.get(saved.id)).toMatchObject({ id: saved.id, payload: saved.payload, state: 'needs_attention', error: reason, attempts: 1 })
    expect(await db.archivedOutcomes.count()).toBe(0)
    await upload(transport)
    expect(transport).toHaveBeenCalledTimes(1)
  })

  it('matches a mixed and reordered outcome batch by review_id', async () => {
    const saved = Array.from({ length: 4 }, () => entry())
    await db.reviewOutbox.bulkPut(saved)
    const outcomes = [outcome(saved[0]!.id, 'applied'), outcome(saved[1]!.id, 'duplicate'), outcome(saved[2]!.id, 'unknown_question'), outcome(saved[3]!.id, 'conflict', 'uuid_payload_mismatch')]
    const transport = vi.fn<typeof fetch>(async () => response({ outcomes: [...outcomes].reverse() }))
    await upload(transport)
    expect(await db.reviewOutbox.count()).toBe(1)
    expect(await db.reviewOutbox.get(saved[3]!.id)).toMatchObject({ state: 'needs_attention', error: 'uuid_payload_mismatch', payload: saved[3]!.payload })
    for (const expected of outcomes.slice(0, 3)) {
      expect((await db.archivedOutcomes.get(expected.review_id))?.outcome).toEqual(expected)
    }
  })

  it('retries the same UUID and immutable payload after a committed response loses its ACK and the database reopens', async () => {
    const saved = entry()
    await db.reviewOutbox.put(saved)
    const remote = new Map<string, ReviewPayload>()
    const requests: ReviewPayload[][] = []
    const lostAck = vi.fn<typeof fetch>(async (_input, init) => {
      const payloads = sentPayloads(init)
      requests.push(payloads)
      for (const payload of payloads) remote.set(payload.id, payload)
      throw new TypeError('Connection closed after remote commit')
    })
    await expect(upload(lostAck)).rejects.toMatchObject({ status: 0 })
    expect(await db.reviewOutbox.get(saved.id)).toMatchObject({ id: saved.id, payload: saved.payload, state: 'pending', attempts: 1 })
    expect(await db.archivedOutcomes.count()).toBe(0)
    const name = db.name
    db.close()
    db = new BitacoraDB(name)
    const retry = vi.fn<typeof fetch>(async (_input, init) => {
      const payloads = sentPayloads(init)
      requests.push(payloads)
      for (const payload of payloads) expect(remote.get(payload.id)).toEqual(payload)
      return response({ outcomes: payloads.map((payload) => outcome(payload.id, 'duplicate')) })
    })
    await upload(retry)
    expect(requests).toEqual([[saved.payload], [saved.payload]])
    expect(remote.size).toBe(1)
    expect(await db.reviewOutbox.count()).toBe(0)
    expect((await db.archivedOutcomes.get(saved.id))?.outcome?.status).toBe('duplicate')
  })

  it.each([
    [503, 'storage_unavailable', 'pending'],
    [401, 'unauthorized', 'pending'],
    [403, 'forbidden', 'pending'],
    [409, 'scheduler_version_unavailable', 'pending'],
    [422, 'invalid_reviewed_at', 'needs_attention'],
  ] as const)('preserves the original response on HTTP %i (%s)', async (status, code, state) => {
    const saved = entry()
    await db.reviewOutbox.put(saved)
    const transport = vi.fn<typeof fetch>(async () => response({ detail: { code } }, status, status === 503 ? { 'Retry-After': '120' } : {}))
    await expect(upload(transport)).rejects.toMatchObject({ status, code, ...(status === 503 ? { retryAfter: 120000 } : {}) })
    expect(await db.reviewOutbox.get(saved.id)).toMatchObject({ id: saved.id, payload: saved.payload, state, attempts: 1 })
    expect((await db.reviewOutbox.get(saved.id))?.error).toBeTruthy()
    expect(await db.archivedOutcomes.count()).toBe(0)
  })

  it('marks only the invalid item in an indexed FastAPI 422 response', async () => {
    const invalid = entry()
    const valid = entry({ payload: { ...examples.review_request.reviews[0]!, id: crypto.randomUUID(), reviewed_at: '2026-03-30T09:59:00Z' } })
    valid.id = valid.payload.id
    await db.reviewOutbox.bulkPut([invalid, valid])
    const transport = vi.fn<typeof fetch>(async (_input, init) => {
      expect(sentPayloads(init).map((payload) => payload.id)).toEqual([invalid.id, valid.id])
      return response({ detail: [{ type: 'value_error', loc: ['body', 'reviews', 0, 'reviewed_at'], msg: 'Future clock exceeds permitted range' }] }, 422)
    })
    await expect(upload(transport)).rejects.toMatchObject({ status: 422, invalidIndices: [0] })
    expect(await db.reviewOutbox.get(invalid.id)).toMatchObject({ state: 'needs_attention', payload: invalid.payload })
    expect(await db.reviewOutbox.get(valid.id)).toMatchObject({ state: 'pending', payload: valid.payload })
  })

  it('recovers a sending entry left by a crashed sender under a newly acquired installation lease', async () => {
    const saved = entry({ state: 'sending', attempts: 3, sentAt: Date.now() - 120000 })
    await db.reviewOutbox.put(saved)
    await db.leases.put({ id: 'installation-writer', owner: 'closed-tab', expiresAt: Date.now() - 1 })
    const transport = vi.fn<typeof fetch>(async (_input, init) => {
      expect(sentPayloads(init)).toEqual([saved.payload])
      expect(await db.reviewOutbox.get(saved.id)).toMatchObject({ state: 'sending', attempts: 4 })
      return response({ outcomes: [outcome(saved.id, 'duplicate')] })
    })
    await upload(transport)
    expect(await db.reviewOutbox.get(saved.id)).toBeUndefined()
    expect(await db.archivedOutcomes.get(saved.id)).toMatchObject({ payload: saved.payload, outcome: { status: 'duplicate' } })
    expect(await db.leases.count()).toBe(0)
  })

  it.each(['missing', 'duplicate'] as const)('keeps the entire batch pending when ACK IDs are %s', async (kind) => {
    const saved = [entry(), entry()]
    await db.reviewOutbox.bulkPut(saved)
    const transport = vi.fn<typeof fetch>(async () => response({ outcomes: kind === 'missing' ? [outcome(saved[0]!.id)] : [outcome(saved[0]!.id), outcome(saved[0]!.id)] }))
    await expect(upload(transport)).rejects.toMatchObject({ code: 'incompatible_protocol' })
    for (const original of saved) expect(await db.reviewOutbox.get(original.id)).toMatchObject({ state: 'pending', payload: original.payload })
    expect(await db.archivedOutcomes.count()).toBe(0)
  })

  it('batches more than 500 reviews without mutating or dropping payloads', async () => {
    const saved = Array.from({ length: 501 }, () => entry())
    await db.reviewOutbox.bulkPut(saved)
    const bodies: ReviewPayload[][] = []
    const transport = vi.fn<typeof fetch>(async (_input, init) => {
      const payloads = sentPayloads(init)
      bodies.push(payloads)
      return response({ outcomes: payloads.map((payload) => outcome(payload.id)) })
    })
    await upload(transport)
    expect(bodies.map((body) => body.length)).toEqual([500, 1])
    const originals = new Map(saved.map((value) => [value.id, value.payload]))
    expect(new Set(bodies.flat().map((payload) => payload.id)).size).toBe(501)
    for (const payload of bodies.flat()) expect(payload).toEqual(originals.get(payload.id))
    expect(await db.reviewOutbox.count()).toBe(0)
    expect(await db.archivedOutcomes.count()).toBe(501)
  })

  it('does not send or change a pending review belonging to another server', async () => {
    const saved = entry({ serverId: 'another-core' })
    await db.reviewOutbox.put(saved)
    const transport = vi.fn<typeof fetch>()
    await upload(transport)
    expect(transport).not.toHaveBeenCalled()
    expect(await db.reviewOutbox.get(saved.id)).toEqual(saved)
  })

  it('allows only one sender across two independent database connections', async () => {
    const saved = entry()
    await db.reviewOutbox.put(saved)
    const second = new BitacoraDB(db.name)
    otherConnections.push(second)
    const started = deferred<void>()
    const release = deferred<void>()
    const transport = vi.fn<typeof fetch>(async () => {
      started.resolve()
      await release.promise
      return response({ outcomes: [outcome(saved.id)] })
    })
    const firstRun = upload(transport)
    await started.promise
    const losingWork = vi.fn(async () => { throw new Error('Second sender must not start') })
    const secondRun = await withSyncLock(second, losingWork)
    expect(secondRun).toBeUndefined()
    expect(losingWork).not.toHaveBeenCalled()
    expect(await second.reviewOutbox.get(saved.id)).toMatchObject({ state: 'sending', attempts: 1 })
    release.resolve()
    await firstRun
    expect(transport).toHaveBeenCalledTimes(1)
    expect(await second.reviewOutbox.count()).toBe(0)
    expect(await second.archivedOutcomes.count()).toBe(1)
    expect(await db.leases.count()).toBe(0)
  })

  it('refuses to commit an ACK if its installation lease was replaced during HTTP', async () => {
    const saved = entry()
    await db.reviewOutbox.put(saved)
    const second = new BitacoraDB(db.name)
    otherConnections.push(second)
    const transport = vi.fn<typeof fetch>(async () => {
      await second.leases.put({ id: 'installation-writer', owner: 'replacement-tab', expiresAt: Date.now() + 60000 })
      return response({ outcomes: [outcome(saved.id)] })
    })
    await expect(upload(transport)).rejects.toThrow('perdió su bloqueo')
    expect(await db.archivedOutcomes.count()).toBe(0)
    expect(await db.reviewOutbox.get(saved.id)).toMatchObject({ id: saved.id, payload: saved.payload, state: 'sending' })
    expect((await db.leases.get('installation-writer'))?.owner).toBe('replacement-tab')
  })
})

import { ApiClient, ApiError } from '../api/client'
import { outcomesSchema } from '../api/dto'
import type { BitacoraDB } from '../db/database'
import type { LockContext } from './lock'

export async function uploadOutbox(db: BitacoraDB, api: ApiClient, lock: LockContext): Promise<void> {
  // Acquiring the installation lease proves no previous sender is still allowed to commit.
  await db.transaction('rw', db.reviewOutbox, db.leases, async () => {
    await lock.assert()
    await db.reviewOutbox.where('serverId').equals(api.connection.serverId).modify(entry => { if (entry.state === 'sending') entry.state = 'pending' })
  })
  while (true) {
    const entries = (await db.reviewOutbox.where('state').equals('pending').toArray()).filter(e => e.serverId === api.connection.serverId).sort((a,b) => a.payload.reviewed_at.localeCompare(b.payload.reviewed_at) || a.id.localeCompare(b.id)).slice(0,500)
    if (!entries.length) return
    await db.transaction('rw', db.reviewOutbox, db.leases, async () => {
      await lock.assert()
      for (const e of entries) await db.reviewOutbox.update(e.id, { state: 'sending', attempts: e.attempts + 1, lastAttempt: new Date().toISOString(), sentAt: Date.now(), error: undefined })
    })
    try {
      const response = await api.parsed('/reviews', outcomesSchema, { method: 'POST', body: { reviews: entries.map(e => e.payload) }, signal: lock.signal })
      const byId = new Map(response.outcomes.map(o => [o.review_id, o]))
      if (response.outcomes.length !== entries.length || byId.size !== entries.length || entries.some(e => !byId.has(e.id))) throw new ApiError(200, 'incompatible_protocol')
      await db.transaction('rw', db.reviewOutbox, db.archivedOutcomes, db.leases, async () => {
        await lock.assert()
        for (const entry of entries) {
          const outcome = byId.get(entry.id)!
          if (outcome.acknowledged) {
            const sent = await db.reviewOutbox.get(entry.id)
            await db.archivedOutcomes.put({ ...entry, ...sent, state: 'acknowledged', outcome, archivedAt: new Date().toISOString(), countsInUsage: false })
            await db.reviewOutbox.delete(entry.id)
          } else await db.reviewOutbox.update(entry.id, { state: 'needs_attention', error: outcome.reason || 'conflict' })
        }
      })
    } catch (error) {
      await db.transaction('rw', db.reviewOutbox, db.leases, async () => {
        await lock.assert()
        const invalid = error instanceof ApiError && error.status === 422
        for (let i = 0; i < entries.length; i++) {
          const needsAttention = invalid && (!(error as ApiError).invalidIndices.length || (error as ApiError).invalidIndices.includes(i))
          await db.reviewOutbox.update(entries[i].id, { state: needsAttention ? 'needs_attention' : 'pending', error: error instanceof Error ? error.message : 'Fallo de envío; reintenta.' })
        }
      })
      throw error
    }
  }
}

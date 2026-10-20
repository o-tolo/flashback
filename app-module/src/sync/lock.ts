import type { BitacoraDB } from '../db/database'
export interface LockContext { signal: AbortSignal; assert: () => Promise<void> }
export async function withSyncLock<T>(db: BitacoraDB, work: (lock: LockContext) => Promise<T>): Promise<T | undefined> {
  const run = async (webLockHeld = false) => {
    const id = 'installation-writer'
    const owner = crypto.randomUUID()
    const abort = new AbortController()
    const acquired = await db.transaction('rw', db.leases, async () => {
      const current = await db.leases.get(id)
      const now = Date.now()
      // The Web Lock is released by the browser when a tab dies. Owning it
      // proves an unexpired DB lease belongs to a crashed previous owner.
      if (!webLockHeld && current && current.expiresAt > now && current.expiresAt <= now + 60000) return false
      await db.leases.put({ id, owner, expiresAt: Date.now() + 60000 })
      return true
    })
    if (!acquired) return undefined
    const assert = async () => {
      const lease = await db.leases.get(id)
      if (!lease || lease.owner !== owner || lease.expiresAt <= Date.now() || lease.expiresAt > Date.now() + 60000 || abort.signal.aborted) throw new Error('La sincronización perdió su bloqueo. Reintenta; los datos se conservan.')
    }
    const timer = setInterval(() => {
      void db.transaction('rw', db.leases, async () => {
        await assert()
        await db.leases.update(id, { expiresAt: Date.now() + 60000 })
      }).catch(() => abort.abort())
    }, 10000)
    try { return await work({ signal: abort.signal, assert }) }
    finally {
      clearInterval(timer); abort.abort()
      await db.transaction('rw', db.leases, async () => { if ((await db.leases.get(id))?.owner === owner) await db.leases.delete(id) })
    }
  }
  if (typeof navigator !== 'undefined' && navigator.locks) return navigator.locks.request(`bitacora:${db.name}:sync`, { ifAvailable: true }, lock => lock ? run(true) : Promise.resolve(undefined))
  return run()
}

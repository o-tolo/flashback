import { ApiClient, ApiError, type Connection } from '../api/client'
import { overviewSchema, pageSchema, streakSchema } from '../api/dto'
import type { BitacoraDB } from '../db/database'
import { applyBootstrapPage, applyDeltaPage, beginBootstrap, cleanGenerations } from '../db/replica'
import { uploadOutbox } from './outbox'
import { withSyncLock } from './lock'
export interface SyncStatus { phase: 'idle' | 'sending' | 'downloading' | 'complete' | 'error'; message: string; pages: number }
export class SyncCoordinator {
  private running?: Promise<void>
  private nextAttempt = 0
  private failures = 0
  private retryTimer?: ReturnType<typeof setTimeout>
  constructor(private db: BitacoraDB, private getConnection: () => Promise<Connection | undefined>, private report: (status: SyncStatus) => void, private transport: typeof fetch = fetch) {}
  sync(force = false): Promise<void> {
    if (this.running) return this.running
    if (!force && Date.now() < this.nextAttempt) return Promise.resolve()
    this.running = this.run(force).finally(() => { this.running = undefined })
    return this.running
  }
  private async run(force: boolean) {
    const connection = await this.getConnection()
    if (!connection?.token) return
    const paused = (await this.db.preferences.get('syncPause'))?.value
    if (paused && !force) { this.report({ phase: 'error', message: String(paused), pages: 0 }); return }
    if (force) await this.db.preferences.delete('syncPause')
    let pages = 0
    try {
      const didRun = await withSyncLock(this.db, async lock => {
        const api = new ApiClient(connection, this.transport)
        this.report({ phase: 'sending', message: 'Enviando respuestas guardadas…', pages })
        await uploadOutbox(this.db, api, lock)
        const acknowledgedIds = (await this.db.archivedOutcomes.where('serverId').equals(connection.serverId).toArray()).filter(e => !e.reconciledAt && (e.outcome?.acknowledged || e.state === 'archived')).map(e => e.id)
        let resets = 0
        this.report({ phase: 'downloading', message: 'Descargando cambios del Core…', pages })
        while (true) {
          let stage = await this.db.bootstrapState.get('bootstrap')
          const meta = await this.db.replicaMeta.get('replica')
          if ((stage && stage.serverId !== connection.serverId) || (meta && meta.serverId !== connection.serverId)) throw new Error('La réplica pertenece a otro servidor. Revisa la conexión.')
          if (!meta && !stage) { await beginBootstrap(this.db, connection.serverId, lock); stage = await this.db.bootstrapState.get('bootstrap') }
          const kind = stage ? stage.phase : 'changes'
          const cursor = stage ? stage.cursor : meta!.cursor
          const query = new URLSearchParams({ limit: '100' })
          if (cursor) query.set('cursor', cursor)
          try {
            const page = await api.parsed(`/sync/${kind}?${query}`, pageSchema, { signal: lock.signal })
            if (page.has_more && page.next_cursor === cursor) throw new ApiError(200, 'incompatible_protocol')
            if (stage) await applyBootstrapPage(this.db, stage, page, lock, acknowledgedIds)
            else await applyDeltaPage(this.db, meta!, page, lock, acknowledgedIds)
            pages++
            this.report({ phase: 'downloading', message: `Descarga: ${pages} páginas verificadas.`, pages })
            if (!page.has_more && (!stage || stage.phase === 'changes')) break
          } catch (error) {
            if (error instanceof ApiError && [400,410].includes(error.status) && ['invalid_cursor','cursor_required','cursor_obsolete'].includes(error.code) && resets++ < 2) { await beginBootstrap(this.db, connection.serverId, lock); continue }
            throw error
          }
        }
        const overview = await api.parsed('/stats/overview', overviewSchema, { signal: lock.signal })
        const streak = await api.parsed('/stats/streak', streakSchema, { signal: lock.signal })
        await this.db.transaction('rw', this.db.preferences, this.db.leases, async () => { await lock.assert(); await this.db.preferences.bulkPut([{ id: 'overview', value: overview }, { id: 'streak', value: streak }]) })
        await cleanGenerations(this.db, lock)
        // History retention never removes unresolved work or today's accounting evidence.
        const cutoff = new Date(Date.now() - 90 * 86400000).toISOString()
        await this.db.archivedOutcomes.where('archivedAt').below(cutoff).filter(e => !!e.reconciledAt && e.outcome?.status !== 'unknown_question').delete()
        return true
      })
      this.failures = 0; this.nextAttempt = 0
      this.report({ phase: didRun ? 'complete' : 'idle', message: didRun ? 'Respuestas y catálogo conciliados con el Core.' : 'Otra pestaña está sincronizando.', pages })
    } catch (error) {
      this.failures++
      if (error instanceof ApiError && ([401,403].includes(error.status) || error.code === 'scheduler_version_unavailable' || error.code === 'incompatible_protocol')) await this.db.preferences.put({ id: 'syncPause', value: error.message })
      const transient = error instanceof ApiError && (error.status === 0 || error.status === 503 || error.status === 429 || error.status >= 500)
      const delay = Math.max(error instanceof ApiError ? error.retryAfter : 0, Math.min(300000, 2000 * 2 ** Math.min(this.failures, 7)))
      this.nextAttempt = Date.now() + delay
      this.report({ phase: 'error', message: error instanceof Error ? error.message : 'Sincronización interrumpida. Los datos locales se conservan.', pages })
      if (transient) { clearTimeout(this.retryTimer); this.retryTimer = setTimeout(() => void this.sync(), delay + 100) }
    }
  }
  dispose() { clearTimeout(this.retryTimer) }
}

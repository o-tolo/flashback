import { db } from '../db/database'
export interface UpdateCallbacks { available: () => void; ready: () => void; error: () => void; canReload: () => boolean }
export function registerUpdates(callbacks: UpdateCallbacks): () => Promise<void> {
  if (!import.meta.env.PROD || !('serviceWorker' in navigator)) return async () => {}
  let hadController = !!navigator.serviceWorker.controller
  let reloadPending = false
  async function reloadSafely() {
    if (!callbacks.canReload()) { setTimeout(() => void reloadSafely(), 100); return }
    try {
      // Barrier behind outstanding response/timer/replica transactions. No
      // external promise executes within the IndexedDB transaction itself.
      await db.transaction('rw', [db.reviewSessions, db.reviewOutbox, db.replicaRecords, db.replicaMeta], () => {})
      if (!callbacks.canReload()) { setTimeout(() => void reloadSafely(), 100); return }
      window.location.reload()
    } catch { reloadPending = false; callbacks.error() }
  }
  navigator.serviceWorker.addEventListener('controllerchange', () => {
    // First install only starts controlling the page. Later activations can
    // originate in another tab; every tab waits for its own committed writes.
    if (hadController && !reloadPending) { reloadPending = true; void reloadSafely() }
    hadController = true
  })
  const registration = navigator.serviceWorker.register(`${import.meta.env.BASE_URL}sw.js`, { scope: import.meta.env.BASE_URL }).then(worker => {
    if (worker.waiting && navigator.serviceWorker.controller) callbacks.available()
    worker.addEventListener('updatefound', () => {
      const installing = worker.installing
      installing?.addEventListener('statechange', () => {
        if (installing.state === 'installed') {
          if (navigator.serviceWorker.controller) callbacks.available()
          else callbacks.ready()
        }
      })
    })
    return worker
  }).catch(() => { callbacks.error(); return undefined })
  return async () => { if (callbacks.canReload()) (await registration)?.waiting?.postMessage({ type: 'SKIP_WAITING' }) }
}

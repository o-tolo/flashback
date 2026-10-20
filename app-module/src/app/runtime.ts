import { shallowRef } from 'vue'
import { liveQuery } from 'dexie'
import { db } from '../db/database'
import { dashboard, getConnection } from '../db/repository'
import type { Dashboard } from '../domain/models'
import { SyncCoordinator } from '../sync/coordinator'
import { useUI } from '../stores/ui'
export const data = shallowRef<Dashboard>()
export let sync: SyncCoordinator
export function startRuntime() {
  const ui = useUI()
  sync = new SyncCoordinator(db, () => getConnection(db), status => { ui.sync = status })
  liveQuery(() => dashboard(db)).subscribe({ next: value => { data.value = value }, error: () => { ui.error = 'No se puede abrir el almacenamiento local. Comprueba espacio y permisos; evita el modo privado.' } })
  let timer: ReturnType<typeof setTimeout>
  const trigger = () => { clearTimeout(timer); timer = setTimeout(() => { if (!document.hidden) void sync.sync() }, 250) }
  window.addEventListener('online', trigger)
  window.addEventListener('focus', trigger)
  document.addEventListener('visibilitychange', trigger)
  trigger()
}
export function readableError(error: unknown) {
  if (error instanceof Error && error.name === 'QuotaExceededError') return 'No hay espacio local. La respuesta no se ha guardado; libera espacio y reintenta sin cerrar esta pregunta.'
  return error instanceof Error ? error.message : 'No se pudo guardar. Los datos anteriores se conservan.'
}
export async function attempt<T>(action: () => Promise<T>): Promise<T | undefined> {
  const ui = useUI(); ui.error = ''
  try { return await action() } catch (error) { ui.error = readableError(error); return undefined }
}

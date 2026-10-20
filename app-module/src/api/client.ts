import type { z } from 'zod'

export interface Connection { endpoint: string; token: string; serverId: string }
export class ApiError extends Error {
  constructor(public status: number, public code: string, public retryAfter = 0, public invalidIndices: number[] = []) {
    super(errorText(status, code)); this.name = 'ApiError'
  }
}
export function errorText(status: number, code: string): string {
  if (status === 0) return 'Core inaccesible. Comprueba red, HTTPS, certificado y proxy del mismo origen. Puedes seguir repasando el catálogo local.'
  if (status === 401) return 'Token desconocido o revocado. Vuelve a conectar; tus respuestas siguen guardadas.'
  if (status === 403) return 'El token no tiene permisos para esta operación.'
  if (status === 409 && code === 'scheduler_version_unavailable') return 'El Core no dispone de la versión de planificación necesaria. Repara el servidor; las respuestas se conservan.'
  if (status === 422) return 'El Core rechazó los datos. Comprueba la hora del dispositivo y exporta la respuesta original; no se ha modificado.'
  if (status === 503) return 'Almacenamiento del Core no disponible. Se reintentará con los mismos UUID.'
  if (status === 409) return 'Operación incompatible: nombre duplicado, grupo protegido o asignaturas sin reasignar.'
  if (code === 'incompatible_protocol') return 'Versión o datos del Core incompatibles. Actualiza la aplicación; exporta tus pendientes antes de borrar datos.'
  return `Error HTTP ${status}. No se ha confirmado la operación.`
}
export function normalizeEndpoint(input: string, origin = location.origin): string {
  const url = new URL(input.trim(), `${origin}/`)
  if (url.username || url.password || url.search || url.hash || !['http:', 'https:'].includes(url.protocol)) throw new Error('Usa una URL HTTP(S) sin credenciales, parámetros ni fragmentos.')
  if (url.protocol !== 'https:' && !['localhost', '127.0.0.1', '[::1]'].includes(url.hostname)) throw new Error('Usa HTTPS fuera de localhost.')
  return url.href.replace(/\/+$/, '')
}
export class ApiClient {
  constructor(readonly connection: Connection, private transport: typeof fetch = fetch, private timeout = 15000) {}
  async request(path: string, options: { method?: string; body?: unknown; token?: string; signal?: AbortSignal } = {}): Promise<unknown> {
    const abort = new AbortController()
    const timer = setTimeout(() => abort.abort(), this.timeout)
    const forward = () => abort.abort()
    options.signal?.addEventListener('abort', forward, { once: true })
    if (options.signal?.aborted) abort.abort()
    try {
      const transport = this.transport
      const response = await transport(`${this.connection.endpoint}${path}`, {
        method: options.method || 'GET', signal: abort.signal, cache: 'no-store', credentials: 'omit', redirect: 'error',
        headers: { 'X-Device-Token': options.token ?? this.connection.token, ...(options.body === undefined ? {} : { 'Content-Type': 'application/json' }) },
        body: options.body === undefined ? undefined : JSON.stringify(options.body)
      })
      const data: unknown = await response.json().catch(() => null)
      if (!response.ok) {
        const detail = (data as { detail?: unknown } | null)?.detail
        const code = typeof detail === 'object' && detail !== null && 'code' in detail ? String(detail.code) : ''
        const retry = response.headers.get('Retry-After')
        const retryAfter = retry ? Math.max(0, Number.isFinite(Number(retry)) ? Number(retry) * 1000 : Date.parse(retry) - Date.now()) : 0
        const invalid = Array.isArray(detail) ? detail.flatMap(v => Array.isArray(v.loc) && v.loc[0] === 'body' && v.loc[1] === 'reviews' && typeof v.loc[2] === 'number' ? [v.loc[2]] : []) : []
        throw new ApiError(response.status, code, retryAfter, invalid)
      }
      return data
    } catch (error) {
      if (error instanceof ApiError) throw error
      throw new ApiError(0, 'network_unavailable')
    } finally { clearTimeout(timer); options.signal?.removeEventListener('abort', forward) }
  }
  async parsed<T>(path: string, schema: z.ZodType<T>, options?: Parameters<ApiClient['request']>[1]): Promise<T> {
    const data = await this.request(path, options)
    const result = schema.safeParse(data)
    if (!result.success) throw new ApiError(200, 'incompatible_protocol')
    return result.data
  }
}

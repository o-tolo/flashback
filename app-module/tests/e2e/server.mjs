// Test-only HTTP fixture. Payloads originate in the Core's recorded HTTP run.
// This server deliberately does not implement FSRS; test:core exercises the real scheduler.
import { createServer } from 'node:http'
import { readFileSync } from 'node:fs'
import { randomUUID } from 'node:crypto'
const examples = JSON.parse(readFileSync(new URL('../../../core-module/docs/test-results/mobile-api-examples.json', import.meta.url)))
const seed = examples.bootstrap_pages.flatMap(p => p.records)
const template = examples.bootstrap_pages[0]
let records, changes, logs, revision, epoch, mode, active, peak, posts, lost, bootstraps, snapshots
const today = () => new Intl.DateTimeFormat('en-CA', { timeZone: 'Europe/Madrid', year: 'numeric', month: '2-digit', day: '2-digit' }).format(new Date())
function reset() {
  records = structuredClone(seed); changes = []; logs = new Map(); revision = 100; epoch = randomUUID(); mode = 'online'; active = 0; peak = 0; posts = []; lost = false; bootstraps = 0; snapshots = new Map()
  records.push({ ...structuredClone(seed[0]), id: '2', revision: 20, data: { ...structuredClone(seed[0].data), id: 2, name: 'Segundo grupo', weight: 3 } })
  records.push({ ...structuredClone(seed[1]), id: '2', revision: 21, data: { ...structuredClone(seed[1].data), id: 2, slug: 'sistemas', name: 'Sistemas', review_group_id: 2 } })
  const question = seed.find(r => r.entity === 'question')
  for (let n = 1; n <= 10; n++) { const q = structuredClone(question); q.id = `00000000-0000-4000-8000-${String(n).padStart(12, '0')}`; q.revision = 30 + n; q.data.id = q.id; q.data.course_id = n % 2 ? 1 : 2; q.data.payload.statement = `Pregunta local ${n}: **¿Qué estructura sigue FIFO?**\n\n<script>window.injected = true</script>\n\n$E = mc^2$`; records.push(q) }
}
reset()
function usage() { const entries = [...logs.values()].filter(r => new Intl.DateTimeFormat('en-CA',{timeZone:'Europe/Madrid',year:'numeric',month:'2-digit',day:'2-digit'}).format(new Date(r.reviewed_at)) === today()); return { local_date: today(), reviews_today: entries.length, new_answered_today: new Set(entries.map(r => r.question_id)).size, daily_budget_remaining: Math.max(0,50 - entries.length), new_budget_remaining: Math.max(0,20 - new Set(entries.map(r => r.question_id)).size) } }
function page(rows, next, more, watermark) { return { ...structuredClone(template), records: rows, next_cursor: next, has_more: more, changes_cursor: more ? null : watermark, generated_at: new Date().toISOString(), daily_usage: usage() } }
function update(record) { const copy = { ...structuredClone(record), revision: ++revision }; const index = records.findIndex(r => r.entity === copy.entity && r.id === copy.id); if (index >= 0) records[index] = copy; else records.push(copy); changes.push(copy); return copy }
async function body(req) { let raw = ''; for await (const chunk of req) raw += chunk; return raw ? JSON.parse(raw) : {} }
const server = createServer(async (req, res) => {
  const url = new URL(req.url, 'http://127.0.0.1:4174')
  const send = (data, status = 200) => { res.writeHead(status, { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' }); res.end(JSON.stringify(data)) }
  try {
    if (url.pathname === '/health') return send({ status: 'ok' })
    if (url.pathname === '/control/reset') { reset(); return send({ ok: true }) }
    if (url.pathname === '/control/state') return send({ reviews: logs.size, posts, peak, bootstraps, records })
    if (url.pathname === '/control/mode') { mode = (await body(req)).mode; return send({ ok: true }) }
    if (url.pathname === '/control/epoch') { epoch = randomUUID(); return send({ ok: true }) }
    if (url.pathname === '/control/suspend') { const q = records.find(r => r.entity === 'question' && r.id === url.searchParams.get('id')); if (q) update({ ...q, deleted: true, data: null }); return send({ ok: true }) }
    if (mode === 'offline') return send({ detail: { code: 'storage_unavailable', retryable: true } }, 503)
    const token = req.headers['x-device-token']
    if (!['e2e-review', 'e2e-admin'].includes(token)) return send({ detail: 'Token desconocido' }, 401)
    const adminWrite = ['POST','PUT','DELETE'].includes(req.method) && url.pathname !== '/reviews'
    if (adminWrite && token !== 'e2e-admin') return send({ detail: 'Rol insuficiente' }, 403)
    if (url.pathname === '/sync/bootstrap') {
      let cursor = url.searchParams.get('cursor')
      if (!cursor) { bootstraps++; const snapshotId = randomUUID(); const rows = structuredClone(records.filter(r => !r.deleted)); snapshots.set(snapshotId, { rows, watermark: revision }); cursor = `b:${epoch}:${snapshotId}:0` }
      const [, cursorEpoch, key, offset] = cursor.split(':')
      if (cursorEpoch !== epoch || !snapshots.has(key)) return send({ detail: { code: 'cursor_obsolete', bootstrap_required: true } },410)
      const snapshot = snapshots.get(key), index = Number(offset)
      // A genuinely empty page verifies clients do not stop on records.length === 0.
      const all = [[], ...snapshot.rows.map(r => [r])]
      return send(page(all[index] || [], `b:${epoch}:${key}:${index+1}`, index+1 < all.length, `c:${epoch}:${snapshot.watermark}`))
    }
    if (url.pathname === '/sync/changes') {
      const cursor = url.searchParams.get('cursor') || '', [, cursorEpoch, after] = cursor.split(':')
      if (cursorEpoch !== epoch) return send({ detail: { code: 'cursor_obsolete', bootstrap_required: true } },410)
      const rows = changes.filter(r => r.revision > Number(after)).slice(0,2)
      const last = rows.at(-1)?.revision || revision
      return send(page(rows, `c:${epoch}:${last}`, changes.some(r => r.revision > last), `c:${epoch}:${last}`))
    }
    if (url.pathname === '/reviews' && req.method === 'POST') {
      active++; peak = Math.max(peak,active)
      const batch = (await body(req)).reviews
      posts.push(batch.map(r => r.id))
      const outcomes = batch.map(review => {
        const previous = logs.get(review.id)
        if (previous) return { review_id: review.id, status: JSON.stringify(previous) === JSON.stringify(review) ? 'duplicate' : 'conflict', acknowledged: JSON.stringify(previous) === JSON.stringify(review), retryable: false, reason: JSON.stringify(previous) === JSON.stringify(review) ? null : 'uuid_payload_mismatch' }
        if (mode === 'conflict') return { review_id: review.id, status: 'conflict', acknowledged: false, retryable: false, reason: 'legacy_before_checkpoint' }
        const q = records.find(r => r.entity === 'question' && r.id === review.question_id)
        if (!q) return { review_id: review.id, status: 'unknown_question', acknowledged: true, retryable: false, reason: null }
        logs.set(review.id, review)
        if (!q.deleted) update({ ...q, data: { ...q.data, state: { ...q.data.state, state: 'review', reps: q.data.state.reps+1, stability: 2, difficulty: 5, due: new Date(Date.now()+86400000).toISOString(), last_review: review.reviewed_at } } })
        return { review_id: review.id, status: 'applied', acknowledged: true, retryable: false, reason: null }
      })
      await new Promise(resolve => setTimeout(resolve, 50)); active--
      if (mode === 'lost-ack' && !lost) { lost = true; res.destroy(); return }
      return send({ outcomes: outcomes.reverse() })
    }
    if (url.pathname === '/stats/overview') { const result = structuredClone(examples.overview); result.daily_usage = usage(); result.local_date = today(); result.calculated_at = new Date().toISOString(); result.global.reviews_today = logs.size; result.global.questions_reviewed_today = new Set([...logs.values()].map(r => r.question_id)).size; return send(result) }
    if (url.pathname === '/stats/streak') return send({ ...structuredClone(examples.streak), today_reviews: logs.size, calculated_at: new Date().toISOString(), local_date: today() })
    if (url.pathname === '/review-groups' && req.method === 'GET') return send(records.filter(r => r.entity === 'review_group' && !r.deleted).map(r => r.data))
    if (url.pathname === '/review-groups' && req.method === 'POST') { const input = await body(req); const data = { ...structuredClone(seed[0].data), ...input, id: Math.max(...records.filter(r => r.entity === 'review_group').map(r => Number(r.id)))+1 }; update({ entity: 'review_group', id: String(data.id), data, deleted: false }); return send(data,201) }
    if (/^\/review-groups\/\d+$/.test(url.pathname)) { const id = url.pathname.split('/').at(-1), r = records.find(r => r.entity === 'review_group' && r.id === id); if (!r) return send({ detail: 'grupo desconocido' },404); if (req.method === 'PUT') { const input = await body(req); return send(update({ ...r, data: { ...r.data, ...input } }).data) }; if (req.method === 'DELETE') { for (const c of records.filter(c => c.entity === 'course' && c.data.review_group_id === Number(id))) update({ ...c, data: { ...c.data, review_group_id: Number(url.searchParams.get('reassign_to')) } }); update({ ...r, deleted: true, data: null }); return send({ deleted: Number(id), reassigned: 1 }) } }
    if (/^\/courses\/[^/]+\/review-group$/.test(url.pathname)) { const c = records.find(r => r.entity === 'course' && r.data.slug === url.pathname.split('/')[2]); if (!c) return send({detail:'asignatura desconocida'},404); const input = await body(req); update({ ...c, data: { ...c.data, review_group_id: input.group_id } }); return send({ course_slug: c.data.slug, review_group_id: input.group_id }) }
    return send({ detail: 'Not Found' },404)
  } catch { if (!res.headersSent) send({ detail: 'Fixture error' },500) }
})
server.listen(4174,'127.0.0.1')

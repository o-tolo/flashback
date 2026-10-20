import 'fake-indexeddb/auto'
import assert from 'node:assert/strict'
import { spawn } from 'node:child_process'
import { once } from 'node:events'
import { access, realpath, rm } from 'node:fs/promises'
import { createServer as createNetServer } from 'node:net'
import { tmpdir } from 'node:os'
import path from 'node:path'
import { setTimeout as delay } from 'node:timers/promises'
import { fileURLToPath } from 'node:url'
import { createServer } from 'vite'

const root = fileURLToPath(new URL('../', import.meta.url))
const python = process.env.CORE_PYTHON || '/tmp/bitacora-app-venv/bin/python'
const port = Number(process.env.CORE_TEST_PORT || 8100)
const now = new Date('2026-03-29T12:00:00Z')
const checks = []
let child, vite, db, coordinator, ownedDataDir
let coreOutput = ''
let spawnError
const passed = (name, details) => { checks.push({ check: name, ...details }); console.log(`PASS ${name}`) }

assert(Number.isInteger(port) && port > 0 && port <= 65535, 'Invalid CORE_TEST_PORT')
const endpoint = `http://127.0.0.1:${port}`

async function availablePort() {
  const probe = createNetServer()
  await new Promise((resolve, reject) => {
    probe.once('error', reject)
    probe.listen(port, '127.0.0.1', resolve)
  })
  await new Promise((resolve, reject) => probe.close(error => error ? reject(error) : resolve()))
}

async function waitForCore() {
  const deadline = Date.now() + 45000
  while (Date.now() < deadline) {
    if (spawnError) throw spawnError
    if (child.exitCode !== null || child.signalCode !== null) throw new Error(`Isolated Core exited before startup.\n${coreOutput}`)
    try {
      const response = await fetch(`${endpoint}/health`, { signal: AbortSignal.timeout(1000) })
      if (response.ok && (await response.json()).status === 'ok') return
    } catch { /* Alembic and Uvicorn are still starting. */ }
    await delay(100)
  }
  throw new Error(`Isolated Core startup timed out.\n${coreOutput}`)
}

async function stopCore() {
  if (!child || spawnError || child.exitCode !== null || child.signalCode !== null) return
  const exited = once(child, 'exit')
  child.kill('SIGTERM')
  if (!await Promise.race([exited.then(() => true), delay(8000, undefined, { ref: false }).then(() => false)])) {
    child.kill('SIGKILL')
    await exited
  }
}

try {
  await access(python)
  await availablePort()
  child = spawn(python, [path.join(root, 'scripts/isolated-core.py')], {
    cwd: root, env: { ...process.env, CORE_TEST_PORT: String(port), PYTHONUNBUFFERED: '1', PYTHONDONTWRITEBYTECODE: '1' },
    stdio: ['ignore', 'pipe', 'pipe'],
  })
  child.on('error', error => { spawnError = error })
  let lines = ''
  child.stdout.on('data', chunk => {
    coreOutput = (coreOutput + chunk).slice(-12000)
    lines += chunk
    let newline
    while ((newline = lines.indexOf('\n')) !== -1) {
      const line = lines.slice(0, newline); lines = lines.slice(newline + 1)
      try {
        const event = JSON.parse(line)
        if (event.event === 'isolated-core-data') ownedDataDir = event.path
      } catch { /* Other subprocess output remains available on failure. */ }
    }
  })
  child.stderr.on('data', chunk => { coreOutput = (coreOutput + chunk).slice(-12000) })
  await waitForCore()
  passed('real Core: Alembic migrations, SQLite WAL and disposable catalog', { questions: 12, courses: 3, groups: 2 })

  // The browser location is the only browser global required by connection
  // normalization. IndexedDB comes from fake-indexeddb; no Vue app is mounted.
  globalThis.location = new URL(endpoint)
  vite = await createServer({ root, configFile: false, optimizeDeps: { noDiscovery: true }, server: { middlewareMode: true }, appType: 'custom', logLevel: 'error' })
  const [{ BitacoraDB }, repository, { SyncCoordinator }, sessions, { ApiClient }, dto] = await Promise.all([
    vite.ssrLoadModule('/src/db/database.ts'), vite.ssrLoadModule('/src/db/repository.ts'),
    vite.ssrLoadModule('/src/sync/coordinator.ts'), vite.ssrLoadModule('/src/sessions/service.ts'),
    vite.ssrLoadModule('/src/api/client.ts'), vite.ssrLoadModule('/src/api/dto.ts'),
  ])
  db = new BitacoraDB(`bitacora-core-integration-${process.pid}-${Date.now()}`)
  await db.open()
  await repository.connect(db, endpoint, 'app-test-review')
  const connection = await repository.getConnection(db)
  const api = new ApiClient(connection)
  let status
  coordinator = new SyncCoordinator(db, () => repository.getConnection(db), value => { status = value })
  async function sync() {
    await coordinator.sync(true)
    assert.equal(status?.phase, 'complete', `Sync failed: ${status?.message}`)
  }
  await sync()
  let meta = await db.replicaMeta.get('replica')
  assert(meta?.cursor)
  assert.equal(await db.bootstrapState.count(), 0)
  const catalog = await db.replicaRecords.where('generation').equals(meta.activeGeneration).toArray()
  assert.equal(catalog.filter(record => record.entity === 'question' && !record.deleted).length, 12)
  passed('PWA connection and complete bootstrap through real HTTP', { records: catalog.length })

  const criteria = { mode: 'auto', courseSlugs: [], groupIds: [], limit: 12 }
  const offline = await repository.planSession(db, criteria, now)
  const online = await api.request('/questions/due?limit=12')
  assert.deepEqual(offline.items.map(item => item.question.id), online.questions.map(question => question.id))
  const quotas = {}
  for (const item of offline.items) quotas[item.groupId] = (quotas[item.groupId] || 0) + 1
  assert.deepEqual(quotas, online.group_quotas)
  assert.equal(offline.usage.today, online.local_date)
  assert.equal(offline.usage.reviews, online.reviews_today)
  assert.equal(offline.usage.newQuestions, online.new_answered_today)
  assert.equal(offline.usage.dailyRemaining, online.daily_budget_remaining)
  assert.equal(offline.usage.newRemaining, online.new_budget_remaining)
  passed('offline plan equals Core: order, weighted groups and daily usage', { questions: offline.items.length, quotas })

  const session = await repository.createSession(db, { mode: 'manual', courseSlugs: ['curso-13'], groupIds: [], limit: 1 })
  assert.equal(session.items.length, 1)
  assert.equal(session.items[0].isNew, true)
  const answered = await sessions.answer(db, session.id, 0, session.items[0].correctOptionId, 6000, now)
  const reviewId = answered.items[0].reviewId
  const queued = await db.reviewOutbox.get(reviewId)
  assert(queued)
  assert.equal(queued.payload.correct, true)
  assert.equal((await db.reviewSessions.get(session.id)).items[0].reviewId, reviewId)
  await sessions.advance(db, session.id, 0)
  assert.equal((await db.reviewSessions.get(session.id)).state, 'completed')
  passed('offline session stores answer and immutable UUID atomically', { reviews: 1 })

  await sync()
  assert.equal(await db.reviewOutbox.count(), 0)
  const ack = await db.archivedOutcomes.get(reviewId)
  assert.equal(ack?.outcome?.status, 'applied')
  assert.equal(ack?.outcome?.acknowledged, true)
  assert(ack.reconciledAt)
  assert.equal(ack.countsInUsage, true)
  meta = await db.replicaMeta.get('replica')
  const updated = await db.replicaRecords.get([meta.activeGeneration, 'question', queued.questionId])
  assert(updated && !updated.deleted)
  assert.notEqual(updated.data.state.state, 'new')
  assert.equal(updated.data.state.reps, 1)
  assert(updated.data.state.stability > 0)
  assert.equal(Date.parse(updated.data.state.last_review), now.getTime())
  assert(Date.parse(updated.data.state.due) > now.getTime())
  const overview = await api.parsed('/stats/overview', dto.overviewSchema)
  assert.equal(overview.global.reviews_today, 1)
  assert.equal(overview.daily_usage.new_answered_today, 1)
  assert.deepEqual((await db.preferences.get('overview')).value, overview)
  const streak = await api.parsed('/stats/streak', dto.streakSchema)
  assert.equal(streak.today_reviews, 1)
  passed('ACK, delta and authoritative FSRS state reconcile with statistics', { reps: updated.data.state.reps, state: updated.data.state.state })

  const duplicate = await api.parsed('/reviews', dto.outcomesSchema, { method: 'POST', body: { reviews: [queued.payload] } })
  assert.equal(duplicate.outcomes[0].status, 'duplicate')
  assert.equal(duplicate.outcomes[0].acknowledged, true)
  await sync()
  assert.equal((await api.parsed('/stats/overview', dto.overviewSchema)).global.reviews_today, 1)
  meta = await db.replicaMeta.get('replica')
  const unchanged = await db.replicaRecords.get([meta.activeGeneration, 'question', queued.questionId])
  assert.deepEqual(unchanged.data.state, updated.data.state)
  const after = await repository.planSession(db, criteria, now)
  assert.equal(after.usage.reviews, 1)
  assert.equal(after.usage.newQuestions, 1)
  assert.equal(after.usage.localReviews, 0)
  assert(!after.items.some(item => item.question.id === queued.questionId))
  passed('same review UUID is idempotent: no duplicate FSRS or usage', { reviews: 1, newQuestions: 1 })

  // Admin credentials exist only in these request options; the saved mobile
  // connection keeps its review role throughout the integration.
  const admin = { token: 'app-test-admin' }
  const group = await api.parsed('/review-groups', dto.groupSchema, { ...admin, method: 'POST', body: { name: 'Integración temporal', weight: 2, enabled: true } })
  await api.request('/courses/curso-11/review-group', { ...admin, method: 'PUT', body: { group_id: group.id } })
  await sync()
  meta = await db.replicaMeta.get('replica')
  const assigned = await db.replicaRecords.get([meta.activeGeneration, 'course', '11'])
  assert.equal(assigned.data.review_group_id, group.id)
  assert.equal((await db.replicaRecords.get([meta.activeGeneration, 'review_group', String(group.id)])).deleted, false)
  await api.request(`/review-groups/${group.id}?reassign_to=1`, { ...admin, method: 'DELETE' })
  await sync()
  meta = await db.replicaMeta.get('replica')
  const reassigned = await db.replicaRecords.get([meta.activeGeneration, 'course', '11'])
  assert.equal(reassigned.data.review_group_id, 1)
  const removed = await db.replicaRecords.get([meta.activeGeneration, 'review_group', String(group.id)])
  assert(!removed || removed.deleted)
  assert.equal((await repository.getConnection(db)).token, 'app-test-review')
  passed('admin group create, assign, delete and reassignment reach replica deltas', { temporaryGroup: group.id })

  console.log(JSON.stringify({ result: 'passed', core: 'real FastAPI + Alembic + SQLite + sqlite-vec', checks }, null, 2))
} catch (error) {
  console.error(error instanceof Error ? error.stack : error)
  process.exitCode = 1
} finally {
  coordinator?.dispose()
  if (db) { db.close(); await db.delete() }
  await vite?.close()
  await stopCore()
  // Python normally removes its TemporaryDirectory. Handle a forced kill only
  // after verifying the path belongs to that child under the system temp root.
  if (ownedDataDir && path.dirname(ownedDataDir) === await realpath(tmpdir()) && path.basename(ownedDataDir).startsWith('bitacora-app-core-')) {
    await rm(ownedDataDir, { recursive: true, force: true })
  }
}

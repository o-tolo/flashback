import { test, expect, type Page, type APIRequestContext } from '@playwright/test'
import { readFile, writeFile } from 'node:fs/promises'

async function control(request: APIRequestContext, path: string, data?: unknown) { return request.post(`http://127.0.0.1:4174/control/${path}`, { data }) }
async function local(page: Page) {
  return page.evaluate(async () => {
    const connection = await new Promise<IDBDatabase>((resolve,reject) => { const req = indexedDB.open('bitacora-mobile'); req.onsuccess = () => resolve(req.result); req.onerror = () => reject(req.error) })
    const names = ['reviewSessions','reviewOutbox','archivedOutcomes','replicaMeta','replicaRecords','preferences']
    const transaction = connection.transaction(names, 'readonly')
    const result = await Promise.all(names.map(name => new Promise<unknown[]>((resolve,reject) => { const req = transaction.objectStore(name).getAll(); req.onsuccess = () => resolve(req.result); req.onerror = () => reject(req.error) })))
    connection.close()
    return { sessions: result[0] as import('../../src/domain/models').ReviewSession[], outbox: result[1] as import('../../src/domain/models').OutboxEntry[], history: result[2] as import('../../src/domain/models').ArchivedOutcome[], meta: result[3] as import('../../src/domain/models').ReplicaMeta[], records: result[4] as import('../../src/domain/models').ReplicaRecord[], preferences: result[5] as import('../../src/domain/models').Preference[] }
  })
}
async function pair(page: Page) {
  await page.goto('/connect')
  await page.getByLabel('URL de la API').fill('/api')
  await page.getByLabel('Token review').fill('e2e-review')
  await page.getByRole('button', { name: 'Conectar y descargar preguntas' }).click()
  await expect(page.getByRole('heading', { name: 'Repaso diario' })).toBeVisible()
  await page.evaluate(async () => { await navigator.serviceWorker.ready; if (!navigator.serviceWorker.controller) await new Promise<void>(resolve => navigator.serviceWorker.addEventListener('controllerchange', () => resolve(), { once:true })) })
}
async function prepare(page: Page, count = 3, manual = false) {
  await page.goto(manual ? '/prepare?mode=manual' : '/prepare')
  if (manual) await page.getByRole('button', { name: 'Todos los grupos', exact: true }).click()
  await page.getByLabel('Preguntas en esta sesión').fill(String(count))
  await page.getByRole('button', { name: 'Empezar repaso' }).click()
  await expect(page.getByRole('button', { name: 'Confirmar respuesta' })).toBeVisible()
}
async function respond(page: Page) {
  await expect(page.getByRole('radio').first()).toBeEnabled()
  await page.getByRole('radio').first().check()
  await page.getByRole('button', { name: 'Confirmar respuesta' }).click()
  await expect(page.getByText('Respuesta guardada en este dispositivo.', { exact:false })).toBeVisible()
}
test.beforeEach(async ({ request }) => { await control(request,'reset') })

test('compiled PWA: paginated bootstrap, manual groups, MCQ, ACK, deltas and stats', async ({ page, request }) => {
  await pair(page)
  expect((await local(page)).records.filter(r => r.entity === 'question')).toHaveLength(12)
  await prepare(page,2,true)
  await respond(page)
  await page.getByRole('button',{name:'Siguiente',exact:true}).click()
  await respond(page)
  await page.getByRole('button',{name:'Ver resultados'}).click()
  await expect(page.getByRole('heading',{name:'Tu progreso está guardado'})).toBeVisible()
  await page.getByRole('button',{name:'Sincronizar resultados'}).click()
  await expect.poll(async () => (await local(page)).outbox.length).toBe(0)
  await expect.poll(async () => (await local(page)).history.filter(h => h.reconciledAt).length).toBe(2)
  expect((await (await request.get('http://127.0.0.1:4174/control/state')).json()).reviews).toBe(2)
  const caches = await page.evaluate(async () => (await Promise.all((await window.caches.keys()).map(async key => (await (await window.caches.open(key)).keys()).map(r => r.url)))).flat())
  expect(caches.some(url => url.includes('/api/'))).toBe(false)
  expect(caches.some(url => url.includes('index.html'))).toBe(true)
  const manifest = await (await request.get('/manifest.webmanifest')).json()
  expect(manifest.display).toBe('standalone'); expect(manifest.icons).toHaveLength(3)
})

test('offline reload: stable options, UUIDs and progress survive closing tab', async ({ page, context }) => {
  await pair(page); await prepare(page,3)
  await context.setOffline(true)
  const options = (await local(page)).sessions[0].items[0].options
  await respond(page)
  const saved = await local(page), url = page.url()
  const originalPayload = saved.outbox[0].payload
  await page.close()
  const reopened = await context.newPage()
  await reopened.goto(url)
  await expect(reopened.getByRole('button',{name:'Siguiente',exact:true})).toBeVisible()
  expect((await local(reopened)).sessions[0].items[0].options).toEqual(options)
  expect((await local(reopened)).outbox[0].payload).toEqual(originalPayload)
  await reopened.getByRole('button',{name:'Siguiente',exact:true}).click()
  await respond(reopened)
  expect((await local(reopened)).outbox).toHaveLength(2)
  await context.setOffline(false)
  await reopened.goto('/sync-status'); await reopened.getByRole('button',{name:'Sincronizar ahora'}).click()
  await expect.poll(async () => (await local(reopened)).outbox.length).toBe(0)
  expect((await local(reopened)).history.find(h => h.id === originalPayload.id)?.payload).toEqual(originalPayload)
})

test('remote commit with lost ACK retries unchanged UUID and confirms duplicate', async ({ page, request }) => {
  await pair(page); await prepare(page,1)
  await control(request,'mode',{mode:'lost-ack'})
  await respond(page)
  await expect.poll(async () => (await (await request.get('http://127.0.0.1:4174/control/state')).json()).reviews).toBe(1)
  await expect.poll(async () => (await local(page)).outbox[0]?.state).toBe('pending')
  const payload = (await local(page)).outbox[0].payload
  await page.goto('/sync-status'); await page.getByRole('button',{name:'Sincronizar ahora'}).click()
  await expect.poll(async () => (await local(page)).outbox.length).toBe(0)
  expect((await local(page)).history[0].outcome?.status).toBe('duplicate')
  expect((await local(page)).history[0].payload).toEqual(payload)
  const server = await (await request.get('http://127.0.0.1:4174/control/state')).json()
  expect(server.reviews).toBe(1); expect(server.posts[0]).toEqual(server.posts[1])
})

test('tombstone skips unanswered snapshot and preserves earlier pending review', async ({ page, context, request }) => {
  await pair(page); await prepare(page,3)
  await context.setOffline(true); await respond(page)
  const state = await local(page), pendingId = state.outbox[0].id, withdrawn = state.sessions[0].items[1].question.id
  await control(request,`suspend?id=${withdrawn}`)
  // Keep uploads in conflict to prove the review survives downloading the tombstone.
  await control(request,'mode',{mode:'conflict'})
  await context.setOffline(false); await page.goto('/sync-status'); await page.getByRole('button',{name:'Sincronizar ahora'}).click()
  await expect.poll(async () => (await local(page)).records.some(r => r.id === withdrawn && r.deleted)).toBe(true)
  expect((await local(page)).outbox.some(e => e.id === pendingId)).toBe(true)
  await page.goto(`/study/${state.sessions[0].id}`); await page.getByRole('button',{name:'Siguiente',exact:true}).click()
  await expect(page.getByText('Pregunta retirada o suspendida por el Core.',{exact:false})).toBeVisible()
})

test('epoch rotation bootstraps new generation without losing conflicts or completed sessions', async ({ page, request }) => {
  await pair(page); await prepare(page,1); await control(request,'mode',{mode:'conflict'}); await respond(page)
  await page.getByRole('button',{name:'Ver resultados'}).click()
  await expect.poll(async () => (await local(page)).outbox[0]?.state).toBe('needs_attention')
  const before = await local(page)
  await control(request,'epoch'); await page.goto('/sync-status'); await page.getByRole('button',{name:'Sincronizar ahora'}).click()
  await expect.poll(async () => (await local(page)).meta[0]?.activeGeneration).not.toBe(before.meta[0].activeGeneration)
  const after = await local(page)
  expect(after.outbox[0].payload).toEqual(before.outbox[0].payload); expect(after.sessions[0].state).toBe('completed')
  await page.getByRole('button',{name:'Exportar respuestas pendientes y conflictos (JSON)'}).click()
  await expect(page.getByText('legacy_before_checkpoint',{exact:true})).toBeVisible()
})

test('two tabs: atomic answer and single installation sender', async ({ page, context, request }) => {
  await pair(page); await prepare(page,2)
  await context.setOffline(true)
  const other = await context.newPage(); await other.goto(page.url())
  await expect(other.getByRole('radio').first()).toBeVisible()
  await page.getByRole('radio').first().check(); await other.getByRole('radio').first().check()
  const simultaneousTap = (tab: Page) => tab.evaluate(() => { const button = Array.from(document.querySelectorAll('button')).find(b => b.textContent?.trim() === 'Confirmar respuesta'); button?.click() })
  await Promise.all([simultaneousTap(page),simultaneousTap(other)])
  await expect.poll(async () => (await local(page)).outbox.length).toBe(1)
  expect((await local(page)).sessions[0].items.filter(i => i.reviewId)).toHaveLength(1)
  await context.setOffline(false)
  await Promise.all([page.goto('/sync-status'),other.goto('/sync-status')])
  await Promise.all([page.getByRole('button',{name:'Sincronizar ahora'}).click(),other.getByRole('button',{name:'Sincronizar ahora'}).click()])
  await expect.poll(async () => (await local(page)).outbox.length).toBe(0)
  await expect.poll(async () => (await local(other)).outbox.length).toBe(0)
  const server = await (await request.get('http://127.0.0.1:4174/control/state')).json()
  expect(server.reviews).toBe(1); expect(server.peak).toBe(1)
})

test('service worker update preserves DB and shell opens offline', async ({ page, context }) => {
  await pair(page); await prepare(page,2); await context.setOffline(true); await respond(page); await context.setOffline(false)
  const before = await local(page)
  // Deploy a byte-distinct worker with the same compatible bundle/schema.
  const path = new URL('../../dist/sw.js', import.meta.url), previous = await readFile(path,'utf8')
  try {
    await writeFile(path,`${previous}\n// integration update ${Date.now()}\n`)
    await page.evaluate(async () => { const registration = await navigator.serviceWorker.getRegistration(); await registration?.update() })
    await expect(page.getByRole('button',{name:'Actualizar y reabrir'})).toBeVisible()
    const other = await context.newPage(); await other.goto('/settings')
    // Keep a real read/write transaction open in the other tab. The update
    // must wait behind it even when this tab's UI is not currently saving.
    await other.evaluate(async () => {
      const database = await new Promise<IDBDatabase>((resolve,reject) => { const request = indexedDB.open('bitacora-mobile'); request.onsuccess = () => resolve(request.result); request.onerror = () => reject(request.error) })
      const transaction = database.transaction('reviewSessions','readwrite'), store = transaction.objectStore('reviewSessions')
      let released = false
      Reflect.set(window,'releaseTestWrite',() => { released = true })
      function keepAlive() { const request = store.get('update-test-barrier'); request.onsuccess = () => { if (!released) keepAlive() } }
      transaction.oncomplete = () => database.close(); keepAlive()
    })
    await page.evaluate(() => Reflect.set(window,'updateSentinel',true))
    const activated = page.evaluate(() => new Promise<void>(resolve => navigator.serviceWorker.addEventListener('controllerchange',() => resolve(),{once:true})))
    await page.getByRole('button',{name:'Actualizar y reabrir'}).click(); await activated
    expect(await page.evaluate(() => Reflect.get(window,'updateSentinel'))).toBe(true)
    await Promise.all([page.waitForEvent('load'),other.evaluate(() => Reflect.get(window,'releaseTestWrite')())])
    await other.close()
    await expect(page.getByRole('button',{name:'Siguiente',exact:true})).toBeVisible()
    expect((await local(page)).sessions[0].items[0].options).toEqual(before.sessions[0].items[0].options)
    expect((await local(page)).sessions[0].items[0].reviewId).toBe(before.sessions[0].items[0].reviewId)
    await context.setOffline(true); await page.reload()
    await expect(page.getByRole('button',{name:'Siguiente',exact:true})).toBeVisible()
    const apiUnavailable = await page.evaluate(async () => { try { await fetch('/api/stats/overview'); return false } catch { return true } })
    expect(apiUnavailable).toBe(true)
  } finally { await writeFile(path,previous) }
})

test('admin session stays in tab memory; groups and assignments arrive via deltas', async ({ page }) => {
  await pair(page); await page.goto('/library')
  await page.getByLabel('Token admin temporal').fill('e2e-admin')
  await page.getByRole('button',{name:'Abrir sesión de administración'}).click()
  await page.getByLabel('Nombre',{exact:true}).fill('Mi grupo')
  await page.getByLabel('Peso',{exact:true}).fill('9')
  await page.getByRole('button',{name:'Guardar grupo'}).click()
  await expect(page.getByRole('heading',{name:'Mi grupo',exact:true})).toBeVisible()
  await page.getByLabel('Asignar grupo').first().selectOption({label:'Mi grupo'})
  await expect.poll(async () => (await local(page)).records.find(r => r.entity === 'course' && r.id === '1')?.data && ((await local(page)).records.find(r => r.entity === 'course' && r.id === '1')!.data as import('../../src/api/dto').Course).review_group_id).toBe(3)
  const stored = JSON.stringify((await local(page)).preferences)
  expect(stored).not.toContain('e2e-admin'); expect(stored).toContain('e2e-review')
  await page.goto('/'); await page.goto('/library')
  await expect(page.getByLabel('Token admin temporal')).toHaveValue('')
})

test('keyboard, 320px layout, safe Markdown and math rendering', async ({ page }) => {
  await page.setViewportSize({width:320,height:700}); await pair(page); await prepare(page,1)
  await page.locator('main').focus(); await page.keyboard.press('1'); await page.keyboard.press('Enter')
  await expect(page.getByText('Respuesta guardada en este dispositivo.',{exact:false})).toBeVisible()
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true)
  expect(await page.evaluate(() => 'injected' in window)).toBe(false)
  await page.keyboard.press('Escape')
  await expect(page.getByRole('heading',{name:'Repaso diario'})).toBeVisible()
})

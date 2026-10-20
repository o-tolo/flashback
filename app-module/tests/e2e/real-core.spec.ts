import { test, expect, type Page } from '@playwright/test'
async function state(page: Page) {
  return page.evaluate(async () => {
    const db = await new Promise<IDBDatabase>((resolve,reject) => { const request = indexedDB.open('bitacora-mobile'); request.onsuccess = () => resolve(request.result); request.onerror = () => reject(request.error) })
    const tx = db.transaction(['reviewSessions','reviewOutbox','archivedOutcomes','replicaRecords'],'readonly')
    const read = (store: string) => new Promise<unknown[]>((resolve,reject) => { const request = tx.objectStore(store).getAll(); request.onsuccess = () => resolve(request.result); request.onerror = () => reject(request.error) })
    const [sessions,outbox,history,records] = await Promise.all([read('reviewSessions'),read('reviewOutbox'),read('archivedOutcomes'),read('replicaRecords')])
    db.close()
    return {sessions:sessions as import('../../src/domain/models').ReviewSession[],outbox:outbox as import('../../src/domain/models').OutboxEntry[],history:history as import('../../src/domain/models').ArchivedOutcome[],records:records as import('../../src/domain/models').ReplicaRecord[]}
  })
}
test('real Core through compiled PWA: offline durable answer, reload, ACK, delta, FSRS and stats', async ({ page, context, request }) => {
  await page.clock.setFixedTime(new Date('2026-03-29T12:00:00Z'))
  await page.goto('/connect'); await page.getByLabel('URL de la API').fill('/api'); await page.getByLabel('Token review').fill('app-test-review')
  await page.getByRole('button',{name:'Conectar y descargar preguntas'}).click()
  await expect(page.getByRole('heading',{name:'Repaso diario'})).toBeVisible()
  await page.evaluate(async () => { await navigator.serviceWorker.ready; if (!navigator.serviceWorker.controller) await new Promise<void>(resolve => navigator.serviceWorker.addEventListener('controllerchange',() => resolve(),{once:true})) })
  expect((await state(page)).records.filter(r => r.entity === 'question')).toHaveLength(12)
  await page.goto('/prepare?mode=manual')
  await page.getByRole('checkbox',{name:/Curso 13/}).check()
  await page.getByLabel('Preguntas en esta sesión').fill('1')
  await page.getByRole('button',{name:'Empezar repaso'}).click()
  await expect(page.getByRole('button',{name:'Confirmar respuesta'})).toBeVisible()
  const options = (await state(page)).sessions[0].items[0].options
  await context.setOffline(true)
  const correct = (await state(page)).sessions[0].items[0].correctOptionId
  await page.locator(`input[value="${correct}"]`).check()
  await page.getByRole('button',{name:'Confirmar respuesta'}).click()
  await expect(page.getByRole('button',{name:'Ver resultados'})).toBeVisible()
  const payload = (await state(page)).outbox[0].payload
  await page.reload()
  await expect(page.getByRole('button',{name:'Ver resultados'})).toBeVisible()
  expect((await state(page)).outbox[0].payload).toEqual(payload)
  expect((await state(page)).sessions[0].items[0].options).toEqual(options)
  await context.setOffline(false)
  await page.getByRole('button',{name:'Ver resultados'}).click()
  await page.getByRole('button',{name:'Sincronizar resultados'}).click()
  await expect.poll(async () => (await state(page)).outbox.length).toBe(0)
  await expect.poll(async () => (await state(page)).history[0]?.reconciledAt).toBeTruthy()
  const local = await state(page), record = local.records.find(r => r.id === payload.question_id)
  expect(record?.entity === 'question' && record.data?.state.reps).toBe(1)
  expect(record?.entity === 'question' && record.data?.state.state).toBe('review')
  const overview = await (await request.get('/api/stats/overview',{headers:{'X-Device-Token':'app-test-review'}})).json()
  expect(overview.global.reviews_today).toBe(1); expect(overview.daily_usage.new_answered_today).toBe(1)
  const duplicate = await (await request.post('/api/reviews',{headers:{'X-Device-Token':'app-test-review'},data:{reviews:[payload]}})).json()
  expect(duplicate.outcomes[0].status).toBe('duplicate')
})

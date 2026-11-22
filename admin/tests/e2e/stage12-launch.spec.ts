import { randomUUID } from 'node:crypto'
import { readFileSync } from 'node:fs'
import { expect, test } from '@playwright/test'
import { login } from './support'

type Actor = Parameters<typeof login>[1]
type Stage12 = { actors: Record<'stage12_operator' | 'stage12_map' | 'stage12_free', Actor>; customer_phone: string }
function fixture12(): Stage12 {
  const path = process.env.ADMIN_E2E_FIXTURE
  if (!path) throw new Error('Prepare a fresh Stage12 fixture first')
  return JSON.parse(readFileSync(path, 'utf8')) as Stage12
}
// Opt-in avoids accidentally exercising synthetic SMS operators against an A1 fixture.
test.skip(process.env.HYZMAT_E2E_STAGE12 !== '1', 'Needs separate Stage12 test DB and fixture')

test('Stage12: free mode is visible and online payment stays unavailable', async ({ page }) => {
  await login(page, fixture12().actors.stage12_free, '/billing')
  await expect(page.getByText('Сейчас обязательная подписка отключена.', { exact: true })).toBeVisible()
  await expect(page.getByText('Провайдер пока не подключён.', { exact: false })).toBeVisible()
})

test('Stage12: operator queue exposes a code once and the customer verifies it', async ({ page }) => {
  const data = fixture12()
  const device = randomUUID()
  const issue = await page.request.post('/api/v1/auth/otp/request', {
    headers: { 'Idempotency-Key': randomUUID() }, data: { phone: data.customer_phone, device_id: device },
  })
  expect(issue.status()).toBe(202)
  const pending = await issue.json() as { challenge_id: string }
  await login(page, data.actors.stage12_operator, '/sms')
  await page.getByRole('button', { name: 'Открыть очередь', exact: false }).click()
  await expect(page.getByText(data.customer_phone, { exact: true })).toBeVisible()
  // Actual one-time reveal is checked by the browser API, without writing OTP to a trace/log.
  const reply = await page.evaluate(async (id) => {
    const csrf = await fetch('/api/v1/admin/auth/csrf', { credentials: 'same-origin' }).then(r => r.json()) as { csrf_token: string }
    const url = `/api/v1/admin/operations/sms/${id}/reveal`
    const init = { method: 'POST', credentials: 'same-origin' as const,
      headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrf.csrf_token },
      body: JSON.stringify({ phone_confirmed: true }) }
    const first = await fetch(url, init)
    const body = await first.json() as { code?: string }
    const second = await fetch(url, init)
    return { status: first.status, repeated: second.status, code: body.code }
  }, pending.challenge_id)
  expect(reply.status).toBe(200)
  expect(reply.repeated).toBe(409)
  const verified = await page.request.post('/api/v1/auth/otp/verify', { data: {
    challenge_id: pending.challenge_id, device_id: device, code: reply.code,
  } })
  expect(verified.status()).toBe(200)
})

test('Stage12: real tiles, text address results and road geometry', async ({ page }) => {
  test.skip(process.env.HYZMAT_E2E_REAL_GEO !== '1', 'Requires locally imported real OSRM/basemap/Nominatim')
  const originQuery = process.env.HYZMAT_E2E_FROM_ADDRESS
  const destinationQuery = process.env.HYZMAT_E2E_TO_ADDRESS
  if (!originQuery || !destinationQuery) throw new Error('Set two operator-reviewed public address queries')
  await login(page, fixture12().actors.stage12_map, '/map')
  const tile = page.waitForResponse(r => /\/maps\/tiles\/\d+\/\d+\/\d+\.png$/.test(new URL(r.url()).pathname) && r.status() === 200)
  await page.reload()
  expect((await tile).headers()['content-type']).toContain('image/png')
  const forms = page.locator('.geo-address-field')
  for (const [index, text] of [[0, originQuery], [1, destinationQuery]] as const) {
    const field = forms.nth(index)
    await field.locator('input').fill(text)
    await field.getByRole('button', { name: 'Найти', exact: true }).click()
    const found = field.locator('.geo-search-results button').first()
    await expect(found).toBeVisible()
    await found.click()
  }
  const route = page.waitForResponse(r => new URL(r.url()).pathname === '/api/v1/admin/geo/routes' && r.request().method() === 'POST')
  await page.getByRole('button', { name: 'Рассчитать по дорогам', exact: true }).click()
  const result = await route
  expect(result.status()).toBe(200)
  const road = await result.json() as { distance_m: number; geometry: { type: string }; dataset_version: string }
  expect(road.distance_m).toBeGreaterThan(0)
  expect(road.geometry.type).toBe('LineString')
  expect(road.dataset_version.length).toBeGreaterThan(0)
  await expect(page.locator('.geo-result')).toContainText('км по дорогам')
})

import { expect, test, type Page } from '@playwright/test'
import { auth, fixture, login, responseTo, sessionControl, totp } from './support'

type Actor = ReturnType<typeof fixture>['actors']['reviewer']
type OrderFixture = { id: string; case_id: string | null; region_id: string; category_id: string }
type Stage9xOrderFixture = {
  actors: { stage9x_orders: Actor }
  stage9x: { orders: Record<'visible' | 'foreign' | 'taxi' | 'delivery', OrderFixture> }
}

function ordersFixture() {
  const value = fixture() as ReturnType<typeof fixture> & Partial<Stage9xOrderFixture>
  if (!value.stage9x?.orders) throw new Error('Stage 9x order fixtures are required.')
  return value as ReturnType<typeof fixture> & Stage9xOrderFixture
}

const root = '/api/v1/admin/orders'
const openOrder = (id: string) => '/orders/' + id

async function setProtectedReason(page: Page, caseId: string | null) {
  if (!caseId) throw new Error('The order fixture has no assigned complaint.')
  await page.getByRole('textbox', { name: 'ID открытого обращения', exact: true }).fill(caseId)
  await page.getByRole('textbox', { name: 'Основание', exact: true }).fill('Синтетическая сверка по делу · ýörite')
  await page.getByRole('combobox', { name: 'Цель доступа', exact: true }).selectOption('CASE_REVIEW')
}

test('Stage 9x заказы: scoped список, история, MFA для контактов и GPS, идемпотентная эскалация', async ({ page }) => {
  const { actors, stage9x } = ordersFixture()
  const { visible, foreign, taxi, delivery } = stage9x.orders
  const actor = actors.stage9x_orders
  await login(page, actor, '/orders', -1)
  await expect(page.getByRole('heading', { name: 'Список заказов', exact: true })).toBeVisible()
  await expect(page.getByRole('link', { name: visible.id, exact: true })).toBeVisible()
  await expect(page.getByRole('link', { name: taxi.id, exact: true })).toBeVisible()
  await expect(page.getByRole('link', { name: delivery.id, exact: true })).toBeVisible()
  await expect(page.getByRole('link', { name: foreign.id, exact: true })).toHaveCount(0)
  await page.getByRole('combobox', { name: 'Сценарий', exact: true }).selectOption('HOME_SERVICE')
  const filtered = page.waitForResponse((response) => new URL(response.url()).pathname === root &&
    new URL(response.url()).searchParams.get('workflow') === 'HOME_SERVICE')
  await page.getByRole('button', { name: 'Применить фильтры', exact: true }).click()
  expect((await filtered).status()).toBe(200)
  await expect(page.getByRole('link', { name: visible.id, exact: true })).toBeVisible()
  await expect(page.getByRole('link', { name: taxi.id, exact: true })).toHaveCount(0)

  const forbidden = responseTo(page, root + '/' + foreign.id, 'GET')
  await page.goto(openOrder(foreign.id))
  expect((await forbidden).status()).toBe(404)
  await expect(page.getByRole('heading', { name: 'Состояние заказа', exact: true })).toHaveCount(0)

  const detail = responseTo(page, root + '/' + visible.id, 'GET')
  await page.goto(openOrder(visible.id))
  const snapshot = await detail
  expect(snapshot.status()).toBe(200)
  const original = await snapshot.json() as { public_number: string; status: string; version: number }
  await expect(page.getByRole('heading', { name: 'Заказ ' + original.public_number, exact: true })).toBeVisible()

  const terms = responseTo(page, root + '/' + visible.id + '/terms', 'GET')
  await page.getByRole('link', { name: 'Все версии условий', exact: true }).click()
  const termsResult = await terms
  expect(termsResult.status()).toBe(200)
  expect((await termsResult.json()).results).toContainEqual(expect.objectContaining({
    kind: 'DIAGNOSTIC_VISIT', diagnostic_fee_minor: 550, work_amount_minor: null, currency: 'TMT',
  }))
  await expect(page.getByRole('heading', { name: 'Версии условий заказа', exact: true })).toBeVisible()
  await page.getByRole('link', { name: 'К карточке заказа', exact: true }).click()
  const events = responseTo(page, root + '/' + visible.id + '/events', 'GET')
  await page.getByRole('link', { name: 'Все события', exact: true }).click()
  const eventsResult = await events
  expect(eventsResult.status()).toBe(200)
  const event = (await eventsResult.json()).results.find((item: { type: string }) => item.type === 'order.published')
  expect(event).toBeDefined()
  expect(Object.keys(event)).toEqual(expect.arrayContaining(['type', 'order_version', 'entity_version', 'occurred_at']))
  expect(Object.keys(event)).toHaveLength(4)
  await expect(page.getByRole('heading', { name: 'История событий заказа', exact: true })).toBeVisible()
  await page.getByRole('link', { name: 'К карточке заказа', exact: true }).click()

  await sessionControl(page, actor, 'expire_mfa')
  await page.getByRole('button', { name: 'Запрос контактов', exact: true }).click()
  await setProtectedReason(page, visible.case_id)
  const path = root + '/' + visible.id + '/contacts'
  const expired = responseTo(page, path, 'POST')
  await page.getByRole('button', { name: 'Запросить защищённые данные', exact: true }).click()
  const denied = await expired
  expect(denied.status()).toBe(403)
  expect((await denied.json()).error.code).toBe('ADMIN_REAUTH_REQUIRED')
  const dialog = page.getByRole('dialog', { name: 'Подтвердите доступ' })
  await dialog.getByLabel('Пароль', { exact: true }).fill(actor.password)
  await dialog.getByLabel('Код MFA', { exact: true }).fill(totp(actor.totp_secret))
  const mfa = responseTo(page, auth + '/reauthenticate', 'POST')
  const contact = responseTo(page, path, 'POST')
  await dialog.getByRole('button', { name: 'Подтвердить', exact: true }).click()
  expect((await mfa).status()).toBe(200)
  const protectedResult = await contact
  expect(protectedResult.status()).toBe(200)
  expect(protectedResult.headers()['cache-control']).toContain('no-store')
  expect(protectedResult.request().postDataJSON()).toMatchObject({ purpose: 'CASE_REVIEW', reason: 'Синтетическая сверка по делу · ýörite' })
  await expect(page.getByRole('button', { name: 'Скрыть полученные данные', exact: true })).toBeVisible()
  await page.evaluate(() => window.dispatchEvent(new Event('blur')))
  await expect(page.getByRole('button', { name: 'Скрыть полученные данные', exact: true })).toHaveCount(0)
  await page.getByRole('button', { name: 'Закрыть защищённые данные', exact: true }).click()

  await page.getByRole('button', { name: 'Подготовить эскалацию', exact: true }).click()
  await page.getByRole('textbox', { name: 'ID открытого обращения', exact: true }).fill(visible.case_id ?? '')
  await page.getByRole('textbox', { name: 'Основание', exact: true }).fill('Синтетическая передача обращения')
  const escalationPath = root + '/' + visible.id + '/escalate'
  let committed = 0
  let originalKey: string | undefined
  let originalVersion: string | undefined
  await page.route(`**${escalationPath}`, async (route) => {
    const headers = await route.request().allHeaders()
    originalKey = headers['idempotency-key']
    originalVersion = headers['if-match']
    committed = (await route.fetch()).status()
    await route.abort('timedout')
  }, { times: 1 })
  await page.getByRole('button', { name: 'Подтвердить эскалацию', exact: true }).click()
  const replayButton = page.getByRole('button', { name: 'Повторить с тем же ключом', exact: true })
  await expect(replayButton).toBeVisible()
  expect(committed).toBe(200)
  const retry = responseTo(page, escalationPath, 'POST')
  const checked = responseTo(page, root + '/' + visible.id, 'GET')
  await replayButton.click()
  const repeated = await retry
  expect(repeated.status()).toBe(200)
  expect(await repeated.json()).toMatchObject({ replayed: true, status_version: original.version + 1 })
  const headers = await repeated.request().allHeaders()
  expect(Boolean(originalKey && headers['idempotency-key'] === originalKey &&
    originalVersion && headers['if-match'] === originalVersion)).toBe(true)
  expect(await (await checked).json()).toMatchObject({ status: original.status, version: original.version + 1 })
  await expect(page.getByRole('link', { name: 'Открыть обращение', exact: true })).toBeVisible()

  await page.goto(openOrder(taxi.id))
  await expect(page.getByText('Не рассчитано', { exact: true })).toBeVisible()
  await page.getByRole('button', { name: 'Запрос геопозиции', exact: true }).click()
  await setProtectedReason(page, taxi.case_id)
  const position = responseTo(page, root + '/' + taxi.id + '/tracking', 'POST')
  await page.getByRole('button', { name: 'Запросить защищённые данные', exact: true }).click()
  const tracking = await position
  expect(tracking.status()).toBe(200)
  expect(tracking.headers()['cache-control']).toContain('no-store')
  expect((await tracking.json()).position).toMatchObject({ accuracy_m: 5, latitude: 38.3, longitude: 58.4 })
  await expect(page.getByRole('button', { name: 'Скрыть полученные данные', exact: true })).toBeVisible()
})

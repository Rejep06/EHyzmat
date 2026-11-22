import { mkdirSync } from 'node:fs'
import { join } from 'node:path'
import { expect, test, type Page } from '@playwright/test'
import { auth, fixture, login, responseTo, sessionControl, totp } from './support'

type BaseFixture = ReturnType<typeof fixture>
type Actor = BaseFixture['actors']['reviewer']
type PaymentFixture = BaseFixture & {
  actors: Record<'catalog_owner' | 'finance_viewer' | 'finance_scoped', Actor>
  payments: { payment_id: string; intent_id: string; refund_id: string; reconciliation_event_id: string }
}

const ledger = '/api/v1/admin/payment-transactions'
const reconciliation = '/api/v1/admin/payment-reconciliation'

function paymentFixture() {
  const seeded = fixture() as BaseFixture & Partial<PaymentFixture>
  test.skip(!seeded.payments, 'Requires the synthetic Stage 9 A5 fixture.')
  return seeded as PaymentFixture
}

async function screenshot(page: Page) {
  const directory = process.env.HYZMAT_E2E_SCREENSHOTS
  if (!directory) return
  mkdirSync(directory, { recursive: true })
  await page.screenshot({
    path: join(directory, 'a5-payments.png'),
    animations: 'disabled',
    mask: [page.locator('.payment-private')],
    maskColor: '#e3eeeb',
  })
}

test('A5.3. Финансовый реестр разделяет пустую рабочую историю, тестовую квитанцию, намерение и возврат', async ({ page }) => {
  const { actors, payments } = paymentFixture()
  await login(page, actors.finance_viewer, '/payments')
  await expect(page.getByRole('heading', { name: 'Платежи платформе' })).toBeVisible()
  await expect(page.getByText('История пока пуста.', { exact: true })).toBeVisible()
  await expect(page.getByRole('link', { name: 'Сверка', exact: true })).toHaveCount(0)

  const response = responseTo(page, ledger, 'GET')
  await page.getByLabel('Вид данных', { exact: true }).selectOption('true')
  expect((await response).status()).toBe(200)
  expect(new URL(page.url()).searchParams.get('synthetic')).toBe('true')
  await expect(page.getByText('Тестовые записи · DEV/TEST', { exact: true })).toBeVisible()
  const detail = responseTo(page, ledger + '/' + payments.payment_id, 'GET')
  await page.getByRole('link', { name: 'Тестовая квитанция', exact: true }).click()
  expect((await detail).status()).toBe(200)
  await expect(page.getByRole('heading', { name: 'Подтверждённый платёж', exact: true })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Платёжное намерение', exact: true })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Возвраты', exact: true })).toBeVisible()
  await expect(page.getByTestId('payment-amount')).toHaveText('10 000')
  await expect(page.getByTestId('payment-refunded')).toHaveText('4 000')
  await expect(page.getByText('TMT', { exact: true })).toBeVisible()
  await expect(page.getByRole('button', { name: /платёж подтвердить|подтвердить платёж/i })).toHaveCount(0)
  await screenshot(page)

  const paymentPage = '/payments/transactions/' + payments.payment_id
  const transaction = ledger + '/' + payments.payment_id
  const reason = 'Verify recorded payment intent or refund'
  await page.getByRole('link', { name: 'Открыть статус намерения' }).click()
  await page.getByLabel('Зачем открыть запись?').selectOption(reason)
  const related = responseTo(page, transaction + '/intent', 'GET')
  await page.getByRole('button', { name: 'Открыть', exact: true }).click()
  const relatedResponse = await related
  expect(relatedResponse.status()).toBe(200)
  expect((await relatedResponse.json()).status).toBe('PARTIALLY_REFUNDED')

  await page.goto('/payments/intents?synthetic=true')
  await page.getByLabel('Зачем открыть запись?').selectOption(reason)
  const intents = responseTo(page, '/api/v1/admin/payment-intents', 'GET')
  await page.getByRole('button', { name: 'Открыть', exact: true }).click()
  expect((await intents).status()).toBe(200)
  await page.getByRole('link', { name: 'Открыть намерение' }).click()
  await page.getByRole('textbox', { name: 'Зачем открыть запись?' }).fill('Сверка учебной квитанции · ýörite')
  const verified = responseTo(page, '/api/v1/admin/payment-intents/' + payments.intent_id, 'POST')
  await page.getByRole('button', { name: 'Открыть', exact: true }).click()
  const verifiedResponse = await verified
  expect(verifiedResponse.status()).toBe(200)
  expect(verifiedResponse.headers()['cache-control']).toBe('private, no-store')
  expect((await verifiedResponse.json()).amount_minor).toBe('10000')
  await expect(page.getByText('Частичный возврат', { exact: true })).toBeVisible()

  await page.goto(paymentPage + '/refunds?synthetic=true')
  await page.getByLabel('Зачем открыть запись?').selectOption(reason)
  const refunds = responseTo(page, transaction + '/refunds', 'GET')
  await page.getByRole('button', { name: 'Открыть', exact: true }).click()
  expect((await refunds).status()).toBe(200)
  await page.getByRole('link', { name: 'Открыть квитанцию возврата' }).click()
  await expect(page.getByRole('heading', { name: 'Квитанция возврата', exact: true })).toBeVisible()
  await page.getByLabel('Зачем открыть запись?').selectOption(reason)
  const refund = responseTo(page, transaction + '/refunds/' + payments.refund_id, 'GET')
  await page.getByRole('button', { name: 'Открыть', exact: true }).click()
  const refundResponse = await refund
  expect(refundResponse.status()).toBe(200)
  expect((await refundResponse.json()).amount_minor).toBe('4000')
  await page.evaluate(() => window.dispatchEvent(new Event('focus')))
  await expect(page.getByText('4 000 TMT', { exact: true })).toHaveCount(0)

  const foreignMode = responseTo(page, ledger + '/' + payments.payment_id, 'GET')
  await page.goto('/payments/transactions/' + payments.payment_id)
  expect((await foreignMode).status()).toBe(404)
  await expect(page.getByRole('heading', { name: 'Подтверждённый платёж', exact: true })).toHaveCount(0)
  await expect(page.getByText('Запись недоступна. Обновите список.', { exact: true })).toBeVisible()

  const blocked = await page.evaluate(async (path) => (await fetch(path)).status, reconciliation + '?synthetic=true')
  expect(blocked).toBe(403)
  await page.goto('/payments/reconciliation?synthetic=true')
  await expect(page.getByText('Для действия недостаточно полномочий.', { exact: true })).toBeVisible()
})

test('A5.3. Владелец получает страницу сверки с курсором и открывает её детали после обновления MFA', async ({ page }) => {
  const { actors, payments } = paymentFixture()
  const owner = actors.catalog_owner
  await login(page, owner, '/payments/reconciliation?synthetic=true&limit=1', -1)
  await expect(page.getByRole('heading', { name: 'Сверка платёжных событий' })).toBeVisible()
  await expect(page.getByRole('link', { name: 'Открыть событие', exact: true })).toHaveCount(1)
  const next = responseTo(page, reconciliation, 'GET')
  await page.getByRole('button', { name: 'Следующая страница' }).click()
  expect((await next).status()).toBe(200)
  expect(new URL(page.url()).searchParams.get('cursor')).toBeTruthy()
  await expect(page.getByRole('link', { name: 'Открыть событие', exact: true })).toHaveCount(1)
  await sessionControl(page, owner, 'expire_mfa')

  const eventApi = reconciliation + '/' + payments.reconciliation_event_id
  const initial = responseTo(page, eventApi, 'GET')
  await page.goto('/payments/reconciliation/' + payments.reconciliation_event_id + '?synthetic=true')
  const rejection = await initial
  expect(rejection.status()).toBe(403)
  expect((await rejection.json()).error.code).toBe('ADMIN_REAUTH_REQUIRED')
  await expect(page.getByText('CAPTURE_MISMATCH', { exact: true })).toHaveCount(0)

  await page.getByRole('button', { name: 'Продолжить с MFA', exact: true }).click()
  const dialog = page.getByRole('dialog', { name: 'Подтвердите доступ', exact: true })
  await expect(dialog).toBeVisible()
  await dialog.getByLabel('Пароль', { exact: true }).fill(owner.password)
  await dialog.getByLabel('Код MFA', { exact: true }).fill(totp(owner.totp_secret))
  const fresh = responseTo(page, auth + '/reauthenticate', 'POST')
  const event = page.waitForResponse((response) => new URL(response.url()).pathname === eventApi && response.status() === 200)
  await dialog.getByRole('button', { name: 'Подтвердить', exact: true }).click()
  expect((await fresh).status()).toBe(200)
  expect((await event).headers()['cache-control']).toBe('private, no-store')
  await expect(page.getByText('Требуется сверка', { exact: true })).toBeVisible()
  await expect(page.getByText('CAPTURE_MISMATCH', { exact: true })).toBeVisible()
  await expect(page.getByText('Сообщение о списании', { exact: true })).toBeVisible()
})

test('A5.3. Регионально-категорийное финансовое разрешение не даёт доступ к глобальной квитанции', async ({ page }) => {
  const { actors, payments } = paymentFixture()
  const open = '/payments/transactions/' + payments.payment_id + '?synthetic=true'
  await login(page, actors.finance_scoped, open)
  await expect(page.getByRole('heading', { name: 'Нет доступа к разделу', exact: true })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Подтверждённый платёж', exact: true })).toHaveCount(0)
  const denied = await page.request.get(new URL(ledger + '/' + payments.payment_id + '?synthetic=true', page.url()).href,
    { headers: { 'X-Access-Reason': 'Verify payment scope' } })
  expect(denied.status()).toBe(403)
})

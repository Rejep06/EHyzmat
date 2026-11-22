import { expect, test, type Page } from '@playwright/test'
import { auth, fixture, login, responseTo, sessionControl, totp } from './support'

const api = '/api/v1/admin/billing'
type BillingFixture = {
  actors: { catalog_owner: ReturnType<typeof fixture>['actors']['reviewer'] }
  billing: { grant_user_id: string; plan_id: string }
}

function data() {
  const value = fixture() as ReturnType<typeof fixture> & Partial<BillingFixture>
  if (!value.billing) throw new Error('Run with the isolated A5–A6 fixture.')
  return value as ReturnType<typeof fixture> & BillingFixture
}

async function openBilling(page: Page, path: string) {
  await page.goto(path)
  await page.getByRole('button', { name: 'Открыть защищённые данные', exact: true }).click()
}

async function send(page: Page, button: string, path: string, method: 'POST' | 'PATCH', status: number) {
  const response = responseTo(page, path, method)
  await page.getByRole('button', { name: button, exact: true }).click()
  const result = await response
  expect(result.status()).toBe(status)
  const headers = await result.request().allHeaders()
  expect(Boolean(headers['idempotency-key'])).toBe(true)
  return result
}

function section(page: Page, heading: string) {
  return page.getByRole('heading', { name: heading, exact: true }).locator('..')
}

test('бесплатный режим: свежая MFA, параметры Trial, версия политики, расписание и ручные права', async ({ page }) => {
  test.setTimeout(70_000)
  const { actors, billing } = data()
  const owner = actors.catalog_owner
  await login(page, owner, '/billing', -1)
  await expect(page.getByText('Бесплатный режим действует', { exact: true })).toBeVisible()
  await sessionControl(page, owner, 'expire_mfa')
  const rejected = responseTo(page, api + '/configuration', 'GET')
  await page.getByRole('button', { name: 'Открыть защищённые данные', exact: true }).click()
  const rejectedResponse = await rejected
  expect(rejectedResponse.status()).toBe(403)
  expect((await rejectedResponse.json()).error.code).toBe('ADMIN_REAUTH_REQUIRED')
  const dialog = page.getByRole('dialog', { name: 'Подтвердите доступ' })
  await dialog.getByLabel('Пароль', { exact: true }).fill(owner.password)
  await dialog.getByLabel('Код MFA', { exact: true }).fill(totp(owner.totp_secret))
  const mfa = responseTo(page, auth + '/reauthenticate', 'POST')
  const config = responseTo(page, api + '/configuration', 'GET')
  await dialog.getByRole('button', { name: 'Подтвердить', exact: true }).click()
  expect((await mfa).status()).toBe(200)
  const initial = await config
  expect(initial.status()).toBe(200)
  const terms = await initial.json() as { trial_days: number; grace_days: number; version: number }
  const testTrial = terms.trial_days === 366 ? 365 : terms.trial_days + 1
  await page.getByRole('spinbutton', { name: 'Длительность Trial, дней', exact: true }).fill(String(testTrial))
  await page.getByRole('textbox', { name: 'Основание изменения настроек', exact: true }).fill('Синтетическая проверка настройки Trial')
  const update = await send(page, 'Сохранить безопасные настройки', api + '/configuration', 'PATCH', 200)
  expect((await update.request().allHeaders())['if-match']).toBe(initial.headers().etag)
  expect(update.request().postDataJSON()).toEqual({ reason: 'Синтетическая проверка настройки Trial', trial_days: testTrial })
  expect(await update.json()).toMatchObject({ version: terms.version + 1 })

  await openBilling(page, '/billing/policies/new')
  await page.getByRole('textbox', { name: 'Основание действия', exact: true }).fill('Синтетический черновик бесплатного запуска')
  const create = await send(page, 'Создать черновик политики', api + '/policies', 'POST', 201)
  expect(create.request().postDataJSON()).toMatchObject({
    platform_subscription_sales_enabled: false,
    executor_paid_access_enforced: false,
    client_pro_catalog_enabled: false,
    executor_pro_catalog_enabled: false,
  })
  const policyId = (await create.json()).object_id as string
  await expect(page).toHaveURL(new RegExp(`/billing/policies/${policyId}$`))
  await page.getByRole('button', { name: 'Открыть защищённые данные', exact: true }).click()
  const previewPanel = section(page, 'Предпросмотр влияния')
  await previewPanel.getByRole('textbox', { name: 'Основание действия', exact: true }).fill('Синтетический расчёт влияния')
  const preview = await send(page, 'Рассчитать влияние политики', `${api}/policies/${policyId}/preview`, 'POST', 200)
  expect(await preview.json()).toMatchObject({ version: 2 })
  await expect(page.getByText('Влияние рассчитано', { exact: true })).toBeVisible()
  const schedulePanel = section(page, 'Расписание применения')
  const ashgabat = new Date(Date.now() + (2 * 24 + 5) * 3600 * 1000).toISOString().slice(0, 16)
  await schedulePanel.getByLabel(/Применить в будущем/).fill(ashgabat)
  await schedulePanel.getByRole('textbox', { name: 'Основание действия', exact: true }).fill('Синтетическое планирование бесплатной политики')
  await schedulePanel.getByRole('checkbox', { name: /Проверены дата и бесплатные условия/ }).check()
  const schedule = await send(page, 'Запланировать бесплатную политику', `${api}/policies/${policyId}/schedule`, 'POST', 200)
  expect(await schedule.json()).toMatchObject({ version: 3 })
  await expect(page.getByText('Запланирована', { exact: true })).toBeVisible()

  await openBilling(page, '/billing')
  await page.getByRole('button', { name: 'Подготовить возврат в бесплатный режим', exact: true }).click()
  await page.getByRole('textbox', { name: 'Основание действия', exact: true }).fill('Отмена синтетического планирования')
  await send(page, 'Подтвердить бесплатный режим', api + '/free-mode', 'POST', 200)
  await expect(page.getByText('Бесплатный режим действует', { exact: true })).toBeVisible()
  await openBilling(page, `/billing/policies/${policyId}`)
  await expect(page.getByText('Отменена', { exact: true })).toBeVisible()

  await openBilling(page, '/billing/jobs')
  const jobs = section(page, 'Политика монетизации вакансий')
  await expect(jobs.getByText('Выключено', { exact: true })).toHaveCount(2)
  await expect(jobs.getByRole('button', { name: /Сохранить|Включить/ })).toHaveCount(0)

  await openBilling(page, '/billing/plans')
  await expect(page.getByText('Доступ без оплаты', { exact: true })).toBeVisible()
  const draftLink = page.getByRole('link', { name: 'Новый тестовый черновик тарифа', exact: true })
  if (process.env.VITE_HYZMAT_SYNTHETIC_BILLING !== '1') {
    await expect(page.getByText(/Изменение тарифов и ручных прав доступно только/)).toBeVisible()
    await expect(draftLink).toHaveCount(0)
    await openBilling(page, '/billing/plans/new')
    await expect(page.getByText(/Изменение тарифов и ручных прав доступно только/)).toBeVisible()
    await expect(page.getByRole('button', { name: 'Создать черновик тарифа', exact: true })).toHaveCount(0)
    await openBilling(page, '/billing/grants/new')
    await expect(page.getByText(/Изменение тарифов и ручных прав доступно только/)).toBeVisible()
    await expect(page.getByRole('button', { name: 'Подтвердить выдачу Standard', exact: true })).toHaveCount(0)
    return
  }
  await expect(draftLink).toBeVisible()
  const seedTerms = await page.evaluate(async ({ endpoint }) => {
    const response = await fetch(endpoint, { cache: 'no-store', credentials: 'same-origin' })
    if (!response.ok) throw new Error('Missing seeded plan version')
    const value = await response.json() as { price_minor: number; duration_days: number }
    return value
  }, { endpoint: api + '/plans/' + billing.plan_id })
  await openBilling(page, '/billing/plans/new')
  await page.getByRole('combobox', { name: 'Тариф', exact: true }).selectOption('EXECUTOR_STANDARD')
  await page.getByRole('textbox', { name: 'Цена, в сотых TMT', exact: true }).fill(String(seedTerms.price_minor))
  await page.getByRole('spinbutton', { name: 'Продолжительность, дней', exact: true }).fill(String(seedTerms.duration_days))
  await page.getByRole('textbox', { name: 'Основание действия', exact: true }).fill('Воспроизведение утверждённых синтетических условий')
  const plan = await send(page, 'Создать черновик тарифа', api + '/plans', 'POST', 201)
  const planId = (await plan.json()).object_id as string
  await expect(page).toHaveURL(new RegExp(`/billing/plans/${planId}$`))
  await page.getByRole('button', { name: 'Открыть защищённые данные', exact: true }).click()
  await page.getByRole('textbox', { name: 'Основание действия', exact: true }).fill('Проверка утверждения синтетической редакции')
  await page.getByRole('checkbox', { name: /Проверены тестовая цена и длительность/ }).check()
  await send(page, 'Утвердить тестовую редакцию', `${api}/plans/${planId}/approve`, 'POST', 200)
  await expect(page.getByText('Утверждена', { exact: true })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Утвердить тестовую редакцию', exact: true })).toHaveCount(0)

  const term = await page.evaluate(async () => {
    const response = await fetch('/api/v1/plans', { cache: 'no-store' })
    const body = await response.json() as { results: { code: string; purchase_available: boolean }[] }
    return body.results.find((row) => row.code === 'EXECUTOR_STANDARD')?.purchase_available
  })
  expect(term).toBe(false)

  await openBilling(page, '/billing/grants/new')
  await page.getByRole('textbox', { name: 'UUID тестового пользователя', exact: true }).fill(billing.grant_user_id)
  await page.getByRole('spinbutton', { name: 'Длительность ручного доступа, дней', exact: true }).fill('1')
  await page.getByRole('textbox', { name: 'Основание действия', exact: true }).fill('Синтетическая выдача Standard')
  await page.getByRole('checkbox', { name: /UUID относится к синтетическому/ }).check()
  const grant = await send(page, 'Подтвердить выдачу Standard', api + '/manual-grants', 'POST', 201)
  const grantId = (await grant.json()).object_id as string
  await expect(page).toHaveURL(new RegExp(`/billing/grants/${grantId}$`))
  await page.getByRole('button', { name: 'Открыть защищённые данные', exact: true }).click()
  await page.getByRole('textbox', { name: 'Основание действия', exact: true }).fill('Синтетический отзыв Standard')
  await page.getByRole('checkbox', { name: /Подтверждаю отзыв/ }).check()
  const revoke = await send(page, 'Отозвать тестовый доступ', `${api}/manual-grants/${grantId}/revoke`, 'POST', 200)
  expect(await revoke.json()).toMatchObject({ object_id: grantId, version: 2 })
  await expect(page.getByRole('button', { name: 'Отозвать тестовый доступ', exact: true })).toHaveCount(0)
})

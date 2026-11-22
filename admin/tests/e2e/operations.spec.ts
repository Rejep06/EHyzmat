import { execFileSync } from 'node:child_process'
import { readFile } from 'node:fs/promises'
import { expect, test } from '@playwright/test'
import { auth, fixture, login, responseTo, sessionControl, totp } from './support'

type Actor = ReturnType<typeof fixture>['actors']['reviewer']
function operator(name: 'stage9x_ops' | 'stage9x_audit' | 'support_dashboard') {
  const actors = fixture().actors as Record<string, Actor>
  const actor = actors[name]
  if (!actor) throw new Error('The isolated Stage 9x fixture is required.')
  return actor
}

test('A6 · состояние Stage 9x, настройки, мои права и доступная мобильная навигация', async ({ page }) => {
  await login(page, operator('stage9x_ops'), '/operations')
  await expect(page.getByRole('heading', { name: 'Эксплуатация' })).toBeVisible()
  await expect(page.getByText('Процесс отвечает · HTTP 200')).toBeVisible()
  await expect(page.getByText('API готов · HTTP 200')).toBeVisible()
  await expect(page.getByText('Обработка событий')).toBeVisible()
  await expect(page.getByRole('link', { name: 'Платежи', exact: true })).toHaveCount(0)
  await expect(page.getByRole('link', { name: 'Монетизация', exact: true })).toHaveCount(0)
  await page.getByRole('link', { name: 'Интеграции', exact: true }).click()
  const sms = page.locator('dl > div').filter({ has: page.getByText('SMS', { exact: true }) })
  await expect(sms.getByText('Тестовый режим', { exact: true })).toBeVisible()
  const routing = page.locator('dl > div').filter({ has: page.getByText('Маршруты', { exact: true }) })
  await expect(routing.getByText('Не подключено', { exact: true })).toBeVisible()
  await page.getByRole('link', { name: 'Настройки', exact: true }).click()
  for (const label of ['Продажа подписок', 'Платный Standard', 'Платные вакансии']) {
    const row = page.locator('dl > div').filter({ has: page.getByText(label, { exact: true }) })
    await expect(row.getByText('Выключено', { exact: true })).toBeVisible()
  }
  await page.getByRole('link', { name: 'Мои права', exact: true }).click()
  await page.getByText('Поддержка · Все регионы и категории', { exact: true }).click()
  await expect(page.getByText('admin.operations.read', { exact: true })).toBeVisible()
  await expect(page.getByRole('link', { name: 'Управлять назначениями', exact: true })).toHaveCount(0)

  await page.getByRole('link', { name: 'Эксплуатация', exact: true }).click()
  await page.getByRole('link', { name: 'Процедура проверки воркера', exact: true }).click()
  await expect(page.locator('#worker')).toBeFocused()
  await page.setViewportSize({ width: 390, height: 844 })
  const language = page.getByRole('combobox', { name: 'Язык интерфейса', exact: true })
  await language.focus()
  await expect(language).toBeFocused()
  await page.keyboard.press('t')
  await expect(page.locator('html')).toHaveAttribute('lang', 'tk')
  await expect(page.getByRole('heading', { name: 'Amallar tertibi' })).toBeVisible()
  const menu = page.getByRole('button', { name: 'Bölümler', exact: true })
  await expect(menu).toHaveAttribute('aria-expanded', 'false')
  await menu.click()
  await expect(page.getByRole('navigation', { name: 'Bölümler', exact: true })).toBeVisible()
  await page.getByRole('link', { name: 'Syn', exact: true }).click()
  await expect(menu).toHaveAttribute('aria-expanded', 'false')
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(390)
})

test('A6 · рабочие очереди и аудит показывают только разрешённую область', async ({ page }) => {
  const actor = operator('stage9x_audit')
  const records = fixture() as ReturnType<typeof fixture> & { stage9x: { orders: {
    visible: { id: string }; foreign: { id: string }
  } } }
  await login(page, actor, '/', -1)
  await expect(page.getByRole('link', { name: /Активные заказы/ })).toBeVisible()
  await expect(page.getByRole('link', { name: /Подтверждённые записи и начатые визиты/ })).toHaveCount(0)
  const conditional = page.waitForResponse(response =>
    new URL(response.url()).pathname === '/api/v1/admin/me/effective-access' && response.status() === 304)
  await page.evaluate(() => window.dispatchEvent(new Event('focus')))
  const unchanged = await conditional
  expect(await unchanged.request().headerValue('if-none-match')).toBeTruthy()
  await page.getByRole('link', { name: 'Эксплуатация', exact: true }).click()
  await expect(page.getByText('Вне вашей области доступа', { exact: true })).toBeVisible()
  await page.getByRole('link', { name: 'Журнал действий', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Журнал действий' })).toBeVisible()
  await page.getByRole('combobox', { name: 'Раздел', exact: true }).selectOption('orders')
  await page.getByText('Поиск по коду действия', { exact: true }).click()
  await page.getByRole('textbox', { name: 'Код действия' }).fill('orders.fixture')
  const filtered = page.waitForResponse(response => {
    const url = new URL(response.url())
    return url.pathname === '/api/v1/admin/audit' && url.searchParams.get('action') === 'orders.fixture'
  })
  await page.getByRole('button', { name: 'Показать', exact: true }).click()
  const list = await (await filtered).json()
  expect(list.items.map((item: { resource_id: string }) => item.resource_id)).toEqual([records.stage9x.orders.visible.id])
  await expect(page.getByRole('cell', { name: 'orders.fixture' })).toHaveCount(1)

  await sessionControl(page, actor, 'expire_mfa')
  await page.getByRole('textbox', { name: 'Причина', exact: true }).fill('Проверка инцидента · ýörite')
  const begin = responseTo(page, '/api/v1/admin/audit/exports', 'POST')
  await page.getByRole('button', { name: 'Подготовить CSV', exact: true }).click()
  expect((await begin).status()).toBe(403)
  const dialog = page.getByRole('dialog', { name: 'Подтвердите доступ' })
  await dialog.getByLabel('Пароль', { exact: true }).fill(actor.password)
  await dialog.getByLabel('Код MFA', { exact: true }).fill(totp(actor.totp_secret))
  const mfa = responseTo(page, auth + '/reauthenticate', 'POST')
  const prepared = responseTo(page, '/api/v1/admin/audit/exports', 'POST')
  await dialog.getByRole('button', { name: 'Подтвердить', exact: true }).click()
  expect((await mfa).status()).toBe(200)
  const preparedResponse = await prepared
  expect(preparedResponse.status()).toBe(201)
  expect(await preparedResponse.json()).toMatchObject({ row_count: 1 })
  await expect(page.getByText(/Записей в файле 1/)).toBeVisible()
  const response = responseTo(page, '/api/v1/admin/audit/exports/download', 'POST')
  const download = page.waitForEvent('download')
  await page.getByRole('button', { name: 'Скачать CSV', exact: true }).click()
  const downloaded = await response
  expect(downloaded.status()).toBe(200)
  expect(await downloaded.headerValue('cache-control')).toContain('no-store')
  const file = await download
  const csv = await readFile(await file.path(), 'utf8')
  expect(csv).toContain(records.stage9x.orders.visible.id)
  expect(csv).not.toContain(records.stage9x.orders.foreign.id)
  expect(file.suggestedFilename()).toBe('hyzmat-audit.csv')
})

test('A6 · readiness 503 при приостановке тестового Redis и восстановление', async ({ page }) => {
  const control = process.env.HYZMAT_E2E_REDIS_CONTROL
  test.skip(!control, 'Requires dedicated loopback test Redis pause/resume control.')
  if (!control) throw new Error('Isolated Redis control is missing.')
  await login(page, operator('support_dashboard'), '/operations')
  await expect(page.getByText('API готов · HTTP 200')).toBeVisible()
  const refresh = page.getByRole('button', { name: 'Обновить', exact: true })

  execFileSync(control, ['OFF'], { timeout: 5_000 })
  try {
    const failing = responseTo(page, '/health/ready', 'GET')
    await refresh.click()
    const response = await failing
    expect(response.status()).toBe(503)
    const requestId = response.headers()['x-request-id']
    expect(requestId).toBeTruthy()
    await expect(page.getByText('API не готов · HTTP 503')).toBeVisible()
    await expect(page.getByText('Процесс отвечает · HTTP 200')).toBeVisible()
    await expect(page.getByText(new RegExp(requestId!))).toBeVisible()
  } finally {
    execFileSync(control, ['ON'], { timeout: 5_000 })
  }
  const recovered = responseTo(page, '/health/ready', 'GET')
  await refresh.click()
  expect((await recovered).status()).toBe(200)
  await expect(page.getByText('API готов · HTTP 200')).toBeVisible()
})

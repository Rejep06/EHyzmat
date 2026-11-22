import { mkdirSync } from 'node:fs'
import { join } from 'node:path'
import { expect, test, type Page } from '@playwright/test'
import { fixture, login, responseTo } from './support'

type A1Fixture = ReturnType<typeof fixture>
type Actor = A1Fixture['actors']['reviewer']
type A2Fixture = A1Fixture & {
  actors: Record<'catalog_owner' | 'catalog_scoped', Actor>
  regions: { visible: string; other: string }
  catalog: { category_id: string; city_id: string; area_id: string; grant_user_id: string }
}

function territoryFixture() {
  return fixture() as A2Fixture
}

const api = '/api/v1/admin'

async function screenshot(page: Page, name: string) {
  const directory = process.env.HYZMAT_E2E_SCREENSHOTS
  if (!directory) return
  mkdirSync(directory, { recursive: true })
  await page.screenshot({
    path: join(directory, name + '.png'),
    fullPage: false,
    animations: 'disabled',
    mask: [page.locator('.territory-sensitive')],
    maskColor: '#e3eeeb',
  })
}

test('A2.3. Владелец сохраняет территорию с реальным ETag, при конфликте получает актуальную версию', async ({ page }) => {
  const { actors, catalog } = territoryFixture()
  await login(page, actors.catalog_owner, '/territories')
  await expect(page.getByRole('heading', { name: 'Территории и запуск' })).toBeVisible()
  await page.getByRole('link', { name: 'Создать запись' }).click()
  await expect(page).toHaveURL(/\?new=1$/)

  await page.getByLabel('Код', { exact: true }).fill('a24-browser-region')
  await page.getByLabel('Название на русском', { exact: true }).fill('Браузерная тестовая территория')
  await page.getByLabel('Название на туркменском', { exact: true }).fill('Brauzer synag sebiti')
  await page.getByRole('button', { name: 'Сохранить', exact: true }).click()
  const creation = responseTo(page, api + '/regions', 'POST')
  await page.getByRole('button', { name: 'Подтвердить', exact: true }).click()
  const created = await creation
  expect(created.status()).toBe(201)
  const regionId = (await created.json()).id as string
  await expect(page.getByRole('heading', { name: 'Браузерная тестовая территория', exact: true })).toBeVisible()
  expect(new URL(page.url()).searchParams.get('id')).toBe(regionId)

  await page.getByLabel('Название на русском', { exact: true }).fill('Браузерная тестовая территория · изменение')
  await page.getByRole('button', { name: 'Сохранить', exact: true }).click()
  const edit = responseTo(page, api + '/regions/' + regionId, 'PATCH')
  await page.getByRole('button', { name: 'Подтвердить', exact: true }).click()
  const edited = await edit
  expect(edited.status()).toBe(200)
  expect((await edited.request().allHeaders())['if-match']).toBe(created.headers()['etag'])
  await expect(page.getByRole('heading', { name: 'Браузерная тестовая территория · изменение', exact: true })).toBeVisible()

  const changedElsewhere = await page.evaluate(async ({ endpoint, etag }) => {
    const csrf = await fetch('/api/v1/admin/auth/csrf')
    const { csrf_token } = await csrf.json() as { csrf_token: string }
    const response = await fetch(endpoint, {
      method: 'PATCH',
      body: JSON.stringify({ name_ru: 'Изменение другим запросом' }),
      headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrf_token, 'If-Match': etag },
    })
    return response.status
  }, { endpoint: api + '/regions/' + regionId, etag: edited.headers()['etag']! })
  expect(changedElsewhere).toBe(200)

  await page.getByLabel('Название на русском', { exact: true }).fill('Устаревшая локальная редакция')
  await page.getByRole('button', { name: 'Сохранить', exact: true }).click()
  const conflict = responseTo(page, api + '/regions/' + regionId, 'PATCH')
  await page.getByRole('button', { name: 'Подтвердить', exact: true }).click()
  expect((await conflict).status()).toBe(412)
  await expect(page.getByRole('heading', { name: 'Изменение другим запросом', exact: true })).toBeVisible()
  await page.getByRole('button', { name: 'Загрузить текущие данные в форму' }).click()
  await expect(page.getByLabel('Название на русском', { exact: true })).toHaveValue('Изменение другим запросом')

  await page.getByRole('link', { name: 'Города', exact: true }).click()
  await expect(page.locator('a[href*="' + catalog.city_id + '"]')).toBeVisible()
  await page.getByRole('link', { name: 'Зоны обслуживания', exact: true }).click()
  await expect(page.locator('a[href*="' + catalog.area_id + '"]')).toBeVisible()
  await screenshot(page, 'a2-territories')
})

test('A2.3. Реальный грант сохраняет одну пару региона и категории, затем отзывается', async ({ page }) => {
  const { actors, regions, catalog } = territoryFixture()
  const { catalog_owner: owner } = actors
  await login(page, owner, '/staff/grants', 1)
  await page.getByRole('button', { name: 'Назначить права' }).click()
  await page.getByLabel('UUID пользователя', { exact: true }).fill(owner.id)
  await page.getByLabel('UUID региона', { exact: true }).fill(regions.visible)
  await page.getByLabel('UUID категории', { exact: true }).fill(catalog.category_id)
  await page.getByRole('checkbox', { name: 'Проверять допуск к категории', exact: true }).check()
  await page.getByRole('checkbox', { name: 'Смотреть реестр исполнителей', exact: true }).check()
  await page.getByText('Заказы и запись', { exact: true }).click()
  await page.getByRole('checkbox', { name: 'Смотреть заказы', exact: true }).check()
  await page.getByText('Система и аудит', { exact: true }).click()
  await page.getByRole('checkbox', { name: 'Читать журнал аудита', exact: true }).check()
  await expect(page.locator('input[value="billing.history.read"], input[value="access.grants.manage"]')).toHaveCount(0)
  await page.getByLabel('Основание', { exact: true }).fill('Браузерная проверка одной пары прав')
  await page.getByRole('button', { name: 'Проверить назначение' }).click()
  await expect(page.getByText('Назначать права самому себе нельзя.', { exact: true })).toBeVisible()
  await expect(page.getByRole('dialog')).toHaveCount(0)
  await expect(page.getByRole('combobox', { name: 'Роль' }).locator('option[value="SUPER_ADMIN"]')).toHaveCount(0)

  await page.getByLabel('UUID пользователя', { exact: true }).fill(catalog.grant_user_id)
  await page.getByRole('button', { name: 'Проверить назначение' }).click()
  let original: { id: string; key: string | undefined; status: number } | undefined
  await page.route((url) => url.pathname === api + '/grants', async (route) => {
    if (route.request().method() !== 'POST' || original) return route.continue()
    const committed = await route.fetch()
    const { id } = await committed.json() as { id: string }
    original = { id, key: (await route.request().allHeaders())['idempotency-key'], status: committed.status() }
    await route.abort()
  })
  await page.getByRole('button', { name: 'Подтвердить', exact: true }).click()
  const retry = page.getByRole('button', { name: 'Проверить той же командой', exact: true })
  await expect(retry).toBeVisible()
  await page.getByRole('navigation', { name: 'Разделы' }).getByRole('link', { name: 'Территории', exact: true }).click()
  await page.getByRole('navigation', { name: 'Разделы' }).getByRole('link', { name: 'Назначения', exact: true }).click()
  await retry.click()
  const replayed = responseTo(page, api + '/grants', 'POST')
  await page.getByRole('button', { name: 'Подтвердить', exact: true }).click()
  const creation = await replayed
  expect(original?.status).toBe(201)
  expect(creation.status()).toBe(200)
  const grant = await creation.json() as { id: string; region_id: string; category_id: string }
  expect(grant).toMatchObject({
    id: original?.id, region_id: regions.visible, category_id: catalog.category_id,
    permissions: ['admin.audit.read', 'admin.executors.read', 'executor.verify.review', 'orders.admin.read'],
  })
  expect(original?.key).toBeTruthy()
  expect((await creation.request().allHeaders())['idempotency-key']).toBe(original?.key)
  await expect(page.getByText('Сервер подтвердил изменение прав.', { exact: true })).toBeVisible()

  const row = page.getByRole('row').filter({ hasText: catalog.grant_user_id })
  await expect(row).toContainText(regions.visible)
  await expect(row).toContainText(catalog.category_id)
  await row.getByRole('button', { name: 'Отозвать', exact: true }).click()
  await page.getByLabel('Основание отзыва', { exact: true }).fill('Браузерная проверка отзыва')
  await page.getByRole('button', { name: 'Проверить отзыв' }).click()
  const revoked = responseTo(page, api + '/grants/' + grant.id + '/revoke', 'POST')
  await page.getByRole('button', { name: 'Подтвердить', exact: true }).click()
  const revocation = await revoked
  expect(revocation.status()).toBe(200)
  expect((await revocation.json()).revoked_at).toBeTruthy()
  await expect(row).toContainText('Отозвано')
  await expect(row.getByRole('button', { name: 'Отозвать', exact: true })).toHaveCount(0)
  await screenshot(page, 'a2-grants')
})

test('A2.3. Настройка доступности требует попадания региона и категории в одно разрешение', async ({ page }) => {
  const { actors, regions, catalog } = territoryFixture()
  const availability = api + '/categories/' + catalog.category_id + '/availability'
  const initial = '/territories?' + new URLSearchParams({ region_id: regions.visible, category_id: catalog.category_id })
  await login(page, actors.catalog_scoped, initial)
  const panel = page.locator('section').filter({ has: page.getByRole('heading', { name: 'Настройка доступности категории' }) }).last()
  await expect(panel.getByText(/Явно включена|Явно выключена|Явная настройка отсутствует/)).toBeVisible()
  await panel.getByLabel('UUID региона', { exact: true }).fill(regions.other)
  const forbidden = responseTo(page, availability, 'GET')
  await panel.getByRole('button', { name: 'Проверить доступность' }).click()
  const rejected = await forbidden
  expect(rejected.status()).toBe(403)
  expect(new URL(page.url()).searchParams.get('region_id')).toBe(regions.other)
  await expect(panel.getByText('Для действия недостаточно полномочий.', { exact: true })).toBeVisible()
  await page.goto('/staff/grants')
  await expect(page.getByRole('heading', { name: 'Нет доступа к разделу', exact: true })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Назначить права' })).toHaveCount(0)
})

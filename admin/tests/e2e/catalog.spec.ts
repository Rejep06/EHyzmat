import { randomUUID } from 'node:crypto'
import { expect, test, type Page } from '@playwright/test'
import { auth, fixture, login, responseTo, sessionControl, totp } from './support'

type Actor = ReturnType<typeof fixture>['actors']['reviewer']
type CatalogFixture = {
  actors: { catalog_global: Actor; catalog_proposal_scoped: Actor }
  regions: { visible: string; other: string }
  catalog: { group_id: string; category_id: string; city_id: string; proposal_id: string; other_proposal_id: string }
}
function data() {
  const result = fixture() as ReturnType<typeof fixture> & Partial<CatalogFixture>
  if (!result.catalog) throw new Error('Run with the isolated A2–A4 fixture.')
  return result as ReturnType<typeof fixture> & CatalogFixture
}
const api = '/api/v1/admin'

async function submit(page: Page, title: string, path: string, method: string, status: number) {
  const result = responseTo(page, path, method)
  await page.getByRole('button', { name: title, exact: true }).click()
  const response = await result
  expect(response.status()).toBe(status)
  return response
}

test('каталог: группа, публикация APPOINTMENT и утверждение политики DELIVERY после MFA', async ({ page }) => {
  const { actors, regions } = data()
  const code = 'browser-catalog-' + randomUUID().slice(0, 8)
  await login(page, actors.catalog_global, '/catalog/groups', -1)
  await page.getByRole('link', { name: 'Создать группу', exact: true }).click()
  await page.getByRole('textbox', { name: 'Код', exact: true }).fill(code)
  await page.getByRole('textbox', { name: 'Название по-русски', exact: true }).fill('Учебная группа')
  await page.getByRole('textbox', { name: 'Название по-туркменски', exact: true }).fill('Synag topary')
  await page.getByRole('checkbox', { name: 'Опубликована в каталоге', exact: true }).check()
  const group = await (await submit(page, 'Создать группу', api + '/category-groups', 'POST', 201)).json()
  await expect(page.getByRole('heading', { name: 'Учебная группа', exact: true })).toBeVisible()
  await page.getByRole('textbox', { name: 'Название по-русски', exact: true }).fill('Группа для записи')
  const groupPatch = await submit(page, 'Сохранить группу', api + '/category-groups/' + group.id, 'PATCH', 200)
  expect((await groupPatch.json()).name_ru).toBe('Группа для записи')
  expect((await groupPatch.request().allHeaders())['if-match']).toBe('"1"')

  await page.goto('/catalog/categories/new')
  await page.getByRole('textbox', { name: 'Код', exact: true }).fill(code + '-appointment')
  await page.getByRole('textbox', { name: 'Название по-русски', exact: true }).fill('Учебная запись')
  await page.getByRole('textbox', { name: 'Название по-туркменски', exact: true }).fill('Synag ýazgysy')
  await page.getByRole('combobox', { name: 'ID группы', exact: true }).fill(group.id)
  await page.getByRole('combobox', { name: 'Сценарий', exact: true }).selectOption('APPOINTMENT')
  const category = await (await submit(page, 'Создать категорию', api + '/categories', 'POST', 201)).json()
  const detail = api + '/categories/' + category.id
  await expect(page.getByRole('heading', { name: 'Учебная запись', exact: true })).toBeVisible()
  await expect(page.getByText('Добавьте правила заказа.', { exact: true })).toBeVisible()
  await expect(page.getByText('Откройте категорию в городе действующего региона.', { exact: true })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Подготовить публикацию', exact: true })).toBeDisabled()

  const workflow = await submit(page, 'Сохранить версию правил', detail + '/policies', 'POST', 201)
  const workflowResult = await workflow.json()
  expect(workflowResult.workflow).toBe('APPOINTMENT')
  expect(typeof workflowResult.config_id).toBe('string')
  await page.getByRole('textbox', { name: 'Код требования', exact: true }).fill('appointment-skill')
  await page.getByRole('textbox', { name: 'Требование по-русски', exact: true }).fill('Учебная квалификация')
  await page.getByRole('textbox', { name: 'Требование по-туркменски', exact: true }).fill('Synag hünäri')
  await submit(page, 'Сохранить новую ревизию', detail + '/requirements', 'POST', 201)
  await expect(page.getByText('Учебная квалификация', { exact: true })).toBeVisible()

  await page.getByRole('combobox', { name: 'ID региона', exact: true }).fill(regions.visible)
  await page.getByRole('button', { name: 'Прочитать настройку', exact: true }).click()
  await expect(page.getByText('Для этой территории отдельная настройка отсутствует.', { exact: true })).toBeVisible()
  const enabled = await submit(page, 'Разрешить в территории', detail + '/availability', 'PUT', 200)
  expect(await enabled.json()).toMatchObject({ region_id: regions.visible, city_id: null, is_enabled: true })

  await expect(page.getByText('Категория готова к публикации.', { exact: true })).toBeVisible()
  await page.getByRole('button', { name: 'Подготовить публикацию', exact: true }).click()
  const published = await submit(page, 'Подтвердить публикацию', detail + '/publication', 'PUT', 200)
  expect(await published.json()).toMatchObject({ is_published: true })
  await expect(page.getByText('Категория опубликована.', { exact: true })).toBeVisible()

  await page.goto('/catalog/categories/new')
  await page.getByRole('textbox', { name: 'Код', exact: true }).fill(code + '-delivery')
  await page.getByRole('textbox', { name: 'Название по-русски', exact: true }).fill('Учебная доставка')
  await page.getByRole('textbox', { name: 'Название по-туркменски', exact: true }).fill('Synag eltip bermesi')
  await page.getByRole('combobox', { name: 'ID группы', exact: true }).fill(group.id)
  await page.getByRole('combobox', { name: 'Сценарий', exact: true }).selectOption('DELIVERY')
  const delivery = await (await submit(page, 'Создать категорию', api + '/categories', 'POST', 201)).json()
  const policyPath = api + '/categories/' + delivery.id + '/delivery-policies'
  await expect(page.getByRole('heading', { name: 'Политики допустимых отправлений' })).toBeVisible()
  await page.getByRole('textbox', { name: 'Разрешённые коды через запятую' }).fill('synthetic_document')
  await page.getByRole('textbox', { name: 'Запрещённые коды через запятую' }).fill('synthetic_prohibition')
  await page.getByRole('spinbutton', { name: 'Макс. вес, г', exact: true }).fill('1000')
  await page.getByRole('spinbutton', { name: 'Макс. длина, см', exact: true }).fill('40')
  await page.getByRole('spinbutton', { name: 'Макс. ширина, см', exact: true }).fill('30')
  await page.getByRole('spinbutton', { name: 'Макс. высота, см', exact: true }).fill('20')
  await page.getByRole('spinbutton', { name: 'Макс. объявленная стоимость, в сотых TMT', exact: true }).fill('10000')
  await page.getByRole('textbox', { name: 'Правовое основание', exact: true }).fill('Синтетические условия изолированного тестового стенда')
  await expect(page.getByRole('checkbox', { name: 'Только для тестовой среды' })).toBeChecked()
  await sessionControl(page, actors.catalog_global, 'expire_mfa')
  const staleMfa = await submit(page, 'Создать проект политики', policyPath, 'POST', 403)
  expect((await staleMfa.json()).error.code).toBe('ADMIN_REAUTH_REQUIRED')
  const dialog = page.getByRole('dialog', { name: 'Подтвердите доступ' })
  await dialog.getByLabel('Пароль', { exact: true }).fill(actors.catalog_global.password)
  await dialog.getByLabel('Код MFA', { exact: true }).fill(totp(actors.catalog_global.totp_secret))
  const reauthenticated = responseTo(page, auth + '/reauthenticate', 'POST')
  const resumed = responseTo(page, policyPath, 'POST')
  await dialog.getByRole('button', { name: 'Подтвердить', exact: true }).click()
  expect((await reauthenticated).status()).toBe(200)
  const created = await resumed
  expect(created.status()).toBe(201)
  const draftHeaders = await staleMfa.request().allHeaders()
  const retriedHeaders = await created.request().allHeaders()
  expect(Boolean(draftHeaders['idempotency-key'] && draftHeaders['idempotency-key'] === retriedHeaders['idempotency-key'])).toBe(true)
  expect(retriedHeaders['if-match']).toBe(draftHeaders['if-match'])
  const policy = await created.json()
  expect(policy).toMatchObject({ policy_version: 1, category_version: 2, replayed: false })
  await expect(page.getByText('Ожидает утверждения')).toBeVisible()
  await page.getByRole('button', { name: 'Подготовить утверждение', exact: true }).click()
  await page.getByRole('textbox', { name: 'Причина утверждения', exact: true }).fill('Утверждение синтетических условий для проверки этапа')
  const approval = await submit(page, 'Утвердить версию', `${policyPath}/${policy.policy_id}/approve`, 'POST', 200)
  expect(await approval.json()).toMatchObject({ policy_id: policy.policy_id, category_version: 3, replayed: false })
  expect((await approval.request().allHeaders())['if-match']).toBe('"2"')
  await expect(page.getByText('Версия 1 · Утверждена', { exact: true })).toBeVisible()
})

test('каталог: модерация предложения в своей области, 404 для чужой территории', async ({ page }) => {
  const { actors, catalog } = data()
  await login(page, actors.catalog_proposal_scoped, '/catalog/proposals')
  const visible = '/catalog/proposals/' + catalog.proposal_id
  const foreign = '/catalog/proposals/' + catalog.other_proposal_id
  await expect(page.locator(`a[href="${visible}"]`)).toBeVisible()
  await expect(page.locator(`a[href="${foreign}"]`)).toHaveCount(0)
  const hidden = responseTo(page, api + '/category-proposals/' + catalog.other_proposal_id, 'GET')
  await page.goto(foreign)
  expect((await hidden).status()).toBe(404)
  await expect(page.getByText('Запись недоступна или не найдена.', { exact: true })).toBeVisible()

  await page.goto(visible)
  const proposal = api + '/category-proposals/' + catalog.proposal_id
  const transition = proposal + '/transition'
  let accepted = 0
  let originalKey: string | undefined
  let originalVersion: string | undefined
  await page.route(`**${transition}`, async (route) => {
    const headers = await route.request().allHeaders()
    originalKey = headers['idempotency-key']
    originalVersion = headers['if-match']
    accepted = (await route.fetch()).status()
    await route.abort('timedout')
  }, { times: 1 })
  await page.getByRole('combobox', { name: 'Действие по предложению', exact: true }).selectOption('IN_REVIEW')
  await page.getByRole('textbox', { name: 'Причина решения', exact: true }).fill('Проверка предложения на тестовом стенде')
  let rereadStarted = false
  const waitForReread = new AbortController()
  await page.route((url) => url.pathname === proposal, async (route) => {
    if (accepted === 200 && !rereadStarted && !waitForReread.signal.aborted) {
      rereadStarted = true
      await new Promise<void>((resolve) => waitForReread.signal.addEventListener('abort', () => resolve(), { once: true }))
    }
    await route.continue()
  })
  try {
    await page.getByRole('button', { name: 'Подтвердить переход', exact: true }).click()
    await expect.poll(() => rereadStarted).toBe(true)
    await expect(page.getByRole('button', { name: 'Повторить ту же команду', exact: true })).toBeVisible()
    expect(accepted).toBe(200)
  } finally {
    waitForReread.abort()
  }
  await page.getByRole('link', { name: /К списку предложений/ }).click()
  await page.locator(`a[href="${visible}"]`).click()
  const replay = await submit(page, 'Повторить ту же команду', transition, 'POST', 200)
  expect(await replay.json()).toMatchObject({ to_status: 'IN_REVIEW' })
  const headers = await replay.request().allHeaders()
  expect(Boolean(originalKey && headers['idempotency-key'] === originalKey &&
    originalVersion && headers['if-match'] === originalVersion)).toBe(true)
  await page.getByRole('combobox', { name: 'Действие по предложению', exact: true }).selectOption('APPROVED')
  await page.getByRole('textbox', { name: 'Причина решения', exact: true }).fill('Концепция подходит для тестовой категории')
  const approved = await submit(page, 'Подтвердить переход', transition, 'POST', 200)
  expect(await approved.json()).toMatchObject({ to_status: 'APPROVED' })
  await expect(page.getByText('Одобрение идеи само по себе не публикует категорию и не назначает управляющего.', { exact: true })).toBeVisible()
})

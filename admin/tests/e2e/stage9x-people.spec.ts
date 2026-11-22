import { expect, test } from '@playwright/test'
import { cases, fixture, login, responseTo, reviewURL, scopeControl, sessionControl, totp } from './support'

type Actor = Parameters<typeof login>[1]
type Executor = { id: string; name: string; account_id: string; service_id: string }
type Review = { id: string; document_id: string }

function registryFixture() {
  return fixture() as unknown as {
    actors: { stage9x_reader?: Actor; stage9x_kyc_old?: Actor; stage9x_kyc_new?: Actor }
    executors: { visible: Executor; other_region: Executor }
    stage9x?: { people: { review: Review } }
  }
}

test('Stage 9x · реестр, имя, карточка услуг и запрет чужой области', async ({ page }) => {
  const { actors, executors } = registryFixture()
  const actor = actors.stage9x_reader
  test.skip(!actor, 'Requires the Stage 9x directory fixture.')
  if (!actor) return
  const { visible, other_region: foreign } = executors
  const executorEndpoint = '/api/v1/admin/executors/' + visible.id
  await login(page, actor, '/people/executors')
  const filter = page.getByLabel('Имя исполнителя', { exact: true })
  await filter.fill(visible.name)
  const search = responseTo(page, '/api/v1/admin/executors', 'GET')
  await page.getByRole('button', { name: 'Найти', exact: true }).click()
  const result = await search
  expect(result.status()).toBe(200)
  expect(new URL(result.url()).searchParams.get('display_name')).toBe(visible.name)
  expect((await result.json()).results.map((row: { id: string }) => row.id)).toContain(visible.id)
  const detail = responseTo(page, executorEndpoint, 'GET')
  const services = responseTo(page, executorEndpoint + '/services', 'GET')
  await page.getByRole('link', { name: visible.name, exact: true }).click()
  expect((await detail).status()).toBe(200)
  const servicePage = await services
  expect(servicePage.status()).toBe(200)
  expect((await servicePage.json()).results).toEqual(expect.arrayContaining([
    expect.objectContaining({ id: visible.service_id, currently_eligible: expect.any(Boolean) }),
  ]))

  const foreignRead = responseTo(page, '/api/v1/admin/executors/' + foreign.id, 'GET')
  await page.goto('/people/executors/' + foreign.id)
  expect((await foreignRead).status()).toBe(404)
  await expect(page.getByRole('heading', { name: foreign.name, exact: true })).toHaveCount(0)

  await page.getByRole('link', { name: 'Пользователи', exact: true }).click()
  await page.getByLabel('UUID учётной записи', { exact: true }).fill(visible.account_id)
  const account = responseTo(page, '/api/v1/admin/users/' + visible.account_id, 'GET')
  await page.getByRole('button', { name: 'Открыть', exact: true }).click()
  const accountResponse = await account
  expect(accountResponse.status()).toBe(200)
  expect(Object.keys(await accountResponse.json()).sort()).toEqual(['created_at', 'id', 'locale', 'status'])
  await expect(page.getByRole('heading', { name: 'Учётная запись', exact: true })).toBeVisible()
})

test('Stage 9x · переназначение осиротевшей KYC-проверки и история после MFA', async ({ browser }) => {
  const { actors, stage9x } = registryFixture()
  const review = stage9x?.people.review
  const before = actors.stage9x_kyc_old
  const incoming = actors.stage9x_kyc_new
  test.skip(!review || !before || !incoming, 'Requires the Stage 9x orphan KYC fixture.')
  if (!review || !before || !incoming) return
  const first = await browser.newPage()
  await login(first, before, reviewURL(review.id))
  const start = responseTo(first, `${cases}/${review.id}/start`, 'POST')
  await first.getByRole('button', { name: 'Начать проверку', exact: true }).click()
  expect((await start).status()).toBe(200)
  await first.close()
  scopeControl(before, 'revoke_scope')
  const next = await browser.newPage()
  try {
    await login(next, incoming, reviewURL(review.id), -1)
    await expect(next.getByRole('heading', { name: 'Принять проверку', exact: true })).toBeVisible()
    await sessionControl(next, incoming, 'expire_mfa')
    await next.getByLabel('Основание переназначения', { exact: true }).fill('Синтетическая проверка смены полномочий')
    await next.getByRole('button', { name: 'Проверить переназначение', exact: true }).click()
    const denied = responseTo(next, `${cases}/${review.id}/reassign`, 'POST')
    await next.getByRole('button', { name: 'Подтвердить переназначение', exact: true }).click()
    const blocked = await denied
    expect(blocked.status()).toBe(403)
    expect((await blocked.json()).error.code).toBe('ADMIN_REAUTH_REQUIRED')
    const mfa = next.getByRole('dialog', { name: 'Подтвердите доступ' })
    await mfa.getByLabel('Пароль', { exact: true }).fill(incoming.password)
    await mfa.getByLabel('Код MFA', { exact: true }).fill(totp(incoming.totp_secret))
    const reassigned = responseTo(next, `${cases}/${review.id}/reassign`, 'POST')
    await mfa.getByRole('button', { name: 'Подтвердить', exact: true }).click()
    const accepted = await reassigned
    expect(accepted.status()).toBe(200)
    expect((await accepted.request().allHeaders())['if-match']).toBe((await blocked.request().allHeaders())['if-match'])
    const history = responseTo(next, `${cases}/${review.id}/history`, 'GET')
    await next.getByRole('button', { name: 'Показать историю', exact: true }).click()
    const timeline = await history
    expect(timeline.status()).toBe(200)
    expect((await timeline.json()).results).toEqual(expect.arrayContaining([
      expect.objectContaining({ command: 'reassign', staff_actor_id: incoming.id }),
    ]))
    await expect(next.getByText('Ответственный назначен заново', { exact: true })).toBeVisible()
  } finally {
    await next.close()
    scopeControl(before, 'restore_scope')
  }
})

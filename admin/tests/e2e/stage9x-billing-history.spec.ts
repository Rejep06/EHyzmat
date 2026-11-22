import { expect, test } from '@playwright/test'
import { fixture, login, responseTo } from './support'

type Base = ReturnType<typeof fixture>
type BillingFixture = Base & {
  actors: { catalog_owner: Base['actors']['reviewer'] }
  stage9x: { billing: { policy_id: string; user_id: string; trial_id: string; paid_id: string; notice_id: string } }
}

test('Stage 9x · commercial blockers, audited access history, notice status and Jobs policy history', async ({ page }) => {
  const fixtureData = fixture() as Base & Partial<BillingFixture>
  test.skip(!fixtureData.stage9x?.billing, 'Requires the isolated Stage 9x billing fixture.')
  const { actors, stage9x: { billing } } = fixtureData as BillingFixture
  const billingApi = '/api/v1/admin/billing'
  await login(page, actors.catalog_owner, '/billing/policies/' + billing.policy_id)
  const readiness = responseTo(page, billingApi + '/policies/' + billing.policy_id + '/commercial-readiness', 'GET')
  await page.getByRole('button', { name: 'Открыть защищённые данные', exact: true }).click()
  const verified = await readiness
  expect(verified.status()).toBe(200)
  const readinessResult = await verified.json()
  expect(readinessResult.commands.every((item: { allowed: boolean }) => !item.allowed)).toBe(true)
  await expect(page.getByRole('heading', { name: 'Готовность коммерческих функций', exact: true })).toBeVisible()
  await expect(page.getByRole('cell', { name: 'Заблокировано', exact: true })).toHaveCount(6)

  const history = '/billing/history?' + new URLSearchParams({ user_id: billing.user_id, source: 'TRIAL' })
  await page.goto(history)
  await page.getByRole('combobox', { name: 'Зачем открыть запись?', exact: true }).selectOption('Billing records review')
  const trialFetch = responseTo(page, billingApi + '/users/' + billing.user_id + '/access-periods', 'GET')
  await page.getByRole('button', { name: 'Открыть', exact: true }).click()
  const trial = await trialFetch
  expect(trial.status()).toBe(200)
  expect((await trial.request().allHeaders())['x-access-reason']).toBe('Billing records review')
  expect((await trial.json()).results[0]).toMatchObject({ id: billing.trial_id, source: 'TRIAL', synthetic: false })
  await expect(page.getByRole('cell', { name: 'Текущий интервал', exact: true })).toBeVisible()

  await page.getByRole('combobox', { name: 'Раздел истории', exact: true }).selectOption('notices')
  await page.getByRole('button', { name: 'Выбрать историю', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Уведомления о переходе', exact: true })).toBeVisible()
  await page.getByRole('combobox', { name: 'Зачем открыть запись?', exact: true }).selectOption('Billing records review')
  const noticeFetch = responseTo(page, billingApi + '/users/' + billing.user_id + '/transition-notices', 'GET')
  await page.getByRole('button', { name: 'Открыть', exact: true }).click()
  const notice = await noticeFetch
  expect(notice.status()).toBe(200)
  expect((await notice.json()).results[0]).toMatchObject({ id: billing.notice_id, state: 'LEGACY_UNTRACKED', external_delivery_verified: false })
  await expect(page.getByRole('cell', { name: 'Не подтверждена', exact: true })).toBeVisible()

  await page.getByRole('link', { name: 'Монетизация вакансий', exact: true }).click()
  const jobs = responseTo(page, billingApi + '/job-board-policy/history', 'GET')
  await page.getByRole('button', { name: 'Открыть защищённые данные', exact: true }).click()
  const historyResponse = await jobs
  expect(historyResponse.status()).toBe(200)
  expect((await historyResponse.json()).results).toEqual([
    { version: 1, job_paid_postings_enforced: false, job_paid_promotions_enabled: false },
  ])
  await expect(page.getByRole('heading', { name: 'Сохранённые версии политики вакансий', exact: true })).toBeVisible()
})

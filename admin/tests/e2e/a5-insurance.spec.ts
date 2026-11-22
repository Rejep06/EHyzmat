import { mkdirSync } from 'node:fs'
import { join } from 'node:path'
import { expect, test, type Page } from '@playwright/test'
import { auth, fixture, login, responseTo, sessionControl, totp } from './support'

type InsuranceFixture = ReturnType<typeof fixture> & {
  actors: Record<'insurance_operator' | 'insurance_reader' | 'insurance_outside' | 'insurance_appeal_reviewer', Parameters<typeof login>[1]>
  insurance: {
    claim_id: string
    other_claim_id: string
    appeal_claim_id: string
    appeal_evidence_id: string
    evidence_id: string
    order_id: string
    policy_id: string
    order_version: number
    terms_version: number
    policy_import: Record<string, string | number>
    coverage_import_times: { risk_starts_at: string; risk_ends_at: string }
  }
}

const api = '/api/v1/admin/insurance'
const base = '/insurance'
const testWrites = process.env.VITE_HYZMAT_INSURANCE_TEST_WRITES === '1'
const purpose = 'CASE_REVIEW'
const purposeNote = 'Проверка тестового страхового случая · ýörite'
const actionForm = (page: Page) => page.locator('.insurance-fields')
const confirm = (page: Page) => page.getByRole('button', { name: 'Подтвердить запись', exact: true })

function data() {
  const seed = fixture() as InsuranceFixture
  test.skip(!seed.insurance, 'Run against a fresh local A5–A6 insurance fixture.')
  return seed
}

function ashgabatDate(date: number | string) {
  return new Date(new Date(date).getTime() + 5 * 60 * 60 * 1000).toISOString().slice(0, 19)
}

async function openClaim(page: Page, id: string) {
  await page.getByRole('combobox', { name: 'Основание доступа' }).selectOption(purpose)
  await page.getByLabel('Краткая причина просмотра').fill(purposeNote)
  const response = responseTo(page, `${api}/claims/${id}`, 'POST')
  await page.getByRole('button', { name: 'Открыть заявление', exact: true }).click()
  return response
}

async function commit(page: Page, endpoint: string) {
  await page.getByRole('button', { name: 'Проверить запись', exact: true }).click()
  const result = responseTo(page, endpoint, 'POST')
  await confirm(page).click()
  return result
}

test('страхование · область, основание, просроченная MFA и закрытие конфиденциальной карточки', async ({ page }) => {
  const { actors, insurance } = data()
  const actor = actors.insurance_reader
  await login(page, actor, `${base}/claims`, -1)
  await expect(page.getByText('Оформление новых полисов выключено.', { exact: false })).toBeVisible()
  await expect(page.getByRole('link', { name: insurance.claim_id, exact: true })).toBeVisible()
  await expect(page.getByRole('link', { name: insurance.other_claim_id, exact: true })).toHaveCount(0)
  await page.getByRole('link', { name: insurance.claim_id, exact: true }).click()
  await expect(page.getByText('изолированное заявление для проверки API', { exact: false })).toHaveCount(0)

  await sessionControl(page, actor, 'expire_mfa')
  const blocked = await openClaim(page, insurance.claim_id)
  expect(blocked.status()).toBe(403)
  expect((await blocked.json()).error.code).toBe('ADMIN_REAUTH_REQUIRED')
  const dialog = page.getByRole('dialog', { name: 'Подтвердите доступ' })
  await dialog.getByLabel('Пароль', { exact: true }).fill(actor.password)
  await dialog.getByLabel('Код MFA', { exact: true }).fill(totp(actor.totp_secret))
  const mfa = responseTo(page, `${auth}/reauthenticate`, 'POST')
  const opened = responseTo(page, `${api}/claims/${insurance.claim_id}`, 'POST')
  await dialog.getByRole('button', { name: 'Подтвердить', exact: true }).click()
  expect((await mfa).status()).toBe(200)
  const detail = await opened
  expect(detail.status()).toBe(200)
  expect(detail.request().postDataJSON()).toEqual({ purpose, reason: purposeNote })
  expect(detail.headers()['cache-control']).toBe('no-store')
  await expect(page.getByText('изолированное заявление для проверки API', { exact: false })).toBeVisible()
  await page.evaluate(() => window.dispatchEvent(new Event('focus')))
  await expect(page.getByText('изолированное заявление для проверки API', { exact: false })).toHaveCount(0)

  await page.goto(`${base}/claims/${insurance.other_claim_id}`)
  expect((await openClaim(page, insurance.other_claim_id)).status()).toBe(404)
  await expect(page.getByText('изолированное заявление для проверки API', { exact: false })).toHaveCount(0)

  await page.goto(`${base}/policies`)
  const registryReason = 'Reconcile documented insurance records'
  await page.getByLabel('Зачем открыть запись?').selectOption(registryReason)
  const policies = responseTo(page, `${api}/policies`, 'GET')
  await page.getByRole('button', { name: 'Открыть', exact: true }).click()
  const scopedPolicies = await policies
  expect(scopedPolicies.status()).toBe(200)
  expect(scopedPolicies.headers()['cache-control']).toBe('private, no-store')
  const entries = (await scopedPolicies.json()).results as { id: string }[]
  expect(entries.some((row) => row.id === insurance.policy_id)).toBe(true)
  await page.locator(`a[href*="selected=${insurance.policy_id}"]`).click()
  await page.getByRole('textbox', { name: 'Зачем открыть запись?' }).fill('Сверка подтверждения полиса · ýörite')
  const policy = responseTo(page, `${api}/policies/${insurance.policy_id}`, 'POST')
  await page.getByRole('button', { name: 'Открыть', exact: true }).click()
  const scopedPolicy = await policy
  expect(scopedPolicy.status()).toBe(200)
  expect((await scopedPolicy.json()).external_reference_masked).toBe('••••')
  await expect(page.getByText('Документально подтверждено', { exact: true })).toBeVisible()

  await page.goto(`${base}/coverage?order=${insurance.order_id}`)
  await page.getByLabel('Зачем открыть запись?').selectOption(registryReason)
  const coverage = responseTo(page, `${api}/orders/${insurance.order_id}/coverage`, 'GET')
  await page.getByRole('button', { name: 'Открыть', exact: true }).click()
  const result = await coverage
  expect(result.status()).toBe(200)
  expect(result.headers()['etag']).toBe(`"${insurance.order_version}"`)
  expect((await result.json()).ready_for_new_insurance).toBe(false)
})

test('страхование · исторический полис и покрытие, решение и отдельная внешняя выплата', async ({ page }) => {
  test.skip(!testWrites, 'Writer tests require explicit Vite loopback test opt-in.')
  const { actors, insurance } = data()
  const orderId = insurance.order_id
  const claimId = insurance.claim_id
  await login(page, actors.insurance_operator, `${base}/policies`)
  await expect(page.getByText('Изолированный тестовый режим')).toBeVisible()

  for (const [key, value] of Object.entries(insurance.policy_import)) {
    const field = actionForm(page).locator(`[name="${key}"]`)
    await field.fill(key.endsWith('_at') ? ashgabatDate(String(value)) : String(value))
  }
  const policyResponse = await commit(page, `${api}/policy-confirmations`)
  expect(policyResponse.status()).toBe(201)
  const policy = await policyResponse.json() as { id: string }

  await page.goto(`${base}/coverage`)
  const input = {
    order_id: orderId, order_version: insurance.order_version,
    policy_id: policy.id, terms_version: insurance.terms_version, evidence_id: insurance.evidence_id,
    reason: 'Изолированное тестовое подтверждение покрытия',
    ...insurance.coverage_import_times,
  }
  for (const [key, value] of Object.entries(input)) {
    await actionForm(page).locator(`[name="${key}"]`).fill(key.endsWith('_at') ? ashgabatDate(String(value)) : String(value))
  }
  const coverage = await commit(page, `${api}/orders/${orderId}/coverage`)
  expect(coverage.status()).toBe(201)
  expect(await coverage.request().headerValue('if-match')).toBe(`"${insurance.order_version}"`)
  expect((await coverage.json()).state).toBe('HISTORICAL')

  await page.goto(`${base}/claims/${claimId}`)
  expect((await openClaim(page, claimId)).status()).toBe(200)
  const operations = [
    ['referral', 'REFERRED', { external_reference: 'A5-UI-FIXTURE-REFERRAL', referred_at: ashgabatDate(Date.now() - 180_000) }],
    ['decision', 'APPROVED', { decision_reference: 'A5-UI-FIXTURE-DECISION', approved: 'true', decided_at: ashgabatDate(Date.now() - 120_000) }],
    ['payout', 'PAID', { external_reference: 'A5-UI-FIXTURE-EXTERNAL-PAYOUT', amount_minor: '1230', paid_at: ashgabatDate(Date.now() - 60_000) }],
  ] as const
  for (const [operation, next, specific] of operations) {
    const values = { ...specific, evidence_id: insurance.evidence_id, reason: 'Документ изолированной синтетической проверки' }
    for (const [key, value] of Object.entries(values)) {
      const field = actionForm(page).locator(`[name="${key}"]`)
      if (key === 'approved') await field.selectOption(value)
      else await field.fill(value)
    }
    const response = await commit(page, `${api}/claims/${claimId}/${operation}`)
    expect(response.status()).toBe(200)
    expect(Boolean(await response.request().headerValue('if-match'))).toBe(true)
    expect(Boolean(await response.request().headerValue('idempotency-key'))).toBe(true)
    expect((await response.json()).status).toBe(next)
    if (operation === 'decision') {
      await expect(page.getByRole('heading', { name: 'Страховщик одобрил заявление', exact: true })).toBeVisible()
      await expect(page.getByText('Подтверждение внешней выплаты отсутствует.', { exact: true })).toBeVisible()
    }
  }
  await expect(page.getByRole('heading', { name: 'Внешняя выплата подтверждена', exact: true })).toBeVisible()
  await expect(page.getByText('12,30 TMT', { exact: true })).toBeVisible()
  const screenshotDir = process.env.HYZMAT_E2E_SCREENSHOTS
  if (screenshotDir) {
    mkdirSync(screenshotDir, { recursive: true })
    await page.screenshot({
      path: join(screenshotDir, 'a5-insurance.png'),
      animations: 'disabled',
      mask: [page.locator('.insurance-claim-detail .op-facts dd, .insurance-claim-detail .op-private-text, .insurance-trail p')],
      maskColor: '#e3eeeb',
    })
  }
})

test('страхование · апелляция и независимое внешнее решение', async ({ page }) => {
  test.skip(!testWrites, 'Writer tests require explicit Vite loopback test opt-in.')
  const { actors, insurance } = data()
  const claimId = insurance.appeal_claim_id
  await login(page, actors.insurance_appeal_reviewer, `${base}/claims/${claimId}`)
  expect((await openClaim(page, claimId)).status()).toBe(200)
  await expect(page.getByRole('heading', { name: 'Апелляция подана', exact: true })).toBeVisible()
  await actionForm(page).locator('[name="evidence_id"]').fill(insurance.appeal_evidence_id)
  await actionForm(page).locator('[name="external_reference"]').fill('A5-UI-FIXTURE-APPEAL-REFERRAL')
  await actionForm(page).locator('[name="referred_at"]').fill(ashgabatDate(Date.now()))
  await actionForm(page).locator('[name="reason"]').fill('Изолированная передача учебной апелляции')
  const referred = await commit(page, `${api}/claims/${claimId}/referral`)
  expect(referred.status()).toBe(200)
  expect((await referred.json()).status).toBe('APPEAL_REFERRED')
  await actionForm(page).locator('[name="evidence_id"]').fill(insurance.appeal_evidence_id)
  await actionForm(page).locator('[name="decision_reference"]').fill('A5-UI-FIXTURE-APPEAL-DECISION')
  await actionForm(page).locator('[name="approved"]').selectOption('true')
  await actionForm(page).locator('[name="decided_at"]').fill(ashgabatDate(Date.now()))
  await actionForm(page).locator('[name="reason"]').fill('Документированное решение независимого сотрудника')
  const decided = await commit(page, `${api}/claims/${claimId}/decision`)
  expect(decided.status()).toBe(200)
  expect((await decided.json()).status).toBe('APPROVED')
  await expect(page.getByText('Первичное решение', { exact: true })).toBeVisible()
  await expect(page.getByText('Решение по апелляции', { exact: true })).toBeVisible()
  await expect(page.getByText('Подтверждение внешней выплаты отсутствует.', { exact: true })).toBeVisible()
})

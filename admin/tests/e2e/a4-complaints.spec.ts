import { expect, test, type Page } from '@playwright/test'
import { fixture, login, responseTo, sessionControl, totp } from './support'

type Actor = Parameters<typeof login>[1]
type Case = { id: string; evidence_id: string | null }

function supportFixture() {
  return fixture() as unknown as {
    actors: Record<'support' | 'support_secondary' | 'support_arbiter' | 'support_other', Actor>
    complaints?: Record<'safety' | 'unassigned' | 'other_region', Case>
  }
}

const endpoint = '/api/v1/admin/complaints'
const openCase = (id: string) => '/complaints/' + id

async function openMaterial(page: Page) {
  await page.locator('#complaint-access').selectOption('CASE_REVIEW')
  await page.locator('#complaint-access-reason').fill('Рассмотрение учебного дела · ýörite')
  await page.getByRole('button', { name: 'Открыть материалы обращения', exact: true }).click()
}

async function submitAction(page: Page, action: string, note?: string) {
  await page.getByRole('combobox', { name: 'Действие', exact: true }).selectOption(action)
  await page.getByLabel('Служебное основание действия').fill('Проверка учебного обращения')
  if (note) await page.getByLabel('Сообщение для сторон').fill(note)
  await page.getByRole('button', { name: 'Проверить действие', exact: true }).click()
  await page.getByRole('button', { name: 'Подтвердить действие', exact: true }).click()
}

test('A4: приоритет безопасности, область, MFA, история, доказательство и правовое удержание', async ({ page }) => {
  const { actors, complaints } = supportFixture()
  test.skip(!complaints, 'A4 scenarios require the dedicated Stage 9 extended fixture.')
  if (!complaints || !complaints.safety.evidence_id || !complaints.other_region.evidence_id) {
    throw new Error('A4 fixture is missing synthetic evidence.')
  }
  const { safety, other_region } = complaints
  const actor = actors.support
  const fileBase = `${endpoint}/${safety.id}/evidence/${safety.evidence_id}`
  await login(page, actor, '/complaints', -1)
  await expect(page.getByRole('heading', { name: 'Обращения и безопасность' })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Безопасность', exact: true })).toHaveAttribute('aria-pressed', 'true')
  await expect(page.locator(`a[href="${openCase(other_region.id)}"]`)).toHaveCount(0)
  const other = await page.evaluate(async ({ url, foreignComplaint, foreignEvidence }) => {
    const response = await fetch(`${url}/${foreignComplaint}/evidence/${foreignEvidence}/content`, {
      credentials: 'same-origin',
      headers: { 'X-Access-Reason': 'Verify evidence for assigned complaint' },
    })
    return response.status
  }, { url: endpoint, foreignComplaint: other_region.id, foreignEvidence: other_region.evidence_id })
  expect(other).toBe(404)
  await page.locator(`a[href="${openCase(safety.id)}"]`).click()
  await expect(page.getByRole('heading', { name: 'Карточка обращения' })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Материалы обращения' })).toHaveCount(0)
  await sessionControl(page, actor, 'expire_mfa')
  const denied = responseTo(page, `${endpoint}/${safety.id}`, 'POST')
  await openMaterial(page)
  const denial = await denied
  expect(denial.status()).toBe(403)
  expect((await denial.json()).error.code).toBe('ADMIN_REAUTH_REQUIRED')
  const mfa = page.getByRole('dialog', { name: 'Подтвердите доступ' })
  await expect(mfa).toBeVisible()
  await mfa.getByLabel('Пароль', { exact: true }).fill(actor.password)
  await mfa.getByLabel('Код MFA', { exact: true }).fill(totp(actor.totp_secret))
  const challenge = responseTo(page, '/api/v1/admin/auth/reauthenticate', 'POST')
  await mfa.getByRole('button', { name: 'Подтвердить', exact: true }).click()
  expect((await challenge).status()).toBe(200)
  await expect(page.getByRole('heading', { name: 'Материалы обращения' })).toBeVisible()

  const history = responseTo(page, `${endpoint}/${safety.id}/history`, 'POST')
  await page.getByRole('button', { name: 'Загрузить историю', exact: true }).click()
  const historyResponse = await history
  expect(historyResponse.status()).toBe(200)
  expect(historyResponse.request().postDataJSON()).toEqual({ purpose: 'CASE_REVIEW', reason: 'Рассмотрение учебного дела · ýörite' })
  expect((await historyResponse.json()).results.length).toBeGreaterThan(0)

  const statements = responseTo(page, `${endpoint}/${safety.id}/statements`, 'POST')
  await page.getByRole('button', { name: 'Открыть объяснения сторон', exact: true }).click()
  const statementsResponse = await statements
  expect(statementsResponse.status()).toBe(200)
  expect(statementsResponse.headers()['cache-control']).toContain('no-store')
  expect((await statementsResponse.json()).results).toContainEqual(expect.objectContaining({
    side: 'REPORTER', body: 'Учебное заявление участника · ýörite',
  }))
  const statementSection = page.getByRole('heading', { name: 'Объяснения сторон', exact: true }).locator('..')
  await expect(statementSection.getByText('Учебное заявление участника · ýörite', { exact: true })).toBeVisible()
  await statementSection.getByRole('button', { name: 'Закрыть объяснения', exact: true }).click()

  await page.locator('#evidence-access').selectOption('SAFETY_REVIEW')
  await page.locator('#evidence-access-reason').fill('Проверка безопасности · ýörite')
  const evidence = responseTo(page, `${endpoint}/${safety.id}/evidence`, 'POST')
  await page.getByRole('button', { name: 'Проверить доступ к доказательствам', exact: true }).click()
  const evidenceResponse = await evidence
  expect(evidenceResponse.status()).toBe(200)
  expect(evidenceResponse.request().postDataJSON()).toEqual({ purpose: 'SAFETY_REVIEW', reason: 'Проверка безопасности · ýörite' })
  await page.getByRole('button', { name: 'Открыть доказательство', exact: true }).click()
  const content = responseTo(page, `${fileBase}/content`, 'POST')
  await page.getByRole('button', { name: 'Загрузить для просмотра', exact: true }).click()
  const contentResponse = await content
  expect(contentResponse.status()).toBe(200)
  expect(contentResponse.headers()['content-type']).toBe('image/png')
  expect(contentResponse.headers()['cache-control']).toContain('no-store')
  expect(contentResponse.request().postDataJSON()).toEqual({ purpose: 'SAFETY_REVIEW', reason: 'Проверка безопасности · ýörite' })
  await expect(page.getByAltText('Доказательство по обращению', { exact: true })).toBeVisible()

  const downloadPromise = page.waitForEvent('download')
  const downloadRequest = responseTo(page, `${fileBase}/content`, 'POST')
  await page.getByRole('button', { name: 'Скачать доказательство', exact: true }).click()
  expect((await downloadRequest).status()).toBe(200)
  const download = await downloadPromise
  expect(download.suggestedFilename().endsWith('.png')).toBe(true)
  await download.delete()
  const closeButton = page.getByRole('button', { name: 'Закрыть файл', exact: true })
  if (await closeButton.isVisible()) await closeButton.click()

  await page.getByRole('button', { name: 'Правовое удержание', exact: true }).click()
  await page.getByLabel('Служебная цель удержания').selectOption('Assess legal hold for assigned complaint evidence')
  const day = new Date(Date.now() + 48 * 60 * 60 * 1000).toISOString().slice(0, 16)
  await page.getByLabel('Удерживать до · Ашхабад', { exact: true }).fill(day)
  await page.getByRole('button', { name: 'Проверить удержание', exact: true }).click()
  const set = responseTo(page, `${fileBase}/hold`, 'PUT')
  await page.getByRole('button', { name: 'Подтвердить удержание', exact: true }).click()
  const setResponse = await set
  expect(setResponse.status()).toBe(200)
  const held = await setResponse.json() as { version: number; hold_until: string }
  expect(Date.parse(held.hold_until)).toBeGreaterThan(Date.now())

  await page.getByRole('button', { name: 'Правовое удержание', exact: true }).click()
  await page.getByLabel('Служебная цель удержания').selectOption('Assess legal hold for assigned complaint evidence')
  await page.getByLabel('Снять действующее удержание', { exact: true }).check()
  await page.getByRole('button', { name: 'Проверить удержание', exact: true }).click()
  const released = responseTo(page, `${fileBase}/hold`, 'PUT')
  await page.getByRole('button', { name: 'Подтвердить удержание', exact: true }).click()
  const releaseResponse = await released
  expect(releaseResponse.status()).toBe(200)
  expect((await releaseResponse.request().allHeaders())['if-match']).toBe(`"${held.version}"`)
  expect((await releaseResponse.json()).hold_until).toBeNull()
})

test('A4: назначение, объяснения и повтор команды по исходному ключу', async ({ page }) => {
  const { actors, complaints } = supportFixture()
  test.skip(!complaints, 'A4 scenarios require the dedicated Stage 9 extended fixture.')
  if (!complaints) throw new Error('A4 fixture is missing support cases.')
  const id = complaints.unassigned.id
  const actionEndpoint = `${endpoint}/${id}/actions`
  await login(page, actors.support_secondary, '/complaints')
  await page.getByRole('button', { name: 'Все приоритеты', exact: true }).click()
  await expect(page).toHaveURL(/priority=ALL/)
  await expect(page.getByRole('button', { name: 'Все приоритеты', exact: true })).toHaveAttribute('aria-pressed', 'true')
  const assignee = page.getByRole('combobox', { name: 'Ответственный', exact: true })
  await expect(assignee).toHaveValue('')
  const branch = (value?: string) => page.waitForResponse((response) => {
    const url = new URL(response.url())
    return url.pathname === endpoint && (value === undefined
      ? !url.searchParams.has('assigned_to_me') : url.searchParams.get('assigned_to_me') === value)
  })
  let filtered = branch('true')
  await assignee.selectOption('true')
  await page.getByRole('button', { name: 'Применить', exact: true }).click()
  expect((await filtered).status()).toBe(200)
  filtered = branch()
  await assignee.selectOption('')
  await page.getByRole('button', { name: 'Применить', exact: true }).click()
  expect((await filtered).status()).toBe(200)
  filtered = branch('false')
  await assignee.selectOption('false')
  await expect(assignee).toHaveValue('false')
  await page.getByRole('button', { name: 'Применить', exact: true }).click()
  expect((await filtered).status()).toBe(200)
  await expect(page).toHaveURL(/assigned_to_me=false/)
  const state = responseTo(page, `${endpoint}/${id}/action-state`, 'GET')
  await page.locator(`a[href^="${openCase(id)}?"]`).click()
  const serverChoices = await state
  expect(serverChoices.status()).toBe(200)
  expect((await serverChoices.json()).available_actions).toContainEqual(expect.objectContaining({ command: 'ASSIGN', allowed: true }))
  await page.getByLabel('Служебное основание действия').fill('Синтетический подбор кандидатов · ýörite')
  const candidates = responseTo(page, `${endpoint}/${id}/assignment-candidates`, 'POST')
  await page.getByRole('button', { name: 'Загрузить кандидатов', exact: true }).click()
  const eligible = await candidates
  expect(eligible.status()).toBe(200)
  expect(eligible.request().postDataJSON()).toEqual({ purpose: 'CASE_REVIEW', reason: 'Синтетический подбор кандидатов · ýörite' })
  expect((await eligible.json()).results).toContainEqual({ id: actors.support.id })
  await expect(page.getByRole('combobox', { name: 'Ответственный сотрудник', exact: true }).locator(`option[value="${actors.support.id}"]`)).toHaveCount(1)
  const assigned = responseTo(page, actionEndpoint, 'POST')
  await submitAction(page, 'ASSIGN')
  expect((await assigned).status()).toBe(200)
  await openMaterial(page)
  await expect(page.getByRole('heading', { name: 'Материалы обращения' })).toBeVisible()
  const statements = responseTo(page, `${endpoint}/${id}/statements`, 'POST')
  await page.getByRole('button', { name: 'Открыть объяснения сторон', exact: true }).click()
  expect([403, 404]).toContain((await statements).status())

  let sent: { version?: string; key?: string; status: number } | undefined
  await page.route(`**${actionEndpoint}`, async (route) => {
    const request = await route.request().allHeaders()
    sent = { version: request['if-match'], key: request['idempotency-key'], status: (await route.fetch()).status() }
    await route.abort('timedout')
  }, { times: 1 })
  await submitAction(page, 'REQUEST_STATEMENTS', 'Просим стороны прислать пояснения.')
  const retry = page.getByRole('button', { name: 'Проверить и повторить команду', exact: true })
  await expect(retry).toBeVisible()
  expect(sent?.status).toBe(200)
  const replay = responseTo(page, actionEndpoint, 'POST')
  await retry.click()
  const receipt = await replay
  expect(receipt.status()).toBe(200)
  expect((await receipt.json()).replayed).toBe(true)
  const repeated = await receipt.request().allHeaders()
  expect(repeated['if-match']).toBe(sent?.version)
  expect(repeated['idempotency-key']).toBe(sent?.key)
  await expect(page.getByText('Ожидаются объяснения', { exact: true }).first()).toBeVisible()
})

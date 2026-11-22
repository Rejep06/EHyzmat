import { expect, test } from '@playwright/test'
import { fixture, login, responseTo } from './support'

type Actor = ReturnType<typeof fixture>['actors']['reviewer']
type SafetyFixture = {
  actors: Record<'support_http' | 'support_http_appeal' | 'support_dashboard', Actor>
  complaints: Record<'http_safety' | 'safety', { id: string; evidence_id: string }>
  support: { restriction_id: string; appeal_id: string; review_id: string }
}

const readFixture = () => fixture() as unknown as SafetyFixture

test('меру выдают по версии назначенного дела и затем отзывают с причиной', async ({ page }) => {
  const data = readFixture()
  const complaint = data.complaints.http_safety
  await login(page, data.actors.support_http, '/restrictions/new')
  await page.getByLabel('ID жалобы', { exact: true }).fill(complaint.id)
  await page.getByRole('button', { name: 'Выбрать дело' }).click()
  const accessReason = 'Проверить дело · ýörite'
  await page.getByRole('textbox', { name: 'Служебная причина просмотра' }).fill(accessReason)
  const openedCase = responseTo(page, `/api/v1/admin/complaints/${complaint.id}`, 'POST')
  await page.getByRole('button', { name: 'Открыть дело для оценки меры' }).click()
  const caseAccess = await openedCase
  expect(caseAccess.status()).toBe(200)
  expect(caseAccess.request().postDataJSON()).toEqual({ purpose: 'SAFETY_REVIEW', reason: accessReason })
  await page.getByRole('combobox', { name: 'Подтверждающий материал' }).selectOption(complaint.evidence_id)
  const expiry = new Date(Date.now() + (24 + 5) * 3600_000).toISOString().slice(0, 16)
  await page.getByLabel('Окончание · Ашхабад').fill(expiry)
  await page.getByRole('textbox', { name: 'Причина для пользователя' }).fill('Синтетическое основание предупреждения')
  const preview = responseTo(page, `/api/v1/admin/complaints/${complaint.id}/restriction-preview`, 'POST')
  await page.getByRole('button', { name: 'Оценить последствия', exact: true }).click()
  const impact = await preview
  expect(impact.status()).toBe(200)
  expect(await impact.json()).toMatchObject({ sanction: 'WARNING', required_evidence: true })
  await expect(page.getByRole('heading', { name: 'Последствия меры' })).toBeVisible()
  await page.getByRole('checkbox', { name: 'Подтверждаю решение и его последствия.' }).check()
  const issuance = responseTo(page, '/api/v1/admin/restrictions', 'POST')
  await page.getByRole('button', { name: 'Отправить решение', exact: true }).click()
  const issued = await issuance
  expect(issued.status()).toBe(201)
  expect((await issued.request().allHeaders())['if-match']).toMatch(/^"\d+"$/)
  const created = await issued.json() as { id: string; case_id: string; sanction: string }
  expect(created).toMatchObject({ case_id: complaint.id, sanction: 'WARNING' })
  await page.getByRole('link', { name: 'Открыть созданное ограничение' }).click()
  await page.getByRole('textbox', { name: 'Причина отзыва', exact: true }).fill('Повторное рассмотрение тестовой меры')
  await page.getByRole('checkbox', { name: 'Подтверждаю решение и его последствия.' }).check()
  const revocation = responseTo(page, `/api/v1/admin/restrictions/${created.id}/revoke`, 'POST')
  await page.getByRole('button', { name: 'Отозвать', exact: true }).click()
  expect((await revocation).status()).toBe(200)
  await expect(page.getByRole('heading', { name: 'Отозвать ограничение' })).toHaveCount(0)
})

test('независимый сотрудник рассматривает апелляцию и модерирует отзыв', async ({ page }) => {
  const data = readFixture()
  const id = data.support.appeal_id
  await login(page, data.actors.support_http_appeal, `/restriction-appeals/${id}`)
  const accessReason = 'Независимая проверка · ýörite'
  await page.getByRole('textbox', { name: 'Служебная причина просмотра' }).fill(accessReason)
  const openedAppeal = responseTo(page, `/api/v1/admin/restriction-appeals/${id}/read`, 'POST')
  await page.getByRole('button', { name: 'Открыть заявление для пересмотра' }).click()
  const appealAccess = await openedAppeal
  expect(appealAccess.status()).toBe(200)
  expect(appealAccess.request().postDataJSON()).toEqual({ purpose: 'APPEAL_REVIEW', reason: accessReason })
  await expect(page.getByRole('heading', { name: 'Заявление и решение' })).toBeVisible()
  const form = page.locator('form').filter({ has: page.getByRole('textbox', { name: 'Причина для аудита' }) })
  await form.getByRole('textbox', { name: 'Причина для аудита' }).fill('Синтетический независимый пересмотр')
  await form.getByRole('checkbox').check()
  const endpoint = `/api/v1/admin/restriction-appeals/${id}`
  const opened = responseTo(page, endpoint, 'POST')
  await form.getByRole('button', { name: 'Начать пересмотр' }).click()
  expect((await opened).status()).toBe(200)
  await page.getByLabel('Служебная цель доступа').selectOption('Review pending complaint appeal')
  await page.getByRole('button', { name: 'Открыть доказательство по апелляции' }).click()
  const proof = data.complaints.safety
  const read = responseTo(page, `/api/v1/admin/complaints/${proof.id}/evidence/${proof.evidence_id}/content`, 'GET')
  await page.getByRole('button', { name: 'Загрузить для просмотра' }).click()
  expect((await read).status()).toBe(200)
  await expect(page.getByAltText('Доказательство по обращению')).toBeVisible()
  await page.getByRole('button', { name: 'Закрыть файл' }).click()
  await form.getByRole('combobox', { name: 'Решение' }).selectOption('UPHOLD_APPEAL')
  await form.getByRole('textbox', { name: 'Причина для аудита' }).fill('Подтверждена отмена синтетической меры')
  await form.getByRole('checkbox').check()
  const resolved = responseTo(page, endpoint, 'POST')
  await form.getByRole('button', { name: 'Отправить решение' }).click()
  const result = await resolved
  expect(result.status()).toBe(200)
  expect((await result.json() as { status: string }).status).toBe('UPHELD')

  await page.goto('/reviews?text_state=PENDING')
  await page.getByRole('button', { name: 'Загрузить отзывы' }).click()
  await page.getByRole('button', { name: 'Модерировать' }).click()
  await page.getByRole('combobox', { name: 'Публикация текста' }).selectOption('PUBLISHED')
  await page.getByRole('combobox', { name: 'Учёт оценки в рейтинге' }).selectOption('include')
  await page.getByRole('textbox', { name: 'Основание модерации' }).fill('Учебный отзыв прошёл просмотр')
  await page.getByRole('checkbox', { name: 'Подтверждаю решение и его последствия.' }).check()
  const moderated = responseTo(page, `/api/v1/admin/reviews/${data.support.review_id}/moderation`, 'POST')
  await page.getByRole('button', { name: 'Отправить решение', exact: true }).click()
  expect((await moderated).status()).toBe(200)
})

test('показывает согласованный исправительный визит по назначенному обращению', async ({ page }) => {
  const data = fixture() as ReturnType<typeof fixture> & {
    actors: { stage9x_safety_visits: Actor }
    stage9x: { orders: { remedial: { case_id: string; remedial_id: string } } }
  }
  const linked = data.stage9x.orders.remedial
  await login(page, data.actors.stage9x_safety_visits, '/remedial', -1)
  await page.getByLabel('ID обращения').fill(linked.case_id)
  await page.getByRole('button', { name: 'Выбрать обращение' }).click()
  await page.getByRole('textbox', { name: 'Зачем открыть запись?' }).fill('Проверить согласованный визит · ýörite')
  const response = responseTo(page, `/api/v1/admin/complaints/${linked.case_id}/remedial-visits`, 'POST')
  await page.getByRole('button', { name: 'Открыть', exact: true }).click()
  const read = await response
  expect(read.status()).toBe(200)
  expect(await read.headerValue('cache-control')).toContain('no-store')
  expect((await read.json()).results).toEqual([expect.objectContaining({ id: linked.remedial_id, status: 'ACCEPTED' })])
  await expect(page.getByRole('cell', { name: 'Согласован' })).toBeVisible()
})

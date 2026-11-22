import { readFile } from 'node:fs/promises'
import { expect, test, type Page } from '@playwright/test'
import { auth, expireJobExport, fixture, login, responseTo, scopeControl, sessionControl, totp } from './support'

type JobsFixture = ReturnType<typeof fixture> & {
  actors: Record<'jobs_moderator' | 'jobs_readonly' | 'jobs_exporter' | 'jobs_other' | 'jobs_resume', Parameters<typeof login>[1]>
  regions: { visible: string; other: string }
  jobs: {
    employer_id: string; other_employer_id: string; vacancy_id: string; published_vacancy_id: string
    other_vacancy_id: string; report_id: string; other_report_id: string; application_id: string; other_application_id: string; cv_file_configured: boolean
  }
}

const jobsApi = '/api/v1/admin/jobs'
const applications = `${jobsApi}/applications`
const applicationsQuery = `${applications}/query`
const exportsEndpoint = `${applications}/export`

function jobsFixture() {
  return fixture() as JobsFixture
}

function selectRow(page: Page, id: string) {
  return page.locator(`a[href*="selected=${id}"]`)
}

async function submitReview(page: Page, action: string, path: string, publication = false) {
  await page.getByRole('combobox', { name: publication ? 'Действие с публикацией' : 'Решение', exact: true }).selectOption(action)
  await page.getByRole('textbox', { name: 'Основание решения' }).fill('Проверка изолированной учебной записи')
  await page.getByRole('button', { name: 'Проверить решение' }).click()
  const result = responseTo(page, path, 'POST')
  await page.getByRole('dialog', { name: 'Подтверждение решения' })
    .getByRole('button', { name: 'Подтвердить решение' }).click()
  const response = await result
  expect(response.status()).toBe(200)
  expect(Boolean(await response.request().headerValue('if-match'))).toBe(true)
  expect(Boolean(await response.request().headerValue('idempotency-key'))).toBe(true)
  return response.json()
}

function ashgabatInput(hours: number) {
  const format = new Intl.DateTimeFormat('sv-SE', {
    timeZone: 'Asia/Ashgabat', year: 'numeric', month: '2-digit', day: '2-digit',
    hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
  })
  return format.format(Date.now() + hours * 60 * 60 * 1000).replace(' ', 'T')
}

test('JOBS · проверка работодателя, публикация редакции и рассмотрение жалобы', async ({ page }) => {
  const { actors, jobs } = jobsFixture()
  await login(page, actors.jobs_moderator, '/jobs/employers')
  await expect(page.getByText('Платное размещение выключено', { exact: false })).toBeVisible()
  await expect(selectRow(page, jobs.other_employer_id)).toHaveCount(0)
  const employerDetail = responseTo(page, `${jobsApi}/employers/${jobs.employer_id}`, 'GET')
  const employerHistory = responseTo(page, `${jobsApi}/employers/${jobs.employer_id}/moderation`, 'GET')
  await page.goto('/jobs/employers?status=DRAFT&selected=' + jobs.employer_id)
  expect((await employerDetail).status()).toBe(200)
  expect((await employerHistory).status()).toBe(200)
  await expect(selectRow(page, jobs.employer_id)).toHaveCount(0)
  const employer = await submitReview(page, 'VERIFY', `${jobsApi}/employers/${jobs.employer_id}/decision`)
  expect(employer.object_id).toBe(jobs.employer_id)
  await expect(page.getByText('Сервер принял решение. Версия', { exact: false })).toBeVisible()

  await page.getByRole('navigation', { name: 'Разделы вакансий' }).getByRole('link', { name: 'Вакансии', exact: true }).click()
  const vacancyDetail = responseTo(page, `${jobsApi}/vacancies/${jobs.vacancy_id}`, 'GET')
  const revisions = responseTo(page, `${jobsApi}/vacancies/${jobs.vacancy_id}/revisions`, 'GET')
  await selectRow(page, jobs.vacancy_id).click()
  expect((await vacancyDetail).status()).toBe(200)
  expect((await revisions).status()).toBe(200)
  await expect(page.getByRole('heading', { name: 'Редакции вакансии' })).toBeVisible()
  await expect(selectRow(page, jobs.other_vacancy_id)).toHaveCount(0)
  const vacancy = await submitReview(page, 'PUBLISH', `${jobsApi}/vacancies/${jobs.vacancy_id}/decision`)
  expect(vacancy.object_id).toBe(jobs.vacancy_id)
  await expect(page.getByRole('heading', { name: 'История модерации' })).toBeVisible()
  await expect(page.getByText('Одобрить и опубликовать ·', { exact: false })).toBeVisible()
  const upstream = process.env.ADMIN_API_TARGET ?? 'https://localhost:4443'
  const published = await page.request.get(new URL(`/api/v1/jobs/vacancies/${jobs.vacancy_id}`, upstream).href)
  expect(published.status()).toBe(200)
  expect((await published.json()).title).toBe('Учебная вакансия на проверке')
  const intervention = `${jobsApi}/vacancies/${jobs.vacancy_id}/intervention`
  await submitReview(page, 'PAUSE', intervention, true)
  await expect(page.getByRole('combobox', { name: 'Действие с публикацией' }).getByRole('option', { name: 'Приостановить публикацию' })).toHaveCount(0)
  await submitReview(page, 'CLOSE', intervention, true)
  await expect(page.getByRole('combobox', { name: 'Действие с публикацией' })).toHaveCount(0)
  await expect(page.getByText('Закрыть вакансию ·', { exact: false })).toBeVisible()


  await page.goto('/jobs/reports')
  await selectRow(page, jobs.report_id).click()
  await expect(selectRow(page, jobs.other_report_id)).toHaveCount(0)
  await expect(page.getByRole('heading', { name: 'Редакция из жалобы' })).toBeVisible()
  await expect(page.getByText('Учебная вакансия опубликована')).toBeVisible()
  const report = await submitReview(page, 'UPHOLD', `${jobsApi}/vacancy-reports/${jobs.report_id}/decision`)
  expect(report.object_id).toBe(jobs.report_id)
  const paused = await page.request.get(new URL(`/api/v1/jobs/vacancies/${jobs.published_vacancy_id}`, upstream).href)
  expect(paused.status()).toBe(404)
})

test('JOBS · основание доступа, повторная MFA и scoped метаданные откликов', async ({ page }) => {
  const { actors, jobs, regions } = jobsFixture()
  const actor = actors.jobs_readonly
  await login(page, actor, '/jobs/applications', -1)
  await expect(page.locator('tbody')).toHaveCount(0)
  await sessionControl(page, actor, 'expire_mfa')
  await page.getByLabel('ID территории').fill(regions.visible)
  const purpose = 'CASE_REVIEW'
  const reason = 'Тест проверки отклика · ýörite'
  await page.getByLabel('Цель доступа').selectOption(purpose)
  await page.getByLabel('Рабочее основание').fill(reason)
  const blocked = responseTo(page, applicationsQuery, 'POST')
  await page.getByRole('button', { name: 'Открыть отклики', exact: true }).click()
  const blockedResponse = await blocked
  expect(blockedResponse.status()).toBe(403)
  expect((await blockedResponse.json()).error.code).toBe('ADMIN_REAUTH_REQUIRED')

  const dialog = page.getByRole('dialog', { name: 'Подтвердите доступ' })
  await dialog.getByLabel('Пароль', { exact: true }).fill(actor.password)
  await dialog.getByLabel('Код MFA', { exact: true }).fill(totp(actor.totp_secret))
  const mfa = responseTo(page, `${auth}/reauthenticate`, 'POST')
  const scoped = responseTo(page, applicationsQuery, 'POST')
  await dialog.getByRole('button', { name: 'Подтвердить', exact: true }).click()
  expect((await mfa).status()).toBe(200)
  const response = await scoped
  expect(response.status()).toBe(200)
  expect(response.request().postDataJSON()).toEqual({ purpose, reason })
  expect(await response.request().headerValue('x-csrftoken')).toBeTruthy()
  expect(response.headers()['cache-control']).toContain('no-store')
  const data = await response.json()
  expect(data.results.map((item: { id: string }) => item.id)).toContain(jobs.application_id)
  expect(data.results.map((item: { id: string }) => item.id)).not.toContain(jobs.other_application_id)
  expect(Object.keys(data.results[0]).sort()).toEqual(['created_at', 'id', 'status', 'updated_at', 'vacancy_id', 'version'])
  await expect(page.getByRole('cell', { name: jobs.application_id })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Открыть резюме' })).toHaveCount(0)
  await page.evaluate(() => window.dispatchEvent(new Event('focus')))
  await expect(page.getByRole('cell', { name: jobs.application_id })).toHaveCount(0)

  await page.getByLabel('ID территории').fill(regions.other)
  await page.getByLabel('Цель доступа').selectOption(purpose)
  await page.getByLabel('Рабочее основание').fill(reason)
  const outside = responseTo(page, applicationsQuery, 'POST')
  await page.getByRole('button', { name: 'Открыть отклики', exact: true }).click()
  expect((await outside).status()).toBe(403)
  await expect(page.getByRole('cell', { name: jobs.other_application_id })).toHaveCount(0)
})

test('JOBS · готовый CSV, отказ чужому, отзыв права и истечение срока', async ({ page, browser }) => {
  const { actors, jobs, regions } = jobsFixture()
  await login(page, actors.jobs_exporter, '/jobs/exports')
  await page.getByLabel('ID территории', { exact: true }).fill(regions.visible)
  await page.getByLabel('С · Ашхабад, включительно', { exact: true }).fill(ashgabatInput(-24))
  await page.getByLabel('До · Ашхабад, не включительно', { exact: true }).fill(ashgabatInput(24))
  await page.getByLabel('Основание экспорта', { exact: true }).fill('Синтетическая выборка для сквозной проверки')
  await page.getByRole('button', { name: 'Проверить запрос', exact: true }).click()
  const creation = responseTo(page, exportsEndpoint, 'POST')
  await page.getByRole('button', { name: 'Подтвердить запрос экспорта', exact: true }).click()
  const accepted = await creation
  expect(accepted.status()).toBe(202)
  const { object_id: id } = await accepted.json() as { object_id: string }
  await expect(page.getByLabel('ID экспорта')).toHaveValue(id)

  const statusButton = page.getByRole('button', { name: 'Проверить статус', exact: true })
  const downloadButton = page.getByRole('button', { name: 'Скачать CSV', exact: true })
  await expect.poll(async () => {
    if (!await downloadButton.isVisible()) await statusButton.click()
    return downloadButton.isVisible()
  }, { timeout: 15_000, intervals: [300, 600, 1200] }).toBe(true)

  const download = page.waitForEvent('download')
  const delivered = responseTo(page, `${exportsEndpoint}/${id}/download`, 'GET')
  await page.getByRole('button', { name: 'Скачать CSV', exact: true }).click()
  const reply = await delivered
  expect(reply.status()).toBe(200)
  expect(reply.headers()['cache-control']).toContain('no-store')
  const file = await download
  const csv = await readFile(await file.path(), 'utf8')
  expect(csv).toContain('application_id,vacancy_id,status,created_at,updated_at')
  expect(csv).toContain(jobs.application_id)
  expect(csv).not.toContain(jobs.other_application_id)
  expect(csv).not.toContain('PRIVATE SYNTHETIC')
  await file.delete()

  const context = await browser.newContext({ baseURL: new URL(page.url()).origin })
  try {
    const other = await context.newPage()
    await login(other, actors.jobs_other, '/jobs/exports')
    await other.getByLabel('ID экспорта').fill(id)
    const denied = responseTo(other, `${exportsEndpoint}/${id}`, 'GET')
    await other.getByRole('button', { name: 'Проверить статус', exact: true }).click()
    expect((await denied).status()).toBe(404)
    await expect(other.getByRole('button', { name: 'Скачать CSV', exact: true })).toHaveCount(0)
  } finally {
    await context.close()
  }

  // Reopen a fresh READY projection after the other browser's ownership check.
  await page.bringToFront()
  await statusButton.click()
  await expect(downloadButton).toBeVisible()

  scopeControl(actors.jobs_exporter, 'revoke_scope')
  try {
    const blockedFile = responseTo(page, `${exportsEndpoint}/${id}/download`, 'GET')
    await downloadButton.click()
    const blocked = await blockedFile
    expect(blocked.status()).toBe(403)
    expect((await blocked.json()).error.code).toBe('FORBIDDEN_SCOPE')
    await expect(downloadButton).toHaveCount(0)
    const blockedStatus = responseTo(page, `${exportsEndpoint}/${id}`, 'GET')
    await statusButton.click()
    expect((await blockedStatus).status()).toBe(403)
    await expect(downloadButton).toHaveCount(0)
    const activeSession = await page.request.get(new URL(`${auth}/me`, page.url()).href)
    expect(activeSession.status()).toBe(200)
  } finally {
    scopeControl(actors.jobs_exporter, 'restore_scope')
  }

  await statusButton.click()
  await expect(downloadButton).toBeVisible()
  expireJobExport(actors.jobs_exporter, id)
  const expiredFile = responseTo(page, `${exportsEndpoint}/${id}/download`, 'GET')
  await downloadButton.click()
  expect((await expiredFile).status()).toBe(404)
  await expect(downloadButton).toHaveCount(0)
  const expiredStatus = responseTo(page, `${exportsEndpoint}/${id}`, 'GET')
  await statusButton.click()
  expect((await expiredStatus).status()).toBe(404)
  await expect(page.getByText('Экспорт недоступен или срок хранения истёк.', { exact: true })).toBeVisible()
})

test('JOBS · адресное резюме и файл, чужой регион и отзыв права', async ({ page }) => {
  const { actors, jobs, regions } = jobsFixture()
  const actor = actors.jobs_resume
  const reason = 'Проверка отправленной версии · ýörite'
  const purpose = 'COMPLIANCE_REVIEW'
  await login(page, actor, '/jobs/applications')
  await page.getByLabel('ID территории').fill(regions.visible)
  await page.getByLabel('Цель доступа').selectOption('CASE_REVIEW')
  await page.getByLabel('Рабочее основание').fill(reason)
  await page.getByRole('button', { name: 'Открыть отклики' }).click()
  const row = page.getByRole('row').filter({ has: page.getByRole('cell', { name: jobs.application_id, exact: true }) })
  await row.getByRole('button', { name: 'Открыть резюме' }).click()
  const cv = page.getByRole('region', { name: 'Резюме по отклику' })
  await cv.getByLabel('Цель доступа').selectOption(purpose)
  await cv.getByLabel('Рабочее основание').fill(reason)
  const path = `${applications}/${jobs.application_id}/resume`
  const receipt = responseTo(page, path, 'POST')
  await cv.getByRole('button', { name: 'Показать отправленную версию' }).click()
  const response = await receipt
  expect(response.status()).toBe(200)
  expect(response.request().postDataJSON()).toEqual({ purpose, reason })
  expect(response.headers()['cache-control']).toContain('no-store')
  const projection = await response.json()
  expect(projection).toMatchObject({ application_id: jobs.application_id, revision: 1, file_available: jobs.cv_file_configured })
  await expect(cv.getByText('PRIVATE SYNTHETIC CV - MUST NOT BE DISCLOSED')).toBeVisible()
  await expect(cv.getByText('UNSUBMITTED SYNTHETIC CV UPDATE')).toHaveCount(0)
  await expect(cv.getByText('PRIVATE SYNTHETIC LETTER - MUST NOT BE DISCLOSED')).toHaveCount(0)

  const csrf = await page.request.get(new URL(`${auth}/csrf`, page.url()).href)
  const headers = { Origin: new URL(page.url()).origin, 'X-CSRFToken': (await csrf.json()).csrf_token }
  const foreign = await page.request.post(new URL(`${applications}/${jobs.other_application_id}/resume`, page.url()).href, {
    headers, data: { purpose, reason },
  })
  expect(foreign.status()).toBe(404)

  const fileButton = cv.getByRole('button', { name: 'Скачать файл резюме (TXT)' })
  if (jobs.cv_file_configured) {
    const download = page.waitForEvent('download')
    const delivered = responseTo(page, `${path}/file`, 'POST')
    await fileButton.click()
    const fileResponse = await delivered
    expect(fileResponse.status()).toBe(200)
    expect(fileResponse.request().postDataJSON()).toEqual({ purpose, reason })
    expect(fileResponse.headers()['cache-control']).toContain('no-store')
    const file = await download
    expect(await readFile(await file.path(), 'utf8')).toBe('Учебный текст CV · ýörite')
    await file.delete()
  } else {
    await expect(fileButton).toHaveCount(0)
  }

  scopeControl(actor, 'revoke_scope')
  try {
    await page.evaluate(() => window.dispatchEvent(new Event('focus')))
    await expect(cv).toHaveCount(0)
    const denied = await page.request.post(new URL(path, page.url()).href, { headers, data: { purpose, reason } })
    expect(denied.status()).toBe(403)
    if (jobs.cv_file_configured) {
      const deniedFile = await page.request.post(new URL(`${path}/file`, page.url()).href, { headers, data: { purpose, reason } })
      expect(deniedFile.status()).toBe(403)
    }
    expect((await page.request.get(new URL(`${auth}/me`, page.url()).href)).status()).toBe(200)
  } finally {
    scopeControl(actor, 'restore_scope')
  }
})

import { randomUUID } from 'node:crypto'
import { mkdirSync, readFileSync } from 'node:fs'
import { join } from 'node:path'
import { expect, test, type Page } from '@playwright/test'
import {
  approve, auth, cases, fillLogin, fixture, invalidTotp, login, openDocument, queue,
  responseTo, reviewURL, scopeControl, sessionControl, submitDecision, totp,
} from './support'

const detailHeading = 'Заявка на проверку'
const documentPreview = 'Документ проверки'
const inaccessible = 'Нет доступа к разделу'

async function screenshot(page: Page, name: string) {
  const directory = process.env.HYZMAT_E2E_SCREENSHOTS
  if (!directory) return
  mkdirSync(directory, { recursive: true })
  await page.screenshot({
    path: join(directory, `${name}.png`),
    fullPage: true,
    animations: 'disabled',
    mask: [page.locator('.verification-identifier, .verification-case-id, code'), page.locator('input[type="tel"]'), page.locator('input[type="password"]')],
    maskColor: '#e3eeeb',
  })
}

async function browseApi(page: Page, path: string, body?: object) {
  return page.evaluate(async ({ path, body, csrfPath }) => {
    let options: RequestInit = { credentials: 'same-origin', cache: 'no-store' }
    if (body) {
      const csrfResponse = await fetch(csrfPath, options)
      const csrf = await csrfResponse.json() as { csrf_token: string }
      options = {
        ...options,
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrf.csrf_token },
        body: JSON.stringify(body),
      }
    }
    const response = await fetch(path, options)
    const json = response.headers.get('content-type')?.includes('application/json')
      ? await response.json() : null
    return { status: response.status, json }
  }, { path, body, csrfPath: auth + '/csrf' })
}

test('MFA/CSRF, очередь по области и категории, просмотр, два решения и актуальный допуск', async ({ page, request }) => {
  const { actors, executors } = fixture()
  const { reviewer } = actors
  const { visible, other_region: outsideRegion, other_category: outsideCategory } = executors
  await page.goto(queue)
  const signIn = page.getByRole('heading', { name: 'Вход в Hyzmat Admin' })
  await expect(signIn).toBeVisible()

  const missingCsrf = await page.evaluate(async ({ url, phone, password, code }) => {
    const response = await fetch(url, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ phone, password, totp: code }),
    })
    return { status: response.status, code: (await response.json()).error.code }
  }, { url: `${auth}/login`, phone: reviewer.phone, password: reviewer.password, code: totp(reviewer.totp_secret) })
  expect(missingCsrf).toEqual({ status: 403, code: 'CSRF_FAILED' })

  await fillLogin(page, reviewer, invalidTotp(reviewer.totp_secret))
  const invalid = responseTo(page, `${auth}/login`, 'POST')
  await page.keyboard.press('Enter')
  expect((await invalid).status()).toBe(401)
  await expect(signIn).toBeVisible()

  await login(page, reviewer)
  const cookies = await page.context().cookies(new URL(auth + '/me', page.url()).href)
  for (const name of ['hyzmat_admin_session', 'hyzmat_admin_csrf']) {
    const cookie = cookies.find((entry) => entry.name === name)
    expect(Boolean(cookie?.secure && cookie.httpOnly && cookie.sameSite === 'Strict' &&
      cookie.path === '/api/v1/admin/')).toBe(true)
  }
  const protectedPaths = ['/api/v1/admin/auth/me', '/api/v1/admin/executor-verification']
  for (const path of protectedPaths) expect((await browseApi(page, path)).status).toBe(200)

  await expect(page.getByRole('heading', { name: 'Проверка исполнителей' })).toBeVisible()
  for (const hidden of [outsideRegion.identity, outsideRegion.category, outsideCategory.category]) {
    await expect(page.locator(`a[href="${reviewURL(hidden.id)}"]`)).toHaveCount(0)
    expect((await browseApi(page, `${cases}/${hidden.id}`)).status).toBe(404)
  }
  expect((await browseApi(page,
    `${cases}/${outsideRegion.identity.id}/documents/${outsideRegion.identity.document_id}/content`,
    { reason: 'Синтетическая заявка вне региона' })).status).toBe(404)

  await expect(page.locator(`a[href="${reviewURL(visible.identity.id)}"]`)).toBeVisible()
  await screenshot(page, 'a1-queue')
  await page.setViewportSize({ width: 390, height: 844 })
  const mobileLink = page.getByRole('link', { name: 'Открыть заявку', exact: true }).first()
  await expect(mobileLink).toBeVisible()
  await mobileLink.scrollIntoViewIfNeeded()
  await expect(mobileLink).toBeInViewport()
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(390)
  await page.evaluate(() => window.scrollTo(0, 0))
  await screenshot(page, 'a1-mobile-queue')
  await page.setViewportSize({ width: 1440, height: 1000 })
  await page.locator(`a[href="${reviewURL(visible.identity.id)}"]`).click()
  await expect(page.getByRole('heading', { name: detailHeading })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Открыть документ', exact: true })).toBeVisible()
  await screenshot(page, 'a1-case')
  const protectedDoc = `${cases}/${visible.identity.id}/documents/${visible.identity.document_id}/content`
  const fileResponse = responseTo(page, protectedDoc, 'POST')
  await openDocument(page)
  const file = await fileResponse
  expect(file.status()).toBe(200)
  expect(file.headers()['content-type']).toContain('image/')
  expect(file.headers()['cache-control']).toContain('no-store')
  await expect(page.getByAltText(documentPreview, { exact: true })).toBeVisible()
  await page.getByRole('button', { name: 'Закрыть документ', exact: true }).click()
  await approve(page, visible.identity)
  const identity = await browseApi(page, `${cases}/${visible.identity.id}`)
  expect(identity.json.state).toBe('APPROVED')

  await page.goto(reviewURL(visible.category.id))
  await expect(page.getByRole('heading', { name: detailHeading })).toBeVisible()
  const accepted = await approve(page, visible.category)
  const submitted = await accepted.request().allHeaders()
  const conflicting = await page.evaluate(async ({ path, key, version }) => {
    const csrf = await fetch('/api/v1/admin/auth/csrf', { credentials: 'same-origin' })
    const token = (await csrf.json()).csrf_token as string
    const response = await fetch(path, { method: 'POST', credentials: 'same-origin', headers: {
      'Content-Type': 'application/json', 'X-CSRFToken': token, 'Idempotency-Key': key, 'If-Match': version,
    }, body: JSON.stringify({ decision: 'REJECTED', reason: 'Проверка коллизии ключа' }) })
    return { status: response.status, code: (await response.json()).error.code }
  }, { path: `${cases}/${visible.category.id}/decision`, key: submitted['idempotency-key'] ?? '', version: submitted['if-match'] ?? '' })
  expect(conflicting).toEqual({ status: 409, code: 'IDEMPOTENCY_CONFLICT' })
  const serviceCase = await browseApi(page, `${cases}/${visible.category.id}`)
  expect(serviceCase.json.state).toBe('APPROVED')

  const target = new URL(process.env.ADMIN_API_TARGET ?? 'https://localhost:4443')
  if (target.protocol !== 'https:' || !['127.0.0.1', 'localhost', '[::1]'].includes(target.hostname)) {
    throw new Error('Executor assertion requires a loopback HTTPS backend.')
  }
  const device_id = randomUUID()
  const otp = await request.post(new URL('/api/v1/auth/otp/request', target).href, {
    headers: { 'Idempotency-Key': randomUUID() },
    data: { phone: visible.phone, device_id },
  })
  expect(otp.status()).toBe(202)
  const { challenge_id } = (await otp.json()) as { challenge_id: string }
  const mailboxPath = join(fixture().sms_directory, `${challenge_id}.json`)
  const { message } = JSON.parse(readFileSync(mailboxPath, 'utf8')) as { message: string }
  const code = message.match(/\b\d{6}\b/)?.[0]
  if (!code) throw new Error('The isolated OTP mailbox has no six-digit code.')
  const verified = await request.post(new URL('/api/v1/auth/otp/verify', target).href, {
    data: { challenge_id, device_id, code, locale: 'ru' },
  })
  expect(verified.status()).toBe(200)
  const { access_token } = (await verified.json()) as { access_token: string }
  const headers = { Authorization: `Bearer ${access_token}` }
  const profile = await request.get(new URL('/api/v1/executor/me', target).href, { headers })
  expect(profile.status()).toBe(200)
  expect((await profile.json()).identity_verified).toBe(true)
  const services = await request.get(new URL('/api/v1/executor/me/services', target).href, { headers })
  expect(services.status()).toBe(200)
  const service = (await services.json()).results.find((item: { id: string }) => item.id === visible.service_id)
  expect(service).toMatchObject({ approved_case_id: visible.category.id, eligible: true })

  const logout = responseTo(page, `${auth}/logout`, 'POST')
  await page.getByRole('button', { name: 'Выйти', exact: true }).click()
  expect((await logout).status()).toBe(204)
  await expect(signIn).toBeVisible()
  expect((await browseApi(page, `${auth}/me`)).status).toBe(401)
})

test('нет доступа к очереди и прямой ссылке у сотрудника без полномочий', async ({ page }) => {
  const { actors, executors } = fixture()
  await login(page, actors.limited)
  await expect(page.getByRole('heading', { name: inaccessible, exact: true })).toBeVisible()
  const result = await browseApi(page, cases)
  expect(result.status).toBe(200)
  expect(result.json.results).toEqual([])
  await expect(page.locator(`a[href^="${queue}/"]`)).toHaveCount(0)
  await page.goto(reviewURL(executors.visible.identity.id))
  await expect(page.getByRole('heading', { name: inaccessible, exact: true })).toBeVisible()
})

test('после истечения свежести MFA защищённый документ требует повторного подтверждения', async ({ page }) => {
  const { actors, executors } = fixture()
  const actor = actors.step_up
  const review = executors.secondary.identity
  await login(page, actor, reviewURL(review.id), -1)
  await expect(page.getByRole('heading', { name: detailHeading })).toBeVisible()
  await sessionControl(page, actor, 'expire_mfa')
  const rejected = responseTo(page, `${cases}/${review.id}/documents/${review.document_id}/content`, 'POST')
  await openDocument(page)
  const response = await rejected
  expect(response.status()).toBe(403)
  expect((await response.json()).error.code).toBe('ADMIN_REAUTH_REQUIRED')
  const dialog = page.getByRole('dialog', { name: 'Подтвердите доступ' })
  await expect(dialog).toBeVisible()
  await dialog.getByLabel('Пароль', { exact: true }).fill(actor.password)
  await dialog.getByLabel('Код MFA', { exact: true }).fill(totp(actor.totp_secret))
  const confirmed = responseTo(page, `${auth}/reauthenticate`, 'POST')
  await dialog.getByRole('button', { name: 'Подтвердить', exact: true }).click()
  expect((await confirmed).status()).toBe(200)
  await expect(page.getByAltText(documentPreview, { exact: true })).toBeVisible()
})

test('истёкшая серверная сессия убирает карточку и возвращает к форме входа', async ({ page }) => {
  const { actors, executors } = fixture()
  const actor = actors.expiry
  await login(page, actor, reviewURL(executors.visible.identity.id))
  await expect(page.getByRole('heading', { name: detailHeading })).toBeVisible()
  await sessionControl(page, actor, 'expire_session')
  const expired = responseTo(page, `${auth}/me`, 'GET')
  await page.evaluate(() => window.dispatchEvent(new Event('focus')))
  expect((await expired).status()).toBe(401)
  await expect(page.getByRole('heading', { name: 'Вход в Hyzmat Admin' })).toBeVisible()
  await expect(page.getByText('Сессия завершена. Войдите снова.', { exact: true })).toBeVisible()
  await expect(page.getByRole('heading', { name: detailHeading })).toHaveCount(0)
})

test('отзыв области закрыл открытый документ и отказал в повторном чтении', async ({ page }) => {
  const { actors, executors } = fixture()
  const actor = actors.revocation
  const review = executors.secondary.identity
  await login(page, actor, reviewURL(review.id))
  await openDocument(page)
  await expect(page.getByAltText(documentPreview, { exact: true })).toBeVisible()
  scopeControl(actor, 'revoke_scope')
  try {
    await page.evaluate(() => window.dispatchEvent(new Event('focus')))
    await expect(page.getByAltText(documentPreview, { exact: true })).toHaveCount(0)
    await expect(page.getByRole('heading', { name: inaccessible, exact: true })).toBeVisible()
    const me = await browseApi(page, `${auth}/me`)
    expect(me.status).toBe(200)
    const denied = await browseApi(page,
      `${cases}/${review.id}/documents/${review.document_id}/content`,
      { reason: 'Проверка отозванного доступа' })
    expect(denied.status).toBe(404)
  } finally {
    scopeControl(actor, 'restore_scope')
  }
})

test('412 от реальной конкурирующей команды обновляет заявку', async ({ page }) => {
  const { actors, executors } = fixture()
  const review = executors.secondary.category
  await login(page, actors.secondary, reviewURL(review.id), -1)
  const endpoint = `${cases}/${review.id}/start`
  let accepted: number | undefined
  await page.route(`**${endpoint}`, async (route) => {
    const headers = await route.request().allHeaders()
    const competing = await route.fetch({ headers: { ...headers, 'idempotency-key': randomUUID() } })
    accepted = competing.status()
    await route.fulfill({ response: await route.fetch() })
  }, { times: 1 })
  const stale = responseTo(page, endpoint, 'POST')
  await page.getByRole('button', { name: 'Начать проверку', exact: true }).click()
  const response = await stale
  expect(accepted).toBe(200)
  expect(response.status()).toBe(412)
  expect((await response.json()).error.code).toBe('STALE_VERSION')
  await expect(page.getByText('Заявка изменилась. Сверьте обновлённые данные и подтвердите действие заново.', {
    exact: false,
  })).toBeVisible()
  expect((await browseApi(page, `${cases}/${review.id}`)).json.state).toBe('UNDER_REVIEW')
  await submitDecision(page, 'NEEDS_INFORMATION', review)
  await expect(page.getByText('Документы будут доступны для запроса после повторной подачи заявки.', { exact: true })).toBeVisible()
})

test('после потери ответа читает квитанцию исходной команды', async ({ page }) => {
  const { actors, executors } = fixture()
  const review = executors.secondary.identity
  await login(page, actors.secondary, reviewURL(review.id))
  const commandPath = `${cases}/${review.id}/start`
  let committed: number | undefined
  let original: Record<string, string> | undefined
  let submissions = 0
  await page.route(`**${commandPath}`, async (route) => {
    submissions += 1
    original = await route.request().allHeaders()
    committed = (await route.fetch()).status()
    await route.abort('timedout')
  })
  await page.getByRole('button', { name: 'Начать проверку', exact: true }).click()
  const retry = page.getByRole('button', { name: 'Проверить квитанцию', exact: true })
  await expect(retry).toBeVisible()
  expect(committed).toBe(200)

  const read = responseTo(page, `${cases}/${review.id}/receipt`, 'POST')
  await retry.click()
  const receipt = await read
  expect(receipt.status()).toBe(200)
  expect(receipt.request().postDataJSON().idempotency_key).toBe(original?.['idempotency-key'])
  expect(await receipt.json()).toMatchObject({ outcome: 'ACCEPTED', state: 'UNDER_REVIEW', command: 'start' })
  expect(submissions).toBe(1)
  await expect(retry).toHaveCount(0)
  await submitDecision(page, 'REJECTED', review)
})

test('серверный 429 при слишком частом входе показывается на форме', async ({ page }) => {
  const actor = fixture().actors.wrong_category
  await page.goto('/login')
  await expect(page.getByRole('heading', { name: 'Вход в Hyzmat Admin' })).toBeVisible()
  const denied = await page.evaluate(async ({ endpoint, csrfPath, phone, password, code }) => {
    const csrf = await fetch(csrfPath, { credentials: 'same-origin' })
    const token = (await csrf.json()).csrf_token as string
    const statuses: number[] = []
    for (let attempt = 0; attempt < 10; attempt += 1) {
      const response = await fetch(endpoint, { method: 'POST', credentials: 'same-origin', headers: {
        'Content-Type': 'application/json', 'X-CSRFToken': token,
      }, body: JSON.stringify({ phone, password, totp: code }) })
      statuses.push(response.status)
    }
    return statuses
  }, { endpoint: `${auth}/login`, csrfPath: `${auth}/csrf`, phone: actor.phone, password: actor.password,
    code: invalidTotp(actor.totp_secret),
  })
  expect(denied).toEqual(Array(10).fill(401))
  await fillLogin(page, actor, totp(actor.totp_secret))
  const limited = responseTo(page, `${auth}/login`, 'POST')
  await page.getByRole('button', { name: 'Войти', exact: true }).click()
  const response = await limited
  expect(response.status()).toBe(429)
  expect((await response.json()).error.code).toBe('RATE_LIMITED')
  await expect(page.getByText('Слишком много запросов. Повторите позже.', { exact: true })).toBeVisible()
})

test('переключение ru/tk и клавиатурный фокус на форме', async ({ page }) => {
  await page.goto('/login')
  const heading = page.getByRole('heading', { name: 'Вход в Hyzmat Admin' })
  await expect(heading).toBeVisible()
  await page.getByRole('combobox', { name: 'Язык интерфейса' }).selectOption('tk')
  await expect(page.locator('html')).toHaveAttribute('lang', 'tk')
  await expect(heading).toHaveCount(0)
  const language = page.getByRole('combobox', { name: 'Interfeýsiň dili' })
  await language.selectOption('ru')
  await expect(heading).toBeVisible()
  await expect(page.locator('html')).toHaveAttribute('lang', 'ru')
  const phone = page.getByLabel('Телефон', { exact: true })
  await phone.focus()
  await page.keyboard.press('Tab')
  await expect(page.getByLabel('Пароль', { exact: true })).toBeFocused()
  await page.keyboard.press('Tab')
  await expect(page.getByLabel('Код MFA', { exact: true })).toBeFocused()
})

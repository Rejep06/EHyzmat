import { expect, test } from '@playwright/test'
import { auth, fixture, login, responseTo, sessionControl, totp } from './support'

type BaseFixture = ReturnType<typeof fixture>
type Actor = BaseFixture['actors']['reviewer']
type Fixtures = BaseFixture & {
  actors: Record<'stage9x_appointments' | 'stage9x_appointment_reader', Actor>
  stage9x: {
    appointments: {
      booking_id: string; occupied_booking_id: string; outside_booking_id: string
      branch_id: string; service_id: string; resource_id: string; starts_at: string
      occupied_start: string; occupied_end: string; move_start: string; move_end: string
    }
  }
}

const workspace = '/appointments'
const api = '/api/v1/admin/appointments'

function appointmentsFixture() {
  const data = fixture() as BaseFixture & Partial<Fixtures>
  test.skip(!data.stage9x?.appointments, 'Requires the synthetic Stage 9x appointment fixture.')
  return data as Fixtures
}

function inAshgabat(value: string) {
  return new Intl.DateTimeFormat('sv-SE', {
    timeZone: 'Asia/Ashgabat', year: 'numeric', month: '2-digit', day: '2-digit',
    hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
  }).format(new Date(value)).replace(' ', 'T')
}

test('Stage 9x · calendar, scoped booking, real slot conflict, MFA reschedule and cancel', async ({ page }) => {
  const { actors, stage9x: { appointments: sample } } = appointmentsFixture()
  const operator = actors.stage9x_appointments
  const bookingPath = workspace + '/bookings/' + sample.booking_id
  const detail = api + '/' + sample.booking_id
  await login(page, operator, workspace, -1)
  await expect(page.getByRole('heading', { name: 'Записи на услуги', exact: true })).toBeVisible()
  await expect(page.locator(`a[href="${bookingPath}"]`)).toBeVisible()
  await expect(page.locator(`a[href="${workspace}/bookings/${sample.outside_booking_id}"]`)).toHaveCount(0)
  await expect(page.getByRole('cell', { name: 'Учебный филиал А', exact: true })).toHaveCount(2)
  await expect(page.getByRole('cell', { name: 'Учебный ресурс А', exact: true })).toHaveCount(2)

  const outside = responseTo(page, api + '/' + sample.outside_booking_id, 'GET')
  await page.goto(workspace + '/bookings/' + sample.outside_booking_id)
  expect((await outside).status()).toBe(404)

  await page.getByRole('link', { name: 'Поставщики', exact: true }).click()
  await page.getByRole('link', { name: 'Учебный салон А', exact: true }).click()
  await page.getByRole('link', { name: 'Филиалы поставщика', exact: true }).click()
  await page.getByRole('link', { name: 'Календарь филиала', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Календарь филиала', exact: true })).toBeVisible()
  await expect(page.getByRole('cell', { name: 'Бронь', exact: true })).toHaveCount(2)

  await page.getByRole('combobox', { name: 'Вид календаря', exact: true }).selectOption('AVAILABLE')
  await expect(page.locator(`#appointment-options-service_id option[value="${sample.service_id}"]`)).toHaveCount(1)
  await expect(page.locator(`#appointment-options-resource_id option[value="${sample.resource_id}"]`)).toHaveCount(1)
  await page.getByLabel('Услуга', { exact: true }).fill('Учебная запись А')
  await page.getByLabel('Мастер или ресурс', { exact: true }).fill('Учебный ресурс А')
  await page.getByRole('button', { name: 'Применить', exact: true }).click()
  await expect(page.getByRole('cell', { name: 'Свободный интервал', exact: true }).first()).toBeVisible()
  await expect(page.getByRole('link', { name: 'Открыть запись', exact: true })).toHaveCount(0)

  await page.goto(bookingPath)
  await page.getByRole('button', { name: 'Перенести запись', exact: true }).click()
  await page.getByLabel('Новое начало · Ашхабад', { exact: true }).fill(inAshgabat(sample.occupied_start))
  await page.getByLabel('Новое окончание · Ашхабад', { exact: true }).fill(inAshgabat(sample.occupied_end))
  await page.getByRole('textbox', { name: 'Служебное основание', exact: true }).fill('Синтетическая проверка конфликта')
  await page.getByRole('button', { name: 'Проверить действие', exact: true }).click()
  const conflict = responseTo(page, detail + '/reschedule', 'POST')
  await page.getByRole('button', { name: 'Подтвердить перенос', exact: true }).click()
  const rejected = await conflict
  expect(rejected.status()).toBe(409)
  expect((await rejected.json()).error.code).toBe('SLOT_UNAVAILABLE')
  await expect(page.getByText('Выбранный интервал недоступен. Запись не перенесена.', { exact: true })).toBeVisible()
  await expect(page.getByRole('textbox', { name: 'Служебное основание', exact: true })).toHaveValue('Синтетическая проверка конфликта')

  await sessionControl(page, operator, 'expire_mfa')
  await page.getByLabel('Новое начало · Ашхабад', { exact: true }).fill(inAshgabat(sample.move_start))
  await page.getByLabel('Новое окончание · Ашхабад', { exact: true }).fill(inAshgabat(sample.move_end))
  await page.getByRole('button', { name: 'Проверить действие', exact: true }).click()
  const staleMfa = responseTo(page, detail + '/reschedule', 'POST')
  await page.getByRole('button', { name: 'Подтвердить перенос', exact: true }).click()
  const mfaRequired = await staleMfa
  expect(mfaRequired.status()).toBe(403)
  expect((await mfaRequired.json()).error.code).toBe('ADMIN_REAUTH_REQUIRED')
  const dialog = page.getByRole('dialog', { name: 'Подтвердите доступ' })
  await dialog.getByLabel('Пароль', { exact: true }).fill(operator.password)
  await dialog.getByLabel('Код MFA', { exact: true }).fill(totp(operator.totp_secret))
  const mfa = responseTo(page, auth + '/reauthenticate', 'POST')
  const move = responseTo(page, detail + '/reschedule', 'POST')
  await dialog.getByRole('button', { name: 'Подтвердить', exact: true }).click()
  expect((await mfa).status()).toBe(200)
  const moved = await move
  expect(moved.status()).toBe(200)
  const headers = await moved.request().allHeaders()
  expect(headers['idempotency-key']).toBe((await mfaRequired.request().allHeaders())['idempotency-key'])
  expect(headers['if-match']).toBeTruthy()
  await expect(page.getByText(/Административный перенос/)).toBeVisible()
  await page.getByRole('link', { name: 'Все ревизии', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'История ревизий записи', exact: true })).toBeVisible()
  await expect(page.getByRole('row')).toHaveCount(3)

  await page.getByRole('link', { name: 'Назад', exact: true }).click()
  await page.getByRole('button', { name: 'Отменить запись', exact: true }).click()
  await page.getByRole('textbox', { name: 'Служебное основание', exact: true }).fill('Синтетическая проверка отмены')
  await page.getByRole('button', { name: 'Проверить действие', exact: true }).click()
  const cancel = responseTo(page, detail + '/cancel', 'POST')
  await page.getByRole('button', { name: 'Подтвердить отмену', exact: true }).click()
  expect((await cancel).status()).toBe(200)
  await expect(page.getByRole('heading', { name: 'Отменена', exact: true })).toBeVisible()
  await expect(page.getByText(/Административная отмена/)).toBeVisible()
})

test('Stage 9x · appointment read grant does not authorize cancellation', async ({ page }) => {
  const { actors, stage9x: { appointments: sample } } = appointmentsFixture()
  const booking = sample.occupied_booking_id
  await login(page, actors.stage9x_appointment_reader, workspace + '/bookings/' + booking)
  await expect(page.getByRole('heading', { name: 'Подтверждена', exact: true })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Отменить запись', exact: true })).toHaveCount(0)
  const denied = await page.evaluate(async (path) => {
    const detail = await fetch(path)
    const token = await fetch('/api/v1/admin/auth/csrf').then((response) => response.json()) as { csrf_token: string }
    const response = await fetch(path + '/cancel', {
      method: 'POST', body: JSON.stringify({ reason: 'Изолированная проверка отказа' }),
      headers: {
        'Content-Type': 'application/json',
        'Idempotency-Key': crypto.randomUUID(),
        'If-Match': detail.headers.get('ETag') ?? '',
        'X-CSRFToken': token.csrf_token,
      },
    })
    return { status: response.status, code: (await response.json()).error.code }
  }, api + '/' + booking)
  expect(denied).toEqual({ status: 403, code: 'FORBIDDEN_SCOPE' })
})

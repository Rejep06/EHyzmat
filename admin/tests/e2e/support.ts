import { execFileSync } from 'node:child_process'
import { createHmac, randomInt } from 'node:crypto'
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { expect, type Page } from '@playwright/test'

export interface ReviewCase {
  id: string
  document_id: string
}

interface Executor {
  id: string
  account_id: string
  phone: string
  service_id: string
  identity: ReviewCase
  category: ReviewCase
}

interface Actor {
  id: string
  phone: string
  password: string
  totp_secret: string
  grant_ids: string[]
}

interface Fixture {
  database_control: [command: string, ...args: string[]]
  sms_directory: string
  actors: Record<'reviewer' | 'secondary' | 'step_up' | 'revocation' | 'expiry' | 'limited' | 'wrong_category', Actor>
  executors: Record<'visible' | 'secondary' | 'other_region' | 'other_category', Executor>
}

const path = process.env.HYZMAT_E2E_FIXTURE ?? process.env.ADMIN_E2E_FIXTURE
export function fixture(): Fixture {
  if (!path) throw new Error('Set HYZMAT_E2E_FIXTURE to the isolated backend fixture JSON.')
  return JSON.parse(readFileSync(path, 'utf8')) as Fixture
}

export const queue = '/executors/verification'
export const reviewURL = (caseId: string) => `${queue}/${caseId}`
export const api = '/api/v1/admin'
export const cases = `${api}/executor-verification`
export const auth = `${api}/auth`

export function totp(secret: string, offset = 0): string {
  // Keep the fixture secret in the test process. Only the TOTP goes to the form.
  const alphabet = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567'
  const bytes: number[] = []
  let accumulator = 0
  let bits = 0
  for (const character of secret.toUpperCase().replace(/=+$/, '')) {
    const value = alphabet.indexOf(character)
    if (value < 0) throw new Error('Invalid Base32 TOTP fixture.')
    accumulator = (accumulator << 5) | value
    bits += 5
    if (bits >= 8) {
      bits -= 8
      bytes.push((accumulator >> bits) & 0xff)
    }
  }
  const counter = Buffer.alloc(8)
  counter.writeBigUInt64BE(BigInt(Math.floor(Date.now() / 30_000) + offset))
  const digest = createHmac('sha1', Buffer.from(bytes)).update(counter).digest()
  const truncationOffset = digest.readUInt8(19) & 0xf
  return String((digest.readUInt32BE(truncationOffset) & 0x7fffffff) % 1_000_000).padStart(6, '0')
}

export function invalidTotp(secret: string): string {
  const valid = new Set([-2, -1, 0, 1, 2].map((offset) => totp(secret, offset)))
  let sample: string
  do {
    sample = String(randomInt(1_000_000)).padStart(6, '0')
  } while (valid.has(sample))
  return sample
}

export async function fillLogin(page: Page, actor: Actor, code: string): Promise<void> {
  await page.getByLabel('Телефон', { exact: true }).fill(actor.phone)
  await page.getByLabel('Пароль', { exact: true }).fill(actor.password)
  await page.getByLabel('Код MFA', { exact: true }).fill(code)
}

export async function login(page: Page, actor: Actor, target = queue, offset = 0): Promise<void> {
  await page.goto(target)
  await expect(page.getByRole('heading', { name: 'Вход в Hyzmat Admin' })).toBeVisible()
  if (offset < 0) {
    const remaining = 30_000 - Date.now() % 30_000
    if (remaining < 3_000) await new Promise((resolve) => setTimeout(resolve, remaining + 100))
  }
  await fillLogin(page, actor, totp(actor.totp_secret, offset))
  const result = responseTo(page, `${auth}/login`, 'POST')
  await page.getByRole('button', { name: 'Войти', exact: true }).click()
  expect((await result).status()).toBe(200)
  await expect(page.getByRole('button', { name: 'Выйти', exact: true })).toBeVisible()
  if (new URL(page.url()).pathname !== target) await page.goto(target)
}

export function responseTo(page: Page, url: string, method: string) {
  return page.waitForResponse((response) => (
    new URL(response.url()).pathname === url && response.request().method() === method
  ))
}

export async function sessionControl(page: Page, actor: Actor, action: 'expire_session' | 'expire_mfa') {
  const cookie = (await page.context().cookies(new URL(auth + '/me', page.url()).href))
    .find((entry) => entry.name === 'hyzmat_admin_session')
  if (!cookie) throw new Error('Session cookie was not issued by backend.')
  control({ action, actor_id: actor.id, session_id: cookie.value })
}

export function scopeControl(actor: Actor, action: 'revoke_scope' | 'restore_scope') {
  control({ action, actor_id: actor.id, grant_ids: actor.grant_ids })
}

export function expireJobExport(actor: Actor, exportId: string) {
  control({ action: 'expire_job_export', actor_id: actor.id, export_id: exportId })
}

function control(data: object) {
  const [command, ...args] = fixture().database_control
  const controlPath = fileURLToPath(new URL('./control_backend.py', import.meta.url))
  const source = readFileSync(controlPath, 'utf8')
  execFileSync(command, [...args, '-c', source], {
    input: JSON.stringify(data),
    stdio: ['pipe', 'ignore', 'inherit'],
    timeout: 15_000,
  })
}

export async function openDocument(page: Page, start = true) {
  if (start) await page.getByRole('button', { name: 'Открыть документ', exact: true }).click()
  await page.getByLabel('Причина просмотра', { exact: true }).fill('Синтетическая заявка для проверки доступа')
  await page.getByRole('button', { name: 'Показать документ', exact: true }).click()
}

export async function submitDecision(page: Page, outcome: 'APPROVED' | 'NEEDS_INFORMATION' | 'REJECTED', review: ReviewCase) {
  const decision = page.getByRole('combobox', { name: 'Решение', exact: true })
  await expect(decision).toBeVisible()
  await decision.selectOption(outcome)
  if (outcome === 'APPROVED') {
    await page.getByRole('combobox', { name: 'Выбрать подтверждение', exact: true }).selectOption(review.document_id)
  }
  await page.getByRole('textbox', { name: 'Причина решения', exact: true }).fill('Решение по учебным документам')
  await page.getByRole('button', { name: 'Проверить решение', exact: true }).click()
  const result = responseTo(page, `${cases}/${review.id}/decision`, 'POST')
  await page.getByRole('button', { name: 'Подтвердить решение', exact: true }).click()
  const response = await result
  expect(response.status()).toBe(200)
  expect((await response.json()).state).toBe(outcome)
  await expect(decision).toHaveCount(0)
  return response
}

export async function approve(page: Page, review: ReviewCase) {
  await page.getByRole('button', { name: 'Начать проверку', exact: true }).click()
  return submitDecision(page, 'APPROVED', review)
}

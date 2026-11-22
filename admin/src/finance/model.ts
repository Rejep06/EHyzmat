import { z } from 'zod'
import type { components } from '../api/schema'
import type { Locale } from '../i18n'
import { ashgabatToUtc } from '../shared/operations'

export const finance = '/api/v1/admin/finance'
export const rewards = finance + '/rewards'
export type Report = components['schemas']['FinanceReportDetail']
export type Rule = components['schemas']['RewardRuleDetail']
export type RuleInput = components['schemas']['RewardRuleInputRequest']
export type Preview = components['schemas']['RewardCalculationPreview']
export type Calculation = components['schemas']['RewardCalculationDetail']
export type Line = components['schemas']['RewardCalculationLine']
export type Accrual = components['schemas']['RewardAccrualDetail']
export type Settlement = components['schemas']['RewardSettlementDetail']
export type Page<T> = { results: readonly T[]; next_cursor?: string | null }

declare const __HYZMAT_LOCAL_TEST_UPSTREAM__: boolean

export const localTestFinance = __HYZMAT_LOCAL_TEST_UPSTREAM__ && import.meta.env.DEV && import.meta.env.VITE_HYZMAT_SYNTHETIC_FINANCE === '1'
export const allowedTestFinance = () => localTestFinance && window.location.protocol === 'https:' &&
  ['localhost', '127.0.0.1', '[::1]'].includes(window.location.hostname)

export function minorString(amount: number | bigint | null | undefined, locale: Locale, currency = 'TMT') {
  if (amount == null || (typeof amount === 'number' && !Number.isSafeInteger(amount))) return null
  const integer = BigInt(amount)
  const absolute = integer < 0n ? -integer : integer
  const language = locale === 'tk' ? 'tk-TM' : 'ru-RU'
  const number = new Intl.NumberFormat(language)
  const decimal = number.formatToParts(1.5).find((part) => part.type === 'decimal')?.value ?? '.'
  const minus = number.formatToParts(-1).find((part) => part.type === 'minusSign')?.value ?? '-'
  return `${integer < 0n ? minus : ''}${number.format(absolute / 100n)}${decimal}${String(absolute % 100n).padStart(2, '0')} ${currency}`
}

export const summedMinor = (values: readonly number[]) => values.every(Number.isSafeInteger)
  ? values.reduce((total, value) => total + BigInt(value), 0n)
  : null

export function ashgabatInput(date: Date) {
  return new Date(date.getTime() + 5 * 3_600_000).toISOString().slice(0, 16)
}

export function reportRange(start: string, end: string) {
  const from = ashgabatToUtc(start)
  const to = ashgabatToUtc(end)
  const span = from && to ? Date.parse(to) - Date.parse(from) : 0
  return from && to && span > 0 && span <= 92 * 86_400_000 ? { start_at: from, end_at: to } : null
}

const integerString = z.string().regex(/^\d{1,5}$/).transform(Number)
export const ruleSchema = z.object({
  effective_at: z.string().refine((value) => {
    const date = ashgabatToUtc(value)
    return date !== null && Date.parse(date) > Date.now()
  }, 'FUTURE_DATE'),
  terms_reference: z.string().trim().min(3).max(300),
  reason: z.string().trim().min(3).max(500),
  weights: z.array(z.object({
    category_id: z.uuid(),
    revenue_weight_bps: integerString.pipe(z.number().min(1).max(10_000)),
    reward_rate_bps: integerString.pipe(z.number().min(0).max(10_000)),
  })).min(1).max(100),
}).superRefine((value, ctx) => {
  const weights = value.weights
  if (new Set(weights.map((entry) => entry.category_id.toLowerCase())).size !== weights.length) {
    ctx.addIssue({ code: 'custom', path: ['weights'], message: 'DUPLICATE_CATEGORIES' })
  }
  if (weights.reduce((total, entry) => total + entry.revenue_weight_bps, 0) > 10_000) {
    ctx.addIssue({ code: 'custom', path: ['weights'], message: 'WEIGHT_TOTAL' })
  }
})

export function validSettlement(rows: readonly Accrual[], confirmedAt: string | null, amountMinor: string) {
  const first = rows[0]
  const sum = summedMinor(rows.map((row) => row.amount_minor))
  if (!first || rows.length > 100 || !confirmedAt || !/^\d{1,16}$/.test(amountMinor) || sum === null) return null
  const at = Date.parse(confirmedAt)
  const amount = Number(amountMinor)
  if (!Number.isSafeInteger(amount) || amount <= 0 || sum !== BigInt(amount) || at > Date.now()) return null
  if (rows.some((row) => !row.is_test || row.settled || row.category_id !== first.category_id ||
    row.manager_id !== first.manager_id || Date.parse(row.occurred_at) > at)) return null
  return amount
}

import { z } from 'zod'
import type { components } from '../api/schema'

export const insuranceApi = '/api/v1/admin/insurance'
export const insuranceRoute = '/insurance'
export type Claim = components['schemas']['ClaimSummary']
export type ClaimDetail = components['schemas']['AdminClaimDetail']
export type ClaimPage = components['schemas']['InsuranceClaimPage']
export type Partner = components['schemas']['PartnerDetail']
export type Product = components['schemas']['ProductVersionDetail']
export type Policy = components['schemas']['InsurancePolicyDetail']
export type Coverage = components['schemas']['CoverageDetail']

export type PartnerInput = components['schemas']['PartnerInputRequest']
export type ProductInput = components['schemas']['ProductVersionInputRequest']
export type PolicyInput = components['schemas']['PolicyImportRequest']
export type CoverageInput = components['schemas']['CoverageConfirmationRequest']
export type ReferralInput = components['schemas']['ClaimReferralInputRequest']
export type DecisionInput = components['schemas']['ClaimDecisionInputRequest']
export type PayoutInput = components['schemas']['ClaimPayoutInputRequest']

export type Label = [ru: string, tk: string]
export type PickLabel = (ru: string, tk: string) => string

export const uuid = z.uuid()
const trimmed = z.string().trim()
const text = (max: number) => trimmed.min(1).max(max)
const slug = (max: number) => text(max).regex(/^[A-Za-z0-9_-]+$/)
const positiveVersion = z.int().min(1).max(2_147_483_647)
const amount = z.int().min(1).max(1_000_000_000_000)
const blankAsNull = <T>(validator: z.ZodType<T>) => z.preprocess(
  (value) => value === '' || value === undefined ? null : value, validator.nullable(),
)
const positive = (validator: z.ZodType<number>) => z.preprocess(
  (value) => typeof value === 'string' && /^\d+$/.test(value) ? Number(value) : value, validator,
)
const version = positive(positiveVersion)
const money = positive(amount)
const reason = text(500)
const reference = text(160)
const flag = z.enum(['true', 'false']).transform((value) => value === 'true')
const localTime = z.iso.datetime({ local: true }).transform((value, context) => {
  // Native datetime-local inputs use minute or second precision and omit the timezone.
  const source = value.length === 16 ? `${value}:00` : value
  const parsed = Date.parse(`${source}+05:00`)
  if (Number.isFinite(parsed)) return new Date(parsed).toISOString()
  context.addIssue({ code: 'custom', message: 'invalid-date' })
  return z.NEVER
})

export const partnerInput = z.object({
  code: slug(60), display_name: text(150), licence_reference: reference, reason,
}).transform((fields) => ({ ...fields, synthetic: true as const })) satisfies z.ZodType<PartnerInput>

export const productInput = z.object({
  partner_id: uuid,
  code: slug(60),
  display_name: text(150),
  category_id: uuid,
  terms_reference: reference,
  risk_codes: trimmed.transform((value) => value.split(',').map((item) => item.trim()))
    .pipe(z.array(slug(48)).min(1).max(40).refine((values) => new Set(values).size === values.length)),
  required_evidence: text(1000),
  report_within_seconds: version,
  appeal_within_seconds: blankAsNull(version),
  policy_duration_seconds: version,
  limit_minor: blankAsNull(money),
  valid_from: localTime,
  valid_until: localTime,
  reason,
}).refine((values) => values.valid_from < values.valid_until, {
  path: ['valid_until'],
}) satisfies z.ZodType<ProductInput>

export const policyInput = z.object({
  order_id: uuid, product_id: uuid, insured_id: uuid, beneficiary_id: uuid,
  external_reference: reference, terms_version: version, issued_at: localTime, starts_at: localTime,
  ends_at: localTime, risk_starts_at: localTime, evidence_id: uuid, reason,
}).refine((value) => value.issued_at <= value.starts_at && value.starts_at < value.ends_at
  && value.starts_at <= value.risk_starts_at && value.risk_starts_at < value.ends_at, {
  path: ['risk_starts_at'],
}) satisfies z.ZodType<PolicyInput>

export const coverageInput = z.object({
  order_id: uuid, order_version: version, policy_id: uuid, terms_version: version,
  risk_starts_at: localTime, risk_ends_at: localTime, evidence_id: uuid, reason,
}).refine((value) => value.risk_starts_at < value.risk_ends_at, { path: ['risk_ends_at'] })

export const referralInput = z.object({
  evidence_id: uuid, external_reference: reference, referred_at: localTime, reason,
}) satisfies z.ZodType<ReferralInput>

export const decisionInput = z.object({
  evidence_id: uuid, decision_reference: reference, approved: flag, decided_at: localTime, reason,
}) satisfies z.ZodType<DecisionInput>

export const payoutInput = z.object({
  evidence_id: uuid, external_reference: reference, amount_minor: money, paid_at: localTime, reason,
}) satisfies z.ZodType<PayoutInput>

const claimStates: Record<Claim['status'], Label> = {
  FILED: ['Заявление подано', 'Arza iberildi'],
  REFERRED: ['Передано страховщику', 'Ätiýaçlandyryja iberildi'],
  APPROVED: ['Страховщик одобрил заявление', 'Ätiýaçlandyryjy arzany tassyklady'],
  REJECTED: ['Страховщик отклонил заявление', 'Ätiýaçlandyryjy arzany ret etdi'],
  APPEALED: ['Апелляция подана', 'Şikaýat iberildi'],
  APPEAL_REFERRED: ['Апелляция передана страховщику', 'Şikaýat ätiýaçlandyryja iberildi'],
  PAID: ['Внешняя выплата подтверждена', 'Daşarky töleg tassyklandy'],
}

export function claimStatus(value: Claim['status'], pick: PickLabel) {
  return Object.hasOwn(claimStates, value) ? pick(...claimStates[value]) : value
}

const coverageStates: Record<Coverage['state'], Label> = {
  NOT_CONFIRMED: ['Покрытие не подтверждено', 'Gorag tassyklanmady'],
  PENDING: ['Подтверждение ожидается', 'Tassyklama garaşylýar'],
  CONFIRMED: ['Покрытие подтверждено', 'Gorag tassyklandy'],
  HISTORICAL: ['Историческое покрытие', 'Öňki gorag'],
  TEST_ONLY: ['Тестовое покрытие', 'Synag goragy'],
}

export function coverageStatus(value: Coverage['state'], pick: PickLabel) {
  return Object.hasOwn(coverageStates, value) ? pick(...coverageStates[value]) : value
}

export function minorAmount(value: number | null, currency: string, locale: string) {
  if (value === null) return '—'
  return `${new Intl.NumberFormat(locale, { minimumFractionDigits: 2, maximumFractionDigits: 2 }).format(value / 100)} ${currency}`
}

export function insuranceWriterEnabled(development: boolean, flag: unknown, hostname: string) {
  return development && flag === '1' && ['localhost', '127.0.0.1', '[::1]'].includes(hostname)
}

export function useInsuranceWrites() {
  return insuranceWriterEnabled(
    import.meta.env.DEV && __HYZMAT_LOCAL_TEST_UPSTREAM__, import.meta.env.VITE_HYZMAT_INSURANCE_TEST_WRITES, window.location.hostname,
  )
}

export function claimAction(status: Claim['status']) {
  switch (status) {
    case 'FILED':
    case 'APPEALED': return 'referral'
    case 'REFERRED':
    case 'APPEAL_REFERRED': return 'decision'
    case 'APPROVED': return 'payout'
    default: return null
  }
}

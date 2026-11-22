import type { components, operations } from '../api/schema'
import type { Locale } from '../i18n'

type Schema = components['schemas']
export type Body<Name extends keyof operations> = NonNullable<operations[Name]['requestBody']> extends
  { content: { 'application/json': infer Value } } ? Value : never

export type Receipt = Schema['CommandReceipt']
export type Configuration = Schema['BillingConfigurationDetails']
export type EffectiveFlags = Schema['PublicFeatureFlags']
export type AppConfig = Schema['AppConfig']
export type PlanCode = Schema['PlanCodeEnum']
export type PlanVersion = Schema['AdminPlanVersion']
export type Policy = Schema['BillingPolicyDetails']
export type Grant = Schema['AdminManualGrantDetails']
export type JobPolicy = Schema['JobBoardPolicyDetails']
export type ResultPage<T> = { readonly results: T[]; readonly next_cursor: string | null }
export type PaidPlan = Schema['PaidPlanCodeEnum']
export type PublicPlan = Schema['PublicPlan']

export const base = '/api/v1/admin/billing'
export const routes = {
  configuration: base + '/configuration',
  freeMode: base + '/free-mode',
  plans: base + '/plans',
  policies: base + '/policies',
  grants: base + '/manual-grants',
  jobs: base + '/job-board-policy',
} as const

export const planCodes = ['CLIENT_FREE', 'EXECUTOR_STANDARD', 'CLIENT_PRO', 'EXECUTOR_PRO'] as const satisfies readonly PlanCode[]
export const draftPlans = ['EXECUTOR_STANDARD', 'CLIENT_PRO', 'EXECUTOR_PRO'] as const satisfies readonly PaidPlan[]

export const planNames = {
  CLIENT_FREE: ['Клиентский Basic', 'Müşderi Basic'],
  EXECUTOR_STANDARD: ['Standard исполнителя', 'Ýerine ýetirijiniň Standard-y'],
  CLIENT_PRO: ['Клиентский Pro', 'Müşderi Pro'],
  EXECUTOR_PRO: ['Pro исполнителя', 'Ýerine ýetirijiniň Pro-sy'],
} as const satisfies Record<PlanCode, readonly [string, string]>

export const policyStates = {
  DRAFT: ['Черновик', 'Garalama'],
  PREVIEWED: ['Влияние рассчитано', 'Täsiri hasaplandy'],
  SCHEDULED: ['Запланирована', 'Meýilleşdirildi'],
  ACTIVE: ['Действует', 'Hereket edýär'],
  REVERTED: ['Заменена', 'Çalşyldy'],
  CANCELLED: ['Отменена', 'Ýatyryldy'],
  BLOCKED: ['Заблокирована', 'Petiklendi'],
} as const satisfies Record<Policy['state'], readonly [string, string]>

export const paidFlags = [
  'platform_subscription_sales_enabled', 'executor_paid_access_enforced',
  'client_pro_catalog_enabled', 'executor_pro_catalog_enabled',
] as const
export type PaidFlags = Pick<EffectiveFlags, typeof paidFlags[number]>

export const freePolicy = {
  platform_subscription_sales_enabled: false,
  executor_paid_access_enforced: false,
  client_pro_catalog_enabled: false,
  executor_pro_catalog_enabled: false,
  checkout_approval_reference: '',
} as const

export function provesFreePolicy(flags: PaidFlags | null | undefined) {
  return !!flags && paidFlags.every((key) => flags[key] === false)
}

export function effectiveAccess(flags: Pick<EffectiveFlags, 'platform_subscription_sales_enabled' | 'executor_paid_access_enforced'> | null | undefined) {
  if (!flags) return 'unknown'
  return flags.platform_subscription_sales_enabled === false && flags.executor_paid_access_enforced === false
    ? 'free' : 'commercial'
}

export function billPrice(value: number | null | undefined, currency: string | null | undefined, locale: Locale) {
  if (value == null || !Number.isSafeInteger(value) || value < 0 || !currency) return null
  const units = BigInt(value)
  const formatter = Intl.NumberFormat(locale === 'tk' ? 'tk-TM' : 'ru-RU')
  const separator = Intl.NumberFormat(locale === 'tk' ? 'tk-TM' : 'ru-RU').formatToParts(1.5)
    .find((part) => part.type === 'decimal')?.value ?? ','
  return `${formatter.format(units / 100n)}${separator}${String(units % 100n).padStart(2, '0')} ${currency}`
}

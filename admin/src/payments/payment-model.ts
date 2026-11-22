import type { components, operations } from '../api/schema'
import type { Locale } from '../i18n'

export type LedgerItem = components['schemas']['PaymentLedgerItem']
export type ReconciliationItem = components['schemas']['PaymentReconciliationItem']
export type LedgerPage = operations['listAdminPaymentTransactions']['responses'][200]['content']['application/json']
export type ReconciliationPage = operations['listAdminPaymentReconciliationEvents']['responses'][200]['content']['application/json']
type AdminRole = components['schemas']['RolesEnum']

export const ledgerApi = '/api/v1/admin/payment-transactions'
export const reconciliationApi = '/api/v1/admin/payment-reconciliation'

export function canReadLedger(roles: readonly AdminRole[]) {
  return roles.includes('SUPER_ADMIN') || roles.includes('FINANCE_VIEWER')
}

export function canReadReconciliation(roles: readonly AdminRole[]) {
  return roles.includes('SUPER_ADMIN')
}

export function paymentParams(params: URLSearchParams) {
  const rawLimit = params.get('limit') ?? '25'
  const numericLimit = /^\d{1,3}$/.test(rawLimit) ? Number(rawLimit) : undefined
  return {
    synthetic: params.get('synthetic') === 'true',
    limit: numericLimit && numericLimit <= 100 ? numericLimit : 25,
    cursor: params.get('cursor') || null,
  }
}

export function minorAmount(amount: number | null | undefined, locale: Locale) {
  if (typeof amount !== 'number' || !Number.isSafeInteger(amount)) {
    return locale === 'ru' ? 'Нет данных' : 'Maglumat ýok'
  }
  return new Intl.NumberFormat(locale === 'ru' ? 'ru-RU' : 'tk-TM', {
    maximumFractionDigits: 0,
  }).format(BigInt(amount))
}

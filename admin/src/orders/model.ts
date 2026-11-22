import type { components, operations } from '../api/schema'
import type { Locale } from '../i18n'
import { ashgabatToUtc, uuid } from '../shared/operations'

type Schema = components['schemas']
export type Order = Schema['AdminOrderDetail']
export type OrderRow = Schema['AdminOrderRow']
export type OrderEvent = Schema['AdminOrderEvent']
export type Term = Schema['AdminOrderTerm']
export type OrderContacts = Schema['AdminOrderContacts']
export type OrderTracking = Schema['AdminOrderTracking']
export type ProtectedOrderInput = Schema['AdminOrderProtectedReadRequest']
export type EscalationInput = Schema['AdminOrderCaseReasonRequest']
export type EscalationReceipt = Schema['OrderCommandReceipt']
export type ListQuery = NonNullable<operations['adminListOrders']['parameters']['query']>
export type OrderPage<T> = { results: T[]; next_cursor: string | null }

export const ordersApi = '/api/v1/admin/orders'
export const orderPath = (id: string) => '/orders/' + encodeURIComponent(id)

export const workflows = {
  HOME_SERVICE: ['Бытовые услуги', 'Durmuş hyzmatlary'],
  TAXI: ['Такси', 'Taksi'],
  DELIVERY: ['Доставка', 'Eltip bermek'],
} as const satisfies Record<Schema['AdminOrderWorkflowEnum'], readonly [string, string]>

export const statuses = {
  DRAFT: ['Черновик', 'Garalama'],
  SEARCHING: ['Поиск', 'Gözleg'],
  NEGOTIATING: ['Переговоры', 'Gepleşikler'],
  ASSIGNED: ['Назначен', 'Bellenen'],
  EN_ROUTE: ['В пути', 'Ýolda'],
  ARRIVED: ['На месте', 'Ýerinde'],
  IN_PROGRESS: ['В работе', 'Ýerine ýetirilýär'],
  AWAITING_CONFIRMATION: ['Ждёт подтверждения', 'Tassyklama garaşýar'],
  COMPLETED: ['Завершён', 'Tamamlanan'],
  CANCELLED: ['Отменён', 'Ýatyrylan'],
  EXPIRED: ['Истёк срок', 'Möhleti gutaran'],
} as const satisfies Record<Schema['OrderStatusEnum'], readonly [string, string]>

export const phases = {
  WAITING_PICKUP: ['Ожидается получение отправления', 'Iberileni almaga garaşylýar'],
  PICKED_UP: ['Отправление получено', 'Iberilen alyndy'],
  IN_TRANSIT: ['Отправление в пути', 'Iberilen ýolda'],
  RECIPIENT_UNAVAILABLE: ['Получатель недоступен', 'Alyjy elýeterli däl'],
  RETURNING: ['В процессе возврата', 'Yzyna gaýtarylýar'],
  DELIVERED: ['Доставлено', 'Eltip berildi'],
  RETURNED: ['Возвращено', 'Yzyna gaýtaryldy'],
  REQUESTED: ['Услуга запрошена', 'Hyzmat soraldy'],
  VISIT_AGREED: ['Выезд согласован', 'Sapar ylalaşyldy'],
  DIAGNOSTICS_IN_PROGRESS: ['Идёт диагностика', 'Anyklamak dowam edýär'],
  REPAIR_PROPOSED: ['Предложена смета работ', 'Işiň çykdajy hasaby teklip edildi'],
  DIAGNOSTICS_COMPLETE: ['Диагностика завершена', 'Anyklamak tamamlandy'],
  WORK_APPROVED: ['Работы согласованы', 'Işler ylalaşyldy'],
  WORK_IN_PROGRESS: ['Выполняются работы', 'Işler ýerine ýetirilýär'],
  REPORTED: ['Результат передан клиенту', 'Netije müşderä berildi'],
  CONFIRMED: ['Клиент подтвердил', 'Müşderi tassyklady'],
  PROBLEM_REPORTED: ['Сообщено о проблеме', 'Mesele barada habar berildi'],
  AUTO_CLOSED: ['Закрыт по таймеру', 'Wagt boýunça ýapyldy'],
  CANCELLED: statuses.CANCELLED,
} as const

export const serviceKinds = {
  PLUMBING: ['Сантехника', 'Santehnika'],
  ELECTRICAL: ['Электрика', 'Elektrik işleri'],
  CLEANING: ['Клининг', 'Arassaçylyk'],
  OTHER: ['Другая бытовая услуга', 'Başga durmuş hyzmaty'],
} as const

export function label(map: Record<string, readonly [string, string]>, key: string, pick: (ru: string, tk: string) => string) {
  const labels = Object.hasOwn(map, key) ? map[key] : undefined
  return labels ? pick(labels[0], labels[1]) : key
}

export function orderMoney(amount: number | null, currency: string, locale: Locale) {
  if (amount == null || !Number.isSafeInteger(amount) || amount < 0) return '—'
  return new Intl.NumberFormat(locale === 'ru' ? 'ru-RU' : 'tk-TM', {
    minimumFractionDigits: 2, maximumFractionDigits: 2,
  }).format(amount / 100) + ' ' + currency
}

export const listFilterNames = ['workflow', 'status', 'region_id', 'category_id', 'updated_from', 'updated_to'] as const
const areaFields = ['region_id', 'category_id'] as const
const timeFields = ['updated_from', 'updated_to'] as const

export function formFilters(data: FormData) {
  const result = new URLSearchParams()
  const workflow = String(data.get('workflow') ?? '')
  const status = String(data.get('status') ?? '')
  if (Object.hasOwn(workflows, workflow)) result.set('workflow', workflow)
  if (Object.hasOwn(statuses, status)) result.set('status', status)
  for (const field of areaFields) {
    const value = String(data.get(field) ?? '').trim()
    if (!value) continue
    if (!uuid.safeParse(value).success) return null
    result.set(field, value)
  }
  for (const field of timeFields) {
    const value = String(data.get(field) ?? '')
    if (!value) continue
    const timestamp = ashgabatToUtc(value)
    if (!timestamp) return null
    result.set(field, timestamp)
  }
  const from = result.get('updated_from')
  const to = result.get('updated_to')
  if (from && to) {
    const duration = Date.parse(to) - Date.parse(from)
    if (duration <= 0 || duration > 366 * 86_400_000) return null
  }
  return result
}

export function ashgabatField(value: string | null) {
  if (!value || !Number.isFinite(Date.parse(value))) return ''
  return new Date(Date.parse(value) + 5 * 3_600_000).toISOString().slice(0, 16)
}

export function queryFilters(search: URLSearchParams) {
  const params = new URLSearchParams({ limit: '40' })
  for (const name of [...listFilterNames, 'cursor']) {
    const value = search.get(name)
    if (value) params.set(name, value)
  }
  return params
}

/** Framework-independent checkout adapter. Inject the real app's authenticated transport.
 * No credentials, precise locations, or drafts are persisted by this module.
 */
export type Point = { latitude: number; longitude: number; address?: string; landmark?: string }
export type RideMode = 'URGENT' | 'STANDARD'
export type QuoteInput = { city_id: string; category_id: string; pickup: Point; dropoff: Point }
export type Quote = {
  quote_id: string; recommended_amount_minor: number; minimum_offer_minor: number
  maximum_offer_minor: number; rounding_minor: number; currency: 'TMT'
  server_time: string; expires_at: string; default_mode: RideMode; modes: RideMode[]
  distance_m: number; duration_seconds: number; traffic_aware: false; tariff_version: number
  rules: { urgent_search_seconds: number; standard_search_seconds: number; offer_seconds: number }
}
export type Receipt = { order_id: string; status_version: number; replayed: boolean }
export type Transport = <T>(path: string, options: {
  method: 'GET' | 'POST'; headers?: Record<string, string>; body?: unknown; signal?: AbortSignal
}) => Promise<T>
export type QuoteLease = { quote: Quote; input: QuoteInput; receivedAt: number }
export type BookingCommand = { key: string; body: {
  city_id: string; category_id: string; quote_id: string; ride_mode: RideMode
  detail: { pickup: Point; dropoff: Point; passenger_count: number; luggage_count: number }
  terms: { amount_minor: number; currency: 'TMT' }
} }

export function parseTmt(input: string): number {
  const text = input.trim().replace(',', '.')
  if (!/^\d{1,10}(\.\d{1,2})?$/.test(text)) throw new Error('Укажите сумму с точностью до 0,01 TMT.')
  const [whole, fraction = ''] = text.split('.')
  const amount = Number(whole) * 100 + Number(fraction.padEnd(2, '0'))
  if (!Number.isSafeInteger(amount) || amount > 1e12) throw new Error('Недопустимая сумма.')
  return amount
}
export function displayTmt(minor: number): string {
  if (!Number.isSafeInteger(minor) || minor < 0) throw new Error('Недопустимая сумма.')
  return `${Math.floor(minor / 100)}.${String(minor % 100).padStart(2, '0')}`
}
export function remaining(deadline: string, serverTime: string, elapsedMs: number): number {
  const value = Date.parse(deadline) - Date.parse(serverTime) - Math.max(0, elapsedMs)
  return Number.isFinite(value) ? Math.max(0, Math.ceil(value / 1000)) : 0
}
const clone = <T>(value: T): T => JSON.parse(JSON.stringify(value)) as T

export class TaxiClient {
  constructor(private readonly request: Transport,
    private readonly clock: () => number = () => performance.now(),
    private readonly newKey: () => string = () => crypto.randomUUID()) {}

  async quote(input: QuoteInput, signal?: AbortSignal): Promise<QuoteLease> {
    const captured = clone(input)
    const quote = await this.request<Quote>('/api/v1/taxi/quotes', { method: 'POST', body: captured, signal })
    return { quote, input: captured, receivedAt: this.clock() }
  }

  secondsLeft(lease: QuoteLease): number {
    return remaining(lease.quote.expires_at, lease.quote.server_time, this.clock() - lease.receivedAt)
  }

  prepareBooking(lease: QuoteLease, input: {
    mode?: RideMode; amount_minor?: number; passenger_count?: number; luggage_count?: number
  } = {}): BookingCommand {
    if (this.secondsLeft(lease) === 0) throw new Error('Стоимость устарела. Обновите расчёт и подтвердите его.')
    const amount = input.amount_minor ?? lease.quote.recommended_amount_minor
    const mode = input.mode ?? lease.quote.default_mode
    if (!lease.quote.modes.includes(mode)) throw new Error('Недопустимый режим.')
    if (!Number.isSafeInteger(amount) || amount < lease.quote.minimum_offer_minor ||
        amount > lease.quote.maximum_offer_minor || amount % lease.quote.rounding_minor !== 0)
      throw new Error('Цена выходит за допустимый диапазон или шаг изменения.')
    return { key: this.newKey(), body: clone({ city_id: lease.input.city_id,
      category_id: lease.input.category_id, quote_id: lease.quote.quote_id, ride_mode: mode,
      detail: { pickup: lease.input.pickup, dropoff: lease.input.dropoff,
        passenger_count: input.passenger_count ?? 1, luggage_count: input.luggage_count ?? 0 },
      terms: { amount_minor: amount, currency: 'TMT' as const } }) }
  }

  // Freeze/capture this command BEFORE the first network attempt. Retry the SAME command/key.
  // Do not revalidate quote expiry here: a successful but lost response must still be replayable.
  book(command: BookingCommand): Promise<Receipt> {
    return this.request<Receipt>('/api/v1/taxi/bookings', { method: 'POST',
      headers: { 'Idempotency-Key': command.key }, body: clone(command.body) })
  }

  prepareSelectOffer(orderId: string, version: number, offer: {
    id: string; search_round: number; agreement_version: number
  }): () => Promise<Receipt> {
    if (!Number.isSafeInteger(version) || version < 1) throw new Error('Обновите заказ.')
    const path = `/api/v1/orders/${encodeURIComponent(orderId)}/select-offer`
    const headers = { 'If-Match': `"${version}"`, 'Idempotency-Key': this.newKey() }
    const body = { offer_id: offer.id, search_round: offer.search_round, agreement_version: offer.agreement_version }
    return () => this.request<Receipt>(path, { method: 'POST', headers: { ...headers }, body: { ...body } })
  }
}

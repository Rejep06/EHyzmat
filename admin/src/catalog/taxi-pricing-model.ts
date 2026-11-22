export type FareRules = {
  base_minor: number; per_km_minor: number; per_minute_minor: number
  minimum_minor: number; maximum_minor: number; rounding_minor: number
  offer_floor_bps: number; offer_ceiling_bps: number; quote_seconds: number
  urgent_search_seconds: number; standard_search_seconds: number
  invitation_seconds: number; offer_seconds: number; max_distance_m: number
}
export type Tariff = {
  id: string; city_id: string; category_id: string; version: number; enabled: boolean
  rules: FareRules; reason: string; created_at: string
}
export type TariffPage = { current: Tariff | null; history: Tariff[] }
export type Checkout = {
  order_id: string; status: string; status_version: number; server_time: string
  ride_mode: 'URGENT' | 'STANDARD' | null; search_expires_at: string | null
  search_remaining_seconds: number; search_expired: boolean; requires_client_confirmation: boolean
  recommended_amount_minor: number | null; initial_amount_minor: number | null
  price_source: 'SERVER' | 'CLIENT' | null; tariff_version: number | null
  distance_m: number | null; duration_seconds: number | null; traffic_aware: false
  minimum_offer_minor: number | null; maximum_offer_minor: number | null
  rounding_minor: number | null; offer_seconds: number
}

// Parse human-entered TMT without floating-point monetary arithmetic.
export function tmtToMinor(input: string): number {
  const text = input.trim().replace(',', '.')
  if (!/^\d{1,10}(\.\d{1,2})?$/.test(text)) throw new Error('Invalid TMT amount')
  const [whole, fraction = ''] = text.split('.')
  const amount = Number(whole) * 100 + Number(fraction.padEnd(2, '0'))
  if (!Number.isSafeInteger(amount) || amount > 1e12) throw new Error('Amount out of range')
  return amount
}
export function minorToInput(value: number): string {
  if (!Number.isSafeInteger(value) || value < 0) throw new Error('Invalid minor units')
  return `${Math.floor(value / 100)}.${String(value % 100).padStart(2, '0')}`
}
export function remainingSeconds(expiresAt: string | null, serverAtFetch: string,
  elapsedMilliseconds: number): number {
  if (!expiresAt) return 0
  const delta = Date.parse(expiresAt) - Date.parse(serverAtFetch) - Math.max(0, elapsedMilliseconds)
  return Number.isFinite(delta) ? Math.max(0, Math.ceil(delta / 1000)) : 0
}

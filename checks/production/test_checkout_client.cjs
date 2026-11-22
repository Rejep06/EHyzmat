const { test } = require('node:test')
const assert = require('node:assert/strict')
const path = require('node:path')
const { TaxiClient, parseTmt, displayTmt, remaining } = require(path.join(process.env.HYZMAT_CHECKOUT_JS, 'integrations/customer-taxi/taxi-client.js'))
const model = require(path.join(process.env.HYZMAT_CHECKOUT_JS, 'admin/src/catalog/taxi-pricing-model.js'))
const input = { city_id: 'city', category_id: 'taxi', pickup: { latitude: 37.95, longitude: 58.38 }, dropoff: { latitude: 37.97, longitude: 58.40 } }
const quote = { quote_id: 'quote', recommended_amount_minor: 1800, minimum_offer_minor: 1500, maximum_offer_minor: 5400,
  rounding_minor: 100, currency: 'TMT', server_time: '2026-11-17T12:00:00Z', expires_at: '2026-11-17T12:05:00Z',
  default_mode: 'URGENT', modes: ['URGENT', 'STANDARD'], distance_m: 2500, duration_seconds: 360,
  traffic_aware: false, tariff_version: 1, rules: { urgent_search_seconds: 120, standard_search_seconds: 300, offer_seconds: 60 } }

test('money parser exact, both decimal separators', () => {
  for (const parser of [parseTmt, model.tmtToMinor]) {
    assert.equal(parser('18,01'), 1801); assert.equal(parser('0.29'), 29); assert.equal(parser(' 18 '), 1800)
    for (const text of ['', 'NaN', '1e3', '-1', '1.234', 'Infinity', '1,2.3']) assert.throws(() => parser(text))
  }
})
test('minor money formatting has two digits', () => {
  for (const format of [displayTmt, model.minorToInput]) {
    assert.equal(format(1), '0.01'); assert.equal(format(1800), '18.00'); assert.throws(() => format(1.5))
  }
})
test('timers based on server time plus elapsed, never device wall-clock', () => {
  for (const calc of [remaining, model.remainingSeconds]) {
    assert.equal(calc(quote.expires_at, quote.server_time, 0), 300)
    assert.equal(calc(quote.expires_at, quote.server_time, 300001), 0)
    assert.equal(calc(quote.expires_at, quote.server_time, -1), 300)
    assert.equal(calc('invalid', quote.server_time, 0), 0)
  }
})
test('defaults come from server quote', async () => {
  const client = new TaxiClient(async () => structuredClone(quote), () => 100, () => 'stable-key')
  const lease = await client.quote(input)
  const command = client.prepareBooking(lease)
  assert.equal(command.body.terms.amount_minor, 1800)
  assert.equal(command.body.ride_mode, 'URGENT')
  assert.equal(command.key, 'stable-key')
})
test('client can change price and choose STANDARD', async () => {
  const client = new TaxiClient(async () => structuredClone(quote), () => 100, () => 'stable-key')
  const command = client.prepareBooking(await client.quote(input), { mode: 'STANDARD', amount_minor: 2200 })
  assert.equal(command.body.ride_mode, 'STANDARD'); assert.equal(command.body.terms.amount_minor, 2200)
})
test('invalid price or mode never sends booking', async () => {
  const client = new TaxiClient(async () => structuredClone(quote), () => 0, () => 'key')
  const lease = await client.quote(input)
  for (const amount of [1400, 1801, 5500, NaN, 1.5]) assert.throws(() => client.prepareBooking(lease, { amount_minor: amount }))
  assert.throws(() => client.prepareBooking(lease, { mode: 'DIRECT' }))
})
test('expired quote cannot prepare a new booking', async () => {
  let now = 0
  const client = new TaxiClient(async () => structuredClone(quote), () => now, () => 'key')
  const lease = await client.quote(input); now = 300000
  assert.throws(() => client.prepareBooking(lease))
})
test('captured route does not change with the map input', async () => {
  const local = structuredClone(input)
  const client = new TaxiClient(async () => structuredClone(quote), () => 0, () => 'key')
  const lease = await client.quote(local); local.pickup.latitude = 39
  assert.equal(client.prepareBooking(lease).body.detail.pickup.latitude, 37.95)
})
test('lost response retries the original body and key even after quote expires', async () => {
  let now = 0, calls = []
  const client = new TaxiClient(async (url, opts) => {
    if (url.endsWith('/quotes')) return structuredClone(quote)
    calls.push(structuredClone(opts)); if (calls.length === 1) throw new Error('network timeout')
    return { order_id: 'order', status_version: 2, replayed: true }
  }, () => now, () => 'unchanged-key')
  const command = client.prepareBooking(await client.quote(input))
  await assert.rejects(client.book(command)); now = 900000
  const response = await client.book(command)
  assert.equal(response.replayed, true); assert.deepEqual(calls[0], calls[1])
})
test('offer selection repeats exact offer version and key', async () => {
  const calls = []
  const client = new TaxiClient(async (url, options) => { calls.push({ url, options }); return {} }, () => 0, () => 'key')
  const select = client.prepareSelectOffer('order', 4, { id: 'offer', search_round: 1, agreement_version: 3 })
  await select(); await select()
  assert.deepEqual(calls[0], calls[1]); assert.equal(calls[0].options.headers['If-Match'], '"4"')
  assert.equal(calls[0].options.body.agreement_version, 3)
})

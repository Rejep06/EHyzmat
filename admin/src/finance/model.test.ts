import { describe, expect, it } from 'vitest'
import { minorString, reportRange, ruleSchema, summedMinor, validSettlement, type Accrual } from './model'

describe('finance amount and form validation', () => {
  it('preserves exact minor units, signed adjustments and unknown values', () => {
    expect(minorString(Number.MAX_SAFE_INTEGER, 'ru')?.replace(/\s/g, '')).toBe('90071992547409,91TMT')
    expect(minorString(-101, 'ru')).toBe('-1,01 TMT')
    expect(minorString(null, 'ru')).toBeNull()
    expect(minorString(Number.MAX_SAFE_INTEGER + 1, 'ru')).toBeNull()
    expect(summedMinor([Number.MAX_SAFE_INTEGER, 1])).toBe(9_007_199_254_740_992n)
  })

  it('reads half-open Ashgabat periods up to 92 days', () => {
    expect(reportRange('2030-01-01T00:00', '2030-01-02T00:00')).toEqual({
      start_at: '2029-12-31T19:00:00.000Z', end_at: '2030-01-01T19:00:00.000Z',
    })
    expect(reportRange('2030-01-01T00:00', '2030-01-01T00:00')).toBeNull()
    expect(reportRange('2030-01-01T00:00', '2030-04-05T00:00')).toBeNull()
  })

  it('forbids duplicate categories and overallocated revenue weights', () => {
    const a = '3be1166b-d1ea-4fa6-ad42-a494e79e8725'
    const b = '126d0290-f900-4e10-b782-da7d1fa9be16'
    const rule = { effective_at: '2099-03-01T00:00', terms_reference: 'Fixture terms', reason: 'Fixture approval' }
    const weight = { category_id: a, revenue_weight_bps: '7000', reward_rate_bps: '1500' }
    expect(ruleSchema.safeParse({ ...rule, weights: [weight] }).success).toBe(true)
    expect(ruleSchema.safeParse({ ...rule, weights: [weight, { ...weight, revenue_weight_bps: '3000' }] }).success).toBe(false)
    expect(ruleSchema.safeParse({ ...rule, weights: [weight, { ...weight, category_id: b }] }).success).toBe(false)
  })

  it('accepts only synthetic same-author/category settlement totals', () => {
    const row: Accrual = {
      id: 'a', calculation_id: 'calculation', category_id: 'category', manager_id: 'manager',
      amount_minor: 110, occurred_at: '2000-01-01T00:00:00Z', is_test: true, settled: false,
    }
    const date = '2000-01-01T00:30:00Z'
    const correction = { ...row, id: 'b', amount_minor: -10 }
    expect(validSettlement([row, correction], date, '100')).toBe(100)
    expect(validSettlement([row, { ...correction, is_test: false }], date, '100')).toBeNull()
    expect(validSettlement([row, { ...correction, category_id: 'other' }], date, '100')).toBeNull()
    expect(validSettlement([row], date, '100')).toBeNull()
  })
})

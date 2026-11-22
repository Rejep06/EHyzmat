import { describe, expect, it } from 'vitest'
import { billPrice, effectiveAccess, freePolicy, paidFlags, provesFreePolicy } from './billing-model'

describe('billing display and free-policy boundaries', () => {
  it('marks only entirely free target policies as safe to schedule', () => {
    expect(provesFreePolicy(freePolicy)).toBe(true)
    expect(provesFreePolicy(null)).toBe(false)
    for (const flag of paidFlags) expect(provesFreePolicy({ ...freePolicy, [flag]: true })).toBe(false)
  })

  it('does not present unavailable effective configuration as free', () => {
    expect(effectiveAccess(undefined)).toBe('unknown')
    expect(effectiveAccess(freePolicy)).toBe('free')
    expect(effectiveAccess({ platform_subscription_sales_enabled: false, executor_paid_access_enforced: true })).toBe('commercial')
  })

  it('formats known TMT minor units accurately and distinguishes unknown from zero', () => {
    expect(billPrice(101, 'TMT', 'ru')).toBe('1,01 TMT')
    expect(billPrice(0, 'TMT', 'ru')).toBe('0,00 TMT')
    expect(billPrice(null, 'TMT', 'ru')).toBeNull()
    expect(billPrice(Number.MAX_SAFE_INTEGER + 1, 'TMT', 'ru')).toBeNull()
  })
})

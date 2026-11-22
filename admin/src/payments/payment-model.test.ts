import { preciseMinorAmount } from '../shared/money'
import { describe, expect, it } from 'vitest'
import { canReadLedger, canReadReconciliation, minorAmount, paymentParams } from './payment-model'

describe('payment display', () => {
  it('keeps exact safe integer minor units, including the Stage 9 processing ceiling', () => {
    const compact = (value: string) => value.replace(/\s/g, '')
    expect(compact(minorAmount(1000000000000, 'ru'))).toBe('1000000000000')
    expect(compact(minorAmount(123456789012, 'tk'))).toBe('123456789012')
    expect(minorAmount(0, 'ru')).toBe('0')
  })

  it('presents missing or invalid values separately from zero', () => {
    expect(minorAmount(null, 'ru')).toBe('Нет данных')
    expect(minorAmount(undefined, 'tk')).toBe('Maglumat ýok')
    expect(minorAmount(Number.MAX_SAFE_INTEGER + 1, 'ru')).toBe('Нет данных')
    expect(minorAmount(1.05, 'ru')).toBe('Нет данных')
  })
})

describe('payment query and role projection', () => {
  it('opts in to synthetic reads only through the backend boolean spelling', () => {
    expect(paymentParams(new URLSearchParams('synthetic=true&limit=100&cursor=a%2Bb'))).toEqual({
      synthetic: true, limit: 100, cursor: 'a+b',
    })
    expect(paymentParams(new URLSearchParams('synthetic=1&limit=1.5'))).toEqual({
      synthetic: false, limit: 25, cursor: null,
    })
    expect(paymentParams(new URLSearchParams('synthetic=false&limit=101'))).toEqual({
      synthetic: false, limit: 25, cursor: null,
    })
  })

  it('separates the finance-viewer role gate from the owner reconciliation role gate', () => {
    expect(canReadLedger(['FINANCE_VIEWER'])).toBe(true)
    expect(canReadReconciliation(['FINANCE_VIEWER'])).toBe(false)
    expect(canReadLedger(['INSURANCE_OPERATOR', 'SUPPORT'])).toBe(false)
    expect(canReadLedger(['SUPER_ADMIN'])).toBe(true)
    expect(canReadReconciliation(['SUPER_ADMIN'])).toBe(true)
  })
})

it('formats exact 19-digit audited payment amounts without floating point rounding', () => {
  expect(preciseMinorAmount('9007199254740993123', 'en-US')).toBe('9,007,199,254,740,993,123')
  expect(preciseMinorAmount('0', 'en-US')).toBe('0')
  expect(preciseMinorAmount('-1', 'en-US')).toBe('—')
})

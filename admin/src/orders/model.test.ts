import { describe, expect, it } from 'vitest'
import { ashgabatField, formFilters, orderMoney, queryFilters } from './model'

describe('order filters and money', () => {
  it('keeps the original filters with an opaque cursor and drops unknown keys', () => {
    const query = queryFilters(new URLSearchParams('workflow=TAXI&status=COMPLETED&cursor=signed&ignore=1&limit=100'))
    expect(query.toString()).toBe('limit=40&workflow=TAXI&status=COMPLETED&cursor=signed')
  })

  it('round trips valid time filters using the Ashgabat business timezone', () => {
    const inputs = new FormData()
    inputs.set('updated_from', '2026-11-15T18:30')
    inputs.set('updated_to', '2026-11-16T08:45')
    const result = formFilters(inputs)
    expect(result?.get('updated_from')).toBe('2026-11-15T13:30:00.000Z')
    expect(ashgabatField(result?.get('updated_to') ?? null)).toBe('2026-11-16T08:45')
    inputs.set('updated_to', '2026-11-15T11:45')
    expect(formFilters(inputs)).toBeNull()
  })

  it('distinguishes missing terms from a confirmed zero while retaining minor units', () => {
    expect(orderMoney(0, 'TMT', 'ru')).toBe('0,00 TMT')
    expect(orderMoney(101, 'TMT', 'ru')).toBe('1,01 TMT')
    expect(orderMoney(null, 'TMT', 'ru')).toBe('—')
  })
})

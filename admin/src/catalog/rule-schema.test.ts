import { describe, expect, it } from 'vitest'
import { assignments, parseOrderForm, pricing, proposalSteps } from './rule-schema'

describe('catalog workflow rules', () => {
  it('offers only direct assignment and fixed price for appointments', () => {
    expect(assignments.APPOINTMENT).toEqual(['DIRECT'])
    expect(pricing.APPOINTMENT).toEqual(['FIXED'])
  })

  it('offers no administrative transition from an approved proposal', () => {
    expect(proposalSteps('SUBMITTED')).toEqual(['IN_REVIEW'])
    expect(proposalSteps('IN_REVIEW')).toEqual(['NEEDS_INFORMATION', 'APPROVED', 'REJECTED'])
    expect(proposalSteps('APPROVED')).toEqual([])
  })

  it('accepts a field with bounded numbers and renders it as a safe form shape', () => {
    expect(parseOrderForm('{"type":"object","properties":{"floor":{"type":"integer","minimum":0,"maximum":20}},"required":["floor"]}')).toMatchObject({
      valid: true, schema: { properties: { floor: { maximum: 20 } } },
    })
  })

  it('rejects unsupported properties and evaluates no references or expressions', () => {
    expect(parseOrderForm('{"type":"object","properties":{"external":{"$ref":"https://example.test/schema"}}}')).toEqual({ valid: false })
    expect(parseOrderForm('{"type":"object","properties":{"price":{"type":"integer","minimum":0,"maximum":99,"expression":"1+1"}}}')).toEqual({ valid: false })
    expect(parseOrderForm('{"type":"object","properties":{},"required":["missing"]}')).toEqual({ valid: false })
  })
})

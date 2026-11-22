import { describe, expect, it } from 'vitest'
import {
  claimAction, claimStatus, coverageInput, coverageStatus, insuranceWriterEnabled, minorAmount,
  partnerInput, payoutInput, policyInput, referralInput,
} from './contract'

const doc = 'c8a47d57-bb84-42d3-8ac5-754ecb16018d'
const common = { evidence_id: doc, external_reference: 'SYNTHETIC-DOCUMENT', reason: 'Isolated test' }
const ru = (value: string) => value

describe('insurance Stage 9 contract', () => {
  it('never enables browser write mode outside explicit local development', () => {
    expect(insuranceWriterEnabled(true, '1', 'localhost')).toBe(true)
    expect(insuranceWriterEnabled(false, '1', 'localhost')).toBe(false)
    expect(insuranceWriterEnabled(true, undefined, 'localhost')).toBe(false)
    expect(insuranceWriterEnabled(true, '1', 'example.com')).toBe(false)
    expect(partnerInput.parse({
      code: 'fixture', display_name: 'Fixture', licence_reference: 'FIXTURE', reason: 'test', synthetic: false,
    }).synthetic).toBe(true)
  })

  it('validates historical policy and coverage dates in Ashgabat time', () => {
    const dates = {
      issued_at: '2026-11-08T09:00', starts_at: '2026-11-08T10:00',
      ends_at: '2026-11-09T10:00', risk_starts_at: '2026-11-08T11:05',
    }
    const policy = policyInput.parse({
      ...common, ...dates, terms_version: '1', order_id: doc, product_id: doc, insured_id: doc, beneficiary_id: doc,
    })
    expect(policy.risk_starts_at).toBe('2026-11-08T06:05:00.000Z')
    expect(policyInput.safeParse({ ...policy, ...dates, risk_starts_at: '2026-11-09T10:00' }).success).toBe(false)
    expect(coverageInput.safeParse({
      order_id: doc, order_version: '3', policy_id: doc, terms_version: '1', ...common,
      risk_starts_at: '2026-11-08T11:04', risk_ends_at: '2026-11-08T11:04',
    }).success).toBe(false)
  })

  it('requires a document for referral and uses exact minor units for external payment', () => {
    expect(referralInput.safeParse({ reason: 'Missing evidence' }).success).toBe(false)
    const payment = payoutInput.parse({ ...common, amount_minor: '1234', paid_at: '2026-11-08T11:04:27' })
    expect(payment.paid_at).toBe('2026-11-08T06:04:27.000Z')
    expect(payment.amount_minor).toBe(1234)
    expect(minorAmount(payment.amount_minor, 'TMT', 'ru-RU')).toBe('12,34 TMT')
    expect(minorAmount(null, 'TMT', 'ru-RU')).toBe('—')
  })

  it('distinguishes completed decision, confirmed payment and test coverage', () => {
    expect(claimAction('APPROVED')).toBe('payout')
    expect(claimAction('APPEALED')).toBe('referral')
    expect(claimAction('APPEAL_REFERRED')).toBe('decision')
    expect(claimAction('PAID')).toBeNull()
    expect(claimStatus('APPROVED', ru)).not.toContain('выплата')
    expect(coverageStatus('TEST_ONLY', ru)).toBe('Тестовое покрытие')
  })
})

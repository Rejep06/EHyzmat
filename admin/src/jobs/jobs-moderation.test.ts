import { describe, expect, it } from 'vitest'
import { employerDecisions, reportDecisions, vacancyDecisions, vacancyInterventions } from './jobs-queries'
import { jobLabel, jobSalary } from './labels'

const ru = (russian: string) => russian

describe('Jobs stage 9 moderation', () => {
  it('uses the current pending revision before offering a vacancy decision', () => {
    expect(vacancyDecisions({ status: 'PENDING_REVIEW', review_state: 'PENDING' }))
      .toEqual(['PUBLISH', 'NEEDS_INFORMATION', 'REJECT'])
    for (const review_state of [null, 'SUPERSEDED', 'NEEDS_INFORMATION', 'APPROVED'] as const) {
      expect(vacancyDecisions({ status: 'PENDING_REVIEW', review_state })).toEqual([])
    }
    expect(vacancyDecisions({ status: 'PUBLISHED', review_state: 'APPROVED' })).toEqual([])
  })

  it('offers supported employer and vacancy-report transitions', () => {
    expect(employerDecisions('PENDING_REVIEW')).toEqual(['VERIFY', 'NEEDS_INFORMATION', 'REJECT'])
    expect(employerDecisions('VERIFIED')).toEqual(['SUSPEND'])
    expect(employerDecisions('SUSPENDED')).toEqual(['VERIFY'])
    expect(employerDecisions('DRAFT')).toEqual([])
    expect(reportDecisions('OPEN')).toEqual(['UPHOLD', 'DISMISS'])
    expect(reportDecisions('UPHELD')).toEqual([])
  })

  it('shows only the intervention commands authorized by the server detail', () => {
    expect(vacancyInterventions({ available_interventions: [] })).toEqual([])
    expect(vacancyInterventions({ available_interventions: ['PAUSE', 'CLOSE'] })).toEqual(['PAUSE', 'CLOSE'])
    expect(vacancyInterventions({ available_interventions: ['CLOSE'] })).toEqual(['CLOSE'])
  })

  it('keeps missing salary distinct from a minor-unit value and tolerates new enum values', () => {
    expect(jobSalary(null, 'ru', ru)).toBe('Не указана')
    expect(jobSalary({ amount_min_minor: 125, amount_max_minor: 250, currency: 'TMT', pay_period: 'PROJECT' }, 'ru', ru))
      .toBe('1,25 – 2,5 TMT · за проект')
    expect(jobLabel('NEW_SERVER_STATUS', ru)).toBe('NEW_SERVER_STATUS')
  })
})

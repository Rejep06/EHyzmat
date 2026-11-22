import { describe, expect, it } from 'vitest'
import {
  applicationPurposes, exportForm, jobAccessForm, parseApplicationFilters, serializeApplicationFilters,
} from './privateJobs'

const region = 'b3347f87-13ea-41b0-a083-1828af11c939'
const vacancy = 'bb8cedbc-e25f-4b75-b796-ed65813915d5'
const input = {
  region_id: region,
  created_from: '2026-01-01T06:30',
  created_before: '2026-02-01T06:30',
  reason: '  Проверка обращения  ',
}

describe('private Jobs contracts', () => {
  it('sends valid list filters and preserves an opaque cursor without including reasons', () => {
    const params = new URLSearchParams({
      region_id: region, vacancy_id: vacancy, cursor: 'server+token/==', status: 'INTERVIEW',
      purpose: applicationPurposes[0], created_from: input.created_from,
    })
    const actual = serializeApplicationFilters(parseApplicationFilters(params))
    expect(Object.fromEntries(actual)).toEqual({
      region_id: region, vacancy_id: vacancy, cursor: 'server+token/==', status: 'INTERVIEW',
    })
    expect(parseApplicationFilters(new URLSearchParams({
      region_id: 'invalid', vacancy_id: 'invalid', status: 'UNRECOGNIZED',
    }))).toEqual({ region_id: undefined, vacancy_id: undefined, status: undefined, cursor: undefined })
  })

  it('validates a purpose and keeps the Unicode reason for the POST body', () => {
    for (const purpose of applicationPurposes) {
      expect(jobAccessForm.parse({ purpose, reason: '  Сверка материалов дела · ýörite  ' })).toEqual({
        purpose, reason: 'Сверка материалов дела · ýörite',
      })
    }
    expect(jobAccessForm.safeParse({ purpose: 'UNKNOWN_PURPOSE', reason: 'Case' }).success).toBe(false)
    expect(jobAccessForm.safeParse({ purpose: 'CASE_REVIEW', reason: '  ' }).success).toBe(false)
  })

  it('converts a 31-day Ashgabat wall-clock interval into UTC and trims the reason', () => {
    expect(exportForm.parse(input)).toEqual({
      region_id: region,
      created_from: '2026-01-01T01:30:00.000Z',
      created_before: '2026-02-01T01:30:00.000Z',
      reason: 'Проверка обращения',
    })
  })

  it('rejects a reversed or oversized interval and requires an audit reason', () => {
    expect(exportForm.safeParse({ ...input, created_before: input.created_from }).success).toBe(false)
    expect(exportForm.safeParse({ ...input, created_before: '2026-02-01T06:31' }).success).toBe(false)
    expect(exportForm.safeParse({ ...input, reason: '  ' }).success).toBe(false)
  })
})

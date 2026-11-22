import { describe, expect, it } from 'vitest'
import { appointmentRange, ashgabatInput, localAppointmentTime } from './appointment-model'

describe('appointment windows', () => {
  it('uses Ashgabat time for operators and sends a real UTC timestamp', () => {
    expect(ashgabatInput('2026-11-17T20:20:00Z')).toBe('2026-11-18T01:20')
    expect(localAppointmentTime('2026-11-18T01:20')).toBe('2026-11-17T20:20:00.000Z')
  })

  it('rejects invalid and normalized input values', () => {
    expect(ashgabatInput('')).toBe('')
    expect(localAppointmentTime('2026-02-30T09:00')).toBeNull()
    expect(localAppointmentTime('2026-11-18')).toBeNull()
  })

  it('allows at most 31 days and requires a positive range', () => {
    const start = '2026-10-01T00:00:00Z'
    expect(appointmentRange(start, '2026-11-01T00:00:00Z')).toBe(true)
    expect(appointmentRange(start, '2026-11-01T00:01:00Z')).toBe(false)
    expect(appointmentRange(start, start)).toBe(false)
  })
})

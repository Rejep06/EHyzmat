import type { components } from '../api/schema'
import { ashgabatToUtc } from '../shared/operations'

type Schema = components['schemas']
export type Booking = Schema['AdminAppointmentBooking']
export type BookingDetail = Schema['AdminAppointmentDetail']
export type BookingAction = Schema['AdminAppointmentDetailAvailableActionsEnum']
export type CancelInput = Schema['AdminAppointmentReasonRequest']
export type RescheduleInput = Schema['AdminAppointmentRescheduleRequest']
export type BookingReceipt = Schema['AppointmentCommandReceipt']
export type CalendarSlot = Schema['AdminAppointmentCalendarItem']
export type Provider = Schema['AdminAppointmentProvider']
export type Branch = Schema['AdminAppointmentBranch']
export type Resource = Schema['AdminAppointmentResource']
export type Service = Schema['AdminAppointmentService']
export type Revision = Schema['AdminAppointmentRevision']
export type AppointmentPage<T> = { results: T[]; next_cursor: string | null }

export const appointmentsUi = '/appointments'
export const appointmentApis = {
  bookings: '/api/v1/admin/appointments',
  calendar: '/api/v1/admin/appointment-calendar',
  providers: '/api/v1/admin/appointment-providers',
  branches: '/api/v1/admin/appointment-branches',
  resources: '/api/v1/admin/appointment-resources',
  services: '/api/v1/admin/appointment-services',
} as const

export const bookingStatuses = ['CONFIRMED', 'CHECKED_IN', 'IN_SERVICE', 'COMPLETED', 'CANCELLED', 'NO_SHOW'] as const satisfies readonly Booking['status'][]

const dayMs = 86_400_000
const ashgabatClock = new Intl.DateTimeFormat('sv-SE', {
  timeZone: 'Asia/Ashgabat', year: 'numeric', month: '2-digit', day: '2-digit',
  hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
})

export function ashgabatInput(value: string | number | Date) {
  const date = new Date(value)
  if (!Number.isFinite(date.getTime())) return ''
  return ashgabatClock.format(date).replace(' ', 'T')
}

export function localAppointmentTime(value: string) {
  const utc = ashgabatToUtc(value)
  return utc && ashgabatInput(utc) === value ? utc : null
}

export function appointmentRange(startsAt: string, endsAt: string) {
  const start = Date.parse(startsAt)
  const end = Date.parse(endsAt)
  return end > start && end - start <= dayMs * 31
}

export function calendarWindow() {
  const firstDay = ashgabatInput(Date.now()).slice(0, 10) + 'T00:00'
  const first = localAppointmentTime(firstDay)!
  return { starts_at: first, ends_at: new Date(Date.parse(first) + dayMs * 7).toISOString() }
}

export function bookingHref(bookingId: string) {
  return appointmentsUi + '/bookings/' + encodeURIComponent(bookingId)
}

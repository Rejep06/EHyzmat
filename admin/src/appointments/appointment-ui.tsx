import type { ReactNode } from 'react'
import { useSearchParams } from 'react-router-dom'
import { ApiError } from '../api/http'
import { useLanguage } from '../i18n'
import { ApiNotice, CursorNav, FetchStatus, Panel, queryPath, useScopedRead } from '../shared/operations'
import type { AppointmentPage, Booking } from './appointment-model'

export type Translate = ReturnType<typeof useLanguage>['pick']

const statuses: Record<Booking['status'], [string, string]> = {
  CONFIRMED: ['Подтверждена', 'Tassyklandy'],
  CHECKED_IN: ['Клиент прибыл', 'Müşderi geldi'],
  IN_SERVICE: ['Услуга оказывается', 'Hyzmat ýerine ýetirilýär'],
  COMPLETED: ['Завершена', 'Tamamlandy'],
  CANCELLED: ['Отменена', 'Ýatyryldy'],
  NO_SHOW: ['Неявка', 'Gelmedi'],
}

export function bookingStatus(status: Booking['status'], pick: Translate) {
  const names = statuses[status]
  return names ? pick(names[0], names[1]) : status
}

export function AppointmentTable({ columns, children }: { columns: string[]; children: ReactNode }) {
  const { pick } = useLanguage()
  return <div className="op-table appointment-table" role="region" aria-label={pick('Таблица результатов', 'Netijeler tablisasy')} tabIndex={0}>
    <table>
      <thead><tr>{columns.map((label) => <th scope="col" key={label}>{label}</th>)}</tr></thead>
      <tbody>{children}</tbody>
    </table>
  </div>
}

export function PageCollection<T>({ endpoint, filters = {}, render }: {
  endpoint: string | null
  filters?: Record<string, string | undefined>
  render: (rows: T[]) => ReactNode
}) {
  const { pick } = useLanguage()
  const [search, setSearch] = useSearchParams()
  const cursor = search.get('cursor')
  const path = endpoint ? queryPath(endpoint, { ...filters, cursor, limit: 25 }) : null
  const query = useScopedRead<AppointmentPage<T>>(['appointments'], path)
  const current = !query.isFetching && !query.isError && query.isFetchedAfterMount ? query.data?.data : undefined
  const staleCursor = cursor && query.error instanceof ApiError && ([400, 409].includes(query.error.status))
  if (!path) return null
  return <Panel>
    {staleCursor ? <div className="op-stack">
      <ApiNotice error={query.error} />
      <div><button type="button" className="button button-secondary" onClick={() => setSearch((previous) => {
        const next = new URLSearchParams(previous)
        next.delete('cursor')
        return next
      })}>{pick('Вернуться к первой странице', 'Birinji sahypa dolan')}</button></div>
    </div> : <FetchStatus pending={query.isFetching} error={query.error} retry={() => void query.refetch()} />}
    {current && (current.results.length ? render(current.results)
      : <p role="status">{pick('В доступной области записей нет.', 'Elýeterli çäkde ýazgy ýok.')}</p>)}
    {current && <CursorNav next={current.next_cursor} />}
  </Panel>
}

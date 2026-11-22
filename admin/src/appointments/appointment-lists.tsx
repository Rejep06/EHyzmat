import { Link, useParams, useSearchParams } from 'react-router-dom'
import { useLanguage, type Locale } from '../i18n'
import { ApiNotice, Crumb, FetchStatus, OpPage, Panel, localDate, queryPath, useScopedRead, uuid } from '../shared/operations'
import { ApiError } from '../api/http'
import { minorAmount } from '../payments/payment-model'
import { AppointmentFilters, committedFilters, inventoryFields, scopeFields, useAppointmentNames } from './appointment-filters'
import {
  appointmentApis, appointmentRange, appointmentsUi, bookingHref, bookingStatuses, calendarWindow,
  type Booking, type Branch, type CalendarSlot, type Provider, type Resource, type Service,
} from './appointment-model'
import { AppointmentTable, bookingStatus, PageCollection } from './appointment-ui'

const branchFields = [...scopeFields, { name: 'provider_id' }] as const
const bookingFields = [...inventoryFields, { name: 'resource_id' }] as const
const calendarFields = [...scopeFields, { name: 'branch_id', required: true }, { name: 'service_id' }, { name: 'resource_id' }] as const

export function timeInterval(row: { starts_at: string; ends_at: string }, locale: Locale) {
  return localDate(row.starts_at, locale) + ' → ' + localDate(row.ends_at, locale)
}

export function BookingsPage() {
  const { pick, locale } = useLanguage()
  const [search] = useSearchParams()
  const filters = committedFilters(search, [...bookingFields.map(({ name }) => name), 'status', 'starts_at', 'ends_at'])
  const names = useAppointmentNames(bookingFields, filters.branch_id)
  return <OpPage title={pick('Записи на услуги', 'Hyzmat ýazgylary')}>
    <AppointmentFilters fields={bookingFields} names={names} time extra={<label htmlFor="booking-status">{pick('Статус записи', 'Ýazgynyň ýagdaýy')}
      <select id="booking-status" name="status" defaultValue={search.get('status') ?? ''}>
        <option value="">{pick('Все доступные', 'Ähli elýeterli')}</option>
        {bookingStatuses.map((status) => <option key={status} value={status}>{bookingStatus(status, pick)}</option>)}
      </select>
    </label>} />
    <PageCollection<Booking> endpoint={appointmentApis.bookings} filters={filters} render={(rows) => (
      <AppointmentTable columns={[
        pick('Запись', 'Ýazgy'), pick('Интервал · Ашхабад', 'Aralyk · Aşgabat'), pick('Статус', 'Ýagdaý'),
        pick('Филиал', 'Şahamça'), pick('Ресурс', 'Resurs'),
      ]}>{rows.map((row) => <tr key={row.id}>
        <td><Link to={bookingHref(row.id)}>{pick('Открыть запись', 'Ýazgyny aç')}</Link></td>
        <td>{timeInterval(row, locale)}</td><td>{bookingStatus(row.status, pick)}</td>
        <td className="appointment-id">{names.branch_id.find(branch => branch.id === row.branch_id)?.name ?? row.branch_id}</td>
        <td className="appointment-id">{names.resource_id.find(resource => resource.id === row.resource_id)?.name ?? row.resource_id}</td>
      </tr>)}</AppointmentTable>
    )} />
  </OpPage>
}

export function calendarHref(branchId: string, serviceId?: string, resourceId?: string) {
  return queryPath(appointmentsUi + '/calendar', {
    ...calendarWindow(), branch_id: branchId, service_id: serviceId, resource_id: resourceId,
    state: serviceId && resourceId ? 'AVAILABLE' : 'BOOKING',
  })
}

export function CalendarPage() {
  const { pick, locale } = useLanguage()
  const [search] = useSearchParams()
  const filters = committedFilters(search, [...calendarFields.map(({ name }) => name), 'starts_at', 'ends_at', 'state'])
  const names = useAppointmentNames(calendarFields, filters.branch_id)
  const mode = filters.state === 'AVAILABLE' ? 'AVAILABLE' : 'BOOKING'
  const complete = filters.branch_id && filters.starts_at && filters.ends_at &&
    appointmentRange(filters.starts_at, filters.ends_at) && (mode !== 'AVAILABLE' || (filters.service_id && filters.resource_id))
  const invalidLink = search.has('branch_id') && !complete
  return <OpPage title={pick('Календарь филиала', 'Şahamçanyň senenamasy')} description={pick(
    'Брони и свободные интервалы запрашиваются отдельно. Свободный интервал ещё не забронирован.',
    'Bellikler we boş aralyklar aýratyn soralýar. Boş aralyk entek bellenmedi.',
  )}>
    <AppointmentFilters fields={calendarFields} names={names} time calendar />
    {!complete && <Panel><p role={invalidLink ? 'alert' : 'status'}>{pick(
      'Укажите филиал и период до 31 дня. Для свободных интервалов выберите услугу и ресурс.',
      'Şahamçany we 31 güne çenli möhleti görkeziň. Boş aralyk üçin hyzmaty we resursy saýlaň.',
    )}</p></Panel>}
    <PageCollection<CalendarSlot> endpoint={complete ? appointmentApis.calendar : null} filters={{ ...filters, state: mode }} render={(rows) => (
      <AppointmentTable columns={[
        pick('Интервал · Ашхабад', 'Aralyk · Aşgabat'), pick('Вид записи', 'Ýazgynyň görnüşi'),
        pick('Ресурс', 'Resurs'), pick('Статус и запись', 'Ýagdaý we ýazgy'),
      ]}>{rows.map((row) => <tr key={row.booking_id ?? [row.resource_id, row.starts_at, row.ends_at].join(':')}>
        <td>{timeInterval(row, locale)}</td>
        <td>{row.state === 'BOOKING' ? pick('Бронь', 'Bellik') : pick('Свободный интервал', 'Boş wagt aralygy')}</td>
        <td className="appointment-id">{names.resource_id.find(resource => resource.id === row.resource_id)?.name ?? row.resource_id}</td>
        <td>{row.booking_id && row.booking_status && <>
          <span>{bookingStatus(row.booking_status, pick)} · </span>
          <Link to={bookingHref(row.booking_id)}>{pick('Открыть запись', 'Ýazgyny aç')}</Link>
        </>}</td>
      </tr>)}</AppointmentTable>
    )} />
  </OpPage>
}

function activeLabel(active: boolean, pick: ReturnType<typeof useLanguage>['pick']) {
  return active ? pick('Активно', 'Işjeň') : pick('Неактивно', 'Işjeň däl')
}

function providerKind(kind: Provider['kind'], pick: ReturnType<typeof useLanguage>['pick']) {
  return kind === 'ORGANIZATION' ? pick('Организация', 'Gurama') : pick('Частный поставщик', 'Şahsy üpjün ediji')
}

export function ProvidersPage() {
  const { pick } = useLanguage()
  const [search] = useSearchParams()
  return <OpPage title={pick('Салоны и поставщики', 'Salonlar we üpjün edijiler')}>
    <AppointmentFilters fields={scopeFields} />
    <PageCollection<Provider> endpoint={appointmentApis.providers} filters={committedFilters(search, scopeFields.map(({ name }) => name))} render={(rows) => (
      <AppointmentTable columns={[pick('Поставщик', 'Üpjün ediji'), pick('Тип', 'Görnüş'), pick('Статус', 'Ýagdaý')]}>
        {rows.map((row) => <tr key={row.id}>
          <td><Link to={appointmentsUi + '/providers/' + row.id}>{row.display_name}</Link></td>
          <td>{providerKind(row.kind, pick)}</td><td>{activeLabel(row.is_active, pick)}</td>
        </tr>)}
      </AppointmentTable>
    )} />
  </OpPage>
}

export function ProviderPage() {
  const { pick } = useLanguage()
  const { providerId } = useParams()
  const id = uuid.safeParse(providerId).data
  const query = useScopedRead<Provider>(['appointments'], id ? appointmentApis.providers + '/' + id : null)
  const item = !query.isFetching && !query.isError && query.isFetchedAfterMount ? query.data?.data : undefined
  return <OpPage title={pick('Поставщик услуг по записи', 'Ýazgy hyzmatyny üpjün ediji')}
    actions={<Crumb to={appointmentsUi + '/providers'}>{pick('К поставщикам', 'Üpjün edijilere dolan')}</Crumb>}>
    {id ? <FetchStatus pending={query.isFetching} error={query.error} retry={() => void query.refetch()} />
      : <ApiNotice error={new ApiError({ code: 'NOT_FOUND', status: 404 })} />}
    {item && <Panel title={item.display_name}>
      <dl className="op-facts">
        <div><dt>{pick('Тип', 'Görnüş')}</dt><dd>{providerKind(item.kind, pick)}</dd></div>
        <div><dt>{pick('Статус', 'Ýagdaý')}</dt><dd>{activeLabel(item.is_active, pick)}</dd></div>
        <div><dt>{pick('Версия', 'Wersiýa')}</dt><dd>{item.version}</dd></div>
      </dl>
      <Link to={queryPath(appointmentsUi + '/branches', { provider_id: item.id })}>{pick('Филиалы поставщика', 'Üpjün edijiniň şahamçalary')}</Link>
    </Panel>}
  </OpPage>
}

export function BranchesPage() {
  const { pick } = useLanguage()
  const [search] = useSearchParams()
  return <OpPage title={pick('Филиалы', 'Şahamçalar')}>
    <AppointmentFilters fields={branchFields} />
    <PageCollection<Branch> endpoint={appointmentApis.branches} filters={committedFilters(search, branchFields.map(({ name }) => name))} render={(rows) => (
      <AppointmentTable columns={[pick('Филиал', 'Şahamça'), pick('Часовой пояс', 'Wagt zolagy'), pick('Статус', 'Ýagdaý'), pick('Действия', 'Hereketler')]}>
        {rows.map((row) => <tr key={row.id}>
          <td>{row.name}<br /><small>{row.id}</small></td><td>{row.timezone}</td><td>{activeLabel(row.is_active, pick)}</td>
          <td><div className="op-actions">
            <Link to={calendarHref(row.id)}>{pick('Календарь филиала', 'Şahamçanyň senenamasy')}</Link>
            <Link to={queryPath(appointmentsUi + '/resources', { branch_id: row.id })}>{pick('Ресурсы', 'Resurslar')}</Link>
            <Link to={queryPath(appointmentsUi + '/services', { branch_id: row.id })}>{pick('Услуги', 'Hyzmatlar')}</Link>
          </div></td>
        </tr>)}
      </AppointmentTable>
    )} />
  </OpPage>
}

export function ResourcesPage() {
  const { pick } = useLanguage()
  const [search] = useSearchParams()
  return <OpPage title={pick('Мастера и ресурсы', 'Ussalar we resurslar')}>
    <AppointmentFilters fields={inventoryFields} />
    <PageCollection<Resource> endpoint={appointmentApis.resources} filters={committedFilters(search, inventoryFields.map(({ name }) => name))} render={(rows) => (
      <AppointmentTable columns={[pick('Ресурс', 'Resurs'), pick('Привязка к аккаунту', 'Hasaba baglylyk'), pick('Статус', 'Ýagdaý'), pick('Календарь', 'Senenama')]}>
        {rows.map((row) => <tr key={row.id}>
          <td>{row.display_name}<br /><small>{row.id}</small></td>
          <td>{row.account_linked ? pick('Привязан', 'Baglanan') : pick('Не привязан', 'Baglanmadyk')}</td>
          <td>{activeLabel(row.is_active, pick)}</td>
          <td><Link to={calendarHref(row.branch_id, search.get('service_id') ?? undefined, row.id)}>{pick('Открыть', 'Aç')}</Link></td>
        </tr>)}
      </AppointmentTable>
    )} />
  </OpPage>
}

export function ServicesPage() {
  const { pick, locale } = useLanguage()
  const [search] = useSearchParams()
  return <OpPage title={pick('Услуги и условия записи', 'Hyzmatlar we ýazgy şertleri')}>
    <AppointmentFilters fields={inventoryFields} />
    <PageCollection<Service> endpoint={appointmentApis.services} filters={committedFilters(search, inventoryFields.map(({ name }) => name))} render={(rows) => (
      <AppointmentTable columns={[
        pick('Услуга', 'Hyzmat'), pick('Длительность, мин', 'Dowamlylygy, min'), pick('Буфер, мин', 'Arakesme, min'),
        pick('Цена, мин. ед.', 'Baha, iň kiçi birlik'), pick('Статус', 'Ýagdaý'), pick('Ресурсы', 'Resurslar'),
      ]}>{rows.map((row) => <tr key={row.id}>
        <td>{row.name}<br /><small>{row.id}</small></td><td>{row.duration_minutes}</td><td>{row.buffer_minutes}</td>
        <td>{minorAmount(row.amount_minor, locale)} · {row.currency}</td><td>{activeLabel(row.is_active, pick)}</td>
        <td><Link to={queryPath(appointmentsUi + '/resources', { branch_id: row.branch_id, service_id: row.id })}>{pick('Выбрать ресурс', 'Resurs saýla')}</Link></td>
      </tr>)}</AppointmentTable>
    )} />
  </OpPage>
}

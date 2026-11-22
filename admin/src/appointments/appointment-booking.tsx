import { useQueryClient } from '@tanstack/react-query'
import { useCallback, useEffect, useState, type FormEvent } from 'react'
import { Link, useParams } from 'react-router-dom'
import { z } from 'zod'
import { ApiError } from '../api/http'
import { useAuth } from '../auth/session'
import { useLanguage } from '../i18n'
import { ApiNotice, Crumb, FetchStatus, OpPage, Panel, localDate, useCommand, useScopedRead, uuid } from '../shared/operations'
import {
  appointmentApis, appointmentsUi, ashgabatInput, bookingHref, localAppointmentTime,
  type BookingAction, type BookingDetail, type BookingReceipt, type CancelInput, type RescheduleInput, type Revision,
} from './appointment-model'
import { calendarHref, timeInterval } from './appointment-lists'
import { AppointmentTable, bookingStatus, PageCollection } from './appointment-ui'

type ConfirmedCommand =
  | { action: 'CANCEL'; body: CancelInput }
  | { action: 'RESCHEDULE'; body: RescheduleInput }

const reasonField = z.string().trim().min(1).max(500)
const alternativesSchema = z.array(z.object({
  starts_at: z.iso.datetime({ offset: true }),
  ends_at: z.iso.datetime({ offset: true }),
  staff_ids: z.array(z.uuid()).min(1),
})).max(5)

function revisionRows(rows: Revision[], locale: ReturnType<typeof useLanguage>['locale'], pick: ReturnType<typeof useLanguage>['pick']) {
  return <AppointmentTable columns={[
    pick('Ревизия', 'Wersiýa'), pick('Интервал · Ашхабад', 'Aralyk · Aşgabat'),
    pick('Ресурс', 'Resurs'), pick('Создано · Ашхабад', 'Döredildi · Aşgabat'), pick('Заменено · Ашхабад', 'Çalşyryldy · Aşgabat'),
  ]}>
    {rows.map((row) => <tr key={row.version}>
      <td>{row.version}</td><td>{timeInterval(row, locale)}</td>
      <td className="appointment-id">{row.resource_id}</td><td>{localDate(row.created_at, locale)}</td>
      <td>{row.superseded_at ? localDate(row.superseded_at, locale) : pick('Действующая ревизия', 'Häzirki wersiýa')}</td>
    </tr>)}
  </AppointmentTable>
}

function BookingCommandForm({ detail, waiting, error, onExecute }: {
  detail: BookingDetail
  waiting: boolean
  error: unknown
  onExecute: (command: ConfirmedCommand) => void
}) {
  const { pick, locale } = useLanguage()
  const [action, setAction] = useState<BookingAction | null>(null)
  const [confirmation, setConfirmation] = useState<ConfirmedCommand | null>(null)
  const [reason, setReason] = useState('')
  const [start, setStart] = useState(ashgabatInput(detail.starts_at))
  const [end, setEnd] = useState(ashgabatInput(detail.ends_at))
  const [resource, setResource] = useState(detail.resource_id)
  const [invalid, setInvalid] = useState(false)
  const allowed = detail.available_actions
  const alternatives = error instanceof ApiError && error.code === 'SLOT_UNAVAILABLE'
    ? alternativesSchema.safeParse(error.fields.alternatives).data : undefined

  function prepare(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const parsedReason = reasonField.safeParse(reason)
    if (!parsedReason.success || !action || !allowed.includes(action)) {
      setInvalid(true)
      return
    }
    if (action === 'CANCEL') {
      setConfirmation({ action, body: { reason: parsedReason.data } })
      setInvalid(false)
      return
    }
    const starts_at = localAppointmentTime(start)
    const ends_at = localAppointmentTime(end)
    if (!starts_at || !ends_at || Date.parse(ends_at) <= Date.parse(starts_at) || (resource && !uuid.safeParse(resource).success)) {
      setInvalid(true)
      return
    }
    const body: RescheduleInput = { starts_at, ends_at, reason: parsedReason.data }
    if (resource) body.resource_id = resource
    setConfirmation({ action, body })
    setInvalid(false)
  }

  function choose(next: BookingAction) {
    setAction(next)
    setConfirmation(null)
    setInvalid(false)
  }

  if (!allowed.length) return <Panel title={pick('Действия', 'Hereketler')}>
    {pick('Для этой записи сейчас нет доступных административных действий.', 'Bu ýazgy üçin häzir dolandyryş hereketleri ýok.')}
  </Panel>
  return <Panel title={pick('Действия с записью', 'Ýazgy boýunça hereketler')}>
    <div className="op-stack">
      <div className="op-actions">
        {allowed.includes('RESCHEDULE') && <button type="button" className="button button-secondary" disabled={waiting} onClick={() => choose('RESCHEDULE')}>
          {pick('Перенести запись', 'Ýazgyny süýşür')}
        </button>}
        {allowed.includes('CANCEL') && <button type="button" className="button button-secondary" disabled={waiting} onClick={() => choose('CANCEL')}>
          {pick('Отменить запись', 'Ýazgyny ýatyr')}
        </button>}
      </div>
      {error instanceof ApiError && error.code === 'SLOT_UNAVAILABLE' && <div className="op-notice op-blocked" role="status">
        {pick('Выбранный интервал недоступен. Запись не перенесена.', 'Saýlanan aralyk elýeterli däl. Ýazgy süýşürilmedi.')}
      </div>}
      {allowed.includes('RESCHEDULE') && alternatives?.length && <section>
        <h3>{pick('Варианты, полученные от сервера', 'Serwerden alnan görnüşler')}</h3>
        <ul className="appointment-alternatives">
          {alternatives.flatMap((slot) => slot.staff_ids.map((staff) => <li key={slot.starts_at + ':' + staff}>
            <span>{timeInterval(slot, locale)} · <span className="appointment-id">{staff}</span></span>
            <button type="button" className="button button-secondary" onClick={() => {
              choose('RESCHEDULE')
              setStart(ashgabatInput(slot.starts_at))
              setEnd(ashgabatInput(slot.ends_at))
              setResource(staff)
            }}>{pick('Взять интервал', 'Aralygy saýla')}</button>
          </li>))}
        </ul>
      </section>}
      {action && allowed.includes(action) && !confirmation && <form className="op-form" onSubmit={prepare}>
        {action === 'RESCHEDULE' && <>
          <p className="op-muted">{pick('При переносе сохраняются цена, длительность и буфер из исходных условий.', 'Ýazgy süýşürilende öňki bahasy, dowamlylygy we arakesmesi saklanýar.')}</p>
          <label>{pick('Новое начало · Ашхабад', 'Täze başlangyç · Aşgabat')}
            <input required type="datetime-local" value={start} onChange={(event) => setStart(event.target.value)} />
          </label>
          <label>{pick('Новое окончание · Ашхабад', 'Täze gutaryş · Aşgabat')}
            <input required type="datetime-local" value={end} onChange={(event) => setEnd(event.target.value)} />
          </label>
          <label>{pick('UUID ресурса', 'Resursyň UUID-si')}
            <input value={resource} onChange={(event) => setResource(event.target.value.trim())} />
          </label>
          <small>{pick('Пустое значение позволяет серверу подобрать подходящий ресурс.', 'Boş meýdan serwere laýyk resursy saýlamaga mümkinçilik berýär.')}</small>
        </>}
        <label>{pick('Служебное основание', 'Gulluk esasy')}
          <textarea required maxLength={500} rows={3} value={reason} onChange={(event) => setReason(event.target.value)} />
        </label>
        {invalid && <p role="alert">{pick('Проверьте основание, время и UUID ресурса.', 'Esasy, wagty we resursyň UUID-ni barlaň.')}</p>}
        <div className="op-actions">
          <button type="submit" className="button button-primary" disabled={waiting}>{pick('Проверить действие', 'Hereketi barla')}</button>
        </div>
      </form>}
      {confirmation && <div className="op-notice op-blocked appointment-confirm">
        <div className="op-stack">
          <strong>{confirmation.action === 'CANCEL'
            ? pick('Подтвердить отмену записи', 'Ýazgynyň ýatyrylmagyny tassykla')
            : pick('Подтвердить перенос записи', 'Ýazgynyň süýşürilmegini tassykla')}</strong>
          <span>{timeInterval(detail, locale)}</span>
          {confirmation.action === 'RESCHEDULE' && <span>{timeInterval(confirmation.body, locale)}</span>}
          <p className="op-private-text">{confirmation.body.reason}</p>
          <div className="op-actions">
            <button type="button" className="button button-primary" disabled={waiting} onClick={() => {
              onExecute(confirmation)
              setConfirmation(null)
            }}>{confirmation.action === 'CANCEL' ? pick('Подтвердить отмену', 'Ýatyrmagy tassykla')
              : pick('Подтвердить перенос', 'Süýşürmegi tassykla')}</button>
            <button type="button" className="button button-secondary" disabled={waiting} onClick={() => setConfirmation(null)}>
              {pick('Исправить', 'Düzet')}
            </button>
          </div>
        </div>
      </div>}
    </div>
  </Panel>
}

function BookingView({ id }: { id: string }) {
  const { pick, locale } = useLanguage()
  const { scopeKey } = useAuth()
  const queryClient = useQueryClient()
  const path = appointmentApis.bookings + '/' + id
  const query = useScopedRead<BookingDetail>(['appointments'], path)
  const command = useCommand<BookingReceipt>('appointment:' + id)
  const snapshot = !query.isError && query.isFetchedAfterMount ? query.data : undefined
  const visible = !query.isFetching ? snapshot?.data : undefined
  const busy = command.feedback.state === 'busy'
  const refresh = useCallback(() => {
    void queryClient.invalidateQueries({ queryKey: ['admin-scope', scopeKey, 'appointments'] })
  }, [queryClient, scopeKey])
  const error = command.feedback.error

  useEffect(() => {
    if (error instanceof ApiError && (error.status === 404 || error.code === 'FORBIDDEN_SCOPE')) refresh()
  }, [error, refresh])

  function execute(operation: ConfirmedCommand) {
    const etag = snapshot?.headers.get('ETag')
    if (!visible || !etag || !visible.available_actions.includes(operation.action)) return
    const suffix = operation.action === 'CANCEL' ? '/cancel' : '/reschedule'
    void command.execute({ path: path + suffix, etag, body: operation.body, idempotent: true }, refresh, refresh)
  }

  return <OpPage title={pick('Карточка записи', 'Ýazgynyň kartasy')}
    actions={<Crumb to={appointmentsUi}>{pick('К записям', 'Ýazgylara dolan')}</Crumb>}>
    <FetchStatus pending={query.isFetching} error={query.error} retry={() => void query.refetch()} />
    {snapshot && error != null && <ApiNotice error={error} />}
    {snapshot && command.feedback.state === 'success' && <p className="op-notice op-success" role="status">
      {pick('Сервер подтвердил действие.', 'Serwer hereketi tassyklady.')}
    </p>}
    {snapshot && command.pending && !busy && <Panel>
      <p role="status">{pick('Ответ команды не подтверждён. Повтор использует исходный ключ и версию записи.',
        'Buýrugyň jogaby tassyklanmady. Gaýtalama öňki açary we ýazgy wersiýasyny ulanýar.')}</p>
      <button className="button button-secondary" type="button" onClick={() => void command.retry(refresh, refresh)}>
        {pick('Повторить ту же команду', 'Şol bir buýrugy gaýtala')}
      </button>
    </Panel>}
    {visible && <>
      <Panel title={bookingStatus(visible.status, pick)}>
        <dl className="op-facts">
          <div><dt>{pick('Время · Ашхабад', 'Wagt · Aşgabat')}</dt><dd>{timeInterval(visible, locale)}</dd></div>
          <div><dt>{pick('Заказ', 'Sargyt')}</dt><dd>{visible.order_id}</dd></div>
          <div><dt>{pick('Филиал', 'Şahamça')}</dt><dd>{visible.branch_id}</dd></div>
          <div><dt>{pick('Услуга', 'Hyzmat')}</dt><dd>{visible.service_id}</dd></div>
          <div><dt>{pick('Ресурс', 'Resurs')}</dt><dd>{visible.resource_id}</dd></div>
          <div><dt>{pick('Версия / ревизия', 'Wersiýa / üýtgetme')}</dt><dd>{visible.version} / {visible.revision}</dd></div>
        </dl>
        <div className="op-actions appointment-detail-links">
          <Link to={calendarHref(visible.branch_id, visible.service_id, visible.resource_id)}>{pick('Свободные интервалы', 'Boş wagt aralyklary')}</Link>
          <Link to={bookingHref(id) + '/revisions'}>{pick('Все ревизии', 'Ähli wersiýalar')}</Link>
        </div>
      </Panel>
    </>}
    {snapshot?.headers.get('ETag') && <div hidden={query.isFetching}>
      <BookingCommandForm key={snapshot.data.version} detail={snapshot.data}
        waiting={busy || command.pending || query.isFetching} error={error} onExecute={execute} />
    </div>}
    {visible && <>
      <Panel title={pick('Последние ревизии', 'Soňky wersiýalar')}>
        {revisionRows(visible.revisions, locale, pick)}
      </Panel>
      <Panel title={pick('Административные действия', 'Dolandyryş hereketleri')}>
        {visible.admin_history.length ? <ul>{visible.admin_history.map((item, index) => <li key={item.created_at + ':' + index}>
          {item.action === 'appointments.admin.cancel' ? pick('Административная отмена', 'Dolandyryş arkaly ýatyrmak')
            : pick('Административный перенос', 'Dolandyryş arkaly süýşürmek')} · {localDate(item.created_at, locale)} · Asia/Ashgabat
        </li>)}</ul> : <p>{pick('Действий ещё нет.', 'Hereketler entek ýok.')}</p>}
      </Panel>
    </>}
  </OpPage>
}

export function BookingPage() {
  const { pick } = useLanguage()
  const { scopeKey } = useAuth()
  const { bookingId } = useParams()
  const id = uuid.safeParse(bookingId).data
  return id ? <BookingView key={scopeKey + ':' + id} id={id} />
    : <OpPage title={pick('Карточка записи', 'Ýazgynyň kartasy')}><ApiNotice error={new ApiError({ code: 'NOT_FOUND', status: 404 })} /></OpPage>
}

export function RevisionsPage() {
  const { pick, locale } = useLanguage()
  const { bookingId } = useParams()
  const id = uuid.safeParse(bookingId).data
  return <OpPage title={pick('История ревизий записи', 'Ýazgynyň wersiýa taryhy')}
    actions={<Crumb to={id ? bookingHref(id) : appointmentsUi}>{pick('Назад', 'Yza')}</Crumb>}>
    {id ? <PageCollection<Revision> endpoint={appointmentApis.bookings + '/' + id + '/revisions'}
      render={(rows) => revisionRows(rows, locale, pick)} />
      : <ApiNotice error={new ApiError({ code: 'NOT_FOUND', status: 404 })} />}
  </OpPage>
}

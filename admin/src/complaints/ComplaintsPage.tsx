import { ReferenceInput } from '../shared/ReferenceInput'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowLeft, ClipboardList, ShieldAlert } from 'lucide-react'
import { useEffect, useRef, useState, type FormEvent } from 'react'
import { Link, useParams, useSearchParams } from 'react-router-dom'
import { z } from 'zod'
import { ApiError } from '../api/http'
import { useAuth } from '../auth/session'
import { useLanguage } from '../i18n'
import { ErrorNotice, formatDate, useScopeLabels } from '../users/verification-presentation'
import { detailPath, listComplaints, queuePath, readActionState, readComplaint, readHistory, readStatements, type Detail, type Filters, type Purpose, type Summary } from './api'
import { ComplaintActions } from './ComplaintActions'
import { ComplaintEvidence, sanctionCaseStates } from './ComplaintEvidence'
import { commands, label, priorities, reasons, statuses, targets, type Pair } from './labels'
import { AuditedCaseAccess } from './PrivateAccess'
import './complaints.css'

const queueKey = 'complaints-queue'
const detailKey = 'complaint-private'
const uuid = z.uuid()

function filtersFrom(params: URLSearchParams): Filters {
  const priority = params.get('priority')
  const status = params.get('status')
  const target = params.get('target_type')
  const region = params.get('region_id')
  const category = params.get('category_id')
  const assigned = params.get('assigned_to_me')
  const due = params.get('due_before')
  const filter: Filters = { limit: 25 }
  if (assigned === 'true' || assigned === 'false') filter.assigned_to_me = assigned === 'true'
  if (priority === null || priority === 'SAFETY') filter.priority = 'SAFETY'
  else if (priority === 'STANDARD') filter.priority = priority
  if (status && Object.hasOwn(statuses, status)) filter.status = status as Summary['status']
  if (target && Object.hasOwn(targets, target)) filter.target_type = target as Summary['target_type']
  if (region && uuid.safeParse(region).success) filter.region_id = region
  if (category && uuid.safeParse(category).success) filter.category_id = category
  if (due && Number.isFinite(Date.parse(due))) filter.due_before = new Date(due).toISOString()
  const cursor = params.get('cursor')
  if (cursor && cursor.length <= 1024) filter.cursor = cursor
  return filter
}

function useComplaintList(filters: Filters) {
  const { scopeKey } = useAuth()
  return useQuery({
    queryKey: [queueKey, scopeKey, filters],
    queryFn: ({ signal }) => listComplaints(filters, signal),
    retry: false,
    gcTime: 0,
    refetchOnWindowFocus: 'always',
  })
}

function FilterOptions({ caption, name, choices, value }: {
  caption: string; name: string; choices: Record<string, Pair>; value?: string
}) {
  const { pick } = useLanguage()
  return (
    <label className="case-field">
      {caption}
      <select name={name} defaultValue={value ?? ''}>
        <option value="">{pick('Все', 'Ählisi')}</option>
        {Object.entries(choices).map(([code, words]) => <option key={code} value={code}>{pick(...words)}</option>)}
      </select>
    </label>
  )
}

function QueueFilters({ filters, onApply }: { filters: Filters; onApply: (search: URLSearchParams) => void }) {
  const { pick } = useLanguage()
  const scope = useScopeLabels()
  const [invalid, setInvalid] = useState(false)
  const due = filters.due_before && new Date(Date.parse(filters.due_before) + 5 * 60 * 60 * 1000).toISOString().slice(0, 16)
  function apply(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const fields = new FormData(event.currentTarget)
    const result = new URLSearchParams()
    for (const [key, value] of fields) {
      if (typeof value !== 'string' || !value.trim()) continue
      const text = value.trim()
      if (key === 'due_before') {
        const timestamp = Date.parse(`${text}:00+05:00`)
        if (!Number.isFinite(timestamp)) {
          setInvalid(true)
          return
        }
        result.set(key, new Date(timestamp).toISOString())
      } else {
        if ((key === 'region_id' || key === 'category_id') && !uuid.safeParse(text).success) {
          setInvalid(true)
          return
        }
        result.set(key, text)
      }
    }
    if (!result.has('priority')) result.set('priority', 'ALL')
    setInvalid(false)
    onApply(result)
  }
  return (
    <form className="case-filters" onSubmit={apply}>
      <FilterOptions name="priority" caption={pick('Приоритет', 'Ileri tutulýanlyk')} choices={priorities} value={filters.priority} />
      <FilterOptions name="status" caption={pick('Статус', 'Ýagdaý')} choices={statuses} value={filters.status} />
      <FilterOptions name="target_type" caption={pick('Предмет обращения', 'Ýüzlenmäniň temasy')} choices={targets} value={filters.target_type} />
      <label className="case-field">
        {pick('Ответственный', 'Jogapkär')}
        <select name="assigned_to_me" defaultValue={filters.assigned_to_me === undefined ? '' : String(filters.assigned_to_me)}>
          <option value="">{pick('Все доступные обращения', 'Ähli elýeterli ýüz tutmalar')}</option>
          <option value="true">{pick('Назначено мне', 'Maňa bellendi')}</option>
          <option value="false">{pick('Не назначено мне', 'Maňa bellenmedi')}</option>
        </select>
      </label>
      <label className="case-field">{pick('ID территории', 'Sebitiň ID-si')}
        <ReferenceInput kind="regions" name="region_id" defaultValue={filters.region_id} list="complaint-regions" />
        <datalist id="complaint-regions">{scope.regions.map((entry) => <option key={entry.id} value={entry.id}>{entry.name}</option>)}</datalist>
      </label>
      <label className="case-field">{pick('ID категории', 'Kategoriýanyň ID-si')}
        <ReferenceInput kind="categories" name="category_id" defaultValue={filters.category_id} list="complaint-categories" />
        <datalist id="complaint-categories">{scope.categories.map((entry) => <option key={entry.id} value={entry.id}>{entry.name}</option>)}</datalist>
      </label>
      <label className="case-field">{pick('Срок до · Ашхабад', 'Möhleti · Aşgabat')}
        <input type="datetime-local" name="due_before" defaultValue={due} />
      </label>
      <div className="case-buttons">
        <button type="submit" className="button button-primary">{pick('Применить', 'Ulanmak')}</button>
        <Link to={queuePath}>{pick('Сбросить', 'Arassalamak')}</Link>
      </div>
      {invalid && <p role="alert">{pick('Проверьте дату и UUID территории и категории.', 'Senäni, sebitiň we kategoriýanyň UUID-sini barlaň.')}</p>}
    </form>
  )
}

function Priority({ value }: { value: Summary['priority'] }) {
  const { pick } = useLanguage()
  return (
    <span className={value === 'SAFETY' ? 'case-priority case-danger' : 'case-priority'}>
      {value === 'SAFETY' && <ShieldAlert size={15} aria-hidden="true" />}
      {label(pick, priorities, value)}
    </span>
  )
}

export function ComplaintsPage() {
  const [params, setParams] = useSearchParams()
  const { pick, locale } = useLanguage()
  const { user, scopeKey } = useAuth()
  const names = useScopeLabels()
  const filters = filtersFrom(params)
  const query = useComplaintList(filters)
  const priorScope = useRef(scopeKey)
  useEffect(() => {
    const changed = scopeKey !== priorScope.current
    priorScope.current = scopeKey
    const invalidCursor = query.error instanceof ApiError &&
      (query.error.status === 400 || query.error.code === 'ACCESS_CHANGED')
    if (params.has('cursor') && (changed || invalidCursor)) {
      const fresh = new URLSearchParams(params)
      fresh.delete('cursor')
      setParams(fresh, { replace: true })
    }
  }, [params, query.error, scopeKey, setParams])
  const rows = !query.isFetching && !query.isError ? query.data?.results : undefined
  const search = params.toString()
  function page(cursor: string | null) {
    const next = new URLSearchParams(params)
    if (cursor) next.set('cursor', cursor)
    else next.delete('cursor')
    setParams(next)
  }
  function priority(value: 'SAFETY' | 'ALL') {
    const next = new URLSearchParams(params)
    next.set('priority', value)
    next.delete('cursor')
    setParams(next)
  }
  return (
    <section className="case-stack">
      <header className="case-heading">
        <div>
          <h1>{pick('Обращения и безопасность', 'Ýüzlenmeler we howpsuzlyk')}</h1>
          <p>{pick('Очередь обращений в пределах ваших полномочий.', 'Ygtyýaryňyzyň çägindäki ýüzlenmeler nobaty.')}</p>
        </div>
        <button className="button button-secondary" onClick={() => void query.refetch()} disabled={query.isFetching}>
          {pick('Обновить очередь', 'Nobaty täzelemek')}
        </button>
      </header>
      <div className="case-buttons">
        <button type="button" className="button button-secondary" aria-pressed={filters.priority === 'SAFETY'}
          onClick={() => priority('SAFETY')}>{pick('Безопасность', 'Howpsuzlyk')}</button>
        <button type="button" className="button button-secondary" aria-pressed={filters.priority === undefined}
          onClick={() => priority('ALL')}>{pick('Все приоритеты', 'Ähli ileri tutulýanlyklar')}</button>
      </div>
      <div className="case-card">
        <QueueFilters key={JSON.stringify({ ...filters, cursor: undefined })} filters={filters} onApply={setParams} />
        {query.isError && <ErrorNotice error={query.error} />}
        {query.isFetching && <p role="status">{pick('Загружаем обращения…', 'Ýüzlenmeler ýüklenýär…')}</p>}
        {rows?.length === 0 && <p className="case-empty" role="status">{pick('По этим фильтрам доступных обращений нет.', 'Bu süzgüçler boýunça elýeterli ýüzlenme ýok.')}</p>}
        {rows && rows.length > 0 && (
          <div className="case-table-wrap" tabIndex={0} role="region" aria-label={pick('Таблица обращений', 'Ýüzlenmeler tablisasy')}>
            <table className="case-table">
              <thead><tr>
                <th scope="col">{pick('Предмет', 'Tema')}</th>
                <th scope="col">{pick('Область', 'Çäk')}</th>
                <th scope="col">{pick('Приоритет / статус', 'Ileri tutulýanlyk / ýagdaý')}</th>
                <th scope="col">{pick('Поступило / срок · Ашхабад', 'Gowşan wagty / möhleti · Aşgabat')}</th>
                <th scope="col">{pick('Ответственный', 'Jogapkär')}</th>
                <th scope="col">{pick('Действие', 'Hereket')}</th>
              </tr></thead>
              <tbody>{rows.map((row) => (
                <tr key={row.id}>
                  <td><strong>{label(pick, targets, row.target_type)}</strong><span>{label(pick, reasons, row.reason)}</span></td>
                  <td>{row.region_id ? names.regionName(row.region_id) : '—'}<span>{row.category_id ? names.categoryName(row.category_id) : '—'}</span></td>
                  <td><Priority value={row.priority} /><span>{label(pick, statuses, row.status)}</span></td>
                  <td>{formatDate(row.created_at, locale)}<span>{formatDate(row.deadline_at, locale)}</span></td>
                  <td>{row.assigned_to_id === user?.id ? pick('Я', 'Men')
                    : row.assigned_to_id ? <span className="case-id">{row.assigned_to_id}</span> : pick('Не назначен', 'Bellenmedi')}</td>
                  <td><Link to={detailPath(row.id) + (search ? '?' + search : '')}>{pick('Открыть обращение', 'Ýüzlenmäni açmak')}</Link></td>
                </tr>
              ))}</tbody>
            </table>
          </div>
        )}
        <div className="case-buttons">
          {filters.cursor && <button type="button" className="button button-secondary" onClick={() => page(null)}>{pick('Первая страница', 'Birinji sahypa')}</button>}
          {query.data?.next_cursor && !query.isFetching && !query.isError &&
            <button type="button" className="button button-secondary" onClick={() => page(query.data!.next_cursor)}>
              {pick('Следующая страница', 'Indiki sahypa')}
            </button>}
        </div>
      </div>
    </section>
  )
}

function SummaryFacts({ item }: { item: Summary }) {
  const { pick, locale } = useLanguage()
  const names = useScopeLabels()
  const { user } = useAuth()
  return (
    <section className="case-card">
      <h2><ClipboardList size={18} aria-hidden="true" />{pick('Сводка обращения', 'Ýüzlenmäniň gysgaça beýany')}</h2>
      <dl className="case-facts">
        <div><dt>{pick('Причина', 'Sebäbi')}</dt><dd>{label(pick, reasons, item.reason)}</dd></div>
        <div><dt>{pick('Предмет обращения', 'Ýüzlenmäniň temasy')}</dt><dd>{label(pick, targets, item.target_type)}</dd></div>
        <div><dt>{pick('Территория', 'Sebit')}</dt><dd>{item.region_id ? names.regionName(item.region_id) : '—'}</dd></div>
        <div><dt>{pick('Категория', 'Kategoriýa')}</dt><dd>{item.category_id ? names.categoryName(item.category_id) : '—'}</dd></div>
        <div><dt>{pick('Статус', 'Ýagdaý')}</dt><dd>{label(pick, statuses, item.status)}</dd></div>
        <div><dt>{pick('Приоритет', 'Ileri tutulýanlyk')}</dt><dd><Priority value={item.priority} /></dd></div>
        <div><dt>{pick('Поступило · Ашхабад', 'Gowşan wagty · Aşgabat')}</dt><dd>{formatDate(item.created_at, locale)}</dd></div>
        <div><dt>{pick('Срок дела · Ашхабад', 'Işiň möhleti · Aşgabat')}</dt><dd>{formatDate(item.deadline_at, locale)}</dd></div>
        <div><dt>{pick('Ответственный', 'Jogapkär')}</dt><dd>{item.assigned_to_id === user?.id ? pick('Я', 'Men') : item.assigned_to_id ?? pick('Не назначен', 'Bellenmedi')}</dd></div>
        {item.order_id && <div><dt>{pick('ID заказа или записи', 'Sargydyň ýa-da ýazylmanyň ID-si')}</dt><dd className="case-id">{item.order_id}</dd></div>}
        {item.vacancy_id && <div><dt>{pick('ID вакансии', 'Iş ornunyň ID-si')}</dt><dd className="case-id">{item.vacancy_id}</dd></div>}
        {item.application_id && <div><dt>{pick('ID отклика', 'Ýüzlenmäniň ID-si')}</dt><dd className="case-id">{item.application_id}</dd></div>}
        <div><dt>{pick('Версия', 'Wersiýa')}</dt><dd>{item.version}</dd></div>
      </dl>
      {item.priority === 'SAFETY' && <p className="case-muted">{pick(
        'Приоритет выставлен для проверки риска. Основание решения фиксируется после рассмотрения.',
        'Ileri tutulýanlyk töwekgelçiligi barlamak üçin goýuldy. Kararyň esasy seredilenden soň ýazylýar.',
      )}</p>}
    </section>
  )
}

const provisionalStatuses: Record<string, Pair> = {
  PROPOSED: ['Предложено', 'Teklip edildi'],
  ACCEPTED: ['Принято', 'Kabul edildi'],
  DECLINED: ['Отклонено стороной', 'Tarap ret etdi'],
  WITHDRAWN: ['Отозвано', 'Yzyna alyndy'],
  UPHELD: ['Апелляция удовлетворена', 'Şikaýat kabul edildi'],
}
const historyActions: Record<string, Pair> = {
  ...commands,
  SUBMIT: ['Обращение подано', 'Ýüzlenme iberildi'],
  STATEMENT: ['Получено объяснение', 'Düşündiriş alyndy'],
  RESOLUTION_RESPONSE: ['Ответ на предложение', 'Teklibiň jogaby'],
  SUBMIT_APPEAL: ['Подана апелляция', 'Şikaýat iberildi'],
}

function Details({ item }: { item: Detail }) {
  const { pick, locale } = useLanguage()
  const context = item.submitted_context
  return (
    <section className="case-card">
      <h2>{pick('Материалы обращения', 'Ýüzlenmäniň maglumatlary')}</h2>
      <h3>{pick('Описание заявителя', 'Arza berijiniň beýany')}</h3>
      <p className="case-message">{item.description || '—'}</p>
      <h3>{pick('Ожидаемый результат заявителя', 'Arza berijiniň garaşýan netijesi')}</h3>
      <p className="case-message">{item.desired_resolution || '—'}</p>
      <dl className="case-facts">
        <div><dt>{pick('Заявитель', 'Arza beriji')}</dt><dd className="case-id">{item.reporter_id}</dd></div>
        <div><dt>{pick('Вторая сторона', 'Ikinji tarap')}</dt><dd className="case-id">{item.reported_user_id ?? '—'}</dd></div>
        <div><dt>{pick('Доступ второй стороны с · Ашхабад', 'Ikinji tarapa giriş · Aşgabat')}</dt><dd>{formatDate(item.respondent_visible_at, locale)}</dd></div>
      </dl>
      {context?.captured_at && (
        <section className="case-inset">
          <h3>{pick('Снимок при подаче', 'Iberilende alnan maglumatlar')}</h3>
          <p>{formatDate(context.captured_at, locale)} · {label(pick, statuses, context.status)}</p>
          {context.version != null && <p>{pick('Версия предмета обращения', 'Ýüzlenme temasynyň wersiýasy')} · {context.version}</p>}
          {context.publication_revision != null && <p>{pick('Редакция публикации', 'Neşiriň wersiýasy')} · {context.publication_revision}</p>}
          {context.history?.length > 0 && (
            <ul className="case-records">{context.history.map((event, i) => (
              <li className="case-inset" key={i}>{event.type || event.status} · {formatDate(event.occurred_at, locale)} · {event.version}</li>
            ))}</ul>
          )}
        </section>
      )}
      {item.resolution_offer && (
        <section className="case-inset">
          <h3>{pick('Предложение урегулирования', 'Çözgüt teklibi')}</h3>
          <p>{label(pick, provisionalStatuses, item.resolution_offer.status)}</p>
          <p className="case-message">{item.resolution_offer.participant_note}</p>
          <p>{formatDate(item.resolution_offer.created_at, locale)} · {formatDate(item.resolution_offer.responded_at, locale)}</p>
        </section>
      )}
      {item.appeal && (
        <section className="case-inset">
          <h3>{pick('Апелляция по обращению', 'Ýüzlenme boýunça şikaýat')}</h3>
          <p>{label(pick, { ...statuses, ...provisionalStatuses }, item.appeal.status)}</p>
          <p className="case-message">{item.appeal.statement}</p>
          <p>{formatDate(item.appeal.created_at, locale)} · {formatDate(item.appeal.decided_at, locale)}</p>
        </section>
      )}
    </section>
  )
}

function History({ id, reason, version }: { id: string; reason: Purpose; version: number }) {
  const { pick, locale } = useLanguage()
  const { scopeKey, withStepUp } = useAuth()
  const [open, setOpen] = useState(false)
  const [cursor, setCursor] = useState<string | null>(null)
  const query = useQuery({
    queryKey: ['complaint-history', scopeKey, id, cursor, version],
    queryFn: ({ signal }) => withStepUp(() => {
      signal.throwIfAborted()
      return readHistory(id, reason, cursor, signal)
    }, signal),
    enabled: open,
    gcTime: 0,
    retry: false,
    refetchOnWindowFocus: false,
  })
  return (
    <section className="case-card">
      <h2>{pick('История решений и объяснений', 'Kararlaryň we düşündirişleriň taryhy')}</h2>
      <button className="button button-secondary" type="button" onClick={() => { setOpen(!open); setCursor(null) }}>
        {open ? pick('Свернуть историю', 'Taryhy ýapmak') : pick('Загрузить историю', 'Taryhy ýüklemek')}
      </button>
      {open && query.isFetching && <p role="status">{pick('Загружаем историю…', 'Taryh ýüklenýär…')}</p>}
      {open && query.isError && <ErrorNotice error={query.error} />}
      {open && !query.isFetching && !query.isError && query.data && (
        <>
          {query.data.results.length === 0 && <p>{pick('Записей нет.', 'Ýazgy ýok.')}</p>}
          <ol className="case-stack case-records">{query.data.results.map((event) => (
            <li className="case-inset" key={event.version}>
              <div className="case-row-heading"><strong>{label(pick, historyActions, event.kind)}</strong>
                <span>{formatDate(event.created_at, locale)} · {pick('Версия', 'Wersiýa')} {event.version}</span></div>
              <p className="case-muted">{label(pick, statuses, event.status)} · <span className="case-id">{event.actor_id}</span></p>
              {event.reason && <><h3>{pick('Служебное основание', 'Gulluk esasy')}</h3><p className="case-message">{event.reason}</p></>}
              {event.participant_note && <><h3>{pick('Сообщение для сторон', 'Taraplara habar')}</h3><p className="case-message">{event.participant_note}</p></>}
              {event.statement && <><h3>{pick('Объяснение участника', 'Gatnaşyjynyň düşündirişi')}</h3><p className="case-message">{event.statement}</p></>}
            </li>
          ))}</ol>
          <div className="case-buttons">
            {cursor && <button className="button button-secondary" type="button" onClick={() => setCursor(null)}>{pick('Первая страница', 'Birinji sahypa')}</button>}
            {query.data.next_cursor && <button className="button button-secondary" type="button" onClick={() => setCursor(query.data!.next_cursor)}>
              {pick('Следующая страница', 'Indiki sahypa')}
            </button>}
          </div>
        </>
      )}
    </section>
  )
}

function Statements({ id, reason, version }: { id: string; reason: Purpose; version: number }) {
  const { pick, locale } = useLanguage()
  const { scopeKey, withStepUp } = useAuth()
  const [open, setOpen] = useState(false)
  const [cursor, setCursor] = useState<string | null>(null)
  const query = useQuery({
    queryKey: ['complaint-statements', scopeKey, id, version, cursor],
    queryFn: ({ signal }) => withStepUp(() => readStatements(id, reason, cursor, signal), signal),
    enabled: open,
    gcTime: 0,
    retry: false,
    refetchOnWindowFocus: false,
  })
  const details = open && query.isSuccess && !query.isFetching ? query.data : undefined
  return (
    <section className="case-card">
      <h2>{pick('Объяснения сторон', 'Taraplaryň düşündirişleri')}</h2>
      <button type="button" className="button button-secondary" onClick={() => { setOpen(!open); setCursor(null) }}>
        {open ? pick('Закрыть объяснения', 'Düşündirişleri ýapmak') : pick('Открыть объяснения сторон', 'Taraplaryň düşündirişlerini açmak')}
      </button>
      {open && query.isFetching && <p role="status">{pick('Проверяем доступ к объяснениям…', 'Düşündirişlere giriş barlanylýar…')}</p>}
      {open && query.isError && <ErrorNotice error={query.error} />}
      {details && (details.results.length ? <>
        <ol className="case-stack case-records">{details.results.map((entry) => <li key={entry.version} className="case-inset">
          <div className="case-row-heading"><strong>{entry.side === 'REPORTER' ? pick('Заявитель', 'Arza beriji')
            : entry.side === 'RESPONDENT' ? pick('Вторая сторона', 'Ikinji tarap') : entry.side}</strong>
            <span>{formatDate(entry.created_at, locale)} · Asia/Ashgabat</span></div>
          <p className="case-message">{entry.body}</p>
        </li>)}</ol>
        <div className="case-buttons">
          {cursor && <button type="button" className="button button-secondary" onClick={() => setCursor(null)}>{pick('Первая страница', 'Birinji sahypa')}</button>}
          {details.next_cursor && <button type="button" className="button button-secondary" onClick={() => setCursor(details.next_cursor)}>{pick('Следующая страница', 'Indiki sahypa')}</button>}
        </div>
      </> : <p role="status">{pick('Объяснений нет.', 'Düşündiriş ýok.')}</p>)}
    </section>
  )
}

function ComplaintWorkspace({ id }: { id: string }) {
  const [params] = useSearchParams()
  const { scopeKey, withStepUp } = useAuth()
  const queryClient = useQueryClient()
  const { pick } = useLanguage()
  const filters = filtersFrom(params)
  const list = useComplaintList(filters)
  const item = !list.isError ? list.data?.results.find((row) => row.id === id) : undefined
  const [purpose, setPurpose] = useState<Purpose | null>(null)
  const [visible, setVisible] = useState(document.visibilityState === 'visible')
  const [message, setMessage] = useState<{ version: number; replayed: boolean } | null>(null)
  const privateKey = [detailKey, scopeKey, id] as const
  const actionKey = ['complaint-action-state', scopeKey, id] as const
  const actionState = useQuery({
    queryKey: actionKey,
    queryFn: ({ signal }) => readActionState(id, signal),
    retry: false,
    gcTime: 0,
    refetchOnWindowFocus: 'always',
  })
  const actionRecord = !actionState.isError ? actionState.data : undefined
  const assignedHere = actionRecord?.data.assigned_to_me === true
  const query = useQuery({
    queryKey: privateKey,
    queryFn: ({ signal }) => withStepUp(() => {
      signal.throwIfAborted()
      if (!purpose) throw new Error('An access purpose is required.')
      return readComplaint(id, purpose, signal)
    }, signal),
    enabled: !!purpose && assignedHere,
    gcTime: 0,
    retry: false,
    refetchOnWindowFocus: false,
  })
  const denied = actionState.isError || actionState.isSuccess && !assignedHere
  useEffect(() => {
    if (!denied) return
    setPurpose(null)
    void queryClient.cancelQueries({ queryKey: [detailKey, scopeKey, id] })
    queryClient.removeQueries({ queryKey: [detailKey, scopeKey, id] })
  }, [denied, id, queryClient, scopeKey])
  useEffect(() => {
    function shown() {
      const showing = document.visibilityState === 'visible'
      setVisible(showing)
      if (!showing) {
        setPurpose(null)
        void queryClient.cancelQueries({ queryKey: [detailKey, scopeKey, id] })
        queryClient.removeQueries({ queryKey: [detailKey, scopeKey, id] })
      }
    }
    window.addEventListener('focus', shown)
    document.addEventListener('visibilitychange', shown)
    return () => {
      window.removeEventListener('focus', shown)
      document.removeEventListener('visibilitychange', shown)
    }
  }, [id, queryClient, scopeKey])

  const privateRecord = purpose && visible && assignedHere && !actionState.isFetching && !query.isError && !query.isFetching ? query.data : undefined
  const summary = actionRecord && !actionState.isFetching ? privateRecord?.data ?? item : undefined
  const sanctionEligible = !!privateRecord?.data.reported_user_id && sanctionCaseStates.has(privateRecord.data.status)
  const search = params.toString()

  function refresh(result?: { version: number; replayed: boolean }) {
    if (result) setMessage(result)
    void queryClient.invalidateQueries({ queryKey: [queueKey, scopeKey] })
    void queryClient.invalidateQueries({ queryKey: privateKey })
    void queryClient.invalidateQueries({ queryKey: actionKey })
  }
  async function readCurrent(signal: AbortSignal) {
    const response = await readActionState(id, signal)
    queryClient.setQueryData(actionKey, response)
    return response.headers.get('ETag')
  }
  function closePrivate() {
    setPurpose(null)
    void queryClient.cancelQueries({ queryKey: privateKey })
    queryClient.removeQueries({ queryKey: privateKey })
  }
  return (
    <section className="case-stack">
      <Link className="case-back" to={queuePath + (search ? '?' + search : '')}><ArrowLeft size={16} aria-hidden="true" />
        {pick('К обращениям', 'Ýüzlenmelere dolanmak')}</Link>
      <header className="case-heading">
        <div><h1>{pick('Карточка обращения', 'Ýüzlenmäniň kartasy')}</h1><p className="case-id">{id}</p></div>
        <button className="button button-secondary" type="button" onClick={() => refresh()} disabled={query.isFetching || list.isFetching || actionState.isFetching}>
          {pick('Обновить обращение', 'Ýüzlenmäni täzelemek')}
        </button>
      </header>
      {message && <p className="case-success" role="status">{pick('Действие подтверждено сервером.', 'Hereket serwer tarapyndan tassyklandy.')} · {pick('Версия', 'Wersiýa')} {message.version}
        {message.replayed && <span> · {pick('Квитанция исходной команды', 'Ilkinji buýrugyň tassyknamasy')}</span>}</p>}
      {summary && <SummaryFacts item={summary} />}
      {actionState.isFetching && !actionRecord && <p role="status">{pick('Проверяем доступ к обращению…', 'Ýüz tutma elýeterlilik barlanylýar…')}</p>}
      {actionState.isError && <ErrorNotice error={actionState.error} />}
      {actionRecord && !assignedHere && (
        <div className="case-card"><p>{pick('Подробности доступны ответственному сотруднику с подтверждением MFA.',
          'Jikme-jiklikler MFA tassyklamasy bolan jogapkär işgäre elýeterli.')}</p></div>
      )}
      {assignedHere && (
        <section className="case-card">
          <h2>{pick('Служебный доступ к материалам', 'Maglumatlara gulluk girişi')}</h2>
          {!purpose && <AuditedCaseAccess id="complaint-access"
            opening={pick('Открыть материалы обращения', 'Ýüzlenmäniň maglumatlaryny açmak')} onSubmit={setPurpose} />}
          {purpose && (
            <button className="button button-secondary" onClick={closePrivate} type="button">
              {pick('Закрыть материалы', 'Maglumatlary ýapmak')}
            </button>
          )}
          {purpose && query.isError && <ErrorNotice error={query.error} />}
          {purpose && query.isFetching && <p role="status">{pick('Проверяем доступ к обращению…', 'Ýüzlenmä giriş barlanylýar…')}</p>}
        </section>
      )}
      {actionRecord && (
        <ComplaintActions
          id={id}
          item={summary}
          version={actionState.isFetching ? null : actionRecord.headers.get('ETag')}
          state={actionRecord.data}
          readCurrent={readCurrent}
          refresh={refresh}
        />
      )}
      {privateRecord && purpose && (
        <>
          <Details item={privateRecord.data} />
          <History id={id} reason={purpose} version={privateRecord.data.version} />
          <Statements id={id} reason={purpose} version={privateRecord.data.version} />
          <ComplaintEvidence id={id} sanctionEligible={sanctionEligible} />
          {privateRecord.data.target_type === 'ORDER' && privateRecord.data.order_id && <section className="case-card">
            <h2>{pick('Связанные визиты', 'Bagly saparlar')}</h2>
            <Link to={`/remedial?case_id=${encodeURIComponent(id)}`}>{pick('Исправительные визиты по обращению', 'Ýüz tutma boýunça düzediş saparlary')}</Link>
          </section>}
          {sanctionEligible && (
            <section className="case-card">
              <h2>{pick('Действия по итогам рассмотрения', 'Seredilişiň netijesindäki hereketler')}</h2>
              <Link to={`/restrictions/new?case_id=${id}`}>
                {pick('Подготовить ограничение по обращению', 'Ýüzlenme boýunça çäklendirme taýýarlamak')}
              </Link>
            </section>
          )}
        </>
      )}
    </section>
  )
}

export function ComplaintPage() {
  const { complaintId } = useParams()
  const { scopeKey } = useAuth()
  const { pick } = useLanguage()
  if (!complaintId || !uuid.safeParse(complaintId).success) {
    return (
      <section className="case-stack">
        <Link to={queuePath}>{pick('К обращениям', 'Ýüzlenmelere dolanmak')}</Link>
        <h1>{pick('Карточка обращения', 'Ýüzlenmäniň kartasy')}</h1>
        <ErrorNotice description={pick('Идентификатор обращения недействителен.', 'Ýüzlenmäniň belgisi nädogry.')} />
      </section>
    )
  }
  return <ComplaintWorkspace key={scopeKey + ':' + complaintId} id={complaintId} />
}

import { ReferenceInput } from '../shared/ReferenceInput'
import { useQuery } from '@tanstack/react-query'
import { Link, useSearchParams } from 'react-router-dom'
import { useState, type FormEvent, type ReactNode } from 'react'
import { adminRequest } from '../api/http'
import { useAuth } from '../auth/session'
import { useLanguage } from '../i18n'
import { JobDecisionForm, JobError } from './JobDecisionForm'
import {
  employerDecisions, employerStatuses, jobsApi, jobsPath, reportCategories, reportDecisions,
  reportStatuses, reviewStates, useJobFocusRefresh, useJobList, uuid, vacancyDecisions, vacancyInterventions, vacancyStatuses,
  type Employer, type History, type Receipt, type Report, type ReportDetail, type Vacancy, type VacancyDetail, type VacancyRevision,
} from './jobs-queries'
import { jobDate, jobLabel, jobSalary } from './labels'

type QueueKind = 'vacancies' | 'employers' | 'reports'
type Row = Employer | Vacancy | Report
type Label = [string, string]

const queues = {
  vacancies: { title: ['Очередь вакансий', 'Iş orunlarynyň nobaty'], path: 'vacancies', filters: { status: vacancyStatuses, review_state: reviewStates } },
  employers: { title: ['Проверка работодателей', 'Iş berijileri barlamak'], path: 'employers', filters: { status: employerStatuses } },
  reports: { title: ['Жалобы на вакансии', 'Iş orunlary barada şikaýatlar'], path: 'vacancy-reports', filters: { status: reportStatuses, category: reportCategories } },
} satisfies Record<QueueKind, { title: Label; path: string; filters: Record<string, readonly string[]> }>

const fieldLabels: Record<string, Label> = {
  status: ['Статус', 'Ýagdaý'],
  review_state: ['Рассмотрение', 'Barlag'],
  category: ['Категория жалобы', 'Şikaýat kategoriýasy'],
}

function withParam(search: URLSearchParams, name: string, value?: string) {
  const result = new URLSearchParams(search)
  if (value) result.set(name, value)
  else result.delete(name)
  const query = result.toString()
  return query ? `?${query}` : '?'
}

function shortId(id: string) { return id.slice(0, 8) }

function DataFields({ fields }: { fields: [string, ReactNode][] }) {
  return (
    <dl className="jobs-fields">
      {fields.map(([label, value]) => (
        <div key={label}>
          <dt>{label}</dt>
          <dd>{value == null || value === '' ? '—' : value}</dd>
        </div>
      ))}
    </dl>
  )
}

function JobVacancyFields({ item }: { item: Vacancy }) {
  const { pick, locale } = useLanguage()
  return (
    <DataFields fields={[
      [pick('Работодатель', 'Iş beriji'), <Link to={`${jobsPath}/employers?selected=${item.employer_id}&region_id=${item.region_id}`}>{item.employer_id}</Link>],
      [pick('Регион', 'Sebit'), item.region_id],
      [pick('Город', 'Şäher'), item.city_id],
      [pick('Статус', 'Ýagdaý'), jobLabel(item.status, pick)],
      [pick('Проверка редакции', 'Wersiýanyň barlagy'), jobLabel(item.review_state, pick)],
      [pick('Редакция', 'Wersiýa'), item.revision],
      [pick('Режим работы', 'Iş görnüşi'), jobLabel(item.workplace_mode, pick)],
      [pick('Занятость', 'Iş üpjünçiligi'), jobLabel(item.employment_type, pick)],
      [pick('График', 'Iş tertibi'), item.schedule],
      [pick('Опыт', 'Tejribe'), item.experience],
      [pick('Обязанности', 'Borçlar'), item.responsibilities],
      [pick('Обязательные навыки', 'Hökmany başarnyklar'), item.required_skills.join(', ')],
      [pick('Желаемые навыки', 'Islenýän başarnyklar'), item.preferred_skills.join(', ')],
      [pick('Условия', 'Şertler'), item.conditions],
      [pick('Зарплата', 'Aýlyk hak'), jobSalary(item.salary, locale, pick)],
      [pick('Рабочих мест', 'Iş orunlary'), item.openings ?? '—'],
      [pick('Опубликована · Ашхабад', 'Çap edildi · Aşgabat'), jobDate(item.published_at, locale)],
      [pick('Срок · Ашхабад', 'Möhlet · Aşgabat'), jobDate(item.expires_at, locale)],
    ]}/>
  )
}

function ModerationHistory({ id, entity }: { id: string; entity: 'employers' | 'vacancies' }) {
  const { pick, locale } = useLanguage()
  const [search] = useSearchParams()
  const cursor = search.get('history_cursor')
  const params = new URLSearchParams({ limit: '20' })
  if (cursor && cursor.length <= 512) params.set('cursor', cursor)
  const query = useJobList<History>(`/${entity}/${id}/moderation`, params)
  return (
    <section className="jobs-action">
      <h3>{pick('История модерации', 'Moderasiýa taryhy')}</h3>
      {query.isError && <JobError error={query.error} />}
      {query.isFetching && <p role="status">{pick('Загрузка истории…', 'Taryh ýüklenýär…')}</p>}
      {!query.isFetching && !query.isError && query.data && (
        query.data.results.length ? (
          <ul className="jobs-history">
            {query.data.results.map((event) => (
              <li key={event.id}>
                <strong>{jobLabel(event.action, pick)} · {jobDate(event.created_at, locale)} · {pick('Ашхабад', 'Aşgabat')}</strong>
                <p>
                  {event.vacancy_revision != null && <>{pick('Редакция', 'Wersiýa')} {event.vacancy_revision} · </>}
                  {pick('Версия записи', 'Ýazgynyň wersiýasy')} {event.entity_version}
                </p>
                <p>{event.reason}</p>
              </li>
            ))}
          </ul>
        ) : <p className="jobs-muted">{pick('История пока пуста.', 'Taryh entek boş.')}</p>
      )}
      {query.data?.next_cursor && !query.isFetching && !query.isError && (
        <Link to={withParam(search, 'history_cursor', query.data.next_cursor)} preventScrollReset>
          {pick('Следующая страница истории', 'Taryhyň indiki sahypasy')}
        </Link>
      )}
      {cursor && <Link to={withParam(search, 'history_cursor')} preventScrollReset>{pick('Начало истории', 'Taryhyň başy')}</Link>}
    </section>
  )
}

function JobSnapshot({ snapshot }: { snapshot: Record<string, unknown> }) {
  const { pick, locale } = useLanguage()
  // The contract exposes JSON. Only known publication fields are rendered.
  function text(key: string) {
    const value = snapshot[key]
    return typeof value === 'string' ? value : null
  }

  function skills(key: string) {
    const value = snapshot[key]
    return Array.isArray(value) ? value.filter((entry) => typeof entry === 'string').join(', ') : null
  }

  const salary = snapshot.salary
  const reviewSalary = salary && typeof salary === 'object'
    && 'amount_min_minor' in salary && typeof salary.amount_min_minor === 'number'
    && 'amount_max_minor' in salary && typeof salary.amount_max_minor === 'number'
    && 'currency' in salary && typeof salary.currency === 'string'
    && 'pay_period' in salary && typeof salary.pay_period === 'string'
    ? {
      amount_min_minor: salary.amount_min_minor, amount_max_minor: salary.amount_max_minor,
      currency: salary.currency, pay_period: salary.pay_period,
    } : null
  return (
    <DataFields fields={[
        [pick('Заголовок', 'Sözbaşy'), text('title')],
        [pick('Работодатель', 'Iş beriji'), text('employer_name')],
        [pick('Регион', 'Sebit'), text('region_id')],
        [pick('Город', 'Şäher'), text('city_id')],
        [pick('Обязанности', 'Borçlar'), text('responsibilities')],
        [pick('Режим работы', 'Iş görnüşi'), jobLabel(text('workplace_mode'), pick)],
        [pick('Занятость', 'Iş üpjünçiligi'), jobLabel(text('employment_type'), pick)],
        [pick('Опыт', 'Tejribe'), text('experience')],
        [pick('График', 'Iş tertibi'), text('schedule')],
        [pick('Условия', 'Şertler'), text('conditions')],
        [pick('Обязательные навыки', 'Hökmany başarnyklar'), skills('required_skills')],
        [pick('Желаемые навыки', 'Islenýän başarnyklar'), skills('preferred_skills')],
        [pick('Зарплата', 'Aýlyk hak'), jobSalary(reviewSalary, locale, pick)],
        [pick('Рабочих мест', 'Iş orunlary'), typeof snapshot.openings === 'number' ? snapshot.openings : null],
        [pick('Срок · Ашхабад', 'Möhlet · Aşgabat'), jobDate(text('expires_at'), locale)],
    ]}/>
  )
}

function VacancyRevisions({ id, current }: { id: string; current: number }) {
  const { pick, locale } = useLanguage()
  const [search] = useSearchParams()
  const cursor = search.get('revision_cursor')
  const params = new URLSearchParams({ limit: '10' })
  if (cursor) params.set('cursor', cursor)
  const query = useJobList<VacancyRevision>(`/vacancies/${id}/revisions`, params)
  const page = query.isSuccess && !query.isFetching ? query.data : undefined
  return (
    <section className="jobs-action">
      <h3>{pick('Редакции вакансии', 'Iş ornunyň wersiýalary')}</h3>
      {query.isFetching && <p role="status">{pick('Загрузка редакций…', 'Wersiýalar ýüklenýär…')}</p>}
      {query.isError && <JobError error={query.error} />}
      {page?.results.map((item) => (
        <details key={item.revision} className="jobs-revision">
          <summary>{pick('Редакция', 'Wersiýa')} {item.revision} · {jobDate(item.created_at, locale)}
            {item.revision === current && <> · {pick('Текущая', 'Häzirki')}</>}
            {item.review_state && <> · {jobLabel(item.review_state, pick)}</>}
          </summary>
          <JobSnapshot snapshot={item.content} />
        </details>
      ))}
      {page && !page.results.length && <p>{pick('Редакции отсутствуют.', 'Wersiýalar ýok.')}</p>}
      {page?.next_cursor && <Link to={withParam(search, 'revision_cursor', page.next_cursor)} preventScrollReset>
        {pick('Следующие редакции', 'Indiki wersiýalar')}
      </Link>}
      {cursor && <Link to={withParam(search, 'revision_cursor')} preventScrollReset>{pick('К первым редакциям', 'Ilkinji wersiýalara')}</Link>}
    </section>
  )
}

function JobReport({ id }: { id: string }) {
  const { pick, locale } = useLanguage()
  const { scopeKey } = useAuth()
  const query = useQuery({
    queryKey: ['jobs-report', scopeKey, id],
    queryFn: ({ signal }) => adminRequest<ReportDetail>(`${jobsApi}/vacancy-reports/${id}`, { signal }),
    staleTime: 0,
    gcTime: 0,
    retry: false,
    refetchOnMount: 'always',
    refetchOnWindowFocus: false,
  })
  useJobFocusRefresh(query.refetch)
  const report = query.data?.data
  if (query.isError) return (
    <section className="jobs-panel">
      <JobError error={query.error} />
      <button type="button" onClick={() => void query.refetch()}>{pick('Повторить запрос', 'Talaby gaýtalamak')}</button>
    </section>
  )
  return (
    <section className="jobs-panel">
      <h3>{pick('Карточка жалобы', 'Şikaýatyň maglumatlary')}</h3>
      {query.isFetching && <p role="status">{pick('Загрузка жалобы…', 'Şikaýat ýüklenýär…')}</p>}
      {report && (
        <div hidden={query.isFetching}>
          <DataFields fields={[
            [pick('Вакансия', 'Iş orny'), <Link to={`${jobsPath}/vacancies?selected=${report.vacancy_id}`}>{report.vacancy_id}</Link>],
            [pick('Категория', 'Kategoriýa'), jobLabel(report.category, pick)],
            [pick('Сообщение', 'Habar'), report.reason],
            [pick('Статус', 'Ýagdaý'), jobLabel(report.status, pick)],
            [pick('Редакция', 'Wersiýa'), report.revision],
            [pick('Подана · Ашхабад', 'Iberildi · Aşgabat'), jobDate(report.created_at, locale)],
          ]}/>
          <section className="jobs-action">
            <h3>{pick('Редакция из жалобы', 'Şikaýatdaky wersiýa')}</h3>
            <JobSnapshot snapshot={report.reported_snapshot} />
          </section>
          {report.status === 'OPEN' && <p className="jobs-muted">{pick(
            'Если жалоба относится к действующей опубликованной редакции, её удовлетворение может приостановить вакансию.',
            'Şikaýat häzirki çap edilen wersiýa degişli bolsa, onuň kanagatlandyrylmagy iş ornuny togtadyp biler.',
          )}</p>}
          <JobDecisionForm endpoint={`${jobsApi}/vacancy-reports/${report.id}/decision`}
            options={reportDecisions(report.status)} version={report.version} etag={query.data?.headers.get('ETag') ?? null} reload={async () => {
              await query.refetch()
            }}
          />
        </div>
      )}
    </section>
  )
}

function JobSelected({
  id, entity, reloadList, onAccepted,
}: {
  id: string
  entity: 'employers' | 'vacancies'
  reloadList: () => Promise<void>
  onAccepted: (receipt: Receipt) => void
}) {
  const { pick } = useLanguage()
  const { scopeKey } = useAuth()
  const query = useQuery({
    queryKey: ['jobs-detail', scopeKey, entity, id],
    queryFn: ({ signal }) => adminRequest<Employer | VacancyDetail>(`${jobsApi}/${entity}/${id}`, { signal }),
    retry: false,
    staleTime: 0,
    gcTime: 0,
    refetchOnMount: 'always',
    refetchOnWindowFocus: false,
  })
  useJobFocusRefresh(query.refetch)
  const item = query.data?.data
  const etag = query.data?.headers.get('ETag') ?? null
  async function reload() {
    await Promise.all([query.refetch(), reloadList()])
  }
  if (query.isError) return (
    <section className="jobs-panel">
      <JobError error={query.error} />
      <button type="button" onClick={() => void query.refetch()}>{pick('Повторить запрос', 'Talaby gaýtalamak')}</button>
    </section>
  )
  if (!item) return <p className="jobs-panel" role="status">{pick('Загрузка карточки…', 'Maglumatlar ýüklenýär…')}</p>
  const employer = 'display_name' in item
  const interventions = employer ? [] : vacancyInterventions(item)
  return (
    <section hidden={query.isFetching} className="jobs-panel jobs-detail">
      <h3>{employer ? item.display_name : item.title}</h3>
      <p className="jobs-muted">{item.id} · {pick('Версия записи', 'Ýazgynyň wersiýasy')} {item.version}</p>
      {employer ? (
        <DataFields fields={[
          [pick('Тип', 'Görnüşi'), jobLabel(item.kind, pick)],
          [pick('Статус', 'Ýagdaý'), jobLabel(item.status, pick)],
          [pick('Регион', 'Sebit'), item.region_id],
          [pick('Город', 'Şäher'), item.city_id],
          [pick('Способ связи', 'Habarlaşmak usuly'), jobLabel(item.contact_method, pick)],
        ]}/>
      ) : <JobVacancyFields item={item} />}
      <JobDecisionForm endpoint={`${jobsApi}/${entity}/${item.id}/decision`}
        options={employer ? employerDecisions(item.status) : vacancyDecisions(item)}
        version={item.version} etag={etag} reload={reload} onAccepted={onAccepted}
      />
      {!employer && interventions.length > 0 && (
        <JobDecisionForm endpoint={`${jobsApi}/vacancies/${item.id}/intervention`} options={interventions}
          version={item.version} etag={etag} reload={reload} onAccepted={onAccepted} publication />
      )}
      {!employer && <VacancyRevisions id={item.id} current={item.revision} key={`${item.id}:revisions:${item.version}`} />}
      <ModerationHistory id={item.id} entity={entity} key={`${item.id}:history:${item.version}`} />
    </section>
  )
}

function rowLabel(row: Row) {
  if ('display_name' in row) return row.display_name
  if ('title' in row) return row.title
  return shortId(row.id)
}

export function JobsModeration({ kind }: { kind: QueueKind }) {
  const { pick, locale } = useLanguage()
  const [search, setSearch] = useSearchParams()
  const [receipt, setReceipt] = useState<Receipt>()
  const queue = queues[kind]
  const entries: [string, readonly string[]][] = Object.entries(queue.filters)
  const filters = new URLSearchParams({ limit: '20' })
  for (const [key, values] of entries) {
    const value = search.get(key)
    if (value && values.includes(value)) filters.set(key, value)
  }
  const region = uuid.safeParse(search.get('region_id'))
  if (region.success) filters.set('region_id', region.data)
  const cursor = search.get('cursor')
  if (cursor && cursor.length <= 512) filters.set('cursor', cursor)
  const selected = uuid.safeParse(search.get('selected'))
  const query = useJobList<Row>(`/${queue.path}`, filters)
  const rows = query.data?.results ?? []

  function applyFilters(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const values = new FormData(event.currentTarget)
    const next = new URLSearchParams()
    const nextRegion = uuid.safeParse(String(values.get('region_id') ?? '').trim())
    if (nextRegion.success) next.set('region_id', nextRegion.data)
    for (const [key, options] of entries) {
      const value = String(values.get(key) ?? '')
      if (options.includes(value)) next.set(key, value)
    }
    setSearch(next)
  }

  function pageLink(value?: string) {
    const next = new URLSearchParams(filters)
    next.delete('limit')
    if (value) next.set('cursor', value)
    else next.delete('cursor')
    return `?${next.toString()}`
  }

  function selectLink(id?: string) {
    const next = new URLSearchParams(search)
    next.delete('history_cursor')
    next.delete('revision_cursor')
    return withParam(next, 'selected', id)
  }

  return (
    <>
      <section className="jobs-panel">
        <div className="jobs-inline jobs-section-heading">
          <h2>{pick(...queue.title)}</h2>
          <button type="button" disabled={query.isFetching} onClick={() => void query.refetch()}>
            {pick('Обновить', 'Täzelemek')}
          </button>
        </div>
        <form className="jobs-inline jobs-filters" onSubmit={applyFilters} key={filters.toString()}>
          <label>
            {pick('ID региона', 'Sebitiň ID-si')}
            <ReferenceInput kind="regions" name="region_id" defaultValue={filters.get('region_id') ?? ''} maxLength={36}
              pattern="[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
            />
          </label>
          {entries.map(([key, values]) => {
            const label = fieldLabels[key]
            return <label key={key}>
              {label ? pick(...label) : key}
              <select name={key} defaultValue={filters.get(key) ?? ''}>
                <option value="">{pick('Все', 'Ählisi')}</option>
                {values.map((value) => <option key={value} value={value}>{jobLabel(value, pick)}</option>)}
              </select>
            </label>
          })}
          <button type="submit">{pick('Применить', 'Ulanmak')}</button>
          <Link to={`${jobsPath}/${kind}`}>{pick('Сбросить', 'Arassalamak')}</Link>
        </form>

        {query.isError && <JobError error={query.error} />}
        {query.isFetching && <p role="status">{pick('Загрузка…', 'Ýüklenýär…')}</p>}
        {!query.isFetching && !query.isError && (
          rows.length ? (
            <div className="jobs-table-scroll" role="region" aria-label={pick(...queue.title)} tabIndex={0}>
              <table className="jobs-table">
                <thead><tr>
                  <th scope="col">{pick('Запись', 'Ýazgy')}</th>
                  <th scope="col">{pick('Статус', 'Ýagdaý')}</th>
                  <th scope="col">{kind === 'vacancies' ? pick('Истекает · Ашхабад', 'Möhleti · Aşgabat') : pick('Обновлено · Ашхабад', 'Täzelendi · Aşgabat')}</th>
                </tr></thead>
                <tbody>{rows.map((row) => (
                  <tr key={row.id}>
                    <td>
                      <Link to={selectLink(row.id)} preventScrollReset aria-current={selected.success && selected.data === row.id ? 'true' : undefined}>
                        {rowLabel(row)}
                      </Link>
                      {'category' in row && <small>{jobLabel(row.category, pick)}</small>}
                      {'review_state' in row && <small>{pick('Редакция', 'Wersiýa')} {row.revision} · {jobLabel(row.review_state, pick)}</small>}
                    </td>
                    <td><span className="jobs-status">{jobLabel(row.status, pick)}</span></td>
                    <td>{jobDate('expires_at' in row ? row.expires_at : row.updated_at, locale)}</td>
                  </tr>
                ))}</tbody>
              </table>
            </div>
          ) : <p className="jobs-muted" role="status">{pick('Нет доступных записей по этим фильтрам.', 'Bu süzgüçler boýunça elýeterli ýazgy ýok.')}</p>
        )}

        {!query.isFetching && !query.isError && (
          <nav className="jobs-paging" aria-label={pick('Страницы списка', 'Sanawyň sahypalary')}>
            {cursor && <Link to={pageLink()}>{pick('Первая страница', 'Birinji sahypa')}</Link>}
            {query.data?.next_cursor && <Link to={pageLink(query.data.next_cursor)}>{pick('Следующая страница', 'Indiki sahypa')}</Link>}
          </nav>
        )}
      </section>

      {!query.isError && selected.success && receipt?.object_id === selected.data && (
        <p className="jobs-panel" role="status">
          {pick('Сервер принял решение. Версия', 'Serwer karary kabul etdi. Wersiýa')} {receipt.version}
        </p>
      )}

      {selected.success && (
        kind === 'reports' ? <JobReport key={selected.data} id={selected.data} /> : (
          <JobSelected key={selected.data} id={selected.data} entity={kind} onAccepted={setReceipt} reloadList={async () => {
            await query.refetch()
          }} />
        )
      )}
    </>
  )
}

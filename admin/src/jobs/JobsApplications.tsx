import { ReferenceInput } from '../shared/ReferenceInput'
import { useEffect, useRef, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { zodResolver } from '@hookform/resolvers/zod'
import { useForm } from 'react-hook-form'
import { useSearchParams } from 'react-router-dom'
import type { z } from 'zod'
import { adminRequest, ApiError } from '../api/http'
import { useEffectiveAccess } from '../auth/effective-access'
import { useAuth } from '../auth/session'
import { useLanguage } from '../i18n'
import { ErrorNotice, formatDate } from '../users/verification-presentation'
import { JobAccessFields } from './JobAccessFields'
import { JobsResume } from './JobsResume'
import {
  applicationQueryPath, applicationStatuses, applicationStatusLabel, applicationsForm,
  parseApplicationFilters, serializeApplicationFilters, type ApplicationPage, type JobAccessPurpose,
} from './privateJobs'

type ApplicationForm = z.input<typeof applicationsForm>
type ReadAccess = { filters: string; audit: JobAccessPurpose; request: number }
const applicationRead = 'jobs.applications.read'
const resumeRead = 'jobs.applications.resume.read'

export function JobsApplications() {
  const { scopeKey } = useAuth()
  const { status, can } = useEffectiveAccess()
  const { pick } = useLanguage()
  if (status !== 'ready' || !can(applicationRead)) {
    const message = status === 'loading'
      ? pick('Проверяем доступ…', 'Elýeterliligi barlaýarys…')
      : status === 'unavailable'
        ? pick('Не удалось проверить права доступа.', 'Elýeterlilik hukuklary barlanmady.')
        : pick('Чтение откликов недоступно.', 'Ýüz tutmalary okamak elýeterli däl.')
    return <section className="jobs-panel"><p role="status">{message}</p></section>
  }
  return <Applications key={scopeKey} allowResume={can(resumeRead)} />
}

function Applications({ allowResume }: { allowResume: boolean }) {
  const { scopeKey, withStepUp } = useAuth()
  const { locale, pick } = useLanguage()
  const queryClient = useQueryClient()
  const [params, setParams] = useSearchParams()
  const filters = parseApplicationFilters(params)
  const serialized = serializeApplicationFilters(filters).toString()
  const attempt = useRef(0)
  const [access, setAccess] = useState<ReadAccess | null>(null)
  const [selectedResume, setSelectedResume] = useState<string | null>(null)
  const resumeTrigger = useRef<HTMLButtonElement | null>(null)
  const active = access?.filters === serialized ? access : null
  const prefix = ['jobs-application-metadata', scopeKey]
  const query = useQuery({
    queryKey: [...prefix, active?.filters, active?.request],
    enabled: active !== null,
    queryFn: async ({ signal }) => {
      if (!active) throw new Error('Application metadata requires an explicit purpose')
      const path = active.filters ? `${applicationQueryPath}?${active.filters}` : applicationQueryPath
      const result = await withStepUp(() => adminRequest<ApplicationPage>(path, {
        method: 'POST', body: active.audit, signal,
      }), signal)
      return result.data
    },
    retry: false,
    gcTime: 0,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
  })

  useEffect(() => {
    const close = () => {
      setAccess(null)
      setSelectedResume(null)
    }
    const closeOnHide = () => {
      if (document.visibilityState === 'hidden') close()
    }
    document.addEventListener('visibilitychange', closeOnHide)
    window.addEventListener('focus', close)
    return () => {
      document.removeEventListener('visibilitychange', closeOnHide)
      window.removeEventListener('focus', close)
    }
  }, [])

  function open(next: URLSearchParams, audit: JobAccessPurpose) {
    void queryClient.cancelQueries({ queryKey: prefix })
    attempt.current += 1
    setSelectedResume(null)
    setAccess({ filters: next.toString(), audit, request: attempt.current })
    if (next.toString() !== params.toString()) setParams(next)
  }

  function move(cursor?: string) {
    if (active) open(serializeApplicationFilters({ ...filters, cursor }), active.audit)
  }

  const visible = active && !query.isFetching && query.isSuccess ? query.data : undefined
  const resumeRow = allowResume ? visible?.results.find((row) => (
    row.id === selectedResume && row.status !== 'WITHDRAWN'
  )) : undefined
  const resetCursor = filters.cursor && query.error instanceof ApiError &&
    (query.error.status === 400 || query.error.code === 'ACCESS_CHANGED')

  return (
    <section className="jobs-panel">
      <h2>{pick('Отклики', 'Arzalar')}</h2>
      <p className="jobs-muted">{pick(
        'По рабочему основанию доступны статус, идентификаторы и даты. Отправленная версия резюме открывается отдельно по отклику.',
        'Iş maksady görkezilende ýagdaý, belgiler we seneler elýeterli. Iberilen terjimehal wersiýasy ýüz tutma boýunça aýratyn açylýar.',
      )}</p>
      <ApplicationsFilter key={JSON.stringify({ ...filters, cursor: undefined })}
        initial={{ region_id: filters.region_id ?? '', vacancy_id: filters.vacancy_id ?? '', status: filters.status ?? '' }}
        onOpen={({ region_id, vacancy_id, status, purpose, reason }) => {
          const sameFilters = region_id === (filters.region_id ?? '') &&
            vacancy_id === (filters.vacancy_id ?? '') && status === (filters.status ?? '')
          open(serializeApplicationFilters({
            region_id, vacancy_id, status: status || undefined,
            cursor: sameFilters ? filters.cursor : undefined,
          }), { purpose, reason })
        }} />
      {active && <button type="button" onClick={() => {
        void queryClient.cancelQueries({ queryKey: prefix })
        setAccess(null)
        setSelectedResume(null)
      }}>{pick('Закрыть просмотр', 'Görnüşi ýapmak')}</button>}
      {active && query.isFetching && <p role="status">{pick('Проверяем доступ и загружаем отклики…', 'Elýeterlilik barlanýar we arzalar ýüklenýär…')}</p>}
      {active && query.isError && <ErrorNotice error={query.error} />}
      {active && resetCursor && (
        <button type="button" onClick={() => move()}>
          {pick('Сбросить курсор и открыть первую страницу', 'Kursory arassalap birinji sahypany açmak')}
        </button>
      )}
      {visible && (visible.results.length > 0 ? (
        <div className="jobs-table-scroll" role="region" tabIndex={0} aria-label={pick('Таблица откликов', 'Arzalaryň tablisasy')}>
          <table className="jobs-table">
            <thead><tr>
              <th scope="col">{pick('ID отклика', 'Arzanyň ID-si')}</th>
              <th scope="col">{pick('ID вакансии', 'Iş ornunyň ID-si')}</th>
              <th scope="col">{pick('Статус', 'Ýagdaý')}</th>
              <th scope="col">{pick('Подан · Ашхабад', 'Iberildi · Aşgabat')}</th>
              <th scope="col">{pick('Обновлён · Ашхабад', 'Täzelendi · Aşgabat')}</th>
              {allowResume && <th scope="col">{pick('Резюме', 'Terjimehal')}</th>}
            </tr></thead>
            <tbody>{visible.results.map((row) => (
              <tr key={row.id}>
                <td>{row.id}</td>
                <td>{row.vacancy_id}</td>
                <td><span className="jobs-status">{applicationStatusLabel(row.status, pick)}</span></td>
                <td>{formatDate(row.created_at, locale)}</td>
                <td>{formatDate(row.updated_at, locale)}</td>
                {allowResume && (
                  <td>{row.status === 'WITHDRAWN' ? '—' : (
                    <button type="button" aria-expanded={row.id === resumeRow?.id} onClick={(event) => {
                      resumeTrigger.current = event.currentTarget
                      setSelectedResume(row.id)
                    }}>{pick('Открыть резюме', 'Terjimehaly açmak')}</button>
                  )}</td>
                )}
              </tr>
            ))}</tbody>
          </table>
        </div>
      ) : <p role="status">{pick('Доступных откликов по этим условиям нет.', 'Bu şertlere laýyk elýeterli arza ýok.')}</p>)}
      {resumeRow && <JobsResume applicationId={resumeRow.id} key={resumeRow.id} onClose={() => {
        setSelectedResume(null)
        resumeTrigger.current?.focus()
      }} />}
      {visible && (filters.cursor || visible.next_cursor) && (
        <div className="jobs-paging">
          {filters.cursor && <button type="button" onClick={() => move()}>{pick('Первая страница', 'Birinji sahypa')}</button>}
          {visible.next_cursor && <button type="button" onClick={() => move(visible.next_cursor ?? undefined)}>
            {pick('Следующая страница', 'Indiki sahypa')}
          </button>}
        </div>
      )}
    </section>
  )
}

function ApplicationsFilter({
  initial, onOpen,
}: {
  initial: Omit<ApplicationForm, 'purpose' | 'reason'>
  onOpen: (form: ApplicationForm) => void
}) {
  const { pick } = useLanguage()
  const { register, handleSubmit, formState: { errors } } = useForm<ApplicationForm>({
    resolver: zodResolver(applicationsForm),
    defaultValues: initial,
  })
  return (
    <form className="jobs-form" onSubmit={handleSubmit(onOpen)}>
      <div className="jobs-inline">
        <label>
          {pick('ID территории', 'Sebitiň ID-si')}
          <ReferenceInput kind="regions" {...register('region_id')} aria-invalid={Boolean(errors.region_id)} />
          {errors.region_id && <span role="alert">{pick('Укажите UUID территории.', 'Sebitiň UUID-sini görkeziň.')}</span>}
        </label>
        <label>
          {pick('ID вакансии', 'Iş ornunyň ID-si')}
          <input {...register('vacancy_id')} aria-invalid={Boolean(errors.vacancy_id)} />
          {errors.vacancy_id && <span role="alert">{pick('Укажите UUID вакансии.', 'Iş ornunyň UUID-sini görkeziň.')}</span>}
        </label>
        <label>
          {pick('Статус', 'Ýagdaý')}
          <select {...register('status')}>
            <option value="">{pick('Все статусы', 'Ähli ýagdaýlar')}</option>
            {applicationStatuses.map((status) => <option key={status} value={status}>{applicationStatusLabel(status, pick)}</option>)}
          </select>
        </label>
      </div>
      <JobAccessFields purpose={register('purpose')} reason={register('reason')} invalid={Boolean(errors.reason)} />
      <button type="submit">{pick('Открыть отклики', 'Arzalary açmak')}</button>
    </form>
  )
}

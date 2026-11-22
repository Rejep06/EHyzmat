import { ReferenceInput } from '../shared/ReferenceInput'
import { useQuery } from '@tanstack/react-query'
import { ArrowDownRight, ArrowRight, ClipboardCheck, Filter, RotateCw } from 'lucide-react'
import { zodResolver } from '@hookform/resolvers/zod'
import { useForm } from 'react-hook-form'
import { Link, useSearchParams } from 'react-router-dom'
import { useEffect } from 'react'
import { ApiError } from '../api/http'
import { ashgabatToUtc } from '../shared/operations'
import { z } from 'zod'
import { useAuth } from '../auth/session'
import { useLanguage } from '../i18n'
import { casePath, listVerifications, queuePath, serializeFilters, verificationStates, type Filters } from './verification-api'
import { ErrorNotice, VerificationStatus, formatDate, kindLabel, stateLabel, useScopeLabels } from './verification-presentation'

const scopeId = z.string().trim().refine((id) => id === '' || z.uuid().safeParse(id).success)
const filterSchema = z.object({
  state: z.union([z.enum(verificationStates), z.literal('')]),
  region_id: scopeId,
  category_id: scopeId,
  submitted_since: z.string(),
  submitted_before: z.string(),
  overdue: z.boolean(),
}).refine((fields) => !fields.submitted_since || !fields.submitted_before ||
  fields.submitted_since < fields.submitted_before, { path: ['submitted_before'] })
type FilterFields = z.input<typeof filterSchema>

function listFilters(params: URLSearchParams): Filters {
  const state = params.get('state')
  const region = params.get('region_id')
  const category = params.get('category_id')
  const cursor = params.get('cursor')
  const date = (field: string) => {
    const value = params.get(field)
    return value && Number.isFinite(Date.parse(value)) ? new Date(value).toISOString() : undefined
  }
  return {
    state: verificationStates.find((item) => item === state),
    region_id: region && scopeId.safeParse(region).success ? region : undefined,
    category_id: category && scopeId.safeParse(category).success ? category : undefined,
    cursor: cursor && cursor.length <= 512 ? cursor : undefined,
    page_size: 20,
    submitted_since: date('submitted_since'),
    submitted_before: date('submitted_before'),
    overdue: params.get('overdue') === 'true' ? true : undefined,
    sort: 'submitted_at',
  }
}

const ashgabatTime = (stamp: string | undefined) => stamp
  ? new Date(Date.parse(stamp) + 5 * 3_600_000).toISOString().slice(0, 16)
  : ''

function VerificationFilters({ filters, onApply }: { filters: Filters; onApply: (values: FilterFields) => void }) {
  const { pick } = useLanguage()
  const labels = useScopeLabels()
  const { register, handleSubmit, formState: { errors } } = useForm<FilterFields>({
    resolver: zodResolver(filterSchema),
    defaultValues: {
      state: filters.state ?? '', region_id: filters.region_id ?? '', category_id: filters.category_id ?? '',
      submitted_since: ashgabatTime(filters.submitted_since), submitted_before: ashgabatTime(filters.submitted_before),
      overdue: filters.overdue ?? false,
    },
  })

  return (
    <form className="verification-filters" onSubmit={handleSubmit(onApply)}>
      <label>
        {pick('Статус', 'Ýagdaý')}
        <select {...register('state')}>
          <option value="">{pick('Все статусы', 'Ähli ýagdaýlar')}</option>
          {verificationStates.filter((state) => state !== 'DRAFT').map((state) => (
            <option key={state} value={state}>{stateLabel(state, pick)}</option>
          ))}
        </select>
      </label>
      <label>
        {pick('ID территории', 'Sebitiň ID-si')}
        <ReferenceInput kind="regions" {...register('region_id')} list="verification-regions" placeholder={pick('Все территории', 'Ähli sebitler')}
          aria-invalid={!!errors.region_id} aria-describedby={errors.region_id ? 'region-filter-error' : undefined} />
        <datalist id="verification-regions">
          {labels.regions.map((region) => <option key={region.id} value={region.id}>{region.name}</option>)}
        </datalist>
        {errors.region_id && <span className="verification-field-error" id="region-filter-error">{pick('Укажите UUID территории.', 'Sebitiň UUID-sini görkeziň.')}</span>}
      </label>
      <label>
        {pick('ID категории', 'Kategoriýanyň ID-si')}
        <ReferenceInput kind="categories" {...register('category_id')} list="verification-categories" placeholder={pick('Все категории', 'Ähli kategoriýalar')}
          aria-invalid={!!errors.category_id} aria-describedby={errors.category_id ? 'category-filter-error' : undefined} />
        <datalist id="verification-categories">
          {labels.categories.map((category) => <option key={category.id} value={category.id}>{category.name}</option>)}
        </datalist>
        {errors.category_id && <span className="verification-field-error" id="category-filter-error">{pick('Укажите UUID категории.', 'Kategoriýanyň UUID-sini görkeziň.')}</span>}
      </label>
      <label>{pick('Подана с · Ашхабад', 'Iberilen wagty · Aşgabat')}
        <input type="datetime-local" {...register('submitted_since')} />
      </label>
      <label>{pick('Подана до, не включительно · Ашхабад', 'Iberilen wagtynyň soňy, goşulmaýar · Aşgabat')}
        <input type="datetime-local" {...register('submitted_before')} aria-invalid={!!errors.submitted_before} />
        {errors.submitted_before && <span role="alert">{pick('Конец периода должен быть позднее начала.',
          'Döwrüň soňy başyndan soň bolmaly.')}</span>}
      </label>
      <label>
        <span>{pick('Только просроченные', 'Diňe möhleti geçenler')}</span>
        <input type="checkbox" {...register('overdue')} style={{ width: 'auto', justifySelf: 'start' }} />
      </label>
      <button className="verification-button verification-secondary" type="submit"><Filter aria-hidden="true" size={16} />{pick('Применить', 'Ulanmak')}</button>
      <Link className="verification-reset" to={queuePath}>{pick('Сбросить', 'Arassalamak')}</Link>
    </form>
  )
}

export function VerificationList() {
  const { pick, locale } = useLanguage()
  const { scopeKey } = useAuth()
  const [search, setSearch] = useSearchParams()
  const filters = listFilters(search)
  const labels = useScopeLabels()
  const query = useQuery({
    queryKey: ['verification-queue', scopeKey, filters],
    queryFn: ({ signal }) => listVerifications(filters, signal),
    retry: false,
    staleTime: 0,
    gcTime: 0,
    refetchOnMount: 'always',
    refetchOnWindowFocus: 'always',
  })
  const resetCursor = filters.cursor && query.error instanceof ApiError &&
    (query.error.status === 400 || query.error.code === 'ACCESS_CHANGED')
  useEffect(() => {
    if (resetCursor) setSearch(serializeFilters({ ...listFilters(search), cursor: undefined }), { replace: true })
  }, [resetCursor, search, setSearch])
  const visible = !query.isError && !query.isFetching && query.isFetchedAfterMount ? query.data : undefined
  const searchSuffix = search.size ? `?${search}` : ''
  const rowCount = visible?.results.length

  return (
    <section className="verification-page">
      <header className="verification-heading">
        <div>
          <h1>{pick('Проверка исполнителей', 'Ýerine ýetirijileri barlamak')}</h1>
          <p>{pick('Заявки на проверку личности и допуск к категории в вашей области доступа.', 'Ygtyýaryňyzdaky şahsyýeti we kategoriýa rugsadyny barlatmak üçin arzalar.')}</p>
        </div>
        <button className="verification-button verification-secondary" onClick={() => void query.refetch()} disabled={query.isFetching}>
          <RotateCw aria-hidden="true" size={16} />{pick('Обновить', 'Täzelemek')}
        </button>
      </header>

      <div className="verification-panel">
        <VerificationFilters key={serializeFilters({ ...filters, cursor: undefined }).toString()} filters={filters} onApply={(values) => {
          setSearch(serializeFilters({
            state: values.state || undefined,
            region_id: values.region_id || undefined,
            category_id: values.category_id || undefined,
            submitted_since: ashgabatToUtc(values.submitted_since) ?? undefined,
            submitted_before: ashgabatToUtc(values.submitted_before) ?? undefined,
            overdue: values.overdue || undefined,
          }))
        }} />

        {query.isError ? <ErrorNotice error={query.error} /> : !visible ? (
          <p className="verification-feedback" role="status">{pick('Загрузка заявок…', 'Arzalar ýüklenýär…')}</p>
        ) : !rowCount ? (
          <div className="verification-empty">
            <ClipboardCheck aria-hidden="true" size={30} />
            <p role="status">{pick('В доступной очереди нет заявок по этим фильтрам.', 'Elýeterli nobatda bu süzgüçlere laýyk arza ýok.')}</p>
          </div>
        ) : (
          <div role="region" aria-label={pick('Таблица заявок', 'Arzalar tablisasy')} tabIndex={0} className="verification-table-scroll">
            <table className="verification-table" role="table">
              <thead role="rowgroup"><tr role="row">
                <th scope="col" role="columnheader">{pick('Исполнитель', 'Ýerine ýetiriji')}</th>
                <th scope="col" role="columnheader">{pick('Область', 'Çäk')}</th>
                <th scope="col" role="columnheader">{pick('Статус', 'Ýagdaý')}</th>
                <th scope="col" role="columnheader">{pick('Обновлена · Ашхабад', 'Täzelendi · Aşgabat')}</th>
                <th scope="col" role="columnheader"><span className="verification-sr">{pick('Действие', 'Hereket')}</span></th>
              </tr></thead>
              <tbody role="rowgroup">
                {visible.results.map((item) => (
                  <tr key={item.id} role="row">
                    <td role="cell">
                      <div className="verification-identifier" title={item.profile_id}>{item.profile_id.slice(0, 8)}</div>
                      <div className="verification-muted">{kindLabel(item.kind, pick)}</div>
                      {item.assigned_to_me && <small>{pick('Назначена вам', 'Size bellendi')}</small>}
                    </td>
                    <td role="cell">
                      <div>{labels.regionName(item.region_id)}</div>
                      <div className="verification-muted">{item.category_id ? labels.categoryName(item.category_id) : '—'}</div>
                    </td>
                    <td role="cell"><VerificationStatus state={item.state} /></td>
                    <td role="cell" className="verification-table-updated">
                      <span className="verification-mobile-label">{pick('Обновлена · Ашхабад', 'Täzelendi · Aşgabat')}{' · '}</span>{formatDate(item.updated_at, locale)}
                      {item.submitted_at && <div className="verification-muted">{pick('Подана', 'Iberildi')} · {formatDate(item.submitted_at, locale)}</div>}
                    </td>
                    <td role="cell">
                      <Link className="verification-action-link" to={`${casePath(item.id)}${searchSuffix}`}>
                        {pick('Открыть заявку', 'Arzany açmak')}<ArrowDownRight aria-hidden="true" size={15} />
                      </Link>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}

        {visible && (
          <footer className="verification-pagination">
            <span>{pick('На странице', 'Sahypada')}{' · '}{rowCount}</span>
            {filters.cursor && (
              <Link to={`${queuePath}?${serializeFilters({ ...filters, cursor: undefined })}`}>
                {pick('Первая страница', 'Birinji sahypa')}
              </Link>
            )}
            {visible.next_cursor && (
              <Link className="verification-button verification-secondary"
                to={`${queuePath}?${serializeFilters({ ...filters, cursor: visible.next_cursor })}`}>
                {pick('Следующая страница', 'Indiki sahypa')}<ArrowRight aria-hidden="true" size={16} />
              </Link>
            )}
          </footer>
        )}
      </div>
    </section>
  )
}
